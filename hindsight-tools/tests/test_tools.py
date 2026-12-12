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
    "HINDSIGHT_TIMEOUT", "HINDSIGHT_REFLECT_TAGS", "HINDSIGHT_REFLECT_TAGS_MATCH",
    "HINDSIGHT_ADDITIONAL_BANKS", "HINDSIGHT_RECALL_ADDITIONAL_BANKS",
    "HINDSIGHT_BANK_ID_TEMPLATE", "HINDSIGHT_API_URL",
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


# ---------------------------------------------------------------- 审计返工新增

from hindsight_client import get_client as pool_get_client, reset_pool_for_tests  # noqa: E402


class TestKeySurfaceV011:
    """M2/M3：多库扇出、reflect_tags 透传、表单 api_url 真实生效、timeout 键。"""

    async def test_form_api_url_changes_request_host(self, monkeypatch):
        """M3 点名断言：config_fields 的 api_url 改变实际请求 host。"""
        urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            urls.append(str(request.url))
            return httpx.Response(200, json={"success": True})

        form = {"api_url": "http://form.example"}
        client = HindsightClient(HindsightConfig.from_env(form), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: dict(form))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: HindsightClient(
            HindsightConfig.from_env(overrides), transport=httpx.MockTransport(handler)))
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] is True
        assert urls[0].startswith("http://form.example/v1/default/banks/octop/memories")

    def test_pool_keyed_by_api_url_lru(self):
        """客户端池按 (api_url, api_key) 键控复用，LRU 上限 16。"""
        reset_pool_for_tests()
        try:
            a = pool_get_client({"api_url": "http://one.example"})
            b = pool_get_client({"api_url": "http://two.example"})
            c = pool_get_client({"api_url": "http://one.example"})
            assert a is c and a is not b
            assert a.config.api_url == "http://one.example"
            for i in range(20):
                pool_get_client({"api_url": f"http://k{i}.example"})
            from hindsight_client import _POOL
            assert len(_POOL) <= 16
        finally:
            reset_pool_for_tests()

    async def test_retain_fans_out_write_banks(self, wired, monkeypatch):
        _, captured, _ = wired
        monkeypatch.setenv("HINDSIGHT_ADDITIONAL_BANKS", "octop-b,octop")  # 去重：octop 重复项并掉
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] is True
        assert out["banks"] == ["octop", "octop-b"]
        paths = [p for p, _ in captured]
        assert paths == ["/v1/default/banks/octop/memories", "/v1/default/banks/octop-b/memories"]

    async def test_recall_merges_read_banks_dedupe(self, wired, monkeypatch):
        _, captured, responses = wired
        monkeypatch.setenv("HINDSIGHT_ADDITIONAL_BANKS", "octop-b")
        monkeypatch.setenv("HINDSIGHT_RECALL_ADDITIONAL_BANKS", "octop-c")
        responses.extend([
            httpx.Response(200, json={"results": [{"text": "共享事实", "tags": []}, {"text": "A库", "tags": []}]}),
            httpx.Response(200, json={"results": [{"text": "共享事实", "tags": []}]}),
            httpx.Response(200, json={"results": [{"text": "C库", "tags": []}]}),
        ])
        out = json.loads(await plugin_main.memory_recall("q", limit=10))
        assert out["ok"] is True
        texts = [r["text"] for r in out["results"]]
        assert texts == ["共享事实", "A库", "C库"]  # 跨库保序去重
        assert [p for p, _ in captured] == [
            "/v1/default/banks/octop/memories/recall",
            "/v1/default/banks/octop-b/memories/recall",
            "/v1/default/banks/octop-c/memories/recall",
        ]

    async def test_reflect_tags_passthrough(self, wired, monkeypatch):
        _, captured, responses = wired
        monkeypatch.setenv("HINDSIGHT_REFLECT_TAGS", "user,proj")
        monkeypatch.setenv("HINDSIGHT_REFLECT_TAGS_MATCH", "all")
        responses.append(httpx.Response(200, json={"text": "ok"}))
        out = json.loads(await plugin_main.memory_reflect("q", audit=True))
        _, body = captured[0]
        assert body["tags"] == ["user", "proj"] and body["tags_match"] == "all"
        assert out["audit"]["tags"] == ["user", "proj"]  # m7：审计=调用参数回显

    def test_timeout_key_wired(self, monkeypatch):
        monkeypatch.setenv("HINDSIGHT_TIMEOUT", "30")
        cfg = HindsightConfig.from_env()
        assert cfg.timeout == 30.0
        client = HindsightClient(cfg)
        assert client.config.timeout == 30.0

    async def test_recall_budget_echo_effective(self, wired):
        """m6：回显 per-call budget 生效值。"""
        _, _, responses = wired
        responses.append(httpx.Response(200, json={"results": []}))
        out = json.loads(await plugin_main.memory_recall("q", budget="high"))
        assert out["budget"] == "high"


# ------------------------------------------------- loader 集成回归（真机 install 离线替身）

HARNESS_SRC = Path("/root/.hermes/workdir/octop_plugin_dev/octop-harness/src")
_HAS_HARNESS = (HARNESS_SRC / "octop_harness" / "plugins" / "loader.py").is_file()
pytestmark_loader = pytest.mark.skipif(
    not _HAS_HARNESS,
    reason="octop-harness 源码 clone 不在测试机（官方 loader 集成用例需 clone 注入 sys.path）",
)


@ pytestmark_loader
class TestLoaderIntegration:
    """真机 install 打回根因防复发：以官方 load_plugin_dir 真加载入口包。

    早期内部迭代版 main.py 用绝对导入 `from hindsight_client import …`，
    官方 loader 的包形态加载（loader.py L61-85）下必现
    ModuleNotFoundError: No module named 'hindsight_client'（CT111 真机断点 3）。
    本类=离线替身的"真机 install"，未走此面的绿是假绿。
    """

    @ pytest.fixture
    def registry(self):
        sys.path.insert(0, str(HARNESS_SRC))
        from octop_harness.plugins.registry import PluginRegistry

        reg = PluginRegistry()
        reg.clear()
        yield reg
        reg.clear()
        sys.path.remove(str(HARNESS_SRC))

    def test_loader_registers_tools_surface(self, registry, monkeypatch):
        from octop_harness.plugins.loader import load_plugin_dir

        monkeypatch.setenv("HINDSIGHT_PAGE_CREATE_TOOL", "true")  # 全 6 工具门控放开
        monkeypatch.delenv("HINDSIGHT_MEMORY_MODE", raising=False)
        loaded = load_plugin_dir(Path(__file__).resolve().parents[1], install_deps=False)
        assert loaded.manifest.id == "hindsight-tools"
        names = sorted(t.name for t in loaded.tools)
        assert names == sorted([
            "memory_retain", "memory_recall", "memory_reflect",
            "memory_pages_list", "memory_page_create", "memory_bank_stats",
        ]), names
        assert all(t.config_fields for t in loaded.tools)  # 表单字段随包到位
        assert [p.manifest.id for p in registry.all_loaded()] == ["hindsight-tools"]

    def test_loaded_entry_relative_import_resolved(self, registry, monkeypatch):
        """经 loader 加载的 main 模块，其 _hc 即插件目录内模块（相对导入通路）。"""
        from octop_harness.plugins.loader import load_plugin_dir

        monkeypatch.delenv("HINDSIGHT_MEMORY_MODE", raising=False)
        load_plugin_dir(Path(__file__).resolve().parents[1], install_deps=False)
        mod = sys.modules["harness_plugin_hindsight_tools"]
        assert mod._hc.__file__ == str(Path(__file__).resolve().parents[1] / "hindsight_client.py")


# ---------------------------------------------------------- v0.1.4 分库模板主链消费

class TestBankTemplateV014:
    async def test_template_expands_primary_write(self, wired, monkeypatch):
        """v0.1.2：运行码进 {agent_code} 模板，retain 落 octop-<code>。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_code", lambda: "S376V5")
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-S376V5/memories"

    async def test_form_bank_id_beats_template(self, wired, monkeypatch):
        """explicit 表单 bank_id 压过模板展开（含运行码）。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "get_tool_config",
                            lambda name: {"bank_id": "octop-form", "agent_code": "56XNNC"})
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-form/memories"

    async def test_name_falls_back_into_code_variable(self, wired, monkeypatch):
        """v0.1.2 回退链：code 不可得 → {agent_code} 位用清洗后显示名。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_name", lambda: "Ops · 运维工程师")
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-Ops-运维工程师/memories"

    async def test_all_symbol_agent_falls_back_with_warn(self, wired, monkeypatch, caplog):
        """清洗后为空（全符号名）→ 回退全局 bank + WARN（链③）。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_name", lambda: "!!! ???")
        import logging
        with caplog.at_level(logging.WARNING, logger="octop.hindsight"):
            out = json.loads(await plugin_main.memory_retain("x", tags=["keep"]))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop/memories"
        assert "illegal bank name" in caplog.text

    async def test_recall_reads_expanded_bank(self, wired, responses_3, monkeypatch):
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_code", lambda: "TF4G7D")
        out = json.loads(await plugin_main.memory_recall("q"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-TF4G7D/memories/recall"
        assert out["banks"] == ["octop-TF4G7D"]


class TestBankNamingV012:
    """v0.1.2 追加单：运行码模板 + display_name 同步 + 行号禁入。"""

    async def test_display_name_sync_after_retain(self, wired, monkeypatch):
        """retain 成功 → PATCH 卡片显示名（form agent_name），机读 id 不变。"""
        _, captured, _ = wired
        methods = []

        def handler(request: httpx.Request) -> httpx.Response:
            methods.append((request.method, request.url.path, request.content.decode() if request.content else ""))
            return httpx.Response(200, json={"bank_id": request.url.path.rsplit("/", 1)[-1], "success": True, "name": "x"})

        from hindsight_client import HindsightClient, HindsightConfig as HC
        client = HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: client)
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "S376V5", "agent_name": "卡帕西知识库专家"})
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and out["banks"] == ["octop-S376V5"]
        patch_calls = [m for m in methods if m[0] == "PATCH"]
        assert len(patch_calls) == 1 and patch_calls[0][1] == "/v1/default/banks/octop-S376V5"
        assert '"卡帕西知识库专家"' in patch_calls[0][2]
        # 去重：第二次 retain 不再 PATCH
        await plugin_main.memory_retain("y")
        assert len([m for m in methods if m[0] == "PATCH"]) == 1

    async def test_display_sync_failure_never_blocks(self, wired, monkeypatch):
        """PATCH 失败仅 WARN，retain 主链照常成功。"""
        from hindsight_client import HindsightClient, HindsightConfig as HC

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                return httpx.Response(404, json={"detail": "nope"})
            return httpx.Response(200, json={"success": True})

        client = HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: client)
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "56XNNC", "agent_name": "main"})
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] is True  # 显示名同步失败不阻断

    async def test_line_number_never_enters_bank_name(self, wired, monkeypatch):
        """行号禁入：仅有 agent_id=行号 时不得产出 octop-1/octop-2 类 bank 名。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "2")
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop/memories"  # 回退全局

    def test_config_fields_include_identity(self, clean_env):
        fields = []

        class Ctx:
            def tool(self, name, fn, *, description="", config_fields=None):
                fields.append(config_fields)

        plugin_main.setup(Ctx())
        assert fields
        for fl in fields:
            assert {"agent_code", "agent_name"} <= {f["name"] for f in fl}
