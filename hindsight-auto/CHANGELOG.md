# Changelog

## [0.1.16] — 2026-12-13
自补工具面（路 1：插件自带白名单，官方中间件 API，零改平台）。
背景（决策门上下文税）：Octop decision 门（harness middleware/decision.py
lexical_shortlist→keep_confident）逐轮裁剪长尾工具，用户以全局关门
(tools:false) 换 5 工具常驻 = 一刀切不可持续。本单实现逐工具粒度：
门照常裁别家，记忆工具自己保送。
- auto 包新增共享模块 memory_tools_impl.py：与 tools 包同源的工具函数
  （hindsight-tools/main.py 抽取，tools 包行为不变）+ build_self_tools()
  （StructuredTool 5 常驻，page_create 随 page_tools 开关，判据 4 防越门强发）。
- awrap_model_call 改写点接线 _self_supply_tools：按 name 幂等去重
  （门已发的实例为准，语义相同不敏感），开关 HINDSIGHT_SELF_SUPPLY_TOOLS
  默认 true，关闭=完全回退 v0.1.15（逃生阀）；banner 打印状态。
- 次序实证（判据 3，钉进 memory_tools_impl 模块头）：agent.py L1698-1704
  docstring + L1810-1811 chain.extend(cfg.middleware)——插件中间件位在
  decision 门**外层**，append 进门的候选池：纯闲聊轮（门不 scoring=
  _TurnFilter.tools=None L377 全放行）5 工具常驻；工具意图轮 memory_*
  参与门评分（字面命中保送）。= 门语义保留（裁别家），非绕门。
- 判据纪律第七式入册：**门是平台的，工具面是自己的**。
- 取证注记（第四式复发 x2）：本单接线两次 no-op——awrap 锚点漏 runtime
  实参形 + init 锚点漏类型注解，均由新测试当场抓获（测试即门禁，
  silent no-op 零存活）。
- 测试 +7（auto）：门全裁形补回 5、门部分发去重不双份（门发实例 is 判等）、
  开关关=零补发（v0.1.15 回归形）、page_tools=false 只补 5、
  注入块与自补共存、banner 状态行、二轮幂等。

"""Route 1 (self-supply): the plugin rebuilds its own tool surface at the
middleware rewrite point via the official API, so the platform decision gate
keeps pruning everyone else's long tail while memory tools stay resident.
Idempotent by tool name (gate-issued instances win). Escape hatch:
HINDSIGHT_SELF_SUPPLY_TOOLS=false restores v0.1.15 behavior exactly."""

## [0.1.15] — 2026-12-13
错误语义分层（02:33 CNSVXF ACP 三发矩阵定罪：②不存在库被折叠进
"memory backend unavailable" 笼统文案——熔断面 v0.1.13 修对（返回体无 circuit
字段），但 tools 层 catch-all 文案未分层，已误导两个专家得出"后端挂了"的
错误运维结论）。
- ①client 新增 last_failure 通道：(kind, detail)，kind ∈ auth|business|
  transport|circuit；404 等业务 4xx 记后端 detail 原文（_detail_of：JSON
  detail 优先，回退截断体）。
- ②tools 层 _degraded_payload 升级为单点异常分类器（6 工具共用，防复发）：
  business → detail 原文透传（含 bank 名，自证可诊断，§6 精神回归）；
  auth/transport/circuit → "memory backend unavailable (kind)" + circuit
  元数据（v0.1.13 契约守恒）。
- ③bank 参数空串归一化行为显式保留并测试钉死（③形=兼容设计：
  空串/缺省=自己的库，点名=跨库只读，README 同步）。
- 判据纪律第六式入册：**可观测契约=状态码语义守恒，文案不得跨层折叠**——
  熔断面与文案面是两层，修一层不修另一层=同款误导复发。
- 测试 +5：404 detail 透传（stats）、三工具同分类器抽测、5xx→unavailable+
  circuit 断言、ConnectError→unavailable 断言、空串回退身份链断言。
- Error semantics layered: business 4xx payloads carry the backend detail
  verbatim; circuit/auth/transport keep the generic unavailable wording.

## [0.1.14] — 2026-12-13
零参工具序列化陷阱根治（02:07 协作编排专家 CNSVXF 会话实锤：memory_bank_stats
被以 args=null 调用，harness 校验拒「参数为空」重试 4 次全拒；卡帕西同工具
args={} 通过 = 两例并观=规律非偶发）。
- ①两个只读面零参/近零参工具加可选 `bank: str | None = None`：schema properties
  非空、required 空；显式传入时覆盖表单/env/身份链解析（跨库显式读仅限
  stats/pages_list 两个只读面，retain/recall/reflect 不放开防越库污染）。
- ②setup 注册门禁：全部注册工具签名零参即 ValueError（加载熔断，防第三例）；
  测试断言 6 工具 properties 非空 + 只读面全参数可缺省。
- 判据纪律第五式入册：插件对 LLM 暴露的每个工具签名至少一个参数
  （禁裸零参）——args=null 是模型序列化随机性，零参 schema=harness 拒收陷阱。
- 取证注记：langchain 1.2.2 raw ToolCall(args=None) 实测在解析层崩
  （base.py:1372 .copy() on None）= 工单"null→{} pydantic 默认"前提证伪；
  {} 形态（harness 转换落地）单测钉死，null 形态以真机 ACP 双形判据收口。
- banner PLUGIN_VERSION 与 plugin.yaml 一致性由测试锁定（版本串防漂移）。

## [0.1.13] — 2026-12-13
熔断面收官单（00:22 ACP 卡帕西会话双测：memory_bank_stats 连测均 "memory backend
unavailable"，后端 :8888 实测健康 = 21:28 全局 404 连击后熔断器持续 open 未恢复）。
- 判据 1 熔断判据收窄：仅传输故障（连接失败/超时/死 loop）与 5xx 计入 open；
  404（含 Bank not found）与业务 4xx 走静默降级不计熔断（SPEC §6 语义：
  bank 不存在是业务态，非服务不可用）；429 按 backoff 语义不判健康。
- 判据 2 恢复策略：auth 闩锁（401/403）保持会话级（SPEC §3 明文）；健康熔断
  open 后闭合窗 30s → 半开探测节流每 15s 一发 → 60s 全窗自动转半开；任何到达
  后端的合法响应（含业务 4xx）= 服务活着 → close（journal 记 calls_while_open）。
- 判据 3 可观测：工具返回体 degraded 时附 circuit 元数据
  {state: open|half_open|auth, opened_at, retry_after_seconds}；banner 版本串
  改用 PLUGIN_VERSION 单点常量（v0.1.12 banner 文案漂移根因）；
  👁 indicator 行 bank= 显示 resolve 后真值（非 cfg.bank_id 硬编码）。
- 判据纪律第四式入册：修复路径必须引用自家取证结论 + patch 必须带命中断言
  （本轮 3 处 silent no-op replace 当场抓获 2 处：banner 目标串 v0.1.11 形态、
  429 测试体缩进——均系 replace 目标与文件实况不符且无 assert 所致；
  test_banner_uses_plugin_version 即此纪律的可执行化）。
- 测试 +9（tools 7 / auto 2）：404 连击不 open（5 发全透传）、5xx open+快速失败
  （熔断窗零请求）、半开探测 close、auth 闩锁零探测、429 不判健康、
  degraded 返回体元数据、PLUGIN_VERSION 常量、indicator bank 真值、
  banner 动态版本源码门禁。
- Banner 版本串单点化：main.py 不再出现任何字面量版本号（防文案漂移复发）。
- Circuit breaker narrowed (404 = business, not health); half-open probe
  recovery (30s+15s throttle); degraded tool payloads carry circuit metadata.

## [0.1.12] — 2026-12-12
读线身份链接通（本系列最后一单，21:20:26/36 真 WS 会话 recall 404 octop 判据驱动）。
- 根因（CTXPROBE 真形取证，CLI/同 graph-run 形状）：v0.1.11 "读线接身份链"的
  patch 目标文本与实际代码形态不符（单行 vs 多行签名），replace 静默 no-op——
  _recall_for 的 recall 调用行一直是 cfg.bank_id 全局。判据纪律第四式入册：
  **修复代码的 patch 必须带命中断言，且修复路径必须引用自家取证结论**——
  v0.1.11 取证已白纸黑字：langgraph 1.x Runtime 字段面无 .config，
  context=None（CTXPROBE 实锤），get_config() 层 1 是唯一通路；而修复实现
  绕着已证伪的 request.runtime.config 形状写。
- CTXPROBE 金证据：model 节点 get_config() configurable 完整输出含
  'agent_id': '56XNNC'（source=cli/octop-cli）——读线与写线同源可行，
  只差代码真接上。
- 修复：_recall_for 的 recall 与 _reflect_bank 统一走
  cfg.resolve_bank(self._last_agent_id, agent_name=cfg.agent_name,
  agent_code=cfg.agent_code)；_last_agent_id 在 _inject_recall 入口从
  configurable.agent_id 提取（写线同源，20:49/21:16 实证通路）。
- 测试 +2：真 ModelRequest（含"runtime 无 .config 字段"证伪断言 + contextvar
  agent_id=S376V5 形状）→ recall 请求 bank==octop-S376V5；
  源码门禁（_recall_for 内禁 cfg.bank_id 裸全局 + resolve_bank 在位断言，
  防 no-op patch 复发）。
- banner v0.1.12。
  Recall/reflect read lines now resolve the bank from the same
  configurable.agent_id source as writes (CTXPROBE-proven shape); patch
  discipline #4 codified: fix patches carry hit assertions and must cite
  the project's own field evidence.

## [0.1.11] — 2026-12-12
真机三连环判负闭环（v0.1.10 部署后 21:09 WS 会话：recall 404 + mirror/after_model
双 WARNING 全落全局库）。
- 行号级根因：v0.1.10 清理函数级绝对 import 的 re.sub 只覆盖 8 空格缩进
  （类方法），**_capture_identity 的 4 空格函数体 import（CT111 部署包
  main.py L173）漏网**——loader 包形态下 `from hindsight_client import` =
  ModuleNotFoundError → 转写 spread 与 mirror spread 双双抛 → 被
  after_model/mirror 的吞异常面转为 WARNING → 全线落全局 bank（已被删=404）。
  v0.1.9 同雷（转写线真机首跑即 v0.1.10 窗口，"v0.1.9 转写线实证"系误记——
  20:37/20:49 均为直通/镜像场景）。
- 修法（按判据 2 原则=不动既有通路）：L173 函数级 import 删除，
  走模块级 `get_identity_resolver = _hc.get_identity_resolver` 绑定（v0.1.6 在位）；
  mirror 身份位保持 v0.1.10 加法（enqueue 多带 agent_id + spread 两键）。
- 读线 404 根治：auto awrap_model_call 的 recall 由 `cfg.bank_id` 改为
  `cfg.resolve_bank(request.runtime 的 configurable.agent_id …)`——
  读/写/镜像/显示四线统一身份链（21:09:06 recall 404 定性：读线从未接身份，
  v0.1.3 遗留缺口，非本轮回归）。
- 门禁升级：TestLoaderCleanSubprocessV0110 探针扩展为**全触发面**——
  setup 加载 + `_capture_identity` 可调用性 + main.py 绝对 import 源码扫描
  （ABS_IMPORT_CLEAN），两包门禁必须过（v0.1.10 门禁只测 setup=漏点定位）。
  v0.1.10 banner 文案升级 v0.1.11。
- 真机三连环回执（CT111，v0.1.11 部署 21:14+ 探针）：
  journal: `INFO octop.hindsight.auto hindsight-auto loaded v0.1.11`（service
  PID 640，双通道加载）；`👁 queued 1 turns for memory`（indicator 行）；
  mirror/after_model **零 WARNING**（对比 21:09 三连环全灭）；
  后端: bank octop-56XNNC（运行码库，写线身份链活）name='Octop-main'
  （bank 自举默认 name=id，name≠id=PATCH 生效铁证；唯一写入口
  PATCH /v1/default/banks/{id}），last_memory_write_at=21:16:25 CST。
  通道形状披露：CLI embedded 通道 ModelRequest.runtime=None 且无
  get_config contextvar → 读线 recall 落全局 bank（404=全局库已删的用户
  环境态）；service WS 会话 graph-run 内 contextvar 在位（20:49/21:09
  journal 实证）——读线身份链判据=WS 真会话（用户重放），CLI 通道形态
  以写线/镜像线/显示线为准。

## [0.1.10] — 2026-12-12
v0.1.9 生产现场判负闭环（20:58:28 mirror 场景零 PATCH + service journal 零 INFO，
父会话 21:00 三层取证；"版本时序/双 loop"两假设均经实探针自证：
跨 loop 嫌疑证伪——_sync_display_names 在 writer loop 自身执行，
call_soon_threadsafe 同 loop 合法）。
- 根因（行号级，CT111 部署包 inspect 实探针 E3）：`_mirror_builtin` 的
  `_enqueue({...})` dict 不含 agent_id/agent_name/agent_code 身份位——
  v0.1.9 的 display 同步与 busy 重试消费面只对转写条目成立，mirror item
  空名+空 agent_id → `elif agent_id:` 不中 → 静默零重试零 PATCH。
  修复：mirror enqueue 补 "agent_id" + **_capture_identity(...) spread
  （mirror 时点=网关 loop、configurable 在场，反查同步完成）。
- 观测面根治（判据2，收回 v0.1.9 "宿主采 octop.* 即全可见"不实声明——
  octop.service 未给 octop.* 配 handler，19:02/20:58 WARNING 可见=lastResort）：
  两包 setup 自挂幂等 StreamHandler(stdout) 于 `octop.hindsight` 根 +
  setLevel(INFO) + 加载 banner（octop.service 的 stdout=journal 捕获面）。
- busy 窗读侧升级（判据3）：identity 反查/行号链 sqlite timeout 2.0→5.0s
  （网关写事务毫秒级，单轮收敛优先于 3x5s 重试轮）。
- 测试 +4：mirror enqueue 身份键源码断言（E3 回归位）/mirror display 同步/
  双 loop busy 窗重试→PATCH 实发（主 loop 挂起等 writer 线程重试，真并存）/
  setup handler 幂等。
  Mirror items now carry identity fields (root cause of 20:58 zero-PATCH,
  pinned by a source-level assertion); plugin self-attaches an idempotent
  stdout handler on octop.hindsight for journal visibility; sqlite busy
  timeout raised to 5s. Dual-loop retry test proves PATCH fires across
  the gateway-loop/writer-thread split.

- 真 loader 现场（gateway venv 直载 plugins/ 目录）追加发现并即时修复：v0.1.10
  banner 在 setup 内的**函数级绝对 import** `from hindsight_client import` 在
  loader 包形态下 ModuleNotFoundError（同 v0.1.3 根因第三次复发：新增代码未过
  包形态门禁；本地 loader 测试因 conftest sys.path 注入同进程污染未拦截）。
  修复=全部函数级 import 改走模块级 _hc 绑定；判据固化=新增
  TestLoaderCleanSubprocessV0110（纯净 sys.path 子进程跑官方 loader，无 conftest
  污染——真机 install 的离线替身 v2），两包各 1。
- 真 service 观测面实证（CT111 gateway venv + systemd 同款 env，加载链输出落
  stdout=journal 捕获面）：`INFO octop.hindsight.auto hindsight-auto loaded
  v0.1.10: indicators recall=True retain=True`（drop-in 双键在位实锤）。

## [0.1.9] — 2026-12-12
生产形态断链自纠（父会话 20:50 三层取证打回，v0.1.8 的"版本时序"结论证伪）。
- 生产对象链自证（CT111 gateway venv，真 langgraph Runtime + var_child_runnable_config
  contextvar + 真 HindsightClient，gateway 同款 env 文件）：
  `_get_configurable(Runtime(context=None))` = {'thread_id','agent_id':'S376V5','user'}
  （get_config() 层 1 命中，Runtime 无 .config 字段——langgraph 1.x 形状实证）；
  全链输出 `POST /banks/octop-S376V5/memories 200` → `PATCH /banks/octop-S376V5 200`
  body={"name":"Octop-卡帕西知识库专家"}——wiring 在生产对象形态贯通。
- 20:49 断链真因收敛：capture 时点显示名反查在网关自库（octop.db=网关本进程持有
  写锁的 WAL 库）busy 竞态窗口内抛 OperationalError → translate 静默吞 → item
  空名 → 无 PATCH 无日志（观测面同源：logger 树 INFO 不落 journal 见下）。
- 根治①：display 同步空名不再单次即弃——`_schedule_display_retry(bank, agent_id,
  attempts=3, interval=5.0)` writer-loop 延迟重试，每轮重新 translate（负缓存
  ts=0 即重查在位），全静默零阻断。
- 根治②（观测面）：三 logger 全部挂 `octop.hindsight` 树（client=octop.hindsight，
  auto=.auto，tools=.tools——0.1.8 已在树，本轮为 parent 会话"落 root"假设证伪并
  入 README 披露）；宿主 journal 采集 octop.* INFO 即全可见（indicator 键
  HINDSIGHT_RECALL_INDICATOR/RETAIN_INDICATOR 部署侧 true 时 👁 行落盘，
  测试判据含 queued INFO 行断言）。
- 判据升级（治"fixture 形态≠生产形态"，教训二进册）：TestProductionShapeV019
  三条——真 ModelRequest+真 Runtime+contextvar 形状上 _capture_identity 返回
  非空 name、indicator queued INFO 日志行存在、端到端 PATCH 请求体全等；
  SimpleNamespace 仿形从此仅限行为路由断言。
  Production-shape self-evidence on the gateway venv (real langgraph Runtime,
  var_child_runnable_config, real HindsightClient): POST->PATCH 200 chain.
  Busy-window fix: display-name sync retries 3x/5s on the writer loop.
  Loggers confirmed on the octop.hindsight tree. New tests pin the production
  object chain (no SimpleNamespace fixtures for cross-client effects).

## [0.1.8] — 2026-12-12
auto 线显示名同步真机断链修复（CT111 20:37 WS 会话实锤：batch retain
bank=octop-S376V5 created=6 成功、:8888 access 日志 0 条 PATCH → 卡片裸码）。
- 取证（父会话授权 SSH 真机复跑 v0.1.7 探针，gateway 同环境）：
  HOME=/root、OCTOP_HOME=/root/.octop 在位，IdentityResolver 同机反查
  translate("S376V5")=('S376V5','卡帕西知识库专家') ✓、resolve_bank ✓——
  **20:37 断链版本=v0.1.6**（直通空名 deviation 未含 0.1.7 反查），
  且部署 drop-in 残留 `HINDSIGHT_BANK_ID_TEMPLATE=octop-{agent_id}`（v0.1.1
  时代行号模板，靠运行码值形态等效侥幸落对 bank）——建议删该行用默认。
- ② wiring 硬化：显示名反查移到 **capture 时点**（网关主线程、configurable
  在场），translate 结果补全进 item（agent_code/agent_name 双位）；flush
  线程零翻译依赖。bank 与 display 同源消费，杜绝"写成功名哑巴"分叉。
- ③ 判据用例：auto 线真 httpx.MockTransport 端到端断言 POST bank + PATCH
  请求体 `{"name":"Octop-卡帕西知识库专家"}`（禁 Fake 吞链；Fake 仅行为路由）。
- ④ 教训升级条款（入测试纪律）：**所有跨 client 副作用判据必须用 httpx 层
  mock 断言请求体；Fake 类客户端仅限行为路由断言**——v0.1.6 "Fake 复刻前缀=
  测试自证"注记即本盲区前兆，本轮从 Fake 记录名升级到真链 PATCH 断言。
  Display-name backfill moved to capture time; auto line pinned by a real
  httpx-transport test asserting the PATCH body end-to-end. Lesson codified:
  cross-client side effects must be asserted at the httpx layer, Fakes are
  for routing only.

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
