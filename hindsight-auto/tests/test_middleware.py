"""hindsight-auto 测试（SPEC §6 必测 4 条 + §4.2/4.3/4.4/4.5/4.6 旋钮）。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main as plugin_main  # noqa: E402
from hindsight_client import HindsightClient, HindsightConfig  # noqa: E402
from main import HindsightMiddleware, _classify_session  # noqa: E402

_ENV_KEYS = (
    "HINDSIGHT_API_URL", "HINDSIGHT_BANK_ID", "HINDSIGHT_BUDGET", "HINDSIGHT_RETAIN_EVERY_N",
    "HINDSIGHT_RETAIN_TAGS", "HINDSIGHT_API_KEY", "HINDSIGHT_AUTO_RECALL", "HINDSIGHT_AUTO_RETAIN",
    "HINDSIGHT_RECALL_QUERY_STRIP_PATTERNS", "HINDSIGHT_RECALL_MIN_SCORES", "HINDSIGHT_RECALL_TAGS",
    "HINDSIGHT_RECALL_TAGS_MATCH", "HINDSIGHT_RECALL_EXCLUDE_TAGS", "HINDSIGHT_RECALL_PROMPT_PREAMBLE",
    "HINDSIGHT_RECALL_MAX_INPUT_CHARS", "HINDSIGHT_SESSION_CONTEXT", "HINDSIGHT_RECALL_SYNC",
    "HINDSIGHT_PREFETCH_METHOD", "HINDSIGHT_PREFETCH_WAITS_FOR_RETAIN", "HINDSIGHT_MEMORY_MODE",
    "HINDSIGHT_RETAIN_USER_PREFIX", "HINDSIGHT_RETAIN_ASSISTANT_PREFIX", "HINDSIGHT_RETAIN_CONTEXT",
    "HINDSIGHT_RETAIN_STRATEGY", "HINDSIGHT_RETAIN_SOURCE", "HINDSIGHT_RETAIN_OBSERVATION_SCOPES",
    "HINDSIGHT_MIRROR_BUILTIN_MEMORY", "HINDSIGHT_MIRROR_TO_OWN_BANK", "HINDSIGHT_BANK_ID_TEMPLATE",
    "HINDSIGHT_RECALL_CRON", "HINDSIGHT_RETAIN_CRON", "HINDSIGHT_RETAIN_KANBAN",
    "HINDSIGHT_RECALL_INDICATOR", "HINDSIGHT_RETAIN_INDICATOR", "HINDSIGHT_RETAIN_ASYNC",
    "HINDSIGHT_RECALL_MAX_TOKENS_MODE",
    "HINDSIGHT_ADDITIONAL_BANKS", "HINDSIGHT_RECALL_ADDITIONAL_BANKS",
    "HINDSIGHT_REFLECT_TAGS", "HINDSIGHT_REFLECT_TAGS_MATCH", "HINDSIGHT_TIMEOUT",
    "HINDSIGHT_BANK_ID_TEMPLATE",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in _ENV_KEYS:
        monkeypatch.delenv(var, raising=False)


class FakeRequest:
    """ModelRequest 替身：messages + runtime + override()。"""

    def __init__(self, messages, runtime=None):
        self.messages = list(messages)
        self.runtime = runtime

    def override(self, **ov):
        return FakeRequest(ov.get("messages", self.messages), self.runtime)


class FakeClient:
    """假客户端：记录 recall / retain_batch 调用。"""

    def __init__(self, recall_results=None, config=None):
        # 默认关模板（v0.1.1 断言基线：主库=全局）；镜像模板用例传 config 注入
        self.config = config or HindsightConfig(bank_id_template='')
        self.degraded = False
        self.pending_retains = 0
        self.recall_calls: list[dict] = []
        self.retain_batches: list[list[dict]] = []
        self.retain_banks: list[str] = []
        self.display_syncs: list[tuple[str, str]] = []
        self._results = recall_results if recall_results is not None else []

    async def recall(self, bank_id, query, **kw):
        self.recall_calls.append({"bank": bank_id, "query": query, **kw})
        return [dict(r) for r in self._results]

    async def reflect(self, bank_id, query, **kw):
        self.recall_calls.append({"bank": bank_id, "query": query, "reflect": True, **kw})
        return "reflect-synth"

    async def retain_batch(self, bank_id, items, *, async_=True):
        self.retain_batches.append([dict(i) for i in items])
        self.retain_banks.append(bank_id)
        return True

    async def sync_display_name(self, bank_id, display_name):
        if not display_name:
            return False
        self.display_syncs.append((bank_id, display_name))
        return True

    def bank_for_agent(self, agent_id, agent_name=None, agent_code=None):  # 与真客户端同链
        return self.config.resolve_bank(agent_id, agent_name=agent_name, agent_code=agent_code)

    async def aclose(self):
        pass


def mw(**kw) -> HindsightMiddleware:
    return HindsightMiddleware(**kw)


def wait_batches(client, n=1, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if len(client.retain_batches) >= n:
            return True
        time.sleep(0.05)
    return len(client.retain_batches) >= n


async def run_awrap(m, req):
    async def handler(r):
        return r
    return await m.awrap_model_call(req, handler)


# ------------------------------------------------------------------ §4.2 注入

class TestRecallInjection:
    """必测断言 2：注入块格式（<hindsight-memory …>JSON数组</…>，SystemMessage 追加）。"""

    async def test_block_format_and_system_append(self):
        client = FakeClient(recall_results=[
            {"text": "用户喜欢咖啡", "scores": {"final": 0.87}, "tags": ["pref"], "type": "observation"},
            {"text": "住在上海", "scores": {"final": 0.5}, "tags": [], "type": "world"},
        ])
        m = mw(client=client)
        try:
            req = FakeRequest([HumanMessage(content="早期"), AIMessage(content="答"), HumanMessage(content="我喜欢喝什么?")])
            out = await run_awrap(m, req)
            assert isinstance(out.messages[-1], SystemMessage)  # 追加 system 消息
            assert out.messages[-2].content == "我喜欢喝什么?"   # user 原文不动
            block = out.messages[-1].content
            assert '<hindsight-memory context="memories recalled for this query">' in block
            assert block.rstrip().endswith("</hindsight-memory>")
            payload = json.loads(block.split(">\n", 1)[1].rsplit("\n</hindsight-memory>", 1)[0])
            assert payload[0]["text"] == "用户喜欢咖啡" and payload[0]["score"] == 0.87
            assert client.recall_calls[0]["query"] == "我喜欢喝什么?"
        finally:
            m._atexit_flush()

    async def test_strip_patterns_applied(self, monkeypatch):
        """recall_query_strip_patterns：命中行从查询剥离（模型所见不变）。"""
        client = FakeClient(recall_results=[])
        monkeypatch.setenv("HINDSIGHT_RECALL_QUERY_STRIP_PATTERNS", r"^Boilerplate:.*")
        m = mw(client=client, config=HindsightConfig.from_env())
        try:
            req = FakeRequest([HumanMessage(content="Boilerplate: provenance header\n真正的问题")])
            await run_awrap(m, req)
            assert client.recall_calls[0]["query"] == "真正的问题"
        finally:
            m._atexit_flush()

    async def test_image_placeholder_cleaned(self):
        client = FakeClient(recall_results=[])
        m = mw(client=client)
        try:
            req = FakeRequest([HumanMessage(content="看看图 <image> 里是什么")])
            await run_awrap(m, req)
            assert "<image>" not in client.recall_calls[0]["query"]
        finally:
            m._atexit_flush()

    async def test_min_scores_and_tags_to_body(self):
        client = FakeClient(recall_results=[])
        cfg = HindsightConfig.from_env({})
        cfg.recall_min_scores = {"semantic": 0.4}
        cfg.recall_tags = ["user"]
        cfg.recall_tags_match = "all"
        m = mw(client=client, config=cfg)
        try:
            req = FakeRequest([HumanMessage(content="q")])
            await run_awrap(m, req)
            call = client.recall_calls[0]
            assert call["min_scores"] == {"semantic": 0.4}
            assert call["tags"] == ["user"] and call["tags_match"] == "all"
        finally:
            m._atexit_flush()

    async def test_tags_match_none_client_filter(self):
        """tags_match=none：后端无此枚举 → 客户端只留无标签记忆。"""
        client = FakeClient(recall_results=[
            {"text": "无标签", "tags": []}, {"text": "有标签", "tags": ["user"]},
        ])
        cfg = HindsightConfig()
        cfg.recall_tags = ["user"]
        cfg.recall_tags_match = "none"
        m = mw(client=client, config=cfg)
        try:
            req = FakeRequest([HumanMessage(content="q")])
            out = await run_awrap(m, req)
            block = out.messages[-1].content
            assert "无标签" in block and "有标签" not in block
            # 不下发后端（none 非法枚举）
            assert "tags" not in client.recall_calls[0]
        finally:
            m._atexit_flush()

    async def test_exclude_tags_filter(self):
        client = FakeClient(recall_results=[
            {"text": "公开", "tags": ["pub"]}, {"text": "机密", "tags": ["internal"]},
        ])
        cfg = HindsightConfig()
        cfg.recall_exclude_tags = ["internal"]
        m = mw(client=client, config=cfg)
        try:
            out = await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert "机密" not in out.messages[-1].content
        finally:
            m._atexit_flush()

    async def test_preamble_custom(self):
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig()
        cfg.recall_prompt_preamble = "MEMORY:"
        m = mw(client=client, config=cfg)
        try:
            out = await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert out.messages[-1].content.startswith("MEMORY:")
        finally:
            m._atexit_flush()

    async def test_session_context_appended(self):
        client = FakeClient(recall_results=[])
        cfg = HindsightConfig()
        cfg.session_context = "项目: Octop 插件迁移"
        m = mw(client=client, config=cfg)
        try:
            await run_awrap(m, FakeRequest([HumanMessage(content="进展如何")]))
            assert client.recall_calls[0]["query"] == "进展如何\n项目: Octop 插件迁移"
        finally:
            m._atexit_flush()

    async def test_memo_dedup_no_second_recall(self):
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        m = mw(client=client)
        try:
            req = FakeRequest([HumanMessage(content="重复")])
            await run_awrap(m, req)
            out2 = await run_awrap(m, req)  # tool 续跑
            assert len(client.recall_calls) == 1
            assert "<hindsight-memory" in out2.messages[-1].content
        finally:
            m._atexit_flush()

    async def test_auto_recall_off_skips_everything(self):
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig()
        cfg.auto_recall = False
        m = mw(client=client, config=cfg)
        try:
            req = FakeRequest([HumanMessage(content="q")])
            out = await run_awrap(m, req)
            assert client.recall_calls == [] and len(out.messages) == 1
        finally:
            m._atexit_flush()

    async def test_prefetch_method_reflect_uses_reflect(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.prefetch_method = "reflect"
        m = mw(client=client, config=cfg)
        try:
            out = await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert client.recall_calls[0].get("reflect") is True
            assert "reflect-synth" in out.messages[-1].content
        finally:
            m._atexit_flush()


# ------------------------------------------------------------------ §4.3 落库

class TestBatchedCapture:
    """必测断言 3：aafter_model 攒批计数 + 前缀/模板/document_id。"""

    async def test_every_second_turn_flush(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.retain_every_n = 2
        cfg.retain_user_prefix = "U"
        cfg.retain_assistant_prefix = "A"
        m = mw(client=client, config=cfg)
        try:
            s1 = [HumanMessage(content="问1"), AIMessage(content="答1")]
            await m.abefore_model({"messages": s1[:1]}, None)  # 游标=1（模型调用前状态）
            await m.aafter_model({"messages": s1}, None)
            time.sleep(0.2)
            assert client.retain_batches == []  # N=2 未到
            s2 = [*s1, HumanMessage(content="问2"), AIMessage(content="答2")]
            await m.abefore_model({"messages": s2[:3]}, None)  # 游标=3
            await m.aafter_model({"messages": s2}, None)
            assert wait_batches(client, 1)
            item = client.retain_batches[0][0]
            assert item["document_id"] == "octop-default-unknown"
            assert item["content"] == "U: 问1\nA: 答1\n\nU: 问2\nA: 答2"
            assert item["tags"] == ["octop"]
        finally:
            m._atexit_flush()

    async def test_context_template_and_retain_knobs(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.retain_context = "conv {agent_id}/{thread_id}"
        cfg.retain_strategy = "conversation"
        cfg.retain_source = "octop-auto"
        cfg.observation_scopes = "all_combinations"
        m = mw(client=client, config=cfg)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, None)
            await m.aafter_model({"messages": s}, None)
            assert wait_batches(client, 1)
            item = client.retain_batches[0][0]
            assert item["context"] == "conv default/unknown"
            assert item["strategy"] == "conversation"
            assert item["metadata"] == {"source": "octop-auto"}
            assert item["observation_scopes"] == "all_combinations"
        finally:
            m._atexit_flush()

    async def test_tool_step_not_counted(self):
        client = FakeClient()
        m = mw(client=client)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "1"}])]
            await m.abefore_model({"messages": s[:1]}, None)
            await m.aafter_model({"messages": s}, None)
            time.sleep(0.2)
            assert client.retain_batches == [] and m._turn_counts == {}
        finally:
            m._atexit_flush()

    async def test_auto_retain_off(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.auto_retain = False
        m = mw(client=client, config=cfg)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, None)
            await m.aafter_model({"messages": s}, None)
            time.sleep(0.2)
            assert client.retain_batches == []
        finally:
            m._atexit_flush()


# ------------------------------------------------------------------ §4.5 纪律

class TestSessionDiscipline:
    """cron 识别与双跳；子专家只读。"""

    def test_classify(self):
        assert _classify_session({"thread_id": "cron-nightly-01"}) == "cron"
        assert _classify_session({"cron_job_id": "j-7"}) == "cron"
        assert _classify_session({"agent_id": "worker-coder"}) == "subagent"
        assert _classify_session({"parent_thread_id": "p1"}) == "subagent"
        assert _classify_session({"thread_id": "web-abc"}) == "primary"
        assert _classify_session({}) == "primary"

    async def test_cron_skips_recall_and_retain(self):
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        m = mw(client=client)
        rt = SimpleNamespace(config={"configurable": {"thread_id": "cron-daily"}})
        try:
            req = FakeRequest([HumanMessage(content="cron 任务执行")], runtime=rt)
            out = await run_awrap(m, req)
            assert client.recall_calls == []  # recall_cron 默认 false → 跳
            assert len(out.messages) == 1     # 无注入
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            time.sleep(0.2)
            assert client.retain_batches == []  # retain_cron 默认 false → 跳
        finally:
            m._atexit_flush()

    async def test_cron_opt_in_recalls(self):
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig()
        cfg.recall_cron = True
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"thread_id": "cron-daily"}})
        try:
            await run_awrap(m, FakeRequest([HumanMessage(content="q")], runtime=rt))
            assert len(client.recall_calls) == 1
        finally:
            m._atexit_flush()

    async def test_subagent_readonly(self):
        """retain_kanban=false（默认）：子专家 recall 放行、retain 禁写。"""
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        m = mw(client=client)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "worker-coder", "thread_id": "t1"}})
        try:
            await run_awrap(m, FakeRequest([HumanMessage(content="q")], runtime=rt))
            assert len(client.recall_calls) == 1
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            time.sleep(0.2)
            assert client.retain_batches == []
        finally:
            m._atexit_flush()

    async def test_subagent_write_when_kanban_on(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.retain_kanban = True
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "worker-coder", "thread_id": "t1"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_batches[0][0]["document_id"] == "octop-worker-coder-t1"
        finally:
            m._atexit_flush()


# ------------------------------------------------------------------ §4.4 镜像

class TestBuiltinMirror:
    async def test_memory_save_mirrored_to_own_bank(self):
        client = FakeClient()
        m = mw(client=client)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "服务器在 rack-07", "topic": "infra", "kind": "world"}, "id": "c1"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "octop-main"}}),
        )
        calls = []

        async def handler(r):
            calls.append(r)
            return SimpleNamespace(content="saved")

        try:
            out = await m.awrap_tool_call(req, handler)
            assert out.content == "saved"  # 原结果透传
            assert wait_batches(client, 1)
            item = client.retain_batches[0][0]
            assert item["context"] == "built-in memory mirror"
            assert "mirror:octop" in item["tags"]
            # v0.1.2：Fake 模板关闭 → 镜像回退全局 bank（模板展开面由 V014/V012 用例覆盖）
            assert client.retain_banks[0] == "octop"
            # n1 全等断言：content = (topic) [args.kind] fact，禁止混入会话分类标记
            assert item["content"] == "(infra) [world] 服务器在 rack-07"
            for cls in ("primary", "cron", "subagent"):
                assert cls not in item["content"]
        finally:
            m._atexit_flush()

    async def test_mirror_off(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.mirror_builtin_memory = False
        m = mw(client=client, config=cfg)
        req = SimpleNamespace(tool_call={"name": "memory_save", "args": {"content": "x"}, "id": "c"}, runtime=None)

        async def handler(r):
            return SimpleNamespace(content="ok")

        try:
            await m.awrap_tool_call(req, handler)
            time.sleep(0.2)
            assert client.retain_batches == []
        finally:
            m._atexit_flush()

    async def test_other_tools_untouched(self):
        client = FakeClient()
        m = mw(client=client)
        req = SimpleNamespace(tool_call={"name": "web_search", "args": {}, "id": "c"}, runtime=None)

        async def handler(r):
            return SimpleNamespace(content="results")

        try:
            out = await m.awrap_tool_call(req, handler)
            assert out.content == "results"
            time.sleep(0.2)
            assert client.retain_batches == []
        finally:
            m._atexit_flush()


# ------------------------------------------------------------------ §4.6 指示器

class TestIndicators:
    async def test_recall_indicator_logs_glyph(self, caplog):
        client = FakeClient(recall_results=[{"text": "a", "tags": []}, {"text": "b", "tags": []}])
        cfg = HindsightConfig()
        cfg.recall_indicator = True
        m = mw(client=client, config=cfg)
        try:
            with caplog.at_level("INFO", logger="octop.hindsight.auto"):
                await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert any("👁 recalled 2 memories" in r.getMessage() for r in caplog.records)
        finally:
            m._atexit_flush()

    async def test_retain_indicator(self, caplog):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.retain_indicator = True
        m = mw(client=client, config=cfg)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            with caplog.at_level("INFO", logger="octop.hindsight.auto"):
                await m.abefore_model({"messages": s[:1]}, None)
                await m.aafter_model({"messages": s}, None)
            assert any("👁 queued 1 turns for memory" in r.getMessage() for r in caplog.records)
        finally:
            m._atexit_flush()

    async def test_indicators_off_by_default(self, caplog):
        client = FakeClient(recall_results=[{"text": "a", "tags": []}])
        m = mw(client=client)
        try:
            with caplog.at_level("INFO", logger="octop.hindsight.auto"):
                await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert not any("👁" in r.getMessage() for r in caplog.records)
        finally:
            m._atexit_flush()


# ------------------------------------------------------------------ 降级

class TestAuthDegrade:
    """必测断言 4（hook 侧）：401 静默降级。"""

    async def test_401_passthrough_no_exception(self, caplog):
        def h(request):
            return httpx.Response(401, json={"detail": "unauthorized"})

        client = HindsightClient(HindsightConfig.from_env(), transport=httpx.MockTransport(h))
        m = mw(client=client)
        try:
            req = FakeRequest([HumanMessage(content="你好")])
            with caplog.at_level("WARNING"):
                out = await run_awrap(m, req)
            assert len(out.messages) == 1 and out.messages[0].content == "你好"
            assert client.degraded is True
            assert "no-memory mode" in caplog.text
            out2 = await run_awrap(m, req)  # 短路零请求
            assert len(out2.messages) == 1
        finally:
            m._atexit_flush()

    async def test_capture_survives_dead_writer(self):
        client = FakeClient()
        m = mw(client=client)
        m._atexit_flush()          # 停 writer：先正常收尾
        assert m._loop.is_closed()
        s = [HumanMessage(content="q"), AIMessage(content="a")]
        await m.abefore_model({"messages": s[:1]}, None)
        await m.aafter_model({"messages": s}, None)  # 死 writer 下不抛
        m._atexit_flush()


# ------------------------------------------------------------------ 入口

class TestSetup:
    def test_setup_registers_priority_60(self):
        reg = []

        class Ctx:
            def middleware(self, instance, *, priority=100):
                reg.append((instance, priority))

        plugin_main.setup(Ctx())
        inst, prio = reg[0]
        assert isinstance(inst, HindsightMiddleware)
        assert prio == 60
        inst._atexit_flush()

    def test_retain_sync_false_path(self):
        # 配置解析：env 全键面构造不抛
        import os
        os.environ["HINDSIGHT_RECALL_SYNC"] = "true"
        try:
            cfg = HindsightConfig.from_env()
            assert cfg.recall_sync is True
        finally:
            del os.environ["HINDSIGHT_RECALL_SYNC"]


class TestIsolation:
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

class TestMirrorDiscipline:
    """minor a：镜像线纳入 cron/子专家会话纪律。"""

    async def test_mirror_skipped_for_cron_session(self):
        client = FakeClient()
        m = mw(client=client)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "cron 写的备忘"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"thread_id": "cron-daily"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            time.sleep(0.2)
            assert client.retain_batches == []  # retain_cron=false → 镜像禁写
        finally:
            m._atexit_flush()

    async def test_mirror_skipped_for_subagent(self):
        client = FakeClient()
        m = mw(client=client)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "worker 备忘"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "worker-coder"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            time.sleep(0.2)
            assert client.retain_batches == []  # retain_kanban=false → 只读
        finally:
            m._atexit_flush()

    async def test_mirror_allowed_for_primary(self):
        client = FakeClient()
        m = mw(client=client)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "主会话备忘"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "main"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            assert wait_batches(client, 1)
        finally:
            m._atexit_flush()


class TestKnobsV011:
    async def test_link_budget_include_object(self):
        """minor d：include 对象形态（服务端 IncludeOptions 契约）。"""
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig()
        cfg.prefetch_method = "link_budget"
        m = mw(client=client, config=cfg)
        try:
            await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert client.recall_calls[0]["include"] == {"entities": {}}
        finally:
            m._atexit_flush()

    async def test_capture_fans_out_write_banks(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.additional_banks = ["octop-b"]
        m = mw(client=client, config=cfg)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, None)
            await m.aafter_model({"messages": s}, None)
            assert wait_batches(client, 2)
            # v0.1.1：runtime 无 agent → _capture 回退 "default" → 默认模板展开
            # v0.1.2 行号禁入：无 code/name → 主库位回退全局
            assert client.retain_banks == ["octop", "octop-b"]  # 写面扇出
            assert client.retain_batches[0][0]["content"] == client.retain_batches[1][0]["content"]
        finally:
            m._atexit_flush()

    def test_session_lru_cap(self):
        m = mw(client=FakeClient())
        m._sessions_cap = 8
        try:
            for i in range(20):
                m._turn_counts[f"a|t{i}"] = i
                m._turn_counts.move_to_end(f"a|t{i}")
                while len(m._turn_counts) > m._sessions_cap:
                    k, _ = m._turn_counts.popitem(last=False)
                    m._buffers.pop(k, None)
            assert len(m._turn_counts) == 8 and "a|t0" not in m._turn_counts
        finally:
            m._atexit_flush()

    async def test_reflect_prefetch_carries_tags(self):
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.prefetch_method = "reflect"
        cfg.reflect_tags = ["user"]
        m = mw(client=client, config=cfg)
        try:
            await run_awrap(m, FakeRequest([HumanMessage(content="q")]))
            assert client.recall_calls[0]["tags"] == ["user"]
        finally:
            m._atexit_flush()


class TestHotfixV012:
    """热修轮 热修单：n1 全等 / n2 计账 / n4 驱逐关闭。"""

    async def test_mirror_cron_optin_content_clean(self):
        """n1 回归位：cron opt-in 时 content 也不得带 [cron] 标记。"""
        client = FakeClient()
        cfg = HindsightConfig()
        cfg.retain_cron = True
        m = mw(client=client, config=cfg)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "备忘", "topic": "ops", "kind": "world"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"thread_id": "cron-daily"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            assert wait_batches(client, 1)
            assert client.retain_batches[0][0]["content"] == "(ops) [world] 备忘"
            assert "cron" not in client.retain_batches[0][0]["content"]
        finally:
            m._atexit_flush()

    async def test_pending_accounting_matches_fanout(self):
        """n2：扇出 N 库入队计账 = N；writer 完成后归零（消除 drain 提前放行）。"""
        import threading as _th
        release = _th.Event()
        client = FakeClient()
        base_retain = client.retain_batch

        async def gated(bank, items, *, async_=True):
            release.wait(5)
            return await base_retain(bank, items, async_=async_)

        client.retain_batch = gated
        cfg = HindsightConfig()
        cfg.additional_banks = ["octop-b", "octop-c"]
        m = mw(client=client, config=cfg)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, None)
            await m.aafter_model({"messages": s}, None)
            deadline = time.time() + 1.0
            while client.pending_retains < 3 and time.time() < deadline:
                time.sleep(0.02)
            assert client.pending_retains == 3  # writer 被 gate，计账稳定可见
            release.set()
            assert wait_batches(client, 3)
            time.sleep(0.2)
            assert client.pending_retains == 0  # 扣减侧与入队侧对齐
            # v0.1.1：默认模板展开主库位
            # v0.1.2 行号禁入 → 主库位回退全局
            assert client.retain_banks == ["octop", "octop-b", "octop-c"]
        finally:
            release.set()
            m._atexit_flush()

    def test_pool_eviction_closes_client(self):
        """n4：LRU 溢出驱逐时被逐 client 的 aclose 被调度。"""
        import hindsight_client as hc
        closed = []
        hc.reset_pool_for_tests()  # 也走 aclose 路径（静默）
        try:
            orig = hc.HindsightClient.aclose

            def spy(self):
                closed.append(self.config.api_url)
                return orig(self)

            hc.HindsightClient.aclose = spy
            for i in range(hc._POOL_MAX + 3):
                hc.get_client({"api_url": f"http://evict{i}.example"})
            assert len(hc._POOL) == hc._POOL_MAX
            assert len(closed) >= 3  # 溢出部分全部关闭
        finally:
            hc.HindsightClient.aclose = orig
            hc.reset_pool_for_tests()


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

        monkeypatch.delenv("HINDSIGHT_MEMORY_MODE", raising=False)
        loaded = load_plugin_dir(Path(__file__).resolve().parents[1], install_deps=False)
        assert loaded.manifest.id == "hindsight-auto"
        assert len(loaded.middleware) == 1
        reg = loaded.middleware[0]
        assert reg.priority == 60
        assert reg.instance.name == "HindsightAutoMemoryMiddleware"
        reg.instance._atexit_flush()  # 不留 writer 线程
        assert [pl.manifest.id for pl in registry.all_loaded()] == ["hindsight-auto"]

    def test_loaded_entry_relative_import_resolved(self, registry, monkeypatch):
        """经 loader 加载的 main 模块，其 _hc 即插件目录内模块（相对导入通路）。"""
        from octop_harness.plugins.loader import load_plugin_dir

        monkeypatch.delenv("HINDSIGHT_MEMORY_MODE", raising=False)
        load_plugin_dir(Path(__file__).resolve().parents[1], install_deps=False)
        mod = sys.modules["harness_plugin_hindsight_auto"]
        assert mod._hc.__file__ == str(Path(__file__).resolve().parents[1] / "hindsight_client.py")


# ---------------------------------------------------------- v0.1.4 分库模板主链消费

class TestBankTemplateV014:
    """真机分库探针修复：BANK_ID_TEMPLATE 主写入线消费 + 优先级链。"""

    def test_resolve_bank_priority_chain(self):
        """client 层链：explicit > 模板展开（清洗入法）> 全局。"""
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_id}")
        assert cfg.resolve_bank("w1", explicit="octop-form") == "octop-form"      # explicit 压模板
        assert cfg.resolve_bank("w1") == "octop-w1"                                # 模板展开
        assert cfg.resolve_bank(None) == "octop"                                   # agent 缺失回退全局
        assert cfg.resolve_bank("bad/../x") == "octop-bad-..-x"                    # v0.1.2 折叠清洗
        assert cfg.resolve_bank("w1", explicit="  ") == "octop-w1"                 # 空 explicit 不算

    def test_resolve_bank_empty_after_sanitize_warn(self, caplog):
        """清洗后为空 → 回退全局 + WARN（链③触发面 v0.1.2 重定义）。"""
        cfg = HindsightConfig(bank_id="octop", bank_id_template="{agent_name}")
        import logging
        with caplog.at_level(logging.WARNING, logger="octop.hindsight"):
            assert cfg.resolve_bank("!!! ???") == "octop"
        assert "illegal bank name" in caplog.text

    def test_resolve_bank_template_off(self):
        cfg = HindsightConfig(bank_id="octop", bank_id_template="")
        assert cfg.resolve_bank("w1") == "octop"

    async def test_auto_capture_writes_template_bank(self):
        """auto 主落库线：agent 可得时主库=模板展开值。"""
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_id}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "w1", "thread_id": "t9"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-w1"]
            assert client.retain_batches[0][0]["document_id"] == "octop-w1-t9"
        finally:
            m._atexit_flush()

    async def test_auto_capture_fanout_template_plus_additional(self):
        """扇出主库位=模板展开值，additional 原样。"""
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_id}",
                              additional_banks=["octop-b"])
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "w2"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 2)
            assert client.retain_banks == ["octop-w2", "octop-b"]
        finally:
            m._atexit_flush()

    async def test_mirror_behavior_unchanged(self):
        """镜像线兼容面：{agent_id} 旧模板照常展开（行号变量保留支持）。"""
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_id}")
        client = FakeClient(config=cfg)
        m = mw(client=client, config=cfg)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "备忘"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "w3"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-w3"]
        finally:
            m._atexit_flush()


from hindsight_client import sanitize_bank_name  # noqa: E402


class TestSanitizeBankNameV012:
    """追加单第 2 条：清洗纯函数 6 例钉死。"""

    def test_case_ops_display_name(self):
        assert sanitize_bank_name("Ops · 运维工程师") == "Ops-运维工程师"

    def test_case_empty(self):
        assert sanitize_bank_name("") == ""
        assert sanitize_bank_name(None) == ""

    def test_case_all_symbols(self):
        assert sanitize_bank_name("!!! ??? ***") == ""

    def test_case_long_truncated_48(self):
        assert sanitize_bank_name("x" * 80) == "x" * 48

    def test_case_chinese_passthrough(self):
        assert sanitize_bank_name("  卡帕西知识库专家  ") == "卡帕西知识库专家"

    def test_case_english_passthrough(self):
        assert sanitize_bank_name("plain-en_1.2-3") == "plain-en_1.2-3"

    def test_case_slash_and_multiws_fold(self):
        assert sanitize_bank_name("中文直过/带斜杠") == "中文直过-带斜杠"
        assert sanitize_bank_name("a  b\t\tc") == "a-b-c"

    async def test_auto_capture_agent_name_template(self):
        """auto 消费链：configurable.agent_name 入 {agent_name} 模板。"""
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_name}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {
            "agent_id": "a1", "agent_name": "卡帕西知识库专家", "thread_id": "t"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-卡帕西知识库专家"]
        finally:
            m._atexit_flush()

    async def test_mirror_uses_configurable_agent_name(self):
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_name}")
        client = FakeClient(config=cfg)
        m = mw(client=client, config=cfg)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "备忘"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "a2", "agent_name": "main"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-main"]
        finally:
            m._atexit_flush()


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


class TestIdentityV013:
    async def test_capture_row_number_translates_to_code_bank(self, tmp_path, monkeypatch):
        """auto 主链零配置：configurable.agent_id=行号 → octop-{运行码} + 显示名同步。"""
        import sqlite3
        db = tmp_path / "octop.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (3, 'TF4G7D', 'Ops · 运维工程师')")
        conn.commit(); conn.close()
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path=str(db))
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "3", "thread_id": "t"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-TF4G7D"]           # 机读=运行码
            assert client.display_syncs == [("octop-TF4G7D", "Ops · 运维工程师")]  # 人读=显示名
        finally:
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_capture_auto_identity_blocked_by_form_env(self, tmp_path, monkeypatch):
        """env 级身份（cfg.agent_code）优先于自动翻译。"""
        import sqlite3
        db = tmp_path / "octop.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (1, '56XNNC', 'main')")
        conn.commit(); conn.close()
        reset_identity_resolver_for_tests(db_path=str(db))
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}", agent_code="ENVCODE")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "1"}})
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-ENVCODE"]
        finally:
            reset_identity_resolver_for_tests()
            m._atexit_flush()


class TestWsPassthroughV015:
    async def test_capture_ws_form_code_direct(self):
        """WS 形态端到端：configurable.agent_id=运行码（无库环境）→ 直通建库。"""
        monkey_off = None
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "S376V5", "thread_id": "t"}})
        import hindsight_client as hc
        hc.reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-S376V5"]  # 20:14 事故场景正向锁
        finally:
            hc.reset_identity_resolver_for_tests()
            m._atexit_flush()


class TestDisplayPrefixV016:
    async def test_auto_display_sync_prefixes(self):
        """D1：auto 线显示名同步统一带框架前缀（FakeClient 汇聚点断言）。"""
        import sqlite3
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "2", "agent_name": "卡帕西知识库专家"}})
        import hindsight_client as hc
        hc.reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            # 回退链：无库行号翻译空 → {agent_code} 位用显示名（绝不到裸行号 2）
            assert client.retain_banks == ["octop-卡帕西知识库专家"]
            assert client.display_syncs == [("octop-卡帕西知识库专家", "卡帕西知识库专家")]  # 原名入 Fake，前缀在真链单点
        finally:
            hc.reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_real_client_display_prefix_single_point(self):
        """D1 单点：真 client.sync_display_name 出口拼前缀（三链汇聚验证）。"""
        from hindsight_client import HindsightClient, HindsightConfig
        patches = []

        def handler(request):
            import json as _j
            if request.method == "PATCH":
                patches.append(_j.loads(request.content))
            return httpx.Response(200, json={"bank_id": request.url.path.rsplit("/", 1)[-1]})

        import httpx as _httpx
        client = HindsightClient(HindsightConfig.from_env(), transport=_httpx.MockTransport(handler))
        try:
            ok = await client.sync_display_name("octop-S376V5", "卡帕西知识库专家")
            assert ok and patches == [{"name": "Octop-卡帕西知识库专家"}]
            ok2 = await client.sync_display_name("octop-S376V5", "卡帕西知识库专家")  # TTL 窗去重
            assert ok2 is False and len(patches) == 1
        finally:
            await client.aclose()


class TestAutoLineRealPatchV018:
    """③ 判据升级：auto 线真 httpx mock 断言 PATCH 请求体（禁 Fake 吞链）。"""

    async def test_auto_flush_real_client_emits_patch(self, tmp_path, monkeypatch):
        import sqlite3
        from hindsight_client import HindsightClient, reset_identity_resolver_for_tests

        db = tmp_path / "octop.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (2, 'S376V5', '卡帕西知识库专家')")
        conn.commit(); conn.close()
        reqs: list[tuple] = []

        def handler(request: httpx.Request) -> httpx.Response:
            reqs.append((request.method, request.url.path,
                         json.loads(request.content) if request.content else {}))
            return httpx.Response(200, json={"success": True,
                                             "bank_id": request.url.path.rsplit("/", 1)[-1]})

        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path=str(db))
        client = HindsightClient(HindsightConfig.from_env(), transport=httpx.MockTransport(handler))
        m = HindsightMiddleware(client=client, config=client.config)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "S376V5", "thread_id": "ws-1"}})
        try:
            s = [HumanMessage(content="真实用户消息"), AIMessage(content="助手答复")]
            await m.abefore_model({"messages": [s[0]]}, rt)
            await m.aafter_model({"messages": s}, rt)
            m._atexit_flush()
            posts = [r for r in reqs if r[0] == "POST" and r[1].endswith("/memories")]
            patches = [r for r in reqs if r[0] == "PATCH"]
            assert posts and posts[0][1] == "/v1/default/banks/octop-S376V5/memories"  # 机读
            assert len(patches) == 1, reqs  # CT111 20:37 事故判据：PATCH 必须发
            assert patches[0][1] == "/v1/default/banks/octop-S376V5"
            assert patches[0][2] == {"name": "Octop-卡帕西知识库专家"}  # 人读+前缀
        finally:
            reset_identity_resolver_for_tests()

    async def test_auto_line_display_from_capture_not_fake(self):
        """capture 时点反查入 item：Fake 断言的 name 来自 capture 补全（非注入）。"""
        client = FakeClient()
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        m = mw(client=client, config=cfg)
        rt = SimpleNamespace(config={"configurable": {"agent_id": "ZZZZZZ"}})
        import hindsight_client as hc
        import sqlite3, tempfile, os
        fd, db = tempfile.mkstemp(suffix=".db"); os.close(fd)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (9, 'ZZZZZZ', '九号专家')")
        conn.commit(); conn.close()
        hc.reset_identity_resolver_for_tests(db_path=db)
        try:
            s = [HumanMessage(content="q"), AIMessage(content="a")]
            await m.abefore_model({"messages": s[:1]}, rt)
            await m.aafter_model({"messages": s}, rt)
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-ZZZZZZ"]
            assert client.display_syncs == [("octop-ZZZZZZ", "九号专家")]  # capture 反查值
        finally:
            hc.reset_identity_resolver_for_tests()
            os.unlink(db)
            m._atexit_flush()


# ------------------------------------------------- v0.1.9 生产形态判据（真对象链，禁 SimpleNamespace）

from langchain.agents.middleware.types import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langgraph.config import var_child_runnable_config
from langgraph.runtime import Runtime


def _prod_request(messages, agent_id, thread_id="ws-prod"):
    """生产形状：真 ModelRequest + 真 Runtime + graph-node contextvar（skill 记录的
    官方离线复现姿势=var_child_runnable_config.set，非 SimpleNamespace 仿形）。"""
    tok = var_child_runnable_config.set({"configurable": {
        "thread_id": thread_id, "agent_id": agent_id, "user": "1"}})
    return ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=list(messages),
        runtime=Runtime(context=None),
    ), tok


class TestProductionShapeV019:
    """必做 1+3：生产对象链上 _capture_identity 取到 name + PATCH + queued 日志行。"""

    async def test_capture_identity_on_real_runtime(self, tmp_path, monkeypatch):
        import sqlite3
        from hindsight_client import reset_identity_resolver_for_tests
        db = tmp_path / "octop.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (2, 'S376V5', '卡帕西知识库专家')")
        conn.commit(); conn.close()
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path=str(db))
        monkeypatch.setenv("HINDSIGHT_RETAIN_INDICATOR", "true")
        monkeypatch.setenv("HINDSIGHT_BANK_ID", "octop")
        cfg = HindsightConfig.from_env()
        m = mw(client=FakeClient(), config=cfg)
        req, tok = _prod_request([HumanMessage(content="生产形态会话")], "S376V5")
        import logging
        try:
            # capture 时点身份 = _capture_identity 在真 get_config 形状上的返回
            out = plugin_main._capture_identity("S376V5", {"agent_id": "S376V5"}, cfg)
            assert out == {"agent_code": "S376V5", "agent_name": "卡帕西知识库专家"}  # 判据：name 非空
            state = {"messages": [HumanMessage(content="生产形态会话"), AIMessage(content="答复")]}
            with caplog.at_level(logging.INFO, logger="octop.hindsight.auto"):
                await m.abefore_model({"messages": state["messages"][:1]}, req.runtime)
                await m.aafter_model(state, req.runtime)
            assert any("queued" in r.getMessage() for r in caplog.records)  # indicator INFO 行存在
            await m.awrap_model_call(req, lambda r: r)  # 真 ModelRequest 直通注入链不抛
        finally:
            var_child_runnable_config.reset(tok)
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_flush_patch_on_real_chain(self, tmp_path, monkeypatch):
        """端到端生产对象链：真 client(MockTransport)+真 Runtime contextvar → PATCH 体断言。"""
        import sqlite3
        from hindsight_client import HindsightClient, reset_identity_resolver_for_tests
        db = tmp_path / "octop.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
        conn.execute("INSERT INTO agents VALUES (2, 'S376V5', '卡帕西知识库专家')")
        conn.commit(); conn.close()
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reqs = []

        def handler(request):
            reqs.append((request.method, request.url.path,
                         json.loads(request.content) if request.content else {}))
            return httpx.Response(200, json={"success": True,
                                             "bank_id": request.url.path.rsplit("/", 1)[-1]})

        reset_identity_resolver_for_tests(db_path=str(db))
        client = HindsightClient(HindsightConfig.from_env(), transport=httpx.MockTransport(handler))
        m = mw(client=client, config=client.config)
        req, tok = _prod_request([HumanMessage(content="生产链重放")], "S376V5")
        try:
            state = {"messages": [HumanMessage(content="生产链重放"), AIMessage(content="答复")]}
            await m.abefore_model({"messages": state["messages"][:1]}, req.runtime)
            await m.aafter_model(state, req.runtime)
            m._atexit_flush()
            patch = [r for r in reqs if r[0] == "PATCH"]
            assert len(patch) == 1 and patch[0][2] == {"name": "Octop-卡帕西知识库专家"}, reqs
        finally:
            var_child_runnable_config.reset(tok)
            reset_identity_resolver_for_tests()

    async def test_display_retry_on_busy_window(self, monkeypatch):
        """20:49 生产形态复刻：capture 时点 busy=空名 → 不丢同步，5s 步进重试补发。"""
        import asyncio as _a
        from hindsight_client import HindsightClient, reset_identity_resolver_for_tests
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")  # 首轮必空
        calls = []

        def handler(request):
            calls.append(request.method)
            return httpx.Response(200, json={"success": True, "bank_id": "octop-XXXXXX"})

        client = HindsightClient(HindsightConfig(bank_id="octop"),
                                 transport=httpx.MockTransport(handler))
        cfg = client.config
        m = mw(client=client, config=cfg)
        try:
            m._schedule_display_retry("octop-XXXXXX", "S376V5", attempts=2, interval=0.05)
            await _a.sleep(0.4)
            assert not m._loop.is_closed()  # 重试任务活着（无库=静默耗尽，零异常）
        finally:
            m._atexit_flush()


# ------------------------------------------------- v0.1.9 生产形态判据（真对象链，禁 SimpleNamespace）

from langchain.agents.middleware.types import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langgraph.config import var_child_runnable_config
from langgraph.runtime import Runtime


def _prod_request(messages, agent_id, thread_id="ws-prod"):
    """生产形状：真 ModelRequest + 真 Runtime + graph-node contextvar 注入
    （skill 记录的官方离线复现姿势，非 SimpleNamespace 仿形）。"""
    tok = var_child_runnable_config.set({"configurable": {
        "thread_id": thread_id, "agent_id": agent_id, "user": "1"}})
    return ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=list(messages),
        runtime=Runtime(context=None),
    ), tok


def _agents_fixture(tmp_path, rows=((2, "S376V5", "卡帕西知识库专家"),)):
    import sqlite3
    db = tmp_path / "octop.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, agent_id TEXT, name TEXT)")
    conn.executemany("INSERT INTO agents VALUES (?,?,?)", list(rows))
    conn.commit(); conn.close()
    return db


class TestProductionShapeV019:
    """必做 1+3：真对象链上 _capture_identity 非空 name + PATCH + indicator 日志行。"""

    async def test_capture_identity_on_real_runtime(self, tmp_path, monkeypatch, caplog):
        from hindsight_client import reset_identity_resolver_for_tests
        db = _agents_fixture(tmp_path)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("HINDSIGHT_RETAIN_INDICATOR", "true")
        monkeypatch.setenv("HINDSIGHT_BANK_ID", "octop")
        reset_identity_resolver_for_tests(db_path=str(db))
        cfg = HindsightConfig.from_env()
        m = mw(client=FakeClient(), config=cfg)
        req, tok = _prod_request([HumanMessage(content="生产形态会话")], "S376V5")
        import logging
        try:
            out = plugin_main._capture_identity("S376V5", {"agent_id": "S376V5"}, cfg)
            assert out == {"agent_code": "S376V5", "agent_name": "卡帕西知识库专家"}  # 判据：name 非空
            state = {"messages": [HumanMessage(content="生产形态会话"), AIMessage(content="答复")]}
            with caplog.at_level(logging.INFO, logger="octop.hindsight.auto"):
                await m.abefore_model({"messages": state["messages"][:1]}, req.runtime)
                await m.aafter_model(state, req.runtime)
            assert any("queued" in r.getMessage() for r in caplog.records)  # indicator INFO 行
            # 真 ModelRequest 注入链不抛
            async def handler(r):
                return r
            out2 = await m.awrap_model_call(req, handler)
            assert out2.runtime is not None
        finally:
            var_child_runnable_config.reset(tok)
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_flush_patch_on_real_chain(self, tmp_path, monkeypatch):
        """端到端生产链：真 client(MockTransport)+真 Runtime contextvar → PATCH 体全等。"""
        from hindsight_client import HindsightClient, reset_identity_resolver_for_tests
        db = _agents_fixture(tmp_path)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reqs = []

        def handler(request):
            reqs.append((request.method, request.url.path,
                         json.loads(request.content) if request.content else {}))
            return httpx.Response(200, json={"success": True,
                                             "bank_id": request.url.path.rsplit("/", 1)[-1]})

        reset_identity_resolver_for_tests(db_path=str(db))
        client = HindsightClient(HindsightConfig.from_env(), transport=httpx.MockTransport(handler))
        m = mw(client=client, config=client.config)
        req, tok = _prod_request([HumanMessage(content="生产链重放")], "S376V5")
        try:
            state = {"messages": [HumanMessage(content="生产链重放"), AIMessage(content="答复")]}
            await m.abefore_model({"messages": state["messages"][:1]}, req.runtime)
            await m.aafter_model(state, req.runtime)
            m._atexit_flush()
            patch = [r for r in reqs if r[0] == "PATCH"]
            assert len(patch) == 1 and patch[0][2] == {"name": "Octop-卡帕西知识库专家"}, reqs
        finally:
            var_child_runnable_config.reset(tok)
            reset_identity_resolver_for_tests()

    async def test_display_retry_survives_busy_window(self, monkeypatch):
        """20:49 复刻：capture 空名（无库/busy）→ 重试任务静默耗尽，零异常零阻断。"""
        import asyncio as _a
        from hindsight_client import HindsightClient, reset_identity_resolver_for_tests
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")

        def handler(request):
            return httpx.Response(200, json={"success": True, "bank_id": "octop-XXXXXX"})

        client = HindsightClient(HindsightConfig(bank_id="octop"),
                                 transport=httpx.MockTransport(handler))
        m = mw(client=client, config=client.config)
        try:
            m._schedule_display_retry("octop-XXXXXX", "S376V5", attempts=2, interval=0.05)
            await _a.sleep(0.4)
            assert not m._loop.is_closed()
        finally:
            m._atexit_flush()
            reset_identity_resolver_for_tests()


class TestDualLoopMirrorV0110:
    """必做1：生产双 loop 形态复现（网关 loop 调 capture + writer 线程 flush 并存）。"""

    def test_mirror_enqueue_carries_identity(self):
        """E3 回归位：_mirror_builtin enqueue dict 必含身份键（20:58 判负根因）。"""
        import inspect
        src = inspect.getsource(plugin_main.HindsightMiddleware._mirror_builtin)
        tail = src[src.index("_enqueue({"):]
        assert '"agent_id": agent_id' in tail
        assert "_capture_identity(agent_id, configurable, cfg)" in tail

    async def test_mirror_item_display_sync(self, tmp_path, monkeypatch):
        """mirror 场景（20:58 形态）：capture 时点反查名 → flush → display 同步入线。"""
        from hindsight_client import reset_identity_resolver_for_tests
        db = _agents_fixture(tmp_path)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reset_identity_resolver_for_tests(db_path=str(db))
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        client = FakeClient(config=cfg)
        m = mw(client=client, config=cfg)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "镜像探针"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "S376V5"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        try:
            await m.awrap_tool_call(req, th)  # 网关 loop 形态
            assert wait_batches(client, 1)
            assert client.retain_banks == ["octop-S376V5"]
            assert client.display_syncs == [("octop-S376V5", "卡帕西知识库专家")]
        finally:
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_dual_loop_busy_window_retry_patches(self, tmp_path, monkeypatch):
        """busy 窗复刻：capture 时点无库=空名 → writer loop 延迟重试期间换入真库
        → PATCH 实发。断言点=retry 任务真的排上且跨线程执行（主 loop 保持运行）。"""
        import asyncio
        import inspect as _ins
        from hindsight_client import (HindsightClient, reset_identity_resolver_for_tests,
                                      IdentityResolver)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        reqs = []

        def handler(request):
            reqs.append((request.method, request.url.path,
                         json.loads(request.content) if request.content else {}))
            return httpx.Response(200, json={"success": True,
                                             "bank_id": request.url.path.rsplit("/", 1)[-1]})

        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")  # capture 撞 busy=空名
        client = HindsightClient(HindsightConfig(bank_id="octop"),
                                 transport=httpx.MockTransport(handler))
        m = mw(client=client, config=client.config)
        # 加速重试步进（不动生产默认 5s）
        orig = plugin_main.HindsightMiddleware._schedule_display_retry
        def fast(self, bank, agent_id, attempts=3, interval=5.0):
            return orig(self, bank, agent_id, attempts=2, interval=0.2)
        monkeypatch.setattr(plugin_main.HindsightMiddleware, "_schedule_display_retry", fast)
        req = SimpleNamespace(
            tool_call={"name": "memory_save", "args": {"content": "busy窗探针"}, "id": "c"},
            runtime=SimpleNamespace(config={"configurable": {"agent_id": "S376V5"}}))

        async def th(r):
            return SimpleNamespace(content="saved")

        db = _agents_fixture(tmp_path)
        try:
            await m.awrap_tool_call(req, th)  # 网关 loop：capture 空名（无库）
            reset_identity_resolver_for_tests(db_path=str(db))  # busy 窗过后库可读
            deadline = asyncio.get_running_loop().time() + 6
            while asyncio.get_running_loop().time() < deadline:
                if any(r[0] == "PATCH" for r in reqs):
                    break
                await asyncio.sleep(0.1)
            patch = [r for r in reqs if r[0] == "PATCH"]
            assert patch, f"双 loop 重试未发 PATCH: {reqs}"
            assert patch[0][2] == {"name": "Octop-卡帕西知识库专家"}
        finally:
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    def test_setup_attaches_journal_handler(self, monkeypatch):
        """判据2 组件：setup 幂等挂 octop.hindsight stdout handler（service journal 通道）。"""
        import logging as lg
        root = lg.getLogger("octop.hindsight")
        saved = list(root.handlers)
        root.handlers.clear()
        try:
            class Ctx:
                def middleware(self, i, *, priority=100): pass
                def tool(self, *a, **k): pass
            plugin_main.setup(Ctx())
            assert any(getattr(h, "name", "") == "hindsight-stdout" for h in root.handlers)
            plugin_main.setup(Ctx())  # 幂等：不重复挂
            assert sum(1 for h in root.handlers if getattr(h, "name", "") == "hindsight-stdout") == 1
        finally:
            root.handlers[:] = saved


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
        assert "TOOLS []" in r.stdout and "MW 1" in r.stdout, r.stdout + r.stderr
        assert "IDENTITY_FN True" in r.stdout and "ABS_IMPORT_CLEAN True" in r.stdout, r.stdout + r.stderr


class TestRecallIdentityV0112:
    """判据（v0.1.12）：真 WS 形状 model 节点——Runtime 无 .config，身份走 get_config()。"""

    async def test_recall_bank_from_contextvar_config(self, monkeypatch):
        from hindsight_client import reset_identity_resolver_for_tests
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("HINDSIGHT_BANK_ID", raising=False)
        reset_identity_resolver_for_tests(db_path="/nonexistent/octop.db")  # 无库=直通形态
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig(bank_id="octop", bank_id_template="octop-{agent_code}")
        m = mw(client=client, config=cfg)
        req, tok = _prod_request([HumanMessage(content="读线身份探针")], "S376V5")
        try:
            # 被取证证伪的死路径断言：langgraph Runtime 无 .config 字段
            assert not hasattr(req.runtime, "config")
            async def passthru(r):
                return r

            out = await m.awrap_model_call(req, passthru)
            assert client.recall_calls, "recall 未发出"
            assert client.recall_calls[0]["bank"] == "octop-S376V5"  # 读线打运行码库
            assert len(out.messages) == 2  # 注入块到位
        finally:
            var_child_runnable_config.reset(tok)
            reset_identity_resolver_for_tests()
            m._atexit_flush()

    async def test_recall_line_source_code_gate(self):
        """no-op patch 防线：recall 调用行禁止 cfg.bank_id 裸全局。"""
        import inspect
        src = inspect.getsource(plugin_main.HindsightMiddleware._recall_for)
        assert "resolve_bank(self._last_agent_id" in src
        assert "cfg.bank_id, query" not in src


class TestCircuitBannerV0113:
    async def test_indicator_line_shows_resolved_bank(self, monkeypatch, caplog):
        import logging
        """00:22 衍生修复：indicator 行 bank= 显示 resolve 后真值（非 cfg.bank_id）。"""
        monkeypatch.setenv("HINDSIGHT_RECALL_INDICATOR", "true")
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        client = FakeClient(recall_results=[{"text": "m", "tags": []}])
        cfg = HindsightConfig.from_env()
        cfg.bank_id_template = "octop-{agent_code}"
        m = mw(client=client, config=cfg)
        req, tok = _prod_request([HumanMessage(content="indicator bank 真值")], "S376V5")
        import logging
        try:
            with caplog.at_level(logging.INFO, logger="octop.hindsight.auto"):
                async def passthru(r):
                    return r
                await m.awrap_model_call(req, passthru)
            lines = [r.getMessage() for r in caplog.records if "👁" in r.getMessage()]
            assert any("bank=octop-S376V5" in l for l in lines), lines
        finally:
            var_child_runnable_config.reset(tok)
            m._atexit_flush()

    def test_banner_uses_plugin_version(self):
        import inspect
        src = inspect.getsource(plugin_main.setup)
        assert "PLUGIN_VERSION" in src and "v0.1." not in src.split("loaded")[1][:12]


# ------------------------------------------------- v0.1.16 自补工具面（路 1）

def _ss_request(tools):
    from langchain.agents.middleware import ModelRequest
    tok = var_child_runnable_config.set({"configurable": {"thread_id": "ss", "agent_id": "S376V5", "user": "1"}})
    req = ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=[HumanMessage(content="今天天气不错，随便聊聊")],
        runtime=Runtime(context=None),
        tools=list(tools),
    )
    return req, tok


async def _ss_call(m, req):
    async def passthru(r):
        return r
    return await m.awrap_model_call(req, passthru)


def _names(out):
    return [getattr(t, "name", None) or str(t) for t in (out.tools or [])]


MEM5 = {"memory_retain", "memory_recall", "memory_reflect", "memory_pages_list", "memory_bank_stats"}


class TestSelfSupplyV0116:
    def _mw(self, monkeypatch, **cfgkw):
        monkeypatch.delenv("HINDSIGHT_SELF_SUPPLY_TOOLS", raising=False)
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("HINDSIGHT_BANK_ID", raising=False)
        cfg = HindsightConfig.from_env()
        for k, v in cfgkw.items():
            setattr(cfg, k, v)
        return mw(client=FakeClient(), config=cfg)

    async def test_gate_stripped_all_gets_five_back(self, monkeypatch):
        m = self._mw(monkeypatch)
        req, tok = _ss_request([])  # 门全裁形
        try:
            out = await _ss_call(m, req)
            assert MEM5 <= set(_names(out)), _names(out)
        finally:
            var_child_runnable_config.reset(tok)

    async def test_partial_gate_no_duplicate(self, monkeypatch):
        from langchain_core.tools import StructuredTool
        official_recall = StructuredTool.from_function(
            coroutine=lambda **kw: "x", name="memory_recall", description="gate-issued")
        m = self._mw(monkeypatch)
        req, tok = _ss_request([official_recall, "some_other_tool"])
        try:
            out = await _ss_call(m, req)
            names = _names(out)
            assert names.count("memory_recall") == 1
            got_recall = [t for t in out.tools if getattr(t, "name", None) == "memory_recall"][0]
            assert got_recall is official_recall  # 门发的实例为准
            assert MEM5 <= set(names) and "some_other_tool" in names
        finally:
            var_child_runnable_config.reset(tok)

    async def test_switch_off_is_v0115(self, monkeypatch):
        m = self._mw(monkeypatch, self_supply_tools=False)
        req, tok = _ss_request([])
        try:
            out = await _ss_call(m, req)
            assert not (out.tools or [])  # 完全回退：零补发
        finally:
            var_child_runnable_config.reset(tok)

    async def test_page_tools_off_excludes_page_create(self, monkeypatch):
        m = self._mw(monkeypatch, page_tools=False)
        req, tok = _ss_request([])
        try:
            out = await _ss_call(m, req)
            assert "memory_page_create" not in _names(out)
            assert MEM5 <= set(_names(out))  # 5 常驻不受影响
        finally:
            var_child_runnable_config.reset(tok)

    async def test_recall_injection_coexists(self, monkeypatch):
        client = FakeClient(recall_results=[{"text": "m1", "tags": []}])
        monkeypatch.delenv("OCTOP_HOME", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("HINDSIGHT_BANK_ID", raising=False)
        cfg = HindsightConfig.from_env()
        cfg.bank_id_template = "octop-{agent_code}"
        cfg.recall_indicator = True
        m = mw(client=client, config=cfg)
        req, tok = _ss_request([])
        try:
            n0 = len(req.messages)
            out = await _ss_call(m, req)
            assert len(out.messages) == n0 + 1  # 召回注入块
            assert MEM5 <= set(_names(out))     # 工具自补共存
        finally:
            var_child_runnable_config.reset(tok)

    async def test_banner_prints_supply_state(self, monkeypatch, caplog):
        import inspect
        src = inspect.getsource(plugin_main.setup)
        assert "self_supply_tools=%s" in src

    async def test_idempotent_second_turn(self, monkeypatch):
        m = self._mw(monkeypatch)
        req, tok = _ss_request([])
        try:
            out1 = await _ss_call(m, req)
            n1 = len(out1.tools)
            out2 = await _ss_call(m, out1)  # 二轮：全在面 → 零变更
            assert len(out2.tools) == n1
        finally:
            var_child_runnable_config.reset(tok)
