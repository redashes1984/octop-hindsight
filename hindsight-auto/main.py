"""hindsight-auto — Octop 标准 hook 插件：全量自动记忆（SPEC §4.2–§4.6）。

与官方 octop_harness.middleware.memory.MemoryMiddleware 同构的三钩子
(awrap_model_call / abefore_model / aafter_model)，后端 = Hindsight REST。

- §4.2 自动召回线：auto_recall / memory_mode / budget / recall_max_tokens(_mode) /
  recall_min_scores / recall_types / recall_tags(_match) / recall_exclude_tags /
  recall_prompt_preamble / recall_query_strip_patterns / recall_sync /
  prefetch_method / prefetch_waits_for_retain / prefetch_retain_drain_timeout /
  session_context。首条消息即时召回 = thread 首轮在 awrap_model_call 内同步 await。
  注入姿势 = SystemMessage 追加（<hindsight-memory context=...>JSON数组</...>）。
- §4.3 自动落库线：auto_retain / retain_every_n / retain_strategy / retain_async
  (默认 true，fire-and-forget + 1s 重试 1 次) / retain_context / retain_user_prefix
  / retain_assistant_prefix / retain_source / retain_tags / observation_scopes /
  document_id=octop-{agent_id}-{thread_id} 稳定复用；asyncio 队列 + atexit flush
  （5s 超时 WARN）。
- §4.4 镜像线：mirror_builtin_memory / mirror_to_own_bank —— awrap_tool_call 拦
  内置 memory_save 成功调用 → retain（context="built-in memory mirror"，
  标签 mirror:octop；own_bank 态写 bank_id_template 展开的 per-agent bank）。
- §4.5 上下文纪律：recall_cron / retain_cron（cron 会话默认双跳）、retain_kanban
  （子专家只读：retain 禁写、recall 放行）。识别取法见 _classify_session 的
  # 注释（钉死）。取不到标记按 primary。
- §4.6 指示器：recall_indicator / retain_indicator（默认关）= logging.info 带
  👁 字形计数行（"👁 recalled N memories" / "👁 queued N turns for memory"）。

纪律（SPEC §6）：任何后端故障/内部异常 = WARN + 静默降级，绝不向 harness 抛出；
全异步 httpx（共享 hindsight_client）；配置全走 HINDSIGHT_* env（两包共读）。
"""

from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import logging
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

try:  # 官方 loader 以包形态加载 entry（loader.py L61-85：__package__=插件模块、
        # submodule_search_locations=插件目录）——同级模块必须相对导入。热修轮 前
        # 的绝对导入只在测试 sys.path 注入下成立，真机 install 必炸（install 修复）。
    from . import hindsight_client as _hc
except ImportError:  # 裸导入环境（pytest / smoke）：按 __file__ 同目录动态加载，
    # 复用 sys.modules 里已有实例保证与测试直接 import 的模块态（连接池/降级闩锁）一致。
    import importlib.util as _ilu
    import pathlib as _pathlib
    import sys as _sys

    _mod = _sys.modules.get("hindsight_client")
    if _mod is None:
        _spec = _ilu.spec_from_file_location(
            "hindsight_client", _pathlib.Path(__file__).resolve().parent / "hindsight_client.py"
        )
        _mod = _ilu.module_from_spec(_spec)
        _sys.modules["hindsight_client"] = _mod
        _spec.loader.exec_module(_mod)
    _hc = _mod

HindsightConfig = _hc.HindsightConfig
get_client = _hc.get_client
get_identity_resolver = _hc.get_identity_resolver
strip_query_lines = _hc.strip_query_lines
PLUGIN_VERSION = _hc.PLUGIN_VERSION
try:  # v0.1.16 自补：共享工具模块（loader 包形态相对导入）
    from . import memory_tools_impl as _mti
except ImportError:  # 平铺加载回退（tests sys.path 形态）：impl 内部双兼容自解决
    import importlib.util as _ilu2, pathlib as _pl2
    _spec2 = _ilu2.spec_from_file_location("memory_tools_impl", str(_pl2.Path(__file__).parent / "memory_tools_impl.py"))
    _mti = _ilu2.module_from_spec(_spec2); _spec2.loader.exec_module(_mti)

if TYPE_CHECKING:
    from langchain.agents.middleware.types import ModelRequest, ToolCallRequest
    from octop_harness.plugins import PluginContext

logger = logging.getLogger("octop.hindsight.auto")

_STOP = object()  # writer 队列哨兵

_MEMO_CAP = 64          # 注入 memo 上限（turn 内去重 + 预取缓存）
_MAX_BATCH_ITEMS = 32   # 单次批量 retain 的条目上限
_IMAGE_PLACEHOLDER = "<image>"  # 注入前清洗的多模态占位符
# prefetch_method → recall include 选项；entities 值必须是对象（IncludeOptions 契约，复审轮 修 422）
_INCLUDE_BY_METHOD = {"link_budget": {"entities": {}}, "paginated": {}}


def _extract_messages(state: Any) -> list[BaseMessage]:
    """Best-effort extraction of the ``messages`` list from agent state."""
    if state is None:
        return []
    if isinstance(state, dict):
        return list(state.get("messages", []) or [])
    return list(getattr(state, "messages", []) or [])


def _get_configurable(runtime: Any) -> dict[str, Any]:
    """Read the current graph run's configurable dict.

    与官方 memory.py 同名函数一致的三级优先：langgraph get_config() →
    runtime.config["configurable"] → runtime.configurable。
    """
    try:
        from langgraph.config import get_config

        config = get_config()
        if isinstance(config, dict):
            configurable = config.get("configurable")
            if isinstance(configurable, dict) and configurable:
                return configurable
    except (RuntimeError, ImportError):
        pass
    if runtime is None:
        return {}
    runtime_config = getattr(runtime, "config", None)
    if isinstance(runtime_config, dict):
        configurable = runtime_config.get("configurable")
        if isinstance(configurable, dict):
            return configurable
    configurable = getattr(runtime, "configurable", None)
    return configurable if isinstance(configurable, dict) else {}


def _message_text(msg: Any) -> str:
    """LangChain 消息 content（str / 多模态 list）→ 纯文本。"""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(p for p in parts if p)
    return str(content)


def _classify_session(configurable: dict[str, Any]) -> str:
    """会话类型识别（SPEC §4.5）→ "cron" | "subagent" | "primary"。

    # 取法钉死（Octop 侧标记约定，识别不到一律 primary）：
    #   cron:     configurable["cron_job_id"] 存在，或 thread_id/session_id
    #             以 "cron-" 前缀开头（octop gateway 对 cron 触发会话的 thread
    #             命名约定；README 同步注明）。
    #   subagent: configurable["subagent"]=True / ["parent_thread_id"] 存在 /
    #             agent_id 以 "worker-" 前缀开头（多专家 worker 命名约定）。
    """
    thread = str(configurable.get("thread_id") or "")
    session = str(configurable.get("session_id") or "")
    agent = str(configurable.get("agent_id") or "")
    if configurable.get("cron_job_id") or thread.startswith("cron-") or session.startswith("cron-"):
        return "cron"
    if (
        configurable.get("subagent") in (True, "true", "1")
        or configurable.get("parent_thread_id")
        or agent.startswith("worker-")
    ):
        return "subagent"
    return "primary"


def _capture_identity(agent_id: str, configurable: dict, cfg: HindsightConfig) -> dict:
    """capture 时点身份解析（v0.1.8）：configurable 显式位 > cfg(env/表单) 兜底 > translate。

    CT111 20:37 事故判据：显示名不能依赖 flush 线程现场翻译——capture 时点
    （网关主线程、configurable 在场）完成反查，结果入 item 供 bank/display 双消费。
    链序纪律：显式身份（configurable/cfg.agent_code、agent_name）在位即不触发
    查库翻译（v0.1.2 "env 压自动" 语义保持）。
    """
    code = str(configurable.get("agent_code") or "") or cfg.agent_code
    name = str(configurable.get("agent_name") or "") or cfg.agent_name
    if code and name:
        return {}
    t_code, t_name = get_identity_resolver().translate(str(agent_id or ""))  # v0.1.11: 模块级 _hc 绑定（L173 根因）
    out = {}
    if not code and t_code:
        out["agent_code"] = t_code
    if not name and t_name:
        out["agent_name"] = t_name
    return out


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class HindsightMiddleware(AgentMiddleware[Any, Any]):
    """Auto-recall + auto-capture + builtin-memory mirror for Hindsight REST."""

    @property
    def name(self) -> str:
        """Distinct name to avoid collision with the harness MemoryMiddleware."""
        return "HindsightAutoMemoryMiddleware"

    def __init__(self, *, config: HindsightConfig | None = None, client: Any | None = None) -> None:
        super().__init__()
        self._client = client if client is not None else get_client()
        self._config = config or getattr(self._client, "config", None) or HindsightConfig.from_env()
        self._cursors: dict[int, int] = {}  # 线程 id → before_model 消息数快照
        self._turn_counts: OrderedDict[str, int] = OrderedDict()  # m5：LRU 上限
        self._buffers: OrderedDict[str, list[str]] = OrderedDict()
        self._sessions_cap = 2048
        self._prefetched: set[str] = set()  # 已后台预取的查询 key（recall_sync=false）
        self._memo: OrderedDict[str, str] = OrderedDict()  # 查询 key → 注入块
        self._last_agent_id: str = ""  # v0.1.11：reflect 预取链身份位
        self._self_tools: Any = None  # v0.1.16 自补工具缓存（含 page_tools 联动）
        self._state_lock = threading.Lock()
        # writer：专用事件循环 + daemon 线程，承载 asyncio 队列与 atexit flush
        self._loop = asyncio.new_event_loop()
        self._queue: asyncio.Queue | None = None
        self._thread = threading.Thread(target=self._writer_main, name="hindsight-flush", daemon=True)
        self._thread.start()
        atexit.register(self._atexit_flush)  # 构造即挂，退出尽力清空队列

    # ------------------------------------------------------------------
    # 钩子（结构对齐官方 MemoryMiddleware L522/L599/L602）
    # ------------------------------------------------------------------

    def before_model(self, state: Any, runtime: Any) -> None:
        """Snapshot the message count so after_model sees only this turn."""
        try:
            self._cursors[threading.get_ident()] = len(_extract_messages(state))
        except Exception:  # pragma: no cover - 永不打断用户回合
            logger.warning("HindsightMiddleware before_model failed", exc_info=True)
        return None

    async def abefore_model(self, state: Any, runtime: Any) -> None:
        return self.before_model(state, runtime)

    def wrap_model_call(self, request: "ModelRequest", handler: Callable[["ModelRequest"], Any]) -> Any:
        """同步路径只重放 memo 中的注入块，不发网络请求。"""
        return handler(self._replay_from_memo(request))

    async def awrap_model_call(self, request: "ModelRequest", handler: Callable[["ModelRequest"], Any]) -> Any:
        """Auto-recall injection (§4.2). Never raises."""
        try:
            request = await self._inject_recall(request, runtime=None)
        except Exception:  # pragma: no cover - 永不打断用户回合
            logger.warning("HindsightMiddleware awrap_model_call failed", exc_info=True)
        # v0.1.16 路 1 自补（第七式）：注入改写点同位追加工具面，方向实证见
        # memory_tools_impl 模块头（agent.py L1698-1704/L1810-1811：插件中间件在
        # 门外层，append 进 decision 门候选池；纯闲聊轮门不裁剪 L377=全量放行）
        try:
            request = self._self_supply_tools(request)
        except Exception:  # pragma: no cover
            logger.warning("HindsightMiddleware self-supply failed", exc_info=True)
        return await handler(request)

    def after_model(self, state: Any, runtime: Any) -> None:
        """Capture + batch-retain the finished turn (§4.3). Never raises."""
        try:
            self._capture(state, runtime)
        except Exception:  # pragma: no cover
            logger.warning("HindsightMiddleware after_model failed", exc_info=True)

    async def aafter_model(self, state: Any, runtime: Any) -> None:
        self.after_model(state, runtime)

    # ------------------------------------------------------------ §4.4 镜像线

    def wrap_tool_call(self, request: "ToolCallRequest", handler: Callable[["ToolCallRequest"], Any]) -> Any:
        return handler(request)  # 同步路径不做网络镜像（镜像在 async 路径）

    async def awrap_tool_call(self, request: "ToolCallRequest", handler: Callable[["ToolCallRequest"], Any]) -> Any:
        """拦截内置 memory_save 的成功调用 → 转 retain（SPEC §4.4）。"""
        result = await handler(request)
        try:
            await self._mirror_builtin(request, result)
        except Exception:  # pragma: no cover - 镜像失败不影响工具结果
            logger.warning("HindsightMiddleware mirror failed", exc_info=True)
        return result

    async def _mirror_builtin(self, request: "ToolCallRequest", result: Any) -> None:
        cfg = self._config
        if not cfg.mirror_builtin_memory or self._client.degraded:
            return
        call = getattr(request, "tool_call", None) or {}
        if call.get("name") != "memory_save":
            return
        # 工具返回含 error 字段视为写失败，不镜像
        content = getattr(result, "content", result)
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
        if '"error"' in text[:400]:
            return
        args = call.get("args") or {}
        fact = str(args.get("content") or "").strip()
        if not fact:
            return
        topic = str(args.get("topic") or "").strip()
        fact_kind = str(args.get("kind") or "").strip()  # n1：args.kind，勿与会话分类同名
        # 会话纪律（§4.5）：镜像写入与 retain 同闸——cron 会话看 retain_cron、
        # 子专家看 retain_kanban（Hermes 语义：retain_kanban 统辖 built-in mirror）
        configurable = _get_configurable(getattr(request, "runtime", None))
        mirror_kind = _classify_session(configurable)
        if mirror_kind == "cron" and not cfg.retain_cron:
            return
        if mirror_kind == "subagent" and not cfg.retain_kanban:
            return
        agent_id = str(configurable.get("agent_id") or "default")
        bank = (self._client.bank_for_agent(
                    agent_id,
                    str(configurable.get("agent_name") or "") or cfg.agent_name or None,
                    str(configurable.get("agent_code") or "") or cfg.agent_code or None,
                ) if cfg.mirror_to_own_bank else cfg.bank_id)
        tags = list(dict.fromkeys(["mirror:octop"] + cfg.retain_tags))
        body = f"[{fact_kind}] {fact}" if fact_kind else fact  # n1：只带 args.kind
        if topic:
            body = f"({topic}) {body}"
        self._enqueue({
            "content": body,
            "context": "built-in memory mirror",
            "tags": tags,
            "bank": bank,
            "document_id": f"octop-{agent_id}-mirror",
            "timestamp": _now_iso(),
            # v0.1.10（CT111 20:58 判负根因）：mirror item 必带身份位——
            # display 同步与 busy 重试的 agent_id/name 消费面此前只对转写条目成立
            "agent_id": agent_id,
            **_capture_identity(agent_id, configurable, cfg),
        }, indicator=f"mirrored built-in memory to bank {bank}")

    # ------------------------------------------------------------------
    # §4.2 自动召回线
    # ------------------------------------------------------------------

    def _last_human_index(self, messages: list[Any]) -> int:
        for i in range(len(messages) - 1, -1, -1):
            if isinstance(messages[i], HumanMessage):
                return i
        return -1

    def _build_query(self, raw: str) -> str:
        """注入前清洗：去 <image> 占位 → strip 正则剥行 → 截断 → 拼会话上下文。"""
        cfg = self._config
        text = raw.replace(_IMAGE_PLACEHOLDER, " ")
        text = strip_query_lines(text, cfg.recall_query_strip_patterns)
        if cfg.recall_max_input_chars and len(text) > cfg.recall_max_input_chars:
            text = text[: cfg.recall_max_input_chars]
        if cfg.session_context:
            text = f"{text}\n{cfg.session_context}".strip()
        return text.strip()

    def _recall_body(self) -> dict[str, Any]:
        """recall 请求参数（budget/类型/标签/地板/tokens 按 mode）。"""
        cfg = self._config
        max_tokens = cfg.recall_max_tokens
        if cfg.recall_max_tokens_mode == "per_message" and cfg.recall_max_tokens > 1024:
            max_tokens = 1024  # per_message：均分到单条消息的份额（单查询=1024 起）
        body: dict[str, Any] = {
            "budget": cfg.budget,
            "max_tokens": max_tokens,
            "types": cfg.recall_types or None,
            "min_scores": cfg.recall_min_scores,
        }
        if cfg.recall_tags and cfg.recall_tags_match != "none":
            body["tags"] = cfg.recall_tags
            body["tags_match"] = cfg.recall_tags_match
        return {k: v for k, v in body.items() if v not in (None, [], "")}

    def _filter_results(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """客户端侧：tags_match=none（仅无标签记忆）+ exclude_tags 剔除。"""
        cfg = self._config
        if cfg.recall_tags_match == "none":
            results = [r for r in results if not (r.get("tags") or [])]
        if cfg.recall_exclude_tags:
            excl = set(cfg.recall_exclude_tags)
            results = [r for r in results if not (set(r.get("tags") or []) & excl)]
        return results

    def _render_block(self, results: list[dict[str, Any]]) -> str:
        """注入块：抬头文案 + <hindsight-memory context=...>JSON数组</...>。"""
        cfg = self._config
        rows = []
        for r in results:
            rows.append({
                "text": " ".join(str(r.get("text", "")).split()),
                "score": (r.get("scores") or {}).get("final", r.get("score")),
                "type": r.get("type"),
                "tags": r.get("tags") or [],
            })
        payload = json.dumps(rows, ensure_ascii=False)
        head = cfg.recall_prompt_preamble.strip()
        parts = ["", ""]
        if head:
            parts.append(head)
        parts.append(f'<hindsight-memory context="memories recalled for this query">\n{payload}\n</hindsight-memory>')
        return "\n".join(parts)

    async def _recall_for(self, query: str) -> tuple[str, int]:
        """按 prefetch_method 取一段注入文本 → (block, count)。"""
        cfg = self._config
        method = cfg.prefetch_method
        if method == "reflect":
            text = await self._client.reflect(
                self._reflect_bank(),
                query,
                budget=cfg.reflect_budget or cfg.budget,
                tags=cfg.reflect_tags or None, tags_match=cfg.reflect_tags_match,
            )
            if not text:
                return "", 0
            return self._render_block([{"text": text, "type": "reflect"}]), 1
        include = _INCLUDE_BY_METHOD.get(method)
        # v0.1.12 读线身份链（21:20:26/36 404 根治）：与写线同源 configurable.agent_id
        #（CTXPROBE 真形取证：graph-run model 节点 get_config() 含 agent_id=运行码；
        # v0.1.11 的 patch 因 replace 文本不匹配静默 no-op，判据纪律第四式入册）
        bank = cfg.resolve_bank(self._last_agent_id,
                                agent_name=cfg.agent_name, agent_code=cfg.agent_code)
        results = await self._client.recall(
            bank, query, include=include, **self._recall_body()
        )
        if results is None:
            return "", 0
        results = self._filter_results(results)
        return (self._render_block(results), len(results)) if results else ("", 0)

    def _reflect_bank(self) -> str:
        """reflect 预取链读库（v0.1.11）：最近 configurable 身份，缺省全局。"""
        cfg = self._config
        return cfg.resolve_bank(self._last_agent_id,
                                agent_name=cfg.agent_name, agent_code=cfg.agent_code)

    def _self_supply_tools(self, request: "ModelRequest") -> "ModelRequest":
        """按 name 幂等去重自补（门已发的实例为准）；开关关=完全回退 v0.1.15。"""
        cfg = self._config
        if not getattr(cfg, "self_supply_tools", True):
            return request
        if self._self_tools is None:
            try:
                self._self_tools = _mti.build_self_tools(cfg.page_tools)
            except Exception as exc:
                logger.warning("hindsight-auto: self-supply build failed: %s", exc)
                self._self_tools = []
        if not self._self_tools:
            return request
        def _nm(t):
            return getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else str(t))
        have = {_nm(t) for t in (list(request.tools or []))}
        missing = [t for t in self._self_tools if _nm(t) not in have]
        if not missing:
            return request
        logger.info("🧰 self-supplied %d memory tools (plugin-layer restore, gate outer)", len(missing))
        return request.override(tools=list(request.tools or []) + missing)

    async def _inject_recall(self, request: "ModelRequest", *, runtime: Any) -> "ModelRequest":
        cfg = self._config
        if self._client.degraded or not cfg.auto_recall:
            return request
        # §4.5：cron 会话默认跳召回；子专家允许召回（只读态）
        configurable = _get_configurable(getattr(request, "runtime", None))
        kind = _classify_session(configurable)
        if kind == "cron" and not cfg.recall_cron:
            return request
        messages = list(getattr(request, "messages", None) or [])
        idx = self._last_human_index(messages)
        if idx < 0:
            return request
        query = self._build_query(_message_text(messages[idx]))
        if not query:
            return request
        self._last_agent_id = str(configurable.get("agent_id") or "")
        key = hashlib.sha256(query.encode("utf-8")).hexdigest()
        with self._state_lock:
            suffix = self._memo.get(key)
        if suffix is None:
            # prefetch_waits_for_retain：首轮召回前等本地 retain 队列排空，
            # 让刚说完的话可被检索（drain 超时后照常召回）。
            if cfg.prefetch_waits_for_retain and getattr(self._client, "pending_retains", 0) > 0:
                await self._drain_queue(timeout=cfg.prefetch_retain_drain_timeout)
            # 首轮强制同步召回（Hermes 2.0.0 feat）：本协程内 await
            suffix, count = await self._recall_for(query)
            with self._state_lock:
                self._memo[key] = suffix
                self._memo.move_to_end(key)
                while len(self._memo) > _MEMO_CAP:
                    self._memo.popitem(last=False)
            # §4.6 指示器：注入时 INFO 一行 👁 计数
            if suffix and cfg.recall_indicator:
                logger.info("👁 recalled %d memories (bank=%s)", count,
                            cfg.resolve_bank(self._last_agent_id, agent_name=cfg.agent_name,
                                             agent_code=cfg.agent_code))
        if not suffix:
            return request
        return self._append_block(request, messages, suffix)

    def _replay_from_memo(self, request: "ModelRequest") -> "ModelRequest":
        """同步 wrap：只重放 memo 已有块（tool 续跑步骤零网络）。"""
        messages = list(getattr(request, "messages", None) or [])
        idx = self._last_human_index(messages)
        if idx < 0:
            return request
        key = hashlib.sha256(self._build_query(_message_text(messages[idx])).encode("utf-8")).hexdigest()
        with self._state_lock:
            suffix = self._memo.get(key, "")
        return self._append_block(request, messages, suffix) if suffix else request

    def _append_block(self, request: "ModelRequest", messages: list[Any], suffix: str) -> "ModelRequest":
        """注入姿势 = SystemMessage 追加（保持 LangChain message 类型合法）。"""
        messages.append(SystemMessage(content=suffix.lstrip("\n")))
        return request.override(messages=messages)

    # ------------------------------------------------------------------
    # §4.3 自动落库线
    # ------------------------------------------------------------------

    def _capture(self, state: Any, runtime: Any) -> None:
        cfg = self._config
        messages = _extract_messages(state)
        cursor = self._cursors.pop(threading.get_ident(), 0)
        new_messages = list(messages[cursor:]) if cursor <= len(messages) else []
        if not new_messages:
            return
        # 回合收尾 = 新增消息里最后一条无 tool_calls 的 AIMessage
        final_ai = None
        for msg in reversed(new_messages):
            if isinstance(msg, AIMessage) and not getattr(msg, "tool_calls", None):
                final_ai = msg
                break
        if final_ai is None:
            return
        assistant_text = _message_text(final_ai).strip()
        trigger_text = ""
        for i in range(min(cursor, len(messages)) - 1, -1, -1):
            if isinstance(messages[i], HumanMessage):
                trigger_text = _message_text(messages[i]).strip()
                break
        if not assistant_text or not trigger_text:
            return

        configurable = _get_configurable(runtime)
        agent_id = str(configurable.get("agent_id") or "default")
        thread_id = str(configurable.get("thread_id") or "unknown")
        key = f"{agent_id}|{thread_id}"

        # §4.5：cron 默认跳落库；子专家 retain_kanban=false 时只读（禁写）
        kind = _classify_session(configurable)
        if kind == "cron" and not cfg.retain_cron:
            return
        if kind == "subagent" and not cfg.retain_kanban:
            return
        if not cfg.auto_retain:
            return

        user_line = f"{cfg.retain_user_prefix}: {trigger_text}"
        assistant_line = f"{cfg.retain_assistant_prefix}: {assistant_text}"
        pair = f"{user_line}\n{assistant_line}"
        with self._state_lock:
            self._turn_counts[key] = self._turn_counts.get(key, 0) + 1
            count = self._turn_counts[key]
            self._turn_counts.move_to_end(key)
            self._buffers.setdefault(key, []).append(pair)
            self._buffers.move_to_end(key)
            while len(self._turn_counts) > self._sessions_cap:  # 长驻 gateway 防泄漏
                old_key, _ = self._turn_counts.popitem(last=False)
                self._buffers.pop(old_key, None)
            due = count % max(1, int(cfg.retain_every_n)) == 0
            batch = self._buffers.pop(key, []) if due else None
        if batch:
            item = {
                "content": "\n\n".join(batch),
                "context": cfg.retain_context.format(agent_id=agent_id, thread_id=thread_id, n=len(batch)),
                "tags": list(cfg.retain_tags),
                "document_id": f"octop-{agent_id}-{thread_id}",
                "timestamp": _now_iso(),
                # v0.1.2 身份随队 + v0.1.8 capture 时点反查补全（发3 真机判据）
                "agent_id": agent_id,
                "agent_name": str(configurable.get("agent_name") or ""),
                "agent_code": str(configurable.get("agent_code") or ""),
                **_capture_identity(agent_id, configurable, cfg),
            }
            if cfg.retain_strategy:
                item["strategy"] = cfg.retain_strategy
            if cfg.retain_source:
                item["metadata"] = {"source": cfg.retain_source}
            if cfg.observation_scopes in ("per_tag", "combined", "all_combinations", "shared"):
                item["observation_scopes"] = cfg.observation_scopes
            if cfg.retain_async:
                # fire-and-forget 入队；§4.6 指示器
                self._enqueue(item, indicator=f"queued {count} turns for memory" if cfg.retain_indicator else "")
                # recall_sync=false 时的后台预取：用刚落库的这轮文本做下轮候选
                # （真实下轮 query 未知，预取仅热缓存：memo key 用当前 query 哈希，
                #  下轮文本不同即自然失效，不产生错误注入）
                self._spawn_prefetch(trigger_text)
            else:
                # retain_async=false：同步落库（投递到 writer loop 并等待）
                fut = self._submit_sync(item)
                if fut is not None:
                    try:
                        fut.result(timeout=cfg.prefetch_retain_drain_timeout + 5)
                    except Exception:
                        logger.warning("hindsight-auto: sync retain failed", exc_info=True)
                if cfg.retain_indicator:
                    logger.info("👁 queued %d turns for memory (sync)", count)

    def _spawn_prefetch(self, trigger_text: str) -> None:
        """recall_sync=false：后台预热下一轮召回缓存（prefetch cache）。"""
        cfg = self._config
        if cfg.recall_sync:
            return
        query = self._build_query(trigger_text)
        if not query:
            return
        key = hashlib.sha256(query.encode("utf-8")).hexdigest()
        with self._state_lock:
            if key in self._prefetched:
                return
            self._prefetched.add(key)
            if len(self._prefetched) > _MEMO_CAP:
                self._prefetched.pop()

        async def _run() -> None:
            try:
                # prefetch_waits_for_retain：等本地队列排空（刚 retain 的内容可见）
                if cfg.prefetch_waits_for_retain:
                    await self._drain_queue(timeout=cfg.prefetch_retain_drain_timeout)
                suffix, _ = await self._recall_for(query)
                with self._state_lock:
                    self._memo[key] = suffix
                    self._memo.move_to_end(key)
            except Exception:  # pragma: no cover
                pass

        try:
            if not self._loop.is_closed():
                asyncio.run_coroutine_threadsafe(_run(), self._loop)
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------
    # 队列 + writer 线程（§4.3：asyncio 队列 / fire-and-forget / atexit flush）
    # ------------------------------------------------------------------

    def _enqueue(self, item: dict[str, Any], *, indicator: str = "") -> None:
        """从任意线程安全投递 retain 项；失败 WARN 丢弃（fire-and-forget）。"""
        try:
            if self._loop.is_closed() or self._queue is None:
                logger.warning("hindsight-auto: writer closed, dropping retain item")
                return
            self._loop.call_soon_threadsafe(self._queue.put_nowait, item)
            # n2：无显式 bank 的转写条目 flush 时扇出 write_banks，入队按库数计账
            fanout = (len(self._identity_banks(item)) if not item.get("bank") else 1)
            self._client.pending_retains = getattr(self._client, "pending_retains", 0) + fanout
            if indicator:
                logger.info("👁 %s", indicator)
        except Exception:
            logger.warning("hindsight-auto: enqueue failed", exc_info=True)

    def _identity_banks(self, item: dict[str, Any]) -> list[str]:
        """转写条目的写面库列表（v0.1.2）：code/name 条目值 > cfg 环境值。"""
        cfg = self._config
        # v0.1.3 链：条目值（configurable/注入）> cfg（env/表单）> 行号自动翻译
        #（resolve_bank 内部完成：agent_id 纯数字行号且 code/name 皆空时）
        return cfg.write_banks(
            agent_id=item.get("agent_id"),
            agent_name=item.get("agent_name") or cfg.agent_name,
            agent_code=item.get("agent_code") or cfg.agent_code,
        )

    def _display_for(self, item: dict[str, Any]) -> str:
        """卡片显示名（真名优先；v0.1.3 行号自动翻译兜底，运行码不上卡片）。"""
        # v0.1.8：item.agent_name 已含 capture 时点反查值；flush 侧零翻译依赖
        return str(item.get("agent_name") or self._config.agent_name or "")

    def _translate_identity(self, item: dict[str, Any]) -> tuple[str, str]:
        """行号→(code,name) 自动翻译（resolver 单例，失败=空元组）。"""
        return get_identity_resolver().translate(str(item.get("agent_id") or ""))

    async def _sync_display_names(self, banks: list[str], items: list[dict[str, Any]]) -> None:
        """写成功后同步 bank 卡片显示名（失败仅 WARN，不阻断）。

        v0.1.9（CT111 20:49 生产形态取证）：capture/flush 时点显示名为空多为
        网关自库 WAL 写锁竞态（busy），非永久缺失——空名时投递延迟重试任务
        （5s x3 次，writer loop 内），每次重试重新 translate（resolver 负缓存
        ts=0 即重查语义在位）。
        """
        display = next((self._display_for(i) for i in items if self._display_for(i)), "")
        agent_id = next((str(i.get("agent_id") or "") for i in items if i.get("agent_id")), "")
        for bank in banks:
            try:
                if display:
                    await self._client.sync_display_name(bank, display)
                elif agent_id:
                    self._schedule_display_retry(bank, agent_id)
            except Exception:  # pragma: no cover
                pass

    def _schedule_display_retry(self, bank: str, agent_id: str, attempts: int = 3,
                                interval: float = 5.0) -> None:
        """延迟重试显示名同步（writer loop 任务，5s 步进，全静默）。"""

        async def _retry() -> None:
            for i in range(attempts):
                await asyncio.sleep(interval)
                name = get_identity_resolver().translate(agent_id)[1]
                if not name:
                    continue
                try:
                    if await self._client.sync_display_name(bank, name):
                        logger.info("hindsight-auto: display_name synced on retry %d (bank=%s)", i + 1, bank)
                        return
                except Exception:
                    return

        try:
            if not self._loop.is_closed():
                self._loop.call_soon_threadsafe(
                    lambda: self._loop.create_task(_retry()) if self._queue is not None else None
                )
        except Exception:  # pragma: no cover
            pass

    def _submit_sync(self, item: dict[str, Any]) -> Any:
        """retain_async=false：投递协程到 writer loop 并返回 concurrent Future。"""
        try:
            if self._loop.is_closed():
                return None
            return asyncio.run_coroutine_threadsafe(self._flush_items([item]), self._loop)
        except Exception:
            logger.warning("hindsight-auto: sync submit failed", exc_info=True)
            return None

    async def _drain_queue(self, *, timeout: float) -> None:
        """等待本地队列排空（prefetch_waits_for_retain 的等价实现）。"""
        deadline = asyncio.get_running_loop().time() + timeout
        while getattr(self._client, "pending_retains", 0) > 0:
            if asyncio.get_running_loop().time() > deadline:
                logger.warning("hindsight-auto: retain drain timed out after %.1fs, recalling anyway", timeout)
                return
            await asyncio.sleep(0.1)

    def _writer_main(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._queue = asyncio.Queue()
        try:
            self._loop.run_until_complete(self._writer_shutdown())
        except Exception:  # pragma: no cover
            logger.warning("hindsight-auto writer crashed", exc_info=True)
        finally:
            try:
                aclose = getattr(self._client, "aclose", None)
                if aclose is not None:
                    self._loop.run_until_complete(aclose())
            except Exception:
                pass
            self._loop.close()

    async def _drain_forever(self) -> None:
        while True:
            item = await self._queue.get()  # type: ignore[union-attr]
            if item is _STOP:
                return
            batch = [item]
            while len(batch) < _MAX_BATCH_ITEMS:
                try:
                    nxt = self._queue.get_nowait()  # type: ignore[union-attr]
                except asyncio.QueueEmpty:
                    break
                if nxt is _STOP:
                    await self._flush_items(batch)
                    return
                batch.append(nxt)
            await self._flush_items(batch)

    async def _writer_shutdown(self) -> None:
        """退出前取消残留的预取任务（fire-and-forget 清理，防 pending 告警）。"""
        try:
            await self._drain_forever()
        finally:
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in tasks:
                t.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _flush_items(self, batch: list[dict[str, Any]]) -> None:
        """按 bank 分组批量 retain；整批失败 1s 后重试 1 次；仍败 WARN 丢弃（逐库尽力而为）。

        每完成一组扣减 pending_retains（prefetch_waits_for_retain 的计账）。
        """
        by_bank: dict[str, list[dict[str, Any]]] = {}
        for item in batch:
            # 显式 bank（镜像线）单点投递；转写条目扇出「模板解析后主库 + additional」
            explicit = item.pop("bank", None)
            banks = [explicit] if explicit else self._identity_banks(item)
            for bank in banks:
                by_bank.setdefault(bank, []).append(item)
        for bank, items in by_bank.items():
            ok = await self._flush_group(bank, items)
            if not ok:
                await asyncio.sleep(1.0)  # retain_async 语义：失败 1s 重试 1 次
                ok = await self._flush_group(bank, items)
            if not ok:
                logger.warning("hindsight-auto: retain batch dropped (%d items, bank=%s)", len(items), bank)
            else:
                await self._sync_display_names([bank], items)  # v0.1.2 机读 id + 人读名
            self._client.pending_retains = max(0, getattr(self._client, "pending_retains", 0) - len(items))

    async def _flush_group(self, bank: str, items: list[dict[str, Any]]) -> bool:
        return await self._client.retain_batch(bank, items, async_=self._config.retain_async)

    def _atexit_flush(self) -> None:
        """进程退出尽力清空队列：5s 超时放弃并 WARN（SPEC §4.3）。"""
        if not self._thread.is_alive() or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, _STOP)
        except Exception:
            return
        self._thread.join(timeout=5.0)
        if self._thread.is_alive():
            logger.warning("hindsight-auto: atexit flush timed out after 5s, memories may be lost")


def _attach_journal_handler() -> None:
    """观测面根治（v0.1.10 判据2）：octop.service 宿主未给 octop.* 树配 handler，
    INFO 在 root 无 handler 环境被丢弃（19:02/20:58 WARNING 可见=lastResort 兜底）。
    插件自持 stdout handler 挂 `octop.hindsight` 传播根，幂等（已有 handler 不重复挂）。
    """
    root = logging.getLogger("octop.hindsight")
    if not any(getattr(h, "name", "") == "hindsight-stdout" for h in root.handlers):
        import sys
        h = logging.StreamHandler(sys.stdout)
        h.name = "hindsight-stdout"
        h.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        root.addHandler(h)
        root.setLevel(logging.INFO)


def setup(ctx: "PluginContext") -> None:
    """注册自动记忆中间件（kind: hook 入口，priority=60 见 SPEC §1）。"""
    _attach_journal_handler()
    cfg = HindsightConfig.from_env()
    logger.info("hindsight-auto loaded %s: indicators recall=%s retain=%s self_supply_tools=%s",
                PLUGIN_VERSION, cfg.recall_indicator, cfg.retain_indicator, cfg.self_supply_tools)
    ctx.middleware(HindsightMiddleware(), priority=60)
