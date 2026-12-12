#!/usr/bin/env python3
"""发行版冒烟示例（SPEC §8.4）：用两包真实代码路径演练 6 条链路。

端点与 bank 全取自环境变量（零内网痕迹）：

    HINDSIGHT_API_URL  目标后端（示例默认 http://localhost:8888）
    HINDSIGHT_BANK_ID  测试 bank（示例默认 octop-smoke）
    HINDSIGHT_API_KEY  可选 Bearer

跑法：python dist/smoke_example.py
退出码 0 = 全部断言通过。结束后核对 bank 列表仅新增 octop* 前缀。
"""
import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

BASE = os.environ.setdefault("HINDSIGHT_API_URL", "http://localhost:8888").rstrip("/")
BANK = os.environ.setdefault("HINDSIGHT_BANK_ID", "octop-smoke")
os.environ.setdefault("HINDSIGHT_MIRROR_TO_OWN_BANK", "true")   # v0.1.2 镜像走模板链
os.environ.setdefault("HINDSIGHT_AGENT_CODE", "OCTPSMK1")        # 冒烟身份=运行码形态
os.environ.setdefault("HINDSIGHT_AGENT_NAME", "冒烟专家")  # v0.1.6：显示名出口统一拼 Octop- 前缀
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "hindsight-tools"))
sys.path.insert(1, str(HERE / "hindsight-auto"))

from hindsight_client import HindsightClient, HindsightConfig  # noqa: E402
import main as tools_main  # noqa: E402

_spec = importlib.util.spec_from_file_location("hindsight_auto_main", HERE / "hindsight-auto" / "main.py")
auto_main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auto_main)  # 两包 main.py 同名，必须分名加载
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402


def banks():
    out = subprocess.run(["curl", "-sS", "-m", "8", f"{BASE}/v1/default/banks"],
                         capture_output=True, text=True, check=True).stdout
    return [b["bank_id"] for b in json.loads(out)["banks"]]


class Req:
    def __init__(self, messages, runtime=None):
        self.messages = list(messages)
        self.runtime = runtime

    def override(self, **ov):
        return Req(ov.get("messages", self.messages), self.runtime)


async def main():
    print(f"target: bank={BANK} @ <api_url from env>")
    before = banks()
    cfg = HindsightConfig.from_env()
    client = HindsightClient(cfg)

    assert await client.health(), "health 失败"
    print("[1] health OK")

    # ---- tools 包路径：memory_retain
    r = json.loads(await tools_main.memory_retain(
        "冒烟示例：用户要求用 hindsight-auto 插件对接该 Hindsight 后端",
        context="smoke", tags=["smoke"]))
    assert r["ok"], r
    assert r["banks"] == ["octop-OCTPSMK1"], f"tools 写面未消费运行码模板: {r}"
    print("[2] tools.memory_retain OK（运行码模板+显示名同步）:", r)

    # ---- auto 包路径：召回注入 + 自动落库 + atexit flush
    mw = auto_main.HindsightMiddleware(client=client, config=cfg)
    req = Req([HumanMessage(content="冒烟问题：后端部署在哪台机器？")])

    async def handler(r):
        return r

    state_pre = {"messages": [HumanMessage(content="冒烟问题：后端部署在哪台机器？")]}
    await mw.abefore_model(state_pre, None)
    out = await mw.awrap_model_call(req, handler)
    injected = [m for m in out.messages if isinstance(m, SystemMessage)]
    print("[3] recall 注入块:", injected[0].content[:160] if injected else "（召回为空=首轮无历史，正常）")
    state = {"messages": [
        HumanMessage(content="冒烟问题：后端部署在哪台机器？"),
        AIMessage(content="根据长期记忆，后端就是本冒烟目标实例。")]}
    await mw.abefore_model(state_pre, None)
    await mw.aafter_model(state, None)
    mw._atexit_flush()
    print("[4] auto retain 队列 flush 完成")

    await asyncio.sleep(6)  # 等服务端异步抽取

    # ---- tools.memory_recall 命中
    r = json.loads(await tools_main.memory_recall("冒烟 后端 部署", limit=5))
    assert r["ok"] and r["results"], f"recall 无命中: {r}"
    print("[5] tools.memory_recall 命中", len(r["results"]), "条, top:",
          r["results"][0]["text"][:60], "score=", r["results"][0]["score"])

    # ---- tools.memory_reflect 出文
    r = json.loads(await tools_main.memory_reflect("冒烟 bank 记了什么？"))
    assert r["ok"] and len(r["text"]) > 20, r
    print("[6] tools.memory_reflect 出文", len(r["text"]), "字符")

    # ---- tools 页面/统计面
    r = json.loads(await tools_main.memory_bank_stats())
    # v0.1.2：stats 主库位=运行码模板展开（env AGENT_CODE=OCTPSMK1）
    assert r["ok"] and r["stats"]["bank_id"] == "octop-OCTPSMK1", r
    print("[7] bank_stats OK:", {k: r["stats"][k] for k in list(r["stats"])[:4]})
    r = json.loads(await tools_main.memory_pages_list())
    print("[8] pages_list OK:", r["ok"], len(r.get("pages", [])), "页")

    # ---- 主落库线分库模板探针（v0.1.2）：拦截 retain_batch 记录实际落库 + 显示名同步
    banks_seen: list[str] = []
    _orig_retain_batch = client.retain_batch

    async def spy_retain_batch(bank, items, *, async_=True):
        banks_seen.append(bank)
        return await _orig_retain_batch(bank, items, async_=async_)

    client.retain_batch = spy_retain_batch
    mw3 = auto_main.HindsightMiddleware(client=client, config=cfg)
    s_pre = {"messages": [HumanMessage(content="分库探针问题")]}
    await mw3.abefore_model(s_pre, None)
    await mw3.aafter_model({"messages": [
        HumanMessage(content="分库探针问题"), AIMessage(content="探针答复")]},
        SimpleNamespace(config={"configurable": {"agent_id": "probe-row"}}))
    mw3._atexit_flush()
    assert "octop-OCTPSMK1" in banks_seen, f"主落库线未消费运行码模板: {banks_seen}"
    assert "probe-row" not in str(banks_seen), f"行号入 bank 名: {banks_seen}"
    import urllib.request
    with urllib.request.urlopen(f"{BASE}/v1/default/banks", timeout=8) as r_:
        row = next((b for b in json.load(r_)["banks"] if b["bank_id"] == "octop-OCTPSMK1"), {})
    print(f"[8.5] 运行码模板展开 OK: banks={banks_seen} display_name={row.get('name')!r}")

    # ---- 镜像线
    mreq = SimpleNamespace(
        tool_call={"name": "memory_save", "args": {"content": "冒烟：镜像线写入备注", "topic": "smoke", "kind": "world"}, "id": "m1"},
        runtime=None)
    mw2 = auto_main.HindsightMiddleware(client=client, config=cfg)

    async def th(r):
        return SimpleNamespace(content="saved")

    await mw2.awrap_tool_call(mreq, th)
    mw2._atexit_flush()
    print("[9] 镜像线 retain 完成")

    # ---- 隔离性：只允许新增 octop* 前缀 bank
    after = banks()
    added = [b for b in after if b not in before]
    assert all(b.startswith("octop") for b in added), f"越界新建 bank: {added}"
    print("[10] 隔离性 OK, 新增:", added)
    await client.aclose()
    print("SMOKE PASS")


asyncio.run(main())
