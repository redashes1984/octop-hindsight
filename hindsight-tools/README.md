# hindsight-tools — Octop 显式记忆工具插件

kind: `tool` · 后端：Hindsight API（默认**官方云** `https://api.hindsight.ai`，自托管显式设 `HINDSIGHT_API_URL`）。
功能等价于 Hermes hindsight 插件 2.0.0 的工具面。
tested with: **Octop 1.0.3b9+** / **Hindsight API 1.3.2**（自托管实测）与官方云 v1 路由。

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

每个工具带表单字段 `api_url / bank_id / budget / tags`（Dashboard 按 Agent 配置，**留空继承环境变量**）。优先级：表单 > env > 默认。

## 配置矩阵（env，前缀 `HINDSIGHT_`，两包共读）

### 连接与身份

| 键 | 默认 | 作用 | 示例 |
|---|---|---|---|
| API_URL | `https://api.hindsight.ai` | 后端地址；发行默认云，自托管必显式设置 | `http://<your-host>:8888` |
| BANK_ID | `octop` | 全局记忆库 | `octop-prod` |
| BANK_ID_TEMPLATE | `octop-{agent_id}` | 多专家按 agent 分库模板（镜像线消费） | `octop-{agent_id}` |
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
| MIRROR_BUILTIN_MEMORY | `true` | 内置 memory_save 写入镜像进 bank | `false` |
| MIRROR_TO_OWN_BANK | `true` | 镜像写 per-agent bank（模板展开） | `false` |
| RECALL_CRON | `false` | cron 会话是否自动召回 | `true` |
| RETAIN_CRON | `false` | cron 会话是否自动落库 | `true` |
| RETAIN_KANBAN | `false` | 子专家写许可（false=只读） | `true` |
| RECALL_INDICATOR | `false` | 注入时 INFO 日志 👁 计数行 | `true` |
| RETAIN_INDICATOR | `false` | 落库排队时 INFO 日志 👁 计数行 | `true` |
| PAGE_TOOLS | `true` | 注册 pages 工具 | `false` |
| PAGE_CREATE_TOOL | `false` | 注册建页工具 | `true` |

## 故障降级行为

- `401/403` → 全进程静默降级为无记忆模式（工具返回 `{"ok": false, "error": "…degraded"}`，WARN 一次，之后零请求）。
- 网络故障 / 5xx → WARN 日志 + 失败返回值，绝不抛异常打断对话。
- bank 不存在时首次 retain 自动建 bank。

## 隐私声明

记忆内容只流向你配置的 `HINDSIGHT_API_URL`。默认值指向 **Hindsight 官方云
（api.hindsight.ai，Vectorize 运营）**——使用默认即接受该服务商的处理条款；
不接受者请显式设置自托管地址。本插件不收集遥测，包内零密钥。

## 范围说明

- 不做 embedded 形态（插件内起 daemon）与 `llm_*` 配置键。
- Hermes 桌面 indicator 不可移植，等价实现 = 👁 日志计数行（默认关）。
- 同 document append 语义需 Hindsight ≥0.5.0（实测 1.3.2 满足）。

## 测试

```bash
cd hindsight-tools && pytest        # 23 项，全离线 mock httpx
```

---

# hindsight-tools (English)

Explicit long-term memory tools for Octop agents, backed by the Hindsight API
(default: **official cloud** `https://api.hindsight.ai`; set `HINDSIGHT_API_URL`
for self-hosted). Tested with **Octop 1.0.3b9+** / **Hindsight API 1.3.2**.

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
tags`; blank fields inherit the environment (precedence: form > env > defaults).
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
offline mock-transport suite (23 tests).
