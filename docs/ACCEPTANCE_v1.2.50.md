# 实机验收清单（v1.2.50）

> 用途：交付前 / 接手后在**可回滚环境**的人工点检。**不代替** `tests/test_unit.py` + `tests/test_highrisk.py` 单元测试与 `tests/run_all.py --quick`。
> 指针：`STATUS.md` §5/§9 与 `HANDOFF.md` 均指向本清单；缺陷台账见 `ISSUES.md`（唯一权威）。
> **ISS-015**（旧报告 9 类未人工复验）的状态与抽验口径见本文 **§7**。
> **AMD/Intel GPU**：本产品 GPU **指标监控**仅 NVIDIA（NVML/nvidia-smi）；AMD/Intel 仅**探测降级**（`list_gpus` 枚举名称 + `vendor` 字段），**不做 Adrenalin 级驱动写入**。见 `modules/gpu/gpu_monitor.py` 模块说明。
>
> 版本约定：清单内容于 **v1.2.51** 双形态交付中一并纳入（T96/T97 当时不 bump，现随 v1.2.51 发布）。
> 环境：管理员运行 `dist/烬工具箱.exe`（或源码 `main.py`）；改系统项前确认可回滚。

---

## 1. 场景档 ×3（电竞 / 会议 / 静音）

| 项 | 内容 |
|---|---|
| **步骤** | ① 首页 → gamesession/场景区，分别点「电竞档」「会议档」「静音档」；② 管理员 + `confirm(danger=True)` 确认弹窗应出现；③ 应用后查看 MultiStep 步骤结果与文案；④ 设置页「变更审计」刷新，应看到对应 `scenes/apply` 条目；⑤ 用「场景还原」或「一键恢复」回切（可回滚环境）。 |
| **期望** | 电竞：电源高性能 + 网络一键加速等步骤 ok（可选服务组不勾选则不写）；会议：电源均衡、**不动网卡**；静音：电源均衡，不关必要服务；非管理员/拒绝确认时**不写系统**；审计有记录；回切后活动电源回到场景前 GUID（ISS-020：已有 before 不覆盖）。 |
| **备注** | 引擎：`modules/scenes/engine.py`。禁止在无备份环境跳过回切验证。 |

## 2. 审计导出

| 项 | 内容 |
|---|---|
| **步骤** | ① 设置页 →「变更审计」→「刷新审计」；②「导出审计」选择路径（.txt / .json）；③ 打开导出文件核对时间线。 |
| **期望** | 列表新→旧展示；导出文件含 `category/action/detail/ok`（或等价行格式 `scenes/apply … ✓`）；导出失败有 alert，不静默。 |
| **备注** | 数据源 `%LOCALAPPDATA%\烬工具箱\change_audit.jsonl`（仅追加，不参与系统还原）。代码：`modules/audit/engine.py`、`modules/settings/panel.py`。 |

## 3. 诊断推荐

| 项 | 内容 |
|---|---|
| **步骤** | ① 首页点「一键诊断」（后台 `run_task`，勿在 GUI 线程阻塞）；② 阅读探针行与「推荐」列表；③ 对推荐点「应用推荐」（admin + confirm）。 |
| **期望** | 探针四项（延迟/可用内存%/GPU/CPU）；单项失败显示 `—` 而非假 0；**无 NVIDIA 或 GPU 不可用时** GPU 探针 `value=None`，文案含「非 NVIDIA 或未识别，GPU 探针跳过」，且**推荐不因 GPU 缺失误报**（例如仅 GPU 不可用时不得误推电竞档）；有瓶颈时给出对应推荐 key（`scene_esports` / `scene_silent` / `net_optimize` / `keep_current`）。 |
| **备注** | 引擎：`modules/diagnose/engine.py`（`GPU_SKIP_NOTE`）。只读探针不写系统；应用推荐走 scenes/network 既有原子能力。 |

## 4. 调度 HH:MM（设置总开关）

| 项 | 内容 |
|---|---|
| **步骤** | ① 设置页确认「启用场景档调度（总开关）」——**默认关**；② 总开关**不**开启时，在调度区添加 `HH:MM` 任务并确认不会在到点自动改系统；③ 开启总开关（需管理员，非管理员应强制关并提示）；④ 添加合法时间（如 `08:30` / `8:05`→规范化 `08:05`）与非法时间（`25:00` / `nope`）；⑤ 条件允许时观察到点 tick（或只验证 `scheduler_jobs.json` 写入与 list）。 |
| **期望** | 总开关关：tick noop、不 apply 场景；总开关开：到点执行场景档路径并记审计；非法 `HH:MM` 返回 `ok=False`；**不写 Windows 计划任务**（进程内 daemon 60s tick）。 |
| **备注** | 配置键 `scheduler_enabled`（默认 False）；数据 `scheduler_jobs.json`。代码：`modules/scheduler/engine.py`、设置页。 |

## 5. 退出回切电源 / 网络 / 网卡

| 项 | 内容 |
|---|---|
| **步骤** | ① 设置页确认三个相关开关（游戏会话退出回切电源 / 网络 / 网卡高级属性）——后两项 v1.2.49+ 拍板默认 **True**；② 应用某游戏深配置（或电竞档）后记录：活动电源 GUID、TCP/AFD 等网络项、本会话网卡高级属性；③ **退出工具箱**（托盘退出，触发 `_cleanup_on_exit` → `restore_all_sessions`）；④ 用 `powercfg /getactivescheme` 与网络设置界面核对；⑤ 启动工具箱时确认启动对账不误把游戏方案记为用户原值。 |
| **期望** | 退出后电源回到进游戏前 GUID；网络项按开关回切；仅还原本会话优化过的网卡；**游戏中退出**按 ISS-034 口径不强行回切（或与当前实现一致并写明）；失败不得「先 pop 备份再写系统」（ISS-026：成功后再消费记录）。 |
| **备注** | 配置：`game_session_restore_exit` / `game_session_restore_network` / `game_session_restore_adapter`。代码：`modules/gamesession/engine.py`、`watcher.py`、`core/app.py`。 |

## 6. effect-verify A/B

| 项 | 内容 |
|---|---|
| **步骤** | ① 首页 gamesession 卡点「记基线」；② 任意优化/场景应用后点「复测对比」（或依赖 apply 成功后自动记基线）；③ 阅读 A/B 文案；④ 重启工具箱确认回填上次对比。 |
| **期望** | 指标：延迟 ms / 可用内存 MB / GPU 占用%；GPU 不可用显示「GPU:不可用」或 `—`，**不崩溃、不假 0**；文案含 before→after 与差值；`effect_ab.json` 原子写；重启后以 last before/after 回填；会话内复测 after 可顺延为下次基线。 |
| **备注** | 代码：`modules/dashboard/effect_ab.py`。采样在 `run_task` 后台，禁止 GUI 直跑 ICMP（ISS-030 约束）。 |

## 7. 旧报告 9 类抽验（**ISS-015**）

**ISS-015 说明（P2，wontfix 登记）**：`docs/REPORT_v1.2.3_系统检查与实机测试修复报告.md` §7「未覆盖项」列出 9 类高风险路径，自动化测试未覆盖、也**没有**人工复验记录。台账原动作：「暂不验证：需用户在可回滚环境点检」。**本清单即点检入口**——由用户/验收方在可回滚环境勾验，**不要求 AI 后台私自执行** `--live` 或真实 `restore_all`（见 `ISSUES.md` 执行禁令）。

| # | 类别 | 步骤（可回滚环境） | 期望 | 备注 |
|---|---|---|---|---|
| 7.1 | 清理执行 | 系统清理页对安全白名单目标执行一次清理 | 有结果汇总；白名单路径不被删；可用还原/备份策略 | `modules/cleanup` |
| 7.2 | PSO 删除 | 三角洲/显卡优化卡执行 PSO 清理 | 仅删缓存类；失败如实报 | `modules/champion` |
| 7.3 | VBS 关闭 | 系统安全页关闭 VBS（需重启项标明） | 关闭后状态读回一致；有备份/恢复路径 | `modules/system/vbs.py` |
| 7.4 | Win 更新暂停 | 系统安全页暂停 Windows 更新 | 暂停状态可读回；恢复按钮可还原 | `modules/system/windows_update.py` |
| 7.5 | DLSS DLL 替换 | 显卡与游戏优化页对**测试游戏**做 DLSS 替换 | 原子替换（`os.replace`）；中断不半损坏；还原路径可用。**ISS-005 已修 v1.2.34**，抽验确认行为 | `modules/dlss/games.py` `swap_dll` |
| 7.6 | Edge / Appx 卸载 | 系统清理/相关入口对**可测试项**执行 Edge 强制或 Appx 清理 | 确认弹窗；非目标包不动；失败可解释 | 高风险，优先 dry-run |
| 7.7 | 托盘 / 收藏 / 全局搜索 | 托盘菜单、导航收藏、首页全局搜索各点一轮 | 无崩溃；搜索能命中页面 | UI 路径，低风险 |
| 7.8 | 16 项计划任务批量禁用 | 计划任务页批量禁用预设内任务 | 每项成败可见；可批量还原 | `modules/tasks` |
| 7.9 | 一键恢复完整执行 | **仅用户明确授权**：`restore_all` 全量回切并核对电源/网络/服务 | 各模块恢复步骤 ok 统计一致；无假成功；游戏会话记录先回切 | **禁止 AI 未授权执行**（ISS-001/`--live` 禁令） |

## 8. 多卡监控索引

| 项 | 内容 |
|---|---|
| **步骤** | ① 设置页 →「监控显卡」下拉：`list_gpus()` 填充条目；② 选择非 0 索引（多卡机）并保存；③ 首页 GPU 瓦片应跟随所选索引；④ 单卡或 AMD/Intel-only 机：下拉可能为「自动」或厂商探测名，首页应显示 `—` /「未检测到 NVIDIA」而不崩溃。 |
| **期望** | NVML 可用：条目带 `#index 名称`（`vendor=nvidia`，`available=True`）；NVML/smi 不可用：注册表/PowerShell 探测名称 + `vendor` 字段；全部失败：`未知显示适配器` / `vendor=unknown`。`query_gpu` 失败恒 `available=False`，**不假 0**。effect_ab / dashboard 消费端按 None 渲染 `—`。 |
| **备注** | 配置 `gpu_monitor_index`。代码：`modules/gpu/gpu_monitor.py`、`modules/settings/panel.py`、`modules/dashboard/panel.py`。 |

## 9. 系统健康 SMART（T118）

| 项 | 内容 |
|---|---|
| **步骤** | ① 设置页 →「系统健康」→ 点「刷新」；② 确认列表出现 **「磁盘健康 (SMART)」** 一行；③ 读 value（应含磁盘名 / Healthy / 容量）；④ 在无 Storage 模块或 PS 被拒的环境复测一次（或临时改 `_run_ps` 失败），确认该行显示 `unavailable` 且**不崩溃**。 |
| **期望** | 七项探测齐全（**pagefile / uac 自 v1.2.72 起随包交付**；gpu_driver / restore_points / windows_update / vbs / disk_smart / pagefile / uac）。UAC 项只读：`ok` 只表示「读到事实」，**不表示「安全」**（UAC 关闭是玩家常见主动选择），风险表述在 hint；档位名一律不猜，读不到一律 unavailable；SMART 为只读（`Get-PhysicalDisk`），不写磁盘/存储栈；全部 Healthy 时 ok=True；存在非 Healthy 时 ok=False 且 hint 提示备份；PS 失败/输出不可解析时 `value=unavailable`，汇总与 UI 均不抛。 |
| **备注** | 引擎：`modules/health/engine.py::_probe_disk_smart`。UI 动态渲染 `summarize().items`，无需改 panel 列表逻辑。 |

## 10. revkit 自用免责声明（T117）

| 项 | 内容 |
|---|---|
| **步骤** | ① 导航「工具箱 → 逆向工具箱」；② 读页面顶部 Disclaimer 文案；③ 核对措辞含「自用与可回滚研究」「禁止用于未授权软件逆向」；④ 确认解包/导出/重打包功能仍可用（**没有也不需要配置开关**：`revkit_enabled` 是枚无读取点的死键，v1.2.61 起删除并在加载时从磁盘剪除，见 ISS-050/ISS-051）。 |
| **期望** | Disclaimer 可见且措辞完整；发布口径为**自用/研究**，不作为对外主打能力；工程约束不变（只做包结构解析、重打包永不原地覆盖、不执行被解析字节码）。 |
| **备注** | 文案常量：`modules/revkit/panel.py::DISCLAIMER`。口径决策见 `docs/DELIVERY_v1.2.60.md` 与 `ISSUES.md` 执行禁令第 4 条。 |

## 11. AMD ADL 饱和度桥（A 段任何机器可验 / B 段需 AMD 显卡机器）

| 项 | 内容 |
|---|---|
| **为什么单列** | 这是全工具箱**唯一一条无法自动化验证**的写路径：本机是 NVIDIA RTX 4060 Laptop，没有活动 AMD 适配器，`has_amd_active()` 恒为 False，ADL 驱动写入从未在任何机器上跑通过。已验证的只有"桥缺失/不合规时如实拒绝"这一分支（`tests/test_v1256_modules.py::TestBridgeStaticVerification`，9 项含反证） |
| **拆成两段的原因** | v1.2.65（ISS-055）之前，状态行的 `if not amd_active` 排在最前，NVIDIA 机器上**永远**只显示"本区不适用"——于是"指错文件必须被拒"这条校验在非 AMD 机器上**照做也做不出来**。现在适配器状态与桥校验各显示各的，**下面 A 段在任何机器都能验，只有 B 段需要 AMD 显卡** |
| **A. 任何机器可验（桥校验）** | ① 显卡色彩页 →「指定桥 DLL…」选中一个**不是**桥的文件（系统里随便一个 x86 DLL、或改名复制的无关 DLL）；② 点「检测桥」；③ 状态行**第二行必须**显示「文件在，但不是本工具期望的桥（缺少导出符号：…）」，而不是"桥已就绪"——这是 ISS-054 的核心；④ 换回一个真的 x64 桥（若手上有）应显示「桥已就绪（四个必需符号齐备，含版本查询符号）」；⑤ 无论桥判定如何，状态行**第一行**都如实说明本机有没有活动 AMD 适配器（NVIDIA 机器上为「当前没有活动的 AMD 显示适配器：桥可校验，但饱和度写入不可用」）。两行互不短路，是 ISS-055 的判据 |
| **B. 需要 AMD 机器（驱动写入）** | 前置：取得 `amd_color_bridge.dll`（x64，须导出 `AdlColor_Initialize` / `AdlColor_SetSaturation` / `AdlColor_GetLastError` / `AdlColor_Shutdown`；仓库**不内置**此第三方二进制）。⑥ 拖动饱和度到非 50 并点「仅应用 AMD 饱和度」；⑦ 在系统里确认显示器饱和度**确实变化**（人眼或 AMD 面板对照）；⑧ 点「恢复原始色彩」，确认饱和度回到 50 |
| **失败时看什么** | 报「桥文件不合规（…）」⇒ 校验阶段拦下，没执行过该 DLL；报「加载 AMD ADL 桥失败：[WinError 193]」⇒ 校验通过但加载器拒绝（依赖缺失等），此时才轮到系统层；报「AMD ADL 桥版本握手失败」⇒ 桥的 `AdlColor_GetApiVersion` 返回负数或调不动；B 段⑦ 无变化 ⇒ 桥装了、调用成功但驱动不认，属未解项，登记 ISSUES 而不是改代码 |
| **备注** | 引擎：`modules/color/engine.py::AmdBridge`（`check()` / `_handshake()` / `_load()`）；静态解析器 `pe_exports()` **只读文件字节，绝不 `LoadLibrary`**。版本握手刻意**不对数值设门槛**（没有 AMD 机器就确立不了"期望版本"），只按同桥 `SetSaturation` 的"负数即错误"约定判失败。真桥实证可设 `JIN_TEST_BRIDGE_DLL=<路径>` 后跑 `tests/test_v1256_modules.py`，那条会校验导出恰为 5 个符号。A 段③⑤ 的分支另有纯函数单测钉住（`TestAdlStateText`，4 项，不依赖 Qt） |
---

## 12. Defender 护栏（P0-5，2026-10-02 拍板「保留但加护栏」）

| 项 | 内容 |
|---|---|
| **为什么单列** | 工具箱能**关掉本机的实时防护**（`Set-MpPreference -DisableRealtimeMonitoring`），还能删 Defender 隔离历史。这类能力留在包里是有真实用途的（排查误报/兼容），但它同时也是"工具箱自己让机器失去防护"和杀软启发式观感差的来源，必须当成一个有边界的口子来验收，而不是混在"应用与防护"页里默认摆着 |
| **护栏设计** | 一个开关 `advanced_defender`（默认 False），**四处真实读取**：① 引擎层 `system_tools.defender_set_pause` 直接拒绝（无头调用也拦得住）；② `tab_apptools` 不构造那组按钮；③ `cleanup/scanner` 连 `defender_quar` 目标都不列；④ 设置页那个复选框本身。**读不到配置时按"禁止"处理**（fail-closed），默认放行等于没有护栏 |
| **步骤（任何机器可做，不碰杀软）** | ① 打开「应用与防护」页 → 确认**看不到** Defender 实时防护那一组按钮；② 打开「系统清理」→ 勾「深度清理」→ 确认目标列表里**没有**「Defender 隔离历史」；③ 设置页勾选「显示 Defender 相关操作」→ 回到 ①②复看，两处都应出现；④ 再取消勾选 → 应重新消失；⑤ 无头复跑引擎：`"$PY" tests/test_highrisk.py tests.test_highrisk.TestDefenderGuard`（5 项，含"护栏关闭时 `_ps` 必须一次都没被调用"与"配置读失败必须 fail-closed"两项反证过的判据） |
| **步骤（需要装了杀软的机器）** | ⑥ 开启护栏后点「暂停实时防护」→ 期望返回真实结果：成功则 Windows 安全中心显示防护已关；被「防篡改保护」阻止则必须回那句可行动文案，**不得**报"已暂停"；⑦ 点「恢复实时防护」→ 防护回来；⑧ 到设置页「变更审计」确认这两次操作**各有一条记录**（谁在什么时候动了防护，事后必须查得到） |
| **期望** | ①–⑤ 全部成立即护栏有效；⑥–⑧ 在装了 Defender 的机器上必须成立。**注意 ⑥ 的失败文案**：`ok` 由 `returncode` 决定，`"tamper" in err` 只用来**丰富提示**——这是"必要的字符串使用"，与新门禁 `verify_no_string_success` 的判据一致（用字符串承载结论才算违规，翻译错误提示不算） |
| **本机状态** | ①–⑤ **可验**；⑥–⑧ **本机不可测**：这台机器的 Defender 是**被拆除**的（WinSxS / Program Files / DISM 三处都查不到），不是"关闭"。所以"没有杀软日志"不等于"没被动过手"，也不能据此宣称"已验证无误报" |
| **备注** | 引擎：`modules/tweaks/system_tools.py::defender_guard_off / defender_set_pause`；UI：`modules/tweaks/ui/tab_apptools.py`；清理：`modules/cleanup/scanner.py::_candidate_targets`；开关：`core/config.py::_default_config()` 的 `advanced_defender`。回归：`tests/test_highrisk.py::TestDefenderGuard` 5 项 |
---

## 交付勾选

| 项 | 结果（PASS/FAIL/SKIP） | 日期 | 执行人 |
|---|---|---|---|
| 1 场景档×3 | **blocked**（需 `confirm(danger=True)` 弹窗的人工交互 + 写路径受控环境。**口径修正**：原先写"计划里的无头 CLI 落地后可绕开弹窗重验"——v1.2.71 的 CLI **刻意只有读命令**，`--apply` / `--restore-all` 要等 F2 的确认与提权语义在命令行上定义清楚才加（界面上有 `confirm(danger=True)` 兜着，命令行没有，误触代价不对等），所以这一项**不会**因 CLI 落地而解锁） | 2026-10-03 | Maintainer |
| 2 审计导出 | **PASS**（v1.2.71 无头 CLI：`烬工具箱.exe --export-audit <路径> [--fmt json\|txt]`。`tests/verify_cli.py` 断言 rc=0 / 导出条数 == 审计文件真实条数 / **真实 `change_audit.jsonl` 前后逐字节相同**（sha256）/ 全程未导入 PySide6；本机实测导出 297 条。原 SKIP 的理由「需人手点『导出』」已不成立） | 2026-10-03 | Maintainer |
| 3 诊断推荐 | **PASS**（2026-10-03，Maintainer）：原「需人判断」已固化为可复跑断言 —— `tests/test_effect_contrast.py::TestDiagnoseRecommendations` 6 项，覆盖 GPU 吃紧→电竞档、高延迟→电竞档+仅优化网络（两个粒度）、内存紧张→静音档（不关必要服务）、健康机→不给建议、**探针全 None→不得凭空推断**、阈值边界（差 0.1 不报、等于则报）。真机实跑：探针 latency 12ms / 内存空闲 49.7% / GPU 5% / CPU 0% ⇒ 0 瓶颈、推荐 keep_current，与空闲实况相符 | 2026-10-02 | Maintainer |
| 4 调度 HH:MM | **PASS**（2026-10-06，Maintainer）—— 原「需等到点触发」不成立：`tick()` 本身就支持注入 `now`/`apply_fn`/`enabled`。`tests/verify_scheduler_acceptance.py` 8 项：总开关默认关 · 关时 tick 不读盘不执行（防"默认开偷偷改系统"）· 开且到点必走执行路径 · **开但未到点不得执行**（防"每次都跑"的反向错）· HH:MM 规范化与非法拒绝（含 24:00/12:60/12:5 等边界）· `add_job` 非法时间 ok=False · **不写 Windows 计划任务**（源码级禁用 schtasks/TaskScheduler 字样）· 任务文件落数据目录。全程 mock，**未改任何系统设置、未碰电源**（本机电源被组策略锁定且用户要求不要动） | 2026-10-06 | Maintainer |
| 5 退出回切 | SKIP（写路径） | 2026-10-02 | Maintainer |
| 6 effect-verify A/B | **部分自动化**（2026-10-03）：采样环节已由 `tests/verify_effect_sample.py` 覆盖（只读，采磁盘/内存/电源/TCP 全局与各网卡/GPU，两次输出 `--diff` 即得逐项对照）——「**设置生效没有、数值变没变**」现在可复跑；**仍 SKIP 的部分**：「帧率提升多少」这类长时独占采样，需在用户自己的游戏场景里测 | 2026-10-02 | Maintainer |
| 7 旧报告 9 类（ISS-015） | SKIP（需真实历史报告数据） | 2026-10-02 | Maintainer |
| 8 多卡监控索引 | SKIP（**本机只有 1 张物理 GPU**：RTX 4060 Laptop 枚举出 4 个 DISPLAY 但同卡 ⇒ 该项在本机无鉴别力，做了也是假 PASS） | 2026-10-02 | Maintainer |
| 9 系统健康探测 | **PASS**（`tests/verify_acceptance_readonly.py::TestSection9DiskSmart` **4 项**：**七项**探测齐全（pagefile、uac 自 v1.2.72 起随包交付）/ PS 失败降级 / 输出不可解析降级 / 探测只读。UAC 项另锁三条口径：`ok` 只表示读到事实、不猜滑杆档位名、读不到不得渲染成「已关闭」 | 2026-10-04 | Maintainer |
| 10 revkit 自用免责声明 | **PASS**（同上 `TestSection10RevkitDisclaimer` 2 项：措辞四要素齐全 + 不得存在 `revkit_enabled` 开关；**反证**：删掉「禁止用于未授权软件逆向」半句 ⇒ 立即红） | 2026-10-02 | Maintainer |
| 11A AMD 桥校验（任何机器） | **PASS**（同上 `TestSection11ABridgeCheck` 2 项 + 交付版 GUI 实机确认两行文案各自独立显示，见下方"执行环境"） | 2026-10-02 | Maintainer |
| 11B AMD 饱和度写入（**需 AMD 机器**） | **blocked**（本机 NVIDIA RTX 4060 Laptop，`has_amd_active()` 恒 False ⇒ 这一步至今无人验过；需要一台 AMD 显卡机器 + 人眼，不是 wontfix） | 2026-10-02 | Maintainer |
| 12A Defender 护栏（任何机器） | **PASS**（`TestDefenderGuard` 5 项：关闭时 `_ps` 零调用、开启时确实执行、配置读失败 fail-closed、开关有 ≥3 处真实读取、清理目标随护栏增减） | 2026-10-02 | Maintainer |
| 12B Defender 真实暂停/恢复（**需装了杀软的机器**） | **blocked**（本机 Defender 是**被拆除**的，不是关闭 ⇒ ⑥⑦⑧ 无处可验；不得据此写"已验证无误报"） | 2026-10-02 | Maintainer |
| 13 无头只读命令面 | **PASS**（2026-10-04，`tests/verify_cli.py` **41 项**）：命令按 `CLI_COMMANDS` **全枚举**跑 `--json` 并断言「解得开 + `ok` 是 bool」，子命令清单从 `cli.py` 源码现抓，所以加命令不需要回来改门禁（本日 `--drivers`、`--profile-export/--profile-plan` 落地时枚举从 8 → 12 条自动生效）。另断言纯 ASCII 字节（产物态实测会按 GBK 写 stdout）、不导入 Qt（源码态读 `sys.modules`）、跑只读命令期间真实审计文件逐字节不变。覆盖命令：`--version` `--status` `--list` `--build-info` `--timer read|measure|advice|auto` `--export-audit` `--drivers` `--rollback-report` `--profile-export` `--profile-plan`。**边界**：`--timer scan` 与 `--profile-*` 的应用侧**不在其中**——命令行至今只有读命令 | 2026-10-04 | Maintainer |
| 14 设置页新挂载：驱动盘点 / 配置档（任务 I） | **PASS（仅限"接线与判据形状"这一层）**（2026-10-04，`tests/test_settings_ui_mounts.py` **22 项**，离屏真实构造 `SettingsPanel`，零真实 pnputil、零真实写盘）：① 引擎报不出来时状态必须写「盘点失败：…」，不许留空列表冒充「这台机器没有第三方驱动」（ISS-059 同族）；② 导出用**挂在那一行**上的引擎载荷（`item.data(Qt.UserRole)`），错位就导出隔壁包 ⇒ 有专测；异常通道也必须清空列表 ⇒ 有专测；③ 应用配置档**必须先对照**（按钮初始 disabled），且调用固定带 `confirm=True`；④ 无改动项时不写系统；⑤ 非管理员路径不弹框也不执行。**反证 5 处**（U1 永远取第 0 行 / U2 异常不清列表 / U3 把读不到折成没有驱动 / U4 应用不要求先对照 / U5 应用不带 confirm），每处先 `ast.parse` 校验变异合法、跑完按字节还原核对 SHA；其中 U2、U4 **第一次没有变红**，暴露的是我的两条断言是空的，补断言后才 5/5 红。另：`tools/walk_pages.py --dead-ok` = `pages=14 built=14 failed=0 dead_button_pages=0`（导航页没增加、新按钮都接线）。**这一行没有验的部分（不得冒充）**：`QFileDialog` 的真实目录/文件选择、以及确认框在人手下的观感与措辞是否够醒脑——这些只能人点。交付版 GUI 逐键走查仍是**人手待办** 

**执行环境**（2026-10-02）：Windows 11 Pro 23H2 (build 22631) / NVIDIA GeForce RTX 4060 Laptop GPU，
驱动 32.0.15.9636 / 管理员上下文 / 产物 v1.2.66，onefile SHA `9998AFBE…`、onedir SHA `68F0227D…`
（完整值以 `SHA256SUMS.txt` 为准）。复跑命令：`"$PY" tests/verify_acceptance_readonly.py`。

⚠ **本表里 PASS 的行要分清两种强度**：绝大多数（§2/§3/§9/§10/§11A/§12A/§13/§14）验的是
**引擎级或离屏接线级判据**（可复跑、含降级分支与反证），不等于"有人在交付版 GUI 上逐键点过"。
§11A 例外——它的显示部分确实在交付版窗口里实机确认过
（2026-10-02 19:41 与 20:01 两次启动，状态行两行分别显示适配器与桥的结论）。
其余各行仍是**人手待办**，不要因为它们不在本表就当成已验收。

单元测试（须全绿）：`tests/run_all.py` —— 以实际输出为准（v1.2.60 后见 `STATUS.md`）。

---

## 验证口径三态（2026-11-19 归档）

用户已明确拍板：**不提供可快照回滚的隔离机，也不授权管理员窗口写系统**。据此把本清单里所有「非源码态可验」的项归入三态，避免「全绿 = 全验过」的误读：

| 态 | 含义 | 本仓对应项 |
|---|---|---|
| **已实证** | 本机只读/自有键/离屏判据可复跑，有命令证据 | HKCU 自有键写读回/ACL/自清（ISS-215 `live_check --run-probe`）；journal 跨进程 `os._exit` 残留可枚举/可重放（ISS-213）；§2/§3/§9/§10/§11A/§12A/§13/§14 的引擎级与离屏接线判据；2026-11-19 C3 声明完备性 17/17 + 4 条变异反证 |
| **用户本人验** | 需人眼/人手，AI 不代点 | §1 场景档×3（`confirm(danger=True)` 观感与写路径）、§5 退出回切、§6 长时独占帧率采样、§7 ISS-015 九类、§14 的 `QFileDialog` 与确认框观感、GUI 真窗口逐键、ISS-001 全量 `restore_all` 回切 |
| **本环境不可验** | 硬约束或本机事实封死，再排期也是假 PASS | 电源方案往返（「绝不动电源计划」+组策略锁定）；断电半写/磁盘满/文件锁（无法安全模拟）；多卡索引（本机单卡 4 DISPLAY 同卡）；AMD ADL B 段（无 AMD 机器）；Defender B 段（本机 Defender 被拆除）；HKLM 写读回（需管理员且非工具自有键）；代理/QoS/DRS/进程调度（8 个 LIVE 脚本不代跑）；ISS-177 路线①（本机 kernel32 三个 API 连读侧都缺）；GUI 真窗口自动化门禁（offscreen 证明不了真窗口） |

**C3 的最终状态（用户拍板后）**：17 处直连 `WriteTxn` 构造点已完成 F6 声明完备化（`d29d350`），但**按用户决定不执行实机切换**，长期停在「声明齐备但仍走直连」的安全中间态。这意味着 `core/framework/operation.py` 的「全有或全无＋读回＋失败逆序回滚」能力**尚未成为这 17 处写路径的实际行为**，`tests/test_f6_coverage.py` 验证的是声明层而非行为层。本条与三态表一起作为对外口径，不得宣称 C3 已收口。

**维护约定**：上表「本环境不可验」项为环境硬限制，不再重复排期；若用户日后提供隔离机/相应硬件，才重新开启对应项并更新本表。ISS-177 保持 open/blocked 不变。
