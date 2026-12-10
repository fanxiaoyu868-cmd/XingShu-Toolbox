# AGENTS.md — 烬工具箱 协作手册（AI 协作唯一事实源）

> 本文件供 **多路 AI**（Maintainer / Maintainer / Contributor / Maintainer）协作阅读，是修改本项目的
> 唯一约定来源。各路在同一 git 仓库上协作（见「1. 协同工作流」）。
> `README.md` 已于 v1.2.10 重写并对齐，可作概览；架构与约束细节仍以本文件 + 代码为准。
>
> **⚠ Contributor 请先读仓库根的 `HANDOFF.md`**：含源码根迁址、DRS 现状与判定方法、代码硬约束。
> 完整历史见本文件「9. 交接记录」。
>
> **⚠ 缺陷台账见仓库根 `ISSUES.md`**（唯一权威）：动手前先读其顶部**执行禁令**——**禁止 `tests/run_all.py --live`（非用户明确要求）**（含真实 `restore_all`）；`--all` 不含 LIVE。`tools/ai_lock.py` run 模式可用（ISS-002/003 已修）；git 写前先 `status` 确认无锁再 `acquire`/`run`。
> **📘 方法论与教训见 `PLAYBOOK.md`**（可复用经验手册：架构思路 / 打包坑 / 常见问题对策 / 交付前检查表 / 反面教材）——新接手方建议先读它再读代码。
>
> **🌐 全机共享经验库：`<shared-notes>\LESSONS.md`**。本项目的坑已抽成 **S-JIN-001~016** 条
> （打标签 `SCOPED:烬工具箱`），另含多 agent 协作纪律、Windows 环境铁律、以及 82 个可复用 skill 索引。
> **动手前先 `grep -in "<关键词>" "<shared-notes>/LESSONS.md"`**——别重复踩已记录的坑、别重造已有轮子。
> 新踩的坑按该文件 §九 模板追加，**必须保留 `SCOPED:烬工具箱` 标签**（搬去别的工程会不成立）。

## 0. 项目身份
- 名称：**星枢工具箱**（原 烬工具箱 / Jin Toolbox），当前版本 **v2.2.0**（`chudong_toolbox/__init__.py` 的 `__version__` / `__app_name__`）。v1.2.8 移除显示色彩模块；v1.2.9 合并显卡页与三角洲页、新增 NvAPI DRS 原生驱动读写引擎；v1.2.10 修复 nvdrs 两处 `c_wchar*N` 字段 `.value` 误用、新增 onedir 交付形态（`JIN_ONEDIR=1`）与 `tests/run_all.py` 测试套件入口、重写 README；v1.2.11 GPU 监控改 NVML 直连（nvidia-smi 兜底）+ NetworkPanel 构建异步化；v1.2.12 新增音乐播放页并于 v1.2.13 按用户要求完整 revert（**勿恢复 modules/music**）；v1.2.13 UI 卡片化改版；v1.2.14 首页新增「网络延迟」监控瓦片 + 双主题精修；v1.2.15 代码走查修复轮；v1.2.16 迁址 + `tools/apply_drs_now.py`；v1.2.17~v1.2.27：导航 11 页、jsonstore/backup_store、run_task、tweaks/rt 与 nvdrs 分层、DLSS 扫描增强、全站体检修复。**v1.2.32（Maintainer）**：备份写失败阻断系统写入、崩溃残留代理退出还原、TweakCard 去重、电源页消除 GUI 线程子进程、Qt translations 裁剪、新增 `tests/test_highrisk.py`；详见 §9。**v1.2.32 补充（Maintainer）**：DRS 成败判定统一改 `nvdrs.is_persisted()`、反馈用例不污染生产日志。**v1.2.33~v1.2.36（Maintainer / Maintainer）**：ISSUES.md 缺陷台账 + 批次 A/B/C 修复（ai_lock、网络备份、DLSS 原子替换、admin+confirm 等）。**v1.2.37~v1.2.38（Maintainer）**：B 轮游戏优化——`modules/gamesession` 每游戏深度配置（电源 GUID+params / TCP 开关 / 网卡快照子集 / 备注）、首页进程自动应用与进游戏自动应用（配置 `game_session_auto`）、退出回切电源（`game_session_restore_exit`）、Reflex 只读检测（不写 DRS）。**v1.2.39**：ISS-001 收尾——幂等脚本默认 dry-run 入 SAFE。**v1.2.40**：T26——watcher 单例、深配置快照消费、step 合并、`STATUS_FNS`。**v1.2.41**：退出可选回切网络（默认关）。**v1.2.42**：ISS-022 退出/启动回切 gamesession 残留。**v1.2.43**：Maintainer 轮（ISS-026~037 修复、死代码、SHA256SUMS、锁频 UI）；单测合计 **78 项**（以实际输出为准）。**v1.2.45**：effect-verify 优化前后 A/B（`dashboard/effect_ab.py` 记基线/复测对比 + C1 基线保护 + 采样互斥）+ ISS-033 merge 回归修复（fill-only 合并，导入最小 profile 不再抹深配置）。**v1.2.46**：effect_ab 指标消毒（NaN/Inf/字符串）+ cleanup scanner junction 白名单穿透修复（`os.lstat` reparse + `topdown=True`）+ 工作集收缩进程名 `.exe` 规范化；单测 **110/110**。**v1.2.47**：restore_all 先回切 gamesession 会话（ISS-034 口径）；单测 **121/121**。**v1.2.48**：纳入 v1.2.47 重建后两笔代码修复进交付产物（`84877c4` nvidia-smi `--id` 索引 + 设置页 blockSignals；`d48fb4e` USB 队列出厂默认 100 判定）；单测 **121/121**。**v1.2.49**：可靠性——HypoMux stop/内存池/SvcHost 假成功修复（`90cf711`）+ SvcHost 恢复先写后 pop（`d8b8187`）；单测 **123/123**。**v1.2.49+（不 bump，用户拍板轮）**：L-2 确认 `optimizer._run` 已走 `CMD_ENCODING`；L-3 `remove_game_qos` 单条路径返回码按剩余列表核对；`game_session_restore_network` / 新增 `game_session_restore_adapter` 默认 True；gamesession apply 记 `adapter_before`（仅本会话网卡），退出/一键恢复按卡还原（ISS-026 先写后消费）；单测 **142/142**。**T90/T91（Maintainer，不 bump）**：新增 `modules/scenes`（电竞/会议/静音档一键，复用原子能力 + 首页场景档按钮）与 `modules/audit`（`change_audit.jsonl` 变更时间线 + 设置页备份区展示/导出）；单测 **158/158**。**T92/T93（Maintainer，不 bump）**：新增 `modules/diagnose` 诊断驱动推荐 + `modules/scheduler` 应用内场景调度；单测 **182/182**。**v1.2.50**：产品化批次——场景档/审计/诊断/调度 + 策略拍板（L-2/L-3、网络/网卡退出回切默认开）；单测 **182/182**。**v1.2.49+（不 bump，T96/T97）**：文档收尾（`docs/ACCEPTANCE_v1.2.50.md` 实机验收清单 + REPORT L-1/ISS-005 标注）+ AMD/Intel GPU **探测降级**（`list_gpus` vendor 字段；指标监控仍仅 NVIDIA；**不做 Adrenalin 级驱动写入**）；单测 **197/197**。**v1.2.51**：性能优化（轮询放缓/JSON TTL/懒加载）+ AMD/Intel 探测降级 + ACCEPTANCE 点检清单 + L-1 报告标注；单测 **197/197**。**v1.2.51+（不 bump，ISS-038，Maintainer）**：测试隔离收口——两套单测此前越界写真实 `%LOCALAPPDATA%\烬工具箱\`（`change_audit.jsonl` 每轮 +9 行伪造条目 + `jin.log`），新增 `tests/_env_guard.py` 于导入前重定向 + `TestUserDataIsolated` 回归；用户目录快照差值 2 文件 → 0；同轮修掉自身引入的 **ISS-039**（`run_all` 把单测沙箱 env 传给 verify 子进程 ⇒ 门禁恒 PASS + verify 静默空跑，`_verify_env()` 改用导入期捕获值 + 1 项回归）；快照检查固化为 `tests/verify_tests_isolated.py`（入 SAFE）；单测 **200/200**；无产品代码改动、未重建产物。**v1.2.56（Maintainer）**：新增三页 + 一项电源能力——`modules/sched`（应用调度：进程 CPU 亲和性 / AMD CCD 拓扑 / 优先级 / I/O 优先级 / 内存优先级，走 F2 `WriteTxn` 带回读校验与回滚）、`modules/color`（显卡色彩：Windows Gamma Ramp 全平台可用 + 可选 AMD ADL 饱和度）、`modules/revkit`（逆向工具箱：PyInstaller 单文件包解析 / 导出 / 重打包），并把「隐藏电源项解锁」并入电源页（`modules/power/unlock.py`，写 `PowerSettings` 的 `Attributes` 位）；页面 11 → **14**，导航新增「工具箱」分组；单测 **332/332**。**v1.2.59（Maintainer）**：F3/TweakDef 双轨收敛（T110 tweak 卡优先 	weak:<id> 能力、回退 TweakDef）+ 交付门禁（T111 uild.py 校验 DELIVERY_v<ver>.md）+ 只读快照层（T112 health.read_probes 供 ab_score/diagnose 共用）；单测 **365/365**。**v1.2.60（Maintainer）**：T117 revkit 发布口径已定（自用/可回滚研究，禁止未授权逆向，页顶 Disclaimer）+ T118 health `disk_smart` 只读 SMART + T119 ACCEPTANCE 两条点检；详见 §9。。**v1.2.78（Maintainer）**：**四笔产品代码进包**（源码提交 `90d2811`/`7c2cd1f`/`0e967df`）：① 配置没能写进磁盘时不再弹「设置已保存」（ISS-105，差距报告 C4 —— `set_config` 原来返回 `None`，12 个调用点的返回值全部丢弃）；② **v1.2.77 的首页网络瓦片其实读不出数** —— 上一笔加的字形探测用了 PySide6 6.11 里不存在的 `QChar`/`inFontQChar`，`ImportError` 又发生在 `set_value()` 之前、被后台回调吞掉，915 项单测全绿是因为那条分支没人跑过（ISS-106）；③ `game_optimize_on_boot` 这个**只写不读的死开关**接上消费方（ISS-107，报告 A4）；④ junction 防护从 4 份私有实现收成 `core/fsutil.py` 一份 —— `psocleaner` 那份用 `Path.stat()` 读 reparse 位、本机真 junction 实测**恒返回 False**，而 `graphics.shader_clear` 一道防护都没有（ISS-108，报告 B6）。单测 **915 → 934**；新增三条机制型判据（PySide6 符号存在性 319 处 / 设置页写入键必须有面板外消费点 / 安全原语只许一份）。**同时推翻上一笔写进交付说明的一句因果**（「本机字体没有块字形」是离屏替身，真字体下画出来是正常阶梯），见 `docs/DELIVERY_v1.2.78.md` §2。反证 17 变异 17 抓。详见 `docs/DELIVERY_v1.2.78.md`。。**v1.2.79（Maintainer）**：**三笔进包**（`e913bae` / `21f1fd6` / `9a021fd`）：① 转接清单 T1 收尾 —— 设置页最后两块规则抽进 `modules/settings/usecases/` 的 `audit_view` / `general_view`（都不 import PySide6，干净子进程 + AST 双重判据），并**逐条声明两处不是纯抽取的行为变化**（GPU 列表为空时不再往配置写 `None`；「进游戏自动应用」勾选瞬间的提示改 warn）；② ISS-129 —— 审计卡片不再把「读不到审计文件」说成「没有记录」，异常路径改出「（读不到变更审计：<原因>）」（首行 + 截 120 字）且仍然不外抛；③ ISS-130 —— `verify_tests_isolated` 的红行原来只打 unittest 末行，已知 flaky 一发作就成了 `[FAIL] xxx 通过 — OK`，现在同时打 `rc=`。单测 **1198 → 1200**。**本笔同时终结「`v1.2.78` 指向两份字节」**：10-08 19:38（`1e30fb6a…`，自 `cb30dbe`）与 10-09 14:58（`c00a37b5…`，自 `22567d9`，指纹留在工作树未入库）两次的文件版本资源都写 1.2.78 —— ISS-071 那条铁律第三次撞上，见 `docs/DELIVERY_v1.2.79.md` §3。详见 `docs/DELIVERY_v1.2.79.md`。**v1.2.80（Maintainer）**：**把界面修复装进产物** —— ① ISS-136 侧栏分组重排（旧布局三个组都叫「…优化」、组名与页名「系统优化」逐字相同、设置/反馈挂在空标题组）；② ISS-138 侧栏一屏可见（导航内容 1162→809px、补 `backend`/`experience` 两个图标、修掉被 QSS 内边距裁成空白的收藏按钮）；③ 判据补层：`verify_ui_geometry` 以前不扫侧栏、`_have_px` 用手填常量而非问样式本人，现在都改了。单测 **1200 → 1201**，台账 138 项 / open 2。详见 `docs/DELIVERY_v1.2.80.md`。**v1.2.81（Maintainer）**：**设置页折成 4 个标签页 + 几何门禁补上标签页盲区** —— ISS-137 第一刀把设置页 11 个分组按意图分到 4 页（不删一块、不改行为，最长一条 3762px→1231px）；ISS-139 查出 `verify_ui_geometry` 的 `scan()` 跳过隐藏控件、而非当前标签页整页隐藏 ⇒ **标签页内容从来没被量过**，新增 `scan_with_tabs` 逐页切过去扫，覆盖面 1193→1524 个控件。台账 139 项 / open 2。详见 `docs/DELIVERY_v1.2.81.md`。**v1.2.82（Maintainer）**：**真跑产物抓出文案外泄并修掉（ISS-140）** —— 系统健康把 `{'value': }` 这种 CIM 包装残片和 `unavailable` 机器码直接端给用户，而当时全套判据全绿。引擎侧抽 `_hotfix_text()`、渲染侧加 `_value_text()`，并新增「任何一行不许出现内部词」的全称判据（写完当场又抓到渲染层自己也在漏 repr）。台账 140 项 / open 2。详见 `docs/DELIVERY_v1.2.82.md`。

- 起源：最初从基础 Windows 系统工具需求架构重构而来，持续迭代增强可回滚事务与自动化验证能力。
- 定位：轻量、多功能的**超频与游戏系统优化工具箱**（PySide6/Qt6 + Python 3.13，单文件 exe 发布）。
- 源码根：本 `AGENTS.md` 所在目录 `chudong_toolbox/`。
- 交付物：`chudong_toolbox/dist/星枢工具箱/星枢工具箱.exe`（目录版）与 `chudong_toolbox/dist/星枢工具箱.exe`（单文件）。

## 1. 协同工作流（消除隔阂的核心）
- **本目录是 git 仓库**。任何 AI 修改前先 `git status` / `git pull`（若有远程），修改后提交并写清晰 commit message；**勿同时改同一文件**，用 git diff/commit 协调，避免互相覆盖。
- **提交作者归属（区分协作线）**：仓库级 `user.name` 已设为 `Contributor <dev@local>`；Contributor 默认提交即记为 Contributor。**Maintainer 提交必须用显式 `--author` 覆盖**：`git commit --author="Maintainer <dev@local>" -m "..."`，否则会被记为 Contributor。协作线作者名约定：`Maintainer <dev@local>`（国内版桌面端）、`Maintainer <dev@local>`（海外版桌面端）、`Maintainer <dev@local>`、`Maintainer <qoder@local>`（Maintainer 会话，2026-09-24 起首次参与协作）。提交后可用 `git log --format="%h %an"` 核验归属。**FormerContributor 已于 2026-09-13 退出协作**：不再参与提交，署名表中已移除；§9 中其历史交接条目保留（协作史事实，勿删）。
- **git 写操作前先拿锁（v1.2.36 新增，把纪律变成机制）**：本仓库是**多 AI 共享**的，曾因两路 AI 并行在 `.git` 上做写操作导致 **HEAD unborn / 批量删文件（发生 2 次）**。因此执行 `git add/commit/rm/reset/rebase/checkout -f` 等**写**操作前，先走 `tools/ai_lock.py`（只读操作 `status/log/diff/show` 不需要）：
  ```bash
  PY="python"
  "$PY" tools/ai_lock.py status                       # rc=2 表示别人在写，此时不要动 .git
  # 推荐：run 模式（整条命令期间由存活进程持锁，异常/被杀也能立即被识别为过期）
  "$PY" tools/ai_lock.py run --ai "Maintainer" --why "提交 v1.2.36" -- \
        git commit --author="Maintainer <dev@local>" -m "..."
  # 或手动模式（acquire 后必须 release；只按 TTL 判定，默认 15 分钟）
  "$PY" tools/ai_lock.py acquire --ai "Maintainer" --why "…" && <git 写操作> && \
  "$PY" tools/ai_lock.py release --ai "Maintainer"
  ```
  锁文件在 `.git/ai-lock`（不会进版本控制）。两种模式的过期判定**不同**：`run` 看持有进程是否存活（进程死＝立即可接管），`manual` 只看 TTL——因为 `acquire` 进程本来就会立刻退出，若按 pid 判定锁会瞬间失效、等于没锁。
- 修改前必读：① 本 AGENTS.md；② `.local-notes/` 下最近日期的日志（记录已完成工作，避免重复劳动）；③ 相关源码。
- 各路 AI 各自在独立会话中工作，但通过**同一个 git 仓库** + **本手册**保持事实一致，从根上消除「理解不一致 + 互相覆盖」。
- Contributor 接入：用 Contributor 打开 `chudong_toolbox` 目录即可自动读取本文件；按本手册的构建/自检命令运行。

## 2. 架构与模块边界
- `core/`：应用壳（`app.py` 主窗口/导航/懒加载）、主题、管理员(UAC)、配置、图标、日志、后台 worker、`restore_point.py`（系统还原点封装）。
- `modules/<name>/panel.py`：各功能面板（`class XxxPanel(QWidget)`）。当前 **7 个页面**（由 `core/framework/registry.py::NAV_LAYOUT` 派生，分属 3 大分组：总览 / 硬件加速 / 系统维护；所有子能力按工作台/子页签聚合直达）。
- `tray/`：系统托盘集成。
- 导航分组（2026-11-27 v2.0 布局重塑）：**总览 / 性能与硬件 / 网络与外设 / 系统调优 / 维护与设置**。单一事实源是 `core/framework/registry.py::NAV_LAYOUT`（组名+组内页 id），每页的身份（标题/副标题/图标/模块类名）在 `modules/<id>/manifest.py`；`NAV_GROUPS`、`_page_specs`、搜索别名都由这两份声明**派生**，不要在任何消费点再写字面量。改分组只许动"怎么分组、什么顺序"，顺手改掉页身份会被 `tests/test_framework.py` 的**身份守恒**用例抓住；布局本身由 `layout_violations()` 一份判据函数守着七类违规（组标题非空 / 不重复 / **不得与任何页标题逐字相同** / 首页组在第一 / 每组上限 4 项 / 除「总览」外不许单页组 / **话题簇必须同组且中间不插页**），两版历史布局（`LEGACY_NAV_GROUPS_20261004`、`LAYOUT_20261009`）作为阳性对照接进同一个函数——旧四条全违反过，新三条被上一版违反过（当时的"全绿"只说明旧四条够了）。折叠状态按**组名**持久化在配置 `nav_collapsed`，改名等于把该组重新展开。

**T90~T93 / v1.2.50 产品化批次**：`modules/scenes` 场景化一键档 + `modules/audit` 变更审计时间线 + `modules/diagnose` 只读诊断推荐（首页场景档旁「一键诊断」）+ `modules/scheduler` 应用内定时应用场景档（设置页调度区，`scheduler_enabled` 默认 False，**不写 Windows 计划任务**）。

**T96/T97（已随 v1.2.51 交付）**：实机验收清单 `docs/ACCEPTANCE_v1.2.50.md`（ISS-015 九类抽验入口）；**AMD/Intel GPU 兼容边界**——`gpu_monitor.list_gpus()` 可枚举非 NVIDIA 适配器（注册表/PowerShell 兜底，条目含 `vendor: nvidia|amd|intel|unknown`），`query_gpu` 指标**仍仅 NVIDIA**，失败 `available=False` 不假 0；diagnose GPU 探针不可用时 `value=None` + 文案「非 NVIDIA 或未识别，GPU 探针跳过」。**AMD/Intel 仅探测降级，不做 Adrenalin 级驱动写入**。

**新增一个工具页面**：
1. 建 `modules/<name>/panel.py`，实现 `class XxxPanel(QWidget)`；
2. 在 `core/app.py` 的 `_page_specs` 末尾追加 `("..modules.<name>.panel", "XxxPanel")`；
3. 在 `NAV_GROUPS` 对应分组追加 `(标题, 副标题, 图标名)`（图标需在 `core/icons` 或 `assets/` 中存在）；
4. 若新增内部模块需被打包，确认 `build.spec` 能覆盖（被 panel 静态导入通常自动收集）。

## 3. 已实现功能清单（勿重复实现）
| 页面/模块 | 关键能力 |
|---|---|
| 首页总览 `dashboard` | 硬件 / OS / 环境摘要 + **v1.2.14 网络延迟瓦片**（`modules/dashboard/net_latency.py`：IcmpSendEcho 直连默认 223.5.5.5，5 秒轮询仅可见时，`ping.exe` 兜底；质量分级 ≤30 优 / ≤80 良）+ **v1.2.11 GPU 实时监控**（`modules/gpu/gpu_monitor.py`：默认 **nvml.dll 直连**（亚毫秒级），不可用自动回退 nvidia-smi；温度/频率/显存/功耗，仅可见时后台轮询）+ **系统信息导出报告**（txt，含网络适配器）+ **游戏模式一键编排**（`modules/oneclick.py`：高性能电源 + 前台优先调度 + 网络一键加速，逐项隔离） |
| 导航效率 | **全局搜索**（导航顶部搜索框，关键词→页面跳转）+ **收藏**（星标收藏当前页，持久化到配置；v1.2.9 移除「最近使用」区，`core/config.py` 的 `get_recents/set_recents` 已废弃） |
| 显卡与游戏优化 `dlss` | **v1.2.9 统一入口**（原「显卡与 DLSS」+「三角洲优化」两页合并，champion 卡片组内嵌于 `modules/dlss/panel.py`）+ **游戏 DLSS 管理**（参考 dlss-swapper：扫描 Steam/Epic/GOG/Battle.net 游戏库、替换为指定版本 DLL、`.jinbak` 备份与一键还原）+ **NVIDIA 驱动预设 nProfile**（`modules/gpu/nprofile` 扫描；内置 `modules/gpu/df_presets.BUILTIN_NIP` 含 Dun极意 全局 Base Profile；**v1.2.9 原生应用引擎** `modules/gpu/nvdrs.py`：NvAPI DRS 直接读写驱动数据库，**无需安装/运行 Profile Inspector**，写前自动快照、支持精确还原）+ **三角洲优化卡片组**：PSO 清理（自动识别多路径）+ 着色器缓存 + **显卡型号伪装**（`modules/gpu/gpu_registry.py`：快照备份 + 名称校验 + `core/ui.confirm` 二次确认，应用/还原双向）+ **三角洲 K 模型**（v1.2.9 起走原生引擎应用/还原，NIP 仅兜底）。已移除：全局 DLSS 版本覆盖（含指示器）、恢复设置区块、显卡伪装旧入口、nvcp、开源模型库 |
| 系统优化 `tweaks` | 注册表优化（三色风险徽标：低绿/中黄/高红）；内存优化（档位预设 + **附加内存优化**：内核分页/非分页池上限、SvcHost 拆分阈值，参考 ZyperWinOptimize，均备份可恢复）+ **v1.1.8 运行时内存与缓存清理**（`modules/tweaks/cleanup.py`：EmptyWorkingSet 工作集收缩 + 临时/D3D/缩略图/网络/崩溃转储/浏览器缓存删除，普通/深度两档，可设阈值自动清理，clean-room 移植 MoBai Memory 概念）；Win32 调度；系统服务（嵌入 `modules.services`）；**v1.2.0 系统安全**（`modules/system`：VBS 关闭/恢复 + Windows 更新长期暂停/恢复，均严格 `is_admin()`+二次确认+写前备份+审计，尊重组策略/UEFI 锁，clean-room 重写 MoBai System / WindowsUpdateManager(MIT) 概念）；**v1.2.1 启动项管理**（`modules/tweaks/startup.py`：注册表 Run + 启动文件夹，禁用记录本地可逆，HKLM 需管理员）；**应用与防护**(Appx 清理 / Defender 临时暂停 / Edge 强制卸载，Windows 激活入口已移除)；快速入口=设备管理器 + DirectX 诊断 |
| 电源方案 `power` | **4 套参数化方案（`profiles.PROFILES`）+ 8 套精选 .pow（`profiles.POW_PLANS`，按 AMD/Intel × 台式/笔记本四类标签着色分组 + 通用）**+ 本地全部 .pow 可一键导入（`activate_pow` 按 `烬-` 前缀复用防重复）+ 智能匹配 + 自定义编辑（卡片间距/内边距加大、双列等宽、「我的模式」按钮分行）+ **v1.1.8 电源计划防漂移锁**（`modules/power/lock.py`：powrprof.dll 快照全部 AC/DC（排除屏幕亮度）→ 后台周期重应用 + 活动计划切回，配置持久化到 `%LOCALAPPDATA%\烬工具箱\power_lock.json`，clean-room 移植 MoBai PowerPolicyNative 概念）+ **v1.2.56 隐藏电源项解锁**（`modules/power/unlock.py`：枚举 `HKLM\SYSTEM\...\Power\PowerSettings` 写 `Attributes` 位，提供「清隐藏位」与「强制全部可见」两档；逐项备份原值——含「原本没有该值」的**删除语义**；写入走 F2 `WriteTxn` 带回读校验，还原失败时保留备份可重试） |
| 系统清理 `cleanup` | 白名单目录清理 + WinSxS 组件商店(DISM) + DNS 刷新 + 回收站 |
| 网络加速 `network` | **一键网络加速（游戏档）** + DNS / TCP 低延迟 / TCP Fast Open / AFD / NDIS / Netsh 全局游戏档 / TcpTimedWaitDelay / Tcpip 窗口 / 适配器 / Hosts / QoS DSCP / 诊断 / 端口监听(只读) / HypoMux。已精简：移除「一键套用社区开源低延迟」冗余项（`champion/lowlatency.py` 已删除，与 TCP 栈优化重叠） |
| 应用调度 `sched` | **v1.2.56 新增**（独立实现的进程调度模块）：进程列表（Toolhelp 快照，无第三方依赖）+ **CPU 亲和性**（单处理器组走 `NtSetInformationProcess`/`SetProcessAffinityMask`，跨组自动改走 CPU Sets——掩码在 >64 逻辑核时会溢出）+ **AMD CCD 拓扑**（`GetLogicalProcessorInformationEx` 按 L3 实例分组，**非 AMD 一律返回空**，Intel 的多 L3 不是 CCD）+ **进程优先级**（`SetPriorityClass`）+ **I/O 优先级**（`NtSetInformationProcess` ProcessIoPriority）+ **内存优先级**（`SetProcessInformation` ProcessMemoryPriority，**刻意不含 VERY_LOW(0)**——本机实测返回 `ERROR_INVALID_PARAMETER(87)`）。写前原值落盘 `sched_state.json` 支持「恢复原始设置」，多步写入走 F2 `WriteTxn`（读回校验 + 失败逆序回滚 + 审计） |
| 显卡色彩 `color` | **v1.2.56 新增**：**Windows Gamma Ramp**（`gdi32.SetDeviceGammaRamp`，亮度/对比度/伽马/色彩浓度全部折算进 256×3 查找表，任何显卡都生效）+ **可选 AMD ADL 饱和度**（需要原生桥 `amd_color_bridge.dll`；**本仓库不内置该二进制**，路径由配置项 `color_bridge_dll` 或 `%LOCALAPPDATA%\烬工具箱\` 指定，桥缺失时如实显示不可用、不静默降级冒充成功）。写入前自动快照原始曲线，**没有快照时拒绝写入**（不用默认值硬写——`SetDeviceGammaRamp` 传全 0 会让屏幕全黑）。本页**不加 `is_admin()` 闸**：Gamma Ramp 是用户态显示 API，加闸只会挡住普通用户而不提高安全性 |
| 逆向工具箱 `revkit` | **v1.2.56 新增**：PyInstaller **单文件包包结构解析**——解析尾部 cookie + CArchive TOC（6.x 的 5 字段 / 16 字节对齐格式，与老 pyinstxtractor 写法不同）+ 展开 PYZ 模块清单（只读）→ 导出脚本（自动补 16 字节 pyc 头，可直接交给反编译器）与任意资源 → 替换条目后**重打包成新文件**（**永不原地覆盖输入**，写完回读校验条目数/顺序/名称）。反编译是**可选**能力（本机装了 `pycdecompile` 才启用，缺失时如实提示而不是假装能反编译）。**正确性判据**：无替换往返产物的 SHA256 必须与原文件逐字节一致——`tests/test_v1256_modules.py` 用**自制归档夹具**（独立按格式构造，不是用被测代码生成）钉住这一点 |
| 音频优化 `audio` | **v1.2.2 音频优化**（`modules/audio`：游戏多媒体任务 GPU/CPU 优先级 + 音频示例率/缓冲区 + 用户避让，注册表级、备份可恢复，参考 YuqiEngine 功能矩阵「音频优化」） |
| 外设调优 `peripheral` | **v1.2.2 外设调优**（`modules/peripheral`：鼠标精度/键盘响应/指针轨迹/触控反馈/USB 数据队列/原始输入缓冲 + 粘滞键·筛选键·切换键热键禁用（SPI API，快照可恢复）。**排除**设备管理器级禁用（System Timer/UMBus/HPET）与 USB 选择性挂起（电源策略）） |
| 桌面体验 `desktop` | **v1.2.2 桌面体验**（`modules/desktop`：显示隐藏文件/扩展名/缩略图延迟/启动声音/Edge 游戏助手/系统提示/建议应用/剪贴板/专注助手/时间线/任务栏结束任务，全部注册表级备份可恢复，参考 YuqiEngine「桌面体验」） |
| 隐私保护 `privacy` | **v1.2.2 隐私保护**（`modules/privacy`：广告 ID/遥测/Cortana/CapabilityAccessManager 14 项权限拒授等，备份可恢复，参考 YuqiEngine「隐私保护」） |
| 计划任务 `tasks` | **v1.2.2 计划任务**（`modules/tasks`：16 项 Windows 后台计划任务批量禁用/恢复，PowerShell Disable/Enable-ScheduledTask，原状态持久化备份，批量查询 TTL 缓存，需管理员，参考 YuqiEngine「任务调度」） |
| 设置 `settings` | 配置导入导出 / 一键恢复 / 系统还原点 + **v1.2.0 程序完整性自校验（SHA-256）**（v1.1.1 移除「关于」区块与「启动项备份导入导出」，常规区按「启动与运行 / 开机自动优化」分组）+ **v1.2.4 外观主题增强**（强调色自定义 + 定时切换） |
| 反馈与报告 `feedback` | **v1.2.5 新增**：同一页面集成「记录错误报告」（录入并保存错误 / 异常 / 错位详情，含可选截图路径，持久化到 `%LOCALAPPDATA%\烬工具箱\feedback_reports.json`）+ 「导出反馈」（将已记录报告 / 仅选中项连同可选自由反馈文字，导出为 JSON / Markdown / 纯文本文件以便提交或分享）+ **分享入口**（「复制到剪贴板」按所选格式/范围复制；「生成提交模板」输出含环境信息的 Markdown 提交模板并复制到剪贴板）；列表支持删除单条 / 清空全部（均 `core.ui.confirm(danger=True)` 二次确认） |
| 主题 `core/theme.py` | **v1.2.4**：新增 `MODE_SCHEDULE` 定时切换模式（`ThemeScheduler` + `QTimer` 按时间窗切明暗，可跨午夜）+ 强调色 `get_accent`/`set_accent`（`#RGB`/`#RRGGBB` 校验，apply 时替换 `#4a6cff` 占位符注入 QSS）；`resolve(mode, *, now)` 的 `now` 为 keyword-only 注入参数。**v1.2.13 UI 卡片化**：`QGroupBox` 升级为实底卡片（dark `#23252d` / light `#ffffff`，标题加字距）、`QGroupBox#SubGroup` 透明去框（嵌套不叠卡）、`#MonitorTile QLabel#Title` 24px 放大监控数值、`QListWidget::item:hover` 补悬停态——改版只动 QSS，15 页零代码改动，新增页无需自带卡片样式。**v1.2.14 简约大气精修**：深色背景层次加深（bg `#181920` / 卡片 `#1f2127`）、边框整体减淡（`#272a33`/`#30333d`、light `#e6e8f0`/`#dee0e9`）、**主按钮/危险按钮/ToolBadge/进度条/导航选中全部去渐变改扁平色**；`#MonitorTile[accent="net"]` 青色新增 |
| 公共组件 `core/ui.py` | **v1.2.4 新增**：`confirm(parent,title,msg,*,danger,confirm_text,cancel_text)` 统一二次确认（`danger=True` 用警告图标并默认「取消」）、`risk_object_name(risk)` 风险徽标对象名映射。**v1.2.4 已渐进迁移 13 处 `QMessageBox.question` 确认框**（system/tweaks/network/power/settings/app 6 文件，`3a5d66c`）；新代码一律用 `confirm`，勿再写 `QMessageBox.question`。单向提示（错误/信息）仍用 `QMessageBox.warning/information`，不属 confirm 场景 |

参考来源（已吸收的核心思路）：ZyperWinOptimize、ALit-NetworkOptimizer、dlss-swapper、tubatools、YuqiEngine（**v1.2.2 已吸收其功能矩阵基础功能**：音频优化/外设调优/桌面体验/隐私保护/任务调度；**仍排除**其网络优化、电源优化与设备管理器级/说明不明确的高级项目）、MoBaiTool（GPL-3.0，仅 clean-room 借鉴 PowerPolicy / Memory / System(VBS) 概念，**不得复制其源码**）、MoBai WindowsUpdateManager（MIT，clean-room 重写其 11 项白名单事务逻辑）。

## 4. 安全与合规禁区（铁律）
- 所有系统级写操作（注册表、电源、TCP、Appx / Edge 卸载等）必须：`is_admin()` 校验 + 用户二次确认（`core/ui.py::confirm`，勿再写 `QMessageBox.question`）+ 提供**可恢复**路径（备份/恢复按钮）。
- 系统清理**仅**扫描白名单目录，绝不删系统关键文件、不在用文件、不递归删除用户目录。

## 4.5 关键机制约定（防回归，v1.2.3 系统检查后新增）
> 以下为已修复的高危 bug 对应的**设计约定**，改动相关代码时必须保持，勿回退成原实现：
- **系统代理备份/恢复（`modules/network/hypomux.py`）**：`set_system_proxy` 写注册表前必须在锁内备份原值（内存 + `%LOCALAPPDATA%/烬工具箱/hypomux_proxy_backup.json` 双保险）；`restore_system_proxy` 必须**按原值逐一还原**（不能只置 0 / 删 ProxyServer），还原后清内存+落盘。曾因直接覆盖导致用户代理配置被永久破坏。
- **日志初始化顺序（`core/log.py`）**：`get_logger()` 中 `_logger` 全局占位**必须先于** `from .config import get_config` 执行（config.py 模块级会递归调用 `get_logger`），否则 handler 重复创建、每条日志写两份。勿调整该顺序。
- **`Process32FirstW` 名称的 `strip_exe()` 归一化**与**锁定频率判定（`modules/gpu/nvidia.py`）**：pstate 状态需解析 nvidia-smi CLOCK 输出 Max/Min Clocks 段 Graphics 值，`max_g == min_g` 才为已锁定；旧 `"Idle" in line` 分支恒真已废弃。**部分笔记本驱动只输出 Max Clocks 段**（min_g 缺失），须先经 `has_nvidia_gpu()` 区分「无 GPU」与「无法判定」，再以 `--query-gpu=clocks.max.gr,clocks.applications.gr` 数值字段兜底（当前应用频率 ≥ 0.98×最大 → 已锁定），**严禁在存在 GPU 时返回「未检测到」**。
- **外部命令输出解码编码（`core/subproc.py` 的 `CMD_ENCODING`/`CMD_ERRORS`）**：原生命令（powercfg / ping / sc / bcdedit / dism / netsh / nvidia-smi 等）与未显式设置 `[Console]::OutputEncoding` 的 PowerShell 输出编码**不固定**——默认 GBK(CP936)，但父进程处于 UTF-8 代码页或系统开启「使用 Unicode UTF-8 提供全球语言支持」时为 UTF-8。因此 subprocess 调用必须用 `encoding=CMD_ENCODING, errors=CMD_ERRORS`，其中 `CMD_ENCODING = "native"` 是**注册在 core/subproc.py 的自适应编解码器（UTF-8 优先、整段失败回退 mbcs）**；**禁止**写死 `encoding="utf-8"/"mbcs"`（固定任一编码都会在另一种环境下把中文解成乱码，导致 powercfg 方案列表恒空、ping RTT 恒 None）。唯一例外：`modules/tasks/engine.py` 的 `_ps` 已在脚本内设置 `OutputEncoding=UTF8`，保持 utf-8。
- **一键结果判定（`modules/oneclick.py`）**：每步保存 `bool` 结果再 `all()` 汇总，禁止用 `"完成" in 消息` 之类字符串匹配判定成功（曾导致网络加速失败仍显示成功）。
- **netsh 状态查询（`modules/network/optimizer.py` 的 `tcp_global_status()`）**：UI 按钮状态须以真实查询为准（`netsh int tcp show global` 中 `Initial RTO : 300` 为优化态），勿用本地开关状态猜测。
- **DRS 写入成败判定（`modules/gpu/nvdrs`，v1.2.32）**：唯一正确口径是 `nvdrs.is_persisted(result)`（即返回字典的 `saved`）。`applied` / `deleted` 只是**会话内**写入计数——`NvAPI_DRS_SaveSettings` 一旦被驱动拒绝（-175），会话销毁、这些内存改动全部丢弃。**禁止**用中文错误串匹配判定（`champion/panel.py` 曾有 3 处 `"保存驱动设置失败" in e`，已全部清除）；涉及驱动写入的 UI 分支必须保证「未落盘」如实报为失败，不得静默显示成功。

## 5. 构建与自检（统一命令，避免打包不一致）
> 用 Maintainer 托管的 Python（已含 PySide6 + PyInstaller）：
> `python` 及其同目录 `pyinstaller.exe`

**构建（✅ 推荐：一键脚本 `tools/build.py`）**：
```bash
cd <repo-root>
PY="python"
"$PY" tools/build.py --both --selftest     # 双形态 + 无头自检 + 部署到 dist/ + 写 SHA256SUMS.txt
#   其他开关：--onedir（仅目录版） / --no-deploy（只构建不部署，**此时不写 SHA256SUMS.txt**）
```
> ⚠ **优先用它**：脚本已固化了下方手敲命令的全部坑（cwd / `MSYS_NO_PATHCONV` / 真实临时目录 / 结束占用进程），
> 并在**部署成功后自动写出 `SHA256SUMS.txt`** —— 那是产物 SHA 的唯一权威来源（见 §7 前的「数值与指纹」约定）。
> **手敲 `pyinstaller` 虽能构建，但不会更新 `SHA256SUMS.txt`**，会让该机制失效、文档 SHA 再次漂移。

**构建（等价手敲方式，仅在排查脚本问题时使用；必须在 `chudong_toolbox/` 目录内运行）**：
```bash
cd <repo-root>
# onefile（单文件分发，默认）
MSYS_NO_PATHCONV=1 "pyinstaller" \
  --noconfirm \
  --workpath="%TEMP%/pp_work" \
  --distpath="%TEMP%/pp_dist" \
  build.spec
# onedir（目录版：启动免解压、明显更快，日常推荐；v1.2.10 新增）
JIN_ONEDIR=1 MSYS_NO_PATHCONV=1 "pyinstaller" \
  --noconfirm \
  --workpath="%TEMP%/pp_work" \
  --distpath="%TEMP%/pp_dist" \
  build.spec
```
- 坑①：必须在 `chudong_toolbox` 目录内执行（build.spec 内部依赖 cwd 探测；传绝对 spec 路径会失败）。
- 坑②：`MSYS_NO_PATHCONV=1` 防止 Git Bash 把 `C:/...` 转成 `D:/c/...`。
- 坑③：`--workpath/--distpath` 指向**真实 OS 临时目录**，绕过沙箱安全删除 shim（否则构建/拷贝失败）。
- onedir 产物位于 `pp_dist/烬工具箱/`（exe 在 `pp_dist/烬工具箱/烬工具箱.exe`）。

**自检（无头，预期 **stderr** 出 `built=7 failed=0`（3 组 7 页）；进程退出码应为 0。ISS-143：windowed 产物在不重定向 stdio 的启动方式下两条流都是 `None`，旧实现因此会卡在退出前 —— 判"自检通过"要同时看退出码与 `jin.log` 里的 `SELFTEST summary` 行，别只盯 stdout）**：
```bash
QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 "%TEMP%/pp_dist/烬工具箱.exe"          # onefile
QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 "%TEMP%/pp_dist/烬工具箱/烬工具箱.exe"  # onedir
```
- **v1.2.21**：selftest 结束走 `os._exit(0/1)` 强制传码；若打包后仍见 windowed bootloader 怪 RC（如 `0xC0000409`/127），**以 stdout 的 built/failed 为准**。
- 改完代码后**必须**跑此自检再交付；单元测试（零依赖）用 `python tests/run_all.py`，见第 6 节。

**交付**：onefile 复制 `pp_dist/星枢工具箱.exe` → `chudong_toolbox/dist/星枢工具箱.exe`；onedir 整目录复制。最近确认交付（**v2.2.0**）：双形态无头自检均 `built=7 failed=0` RC=0；产物指纹以仓库根 **`SHA256SUMS.txt`** 为准（勿手抄 SHA）；桌面快捷方式指向 `dist/星枢工具箱/星枢工具箱.exe`（稳定路径，重建自动生效）。

## 6. 修改流程约定（两 AI 一致）
1. 读 AGENTS.md + memory 日志 + 相关源码；用任务清单（Maintainer 的 TaskCreate / Contributor 的待办）记录步骤。
2. 遵循命名：`Panel(QWidget)` 类、`_build_*_tab` 子标签方法、`modules/<name>/` 子包；新页面入 `_page_specs` + `NAV_GROUPS`。
3. 系统级操作遵循第 4 节铁律。
4. 改完：`py_compile` + `python tests/run_all.py`（单元测试必须全过；`--quick` 追加安全组 verify）+ venv 导入冒烟（`.../envs/default/Scripts/python.exe -c "import chudong_toolbox.modules.xxx.panel"`）；重建；自检；**写入 `.local-notes/YYYY-MM-DD.md` 日志**。

> **📏 数值与指纹的权威来源（2026-09-14 新增，防「文档漂移」）**
> * **产物 SHA**：一律以仓库根 **`SHA256SUMS.txt`** 为准（由 `tools/build.py` 构建后自动生成）。
>   文档/交接记录中的 SHA 若与该文件不符，**以该文件为准**，不要在文档里手抄 SHA。
> * **单测数量**：一律以实际运行输出为准（`"$PY" -m unittest discover -s tests -p "test_*.py"`）。
>   历史教训：该数字在 STATUS/HANDOFF/README 之间反复漂移（13→27→45→48→57→55→75→**78**），
>   根因是「人工手抄 + 测试数持续变化」；改动 `tests/` 后请至少同步一次，或改为引用命令输出。

## 7. 环境与绝对禁区
- Python 托管：`python`（含 PySide6、PyInstaller）。勿用系统其他 Python。
- **⚠️ 【2026-09-14 18:20 Maintainer 补记】本机新增了一个"用户终端用"的系统 Python 3.13.14**
  （uv 托管，垫片 `%USERPROFILE%\.local\bin\python.exe`），并新增 `pip` / `pip.cmd` 垫片
  （语义固定为 `python -m pip`，修复了 pip 与 python 指向不同环境的错配）。
  **本项目规则不变**：仍一律使用上面那行 venv 的 `python.exe`，**勿用系统其他 Python**。
  该变更只影响"裸 `python` / 裸 `pip`"在用户终端与 Agent 沙箱中的解析；本项目全程用绝对路径调 venv，**不受影响**。
  背景与影响范围见 `<notes>\AI协作经验交接-20260914.md` **§9**（该文 2026-09-14 22:45 前后重新编号，原 `§10` 已改为 `§9`）。
- 源码根现为 **`<repo-root>`**（2026-09-06 后从 `<legacy-repo-path>` 迁入，**旧路径已失效**；文档中的旧路径引用已同步更新）；旧会话根 `<archived-workspace>\`（含 `__ref_alit`、`analysis`、`build`、旧版 `烬工具箱.exe`、`澎湃工具箱1.5.exe` 解包产物等）已清理删除，勿再引用。
- 源码以 git 管理；`.local-config/` 不入库（已在 `.gitignore`）。

## 8. 单人作业说明
- 现为**单人单会话**作业，无跨 Agent 协作；不需要为其他 AI 准备交接材料。
- 打开 `chudong_toolbox` 目录即可，本文件即项目规则；构建/自检命令见 §5。

## 9. 交接记录

- 历史交接日志（原 §9 全文，130351 字符）已逐字迁至 `docs/HANDOFF-ARCHIVE-20261130.md`，仅作查阅，不再增长。
- **新的交接写 `docs/WB-PROGRESS.md`**，不要回填本文件；确需回填老日志时改归档文件。
- 本文件只放可执行规则（§0–§8）；出现「某年某月谁干了什么」这类记录性内容，一律进 `docs/`。
