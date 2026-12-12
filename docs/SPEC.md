# hindsight-octop 插件开发规格（P0 钉死版，2026-12-12）

## 0. 目标
把 Hermes 的 hindsight 记忆插件（本地 /root/.hermes/plugins/hindsight/，v2.0.0）
转换为 **Octop 官方标准插件包**，功能等价，接自托管 Hindsight 后端
http://10.10.4.10:8888（REST，非 MCP）。严格遵循 Octop 官方插件规范，
规范原文已缓存在本地（见 §2 参考文件），禁止自创接口。

## 1. 交付物（两个插件包目录，各自可独立打 ZIP）
```
dist/hindsight-tools/            # kind: tool
├── plugin.yaml                  # id: hindsight-tools, version 0.1.0, kind: tool, entry: main.py, requires: [httpx>=0.27]
├── main.py                      # setup(ctx): 注册 3 个工具
└── README.md
dist/hindsight-auto/             # kind: hook
├── plugin.yaml                  # id: hindsight-auto, version 0.1.0, kind: hook, entry: main.py, requires: [httpx>=0.27]
├── main.py                      # setup(ctx): ctx.middleware(HindsightMiddleware(), priority=60)
└── README.md
```
两包共享配置约定（环境变量，前缀 HINDSIGHT_，见 §5），README 里写清安装法
`octop plugin install ./dist/hindsight-tools`。

## 2. 官方规范参考（本地已缓存，以此为准，不要联网重查）
- Octop 插件包规范全文: octop-harness/../plugin-package.md → 见 /root/.hermes/workdir/octop_plugin_dev/PLUGIN_SPEC.md（从 docs/plugin-package.md 摘取）
- 注册接口源码: octop-harness/src/octop_harness/plugins/context.py（ctx.tool / ctx.middleware 签名）
- 最小工具范例: octop-harness/tests/fixtures/plugins/echo-tool/main.py
- 官方自动记忆中间件（同语义参照！重点研读）:
  octop-harness/src/octop_harness/middleware/memory.py（MemoryMiddleware:
  awrap_model_call L522 / abefore_model L599 / aafter_model L602）
  与 middleware/memory_recall.py（RecallCandidate 结构）
- 官方客户端插件结构参照: octop-memory/plugins/harness/octopmemory_harness/
- 中间件基类来自 langchain.agents.middleware.AgentMiddleware（harness 依赖 langchain，环境内可用）

## 3. Hindsight 后端 REST 契约（v1.3.2，已实测可用）
Base: http://10.10.4.10:8888
- retain: POST /v1/default/banks/{bank}/memories
  body {"items":[{"content": str, "context": str?, "tags": [str], "document_id": str?, "timestamp": iso?, "occurred_at": iso?}], "async": bool}
  → 200（异步抽取）。**契约以星鉴 v0.1.0 审计实测为准：单对象形态 422、/memories/batch 405，批量走 items 数组**（12-12 修订，原单对象摆法系 SPEC 起草错误）
- recall: POST /v1/default/banks/{bank}/memories/recall
  body {"query": str, "budget": "low|mid|high", "max_tokens": int?,
        "tags": [str]?, "types": ["observation","world","experience"]?}
  → {"results":[{"text","score",...}], "retrieval_timestamp"}
- reflect: POST /v1/default/banks/{bank}/reflect  body {"query": str}
  → {"text": markdown}（长调用，客户端超时 ≥90s；后端并发锁 30，连发 429 要退避）
- health: GET /health → {"status":"healthy"}
- 401 时静默降级为无记忆模式并 WARN 日志（bank 不存在时 retain 会自动建 bank，无需预建）

## 4. 功能全量清单（Hermes hindsight 插件 2.0.0 全部 55 配置键面 → Octop 等价实装，不打折）
口径：功能等价 = 同一能力在 Octop 语义下存在对应实现，参数一个不删。
唯一范围豁免：`mode=embedded`（插件内起 daemon 的云形态）——Octop 侧不做，本部署恒为 local_external；`llm_*` 键与 port_health_grace_timeout 仅 embedded 消费，随之豁免。其余全部实装。

### 4.1 工具面（hindsight-tools 包，kind: tool）
| 工具 | 功能 |
|---|---|
| memory_retain(content, context?, tags?, timestamp?, occurred_at?) | POST /memories；retain_source 开启时附 metadata.source |
| memory_recall(query, limit?, tags?, budget?) | POST /memories/recall；参数默认从共享配置继承 |
| memory_reflect(query, context_budget?, audit?) | POST /reflect；超时 90s，429 指数退避重试 2 次 |
| memory_pages_list / memory_page_create(title, content, tags) | page tools（后端 /pages API，对应 page_tools/page_create_tool 两键，默认 page_tools=on, create=off，读配置） |
| memory_bank_stats() | GET /banks/{id}/stats（对应 Hermes dashboard 侧的可见性，最小集） |
所有工具 config_fields 表单字段：api_url / bank_id / budget / tags（留空继承 env）。工具返回值统一 JSON 字符串。

### 4.2 自动召回线（hindsight-auto middleware，awrap_model_call）
实现 Hermes 全部召回旋钮（env + 每 agent 覆盖）：
auto_recall, recall_budget, recall_max_tokens, recall_max_tokens_mode(fixed|per_message), recall_min_scores(semantic/keyword 地板), recall_types, recall_tags, recall_tags_match(any/all/none), recall_exclude_tags, recall_prompt_preamble(注入块抬头文案), recall_query_strip_patterns(正则列表，剥离噪音后查询), recall_sync(prefetch 与首轮同步), prefetch_method(paginated|link_budget), recall_prefetch_method, prefetch_waits_for_retain, prefetch_retain_drain_timeout, session_context(会话级上下文串拼入查询), memory_mode(context=仅注入无工具 / tools=注入+工具)。
注入块格式：<hindsight-memory context="memories recalled for this query">JSON数组</hindsight-memory>，作为 system 追加消息插入（对齐 memory.py 的注入姿势，保持 LangChain message 类型合法；注入前清洗 <image> 占位）。
首条消息即时召回：thread 首轮强制同步召回（对应 Hermes 2.0.0 feat）。
budget 语义：low/mid/high 直传后端。

### 4.3 自动落库线（aafter_model + 队列）
auto_retain, retain_every_n_turns, retain_strategy(every_n_turns 实现; append 语义), retain_async(默认 true，fire-and-forget + 失败 1s 重试 1 次), retain_context(user+assistant 全文模板), retain_user_prefix/retain_assistant_prefix(消息前缀标签), retain_source(默认空=关), retain_tags(全局基础标签，与手动 tags 合并非覆盖), document_id=f"octop-{agent_id}-{thread_id}" 稳定复用（后端 ≥0.5.0 append 语义，1.3.2 满足）。
会话结束队列保留：asyncio 队列 + atexit/shutdown flush，drain 超时 5s WARN。
observation_scopes: per_tag|combined|all_combinations —— 透传 retain 时的标签分组策略（后端 tags 参数按 scope 展开）。

### 4.4 镜像线（mirror_builtin_memory + mirror_to_own_bank）
拦截 Octop harness 内置记忆写入（memory.py 的 memory_save 工具调用与 built-in atom 写路径，经 middleware hook）→ 转 retain 入 bank（context="built-in memory mirror"，标签 mirror:octop）；mirror_to_own_bank=true 时写各 agent 自己的 bank（bank_id_template 展开 {agent_id}），false 写全局 bank_id。默认 true。

### 4.5 上下文纪律（对应 recall_cron/retain_cron/retain_kanban）
Octop 有 cron 子系统与多专家（agent）体系：middleware 从 runtime config 读会话来源标记（configurable 里 thread/session 元数据，cron 任务命名约定识别，取不到时按 primary 处理，README 注明识别依据=octop cron job 的 thread 前缀，实现时用 # 注释钉死取法）。
- cron 会话：默认跳过 auto recall（recall_cron=false），默认跳过 auto retain（retain_cron=false）
- 子代理/委派会话：只读（retain 禁写、recall 允许）——对应 retain_kanban=false 语义，键名保留 retain_kanban（= Octop 子专家写入许可）

### 4.6 指示器（recall_indicator/retain_indicator）
Hermes 侧默认 false 且我们配置为 false；等价实装 = logging.info 一条带 👁 字形与计数（"recalled 34 memories" / "queued 2 turns for memory"），两键控制开关。

### 4.7 正式豁免记录（v0.1.1，星鉴审计 M2 授权路径）

| 键 | 处置 | Octop 侧取证 |
|---|---|---|
| trusted_project_dirs | 豁免（概念无对应） | Hermes 消费点 plugins/hindsight/__init__.py L1821（git 仓库 .hindsight/config.toml 自选 bank）；Octop PluginContext 全 API 面 octop-harness/src/octop_harness/plugins/context.py L18-166 无仓库/项目解析钩子，get_tool_config 仅 Agent 作用域（plugins/tools.py） |
| chats | 豁免（per-chat 配置层不存在） | Hermes 消费点 __init__.py L1842（chats[<id>] 命中换 bank）；Octop 等价能力=BANK_ID_TEMPLATE 按 agent 分库 + 表单 bank_id 按 Agent 覆盖 |
| mode / llm_provider / llm_base_url / llm_api_key / llm_model / port_health_grace_timeout / idle_timeout | embedded 形态豁免（§4 口径点名） | — |

实现注记：`timeout` 键实装为 HINDSIGHT_TIMEOUT（默认 10.0s，覆盖 retain/通用
read 超时；§6 定值链 5/15/90 不动——Hermes 云默认 120s 系云慢调用补偿，README 披露）。


## 5. 配置（两包共读，环境变量 + 工具 config_fields 表单）
**发行口径：插件提交 Octop 官方市场，面向全体用户——包内一切默认值不得出现任何内网字面量。**
- HINDSIGHT_API_URL：**默认 https://api.hindsight.ai（官方云）**；自托管用户显式设置（如 http://<host>:8888）。包内（代码/README/tests/.env.example）禁止出现 10.10.4.*/192.168.* 字面量——验收 grep 断言。
- HINDSIGHT_BANK_ID（默认 octop；多用户=多 expert 场景引导用 bank_id_template）
- HINDSIGHT_BUDGET（默认 mid）
- HINDSIGHT_RETAIN_EVERY_N（默认 1）
- HINDSIGHT_RETAIN_TAGS（默认 "octop"）
- HINDSIGHT_API_KEY（云模式必填=组织 key；自托管按后端 HINDSIGHT_API_TENANT_* 配置选填；代码全链路支持 Bearer）
- 优先级：工具 config_fields > 环境变量 > 默认值

## 8. 官方提交要求（发行版硬性，v0.1.0）
1. 双语 README（中文在前，与 Octop 文档生态一致）：安装三步（octop plugin install）、云/自托管两种配置示例（云端用你注册账号拿到的 API Key 形态描述，自托管示例统一写 http://<your-host>:8888 占位）、全配置矩阵表（55 键逐项：默认值/作用/示例）、故障降级行为说明、隐私声明（数据流向=你配置的 API_URL，云模式注明服务商）。
2. 包根附 .env.example、LICENSE（MIT）、CHANGELOG.md（0.1.0 初始发布）。
3. plugin.yaml：name/description **必须纯文本字符串**（官方 manifest.py L36-37 用 str() 强转，dict 会变 Python repr 上市场卡片——星鉴 v0.1.0 M1 实证；12-12 撤销原"规范允许对象形态"无据条款）；双语诉求由 README 承担，manifest 用中文 name + 英文 description。icon 用 🧠 emoji、group: tools、requires 保持 httpx。
4. 冒烟脚本 dist/smoke.py 重写为发行版 dist/smoke_example.py：目标端点与 bank 全部取自环境变量（默认 localhost:8888 示例），零内网痕迹——我们内部回归时再用 env 指回 CT105。
5. 兼容性声明：README 注明 tested with Octop 1.0.3b9+ / Hindsight API 1.3+（真实验证版本写清）。
6. 测试断言更新：新增 test_no_lan_literals（全包源码 grep 10.10.4|192.168 == 0）+ test_cloud_default + 既有 52 条全保留。
7. 内部部署衔接（不改包）：我们 CT111 上线时 compose env 注入 HINDSIGHT_API_URL=http://10.10.4.10:8888 即可——发行版与内部部署共用同一 ZIP，配置差异全在宿主 env，这是"通用件"的判据。

## 6. 硬性纪律
- 全异步 httpx.AsyncClient，单例复用，timeout 连接 5s / recall 15s / retain 10s / reflect 90s
- 任何后端故障 = 静默降级 + logging.warning，绝不向 harness 抛异常打断对话
- 不硬编码 IP 于代码（走 env 默认值，compose 可覆盖）
- 零 secret 入包；README 说明 key 用环境变量注入
- 依赖仅 httpx（stdlib + langchain 已有），requirements 声明进 plugin.yaml requires
- py_compile + 每包自带 tests/（pytest，mock httpx 断言 4 条：retain body、recall 注入块格式、
  aafter_model 攒批计数、401 静默降级）
- 中文注释，函数 docstring 英文（工具 description 会被模型读到，写英文+中文示例）

## 7. 验收（P2 测试单标准）
1. py_compile 全绿；pytest 全绿
2. 真后端冒烟：curl 等价脚本模拟两包调用路径 → bank `octop-smoke` 内
   retain 200 / recall 命中注入块 / reflect 出文
3. 隔离性：不读写 hermes-* 与 openclaw-eva bank（代码层 grep 断言 + 冒烟后
   GET /v1/default/banks 列表核对仅新增 octop* 前缀）
4. 打包：zip -r hindsight-tools-0.1.0.zip hindsight-tools 成功，
   结构符合 plugin-package.md（单一插件根，无 .. 路径）
