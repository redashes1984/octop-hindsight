# octop-hindsight v0.1.1 复审报告（星鉴 · 2026-12-12 round-2）

被审物：dist/hindsight-tools/ + dist/hindsight-auto/ 0.1.1（ZIP 同名新文件，11 成员结构不变）
取证：官方 PluginManifest 解析器加载 0.1.1 yaml；py_compile + pytest tools 30 / auto 40 = **70 全绿**（.venv = Python 3.12.16，与星码同代际，无 pydantic_core 坑）；真后端（1.3.2）专项探针 4 组（link_budget 对象、reflect tags 透传、扇出 bank 自动建库、探针 bank 已删零残留）；零内网/CT105 独立 grep rc=1（无命中）；镜像线 kind 遮蔽运行时复现探针 ×1；LRU 池驱逐路径 ×2。

## 1. 三条 MAJOR 攻点复验 —— 全部闭环
- **M1 ✅ 闭环**。官方 manifest.py 实弹解析：name=`'记忆工具'`/`'自动长期记忆'`，description 纯文本（中文 name + 英文 desc，双语诉求移 README），kind/entry 合法。SPEC §8.3 已撤销无据条款并回填实证（L110），闭环链条完整。
- **M2 ✅ 闭环**。键面 42→47：`timeout`（env_float 默认 10.0，client L398+retain_batch L507 双消费，test_timeout_key_wired 直连实例断言）、`reflect_tags(_match)`（L332-334 解析→tools L180/auto L335 双消费，passthrough 测试+**真后端 200 实测**）、`additional_banks`/`recall_additional_banks`（write_banks/read_banks L258-264，retain 扇出/recall 跨库保序文本去重，双测试+扇出目标自动建库实测 200）。README 矩阵两包各 47 行=代码 47 字段，**逐行对账吻合**。豁免取证精确核线：`__init__.py` L1821=trusted_dirs 消费点、L1842=chats 换 bank 赋值——行号属实；§4.7+README 豁免节 L132-137 取证链完整。
- **M3 ✅ 闭环**。get_client(overrides) 按 (api_url, api_key) 键控池（L627-646，锁完备）；6 工具全部传表单（L70/111/171/206/253/270）；test_form_api_url_changes_request_host 真断言请求 URL=`http://form.example/v1/...`（host 级，非配置级）。

## 2. 十二 minor 销账表
| # | v0.1.0 finding | 状态 | 取证 |
|---|---|---|---|
| m1 | link_budget include 422 | **修** | `{"entities":{}}` L59 + 真后端 200 |
| m2 | 镜像绕会话纪律 | **修**（带新伤 n1） | L240-244 闸门 + 3 测试 |
| m3 | worker 工具面无门控 | **披露** | README 已知代价节 L142（部署白名单承接）|
| m4 | loop 键泄漏/id 复用 | **修** | (id,loop) 强引用+死条目驱逐，探针证实；L386 防御分支有 NameError 隐患（运行期不可达，nit）|
| m5 | 会话字典无上限 | **修** | OrderedDict LRU 2048 + 测试 |
| m6 | budget 回显失真 | **修** | eff_budget + 测试 |
| m7 | audit no-op | **修** | 参数回显 + v1.3.2 仅 {text} 实测披露 |
| m8 | pages/create 无守卫 | **修** | L207-210/L250 |
| m9 | 降级永久闩锁 | **披露** | README「进程级闩锁（重启恢复）」|
| m10 | tested 声明超证 | **修** | README L5 收敛为「自托管全链实测/云仅 health/harness fixture 加载，真机留 v0.2」|
| m11 | CT105 泄露 | **修** | rack-07，grep 零命中 |
| m12 | atexit 累积/无 shutdown 钩子 | **遗留**（低）| 平台无 hook close 接口；单例生产无碍 |

销账率：9 修 / 2 披露 / 1 遗留。

## 3. 新增面攻击
- **n1（新，必修 v0.1.2）镜像 kind 变量遮蔽**：auto/main.py L236 `kind=args kind`（world/experience）被 L240 `kind=_classify_session` 覆写，实测镜像 content=`(infra) [primary] 服务器在 rack-07`——所有默认开启的镜像写入被标以会话类别污染（cron opt-in 时=[cron]）；测试用子串断言（L437）漏捕。一行改名即修。
- **n2（新，小）扇出 pending 计账倾斜**：middleware 条目扇出 N 库时 _flush_items 每库组各扣 len(items)（L624），入队仅 +1 → additional_banks 配置下 prefetch_waits_for_retain 提前放行。max(0) 地板兜底，负值不可达。
- **n3（新，小）扇出写无主库短路**：docstring L259 声称「Hermes 同语义」，但 tools 侧主库失败后附加库继续写、部分成功即 ok:true（Hermes 语义=主库失败即止）。行为可接受，注释与 README「同语义」措辞需收敛。
- **LRU 池驱逐不 aclose**：溢出逐出的 client 连接池悬置（有界 16，GC 收口），小。
- **TIMEOUT 键自洽性** ✅：默认 10.0 恰等于 §6 retain 定值，connect5/recall15/reflect90 链固定不动，与 §4.7 实现注记一致；唯 page_create 用常量不吃 TIMEOUT（「retain/通用」覆盖面措辞偏宽，nit）。
- **扇出注入面** ✅：banks 仅 env 操作员输入（表单无此字段），路径全过 `quote(safe='')`；模型不可控。

## 4. 终分与 verdict
| 维度 | 分 | 扣因 |
|---|---|---|
| 功能实装 | 31/32 | n1 镜像标签污染 |
| SPEC 符合性 | 29/30 | n3「同语义」措辞超证 |
| 官方规范符合性 | 15/15 | M1 闭环，manifest 实弹过 |
| 代码质量 | 11/13 | n1 回归 + n2 计账 |
| 安全 | 5/5 | 全过（零字面量/零 secret/SSRF containment）|
| 测试可证伪性 | 6/6 | 70 条真断言，host 级/URL 级/体级，拼接防自命中 |
| **总分** | **97/100** | 过 95 门 |

**VERDICT：PASS（v0.1.1 具备官方提交资格）。** 附强制修复单：**n1 必须随 v0.1.2 一行改名闭环**（镜像默认开启，每写必污染，属数据面损伤——提交市场前若来得及建议直接热修为 0.1.2）；n2/n3/池 aclose 随批；m12 记平台债。与 round-1 分差归因（78→97）：M1/M2/M3 三项 major 全闭 +15（规范符合 8→15、SPEC 18→29、功能 30→31）；minor 批量销账 +4（质量 12→11 反降 1 因 n1/n2 新增回归，测试 5→6）；新伤 n1 为唯一致损项，系修 m2 时引入。
