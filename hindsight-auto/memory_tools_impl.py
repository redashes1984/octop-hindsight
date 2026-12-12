"""hindsight tools 面共享实现（v0.1.16 路 1）：与 hindsight-tools 包同源的工具函数。

auto 包自补（self-supply）= 官方中间件 API 内重建 6 工具 StructuredTool，绕开
平台决策门对长尾的逐轮裁剪（第七式：门是平台的，工具面是自己的）。
次序实证（agent.py L1698-1704 docstring + L1810-1811 chain.extend(cfg.middleware)
位于 decision 段之前 = 插件中间件在门外层）：我们的 append 在请求进入 decision
门之前完成，门对含 memory_* 的候选池照常打分裁剪——纯闲聊轮（门未 scoring，
_TurnFilter.tools=None L377 全放行）5 工具常驻；命中工具意图的轮 memory_* 因
字面/语义评分在面。工具包行为不变（tools 包 main.py 独立注册路径零改动）。
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

try:  # loader 包形态
    from .hindsight_client import (
        HindsightConfig,
        PLUGIN_VERSION,
        get_client,
        get_identity_resolver,
        parse_tags,
    )
except ImportError:  # tests sys.path 平铺形态
    from hindsight_client import (
        HindsightConfig,
        PLUGIN_VERSION,
        get_client,
        get_identity_resolver,
        parse_tags,
    )

if TYPE_CHECKING:  # pragma: no cover
    pass

logger = logging.getLogger("octop.hindsight.tools")

try:  # 表单值读取（平台全局注册面：与 tools 包同名同 config_fields，共享一份表单）
    from octop_harness.plugins import get_tool_config
except ImportError:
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


# 自补工具面构建（StructuredTool 惰性，langchain 为 harness 依赖）
TOOL_DESCRIPTIONS: dict[str, str] = {
    "memory_retain": "Store information to long-term memory (Hindsight). The backend extracts structured facts, resolves entities, indexes for retrieval. 例：memory_retain(content='用户偏好深色主题', context='user preference')",
    "memory_recall": "Search long-term memory; relevance-ranked results via semantic+keyword+entity-graph+reranker. 例：memory_recall(query='用户对主题的偏好', limit=5)",
    "memory_reflect": "Synthesize a reasoned answer across all stored memories (slow call). 例：memory_reflect(query='主题偏好的历史变化')",
    "memory_pages_list": "List the bank's pages (living documents Hindsight writes from memory). 例：memory_pages_list(query='renovation')",
    "memory_page_create": "Create a page Hindsight keeps up to date; every page costs model calls per refresh, create ONLY on explicit user request. 例：memory_page_create(title='房改进度', content='房改当前状态与未决事项？')",
    "memory_bank_stats": "Report long-term memory bank stats (node/link/op counts). 例：memory_bank_stats()",
}


def build_self_tools(page_tools: bool = True) -> list:
    """构建自补 StructuredTool 集（5 常驻 + page_create 随开关，判据 4）。"""
    from langchain_core.tools import StructuredTool
    pairs = [(memory_retain, "memory_retain"), (memory_recall, "memory_recall"),
             (memory_reflect, "memory_reflect"), (memory_pages_list, "memory_pages_list"),
             (memory_bank_stats, "memory_bank_stats")]
    if page_tools:
        pairs.insert(4, (memory_page_create, "memory_page_create"))
    return [StructuredTool.from_function(coroutine=fn, name=name,
                                         description=TOOL_DESCRIPTIONS[name])
            for fn, name in pairs]
