# Changelog

## 0.1.0 — 初始发布 / initial release

- hindsight-tools：6 个显式记忆工具（retain / recall / reflect /
  pages_list / page_create / bank_stats），返回统一 JSON 字符串，
  全部带 config_fields 表单（api_url/bank_id/budget/tags，留空继承 env）。
  hindsight-tools: six explicit memory tools with per-agent form fields.
- hindsight-auto：每轮自动召回注入（SystemMessage `<hindsight-memory>` 块）+
  按 N 回合攒批落库（asyncio 队列 + atexit flush）+ 内置 memory_save 镜像线 +
  cron/子专家上下文纪律 + 👁 指示器日志。
  hindsight-auto: per-turn recall injection, batched capture, built-in
  memory mirroring, cron/subagent discipline, 👁 log indicators.
- 全量 HINDSIGHT_* 配置键面（默认值指向官方云 api.hindsight.ai，自托管显式设置
  API_URL）；401/403 静默降级为无记忆模式；任何后端故障不打断对话。
- 测试：mock httpx 全离线套件（tools 23 / auto 33），含零内网字面量扫描。
