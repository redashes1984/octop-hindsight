"""hindsight-tools — Octop 标准工具插件：显式读写 Hindsight 长期记忆（SPEC §4.1，6 工具全量）。

工具面：memory_retain / memory_recall / memory_reflect / memory_pages_list /
memory_page_create / memory_bank_stats。返回统一 JSON 字符串。
所有工具带 config_fields 表单（api_url/bank_id/budget/tags，留空继承 env）。
page 两工具受 HINDSIGHT_PAGE_TOOLS / HINDSIGHT_PAGE_CREATE_TOOL 门控
（默认 on/off，读配置决定注册）；HINDSIGHT_MEMORY_MODE=context 时本包不注册
任何工具（注入-only 模式，等价 Hermes memory_mode 两态）。
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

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
parse_tags = _hc.parse_tags
PLUGIN_VERSION = _hc.PLUGIN_VERSION

if TYPE_CHECKING:
    from octop_harness.plugins import PluginContext

logger = logging.getLogger("octop.hindsight.tools")

try:  # get_tool_config 读当前 Agent 保存的表单值（不是模型调用参数）
    from octop_harness.plugins import get_tool_config
except ImportError:  # 独立测试环境兜底
    def get_tool_config(tool_name: str) -> dict[str, Any] | None:
        return None


def _current_agent_id() -> str:
    """当前 Agent 上下文 id（observability logging scope；CLI/测试环境取不到=空串）。"""
    try:
        from octop_harness.observability.logging import current_log_agent_id

        return str(current_log_agent_id() or "")
    except Exception:
        return ""


def _current_agent_name() -> str:
    """Agent 显示名（v0.1.2）：表单 agent_name 字段 > env HINDSIGHT_AGENT_NAME。

    取证（Octop 1.0.3b12 CT111）：observability.logging 仅导出
    current_log_agent_id（logging.py L96/L237，无 name/code contextvar）；
    gateway configurable 注入面（infra/gateway/process/harness_request.py
    L510-525）无身份字段 → 官方注入点缺位，表单/环境为插件层合法来源。
    """
    return str(_raw_config("memory_retain").get("agent_name") or "")


def _current_agent_code() -> str:
    """Agent 运行码（v0.1.2 {agent_code} 主源）：表单 agent_code > env HINDSIGHT_AGENT_CODE。

    行号禁入：API 的 "id"=行号（api/routers/agents.py L219），运行码= "agent_id"
    字段（L220，DB agents.agent_id 实测 56XNNC/S376V5/TF4G7D）。
    """
    return str(_raw_config("memory_retain").get("agent_code") or "")


def _raw_config(tool_name: str) -> dict[str, Any]:
    """当前 Agent 的表单原始值（api_url/bank_id/budget/tags；留空继承 env）。"""
    return get_tool_config(tool_name) or {}


def _config_for(tool_name: str) -> HindsightConfig:
    """合并表单覆盖与环境配置（表单留空字段自动继承 env）。"""
    return HindsightConfig.from_env(_raw_config(tool_name))


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _degraded_payload(client: Any, bank_key: str = "banks") -> dict[str, Any]:
    """v0.1.15 第六式：异常映射单点分类器（状态码语义守恒，文案不跨层折叠）。
    business 4xx（404 bank not found 等）→ 后端 detail 原文透传（自证可诊断）；
    auth/transport/circuit → "memory backend unavailable" + circuit 元数据（v0.1.13 面）。"""
    payload: dict[str, Any] = {"ok": False, "error": "memory backend unavailable"}
    lf = getattr(client, "last_failure", None)
    if lf:
        kind, detail = lf
        if kind == "business" and detail:
            payload["error"] = detail
            return payload
        payload["error"] = f"memory backend unavailable ({kind})"
    meta = getattr(client, "circuit_meta", None)
    if callable(meta):
        m = meta()
        if m:
            payload["circuit"] = m
    return payload


# ------------------------------------------------------------------ 记忆读写

async def memory_retain(
    content: str,
    context: str | None = None,
    tags: list[str] | None = None,
    timestamp: str | None = None,
    occurred_at: str | None = None,
) -> str:
    """Store information to Hindsight long-term memory (facts extracted server-side).

    Args:
        content: The information to store（要记住的内容）.
        context: Short label, e.g. 'user preference'（简短标签，可选）.
        tags: Extra tags, merged with retain_tags config, not replacing（与全局
            标签合并）.
        timestamp: ISO event time（事件时间，可选）.
        occurred_at: ISO time the event actually happened（事件实际发生时间，可选）.

    Returns:
        JSON: {"ok": true, "bank": ...} / {"ok": false, "error": ...}.
    """
    if not content or not content.strip():
        return _json({"ok": False, "error": "content is empty"})
    cfg = _config_for("memory_retain")
    client = get_client(_raw_config("memory_retain"))  # M3：表单 api_url/api_key 决定实例
    merged = list(dict.fromkeys(cfg.retain_tags + parse_tags(tags)))
    metadata = {"source": cfg.retain_source} if cfg.retain_source else None
    scopes = cfg.observation_scopes if cfg.observation_scopes in (
        "per_tag", "combined", "all_combinations", "shared",
    ) else None
    # v0.1.4 分库链：表单 bank_id > BANK_ID_TEMPLATE 展开（agent 上下文可得时）> 全局
    banks = cfg.write_banks(agent_id=_current_agent_id(),
                            explicit=_raw_config("memory_retain").get("bank_id"),
                            agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code)
    ok_banks = []
    for bank in banks:
        if await client.retain(
            bank,
            content=content.strip(),
            context=(context or "").strip() or None,
            tags=merged,
            timestamp=(timestamp or "").strip() or None,
            occurred_at=(occurred_at or "").strip() or None,
            metadata=metadata,
            strategy=cfg.retain_strategy or None,
            observation_scopes=scopes,
        ):
            ok_banks.append(bank)
    if ok_banks:
        display = _current_agent_name() or cfg.agent_name
        if not display:  # v0.1.3 零配置：行号自动翻译的显示名兜底
            display = get_identity_resolver().translate(_current_agent_id())[1]
        for bank in ok_banks:
            await client.sync_display_name(bank, display)  # v0.1.2 卡片可读名（失败静默）
        return _json({"ok": True, "banks": ok_banks, "stored": True})
    return _json({**_degraded_payload(client), "banks": banks})


async def memory_recall(query: str, limit: int = 10, tags: list[str] | None = None, budget: str | None = None) -> str:
    """Search long-term memory; relevance-ranked results (semantic+keyword+graph+rerank).

    Args:
        query: What to search for（检索问题）.
        limit: Max results 1-50 (default 10)（返回条数）.
        tags: Filter tags, default inherits recall_tags config（覆盖全局召回标签）.
        budget: low/mid/high, default inherits config（召回预算覆盖）.

    Returns:
        JSON: {"ok": true, "results": [{"text","score","tags",...}], ...}.
    """
    if not query or not query.strip():
        return _json({"ok": False, "error": "query is empty", "results": []})
    cfg = _config_for("memory_recall")
    client = get_client(_raw_config("memory_recall"))
    try:
        n = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        n = 10
    eff_budget = (budget or "").strip() or cfg.budget
    eff_tags = parse_tags(tags) or (cfg.recall_tags or None)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    any_ok = False
    for bank in cfg.read_banks(agent_id=_current_agent_id(),
                               explicit=_raw_config("memory_recall").get("bank_id"),
                               agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code):
        part = await client.recall(
            bank,
            query.strip(),
            budget=eff_budget,
            max_tokens=cfg.recall_max_tokens,
            tags=eff_tags,
            tags_match=cfg.recall_tags_match,
            min_scores=cfg.recall_min_scores,
            types=cfg.recall_types or None,
        )
        if part is None:
            continue
        any_ok = True
        for r in part:
            text = str(r.get("text") or "")
            if text and text not in seen:  # 跨库按文本去重（Hermes _dedupe 同语义）
                seen.add(text)
                results.append(r)
    if not any_ok:
        return _json({**_degraded_payload(client), "results": []})
    # 客户端排除标签：带任一排除标签的记忆从结果剔除（留库不删）
    if cfg.recall_exclude_tags:
        results = [r for r in results if not set(r.get("tags") or []) & set(cfg.recall_exclude_tags)]
    out = []
    for r in results[:n]:
        scores = r.get("scores") if isinstance(r.get("scores"), dict) else {}
        out.append({
            "text": r.get("text"),
            "score": scores.get("final", r.get("score")),
            "tags": r.get("tags") or [],
            "type": r.get("type"),
        })
    banks_read = cfg.read_banks(agent_id=_current_agent_id(),
                                explicit=_raw_config("memory_recall").get("bank_id"),
                                agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code)
    return _json({"ok": True, "banks": banks_read, "budget": eff_budget, "results": out})


async def memory_reflect(query: str, context_budget: int | None = None, audit: bool = False) -> str:
    """Synthesize a reasoned answer across all stored memories (slow, 90s, 429-backoff).

    Args:
        query: The question to reflect on（反思问题）.
        context_budget: Max tokens for the synthesis context（合成上下文预算，可选）.
        audit: Include server-side trace/audit fields when available（返回审计信息）.

    Returns:
        JSON: {"ok": true, "text": markdown, ...}.
    """
    if not query or not query.strip():
        return _json({"ok": False, "error": "query is empty"})
    cfg = _config_for("memory_reflect")
    client = get_client(_raw_config("memory_reflect"))
    try:
        cb = int(context_budget) if context_budget else cfg.recall_max_tokens
    except (TypeError, ValueError):
        cb = cfg.recall_max_tokens
    eff_budget = cfg.reflect_budget or cfg.budget
    bank = cfg.resolve_bank(_current_agent_id(), _raw_config("memory_reflect").get("bank_id"), agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code)
    text = await client.reflect(
        bank, query.strip(),
        budget=eff_budget, max_tokens=cb,
        tags=cfg.reflect_tags or None, tags_match=cfg.reflect_tags_match,
    )
    if not text:
        p = _degraded_payload(client); p["text"] = ""
        return _json(p)
    payload: dict[str, Any] = {"ok": True, "bank": bank, "text": text}
    if audit:
        # m7：v1.3.2 /reflect 响应仅 {text}；审计=回显本次调用参数
        payload["audit"] = {"bank": cfg.bank_id, "budget": eff_budget, "max_tokens": cb,
                            "tags": cfg.reflect_tags, "tags_match": cfg.reflect_tags_match}
    return _json(payload)


# ------------------------------------------------------------------ 页面工具

async def memory_pages_list(query: str | None = None, limit: int = 10,
                          bank: str | None = None) -> str:
    """List Hindsight pages (documents the server writes from memory).

    Args:
        query: Optional search text; without it the page tree is listed（带词走
            搜索，不带词列树）.
        limit: Max pages (1-20, default 10).

    Returns:
        JSON: {"ok": true, "pages": [{"name","id","tags","description"}, ...]}.
    """
    cfg = _config_for("memory_pages_list")
    client = get_client(_raw_config("memory_pages_list"))
    _raw = _raw_config("memory_pages_list")
    _bk = (bank or "").strip() or _raw.get("bank_id")
    try:
        want = max(1, min(int(limit), 20))
    except (TypeError, ValueError):
        want = 5
    pages: list[dict[str, Any]] = []
    if query and query.strip():
        bank = cfg.resolve_bank(_current_agent_id(), _bk, agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code)
        results = await client.pages_search(bank, query.strip(), limit=want)
        if results is None:
            return _json({"ok": False, "error": "memory backend unavailable", "pages": []})
        for p in results:
            pages.append({"name": p.get("name"), "id": p.get("id") or p.get("page_id"),
                          "snippet": (p.get("snippet") or "")[:200], "tags": p.get("tags") or []})
    else:
        roots = await client.pages_tree(cfg.resolve_bank(_current_agent_id(), _bk, agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code))
        if roots is None:
            return _json({"ok": False, "error": "memory backend unavailable", "pages": []})

        def _walk(nodes: list[dict]) -> None:
            for nd in nodes:
                if nd.get("kind") == "page" or nd.get("mental_model_id"):
                    pages.append({"name": nd.get("name"), "id": nd.get("mental_model_id") or nd.get("id"),
                                  "description": (nd.get("description") or "")[:200], "tags": nd.get("tags") or []})
                _walk(nd.get("children") or [])

        _walk(roots)
        pages = pages[:want]
    return _json({"ok": True, "bank": cfg.bank_id, "pages": pages})


async def memory_page_create(title: str, content: str, tags: list[str] | None = None) -> str:
    """Create a page Hindsight writes from memory and keeps refreshed on its own.

    页面每次刷新都消耗模型调用——仅在用户明确要求建页时调用。

    Args:
        title: Short page title（页面标题）.
        content: The question the page answers, re-asked every refresh（页面要
            持续回答的问题）.
        tags: Optional tags（页面标签）.

    Returns:
        JSON: {"ok": true, "page_id": ...} / {"ok": false, ...}.
    """
    if not str(title or "").strip() or not str(content or "").strip():
        return _json({"ok": False, "error": "title and content are required"})
    cfg = _config_for("memory_page_create")
    client = get_client(_raw_config("memory_page_create"))
    bank = cfg.resolve_bank(_current_agent_id(), _raw_config("memory_page_create").get("bank_id"), agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code)
    data = await client.page_create(
        bank, name=title.strip(), source_query=content.strip(), tags=parse_tags(tags) or None
    )
    if data:
        return _json({"ok": True, "bank": cfg.bank_id, "page_id": data.get("page_id"),
                      "mental_model_id": data.get("mental_model_id")})
    return _json({"ok": False, "error": "page creation failed (backend unavailable)"})


async def memory_bank_stats(bank: str | None = None) -> str:
    """Report Hindsight bank size/activity stats (nodes, links, pending ops).

    Args:
        bank: 可选，显式 bank id（跨库只读面，v0.1.14：零参工具=模型序列化
              随机性陷阱——null args 需 pydantic 默认路径有落点）。留空=按
              身份链解析。
    Returns:
        JSON: {"ok": true, "stats": {...}} — 最小可见性集，对应 Hermes dashboard 侧.
    """
    cfg = _config_for("memory_bank_stats")
    client = get_client(_raw_config("memory_bank_stats"))
    _raw = _raw_config("memory_bank_stats")
    _bk = (bank or "").strip() or _raw.get("bank_id")
    data = await client.stats(cfg.resolve_bank(_current_agent_id(), _bk, agent_name=_current_agent_name() or cfg.agent_name, agent_code=_current_agent_code() or cfg.agent_code))
    if data is None:
        return _json(_degraded_payload(client))
    keep = ("bank_id", "total_nodes", "total_links", "total_documents", "nodes_by_fact_type",
            "pending_operations", "failed_operations", "last_memory_write_at", "total_observations")
    return _json({"ok": True, "stats": {k: data.get(k) for k in keep if k in data}})


# ------------------------------------------------------------------ 入口

# 表单字段：留空 = 继承 env（SPEC §4.1 末行）
_CONFIG_FIELDS = [
    {"name": "api_url", "type": "text", "label": "API URL", "required": False,
     "placeholder": "https://api.hindsight.ai", "helpKey": "留空继承 HINDSIGHT_API_URL"},
    {"name": "bank_id", "type": "text", "label": "Bank ID", "required": False, "placeholder": "octop",
     "helpKey": "留空继承 HINDSIGHT_BANK_ID"},
    {"name": "budget", "type": "text", "label": "Recall budget", "required": False, "placeholder": "mid",
     "helpKey": "low/mid/high；留空继承 HINDSIGHT_BUDGET"},
    {"name": "tags", "type": "text", "label": "Retain tags", "required": False, "placeholder": "octop",
     "helpKey": "逗号分隔；留空继承 HINDSIGHT_RETAIN_TAGS"},
    {"name": "agent_code", "type": "text", "label": "Agent runtime code", "required": False,
     "placeholder": "56XNNC", "helpKey": "运行码（专家卡片 6 位码），进 {agent_code} 模板；留空继承 HINDSIGHT_AGENT_CODE"},
    {"name": "agent_name", "type": "text", "label": "Agent display name", "required": False,
     "placeholder": "卡帕西知识库专家", "helpKey": "显示名，进 {agent_name} 模板并同步 bank 卡片名；留空继承 HINDSIGHT_AGENT_NAME"},
]

# 工具名 → (函数, description)。description 给模型读：英文 + 中文示例
_TOOLS: list[tuple[str, Any, str]] = [
    ("memory_retain", memory_retain,
     "Store information to long-term memory (Hindsight). The backend extracts structured "
     "facts, resolves entities, indexes for retrieval. 例：memory_retain(content='用户偏好深色主题', context='user preference')"),
    ("memory_recall", memory_recall,
     "Search long-term memory; relevance-ranked results via semantic+keyword+entity-graph+reranker. "
     "例：memory_recall(query='用户对主题的偏好', limit=5)"),
    ("memory_reflect", memory_reflect,
     "Synthesize a reasoned answer across all stored memories (slow call). "
     "例：memory_reflect(query='主题偏好的历史变化')"),
]

_PAGES_TOOLS: list[tuple[str, Any, str]] = [
    ("memory_pages_list", memory_pages_list,
     "List the bank's pages (living documents Hindsight writes from memory). "
     "例：memory_pages_list(query='renovation')"),
    ("memory_page_create", memory_page_create,
     "Create a page Hindsight keeps up to date; every page costs model calls per refresh, "
     "create ONLY on explicit user request. 例：memory_page_create(title='房改进度', "
     "content='房改当前状态与未决事项？')"),
]

_STATS_TOOLS: list[tuple[str, Any, str]] = [
    ("memory_bank_stats", memory_bank_stats,
     "Report long-term memory bank stats (node/link/op counts). 例：memory_bank_stats()"),
]


def setup(ctx: "PluginContext") -> None:
    """注册工具面（kind: tool 入口）。门控：memory_mode / page_tools / page_create_tool。"""
    _ = get_identity_resolver  # v0.1.10 修复：必须走模块级 _hc 绑定（函数级绝对 import 在官方 loader 包形态下炸）
    root = logging.getLogger("octop.hindsight")
    if not any(getattr(h, "name", "") == "hindsight-stdout" for h in root.handlers):
        import sys as _sys
        h = logging.StreamHandler(_sys.stdout)
        h.name = "hindsight-stdout"
        h.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        root.addHandler(h)
        root.setLevel(logging.INFO)
    cfg = HindsightConfig.from_env()
    logger.info("hindsight-tools loaded %s: memory_mode=%s page_tools=%s",
                PLUGIN_VERSION, cfg.memory_mode, cfg.page_tools)
    if cfg.memory_mode == "context":
        # context 态 = 仅自动注入、无显式工具（hindsight-auto 负责注入）
        logger.info("hindsight-tools: memory_mode=context, registering no tools")
        return
    for name, fn, desc in _TOOLS + _STATS_TOOLS:
        import inspect as _insp
        if len(_insp.signature(fn).parameters) == 0:
            raise ValueError(f"零参工具禁令（v0.1.14 判据纪律第五式）：{name} 裸零参，args=null 序列化陷阱")
        ctx.tool(name, fn, description=desc, config_fields=list(_CONFIG_FIELDS))
    if cfg.page_tools:
        for name, fn, desc in _PAGES_TOOLS:
            if name == "memory_page_create" and not cfg.page_create_tool:
                continue  # 建页默认关（每页刷新消耗模型调用）
            ctx.tool(name, fn, description=desc, config_fields=list(_CONFIG_FIELDS))
