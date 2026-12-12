# octop-hindsight — Hindsight memory plugin for Octop v0.1.2

Hindsight 长期记忆 × Octop 标准插件（双包：`hindsight-tools` 显式工具面 + `hindsight-auto` 自动召回/落库中间件）。
Convert of the Hermes hindsight memory plugin to Octop plugin standard, full feature parity (51/55 keys; embedded-mode keys out of scope).

- 默认接 **Hindsight Cloud**（https://api.hindsight.ai，注册送 $5）；自托管设 `HINDSIGHT_API_URL` 即可（tested: Hindsight API 1.3.2 / Octop 1.0.3b9+）
- 安装与全配置矩阵见子包 README（双语）
- 提交规范：符合 Octop 官方 plugin-package（kind: tool / kind: hook，双语 manifest，MIT）

## Install
```bash
octop plugin install ./hindsight-tools
octop plugin install ./hindsight-auto
export HINDSIGHT_BANK_ID=octop   # 云模式另设 HINDSIGHT_API_KEY
```

## Layout
```
hindsight-tools/   # 6 tools: retain/recall/reflect/pages×2/stats
hindsight-auto/    # AgentMiddleware: auto recall inject + auto retain + builtin-memory mirror + cron/subagent discipline
smoke_example.py   # 端点/bank 全走 env 的冒烟样例
```
