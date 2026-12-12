"""hindsight-tools 测试（SPEC §6 + §4.1 全工具面）。mock httpx，真解析请求体。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main as plugin_main  # noqa: E402
from hindsight_client import HindsightClient, HindsightConfig  # noqa: E402

_ENV_KEYS = (
    "HINDSIGHT_API_URL", "HINDSIGHT_BANK_ID", "HINDSIGHT_BUDGET", "HINDSIGHT_RETAIN_EVERY_N",
    "HINDSIGHT_RETAIN_TAGS", "HINDSIGHT_API_KEY", "HINDSIGHT_RETAIN_SOURCE",
    "HINDSIGHT_MEMORY_MODE", "HINDSIGHT_PAGE_TOOLS", "HINDSIGHT_PAGE_CREATE_TOOL",
    "HINDSIGHT_RECALL_TAGS", "HINDSIGHT_RECALL_TAGS_MATCH", "HINDSIGHT_RECALL_EXCLUDE_TAGS",
    "HINDSIGHT_RECALL_MIN_SCORES", "HINDSIGHT_RECALL_TYPES", "HINDSIGHT_RETAIN_STRATEGY",
    "HINDSIGHT_RETAIN_OBSERVATION_SCOPES",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in _ENV_KEYS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def recorder():
    """MockTransport：captured=[(path, body_dict)]，responses 队列控制返回。"""
    captured: list[tuple[str, dict]] = []
    responses: list[httpx.Response] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.path, json.loads(request.content) if request.content else {}))
        if responses:
            return responses.pop(0)
        return httpx.Response(200, json={"success": True})

    client = HindsightClient(HindsightConfig.from_env(), transport=httpx.MockTransport(handler))
    return client, captured, responses


@pytest.fixture
def wired(monkeypatch, recorder):
    client, captured, responses = recorder
    monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: None)
    monkeypatch.setattr(plugin_main, "get_client", lambda *a, **k: client)
    return client, captured, responses


# ---------------------------------------------------------------- retain

class TestRetainBody:
    """必测断言 1：retain 请求体契约（实测 items[] 形态）。"""

    async def test_retain_items_shape(self, wired):
        _, captured, _ = wired
        out = json.loads(await plugin_main.memory_retain(
            "用户偏好深色主题", context="user preference", tags=["pref"], occurred_at="2026-12-01"
        ))
        assert out["ok"] is True
        path, body = captured[0]
        assert path == "/v1/default/banks/octop/memories"
        assert body["async"] is True
        item = body["items"][0]
        assert item["content"] == "用户偏好深色主题"
        assert item["context"] == "user preference"
        assert set(item["tags"]) == {"octop", "pref"}  # 全局标签与 per-call 合并
        assert item["occurred_at"] == "2026-12-01"

    async def test_retain_source_metadata(self, wired, monkeypatch):
        _, captured, _ = wired
        monkeypatch.setenv("HINDSIGHT_RETAIN_SOURCE", "octop-hindsight-tools")
        await plugin_main.memory_retain("x")
        assert captured[0][1]["items"][0]["metadata"] == {"source": "octop-hindsight-tools"}

    async def test_retain_observation_scopes_passthrough(self, wired, monkeypatch):
        _, captured, _ = wired
        monkeypatch.setenv("HINDSIGHT_RETAIN_OBSERVATION_SCOPES", "per_tag")
        await plugin_main.memory_retain("x")
        assert captured[0][1]["items"][0]["observation_scopes"] == "per_tag"

    async def test_bank_override_from_config_fields(self, wired, monkeypatch):
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"bank_id": "octop-agent2"})
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-agent2/memories"

    async def test_empty_content(self, wired):
        out = json.loads(await plugin_main.memory_retain("  "))
        assert out["ok"] is False


# ---------------------------------------------------------------- recall

class TestRecallTool:
    async def test_recall_body_knobs(self, wired, monkeypatch):
        _, captured, responses = wired
        monkeypatch.setenv("HINDSIGHT_RECALL_MIN_SCORES", '{"semantic": 0.3}')
        monkeypatch.setenv("HINDSIGHT_RECALL_TAGS", "user,proj")
        monkeypatch.setenv("HINDSIGHT_RECALL_TAGS_MATCH", "all")
        monkeypatch.setenv("HINDSIGHT_RECALL_TYPES", "observation,world")
        responses.append(httpx.Response(200, json={"results": [
            {"text": "用户喜欢咖啡", "scores": {"final": 0.9}, "tags": ["user"], "type": "observation"},
        ]}))
        out = json.loads(await plugin_main.memory_recall("饮品偏好", limit=5, budget="high"))
        assert out["ok"] and out["results"][0]["score"] == 0.9
        _, body = captured[0]
        assert body["budget"] == "high"  # 工具参数覆盖
        assert body["min_scores"] == {"semantic": 0.3}
        assert body["tags"] == ["user", "proj"] and body["tags_match"] == "all"
        assert body["types"] == ["observation", "world"]

    async def test_recall_exclude_tags_client_side(self, wired, monkeypatch):
        _, _, responses = wired
        monkeypatch.setenv("HINDSIGHT_RECALL_EXCLUDE_TAGS", "internal")
        responses.append(httpx.Response(200, json={"results": [
            {"text": "公开信息", "tags": ["pub"]},
            {"text": "内部机密", "tags": ["internal"]},
        ]}))
        out = json.loads(await plugin_main.memory_recall("q"))
        texts = [r["text"] for r in out["results"]]
        assert texts == ["公开信息"]  # 带排除标签的剔除，留库不删

    async def test_limit_applied(self, wired, responses_3):
        _, _, responses = wired
        out = json.loads(await plugin_main.memory_recall("q", limit=2))
        assert len(out["results"]) == 2


@pytest.fixture
def responses_3(wired):
    _, _, responses = wired
    responses.append(httpx.Response(200, json={"results": [
        {"text": f"m{i}", "scores": {"final": 0.5}} for i in range(3)
    ]}))


# ---------------------------------------------------------------- reflect

class TestReflectTool:
    async def test_reflect_markdown_and_context_budget(self, wired):
        _, captured, responses = wired
        responses.append(httpx.Response(200, json={"text": "# 结论\n偏好从浅转深。"}))
        out = json.loads(await plugin_main.memory_reflect("主题偏好史", context_budget=2048))
        assert "结论" in out["text"]
        assert captured[0][1]["max_tokens"] == 2048

    async def test_reflect_backend_down_soft(self, wired):
        _, _, responses = wired
        responses.append(httpx.Response(502, text="bad gateway"))
        out = json.loads(await plugin_main.memory_reflect("q"))
        assert out["ok"] is False  # 不抛异常


# ---------------------------------------------------------------- pages / stats

class TestPageTools:
    async def test_pages_list_tree_flattens(self, wired):
        _, captured, responses = wired
        responses.append(httpx.Response(200, json={"roots": [
            {"kind": "page", "name": "房改", "mental_model_id": "mm-1", "description": "状态", "tags": [], "children": [
                {"kind": "page", "name": "子页", "mental_model_id": "mm-2", "children": []},
            ]},
        ]}))
        out = json.loads(await plugin_main.memory_pages_list())
        assert captured[0][0] == "/v1/default/banks/octop/pages/tree"
        assert [p["name"] for p in out["pages"]] == ["房改", "子页"]

    async def test_pages_list_search(self, wired):
        _, captured, responses = wired
        responses.append(httpx.Response(200, json={"results": [{"name": "房改", "id": "kp-1", "snippet": "s", "tags": []}], "total": 1}))
        out = json.loads(await plugin_main.memory_pages_list(query="房改"))
        assert out["pages"][0]["name"] == "房改"
        assert captured[0][0] == "/v1/default/banks/octop/pages/search"

    async def test_page_create_posts_name_source_query(self, wired, monkeypatch):
        _, captured, responses = wired
        monkeypatch.setenv("HINDSIGHT_PAGE_CREATE_TOOL", "true")
        responses.append(httpx.Response(201, json={"page_id": "kp-9", "mental_model_id": "mm-9"}))
        # 门控只作用于 setup 注册；函数本体直接可用
        out = json.loads(await plugin_main.memory_page_create("房改进度", "当前状态？"))
        assert out["ok"] and out["page_id"] == "kp-9"
        path, body = captured[-1]
        assert path == "/v1/default/banks/octop/pages"
        assert body["name"] == "房改进度" and body["source_query"] == "当前状态？"

    async def test_stats_minimal_fields(self, wired):
        _, captured, responses = wired
        responses.append(httpx.Response(200, json={
            "bank_id": "octop", "total_nodes": 5, "total_links": 2, "total_documents": 1,
            "nodes_by_fact_type": {"observation": 4}, "pending_operations": 0, "secret_internal": "x",
        }))
        out = json.loads(await plugin_main.memory_bank_stats())
        assert out["ok"] and out["stats"]["total_nodes"] == 5
        assert "secret_internal" not in out["stats"]
        assert captured[0][0] == "/v1/default/banks/octop/stats"


class TestSetupGates:
    def _ctx(self):
        names = []

        class Ctx:
            def tool(self, name, fn, *, description="", config_fields=None):
                names.append(name)

        return Ctx, names

    def test_default_registers_five(self, clean_env):
        Ctx, names = self._ctx()
        plugin_main.setup(Ctx())
        # retain/recall/reflect/stats + pages_list（create 默认关）
        assert set(names) == {"memory_retain", "memory_recall", "memory_reflect",
                              "memory_bank_stats", "memory_pages_list"}

    def test_page_create_enabled(self, monkeypatch):
        monkeypatch.setenv("HINDSIGHT_PAGE_CREATE_TOOL", "true")
        Ctx, names = self._ctx()
        plugin_main.setup(Ctx())
        assert "memory_page_create" in names

    def test_page_tools_off(self, monkeypatch):
        monkeypatch.setenv("HINDSIGHT_PAGE_TOOLS", "false")
        Ctx, names = self._ctx()
        plugin_main.setup(Ctx())
        assert "memory_pages_list" not in names

    def test_memory_mode_context_registers_nothing(self, monkeypatch):
        monkeypatch.setenv("HINDSIGHT_MEMORY_MODE", "context")
        Ctx, names = self._ctx()
        plugin_main.setup(Ctx())
        assert names == []

    def test_all_tools_have_config_fields(self, clean_env):
        fields = {}

        class Ctx:
            def tool(self, name, fn, *, description="", config_fields=None):
                fields[name] = config_fields

        plugin_main.setup(Ctx())
        for name, fl in fields.items():
            names = {f["name"] for f in fl}
            assert {"api_url", "bank_id", "budget", "tags"} <= names, name


# ---------------------------------------------------------------- 降级

class TestAuthDegrade:
    """必测断言 4（工具侧）：401 静默降级。"""

    async def test_401_degrades_and_short_circuits(self, wired, caplog):
        client, captured, responses = wired
        responses.append(httpx.Response(401, json={"detail": "unauthorized"}))
        with caplog.at_level("WARNING"):
            out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] is False
        assert client.degraded is True
        assert "no-memory mode" in caplog.text
        n = len(captured)
        out2 = json.loads(await plugin_main.memory_recall("y"))
        assert out2["ok"] is False and len(captured) == n  # 降级后零请求


class TestIsolation:
    """验收 §7.3：包内源码不得出现禁读写 bank 名。"""

    def test_no_forbidden_bank_names(self):
        # 断言词本身用拼接构造，避免检查器自命中
        root = Path(__file__).resolve().parents[1]
        forbidden = ["hermes" + chr(45), "open" + "claw"]
        for py in root.rglob("*.py"):
            text = py.read_text(encoding="utf-8").lower()
            for tok in forbidden:
                assert tok not in text, (py, tok)


class TestDistribution:
    """§8.6 发行口径：零内网字面量 + 云默认。"""

    LAN = ["10" + ".10.4", "192" + ".168"]  # 拼接构造防自命中
    SCAN = {".py", ".md", ".yaml", ".yml", ".ini", ".txt", ".example", ".json"}

    def _pkg_files(self):
        root = Path(__file__).resolve().parents[1]
        for f in sorted(root.rglob("*")):
            if f.is_file() and (f.suffix in self.SCAN or f.name == "LICENSE"):
                yield f, f.read_text(encoding="utf-8").lower()

    def test_no_lan_literals(self):
        for f, text in self._pkg_files():
            for tok in self.LAN:
                assert tok not in text, (f, tok)

    def test_cloud_default(self):
        cfg = HindsightConfig.from_env()
        assert cfg.api_url == "https://api" + ".hindsight.ai"
