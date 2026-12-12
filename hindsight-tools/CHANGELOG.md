# Changelog

## [0.1.7] — 2026-12-12
- 发3 修复（父会话三发验收 3/4）：运行码直通分支返回 name=""（v0.1.6 为远端
  无库形态省 IO 的偏差）在 CT111 同机场景使新库卡片显示裸码 octop-S376V5、
  无 Octop- 前缀中文名（20:31 读回实锤）。判据入册：**直通形态的显示名=同机
  契约必需，非 IO 可省项**。
- 修法：translate 直通分支本机 DB 可读（_resolve_db_path 有值）时补一条
  参数化 `SELECT name FROM agents WHERE agent_id=?`（同 mode=ro、同 LRU-64/
  30s TTL 缓存、异常静默）；无库/查无=维持空名——远端形态行为不变，v0.1.6
  deviation 场景显式保留为回归用例。PG 链同款 by_code 反查。
  Runtime-code passthrough now backfills the display name from a readable
  local store (parameterized SELECT, same read-only + cache discipline);
  remote/no-DB environments keep the empty-name behavior pinned by tests.

## [0.1.6] — 2026-12-12
- D1 显示名框架前缀：WebUI 卡片名统一 `Octop-<原名>`（幂等：已带前缀不重复拼；
  strip 后判定）。client 单点 `display_with_prefix` 于 sync_display_name 汇聚，
  镜像/tools/auto 三链同步生效；bank id 的 octop- 小写前缀不变（机读面）。
- D2 验收判据修正（父会话探针形态误用自纠）：20:14 事故发生在 **auto
  middleware 线**（configurable.agent_id=运行码），而 WS 重放探针打在 tools 线
  （current_log_agent_id contextvar，不吃 configurable）——探针形态≠事故形态，
  v0.1.5 的 auto 线直通用例（test_capture_ws_form_code_direct）才是事故原形锁。
  判据纪律入条：**探针必须打在事故现场代码线**。本轮补齐两线直通面
  （tools logging_scope 等价用例 + auto 原用例复跑）与 display 前缀三链验证。
  Display names now carry the `Octop-` framework prefix (idempotent, single
  convergence point). Acceptance-probe discipline fix: the 20:14 incident
  lives on the auto middleware line; the v0.1.5 tools-line probe did not
  exercise it — both lines now pinned by dedicated passthrough tests.

## [0.1.5] — 2026-12-12
真机 WS 人测双修（journal 20:14:34 RETAIN_BATCH START: octop 实锤驱动）。
- M1 身份链 WS 盲区：生产 WS 会话的 configurable.agent_id=运行码（S376V5 形态，
  非行号），v0.1.4 translate 只认纯数字 → 直通缺失 → 落全局 bank。修复：
  translate 入口加运行码直通判据 `^[A-Z0-9]{6}$` 且含字母 → (输入码, "")；
  纯数字仍走行号查库链，两形态互斥判据测试钉死（'123456' 不直通、小写不直通、
  5/7 位不直通）。行号探针全绿曾掩盖 WS 形态——判据级盲区入 CHANGELOG 教训。
- M2 display_name 去重 TTL 化（棣民 20:11 确认）：(bank,name) 永久去重集在
  删库重建场景名字哑巴 → 60s TTL 重发窗 + LRU 256；测试锁 TTL 内不重发/
  过期重发/新实例首写带名三态。
- 测试 +7（tools 6 / auto 1）：直通命中/数字豁免/近邻不直通/e2e WS 形态建库/
  dn 三态/auto capture WS 端到端。
  WS-form runtime codes now pass through identity translation (regex-gated,
  mutually exclusive with the numeric row chain); display_name sync is a
  60s TTL window so bank re-creation re-applies the human-readable name.

## [0.1.4] — 2026-12-12
零配置路径解析微修（发行形态缺陷，CT111 v0.1.3 终验 PASS 后发行面复查发现）。
- 缺陷：IdentityResolver._resolve_db_path 无 OCTOP_HOME 的 fallback 返回
  `~/.octop` 目录本身且用 exists() 判目录——桌面/普通安装（目录在、库文件不在
  或非标准布局）下 sqlite 报 "file is not a database" 被静默吞，零配置身份链
  在该形态断裂。v0.1.3 fixture 预演全走 OCTOP_HOME 注入路径，掩盖了 fallback
  分支（fixture 盲区，入测试套件教训）。
- 修复：两路统一 `base/octop.db` 文件名 + `is_file()` 判据；目录存在文件缺失
  → None 静默回退全局 bank。
- 测试 +3：无 OCTOP_HOME+fixture HOME 命中 `~/.octop/octop.db`、目录在文件不
  在→None（tools/auto 双环境探针中 tools 侧离线化）、OCTOP_HOME 指空目录→None。
  Path resolution now always targets `<base>/octop.db` gated by is_file();
  the home fallback branch (untested by the OCTOP_HOME-based v0.1.3 probe)
  is pinned by 3 new tests.

## [0.1.3] — 2026-12-12
零配置自动身份链（棣民定调：插件必须自己识别专家 ID 并自动建库）。
- 新增 `IdentityResolver`：运行时行号（tools=current_log_agent_id，auto=configurable.agent_id）
  → (运行码, 显示名) 只读翻译。源按部署形态自动选择：① sqlite——OCTOP_HOME/octop.db
  优先、默认 ~/.octop/octop.db，`file:…?mode=ro` URI 强制只读（禁写禁 DDL，实测写
  语句 OperationalError）、timeout 2s、单条 SELECT；② PG——env DATABASE_URL 以
  postgres 开头时 psycopg 懒加载只读连接（缺库/失败 WARN 一次不重试，读事务只读）。
  进程内 LRU-64 + 表级 30s TTL；任何失败静默回退链，零异常上抛。
- resolve_bank 链更新：explicit 表单 > {agent_code}/{agent_name}（= 表单字段 >
  env > **自动翻译（行号→码/名）**）> 全局回退；行号本身永不进 bank 名
  （非数字/查无此行均回退）。
- 真机模拟验收（CT111 同构 agents 表 fixture）：resolve(2)=octop-S376V5、
  resolve(1)=octop-56XNNC、resolve("default")=全局、表单 agent_code 压自动 ✓。
- 测试 +11（tools 9 / auto 2）：行号翻译/表缺失回退/缓存命中不重查/TTL 重载/
  RO URI 写拒绝/PG 缺库 WARN/OCTOP_HOME 消费/e2e tools 行号→octop-56XNNC/
  e2e auto 行号→octop-TF4G7D+显示名同步/env 压自动。
  Zero-config identity: row-id -> runtime-code translation over read-only
  sqlite (mode=ro URI, LRU+30s TTL) with lazy psycopg fallback; bank names
  auto-resolve to octop-{agent_code} with display_name synced, row numbers
  never surface in bank ids.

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
