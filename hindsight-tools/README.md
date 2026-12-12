# hindsight-tools — Octop 显式记忆工具插件

> **版本锚**：由 Hermes hindsight 插件 **v2.0.0**（plugin.yaml `version: 2.0.0`，上游 `hindsight-integrations/hermes`）移植，功能全量对齐（55 键面中 51 实装，4 键豁免见文末豁免节与 docs/SPEC.md §4.7）。

kind: `tool` · 后端：Hindsight API（默认**官方云** `https://api.hindsight.ai`，自托管显式设 `HINDSIGHT_API_URL`）。
功能等价于 Hermes hindsight 插件 2.0.0 的工具面。
tested with: **Hindsight API 1.3.2 自托管全链实测**（retain/recall/reflect/pages/stats 真后端冒烟）；官方云（api.hindsight.ai）仅验证 DNS 与 `/health`，写读路径未实弹（v0.2 补）。加载验证环境：octop-harness 源码 fixture（Octop 1.0.3b9 线上市场真机加载留 v0.2）。

## 安装（三步）

```bash
# 1. 安装插件
octop plugin install ./dist/hindsight-tools          # 目录安装，或 ZIP：
octop plugin install ./hindsight-tools-0.1.0.zip
# 2. 注入配置（见下）
# 3. 重启 Octop gateway / 新会话生效
```

**云模式**（注册 Hindsight 云账号，组织 API key 注入即用）：

```bash
export HINDSIGHT_API_KEY="<你的组织 key>"
export HINDSIGHT_BANK_ID="my-agent"
```

**自托管**：

```bash
export HINDSIGHT_API_URL="http://<your-host>:8888"   # 你的 Hindsight 服务地址
export HINDSIGHT_BANK_ID="octop"
# 后端开了租户鉴权（HINDSIGHT_API_TENANT_*）时再设 HINDSIGHT_API_KEY
```

依赖 `httpx>=0.27`（plugin.yaml `requires`，加载时 pip 安装）。零密钥入包。

## 工具（6 个，返回统一 JSON 字符串）

| 工具 | 参数 | 说明 |
|---|---|---|
| `memory_retain` | content, context?, tags?, timestamp?, occurred_at? | 写入记忆；tags 与全局 retain_tags 合并；retain_source 开启时附 metadata.source |
| `memory_recall` | query, limit?, tags?, budget? | 语义召回（semantic+keyword+entity graph+rerank） |
| `memory_reflect` | query, context_budget?, audit? | 跨记忆合成推理（90s 超时，429 指数退避重试 2 次） |
| `memory_pages_list` | query?, limit? | 页面列表/搜索（`HINDSIGHT_PAGE_TOOLS=off` 时不注册） |
| `memory_page_create` | title, content, tags? | 建活页（`HINDSIGHT_PAGE_CREATE_TOOL=on` 才注册，默认关） |
| `memory_bank_stats` | — | bank 规模/活动统计 |

每个工具带表单字段 `api_url / bank_id / budget / tags / agent_code / agent_name`（Dashboard 按 Agent 配置，**留空继承环境变量**）。优先级：表单 > env > 默认。

## 配置矩阵（env，前缀 `HINDSIGHT_`，两包共读）

### 连接与身份

| 键 | 默认 | 作用 | 示例 |
|---|---|---|---|
| API_URL | `https://api.hindsight.ai` | 后端地址；发行默认云，自托管必显式设置 | `http://<your-host>:8888` |
| BANK_ID | `octop` | 全局记忆库 | `octop-prod` |
| BANK_ID_TEMPLATE | `octop-{agent_code}` | 分库模板 v0.1.2：`{agent_code}` 运行码（推荐，如 octop-56XNNC）、`{agent_name}` 清洗显示名（中文可，如 octop-Ops-运维工程师）、`{agent_id}` 行号（兼容保留，**不建议命名**——12-08 WS 行号 403 前科）。回退链 code→name→全局（WARN）；展开值经 sanitize（空白/·// 折叠 -，保留 Unicode 词字符+`-._`，≤48） | `octop-{agent_code}` |
| API_KEY | （空） | Bearer；云必填，自托管选填 | `hs_…` |

### 自动召回线（hindsight-auto 消费）

| 键 | 默认 | 作用 | 示例 |
|---|---|---|---|
| AUTO_RECALL | `true` | 自动召回总开关 | `false` |
| MEMORY_MODE | `tools` | `context`=仅注入（本包注册 0 工具） | `context` |
| BUDGET | `mid` | 召回预算 low/mid/high 直传后端 | `high` |
| REFLECT_BUDGET | 跟随 BUDGET | reflect 专用预算 | `low` |
| RECALL_MAX_TOKENS | `4096` | 召回 token 预算 | `8192` |
| RECALL_MAX_TOKENS_MODE | `fixed` | `per_message`=按单消息均分份额 | `per_message` |
| RECALL_MAX_INPUT_CHARS | `800` | 查询截断长度 | `500` |
| RECALL_MIN_SCORES | （空） | JSON 分数地板（服务端过滤） | `{"semantic":0.3}` |
| RECALL_TYPES | `observation` | 事实类型过滤（逗号分隔） | `observation,world` |
| RECALL_TAGS | （空） | 召回标签过滤 | `user,proj` |
| RECALL_TAGS_MATCH | `any` | any/all/any_strict/all_strict/exact/none | `all` |
| RECALL_EXCLUDE_TAGS | （空） | 客户端剔除带任一该标签的结果（留库不删） | `internal` |
| RECALL_PROMPT_PREAMBLE | 内置英文抬头 | 注入块文案 | `长期记忆：` |
| RECALL_QUERY_STRIP_PATTERNS | （空） | 每行一条正则，命中行从查询剥离 | `^Boilerplate:.*` |
| RECALL_SYNC | `false` | true=关闭后台预取、全部同步召回 | `true` |
| PREFETCH_METHOD | `recall` | recall/reflect/paginated/link_budget | `reflect` |
| PREFETCH_WAITS_FOR_RETAIN | `true` | 召回前等本地落库队列排空 | `false` |
| PREFETCH_RETAIN_DRAIN_TIMEOUT | `10.0` | 上述等待秒数 | `5` |
| SESSION_CONTEXT | （空） | 会话级上下文串拼入查询 | `项目: Octop` |

### 自动落库线（hindsight-auto 消费；retain 面影响本包写入形状）

| 键 | 默认 | 作用 | 示例 |
|---|---|---|---|
| AUTO_RETAIN | `true` | 自动落库总开关 | `false` |
| RETAIN_EVERY_N | `1` | 每 N 回合攒批落库 | `4` |
| RETAIN_STRATEGY | （空） | item.strategy 透传后端 | `conversation` |
| RETAIN_ASYNC | `true` | false=同步落库 | `true` |
| RETAIN_CONTEXT | `conversation between Octop Agent and the User` | 转写上下文标签，支持 {agent_id}/{thread_id}/{n} | `conv {agent_id}` |
| RETAIN_USER_PREFIX | `User` | 转写行前缀 | `U` |
| RETAIN_ASSISTANT_PREFIX | `Assistant` | 转写行前缀 | `A` |
| RETAIN_SOURCE | （空） | 非空时 item.metadata.source 标注来源 | `octop-plugin` |
| RETAIN_TAGS | `octop` | 基础标签（与 per-call 合并非覆盖） | `octop,team` |
| RETAIN_OBSERVATION_SCOPES | `shared` | 观察合并范围 per_tag/combined/all_combinations/shared | `combined` |

### 镜像 / 纪律 / 指示器 / 门控

| 键 | 默认 | 作用 | 示例 |
|---|---|---|---|
| REFLECT_TAGS | （空） | reflect 标签过滤，透传 /reflect body（空=全库推理） | `user,proj` |
| REFLECT_TAGS_MATCH | `any` | reflect 标签匹配模式 | `all` |
| AGENT_CODE | （空） | 运行码：**默认自动识别**——WS 生产会话直通（configurable 给 6 位运行码即采用，v0.1.5）+ 行号查库翻译（sqlite RO/PG）双链；表单 > env > 自动 | `56XNNC` |
| AGENT_NAME | （空） | 显示名：默认自动识别（同翻译链的 name 列），表单 agent_name > 此 env > 自动；进 {agent_name} 变量并同步 bank 卡片 display_name——**WebUI 统一显示为 `Octop-<原名>`**（幂等拼接，v0.1.6；bank id 的 octop- 机读前缀不变） | `Ops · 运维工程师` |
| ADDITIONAL_BANKS | （空） | 多库扇出：额外读写库列表（逗号分隔保序去重）。tools 写面=尽力而为部分成功（主库失败不短路附加库，与 Hermes「主库失败即止」不同）；auto 线逐库独立重试 | `team,project-x` |
| RECALL_ADDITIONAL_BANKS | （空） | 只读召回库列表（排写面之后） | `shared-lib` |
| TIMEOUT | `10.0` | retain/通用请求 read 超时秒数（连接 5s/recall 15s/reflect 90s 链固定） | `30` |
| MIRROR_BUILTIN_MEMORY | `true` | 内置 memory_save 写入镜像进 bank | `false` |
| MIRROR_TO_OWN_BANK | `true` | 镜像写 per-agent bank（模板展开） | `false` |
| RECALL_CRON | `false` | cron 会话是否自动召回 | `true` |
| RETAIN_CRON | `false` | cron 会话是否自动落库 | `true` |
| RETAIN_KANBAN | `false` | 子专家写许可（false=只读） | `true` |
| RECALL_INDICATOR | `false` | 注入时 INFO 日志 👁 计数行 | `true` |
| RETAIN_INDICATOR | `false` | 落库排队时 INFO 日志 👁 计数行 | `true` |
| PAGE_TOOLS | `true` | 注册 pages 工具 | `false` |
| PAGE_CREATE_TOOL | `false` | 注册建页工具 | `true` |

## 观测面（v0.1.9）

日志挂 `octop.hindsight` 层级（client=`octop.hindsight`，auto=`octop.hindsight.auto`，
tools=`octop.hindsight.tools`）；v0.1.10 起 setup 自挂幂等 StreamHandler(stdout)+INFO——
octop.service 的 stdout 即 journal 捕获面（宿主未配 octop.* handler 的实证修正），
加载时输出一行 banner 可作通道验收；
`HINDSIGHT_RECALL_INDICATOR/RETAIN_INDICATOR=true` 时 👁 计数行随注入/落库发出。
display_name 同步带 5s x3 延迟重试（网关自库 WAL busy 竞态窗口容错，v0.1.9）。

## 零配置身份（v0.1.3）

插件自动识别当前专家：运行时给的是 agents 表**行号**（configurable.agent_id /
observability id），插件以**只读**方式查本机 Octop 控制面存储翻译为运行码与显示名——
sqlite URI `mode=ro` 强制（禁写禁 DDL，timeout 2s，单条 SELECT，LRU-64 + 表级 30s TTL），
路径统一 `<base>/octop.db` 且以文件存在为判据（`OCTOP_HOME` 指定 base，缺省 `~/.octop`；目录在而文件不在=静默回退，v0.1.4 修复桌面形态）；env `DATABASE_URL` 以
`postgres://` 开头（octop.service 注入形态）时 psycopg 只读懒连接。
零凭据出网、任何失败静默回退全局 bank。行号本身**永不**用作 bank 名。
翻译优先级：表单 agent_code/agent_name > HINDSIGHT_AGENT_CODE/NAME > 自动识别。
自动识别双形态（v0.1.5 互斥判据）：`^[A-Z0-9]{6}$` 含字母=运行码直通（v0.1.7：本机 DB 可读时反查显示名，远端维持空名）；纯数字=行号查库。
display_name 同步为 60s TTL 重发窗（删库重建后名字自动恢复，v0.1.5）+ busy 空名 5s x3 延迟重试（v0.1.10）。
通道形状注记（v0.1.11）：身份链（读/写/镜像/显示四线）依赖 graph-run 的 configurable 上下文——
service WS/dashboard 会话完整成立；CLI embedded 通道无 contextvar 时读线回落全局 bank（写线不受影响）。

## 故障降级行为

- `401/403` → 全进程静默降级为无记忆模式（工具返回 `{"ok": false, "error": "…degraded"}`，WARN 一次，之后零请求）。
- 网络故障 / 5xx → WARN 日志 + 失败返回值，绝不抛异常打断对话。
- bank 不存在时首次 retain 自动建 bank。

## 隐私声明

记忆内容只流向你配置的 `HINDSIGHT_API_URL`。默认值指向 **Hindsight 官方云
（api.hindsight.ai，Vectorize 运营）**——使用默认即接受该服务商的处理条款；
不接受者请显式设置自托管地址。本插件不收集遥测，包内零密钥。

## 正式豁免（复审轮，星鉴审计 M2）

按 SPEC §4 口径逐项披露，非静默缺失：

| 键 | 豁免理由（取证） |
|---|---|
| `trusted_project_dirs` | Hermes 侧用于"受信任目录里的 git 仓库经 `.hindsight/config.toml` 自选 bank"（plugins/hindsight/__init__.py L1821 消费）。Octop 插件配置面=env+按 Agent 表单，`PluginContext` 全 API（octop_harness/plugins/context.py L18-166）无仓库/项目解析点，无消费面 → 概念级豁免。 |
| `chats` | Hermes 的 per-chat bank 覆盖表（__init__.py L1842：`chats[<id>]` 命中即换 bank）。Octop 插件运行时无 per-chat 配置层（`get_tool_config` 仅 Agent 作用域，plugins/tools.py），等价能力=表单 bank_id 按 Agent 覆盖 + `BANK_ID_TEMPLATE` 按 agent 分库 → 以既有键覆盖场景，键豁免。 |
| `mode` / `llm_*` / `port_health_grace_timeout` / `idle_timeout` | embedded 形态专属（§4 豁免文句点名），本包恒为 external。 |
| `timeout` | 复审轮 已实装为 `HINDSIGHT_TIMEOUT`（Hermes 默认 120s=云慢调用；本包默认 10s 保 §6 定值链语义，云用户调大）。 |

已知代价（m 级披露）：`tags_match=none` 服务端仍全量检索，窗口挤占致命中量缩水；
`prefetch_waits_for_retain` 只等本地队列（服务端 operation 追踪留 v0.2）；
镜像线只拦 `memory_save` 工具调用（atom 直写不经 hook 可见面）；子专家显式工具面
（`memory_retain` 等）不受 `retain_kanban` 门控——Octop tool 注册层无会话可见性，
平台限制，Hermes 侧对应"worker 拿不到 retain 工具"由部署方在 Agent 工具白名单配置实现。
401/403 降级为进程级永久闩锁（重启进程恢复）。

## 范围说明

- 不做 embedded 形态（插件内起 daemon）与 `llm_*` 配置键。
- Hermes 桌面 indicator 不可移植，等价实现 = 👁 日志计数行（默认关）。
- 同 document append 语义需 Hindsight ≥0.5.0（实测 1.3.2 满足）。

## 测试

```bash
cd hindsight-tools && pytest        # 32 项，全离线 mock httpx（含官方 loader 集成回归）
```

---

# hindsight-tools (English)

> **Version anchor**: converted from Hermes hindsight plugin **v2.0.0** (upstream `hindsight-integrations/hermes`); full feature parity — 51/55 keys implemented, the rest formally exempted (see exemptions section & docs/SPEC.md §4.7).

Explicit long-term memory tools for Octop agents, backed by the Hindsight API
(default: **official cloud** `https://api.hindsight.ai`; set `HINDSIGHT_API_URL`
for self-hosted). Tested against **Hindsight API 1.3.2 self-hosted, full-chain** (live smoke); the official cloud endpoint is verified for DNS and `/health` only — write/read paths not yet exercised (v0.2). Harness load verified against octop-harness source fixtures.

**Install (3 steps)**: ① `octop plugin install ./dist/hindsight-tools` (or the
0.1.0 ZIP). ② Configure — cloud: `export HINDSIGHT_API_KEY="<your organisation
key>"` (plus optional `HINDSIGHT_BANK_ID`); self-hosted: `export
HINDSIGHT_API_URL="http://<your-host>:8888"` (+ `HINDSIGHT_API_KEY` when tenant
auth is enabled on the backend). ③ Restart the gateway. Dependency `httpx>=0.27`
installs on load. No secrets ship in the package.

Six tools, all returning JSON strings: `memory_retain` (content, context?,
tags?, timestamp?, occurred_at?; tags merge with configured retain tags),
`memory_recall` (query, limit?, tags?, budget?), `memory_reflect` (query,
context_budget?, audit?; 90 s timeout, exponential 429 backoff, 2 retries),
`memory_pages_list` / `memory_page_create` (living documents the server writes
from memory; gated by `HINDSIGHT_PAGE_TOOLS` / `HINDSIGHT_PAGE_CREATE_TOOL`),
`memory_bank_stats`.

Every tool exposes per-agent dashboard form fields `api_url / bank_id / budget /
tags / agent_code / agent_name`; blank fields inherit the environment (precedence: form > env > defaults).
The full bilingual key matrix — key, default, purpose, example — is in the
Chinese section above; key names and defaults are identical.

**Failure behaviour**: HTTP 401/403 silently degrades the process to no-memory
mode (one WARN, zero further requests); network/5xx errors log a WARN and return
`{"ok": false}`. The plugin never raises into the harness. Missing banks
auto-create on first retain.

**Privacy**: your memory content flows only to the `HINDSIGHT_API_URL` you
configure. The default target is the Hindsight official cloud (api.hindsight.ai,
operated by Vectorize) — using it means accepting the operator's terms; set a
self-hosted URL if that is not acceptable. No telemetry, no credentials in the
package.

**Scope**: embedded mode and `llm_*` keys excluded; desktop indicators emulated
as `👁` log lines (off by default). Run `pytest` inside the package for the
offline mock-transport suite (32 tests, incl. official-loader integration).

错误语义分层（v0.1.15）：404「Bank not found」等业务错返回体透传后端 detail 原文（含库名，可自证）；「memory backend unavailable」只对应连接故障/5xx/熔断/auth。memory_bank_stats / memory_pages_list 的 bank 参数：空串/缺省=自己的库（身份链），点名=跨库只读。

熔断恢复注记（v0.1.13）：后端瞬时故障触发熔断后自动半开探测恢复，工具返回体附 circuit 元数据（state/opened_at/retry_after_seconds）；404 bank 不存在=业务态不计熔断。
