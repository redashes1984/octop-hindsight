# Changelog

## [0.1.2] — 2026-12-12
bank 命名可读性（棣民 WebUI 实锤 + 官方 loader 复验追加单）。
- 模板新增 `{agent_code}` 运行码变量并设为默认（`octop-{agent_code}`）：真机取证
  Octop 1.0.3b12（CT111）——API/DB 字段 `agent_id`=6 位运行码（实测 56XNNC/S376V5/
  TF4G7D，api/routers/agents.py L219-220 序列化 `id`=行号/`agent_id`=运行码，
  infra/db/repos/agents.py L52-60 AgentRow），`configurable.agent_id` 给的是行号
  （infra/gateway/process/harness_request.py L488-489 注入 req["agent_id"]，
  _turn_configurable L510-525 无身份键；observability 仅 current_log_agent_id）。
  行号非官方身份面（12-08 WS 行号 403 前科）→ **行号禁入 code/name 命名变量**。
- 回退链：code 不可得 → {agent_code} 位用清洗后显示名 → 齐空回退全局 BANK_ID
  （WARN）。{agent_name}=显示名（name→code，绝不到行号）；{agent_id} 保留兼容、
  README 标注不建议命名。取法：表单 agent_code/agent_name 字段 > env
  HINDSIGHT_AGENT_CODE/HINDSIGHT_AGENT_NAME（b12 无 configurable 注入点，前向兼容
  键名 agent_code/agent_name）。
- 机读人读两层：bank 写成功后 PATCH /v1/default/banks/{id} {"name":显示名} 同步
  WebUI 卡片（真机实测 200 + list 读回 name 生效；失败仅 WARN 不阻断，(bank,name)
  进程内去重）。bank id 保持 octop-<code> 稳定机读。
- sanitize_bank_name 纯函数保留（{agent_name} 显示名入 display_name 无需清洗，
  id 侧 code/name-slug 已安全字符）。
  Readable bank naming: {agent_code} runtime-code template (validated on
  Octop 1.0.3b12: API "agent_id"=6-char code, DB row ids excluded from bank
  names per 12-08 WS precedent), fallback chain code -> sanitized display
  name -> global bank, and best-effort display_name sync via
  PATCH /banks/{id} (live-verified 200 + list read-back).

## [0.1.1] — 2026-12-12
分库模板主链消费（真机分库探针实锤）。BANK_ID_TEMPLATE 此前仅镜像线消费，
auto 主落库线与 tools 六工具全落全局 BANK_ID。本版新增统一优先级链
`HindsightConfig.resolve_bank(agent_id, explicit)`：表单 bank_id > 模板展开
（agent 可得；结果限 [a-z0-9._:-]，非法回退全局并 WARN）> 全局 BANK_ID；
tools 六工具、auto 主落库线（转写条目随队 agent_id）、write_banks/read_banks
主库位全部接线，镜像线行为不变。测试 +10（tools 4/auto 6），smoke 增主链
模板展开断言。
Bank-id template now drives the main write/read path (tools + auto capture)
via one resolve_bank precedence chain: explicit form field > template
expansion (validated charset, illegal -> global + WARN) > global bank id.
Mirror behavior unchanged. 10 new tests; smoke asserts the main-path expansion.

## [0.1.0] — 2026-12-12
初始公开发布（Initial public release）。

## 0.1.0 — 真机安装热修 / installer hotfix（CT111 Octop 1.0.3b9 断点 3）

- 根因：官方 loader 以包形态加载 entry（loader.py L61-85：`__package__` 指向插件
  模块、`submodule_search_locations`=插件目录，**不注入 sys.path**），同级模块必须
  相对导入；0.1.2 的绝对导入 `from hindsight_client import …` 真机 install 必报
  `No module named 'hindsight_client'`，离线测试的 sys.path 注入掩盖了该面（73 绿
  为假绿面）。
- 修复：两包 main.py 导入改双兼容——优先 `from . import hindsight_client`
  （loader 包形态），ImportError 回退按 `__file__` 同目录 importlib 动态加载并复用
  `sys.modules` 实例（保 pytest/smoke 直接导入，模块态=连接池/降级闩锁全链统一）。
- 防复发：每包新增 TestLoaderIntegration，直接调官方
  `octop_harness.plugins.loader.load_plugin_dir(<包目录>, install_deps=False)`
  断言 tools 包 6 工具 / auto 包 1 中间件（priority=60）注册到位 + `_hc.__file__`
  指向包内文件——真机 install 的离线替身，永久防复发（harness clone 不在测试机时
  skip 并注明）。
  Entry import is now package-relative with a file-path fallback; both
  packages ship an offline-substitute loader integration test that runs the
  official load_plugin_dir against the plugin directory.

> 开发史：本包经内部迭代 0.1.0→0.1.3 收敛后以最终形态发布为 0.1.0，
> 完整审计链（78 打回 → 97 PASS → 真机 loader 修复）见仓库 docs/AUDIT_REPORT_v0.1.0.md 与 docs/AUDIT_REPORT_v0.1.1.md。
