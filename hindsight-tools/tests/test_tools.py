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
        assert '"Octop-卡帕西知识库专家"' in patch_calls[0][2]  # v0.1.6 框架前缀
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

    async def test_untranslatable_row_falls_back_global(self, wired, monkeypatch):
        """行号禁入裸名：不可翻译行号（fixture 无 99 行）不得产出 octop-99 类 bank。"""
        _, captured, _ = wired
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "99")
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


# ---------------------------------------------------------- v0.1.3 零配置身份链

import sqlite3 as _sqlite3  # noqa: E402
from hindsight_client import IdentityResolver, reset_identity_resolver_for_tests  # noqa: E402


def _make_agents_db(path, rows=((1, "56XNNC", "main"), (2, "S376V5", "卡帕西知识库专家"))):
    conn = _sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
    conn.executemany("INSERT OR REPLACE INTO agents VALUES (?,?,?)", list(rows))
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def idb(tmp_path, monkeypatch):
    """agents 表 fixture（CT111 真值行 1/2/3 同构）+ resolver 复位。"""
    db = tmp_path / "octop.db"
    _make_agents_db(str(db))
    monkeypatch.delenv("OCTOP_HOME", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    reset_identity_resolver_for_tests(db_path=str(db))
    yield db
    reset_identity_resolver_for_tests()


class TestIdentityV013:
    def test_translate_row_to_code(self, idb):
        r = IdentityResolver(db_path=str(idb))
        assert r.translate("1") == ("56XNNC", "main")
        assert r.translate("2") == ("S376V5", "卡帕西知识库专家")

    def test_non_numeric_row_not_translated(self, idb):
        r = IdentityResolver(db_path=str(idb))
        assert r.translate("default") == ("", "")  # 行号=纯数字面

    def test_missing_table_falls_back(self, tmp_path):
        empty = tmp_path / "empty.db"
        _sqlite3.connect(str(empty)).close()
        r = IdentityResolver(db_path=str(empty))
        assert r.translate("1") == ("", "")  # no such table 吞掉

    def test_cache_hit_no_requery(self, idb):
        import time as _t
        r = IdentityResolver(db_path=str(idb))
        assert r.translate("1") == ("56XNNC", "main")
        _make_agents_db(str(idb), rows=((1, "NEWCODE", "main"),))  # 表级改值
        assert r.translate("1") == ("56XNNC", "main")  # TTL 内命中缓存不重查
        r._cache["1"] = ("56XNNC", "main", _t.monotonic() - 31)  # 推过期
        assert r.translate("1") == ("NEWCODE", "main")  # 30s TTL 重载

    def test_ro_uri_write_rejected(self, idb):
        r = IdentityResolver(db_path=str(idb))
        assert r.translate("1")[0] == "56XNNC"
        conn = _sqlite3.connect(f"file:{idb}?mode=ro", uri=True, timeout=2.0)
        with pytest.raises(_sqlite3.OperationalError):  # 只读 URI 禁写
            conn.execute("UPDATE agents SET name='x' WHERE id=1")
        conn.close()

    def test_pg_missing_warns_quietly(self, idb):
        r = IdentityResolver(db_path=str(idb), env={"DATABASE_URL": "postgres://u@h/db"})
        import logging
        # 本环境无 psycopg → WARN 降级，翻译空、不抛
        assert r.translate("1") == ("", "")

    async def test_e2e_row_number_to_template_bank(self, wired, idb, monkeypatch):
        """端到端判据 5 离线化：agent_id=1（行号）→ octop-56XNNC。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "1")
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-56XNNC/memories"

    async def test_form_agent_code_beats_auto(self, wired, idb, monkeypatch):
        """优先级：表单 agent_code > 自动翻译。"""
        _, captured, _ = wired
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "1")
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "FORMCODE"})
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-FORMCODE/memories"

    def test_octop_home_env_used(self, tmp_path):
        home = tmp_path / "ocho"
        (home).mkdir()
        _make_agents_db(str(home / "octop.db"))
        r = IdentityResolver(env={"OCTOP_HOME": str(home)})
        assert r.translate("1") == ("56XNNC", "main")


class TestIdentityPathV014:
    """v0.1.4 微修单：fallback 判文件不判目录（双环境探针）。"""

    def test_home_fallback_finds_default_db(self, tmp_path, monkeypatch):
        """无 OCTOP_HOME：fixture HOME 下 ~/.octop/octop.db 正确命中。"""
        home = tmp_path / "phome"
        (home / ".octop").mkdir(parents=True)
        _make_agents_db(str(home / ".octop" / "octop.db"))
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.setenv("HOME", str(home))
        r = IdentityResolver()
        assert r._resolve_db_path() == str(home / ".octop" / "octop.db")
        assert r.translate("1") == ("56XNNC", "main")

    def test_dir_exists_without_file_is_none(self, tmp_path, monkeypatch):
        """目录存在、文件不存在 → None（静默回退，不产生 sqlite "file is not a database"）。"""
        home = tmp_path / "empty-home"
        (home / ".octop").mkdir(parents=True)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.setenv("HOME", str(home))
        r = IdentityResolver()
        assert r._resolve_db_path() is None
        assert r.translate("1") == ("", "")

    def test_octop_home_dir_without_file(self, tmp_path):
        """OCTOP_HOME 指到无 octop.db 的目录 → None。"""
        d = tmp_path / "octhome"
        d.mkdir()
        r = IdentityResolver(env={"OCTOP_HOME": str(d)})
        assert r._resolve_db_path() is None
        assert r.translate("1") == ("", "")


class TestWsPassthroughV015:
    """M1：WS 生产形态运行码直通（journal 20:14 实锤盲区）。"""

    def test_runtime_code_passthrough(self, idb):
        r = IdentityResolver(db_path=str(idb))
        # v0.1.7 语义演进：同机 DB 可读时直通反查显示名（fixture 行 2=S376V5）；
        # 无库/查无形态由 TestCodeNameBackfillV017 钉死（v0.1.6 行为保留）
        assert r.translate("S376V5") == ("S376V5", "卡帕西知识库专家")

    def test_pure_digits_stay_row_chain(self, idb):
        """互斥判据：6 位纯数字='123456' 仍走行号链（查无此行=空），不直通。"""
        r = IdentityResolver(db_path=str(idb))
        assert r.translate("123456") == ("", "")
        assert r.translate("1") == ("56XNNC", "main")  # 行号链在位

    def test_near_miss_not_passthrough(self, idb):
        r = IdentityResolver(db_path=str(idb))
        for junk in ("s376v5", "S376V", "S376V55", "OPS · X", "56XNN"):
            assert r.translate(junk) == ("", ""), junk

    async def test_e2e_ws_form_code_lands_template_bank(self, wired, monkeypatch):
        """端到端 WS 形态：agent_id=运行码 → octop-{码}（journal 复现场景）。"""
        _, captured, _ = wired
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "TF4G7D")
        out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-TF4G7D/memories"


class TestDisplayTtlV015:
    """M2：display_name 去重 TTL 化（删库重建不再名字哑巴）。"""

    async def test_dn_no_resend_within_ttl(self, wired, monkeypatch):
        client, _, _ = wired  # wired 已带 PATCH 记录？无——本测试自建
        from hindsight_client import HindsightClient, HindsightConfig as HC
        patches = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                patches.append(request.url.path)
            return httpx.Response(200, json={"success": True, "bank_id": request.url.path.rsplit("/", 1)[-1]})

        client = HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: client)
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "56XNNC", "agent_name": "main"})
        await plugin_main.memory_retain("a")
        await plugin_main.memory_retain("b")
        assert len(patches) == 1  # TTL 窗内不重发

    async def test_dn_resend_after_ttl(self, wired, monkeypatch):
        from hindsight_client import HindsightClient, HindsightConfig as HC
        patches = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                patches.append(1)
            return httpx.Response(200, json={"success": True, "bank_id": request.url.path.rsplit("/", 1)[-1]})

        client = HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: client)
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "56XNNC", "agent_name": "main"})
        await plugin_main.memory_retain("a")
        client._dn_synced[("octop-56XNNC", "Octop-main")] -= 61  # 推过期（v0.1.6 规范键）
        await plugin_main.memory_retain("b")
        assert len(patches) == 2  # 过期重发

    async def test_dn_first_send_after_bank_recreate(self, wired, monkeypatch):
        """删库重建=新进程语义：新 client 实例首写带名（永久集缺陷回归位）。"""
        from hindsight_client import HindsightClient, HindsightConfig as HC
        patches = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                patches.append(request.url.path)
            return httpx.Response(200, json={"success": True, "bank_id": request.url.path.rsplit("/", 1)[-1]})

        def new_client():
            return HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))

        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: new_client())
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {"agent_code": "56XNNC", "agent_name": "main"})
        await plugin_main.memory_retain("a")
        await plugin_main.memory_retain("b")  # 新实例=删库重建后首写
        assert len(patches) == 2


class TestDisplayPrefixAndWsV016:
    """D1 框架前缀（幂等）+ D2 tools 线 WS 等价直通。"""

    async def test_display_prefix_applied_and_idempotent(self, wired, monkeypatch):
        from hindsight_client import HindsightClient, HindsightConfig as HC
        bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True, "bank_id": request.url.path.rsplit("/", 1)[-1]})

        def new_client():
            return HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))

        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: new_client())
        monkeypatch.setattr(plugin_main, "get_tool_config",
                            lambda name: {"agent_code": "S376V5", "agent_name": "卡帕西知识库专家"})
        await plugin_main.memory_retain("a")
        assert bodies == [{"name": "Octop-卡帕西知识库专家"}]  # 拼接
        # 幂等：原名已带前缀不重复拼（换新 client=新去重窗）
        monkeypatch.setattr(plugin_main, "get_tool_config",
                            lambda name: {"agent_code": "S376V5", "agent_name": "Octop-卡帕西知识库专家"})
        await plugin_main.memory_retain("b")
        assert bodies[1] == {"name": "Octop-卡帕西知识库专家"}

    def test_display_prefix_pure_fn(self):
        from hindsight_client import display_with_prefix as dw
        assert dw("main") == "Octop-main"
        assert dw(" Octop-main ") == "Octop-main"  # strip + 幂等
        assert dw("") == ""
        assert dw("octop-小写") == "Octop-octop-小写"  # 仅精确匹配框架前缀

    @pytest.mark.skipif(not _HAS_HARNESS, reason="需 octop-harness clone（logging_scope）")
    async def test_tools_ws_form_direct(self, wired, monkeypatch):
        """D2②：tools 线 WS 等价形态=logging_scope(运行码) → 直通建库。"""
        sys.path.insert(0, str(HARNESS_SRC))
        from octop_harness.observability.logging import logging_scope

        _, captured, _ = wired
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")
        with logging_scope("TF4G7D"):
            out = json.loads(await plugin_main.memory_retain("x"))
        assert out["ok"] and captured[0][0] == "/v1/default/banks/octop-TF4G7D/memories"


class TestCodeNameBackfillV017:
    """v0.1.7 发3 修复：直通形态同机反查显示名（远端行为保留）。"""

    def test_passthrough_backfills_name_from_local_db(self, tmp_path):
        db = tmp_path / "octop.db"
        _make_agents_db(str(db), rows=((2, "S376V5", "卡帕西知识库专家"),))
        r = IdentityResolver(db_path=str(db))
        assert r.translate("S376V5") == ("S376V5", "卡帕西知识库专家")  # 发3 判据
        from hindsight_client import display_with_prefix
        assert display_with_prefix(r.translate("S376V5")[1]) == "Octop-卡帕西知识库专家"

    def test_passthrough_no_db_keeps_empty_name(self, idb):
        """v0.1.6 deviation 场景保留：无库/查无 → 直通名仍空，码不毁。"""
        r = IdentityResolver(db_path="/nonexistent/octop.db")
        assert r.translate("S376V5") == ("S376V5", "")

    async def test_e2e_passthrough_display_with_prefix(self, wired, monkeypatch, tmp_path):
        """端到端发3 形态：直通 + 同机反查 + 前缀出口 = Octop-卡帕西知识库专家。"""
        db = tmp_path / "octop.db"
        _make_agents_db(str(db), rows=((2, "S376V5", "卡帕西知识库专家"),))
        from hindsight_client import HindsightClient, HindsightConfig as HC
        bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH":
                bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True, "bank_id": request.url.path.rsplit("/", 1)[-1]})

        client = HindsightClient(HC.from_env(), transport=httpx.MockTransport(handler))
        monkeypatch.setattr(plugin_main, "get_client", lambda overrides=None, **kw: client)
        monkeypatch.setattr(plugin_main, "get_tool_config", lambda name: {})
        monkeypatch.setattr(plugin_main, "_current_agent_id", lambda: "S376V5")
        reset_identity_resolver_for_tests(db_path=str(db))
        try:
            out = json.loads(await plugin_main.memory_retain("x"))
            assert out["ok"] and out["banks"] == ["octop-S376V5"]
            assert bodies == [{"name": "Octop-卡帕西知识库专家"}]  # 反查名+前缀
        finally:
            reset_identity_resolver_for_tests()


import subprocess as _sp


class TestLoaderCleanSubprocessV0110:
    """教训三固化：loader 集成必须在纯净 sys.path 子进程跑。

    v0.1.3 的 loader 测试与测试套件同进程——sys.path 里已有包目录（conftest
    fixture 注入），函数级绝对 import 炸不了；CT111 真 loader（v0.1.10 banner
    事件）证明该形态是第三类假绿面。本类=真机 install 的无污染替身。
    """

    @staticmethod
    def _probe(pkg_dir, harness_src):
        code = (
            "import sys; sys.path.insert(0, %r);"
            "from octop_harness.plugins.loader import load_plugin_dir;"
            "from pathlib import Path;"
            "loaded = load_plugin_dir(Path(%r), install_deps=False);"
            "print('TOOLS', sorted(t.name for t in loaded.tools));"
            "print('MW', len(loaded.middleware));"
            "mod = sys.modules[[k for k in sys.modules if k.startswith('harness_plugin_')][0]];"
            "ci = getattr(mod, '_capture_identity', None);"
            "print('IDENTITY_FN', callable(ci));"
            "print('ABS_IMPORT_CLEAN', 'from hindsight_client import' not in Path(%r).read_text())"
            % (str(harness_src), str(pkg_dir), str(Path(pkg_dir) / "main.py"))
        )
        cwd = str(Path(pkg_dir).resolve().parent)  # 包父目录=真 install 现场（无包路径入 sys.path）
        env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("HINDSIGHT")}
        r = _sp.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True,
                    timeout=60, env=env)
        return r

    @pytest.mark.skipif(not _HAS_HARNESS, reason="需 octop-harness clone")
    def test_clean_subprocess_load(self):
        pkg = Path(__file__).resolve().parents[1]
        r = self._probe(pkg, HARNESS_SRC)
        assert r.returncode == 0, r.stderr[-600:]
        assert "No module named" not in r.stderr
        assert "TOOLS" in r.stdout, r.stdout + r.stderr
        assert "ABS_IMPORT_CLEAN True" in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------- v0.1.13 熔断状态机

from hindsight_client import HindsightClient as _HC, HindsightConfig as _CFG


def _mc_client(responses, hits):
    def handler(request):
        hits.append(request.url.path)
        if responses:
            return responses.pop(0)
        return httpx.Response(200, json={"success": True, "bank_id": "octop-x"})
    return _HC(_CFG.from_env(), transport=httpx.MockTransport(handler))


class TestCircuitV0113:
    """00:22 ACP 实锤：404 业务态不得进健康熔断；open 有半开恢复；degraded 带元数据。"""

    async def test_404_burst_does_not_open(self):
        hits = []
        client = _mc_client([httpx.Response(404, json={"detail": "Bank 'octop' not found"})] * 5, hits)
        for _ in range(5):
            assert await client.stats("octop") is None
        assert client.circuit_meta() is None  # 404 连击零熔断
        assert len(hits) == 5  # 每次都真发了请求（业务降级不短路）

    async def test_5xx_opens_circuit_fastfail(self):
        import time
        hits = []
        client = _mc_client([httpx.Response(502, text="bad gateway"),
                             httpx.Response(503, text="down")], hits)
        await client.stats("b")
        await client.stats("b")
        meta = client.circuit_meta()
        assert meta and meta["state"] == "open"
        assert isinstance(meta["opened_at"], float) and meta["retry_after_seconds"] > 0
        n = len(hits)
        await client.stats("b")  # 熔断窗内快速失败，不发请求
        assert len(hits) == n

    async def test_half_open_probe_closes(self):
        import time
        hits = []
        responses = [httpx.Response(502, text="x"), httpx.Response(200, json={"bank_id": "b"})]
        client = _mc_client(responses, hits)
        await client.stats("b")  # 502 → open
        assert client.circuit_meta()["state"] == "open"
        client._health_last_fail = time.time() - 31  # 进半开窗（30s+）
        assert client.circuit_meta()["state"] == "half_open"
        assert await client.stats("b") is not None  # 探测放行 → 200
        assert client.circuit_meta() is None  # close

    async def test_401_auth_latch_skips_probe(self):
        hits = []
        client = _mc_client([httpx.Response(401, json={})], hits)
        assert await client.stats("b") is None
        meta = client.circuit_meta()
        assert meta == {"state": "auth", "detail": "credential rejected; restart process to re-probe"}
        n = len(hits)
        await client.stats("b")
        assert len(hits) == n  # auth 闩锁：零请求零探测

    async def test_429_retries_not_health_open(self):
        import hindsight_client as hmc
        hits = []
        client = _mc_client([httpx.Response(429, json={}), httpx.Response(429, json={}),
                             httpx.Response(200, json={"bank_id": "b", "success": True})], hits)
        old = hmc.REFLECT_429_BACKOFF
        hmc.REFLECT_429_BACKOFF = (0.01, 0.01)
        try:
            data = await client.stats("b")  # stats 无 backoff：429=业务失败 None（非熔断）
        finally:
            hmc.REFLECT_429_BACKOFF = old
        assert data is None
        assert client.circuit_meta() is None and len(hits) == 1
    async def test_degraded_payload_carries_meta(self, wired, monkeypatch):
        _, _, responses = wired
        responses.append(httpx.Response(503, text="down"))
        out = json.loads(await plugin_main.memory_bank_stats())
        assert out["ok"] is False
        assert out["circuit"]["state"] == "open"
        assert "retry_after_seconds" in out["circuit"]

    def test_plugin_version_constant(self):
        from hindsight_client import PLUGIN_VERSION
        import re
        assert re.fullmatch(r"0\.\d+\.\d+", PLUGIN_VERSION)
        import yaml, pathlib as _pl
        m = yaml.safe_load((_pl.Path(__file__).parent.parent / "plugin.yaml").read_text())
        assert m["version"] == PLUGIN_VERSION, "banner 常量与 manifest 版本必须单点一致"


class TestZeroArgBanV0114:
    """02:07 CNSVXF 实锤：零参工具被 args=null 序列化击中，harness 拒「参数为空」。"""

    async def test_stats_null_args_lands_ok(self, wired):
        """langchain 真路径钉死：tool_call args=None → pydantic 默认 → ok:true。"""
        client, captured, responses = wired
        responses.append(httpx.Response(200, json={"bank_id": "octop-t", "total_nodes": 3,
                                                   "total_links": 5, "total_documents": 1,
                                                   "pending_operations": 0, "failed_operations": 0}))
        from langchain_core.tools import StructuredTool
        tool = StructuredTool.from_function(
            coroutine=plugin_main.memory_bank_stats, name="memory_bank_stats",
            description="stats")
        fields = tool.args_schema.model_fields
        assert "bank" in fields and not fields["bank"].is_required(), "零参工具禁令：properties 须非空且可缺省"
        # langchain 1.2.2 raw ToolCall(args=None) 在解析层崩（base.py:1372 实测证伪，
        # 生产 null 形态由 ACP 真机判据覆盖）；本用例钉 harness 转换落地形态 args={}
        out = await tool.ainvoke({"type": "tool_call", "name": "memory_bank_stats",
                                  "args": {}, "id": "c1"})
        payload = out.content if hasattr(out, "content") else out
        d = json.loads(payload)
        assert d["ok"] is True, d
        assert captured and captured[-1][0].endswith("/stats")

    async def test_stats_explicit_bank_override(self, wired):
        """显式 bank 覆盖面（跨库只读面）走 resolve_bank explicit 位压身份链。"""
        client, captured, responses = wired
        responses.append(httpx.Response(200, json={"bank_id": "octop-x", "total_nodes": 0}))
        out = json.loads(await plugin_main.memory_bank_stats(bank="octop-x"))
        assert out["ok"] is True
        assert "banks/octop-x/stats" in captured[-1][0]

    async def test_registration_gate_rejects_zero_arg(self):
        """门禁（第五式可执行化）：注册面全工具签名含可选参数。"""
        import inspect
        surface = plugin_main._TOOLS + plugin_main._PAGES_TOOLS + plugin_main._STATS_TOOLS
        assert len(surface) == 6
        for name, fn, *_ in surface:
            params = list(inspect.signature(fn).parameters.values())
            assert params, f"{name} 零参漏网（properties 空=null args 拒）"
        # 只读面两工具须全可选（null args → pydantic defaults 可达）
        rd = [t for t in plugin_main._STATS_TOOLS + plugin_main._PAGES_TOOLS if t[0] in ("memory_bank_stats", "memory_pages_list")]
        assert len(rd) == 2
        for name, fn, *_ in rd:
            params = list(inspect.signature(fn).parameters.values())
            assert all(p.default is not inspect.Parameter.empty for p in params), f"{name} 含必填参数，null args 不可达默认路径"


class TestErrorMappingV0115:
    """第六式（02:33 CNSVXF 三发矩阵）：404 业务 detail 透传，熔断文案只配熔断态。"""

    async def test_404_detail_passthrough(self, wired):
        client, captured, responses = wired
        responses.append(httpx.Response(404, json={"detail": "Bank 'nonexistent-xyz-9527' not found"}))
        out = json.loads(await plugin_main.memory_bank_stats(bank="nonexistent-xyz-9527"))
        assert out["ok"] is False
        assert out["error"] == "Bank 'nonexistent-xyz-9527' not found"  # ②形：原文自证
        assert "circuit" not in out  # 业务错不贴熔断标签

    async def test_404_all_read_tools_detail(self, wired):
        """统一分类器：recall/retain/reflect 三工具同享 detail 透传。"""
        client, captured, responses = wired
        responses.append(httpx.Response(404, json={"detail": "Bank 'z' not found"}))
        out = json.loads(await plugin_main.memory_recall(query="q"))
        assert out["ok"] is False and out["error"] == "Bank 'z' not found"
        responses.append(httpx.Response(404, json={"detail": "Bank 'z' not found"}))
        out = json.loads(await plugin_main.memory_retain(content="c"))
        assert out["ok"] is False and out["error"] == "Bank 'z' not found"
        responses.append(httpx.Response(404, json={"detail": "Bank 'z' not found"}))
        out = json.loads(await plugin_main.memory_reflect(query="q"))
        assert out["ok"] is False and out["error"] == "Bank 'z' not found"

    async def test_5xx_maps_to_unavailable_with_circuit(self, wired):
        client, captured, responses = wired
        responses.append(httpx.Response(502, text="bad gateway"))
        out = json.loads(await plugin_main.memory_bank_stats())
        assert out["ok"] is False
        assert out["error"].startswith("memory backend unavailable")
        assert out["circuit"]["state"] == "open"  # 熔断面文案守恒（v0.1.13 契约不回归）

    async def test_connect_error_maps_to_unavailable(self, wired):
        client, captured, responses = wired
        # 传输故障：MockTransport 换抛异常 handler
        def boom(request):
            raise httpx.ConnectError("connection refused")
        client._transport = httpx.MockTransport(boom)
        out = json.loads(await plugin_main.memory_bank_stats())
        assert out["ok"] is False and out["error"].startswith("memory backend unavailable")
        assert out["circuit"]["state"] == "open"

    async def test_empty_bank_string_falls_back_identity(self, wired):
        """③形保留：显式空串=归一为缺省 → 身份链/默认库（兼容设计）。"""
        client, captured, responses = wired
        responses.append(httpx.Response(200, json={"bank_id": "octop-smoke", "total_nodes": 0}))
        out = json.loads(await plugin_main.memory_bank_stats(bank=""))
        assert out["ok"] is True
        p = captured[-1][0]
        assert p.endswith("/stats") and p.count("/banks/") == 1
        seg = p.split("/banks/")[1].split("/")[0]
        assert seg and seg != "nonexistent-xyz-9527"  # 归一到身份链/默认库（非点名库）
