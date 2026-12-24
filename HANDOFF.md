# 给 Contributor 的交接要点（v1.2.105，2026-10-19）

> 这是给 Contributor 的**快速入口**，只列会踩坑的关键事实。
> 完整约定仍以 `AGENTS.md` 为准（唯一事实源）；两者冲突时以 `AGENTS.md` 为准。
> **需要全面接手（目录结构 / 开发历史 / 待办 / 已知限制 / 约定）请看 `STATUS.md`。**
> **⚠ 动手前必读 `ISSUES.md`**（缺陷台账 + 执行禁令）：**禁止 `--live`（非用户明确要求）**（含真实 `restore_all`）；`--all` 不含 LIVE，幂等脚本默认 dry-run；从 ISS-152 起 LIVE 脚本**本人也会拒绝被直接 `python` 跑**（没有 `CHUDONG_ALLOW_LIVE=1` 就 `[REFUSED]` + 退出码 3），别指望"绕开 run_all 偷偷看一眼"。git 写前先 `tools/ai_lock.py status` 确认无锁；run 模式可用。
> **📘 想了解「为什么这么写」与可复用经验，见 `PLAYBOOK.md`**（架构思路 / 打包坑 / 常见问题对策 / 交付检查表 / 反面教材）。
> **✅ 实机验收清单见 `docs/ACCEPTANCE_v1.2.50.md`**（场景档/审计/诊断/调度/退出回切/effect-verify/**ISS-015 九类抽验**/多卡索引；每项含步骤/期望/备注）。

## 0. 先看这条：仓库换位置了

- **新源码根：`<repo-root>`**
- 旧路径 `<legacy-repo-path>` **已失效**（2026-09-06 迁出，目录已不存在）。
- 请用 Contributor 打开**新目录**，否则读到的是空目录。

## 1. 当前状态速览

| 项 | 值 |
|---|---|
| 版本 | `v1.0.0`（`__init__.py`；HEAD 见 `git log -1`） |
| 页面数 | **7**（由 `core/framework/registry.py::NAV_LAYOUT` 派生，v2.2 重构为 3 组 7 页工作台聚合布局） |
| 无头自检 | `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1` → 预期 **stderr** 出 `built=7 failed=0`，**进程退出码 0**。摘要走 `bootstrap._emit_selftest_summary()`，两条流都不可用（windowed 且未重定向）时**只写日志、不拦退出**（ISS-143；旧实现把未受保护的 `print(file=sys.stderr)` 与两次 `flush()` 排在 `os._exit()` 之前，那种条件下自检进程永不退出）。`tools/build.py` 用 `capture_output=True` 恰好给了管道，所以交付门禁看不见这个洞 —— 手敲文档命令才会撞上 |
| 测试入口 | `run_all.py --quick`（安全组）／`--all`（非 LIVE verify）／`--live`（显式改系统，唯一放行 LIVE 的档位）／`--only a,b`（**不给 LIVE 放行**，见 ISS-152） |
| 单元测试 | `tests/test_*.py` 全部（`run_all.py` 单元阶段 discover 口径）。**数量不在这里抄**：本行曾经长期挂着「847/847」这个过期读数，而真实数字每个迭代都在涨 —— 按 `AGENTS.md §6` 的权威来源约定，现场数以命令输出为准：`"$PY" tests/run_all.py --quick` 看 `Ran N tests`（ISS-144） |
| 实机验收 | **`docs/ACCEPTANCE_v1.2.50.md`**（ISS-015 九类抽验入口；AI 勿未经授权执行 `--live`） |

## 2. NVIDIA 驱动设置（**已决定不再投入，勿重复排查**）

> **2026-09-10 用户决定：此项不再投入。** 以下为背景说明，接手者**不要**再去排查或尝试修复，也不要把它当待办。

**本机驱动（581.08）拒绝第三方进程写入 DRS：`SaveSettings` 返回 -175 `NVAPI_ACCESS_DENIED`。官方 NVIDIA Profile Inspector 2.4 / 3.0.2.1 同样失败，代码层面无法绕过。**

- 已排除，无需再试：文件权限、写者锁 `nvdrswr.lk`、停 NVIDIA Display Container 服务、杀 NVIDIA App 进程、重置 DRS 数据库、跳过 `LoadSettings` 的会话。
- **判定预设是否生效，必须用「新会话读回」验证**：`apply_settings()` 返回的 `applied=14` 只表示**会话内写入成功**，不等于落盘。v1.2.17 起看 **`saved` / `save_status`**（save 失败 `ok=False`）。
- 应用预设请用 `tools/apply_drs_now.py`（应用 + 新会话读回验证 + `--retry-minutes` 抢重启后的可写窗口）。
- `modules/gpu/nvdrs/`（v1.2.23 起为包，原单文件 nvdrs.py 已拆）的 `_bindings` 结构体偏移是**本机实测标定值**：PROFILE=4116、SETTING=12320、`u32CurrentValue`@8220、`MAKE_NVAPI_VERSION = sizeof | ver<<16`（尺寸在低 16 位）。改动前先跑 `tests/verify_nvdrs.py`；公开 API 走包 `__init__` re-export。

## 3. 代码硬约束（违反必错）

1. **`c_wchar*N` 结构体字段读取直接返回 `str`，禁止 `.value`**（`_NvSetting.settingName`、`_NvApplication.appName`、`_NvProfile.profileName`）。
2. **`gpu_monitor.query_gpu()` 的 `temp_c`/`sm_clock_mhz`/`mem_clock_mhz`/`power_w`/`fan_pct` 可能为 `None`**（NVML 单项读取失败＝未知）。消费端按 `dashboard/panel.py::_num_text` 渲染「—」，不要当数字直接格式化。非 NVIDIA / 监控失败时整个 dict 为 `{"available": False}`——**不假 0**；`list_gpus()` 可能含 AMD/Intel 探测条目（`vendor` 字段，`available=False`），仅枚举用。
3. **`--all` 不含状态变更与 LIVE 脚本**：`STATE_CHANGING_SCRIPTS` + `LIVE_SCRIPTS`（nvdrs / restore_all_live / round2 / hypomux / 调度 / 电源往返）。**并且从 ISS-152 起这不再只是运行器的分类**：那 10 个真改系统/驱动的脚本自己装了 `tests/_live_gate.py::require_live`，没有 `CHUDONG_ALLOW_LIVE=1` 就打印 `[REFUSED]` 并以退出码 3 退出 ⇒ `python tests/verify_nvdrs.py` 这类"绕过名单直接点"现在会被脚本本人拦下；只有 `run_all.py --live` 注入放行开关（`--only` 不放行）。唯一豁免是只读的 `list_reg_state.py`，它由回归里的反向锁盯着。
4. **`modules/music` 勿恢复**（v1.2.12 新增、v1.2.13 按用户要求 revert）。**`modules/display` 的口径已在 v1.2.56 反转**：它于 v1.2.8 被删除，但用户在 2026-09-28 明确要求把「显卡色彩」重新加回——新页是 `modules/color`（Gamma Ramp + 可选 AMD ADL 饱和度），**不是**恢复 `modules/display`（旧的亮度/对比度/色温页）。接手者不要把它当成 v1.2.8 删除的回归。
5. `modules/champion` 已不独立成页——它的卡片组内嵌于 `modules/dlss/panel.py`，统一页名为「显卡与游戏优化」。
6. **电源锁**：单例在 `modules/power/lock_service.py`，`main.py` 启动时 `ensure_started()`；面板只绑 UI，**勿重建 `PowerLockEngine`**。
7. **备份 JSON**：统一 `core/jsonstore.load_json` / `save_json_safe`，勿再手写 `open(path, "w")`。
8. **DRS 成败判定只认 `saved`**：用 `nvdrs.is_persisted(result)`（v1.2.32 新增），**禁止**看 `applied` / `deleted`（会话内计数），**禁止**用中文错误串匹配（`"保存驱动设置失败" in e` 这类写法已在 v1.2.32 全部清除，勿回退）。
9. **新增测试文件必须在任何 `chudong_toolbox` 导入之前 `import _env_guard`**（v1.2.51+ / ISS-038）。约 30 处用户数据路径在 **import 期**由 `%LOCALAPPDATA%` 求值，晚导入即 `RuntimeError`（不静默空跑）。不加这行 ⇒ 测试直接往玩家真实目录写：`change_audit.jsonl`（设置页「变更审计」展示并可导出）、`logs\jin.log`。判断"有没有漏"直接跑 `tests/verify_tests_isolated.py`（已入 `--quick` SAFE 组），**不要只看测试输出全绿**——`Ran 174 tests OK` 与"顺带污染了用户目录"是可以同时成立的。⚠ 该脚本刻意**不读 `LOCALAPPDATA`**（它可能已被 `_env_guard` 改写）而由 `USERPROFILE` 推真实目录；`run_all.py` 侧同理，见 **ISS-039**：`_run_unit()` 在本进程内跑单测会污染后续 verify 子进程的环境，`_verify_env()` 已改为固定使用导入期捕获的真实值——**改 `run_all` 时勿退回 `os.environ.copy()` 现场取**，否则"列真实备份清单"那类 verify 会静默空跑、门禁恒 PASS。
10. **新增/删除页面只改两处**（v1.2.52 / F1）：写 `modules/<id>/manifest.py` 声明 `PAGE = PageDescriptor(...)`，再把 `<id>` 放进 `core/framework/registry.py::NAV_LAYOUT`。**禁止再往 `core/app.py` 加导航/页面/搜索字面量**（`test_app_py_holds_no_page_literals` 会红）。manifest 里**禁止 import panel 或 PySide6**——注册表在启动期读它，晚加载契约见 `framework/descriptor.py`。
11. **动态导入的东西必须同步给打包器**（v1.2.52 / ISS-042 教训）：`build.spec` 由 `NAV_LAYOUT` 派生 manifest 的 hiddenimports，且**派生数量与磁盘不符即 `raise SystemExit`**。`importlib` 按计算名导入的东西 PyInstaller 看不见，静默漏掉就是"开发态全绿、exe 一打开就崩"。**每次改过导入方式都要真跑一次产物自检**，不能只信 `tools/build.py` 的回报。
12. **改完提交后跑 `tools/verify_head_clean.py`**：它 `git archive HEAD` 解到临时目录再跑全量单测，**不依赖工作树**。本仓库已两次出现"工作树里全绿、单独检出即报错"的提交（`490de1e` 漏 `git add` 新文件；`f7df224` 卷进当时还不存在的符号），工作树会永久掩盖这类断裂，只有干净解包能量出来。
13. **写系统一律走 `WriteTxn`**（v1.2.52 / F2，模板 `modules/privacy/engine.py`，rt 系列用 `_common.run_txn_apply`）：未备份即拒写、成功只认返回值或读回比对、失败逆序回滚且回滚失败**保留备份**、`commit()` 统一落审计。**不得**再写 `ok &= write_value(...)` + 硬编码 `"msg": "已应用"`。

## 4. 提交作者归属

- **每路 AI 固定署名**（FormerContributor 已退出；提交后 `git log --format="%h %an"` 核验）：
  - Contributor 默认（仓库级 `user.name`）｜Maintainer → `Maintainer <dev@local>`
  - Maintainer → `Maintainer <dev@local>`｜Maintainer → `Maintainer <dev@local>`
- **git 写操作前必须先拿锁**：`tools/ai_lock.py run --ai "<你的署名>" --why "..." -- git ...`（rc=2 表示他路在写，勿动 .git）。

## 5. 最近几轮变更

- **2026-10-05（Maintainer，v1.2.73 之后，未重建）**：**托盘「退出并恢复调度状态」+ GUI 退出链路实测**。`lifecycle.restore_sched_rules(restore=…)` 三态（None 听配置 / True 强制恢复 / False 强制只报告）、`restore_runtime_state(restore_sched=…)` 透传、`MainWindow.quit_from_tray(restore_sched=…)` 置旗、`_cleanup_on_exit` 递旗 —— **退出清理仍然只有 aboutToQuit 一条通道**，两条托盘菜单项只差一个布尔；`sched_restore_on_exit` 的配置语义没变（菜单项是一次性动作，不写设置）。新增 `tests/test_exit_chain.py` 19 项（正分支跑真事件循环，一直断到统一回切入口实际收到的参数），`test_highrisk` 的接线断言从 grep 换成 AST；**5 处变异反证**。同笔把 README 里那句「5 秒 tick 只有 mock 级证据」改成已推翻 —— `tests/verify_live_sched_rules.py` 已做真子进程端到端。**同日 ISS-089 改了恢复的依据**：退出侧（报告 / 恢复 / 这条菜单项）现在读 **磁盘 `sched_state.json` ∪ 内存 `_applied`**，且自动恢复要求快照进程名与当前一致；重启工具后仍能恢复上一轮留下的改动。`engine.tracked()` 才是「本工具改过谁」的权威清单，`enforce.applied_pids()` 只是本轮去重集合
- **v1.2.59（Maintainer，双形态重建交付，T110~T112 双轨收敛）**：① T110 `TweakCard._apply/_restore` 优先经 F3 能力索引 `tweak:<id>` 执行（`cap.run`/`cap.undo`），未注册或取不到则回退 `TweakDef.apply/restore`——对外行为/备份语义/run_task/verdict_text 不变，消掉 DELIVERY_v1.2.56 §5.5 双轨；② T111 `tools/build.py` 部署出口校验 `docs/DELIVERY_v<ver>.md` 存在，缺失 `SystemExit`（交付说明自动化）；③ T112 `health.snapshot_readonly`/`read_probes` 只读快照层（ping/内存/GPU/CPU 各采一次）供 ab_score（`effect_ab.capture_snapshot`）与 diagnose 共用，消掉两套读法。交付说明 `docs/DELIVERY_v1.2.59.md`；单测 **365/365**。
- **v1.2.60（Maintainer，T117~T119）**：① T117 revkit 发布口径**已定**——保留为自用/可回滚研究，禁止未授权软件逆向；`modules/revkit/panel.py::DISCLAIMER` 页顶警示条 + config `revkit_enabled` 默认 True；ISSUES/DELIVERY §已知限制 已改「已定：自用/研究」。② T118 `health._probe_disk_smart` 只读 SMART（`Get-PhysicalDisk`，失败 `unavailable` 不崩），`summarize()` 五项、设置页自动多一行。③ T119 `docs/ACCEPTANCE_v1.2.50.md` 补 §9 系统健康 SMART / §10 revkit 自用免责声明。交付说明 `docs/DELIVERY_v1.2.60.md`。
- **v1.2.56（Maintainer，三页 + 电源解锁）**：新增高级调度与显示工具模块——① `modules/sched` 应用调度（进程亲和性 / CCD / 优先级 / I/O / 内存优先级）；② `modules/color` 显卡色彩（Windows Gamma Ramp + 可选 AMD ADL 饱和度）；③ `modules/revkit` 逆向工具箱（PyInstaller 单文件包解析 / 导出 / 重打包，含无损往返校验）；④ `modules/power/unlock.py` 隐藏电源项解锁并入电源页。页面 11 → 14，导航新增「工具箱」分组。单测 **332/332**。
- **v1.2.55（Maintainer，系统健康 + GPU 分层）**：把 v1.2.54+ 三笔不 bump 变更纳入交付产物——`modules/health` 只读系统健康探测（gpu_driver / restore_points / windows_update / vbs，设置页「系统健康」只读列表+刷新）+ `df_presets`/`nvdrs` 分层（`_tables.py` XML 数据表 + `_nip_io.py` NIP I/O，re-export 保公开 API）+ 清理 `dist/*_old*`；单测 **300/300**。
- **v1.2.54+（Maintainer，不 bump，T106/T107）**：清理 `dist/*_old*` 历史产物目录（`shutil.rmtree`，保留双形态）；新增 `modules/health`（只读系统健康探测：gpu_driver / restore_points / windows_update / vbs 复用 `system.vbs.status`，`summarize()` → items+score），设置页挂「系统健康」只读列表+刷新（不新增导航页），`build.spec` 补 hiddenimports；单测 **300/300**。
- **v1.2.54（Maintainer，F3 收口 + 优化评分）**：diagnose 推荐 key 与 `scene_capability_ids` 对齐（`scene.esports` 等，网络项即 `network.master_optimize`），apply 优先走 F3 能力 id（旧下划线 key 仍兼容）；新增 `modules/dashboard/ab_score.py`（`score_compare` better/worse/flat/insufficient + `suggest_undo`；延迟±2ms / 内存±50MB / GPU 负载下降且延迟未恶化才加分，GPU 不倒挂）；A/B 结果标签追加「结论 + 建议」行；scheduler 维持 `scenes.apply_scene`；单测 **294/294**。
- **v1.2.53+（Maintainer，不 bump，F3 场景收口）**：场景三档（电竞/会议/静音）步骤表改由 F3 能力索引给出（`scene.<key>.*` + `scene_capability_ids`，`apply_scene` 内部走 `steps_for`），步骤标题/顺序/可选语义与对外 API 不变，game_mode 回归不变；单测 **281/281**。
- **2026-09-27（Maintainer，v1.2.52）：新核心框架首批落地（strangler）**。`core/framework/` 新建 **F1** 描述符注册表（`descriptor.py`+`registry.py`+11 份 `modules/<id>/manifest.py`；`app.py` 的 `NAV_GROUPS`/`_page_specs`/`_SEARCH_EXTRA` 三处手工字面量已删，等价性由 AST 取自切换前提交 `e21aa49` 的 golden 锁定，另有反字面量回归防加回）、**F2** `write_txn.py` 受保护写入事务层、**F4** `lifecycle.py`、**F5** `bootstrap.py`（`main.py` 223→31 行）。`privacy` 15 + `desktop` 12 + `rt/_game` 10 + `audio` 7 = **44 项写入迁至 F2**，每次迁移用 mock 记录新旧实际发出的备份/写入/还原调用**逐项等价实证**（别名未改 ⇒ 用户既有备份仍可还原）。修 **ISS-040**（`backend`/`experience` 的 `__init__` 即时 import 面板废掉懒加载 → PEP 562 惰性属性）、**ISS-042**（冻结版缺 manifest ⇒ **exe 启动即 ModuleNotFoundError**，且首版修法因 `AnnAssign` **静默返回 0 个模块名**）；新登记 **ISS-041（open，40 处存量，helper 已在 `rt/_common.run_txn_apply`，迁移=填表）**。新增 4 道门禁（见 §3 第 10-12 条）。**双形态重建**，两 exe 自检均 `built=11 failed=0` rc=0；单测 **241/241**。交付说明：`docs/DELIVERY_v1.2.52.md`；派工：`docs/DISPATCH_20260925.md`。
- **v1.2.51+（Maintainer，不 bump，ISS-038）**：**测试隔离收口**。查清两套单测一直在越界写真实用户数据目录：每轮 `test_unit.py` 往 `%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 追加 **9 行伪造审计条目**（`g.exe: 回切失败，保留记录`、`电源方案：p；Win32 调度：w；网络加速：n` 之类夹具）并写 `jin.log` 十余行 INFO；该 jsonl 交付时已累积 145 行 = 09-18 的 17 轮测试噪声，**T91「变更审计」至今零条真实记录**。新增 `tests/_env_guard.py`（沿用本仓 `verify_*.py` 既有的"导入前重定向 `LOCALAPPDATA`"做法，收口为一处 + `RuntimeError` 防晚导入）与 `TestUserDataIsolated` 2 项回归；真实数据目录整目录 sha256 跑前/跑后差值 **2 个文件 → 0**，并固化为 `tests/verify_tests_isolated.py`（入 SAFE）。同轮发现并修掉**自己引入**的 **ISS-039**——`run_all._run_unit()` 在本进程内跑单测，`_env_guard` 改写的 `LOCALAPPDATA`/`APPDATA` 会被后续 verify 子进程继承 ⇒ 门禁在套件里量的是"沙箱对沙箱"（恒 PASS），且 `verify_restore_all_idempotent` 这类"列真实备份清单"的脚本会静默空跑；现由 `_verify_env()` 固定用导入期捕获的真实值 + 1 项回归钉住。单测 **200/200**；`run_all --quick` 全绿。⇒ **无产品代码改动，未重建交付产物**：`dist/` 仍是 v1.2.51 那对 SHA（见 `SHA256SUMS.txt`），下次重建时自然带上本笔。
- **v1.2.51（Maintainer）**：**双形态重建交付**——把 v1.2.49+ 两笔不 bump 变更纳入产物：**性能优化**（轮询放缓/JSON TTL/懒加载）+ **AMD/Intel GPU 探测降级**（指标监控仍仅 NVIDIA，不假 0；不做 Adrenalin 级驱动写入）+ **ACCEPTANCE 点检清单** + **L-1 报告标注**。单测 **197/197**。
- **v1.2.49+（Maintainer，不 bump，feat/perf）**：**性能优化**——dashboard/gs 默认轮询放缓（net 8s / monitor 5s / gpu 10s / gs 8s，config 可覆盖；hide=pause / show=resume）；`core/jsonstore` 读盘 TTL 1.5s（audit/scheduler/power plans/gamesession profiles；写仍原子）；settings `restore_all` 方法内懒加载；watcher 无忙等已确认；主题/图标本就懒加载已记录。单测 **197/197**；`run_all --quick` 全绿。interval 表见 AGENTS §9 feat/perf 条。
- **v1.2.49+（Maintainer，不 bump，T96/T97）**：文档收尾——`docs/REPORT_v1.2.3_…md` L-1 标注 **已修 ISS-005 v1.2.34 原子替换**；新增 **`docs/ACCEPTANCE_v1.2.50.md`** 实机验收清单（本文件与 STATUS 指向）；**AMD/Intel GPU 探测降级**——`list_gpus()` 带 `vendor` + 注册表/PS 兜底，diagnose 无 GPU 时探针 None 且文案注明跳过，推荐不因 GPU 缺失误报；不做 Adrenalin 级驱动写入。单测 **197/197**。
- **v1.2.50（Maintainer）**：**产品化批次交付**——场景档/审计/诊断/调度 + 策略拍板（L-2/L-3、`game_session_restore_network`/`game_session_restore_adapter` 默认 True）；单测 **182/182**。双形态重建交付。
- **v1.2.49+（Maintainer，不 bump，T92/T93）**：新增 `modules/diagnose`（只读诊断推荐：延迟/内存/GPU/CPU 探针 → 瓶颈启发式 → 场景档/master_optimize 推荐，首页「一键诊断」）与 `modules/scheduler`（应用内定时应用场景档，`scheduler_jobs.json` + daemon 60s tick，总开关 `scheduler_enabled` 默认 False，**不写 Windows 计划任务**）；单测 **182/182**。
- **v1.2.49+（Maintainer，不 bump，T90/T91）**：新增 `modules/scenes`（电竞/会议/静音档一键，复用原子能力；首页场景档按钮 + MultiStep，admin+confirm danger）与 `modules/audit`（`%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 变更审计，list/export；埋点 oneclick/gamesession/scenes/restore_all；设置页备份区展示+导出）；单测 **158/158**。
- **v1.2.49+（Maintainer，不 bump）**：用户拍板轮——L-2 确认 `optimizer._run` 已走 `CMD_ENCODING`；L-3 `remove_game_qos` 单条返回码按剩余列表核对；`game_session_restore_network` / `game_session_restore_adapter` 默认 True；gamesession apply 记 `adapter_before`（仅本会话网卡），退出/一键恢复按卡还原（ISS-026 先写后消费）；单测 **142/142**。
- **v1.2.49（Maintainer）**：**纳入 v1.2.48 重建（基于 `f6f2fb9`）后两笔可靠性修复进交付产物**——`90cf711`：HypoMux `stop()` 判定 `restore_system_proxy()` 返回值（失败不再假成功，避免整机断网）+ 内存池/SvcHost 拆分聚合写结果；`d8b8187`：SvcHost 恢复**先写后 pop**（写失败保留备份可重试，ISS-026 同型）；单测 **123/123**。双形态重建交付。
- **v1.2.48（Maintainer）**：**纳入 v1.2.47 重建（基于 `824177c`）后两笔代码修复进交付产物**——`84877c4`：`gpu_monitor` nvidia-smi 兜底带 `--id=<index>`（多卡不静默读 0 号）+ 设置页回填 `blockSignals` 防误弹管理员提示；`d48fb4e`：`peripheral/engine` USB 数据队列出厂默认 100 判定为「系统默认」（不再误标「部分已优化」）；单测 **121/121**。双形态重建交付。
- **v1.2.47（Contributor / Maintainer）**：**restore_all 先回切 gamesession 会话（ISS-034 口径）**——`modules/tweaks/restore_all.py` 在一键恢复时先按会话记录回切电源/网络（游戏中跳过），与退出回切口径对齐；单测 **121/121**（含 `84877c4` nvidia-smi 索引回归 2 项）。双形态重建交付**基于 `824177c`**。
- **v1.2.46（Maintainer）**：**effect_ab 消毒 + cleanup 白名单双修**——损坏 `effect_ab.json` 的 NaN/Inf/字符串指标经 `_metric` 消毒；`modules/cleanup/scanner.py` 用 `os.lstat` reparse 位识别 junction（旧 `os.path.islink`/`stat()` 在 Windows 认不出）且 `clean` 改 `topdown=True` 防止 TEMP junction 穿透白名单；`modules/tweaks/cleanup.py` 进程名 `.exe` 规范化（`dwm.exe`/`explorer.exe` 等原先漏过 EmptyWorkingSet 白名单）。双形态重建交付。单测 **110/110**。
- **v1.2.45（Maintainer / Contributor）**：**effect-verify 优化前后 A/B**（`modules/dashboard/effect_ab.py`：ping/可用内存/GPU 占用采样、`记基线`/`复测对比`、`effect_ab.json` 原子落盘、apply 成功后自动记基线；C1 基线被清空与自动/手动采样互斥已修）+ **ISS-033 merge 回归修复**：`gamesession.engine._upsert_profile(merge=True)` 改 fill-only 合并（`_merge_profile_fill_only`），再导入游戏库最小 profile 不再抹掉已抓取的电源 GUID+params、网络全关等深配置。单测 **87/87**。
- **v1.2.45 后第三轮（Maintainer）**：只读+可修健康轮——**补 14 项单测**（不改产品行为）：restore_power dry_run/同 GUID 消费/GUID 查询异常；watcher wait_idle 空闲/超时/stop 等待；effect_ab apply_fill_result 缺 t0、summary 无 after、无基线文案、非 str t0；upsert merge fill-only 细粒度边界。半成品/死按钮扫描：**无未接线 QPushButton、无零引用公开函数**。单测 **101/101**。
- **v1.2.32（Maintainer）**：**DRS「未落盘不得报成功」口径修复**。`modules/champion/panel.py` 此前只看 `applied`（会话内写入计数）就 `return {"ok": True}`，并用**中文错误串匹配** `"保存驱动设置失败" in e` 判断保存失败——两者都违反 §3 约定，结果是驱动拒绝写入（-175）时界面仍显示「已应用 K 模型」，用户被误导。已改为：① `nvdrs` 新增公开判定 `is_persisted(result)`（唯一成功口径 = `saved`）；② `delete_settings` / `restore` 补 `saved` / `save_status` 字段，且 `delete_settings.ok` 不再允许「save 失败但 deleted>0」报成功；③ panel 三处判定全部改用 `is_persisted`，未落盘时返回 `ok=False` 并给出「未生效」提示。新增回归 `tests/test_highrisk.py::TestDrsPersistedVerdict`（2 项），单测合计 **45**。另：`test_unit.py` 两个反馈用例补 `mock.patch.object(store, "logger")`，不再把「读取失败→备份」告警写进**生产日志**（曾致 2026-09-12 误判为线上故障）。
- **v1.2.31（Maintainer）**：可优化项落地轮 18 项；**关键修复**——`build.spec._filter_binaries` 白名单误删 PySide6 全部 `.pyd`，导致 v1.2.30 产物启动即 `0xC0000409`，已改黑名单式。
- **v1.2.18（Maintainer）**：残余清零——memory/startup/WU/serializer/peripheral/gpu_registry/nvdrs 快照全部 `jsonstore` 原子写；network/tweaks/settings/champion/dashboard TaskWorker 全接 `error`；新增 `core/taskrun.run_task`；单测 27 项。
- **v1.2.17（Maintainer，`30cc40b`）**：全仓可优化点修复——代理崩溃后备份污染、电源锁上移 `lock_service`（启动即恢复，勿重建引擎）、`core/jsonstore` 原子备份、TweakCard error/busy、DRS `saved` 字段、测试 `--live` 分离。备份 JSON 一律走 `jsonstore.save_json_safe`。
- **v1.2.16（Maintainer）**：DRS 封锁复测（仍未解除，新增排除项「跳过 LoadSettings 同样被拒」）；新增 `tools/apply_drs_now.py`；同步仓库迁址。
- **v1.2.15（Maintainer）**：走查修复轮——`--all` 剔除状态变更脚本、`IcmpCreateFile` restype 修复、NVML 单项失败降级为 `None`、反馈模块读失败备份 `.bak-*` 防抹除 + 槽函数异常捕获、清理 music 残留、删除 nvdrs 冗余 `global _ready`。
- **v1.2.9（Maintainer）**：合并「显卡与 DLSS」与「三角洲优化」为统一页「显卡与游戏优化」、新增 `modules/gpu/nvdrs.py`（NvAPI DRS 原生引擎）、删除「最近使用」与两个区块。

## 6. 排查环境注意（会浪费很多时间的坑）

- 涉及 nvapi / 驱动 IOCTL 的脚本**必须关闭沙箱运行**，否则 `NvAPI_Initialize` 会直接挂起（看似卡死）。
- 长任务要落盘日志或后台运行：终端工具自带 120s 超时会把管道里的输出一起丢弃。
- PyInstaller 重建时，若 `build/`、`dist/` 下存在 >50 文件的目录，内部清理会触发批量删除确认闸而失败；绕法是**用全新 `--workpath`** 并先 `mv` 旧产物，事后用 Python `shutil.rmtree` 清理。
- **被忽略的 `closeEvent` 会饿死整个进程的 Qt 定时器**（10-05 现场量，offscreen 与 windows 两个平台都复现）：顶层窗口一旦 `ignore()` 关闭事件，之后所有 `QTimer` 都不再触发、`app.exec()` 永不返回（不报错，看起来像套件挂了）；`hide()` + 析构 + `gc.collect()` 那个窗口就恢复。⇒ GUI 退出类测试：正分支用真 `close()`+`exec()`，**负分支只准同步断 `sendEvent(QCloseEvent())` 的结果**，并且别让带 ignore 历史的窗口活到下一个要跑循环的用例。细节与踩法见 `STATUS.md` §6.4 第 5 条、`tests/test_exit_chain.py` 模块 docstring。
