# octop-hindsight v0.1.0 审计报告（星鉴 · 2026-12-12）

被审物：dist/hindsight-tools/ + dist/hindsight-auto/（= GitHub redashes1984/octop-hindsight @3c31e35）
基准：SPEC.md §4/§5/§6/§7/§8 + PLUGIN_SPEC.md + 官方源码（context.py / manifest.py / memory.py L336-602 / echo-tool）
取证：py_compile 全绿；离线 pytest tools 23 + auto 33 = 56 全绿（.venv，asyncio auto 模式）；真后端冒烟 dist/smoke_example.py 10 步全 PASS @10.10.4.10:8888（v1.3.2，/v1/version 实测）；契约专项 curl 探针 5 组（探针 bank 已删，零越界）。
环境偏差：任务书指定 .venv-ab 不存在，用同目录 .venv（pytest 9.2.0/httpx/langchain 1.6.0）跑，不构成 finding。

## 裁决（五条专项）
1. **retain items body — 站代码侧，SPEC §3 契约文错**。实测：单对象 body → 422 `{"loc":["body","items"],"msg":"Field required"}`；items 数组 → 200 success；SPEC §3 声称的 /memories/batch → 405。代码 docstring L6-11 自述与实测吻合。⇒ 修 SPEC §3 文本，非改码。
2. **tags_match=none 客户端过滤 — 成立，带已知代价**。实测 422：服务端枚举仅 any/all/any_strict/all_strict/exact，无 none。客户端「不下发 tags + 结果只留无标签」语义正确；代价是 none 态下服务端仍全量检索，max_tokens 窗口被有标签项挤占 → 命中量缩水（记录为 m17）。
3. **prefetch 映射 — 部分成立，link_budget 实测坏**。recall/reflect 有效（冒烟+测试）；paginated 映射为不发 include（无操作别名，README L134-135 已披露）；**link_budget 发 include={"entities":true} 实测 422**（服务端 include 值为对象非布尔）→ 该旋钮运行时静默失效（降级纪律内）。见 m1。
4. **镜像覆盖面 — 成立（tool 面）+ 合规披露（atom 面）**。memory_save 拦截实测通过（冒烟第9步）。内置 atom 直写发生在 harness 后台 extract 定时器（memory.py L336 起结构），不在任何 middleware hook 可见面内——SPEC §4.4 的「atom 写路径经 middleware hook」要求超出官方接口能力，README L136-137 披露充分，接受。
5. **云默认 — 成立，写面未实弹**。api.hindsight.ai 有 DNS、/health 200，与官方域 api.hindsight.vectorize.io 同 IP（8.233.104.54，同一服务）。无 key 无法验证 cloud retain/recall 写读路径 → README L8「与官方云 v1 路由 tested」对云侧超出证据，v0.2 补实弹。见 m10。

## Findings

### MAJOR（3，阻塞官方提交）
- **M1｜plugin.yaml 双语 {en,zh} 对象形态官方解析器不收**。manifest.py L36-37：`name=str(data.get("name") or plugin_id).strip()`——dict 被 Python repr 字符串化，实测加载后 name=`"{'en': 'Hindsight Tools', 'zh': '记忆工具'}"`、description 同病 → 市场卡片/UI 显示字面字典。PLUGIN_SPEC.md L74-79 字段表定义 name=显示名、description=简介为纯文本（L62-65 示例纯字符串），全文无对象形态条款；**SPEC §8.3「{en, zh} 对象形态，规范允许」为无据要求**。修法：回退单语字符串（建议英文）或双包名拆分。
- **M2｜键面 42/49，SPEC §4「参数一个不删、不打折」违约**。实装面=HindsightConfig 42 字段=README 矩阵 4+19+10+9 行（两 README 一致）。按 §4 豁免口径（mode、llm_provider/model/base_url/api_key、port_health_grace_timeout）应有 49 键，缺 7：`timeout`（§6 定值链替代，语义上可辩护但未披露为豁免）、`additional_banks`、`recall_additional_banks`（多库扇出写读=功能级缺失）、`trusted_project_dirs`、`chats`（per-chat 覆盖）、`reflect_tags`、`reflect_tags_match`（client.reflect() 形参已具备，配置键未接）。另 `profile`/`idle_timeout` 属 embedded-only，§4 豁免文句未点名 → 严格口径 9 键缺口。§8.1「全配置矩阵表（55 键逐项）」两 README 均未达（42 键，豁免键未逐项列出）。
- **M3｜工具表单 api_url 静默无效，违反 §5 优先级「config_fields > env > 默认」**。get_client() 单例由 env 构建 base_url（hindsight_client.py L591-597），_config_for 解析表单 api_url 进 cfg（L281）后全链无消费（工具只用 cfg.bank_id/budget/tags）→ 表单填 api_url 换端点不生效，且 .env.example L2 与两 README L45「优先级最高/表单>env」明文承诺。测试只断言 bank_id override（test_tools.py L89-93），api_url override 无断言=测试盲区掩盖缺陷。

### MINOR（12，可带病发布）
- **m1** link_budget include 422（见裁决3）；`_INCLUDE_BY_METHOD` 应发 `{"entities":{}}` 形态或删该映射；无测试覆盖。
- **m2** `_mirror_builtin`（auto/main.py L218-251）不做 `_classify_session` 检查 → worker-*/subagent 会话的 memory_save **镜像写绕过 retain_kanban=false 只读纪律**，违反 §4.5（Hermes 语义 retain_kanban 明确统辖「the copy of built-in memory writes」，其 README L394）。无测试覆盖。
- **m3** 子专家显式工具面（memory_retain 等）不受 retain_kanban 门控（Octop tool 注册无会话可见性，平台限制），README「范围说明」未披露；Hermes 语义 workers 拿不到 retain 工具。
- **m4** `_clients[id(loop)]` 键控：旧 loop 的 AsyncClient 不关闭（泄漏）；loop id 复用可取回死 loop 客户端 → httpx 跨 loop RuntimeError 不在 `_request` 捕获集（仅 HTTPError/OSError，L395）→ 「永不抛」纪律的边缘破口。
- **m5** `_turn_counts`/`_buffers` 按 agent|thread 无上限增长，无 LRU/清理（auto/main.py L155-156）→ gateway 长驻慢泄漏。
- **m6** memory_recall 返回 payload 的 `"budget"` 回显 cfg.budget 非 per-call 生效值（tools/main.py L110 vs L131）。
- **m7** memory_reflect 的 audit=true 近 no-op：实测 reflect 响应仅 {text}，raw 前缀判 JSON 自解析（tools/main.py L160-162；client L534-541 把 extras 打包进 JSON 串再由上层 startswith("{") 反判）——绕圈且语义弱。
- **m8** pages_list L183/L202 `int(limit)`、page_create L220 `title.strip()` 无守卫（None/非 int 入参 → 异常出工具），与 retain/recall 的 try 守卫面不一致。
- **m9** `_degraded` 进程级永久闩锁，无恢复探测（401 一次=终身无记忆）。§3 只规定降级方向，合规；建议 README 行为节补一句。
- **m10** README L8 tested 声明超出证据：官方 Octop 1.0.3b9 真机加载未做（本地 harness fixture 验证）；云写面未实弹（§8.5「真实验证版本写清」部分达成）。
- **m11** 测试夹具串「服务器在 CT105」（auto/test_middleware.py L417）——非 §5 禁列内网 IP 字面量（grep 断言通过），但公共发行包泄露内部资产命名，建议中性化。
- **m12** atexit.register 每实例注册不注销（测试构造 ~40 实例=40 钩子）；setup 即起 event loop+daemon 线程，插件卸载无 shutdown 钩子可关（Octop hook API 无 close 接口，记平台债）。

### 通过项（抽查锚点）
零内网字面量（独立 grep + 两包 test_no_lan_literals 拼接防自命中 ✓）；零 secret（Bearer 全链路 f-string 注入 header，不落日志，resp.text[:200] 不含凭据）；SSRF containment 合格（api_url 仅 env/操作员表单，模型不可控；bank_id `quote(safe='')` 防路径逃逸 L421）；超时链 §6 全符（5/10/15/90 常量 L73-78 + per-request 覆盖 L393）；429 退避 (3,9) 重试 2 次 §4.1 符；注入块格式 §4.2 逐字符（真冒烟 [3] 命中，SystemMessage 追加姿势=SPEC 明文，官方 memory.py 是 human 消息盖章制——SPEC 与官方姿势不同，按合同走 SPEC 不记 finding）；document_id=octop-{agent}-{thread} ✓；指示器 👁 文案/默认关 ✓；队列+atexit 5s WARN ✓；cron/subagent 识别 # 注释钉死 §4.5 符；镜像 context/标签 §4.4 符；ZIP 结构 §7.4/PLUGIN_SPEC 符（单根目录、11 成员、无 `..`、无 pycache）；必测 4 条全落（retain body/注入块/攒批/401）；§8.6 既有 52 条保留+新增 2×2（56 实测）；LICENSE MIT ✓ CHANGELOG 双语 ✓ .env.example 全键注释 ✓。

## 评分与结论
| 维度 | 得分 | 依据 |
|---|---|---|
| 功能实装（真后端全链） | 30/32 | 冒烟 10/10；link_budget 坏(m1) |
| SPEC 符合性 | 18/30 | M2 键面 -8；M3 优先级 -2；§8.1 矩阵未达 |
| 官方规范符合性 | 8/15 | M1 manifest 双语不收 -5；tested 声明 m10 -2 |
| 代码质量 | 12/13 | m4/m5/m12 资源面 |
| 安全 | 5/5 | 全过 |
| 测试可证伪性 | 5/5 | 56 条真断言（请求体级/注入块级），拼接防自命中设计佳；覆盖缺口(m1/m2/M3)已单列不重复扣 |
| **总分** | **78/100** | 距 95 质量门 |

**结论：v0.1.0 现状打回，不可提交官方市场。** 阻塞项=M1（改 plugin.yaml 为纯字符串，10 分钟）+ M3（单例改按 cfg.api_url 键控或多 base_url 客户端池，半天）+ M2（补 7 键实装，或在 SPEC §4 正式豁免并 README 逐项列名+理由，2 天）。M2 走「补键」路线工作量最大（多库扇出是功能体），m2（镜像绕纪律）建议随 v0.1.1 一并修——它是只读纪律的实质破口。SPEC §3 retain 契约文本须按实测改 items 形态。
