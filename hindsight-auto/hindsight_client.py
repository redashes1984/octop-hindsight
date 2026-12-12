"""Hindsight REST 客户端（tested against Hindsight API 1.3.2）—— hindsight-tools / hindsight-auto 共享代码。

插件包是独立 ZIP、互不可见，两包各携带一份完全相同的本模块（sha256 一致），
由构建脚本从 hindsight-tools 复制同步（源头唯一，分发两份）。

契约来源：对目标后端 openapi + curl 实测核对（自托管 1.3.2 与官方云同 v1 路由）：
- retain: POST /v1/default/banks/{bank}/memories
    body {"items":[MemoryItem], "async": bool}；MemoryItem 含 content/context/
    tags/document_id/timestamp/occurred_at/metadata/observation_scopes/strategy/
    update_mode。SPEC §3 的单对象摆法实测 422（缺 items），已按真实 items 形态
    实现；SPEC §3 的 /memories/batch 端点不存在，批量走同一 items 数组。
- recall: POST .../memories/recall body {query,budget,max_tokens,tags,tags_match,
    min_scores{semantic,keyword},types,include} → {results:[{text,type,tags,
    scores{final,reranker,semantic,keyword},...}],...}
- reflect: POST .../reflect body {query,budget,max_tokens,context,tags,tags_match}
    → {text: markdown}
- pages: GET .../pages/search?q=&limit= / GET .../pages/tree?detail=basic
    / POST .../pages {name,source_query,tags}（创建，201）
- stats: GET /v1/default/banks/{bank}/stats
- health: GET /health

设计纪律（SPEC §6）：全异步 httpx 单例；超时 连接5s/retain10s/recall15s/reflect90s；
任何后端故障 = 静默降级 + logging.warning，绝不向 harness 抛异常；401/403 →
无记忆模式（degraded 短路）；配置优先级 config_fields > env > 默认值；IP 只作
env 默认值出现一次。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger("octop.hindsight")

# ---------------------------------------------------------------- 默认值

ENV = "HINDSIGHT_"  # 全部配置键共用前缀
DEFAULT_API_URL = "https://api.hindsight.ai"  # 官方云默认（SPEC §5 发行口径）；自托管用 HINDSIGHT_API_URL 显式覆盖
DEFAULT_BANK_ID = "octop"
DEFAULT_BANK_ID_TEMPLATE = "octop-{agent_code}"  # v0.1.2 运行码（API "agent_id" 字段，如 56XNNC）；{agent_name} 可读名、{agent_id} 行号（不建议命名）保留兼容
DEFAULT_BUDGET = "mid"
DEFAULT_REFLECT_BUDGET = ""  # 空 = 跟随 recall budget
DEFAULT_MEMORY_MODE = "tools"  # tools=注入+工具 / context=仅注入（无工具面）
DEFAULT_RECALL_MAX_TOKENS = 4096
DEFAULT_RECALL_MAX_INPUT_CHARS = 800
DEFAULT_RETAIN_EVERY_N = 1
DEFAULT_RETAIN_TAGS = "octop"
DEFAULT_RETAIN_CONTEXT = "conversation between Octop Agent and the User"
DEFAULT_RETAIN_USER_PREFIX = "User"
DEFAULT_RETAIN_ASSISTANT_PREFIX = "Assistant"
DEFAULT_OBSERVATION_SCOPES = "shared"
DEFAULT_RECALL_TAGS_MATCH = "any"
DEFAULT_PROMPT_PREAMBLE = "Recalled long-term memories relevant to this turn (Hindsight):"

VALID_BUDGETS = ("low", "mid", "high")
VALID_TAGS_MATCH = ("any", "all", "any_strict", "all_strict", "exact", "none")
VALID_MEMORY_MODES = ("tools", "context")
VALID_FACT_TYPES = ("observation", "world", "experience")
VALID_PREFETCH_METHODS = ("recall", "reflect", "paginated", "link_budget")
VALID_OBSERVATION_SCOPES = ("per_tag", "combined", "all_combinations", "shared")
VALID_TOKENS_MODES = ("fixed", "per_message")

# 超时（秒）：连接 5 / retain 10 / recall 15 / reflect 90（SPEC §6）
TIMEOUT_CONNECT = 5.0
TIMEOUT_RETAIN = 10.0
TIMEOUT_RECALL = 15.0
TIMEOUT_REFLECT = 90.0
# reflect 后端并发锁 30，429 指数退避重试 2 次（SPEC §4.1）
REFLECT_429_BACKOFF = (3.0, 9.0)


# ---------------------------------------------------------------- 解析助手

def env_str(key: str, default: str = "") -> str:
    return os.environ.get(ENV + key, default).strip()


def env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(ENV + key)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def env_int(key: str, default: int) -> int:
    raw = os.environ.get(ENV + key)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def env_float(key: str, default: float) -> float:
    raw = os.environ.get(ENV + key)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def parse_tags(raw: Any) -> list[str]:
    """逗号分隔字符串 / 列表 → 去空去重保序标签列表。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(p).strip() for p in raw]
    else:
        parts = [str(raw).strip()]
    out: list[str] = []
    for p in parts:
        if p and p not in out:
            out.append(p)
    return out


def parse_min_scores(raw: Any) -> dict[str, float] | None:
    """recall_min_scores → {semantic|keyword|reranker|final: 地板}，非法=无地板。"""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return None
        try:
            raw = json.loads(raw)
        except ValueError:
            logger.warning("hindsight: invalid recall_min_scores JSON; floor disabled")
            return None
    if not isinstance(raw, dict):
        return None
    out: dict[str, float] = {}
    for k, v in raw.items():
        try:
            out[str(k)] = float(v)
        except (TypeError, ValueError):
            continue
    return out or None


def compile_strip_patterns(raw: Any) -> list[re.Pattern[str]]:
    """recall_query_strip_patterns：换行/JSON 数组 → 编译正则，坏条目 WARN 跳过。"""
    patterns: list[str] = []
    if isinstance(raw, str):
        raw = raw.strip()
        if raw.startswith("["):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = []
        if isinstance(raw, str):
            patterns = [line.strip() for line in raw.splitlines() if line.strip()]
    if isinstance(raw, (list, tuple)):
        patterns = [str(p).strip() for p in raw if str(p).strip()]
    out: list[re.Pattern[str]] = []
    for p in patterns:
        try:
            out.append(re.compile(p))
        except re.error as exc:
            logger.warning("hindsight: bad strip pattern %r skipped: %s", p, exc)
    return out


def strip_query_lines(text: str, patterns: list[re.Pattern[str]]) -> str:
    """逐行删除命中任一正则的整行（Hermes _strip_query_lines 同语义）。"""
    if not patterns:
        return text
    kept = [ln for ln in text.splitlines() if not any(p.search(ln) for p in patterns)]
    return "\n".join(kept).strip()


def parse_session_context(raw: Any) -> str:
    """session_context → 拼入 recall query 尾部的会话级上下文串。"""
    return str(raw or "").strip()




# ---------------------------------------------------------------- 身份自动识别
# v0.1.3 零配置身份链（父会话实证：sqlite3 URI mode=ro 读 agents 表 RO-QUERY-OK）。
# 运行时行号（configurable.agent_id / current_log_agent_id）→ (运行码, 显示名)。
# 安全红线：sqlite 只读 URI 强制（mode=ro，禁写禁 DDL）；零凭据出网；PG 失败不重试超 1 次。

_IDENTITY_TTL = 30.0
_IDENTITY_LRU = 64
# 运行码形态（真机取证：6 位大写字母数字，Octop 专家卡片码）
_CODE_RE = re.compile(r"[A-Z0-9]{6}")
_DN_SYNC_TTL = 60.0
# 熔断窗（v0.1.13 判据2）：open 60s；30s 起半开探测节流每 15s 一发
_CIRCUIT_OPEN_WINDOW = 60.0
_CIRCUIT_HALF_OPEN_AFTER = 30.0
_CIRCUIT_PROBE_EVERY = 15.0
PLUGIN_VERSION = "0.1.16"


def _detail_of(resp) -> str:
    """后端 detail 原文优先，回退截断体（自证可诊断，v0.1.15）。"""
    try:
        d = resp.json().get("detail")
        if isinstance(d, str) and d.strip():
            return d.strip()[:300]
    except Exception:
        pass
    return (resp.text or "")[:200]
_DN_SYNC_MAX = 256
# D1（v0.1.6）：WebUI 卡片显示名统一框架前缀（bank id 的 octop- 前缀不受影响）
DISPLAY_PREFIX = "Octop-"


def display_with_prefix(name: str) -> str:
    """显示名规范：strip → 幂等拼 `Octop-` 前缀（已带不重复拼）。"""
    text = str(name or "").strip()
    if not text:
        return ""
    if text.startswith(DISPLAY_PREFIX):
        return text
    return DISPLAY_PREFIX + text


class IdentityResolver:
    """行号→(agent_code, agent_name) 只读翻译器（进程内 LRU+TTL，任何失败静默）。"""

    def __init__(self, *, db_path: str | None = None, env: dict[str, str] | None = None) -> None:
        self._db_path = db_path  # 测试注入位；None=按环境解析
        self._env = env if env is not None else os.environ
        self._cache: OrderedDict[str, tuple[str, str, float]] = OrderedDict()
        self._lock = threading.Lock()
        self._warned: set[str] = set()

    def _resolve_db_path(self) -> str | None:
        """DB 路径解析（v0.1.4 修复发行形态缺陷）。

        OCTOP_HOME 优先；无则 ~/.octop。两路统一 base/octop.db 文件名，
        判据用 is_file()——0.1.3 的 fallback 返回目录本身且 exists() 判目录，
        桌面/普通安装下 sqlite 报 "file is not a database" 静默败，零配置链断。
        """
        if self._db_path:
            return self._db_path
        home = (self._env.get("OCTOP_HOME") or "").strip()
        base = Path(home) if home else Path.home() / ".octop"
        candidate = base / "octop.db"
        return str(candidate) if candidate.is_file() else None

    def translate(self, row_id: str) -> tuple[str, str]:
        """身份串 → (运行码, 显示名)。v0.1.5 双形态判据（互斥，真机 WS 实锤）：

        - `^[A-Z0-9]{6}$` 且含字母 = 运行码直通（WS 生产会话 configurable.agent_id
          实测直接给码，如 S376V5；20:14 journal 实锤行号链盲区）→ (输入, "")，
          显示名缺省空；
        - 纯数字 = agents 表行号 → 查库翻译；
        - 其余（default/unknown/短码/小写）不识别 → ("", "")。
        """
        row = str(row_id or "").strip()
        is_code = bool(_CODE_RE.fullmatch(row)) and not row.isdigit()
        if not (is_code or row.isdigit()):  # 非行号非运行码
            return "", ""
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(row)
            if hit and now - hit[2] < _IDENTITY_TTL:
                self._cache.move_to_end(row)
                return hit[0], hit[1]
        code, name = "", ""
        try:
            pg_url = (self._env.get("DATABASE_URL") or "").strip()
            if pg_url.startswith("postgres"):
                code, name = self._from_postgres(pg_url, row, by_code=is_code)
            elif is_code:
                # v0.1.7：直通形态显示名=同机契约必需（非 IO 可省项）——本机 DB
                # 可读时反查 name；无库/查无（远端形态）维持空名，v0.1.6 行为保留
                code = row
                name = self._name_by_code(row)
            else:
                code, name = self._from_sqlite(row)
        except Exception:
            code = name = ""
        if is_code:
            code = row  # 直通位以输入为准（查库失败不毁码）
        with self._lock:
            self._cache[row] = (code, name, now if (code or name) else 0.0)
            self._cache.move_to_end(row)
            while len(self._cache) > _IDENTITY_LRU:
                self._cache.popitem(last=False)
        return code, name

    def _name_by_code(self, code: str) -> str:
        """运行码反查显示名（同机 DB 可读时；mode=ro/参数化/异常静默）。"""
        path = self._resolve_db_path()
        if not path:
            return ""
        import sqlite3

        conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5.0)  # v0.1.10：网关自库 busy 窗 5s 预算
        try:
            row = conn.execute("SELECT name FROM agents WHERE agent_id = ?", (code,)).fetchone()
        finally:
            conn.close()
        return str(row[0] or "").strip() if row else ""

    def _from_sqlite(self, row_id: str) -> tuple[str, str]:
        path = self._resolve_db_path()
        if not path:
            return "", ""
        import sqlite3

        uri = f"file:{Path(path).as_posix()}?mode=ro"  # 强制只读：禁 WAL 写、禁 DDL
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)  # v0.1.10：busy 窗收敛优先于重试轮
        try:
            row = conn.execute(
                "SELECT agent_id, name FROM agents WHERE id = ?", (int(row_id),)
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return "", ""
        return str(row[0] or "").strip(), str(row[1] or "").strip()

    def _from_postgres(self, url: str, row_id: str, *, by_code: bool = False) -> tuple[str, str]:
        try:
            import psycopg  # 懒加载：发行环境无 PG 依赖
        except ImportError:
            self._warn_once("psycopg")
            return "", ""
        sql = ("SELECT '' , name FROM agents WHERE agent_id = %s" if by_code
               else "SELECT agent_id, name FROM agents WHERE id = %s")
        param = row_id if by_code else int(row_id)
        try:
            with psycopg.connect(url, connect_timeout=2, autocommit=True,
                                 options="-c default_transaction_read_only=on") as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, (param,))
                    row = cur.fetchone()
        except Exception:
            self._warn_once("pg")
            return "", ""
        if not row:
            return "", ""
        return str(row[0] or "").strip(), str(row[1] or "").strip()

    def _warn_once(self, tag: str) -> None:
        with self._lock:
            first = tag not in self._warned
            if first:
                self._warned.add(tag)
        if first:
            logger.warning("hindsight: identity source unavailable (%s) — falling back to form/env", tag)

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()


_IDENTITY: IdentityResolver | None = None
_IDENTITY_LOCK = threading.Lock()


def get_identity_resolver() -> IdentityResolver:
    global _IDENTITY
    with _IDENTITY_LOCK:
        if _IDENTITY is None:
            _IDENTITY = IdentityResolver()
        return _IDENTITY


def reset_identity_resolver_for_tests(**kw) -> IdentityResolver:
    global _IDENTITY
    with _IDENTITY_LOCK:
        _IDENTITY = IdentityResolver(**kw)
        return _IDENTITY


# ---------------------------------------------------------------- 配置面

# 真机分库探针（v0.1.4）：bank 命名安全字符集，模板展开结果须全匹配
# bank 清洗后允许集：Unicode 词字符（含中文）+ -._（Hindsight bank id 实测支持中文）
_BANK_KEEP_RE = re.compile(r"[^\w.-]+", re.UNICODE)
# 连续空白 / · / 斜杠 → 折叠为单 '-'
_BANK_FOLD_RE = re.compile(r"[\s·/]+", re.UNICODE)
_BANK_MAX_LEN = 48
BANK_SAFE_RE = re.compile(r"[\w.-]+", re.UNICODE)


def sanitize_bank_name(raw: str) -> str:
    """bank 显示名清洗（v0.1.2，纯函数）：strip → 连续空白/·// 折叠为单 - →
    仅保留 Unicode 词字符 + -._ → 去首尾 - → 空则返回 ""（调用侧回退）→ 截 48。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _BANK_FOLD_RE.sub("-", text)
    text = _BANK_KEEP_RE.sub("", text)
    text = text.strip("-")
    if not text:
        return ""
    return text[:_BANK_MAX_LEN]


@dataclass
class HindsightConfig:
    """SPEC §4.1–4.6 全量键面（embedded 形态豁免项不在内）。"""

    # 连接与身份
    api_url: str = DEFAULT_API_URL
    bank_id: str = DEFAULT_BANK_ID
    bank_id_template: str = DEFAULT_BANK_ID_TEMPLATE
    # v0.1.2 身份注入（b12 官方 loader 未向 configurable 注入 code/name，取证见 README）
    agent_code: str = ""
    agent_name: str = ""
    api_key: str = ""
    # 召回线（§4.2）
    auto_recall: bool = True
    memory_mode: str = DEFAULT_MEMORY_MODE
    budget: str = DEFAULT_BUDGET
    reflect_budget: str = DEFAULT_REFLECT_BUDGET
    recall_max_tokens: int = DEFAULT_RECALL_MAX_TOKENS
    recall_max_tokens_mode: str = "fixed"
    recall_max_input_chars: int = DEFAULT_RECALL_MAX_INPUT_CHARS
    recall_min_scores: dict[str, float] | None = None
    recall_types: list[str] = field(default_factory=lambda: ["observation"])
    recall_tags: list[str] = field(default_factory=list)
    recall_tags_match: str = DEFAULT_RECALL_TAGS_MATCH
    recall_exclude_tags: list[str] = field(default_factory=list)
    recall_prompt_preamble: str = DEFAULT_PROMPT_PREAMBLE
    recall_query_strip_patterns: list[re.Pattern[str]] = field(default_factory=list)
    recall_sync: bool = False
    prefetch_method: str = "recall"
    prefetch_waits_for_retain: bool = True
    prefetch_retain_drain_timeout: float = 10.0
    session_context: str = ""
    # 落库线（§4.3）
    auto_retain: bool = True
    retain_every_n: int = DEFAULT_RETAIN_EVERY_N
    retain_strategy: str = ""
    retain_async: bool = True
    retain_context: str = DEFAULT_RETAIN_CONTEXT
    retain_user_prefix: str = DEFAULT_RETAIN_USER_PREFIX
    retain_assistant_prefix: str = DEFAULT_RETAIN_ASSISTANT_PREFIX
    retain_source: str = ""
    retain_tags: list[str] = field(default_factory=lambda: parse_tags(DEFAULT_RETAIN_TAGS))
    observation_scopes: str = DEFAULT_OBSERVATION_SCOPES
    # 通用请求超时（HINDSIGHT_TIMEOUT，秒；作用于连接池默认 read 超时=retain 面）
    timeout: float = 10.0
    # reflect 专用过滤（§4.1 memory_reflect 透传 /reflect body）
    reflect_tags: list[str] = field(default_factory=list)
    reflect_tags_match: str = DEFAULT_RECALL_TAGS_MATCH
    # 多库扇出（§4.1/Hermes additional_banks）：写读遍历的 bank 列表
    additional_banks: list[str] = field(default_factory=list)
    recall_additional_banks: list[str] = field(default_factory=list)
    # 镜像线（§4.4）
    mirror_builtin_memory: bool = True
    mirror_to_own_bank: bool = True
    # 上下文纪律（§4.5）
    recall_cron: bool = False
    retain_cron: bool = False
    retain_kanban: bool = False
    # 指示器（§4.6）
    recall_indicator: bool = False
    retain_indicator: bool = False
    # 页面工具（§4.1）
    page_tools: bool = True
    self_supply_tools: bool = True  # v0.1.16 路 1：auto 包自补记忆工具面（门照常裁别家）
    page_create_tool: bool = False

    def resolve_bank(self, agent_id: str | None = None, explicit: str | None = None,
                     agent_name: str | None = None, agent_code: str | None = None) -> str:
        """主写入/读取 bank 解析（v0.1.2：运行码优先，行号禁入命名变量）。

        优先级链：explicit（表单/工具参数 bank_id）> bank_id_template 展开 > bank_id 全局。
        模板变量取值（全部经 sanitize_bank_name）：
          {agent_code} = 运行码（API/DB 的 agent_id 字段，如 56XNNC）；
          {agent_name} = 显示名，取不到回退运行码（不回退行号——棣民 12-12 定案，
                         行号非官方身份面，12-08 WS 行号 403 前科）；
          {agent_id}   = 行号，兼容保留，README 标注不建议用于命名。
        回退链（追加单口径）：code 取不到 → {agent_name} 用 name（无 name 用 code）→
        展开变量齐空 → 全局 bank_id + WARN。行号不参与 code/name 回退。
        """
        if explicit and str(explicit).strip():
            return str(explicit).strip()
        tmpl = self.bank_id_template
        if tmpl and "{agent_" in tmpl:
            code = sanitize_bank_name(agent_code or "")
            name = sanitize_bank_name(agent_name or "")
            if not (code or name) and agent_id:
                # v0.1.3 零配置身份链：表单/env 皆空 → 行号自动翻译（LRU+TTL）
                t_code, t_name = get_identity_resolver().translate(agent_id)
                code = code or sanitize_bank_name(t_code)
                name = name or sanitize_bank_name(t_name)
            values = {
                "agent_code": code or name,          # 回退链：code→name（追加单第 2 条）
                "agent_name": name or code,          # name→code，绝不到行号
                "agent_id": sanitize_bank_name(agent_id or ""),  # 兼容面（行号，不建议命名）
            }
            required = [v for v in ("agent_code", "agent_name", "agent_id") if "{" + v + "}" in tmpl]
            if not all(values[v] for v in required):
                logger.warning(
                    "hindsight: bank_id_template %r needs identity (%s) unavailable — "
                    "illegal bank name after sanitize, falling back to bank_id=%s",
                    tmpl, ",".join(v for v in required if not values[v]), self.bank_id,
                )
                return self.bank_id  # 链③：身份不可得（行号不参与 code/name 回退）
            expanded = tmpl.format(**values).strip()
            if expanded and BANK_SAFE_RE.fullmatch(expanded):
                return expanded
            logger.warning(
                "hindsight: bank_id_template %r expanded to illegal bank name %r "
                "(kept set [\\w.-], max %d) — falling back to bank_id=%s",
                tmpl, expanded, _BANK_MAX_LEN, self.bank_id,
            )
        return self.bank_id

    def write_banks(self, agent_id: str | None = None, explicit: str | None = None,
                    agent_name: str | None = None, agent_code: str | None = None) -> list[str]:
        """写面 bank 列表 = 解析后主 bank + additional_banks（去重保序）。

        n3 语义注记：tools 侧扇出为尽力而为——主库失败不短路附加库，
        部分成功即 ok:true（与 Hermes「主库失败即止」不同，特此披露）；
        auto 线 flush 逐库重试/丢弃互不影响。
        """
        return list(dict.fromkeys(
            [self.resolve_bank(agent_id, explicit, agent_name, agent_code)] + self.additional_banks))

    def read_banks(self, agent_id: str | None = None, explicit: str | None = None,
                   agent_name: str | None = None, agent_code: str | None = None) -> list[str]:
        """读面 bank 列表 = 写面 + recall_additional_banks（只读库排最后）。"""
        return list(dict.fromkeys(
            self.write_banks(agent_id, explicit, agent_name, agent_code) + self.recall_additional_banks))

    @classmethod
    def from_env(cls, overrides: dict[str, Any] | None = None) -> "HindsightConfig":
        """env 为基底；*overrides* = 工具 config_fields 表单值（留空继承 env）。"""
        ov = {k: v for k, v in (overrides or {}).items() if v not in (None, "")}
        budget = str(ov.get("budget") or env_str("BUDGET", DEFAULT_BUDGET)).lower()
        if budget not in VALID_BUDGETS:
            budget = DEFAULT_BUDGET
        reflect_budget = str(ov.get("reflect_budget") or env_str("REFLECT_BUDGET", "")).lower()
        if reflect_budget and reflect_budget not in VALID_BUDGETS:
            reflect_budget = ""
        mode = str(ov.get("memory_mode") or env_str("MEMORY_MODE", DEFAULT_MEMORY_MODE)).lower()
        if mode not in VALID_MEMORY_MODES:
            mode = DEFAULT_MEMORY_MODE
        tags_match = env_str("RECALL_TAGS_MATCH", DEFAULT_RECALL_TAGS_MATCH)
        if tags_match not in VALID_TAGS_MATCH:
            tags_match = DEFAULT_RECALL_TAGS_MATCH
        types = [t for t in parse_tags(env_str("RECALL_TYPES", "observation")) if t in VALID_FACT_TYPES]
        prefetch = env_str("PREFETCH_METHOD", "") or env_str("RECALL_PREFETCH_METHOD", "recall")
        if prefetch not in VALID_PREFETCH_METHODS:
            prefetch = "recall"
        scopes = env_str("RETAIN_OBSERVATION_SCOPES", DEFAULT_OBSERVATION_SCOPES)
        if scopes not in VALID_OBSERVATION_SCOPES:
            scopes = DEFAULT_OBSERVATION_SCOPES
        tokens_mode = env_str("RECALL_MAX_TOKENS_MODE", "fixed")
        if tokens_mode not in VALID_TOKENS_MODES:
            tokens_mode = "fixed"
        retain_tags_raw = ov.get("tags")
        if retain_tags_raw in (None, ""):
            retain_tags_raw = env_str("RETAIN_TAGS", DEFAULT_RETAIN_TAGS)
        # RECALL_PROMPT_PREAMBLE 未设时给默认抬头；显式设空串=无抬头（对齐 Hermes）
        preamble = env_str("RECALL_PROMPT_PREAMBLE", DEFAULT_PROMPT_PREAMBLE)
        return cls(
            api_url=str(ov.get("api_url") or env_str("API_URL", DEFAULT_API_URL)).rstrip("/"),
            bank_id=str(ov.get("bank_id") or env_str("BANK_ID", DEFAULT_BANK_ID)) or DEFAULT_BANK_ID,
            bank_id_template=env_str("BANK_ID_TEMPLATE", DEFAULT_BANK_ID_TEMPLATE),
            agent_code=str(ov.get("agent_code") or env_str("AGENT_CODE", "")).strip(),
            agent_name=str(ov.get("agent_name") or env_str("AGENT_NAME", "")).strip(),
            api_key=str(ov.get("api_key") or env_str("API_KEY", "")),
            auto_recall=env_bool("AUTO_RECALL", True),
            memory_mode=mode,
            budget=budget,
            reflect_budget=reflect_budget,
            recall_max_tokens=env_int("RECALL_MAX_TOKENS", DEFAULT_RECALL_MAX_TOKENS),
            recall_max_tokens_mode=tokens_mode,
            recall_max_input_chars=env_int("RECALL_MAX_INPUT_CHARS", DEFAULT_RECALL_MAX_INPUT_CHARS),
            recall_min_scores=parse_min_scores(env_str("RECALL_MIN_SCORES", "")),
            recall_types=types,
            recall_tags=parse_tags(env_str("RECALL_TAGS", "")),
            recall_tags_match=tags_match,
            recall_exclude_tags=parse_tags(env_str("RECALL_EXCLUDE_TAGS", "")),
            recall_prompt_preamble=preamble,
            recall_query_strip_patterns=compile_strip_patterns(env_str("RECALL_QUERY_STRIP_PATTERNS", "")),
            recall_sync=env_bool("RECALL_SYNC", False),
            prefetch_method=prefetch,
            prefetch_waits_for_retain=env_bool("PREFETCH_WAITS_FOR_RETAIN", True),
            prefetch_retain_drain_timeout=env_float("PREFETCH_RETAIN_DRAIN_TIMEOUT", 10.0),
            session_context=parse_session_context(env_str("SESSION_CONTEXT", "")),
            auto_retain=env_bool("AUTO_RETAIN", True),
            retain_every_n=env_int("RETAIN_EVERY_N", DEFAULT_RETAIN_EVERY_N),
            retain_strategy=env_str("RETAIN_STRATEGY", ""),
            retain_async=env_bool("RETAIN_ASYNC", True),
            retain_context=env_str("RETAIN_CONTEXT", DEFAULT_RETAIN_CONTEXT),
            retain_user_prefix=env_str("RETAIN_USER_PREFIX", DEFAULT_RETAIN_USER_PREFIX),
            retain_assistant_prefix=env_str("RETAIN_ASSISTANT_PREFIX", DEFAULT_RETAIN_ASSISTANT_PREFIX),
            retain_source=env_str("RETAIN_SOURCE", ""),
            retain_tags=parse_tags(retain_tags_raw),
            observation_scopes=scopes,
            timeout=env_float("TIMEOUT", 10.0),
            reflect_tags=parse_tags(env_str("REFLECT_TAGS", "")),
            reflect_tags_match=(lambda v: v if v in VALID_TAGS_MATCH else DEFAULT_RECALL_TAGS_MATCH)(
                env_str("REFLECT_TAGS_MATCH", DEFAULT_RECALL_TAGS_MATCH)),
            additional_banks=parse_tags(env_str("ADDITIONAL_BANKS", "")),
            recall_additional_banks=parse_tags(env_str("RECALL_ADDITIONAL_BANKS", "")),
            mirror_builtin_memory=env_bool("MIRROR_BUILTIN_MEMORY", True),
            mirror_to_own_bank=env_bool("MIRROR_TO_OWN_BANK", True),
            recall_cron=env_bool("RECALL_CRON", False),
            retain_cron=env_bool("RETAIN_CRON", False),
            retain_kanban=env_bool("RETAIN_KANBAN", False),
            recall_indicator=env_bool("RECALL_INDICATOR", False),
            retain_indicator=env_bool("RETAIN_INDICATOR", False),
            page_tools=env_bool("PAGE_TOOLS", True),
            page_create_tool=env_bool("PAGE_CREATE_TOOL", False),
        )


# ---------------------------------------------------------------- 客户端

class HindsightClient:
    """Hindsight v1 REST 异步客户端 —— fail-soft，永不向调用方抛异常。"""

    def __init__(self, config: HindsightConfig, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport
        self._clients: dict[int, httpx.AsyncClient] = {}
        self._lock = threading.Lock()
        self._degraded = False  # 401/403 auth 闩锁（会话级，重启恢复，SPEC §3 明文）
        self._degrade_logged = False
        # v0.1.13 熔断状态机：health-open=连接/超时/5xx；404/业务 4xx 不计入
        self._health_open = False
        self._health_opened_at = 0.0
        self._health_last_fail = 0.0
        self._health_open_calls = 0
        self._last_probe_at = 0.0
        self._last_failure: tuple[str, str] | None = None  # v0.1.15 语义守恒
        self._dn_synced: OrderedDict[tuple[str, str], float] = OrderedDict()  # M2: 60s TTL 重发窗（0.1.4 永久集在删库重建下名字哑巴）
        self.pending_retains = 0  # 队列在途计数，供 prefetch_waits_for_retain 消费

    @property
    def last_failure(self) -> tuple[str, str] | None:
        """最近一次请求失败的 (kind, detail)。kind: auth|business|transport|circuit。"""
        return self._last_failure

    @property
    def degraded(self) -> bool:
        """auth 闩锁或健康熔断（非探测点）→ True；半开探测点放行 → False。"""
        if self._degraded:
            return True
        return self._health_open and self._circuit_retry_after() > 0

    def _circuit_state(self) -> str:
        """closed | open（闭合窗/节流中） | half_open（探测放行点）。"""
        if not self._health_open:
            return "closed"
        if self._circuit_retry_after() <= 0:
            return "half_open" if time.time() - self._health_last_fail >= _CIRCUIT_HALF_OPEN_AFTER else "open"
        return "open"

    def _circuit_retry_after(self) -> float:
        """熔断窗剩余/下次探测间隔；0=放行（半开探测点/窗已过）。"""
        if not self._health_open:
            return 0.0
        since = time.time() - self._health_last_fail
        if since >= _CIRCUIT_OPEN_WINDOW:
            self._health_open = False  # 全窗已过：自动转半开放行
            return 0.0
        if since >= _CIRCUIT_HALF_OPEN_AFTER:
            if time.time() - self._last_probe_at >= _CIRCUIT_PROBE_EVERY - 0.5:
                return 0.0  # 本窗探测放行
            return _CIRCUIT_PROBE_EVERY - (time.time() - self._last_probe_at)
        return _CIRCUIT_HALF_OPEN_AFTER - since

    def circuit_meta(self) -> dict | None:
        """degraded 元数据（判据 3：工具返回体可观测）。"""
        if self._degraded:
            return {"state": "auth", "detail": "credential rejected; restart process to re-probe"}
        if self._health_open:
            return {"state": self._circuit_state(),
                    "opened_at": round(self._health_opened_at, 1),
                    "retry_after_seconds": round(self._circuit_retry_after(), 1)}
        return None

    def bank_for_agent(self, agent_id: str, agent_name: str | None = None,
                       agent_code: str | None = None) -> str:
        """镜像线 per-agent bank（实现并入 resolve_bank 统一优先级链）。"""
        return self.config.resolve_bank(agent_id, agent_name=agent_name, agent_code=agent_code)

    async def set_bank_display_name(self, bank_id: str, display_name: str) -> bool:
        """PATCH /v1/default/banks/{id} {"name":…} 同步 WebUI 卡片显示名（v0.1.2）。

        真机实测回执：PATCH 200 + list 读回 name 生效（见 0.1.2 审计链）。
        失败仅 WARN（_request 内置静默面），不阻断写入主链。
        """
        if not display_name:
            return False
        data = await self._request(
            "PATCH", f"/v1/default/banks/{quote(bank_id, safe='')}",
            body={"name": display_name}, read_timeout=self.config.timeout,
        )
        return isinstance(data, dict) and data.get("bank_id") == bank_id

    async def sync_display_name(self, bank_id: str, display_name: str) -> bool:
        """写成功后同步 bank 卡片显示名。

        M2（v0.1.5）：去重窗 60s TTL——删库重建（bank 被清后首写）超窗即重发
        名字；0.1.4 永久去重集在重建场景名字哑巴。失败不记（下轮重试）。
        """
        display_name = display_with_prefix(display_name)  # D1 单点规范（镜像/tools/auto 三链汇聚于此）
        key = (bank_id, display_name)
        now = time.time()
        if not display_name:
            return False
        with self._lock:
            ts = self._dn_synced.get(key)
            if ts is not None and now - ts < _DN_SYNC_TTL:
                return False
        ok = await self.set_bank_display_name(bank_id, display_name)
        if ok:
            with self._lock:
                self._dn_synced[key] = now
                self._dn_synced.move_to_end(key)
                while len(self._dn_synced) > _DN_SYNC_MAX:
                    self._dn_synced.popitem(last=False)
        return ok

    # ------------------------------------------------------------ 底层

    def _evict(self, loop_key) -> None:
        """驱逐指定键的客户端（死 loop / 坏 loop 自愈，m4）。"""
        with self._lock:
            self._clients.pop(loop_key, None)

    def _client(self) -> tuple[httpx.AsyncClient, tuple]:
        loop = asyncio.get_running_loop()
        loop_key = (id(loop), loop)
        with self._lock:
            if loop.is_closed():
                raise RuntimeError("event loop is closed")
            # loop id 复用防线：清掉已关闭 loop 的旧客户端条目
            for k in [k for k in self._clients if k[1] is not loop and k[1].is_closed()]:
                self._clients.pop(k, None)
            client = self._clients.get(loop_key)
            if client is None or client.is_closed:
                headers = {"content-type": "application/json"}
                if self.config.api_key:
                    headers["authorization"] = f"Bearer {self.config.api_key}"
                client = httpx.AsyncClient(
                    base_url=self.config.api_url,
                    timeout=httpx.Timeout(self.config.timeout or TIMEOUT_RETAIN,
                                          connect=TIMEOUT_CONNECT, pool=TIMEOUT_CONNECT),
                    headers=headers,
                    transport=self._transport,
                )
                self._clients[loop_key] = client
            return client, loop_key

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, Any] | None = None,
        read_timeout: float = TIMEOUT_RETAIN,
        backoff: tuple[float, ...] = (),
    ) -> Any:
        """401/403→降级；429→退避重试；其余故障→WARN+None。永不抛。"""
        if self._degraded:
            return None
        retry_after = self._circuit_retry_after()
        if retry_after > 0:
            self._last_failure = ("circuit", f"circuit open, retry in {retry_after:.0f}s")
            return None  # 熔断窗内快速失败（调用侧以 circuit_meta 呈现）
        if self._health_open:
            self._last_probe_at = time.time()  # 半开探测记账（节流）
        attempt = 0
        while True:
            try:
                client, loop_key = self._client()
                resp = await client.request(
                    method,
                    path,
                    json=body,
                    params=params,
                    timeout=httpx.Timeout(read_timeout, connect=TIMEOUT_CONNECT, pool=TIMEOUT_CONNECT),
                )
            except (httpx.HTTPError, OSError, RuntimeError) as exc:
                # 传输层故障（连接/超时/死 loop=m4）→ 计入健康熔断
                self._evict(loop_key)
                self._health_fail()
                self._last_failure = ("transport", f"{type(exc).__name__}: {exc}")
                logger.warning("hindsight: %s %s failed: %s", method, path, exc)
                return None
            if resp.status_code in (401, 403):
                self._last_failure = ("auth", f"HTTP {resp.status_code} credential rejected")
                self._degraded = True
                if not self._degrade_logged:
                    self._degrade_logged = True
                    logger.warning(
                        "hindsight: auth rejected (HTTP %d) — degrading to no-memory mode", resp.status_code
                    )
                return None
            if resp.status_code == 429 and attempt < len(backoff):
                await asyncio.sleep(backoff[attempt])
                attempt += 1
                continue
            if resp.status_code >= 500:
                self._health_fail()
                self._last_failure = ("transport", f"HTTP {resp.status_code} {_detail_of(resp)}")
                logger.warning("hindsight: %s %s -> HTTP %d %s", method, path, resp.status_code, resp.text[:200])
                return None
            if resp.status_code >= 400:
                # 404（含 Bank not found）= 业务态，静默降级不计熔断（v0.1.13 判据1）；
                # v0.1.15 语义守恒：detail 原文记入 last_failure，tools 层透传（②形自证）
                self._last_failure = ("business", f"{_detail_of(resp)}")
                logger.warning("hindsight: %s %s -> HTTP %d %s", method, path, resp.status_code, resp.text[:200])
                return None
            self._last_failure = None
            self._health_ok()  # 任何到达后端的合法响应（含业务 4xx）= 服务活着
            try:
                return resp.json()
            except (json.JSONDecodeError, ValueError):
                logger.warning("hindsight: %s %s returned non-JSON", method, path)
                return None

    def _health_fail(self) -> None:
        now = time.time()
        if not self._health_open:
            self._health_open = True
            self._health_opened_at = now
            self._health_open_calls = 1
            logger.warning("hindsight: circuit OPEN (transport/5xx failures)")
        else:
            self._health_open_calls += 1
        self._health_last_fail = now

    def _health_ok(self) -> None:
        if self._health_open:
            self._health_open = False
            self._last_probe_at = 0.0
            logger.info("hindsight: circuit CLOSED after probe (calls_while_open=%d)", self._health_open_calls)

    @staticmethod
    def _bank_path(bank_id: str, suffix: str) -> str:
        return f"/v1/default/banks/{quote(bank_id, safe='')}/{suffix}"

    # ------------------------------------------------------------ API

    async def health(self) -> bool:
        data = await self._request("GET", "/health", read_timeout=TIMEOUT_CONNECT)
        return isinstance(data, dict) and data.get("status") == "healthy"

    async def retain(
        self,
        bank_id: str,
        *,
        content: str,
        context: str | None = None,
        tags: list[str] | None = None,
        document_id: str | None = None,
        timestamp: str | None = None,
        occurred_at: str | None = None,
        metadata: dict[str, str] | None = None,
        strategy: str | None = None,
        observation_scopes: str | list[list[str]] | None = None,
        update_mode: str | None = None,
    ) -> bool:
        """POST 单条记忆（items 数组包一层）。返回是否受理（200/201）。"""
        return await self.retain_batch(
            bank_id,
            [
                {
                    "content": content,
                    "context": context,
                    "tags": list(tags or []),
                    "document_id": document_id,
                    "timestamp": timestamp,
                    "occurred_at": occurred_at,
                    "metadata": metadata,
                    "strategy": strategy,
                    "observation_scopes": observation_scopes,
                    "update_mode": update_mode,
                }
            ],
        )

    async def retain_batch(self, bank_id: str, items: list[dict[str, Any]], *, async_: bool = True) -> bool:
        """POST /memories {"items":[...], "async":bool}；实测 items 形态（见模块 docstring）。"""
        if not items:
            return True
        payload = {"items": [{k: v for k, v in it.items() if v not in (None, "", [])} for it in items], "async": async_}
        data = await self._request(
            "POST", self._bank_path(bank_id, "memories"), body=payload,
            read_timeout=self.config.timeout or TIMEOUT_RETAIN,
        )
        return isinstance(data, dict) and bool(data.get("success", True))

    async def recall(
        self,
        bank_id: str,
        query: str,
        *,
        budget: str | None = None,
        max_tokens: int | None = None,
        tags: list[str] | None = None,
        tags_match: str | None = None,
        min_scores: dict[str, float] | None = None,
        types: list[str] | None = None,
        include: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]] | None:
        """语义召回；None=失败/降级，[]=无结果。结果含 text/scores/tags。"""
        body: dict[str, Any] = {"query": query, "budget": budget or self.config.budget}
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        if tags:
            body["tags"] = list(tags)
            body["tags_match"] = tags_match or self.config.recall_tags_match
        if min_scores:
            body["min_scores"] = dict(min_scores)
        if types:
            body["types"] = list(types)
        if include:
            body["include"] = dict(include)
        data = await self._request(
            "POST", self._bank_path(bank_id, "memories/recall"), body=body, read_timeout=TIMEOUT_RECALL
        )
        if not isinstance(data, dict):
            return None
        results = data.get("results")
        return [r for r in results if isinstance(r, dict) and r.get("text")] if isinstance(results, list) else []

    async def reflect(
        self,
        bank_id: str,
        query: str,
        *,
        budget: str | None = None,
        max_tokens: int | None = None,
        context: str | None = None,
        tags: list[str] | None = None,
        tags_match: str | None = None,
    ) -> str | None:
        """跨记忆合成推理；90s 超时，429 指数退避重试 2 次。"""
        body: dict[str, Any] = {"query": query, "budget": budget or self.config.reflect_budget or self.config.budget}
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        if context:
            body["context"] = context
        if tags:
            body["tags"] = list(tags)
            body["tags_match"] = tags_match or self.config.recall_tags_match
        data = await self._request(
            "POST",
            self._bank_path(bank_id, "reflect"),
            body=body,
            read_timeout=TIMEOUT_REFLECT,
            backoff=REFLECT_429_BACKOFF,
        )
        if isinstance(data, dict):
            text = data.get("text")
            if isinstance(text, str):
                return text
            # 审计/附加字段随结果一并回传（memory_reflect audit=true）
            extras = {k: v for k, v in data.items() if k != "text"}
            if extras:
                return json.dumps({"text": "", "audit": extras}, ensure_ascii=False, default=str)
        return None

    # ------------------------------------------------------------ pages

    async def pages_search(self, bank_id: str, q: str, *, limit: int = 5, tags: list[str] | None = None) -> list[dict] | None:
        params: dict[str, Any] = {"q": q, "limit": max(1, min(int(limit), 20))}
        if tags:
            params["tags"] = ",".join(tags)
        data = await self._request("GET", self._bank_path(bank_id, "pages/search"), params=params, read_timeout=TIMEOUT_RECALL)
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            return data["results"]
        return None

    async def pages_tree(self, bank_id: str, *, detail: str = "basic") -> list[dict] | None:
        data = await self._request(
            "GET", self._bank_path(bank_id, "pages/tree"), params={"detail": detail}, read_timeout=TIMEOUT_RECALL
        )
        return data["roots"] if isinstance(data, dict) and isinstance(data.get("roots"), list) else None

    async def page_create(self, bank_id: str, *, name: str, source_query: str, tags: list[str] | None = None) -> dict | None:
        body: dict[str, Any] = {"name": name, "source_query": source_query}
        if tags:
            body["tags"] = list(tags)
        data = await self._request("POST", self._bank_path(bank_id, "pages"), body=body, read_timeout=TIMEOUT_RETAIN)
        return data if isinstance(data, dict) and data.get("page_id") else None

    async def stats(self, bank_id: str) -> dict | None:
        data = await self._request("GET", self._bank_path(bank_id, "stats"), read_timeout=TIMEOUT_RECALL)
        return data if isinstance(data, dict) and data.get("bank_id") else None

    # ------------------------------------------------------------ 生命周期

    async def aclose(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                await client.aclose()
            except Exception:  # pragma: no cover
                pass


# ---------------------------------------------------------------- 实例池
# M3（星鉴审计）：工具 config_fields 的 api_url/api_key 必须改变真实请求端点，
# 故按 (api_url, api_key) 键控多实例（LRU 上限 16），留空继承 env。

_POOL: "OrderedDict[tuple[str, str], HindsightClient]" = OrderedDict()
_POOL_LOCK = threading.Lock()
_POOL_MAX = 16


def get_client(overrides: dict[str, Any] | None = None, *, transport: httpx.AsyncBaseTransport | None = None) -> HindsightClient:
    """返回与解析后 (api_url, api_key) 匹配的客户端实例（池内 LRU 复用）。"""
    cfg = HindsightConfig.from_env(overrides)
    key = (cfg.api_url, cfg.api_key)
    with _POOL_LOCK:
        client = _POOL.get(key)
        if client is None:
            client = HindsightClient(cfg, transport=transport)
            _POOL[key] = client
            _POOL.move_to_end(key)
            while len(_POOL) > _POOL_MAX:
                _evicted_key, _evicted = _POOL.popitem(last=False)
                _close_quietly(_evicted)
        else:
            _POOL.move_to_end(key)
        return client


def _close_quietly(client: "HindsightClient") -> None:
    """n4：LRU 驱逐的客户端静默关闭（有 loop 排任务，无 loop 起临时 loop；全静默）。"""
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(client.aclose())
        task.add_done_callback(lambda t: t.exception())  # 消费异常，防 pending 告警
    except RuntimeError:
        try:
            asyncio.run(client.aclose())
        except Exception:
            pass
    except Exception:
        pass


def reset_pool_for_tests() -> None:
    with _POOL_LOCK:
        for client in _POOL.values():
            _close_quietly(client)
        _POOL.clear()
