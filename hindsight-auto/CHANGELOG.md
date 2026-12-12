# Changelog

> **v0.1.3 = 初始公开发布版（Initial public release）**——此前 0.1.0–0.1.2 为开发期内部迭代，未发布，相关 tag 已删除；下列条目保留作审计链记录。

## 0.1.3 — 真机安装热修 / installer hotfix（CT111 Octop 1.0.3b9 断点 3）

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

## 0.1.2 — 热修 / hotfix（星鉴 v0.1.1 复审 97 PASS 附修单）

- n1：镜像线会话分类变量遮蔽修复（`kind`→`mirror_kind`、args 字段改
  `fact_kind`）——0.1.1 所有镜像写入 content 被标 `[primary]`/`[cron]` 会话类
  污染，属数据面损伤；测试由子串断言升级为全等断言并加禁词。
  Mirror content no longer polluted with session-class markers; substring
  assertions upgraded to exact equality.
- n2：扇出条目入队侧按 write_banks 库数计账，与 flush 扣减对齐，
  `prefetch_waits_for_retain` 不再提前放行（gated-writer 测试锁定）。
- n3：tools 扇出「尽力而为部分成功」语义在代码 docstring 与 README 矩阵行
  披露，撤销「Hermes 同语义」超证措辞（auto 线逐库独立重试同披露）。
- n4：客户端池 LRU 驱逐与测试复位时静默 aclose 被逐实例（有 loop 排任务、
  无 loop 临时 loop，全异常静默）。

## 0.1.1 — 审计返工 / audit rework（星鉴 v0.1.0 78/100 打回项闭环）

- M1：plugin.yaml `name`/`description` 纯文本字符串（官方 manifest.py str()
  强转；双语由 README 承担，manifest 中文 name + 英文 description）。
- M2：键面补全——`timeout`、`reflect_tags`、`reflect_tags_match` 实装；
  `additional_banks`/`recall_additional_banks` 多库扇出实装（写面=主库+附加，
  读面=写面+只读召回库，跨库文本去重）；`trusted_project_dirs`/`chats` 走
  SPEC §4 正式豁免（README「正式豁免」节附取证行号）。矩阵表与实现一致。
- M3：工具表单 `api_url`/`api_key` 真实生效——客户端按 (api_url, api_key)
  键控实例池（LRU 16），新增断言请求 host 随表单改变。
- minor：镜像线纳入 cron/子专家会话纪律（retain_cron/retain_kanban 同闸）；
  per-loop 客户端键含 loop 引用+死 loop 自愈；`_turn_counts`/`_buffers`
  LRU 2048 上限；`link_budget` include 改对象形态（修 422 静默失效）；
  `memory_recall` budget 回显=生效值；pages 参数守卫；401 永久闩锁、
  子专家显式工具面不受 retain_kanban 门控（平台限制）披露补 README。
  M1 manifest plain strings; M2 full key surface with fan-out; M3 form
  api_url selects the pooled client instance (LRU 16); mirror honors
  cron/subagent discipline; link_budget 422 fixed; session LRU caps.

## 0.1.0 — 初始发布 / initial release

- hindsight-tools：6 个显式记忆工具，返回统一 JSON 字符串，带 config_fields
  表单（api_url/bank_id/budget/tags，留空继承 env）。
- hindsight-auto：每轮自动召回注入（SystemMessage `<hindsight-memory>` 块）+
  攒批落库（asyncio 队列 + atexit flush）+ memory_save 镜像线 +
  cron/子专家纪律 + 👁 指示器。
- 全量 HINDSIGHT_* 键面（默认官方云）；401/403 静默降级；零遥测零密钥。
