# 烬工具箱 v1.2.95 交付说明（2026-10-15）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

一件产品事实变化 + 一条新登记（ISS-187）：

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-172**（P2，本批 fixed） | 进程级改动前快照 `sched_state.json` 的键从 `str(pid)` 升成 `pid@进程创建时间`（`engine.proc_state_key`），**旧键形状永久保留读路径** | 同一个 pid 的**两个实例不再抢盘上同一个槽**：旧形状下第二次施加会把第一次记的 `before` 直接覆盖掉，于是"解除/恢复"只能回到后一次改动之前。用户侧看得见的差别是：改过两次再恢复，能回到**最初**的原值而不是中间态 |
| **ISS-187**（P2，open，本批新登记） | 保留域那份存储（`sched_reserved_state.json`）仍是 `str(pid)` 建键 —— 与 ISS-090/172 完全同形的缺陷，发生在另一个存储上 | 本版**不改**：那份存储 v1.2.94 才第一次进产物，盘上没有历史条目，迁移是免费的；但它该对齐的是 S4 的**四元键**拼法（`pid@pstart@tid@tstart` 那一族），而不是临时再造第三种形状，且要同步改 57 条夹具 ⇒ 单独一轮 |

**为什么"换键"这批的风险不在新键而在旧路径**：四条读/删路径任何一条没跟着改，全套其它判据都是绿的。
其中 `prune_dead` 最致命 —— 旧判据 `not str(k).isdigit()` 会把每一条复合键判成垃圾删光，
而这条路径由 `core/framework/lifecycle.py` **每次启动**调用：那不是"少一条记录"，是静默清光全部恢复依据。

## 1. 本笔的范围
- 工作树里另有**另一路会话在途未提交**的 `tests/verify_tests_isolated.py`（已修改）与
  `tests/test_iss151_flake_accounting.py`（未跟踪），本笔**不碰、不代提**。
- `run_all --live` **未跑**（需用户点名）。**本批零真机写**：产品改动只在读写盘上那份 JSON 的键形状，
  全部验证走假系统与隔离副本。
- ⚠ **本机 `%LOCALAPPDATA%\烬工具箱\sched_state.json` 实测不存在**（`engine._STATE_PATH` 打印后
  `os.path.isfile` 为假）⇒ **这台机器上没有历史条目可供验证**。能做的最强验证是 `TestOnDiskLegacyFile` 三条：往临时目录写一份**真的 json 字节**（旧形状、且故意不带 `start` 字段），把 `engine._STATE_PATH` 与 `_STATE_DIR` 一起指过去，让 `saved()/tracked()/prune_dead()` 穿过真正的序列化边界读回来——"重启后仍能恢复"读的就是这种字节。指 `_STATE_DIR` 不是形式主义：`_save_state()` 里那句 `os.makedirs(_STATE_DIR, ...)` 只指文件时仍会作用在真实用户目录上（ISS-038 那一族越界）。**遗留**：换到有历史条目的机器上时，这条仍要人工点检一次。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick                        # 出包前全套
"$PY" -m unittest tests.test_sched_snapshot            # 18 → 38 条（新增 TestInstanceLevelKey 17 条 + TestOnDiskLegacyFile 3 条）
"$PY" -m unittest tests.test_sched_apply_compiled tests.test_sched_prune
"$PY" tmp_key_mutations.py                              # 9 条变异反证（隔离副本，不进仓库）
"$PY" tools/build.py --both --selftest                  # 双形态构建 + 无头自检
"$PY" tests/verify_cli.py                               # 三形态
"$PY" tests/verify_frozen_bundle.py
"$PY" tools/probe_reserve_panel_readonly.py             # 只读探针回归（上一批入库的那条）
```

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前的全套
- 单元测试 **Ran 1738 / OK (skipped=1)**（v1.2.94 是 1718；+20 = 本批 17 条换键判据 + 3 条真文件判据；构建之后再跑一遍仍是 1738，见 §3.3）。
- `tests/test_sched_snapshot.py` **18 → 38 条**（`Ran 38 ... OK`）。
- `run_all --quick` **rc=0**，verify 脚本全 PASS；`verify_ledger_consistency` **28/28**
  （台账 187 项 = P0×9 / P1×49 / P2×129，fixed 176 / wontfix 5 / open 6 ——
  计数行、小节标题与表内实数三处一起对上，这是本仓门禁的硬要求）。
- 契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108** == 基线（**一行未抬**；
  本批新增的分支全部走 `Result`，没多写一处 `{"ok": ...}` 字面量）。
- **变异反证 9 条全部如期变红**（`bitten=9/9`，隔离副本里做，共享树一字节不动）：
  M1 prune 退回旧判据 / M2 tracked 退回 `isdigit` / M3 saved 只认新键 / M4 键里不放创建时间 /
  M5 不做惰性迁移 / M6 搬完不腾旧键 / M7 复合键分支不判陈旧 / M8 旧键分支陈旧反向 /
  M9 两处都不判陈旧。每条都要求"红点里出现点名的那条测试"，且**干净态在改前与改后各跑一遍全过**
  （`Ran 61 tests ... OK`，副本 import 的是自己的 `engine.py` —— 这条先验，否则改的是副本、
  跑的是原码，整张表会恒绿）。
- ⚠ **M7 的第一版是"等价变异"，不是"判据没牙"**：删掉复合键分支的陈旧判定当时**跑不红**，
  我差点据此上报"这条判据抓不住"。真相是没有输入能走到那一支（键就是从同一个 `start` 拼的）。
  补一条 `test_corrupt_composite_entry_is_replaced_not_reused`（键说属于本实例、条目里的名字对不上，
  即手工改过盘/写坏）之后，同一个变异立刻变红 —— 顺带回答了"那一处的 `snapshot_is_stale` 是不是死代码"。
- 只读探针（上一批入库的 `tools/probe_reserve_panel_readonly.py`）本批复跑：见 §3.3。

### 3.2 构建（`tools/build.py --both --selftest`）
- 退出码 **0**。两形态各一次无头自检，输出逐字相同：
  `✓ 自检：[SELFTEST] built=15 failed=0 failed_pages=[]`（本版零 UI 变化，页面数仍是 15）。
- 前置闸门：`✓ 交付说明存在：docs/DELIVERY_v1.2.95.md` → `✓ 已记录产物校验和 → SHA256SUMS.txt`。
  （**顺序事实**：§0–§3.1 先写完并通过门禁，构建才允许开始；§3.2/§3.3 由构建后的实测输出回填。
  本批还有一次"构建前必须先补交付说明"的真实回放：`run_all --quick` 在文档落地前 rc=1，
  红的正是 `test_delivery_doc_present_for_current_version_passes` ⇒ 这道闸是有牙的，不是摆设。）
- `SHA256SUMS.txt` 已重写为 v1.2.95：`# 版本: v1.2.95    生成时间: 2026-10-15 19:40:07`（逐字见该文件，本文件不抄 SHA）；
  两行指纹以该文件为**唯一权威**（onefile **34 939 807 B** / onedir **3 563 734 B**；
  比 v1.2.94 分别 **+2 110 B / +2 939 B** —— 与"只改 `engine.py` 里一处读写逻辑 + 三个新函数、
  不新增模块、不动界面"的量级一致）。
- `BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json` 均记 **commit a83db61，工作树有未提交改动** ——
  本批的代码与文档在构建之后才入库，产物里的 commit 比这次发布的提交早一笔；
  这是流程顺序的事实（交付说明先于构建、构建先于实测数字），不是缺陷。
- 快捷方式：`✓ [OK] Description: '烬工具箱 v1.2.94 · …' -> '烬工具箱 v1.2.95 · …'；其余四项逐字未变`
  （目标/参数/工作目录/图标没被"顺手改"）。
- 旧产物处置：`dist` 删 1 份（`烬工具箱_old_20261015_193936`），留下 0 份（`KEEP_OLD = 0`）；
  `%TEMP%` 删 4 份（pp_work、pp_work_old_1792064376、pp_dist、pp_dist_old_1792064376）；
  合计释放 0.24 GB。


### 3.3 构建之后的产物态核对
- `verify_cli`：**`SUMMARY pass=105 fail=0`**，覆盖面 `实际跑过 3 种形态 = ['源码','产物[onedir]','产物[onefile]']；SKIP 0 项 = []`；
  命令枚举仍是 **16 条**（本版没有新增命令）。
- `verify_frozen_bundle`：**`SUMMARY pass=1 fail=0`**（bundle 声明的 20 个模块全在 PYZ 内）。
- `verify_cli_imports_packaged`：懒导入目标 **95 个全覆盖、未覆盖 0**。
- `verify_ui_geometry`：**`SUMMARY pass=7 fail=0`**，覆盖面 15 页 / 426 条布局 /
  **1541** 个可见带文本控件 —— **与 v1.2.94 逐字相同**（本版零 UI 变化，这个"没变"本身就是核对项：
  如果控件数变了，说明有人在本批里顺手改了界面）。**边界照实说**：这道闸没有产物分支，
  量的是源码态面板，不是 onedir exe 的界面。
- `verify_feature_smoke`：**`SUMMARY pass=26 fail=0`**，含 `[PASS] pages_all_built built=15`。
- **产物符号核对（取 code object 验符号）**：两形态各 **4 个模块、必须命中的符号 17/17** ——
  `engine` 的 `proc_state_key` / `key_pid` / `_entries_for_pid` / `snapshot_is_stale` /
  `saved` / `forget` / `tracked` / `prune_dead` / `apply` / `restore`（10 个）、
  `reserve` 3 个与 `corex.panel` 2 个（**回归项：v1.2.94 的接线不许因为本批而掉**）、
  `enforce` 2 个（v1.2.93 的护栏）。版本资源两 exe 均 `FileVersion=1.2.95.0 ProductVersion=1.2.95.0`。
- ⚠ **本批新加的一条 payload 级断言**（符号命中证明不了形状落地：函数可以还在、里面却忘了拼时间）：
  `proc_state_key` 的 **code object 常量**里必须出现 `016x` —— 那是 `pid@%016x` 这个形状的物理痕迹，
  改回 `str(pid)` 它就消失。两形态均命中。缺席面同样双向：`enforce` 里不得出现 `session_active`
  （ISS-186 判为不做），`threads` 里不得出现 `thread_label` / `CODE_AMBIGUOUS`。
- **只读探针回归**（上一批入库的 `tools/probe_reserve_panel_readonly.py`，本批换了引擎读路径之后复跑）：
  `SUMMARY pass=17 fail=0 write_calls=0`，退出码 0。**分母自己变了而判据没变红** ——
  这次读到的是 `候选 65 = 会改写 64 + 跳过 1；PROTECTED 挡掉 47`（上一批是 83/82/1/46），
  正是当初把判据写成**关系**而不是钉常量的原因。
- 构建之后全套再跑：`tests/run_all.py --quick` **rc=0**、`Ran 1738 / OK (skipped=1)`、
  `verify_ledger_consistency` **28/28**（187 项 = P0×9 / P1×49 / P2×129，
  fixed 176 / wontfix 5 / open 6）、契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108** 与基线逐字相等。


## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. v1.2.94 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.94    生成时间: 2026-10-15 17:00:35
859eb5c040450230729c0709197cfa585c7eee30ee77ec9fc01910b4b2358daf  dist/烬工具箱.exe   # onefile, 34937697 bytes
8bf50021322341b5d913fc1ec5792abb6e88053ec85405449c958862f1f5e32e  dist/烬工具箱/烬工具箱.exe   # onedir, 3560795 bytes
```

## 6. 已知边界与遗留

1. **本机没有历史条目可验**（§1）：旧键读路径最强的证据是**穿过 json 的真文件往返**（临时目录里合成的旧形状），不是这台机器上的历史数据 —— 换机器时要点检一次。
2. **保留域存储仍是 `str(pid)`**（ISS-187，本批新登记）：两种键形状并存是本批**故意留下的**中间态，
   理由与下一步该对齐哪一份拼法写在该条里。
3. **`enforce.tick()` 走的是 `engine.saved/restore` 同一条读路径**，因此自动恢复也自动获得新形状；
   这条没有新增判据（判据打在函数与存储形状上，不是打在每个调用点上）。
4. **系统级保留核心仍是 blocked**（ISS-177）；`powercfg` 停车单一属主留在电源模块（ISS-184）；
   `session_active()` 不做（ISS-186）。
5. **ISS-151 的 `0xC0000409` fast-fail** 仍未查根；`tools/probe_reserve_panel_readonly.py` 用
   `os._exit` 收尾正是为了不被它盖住退出码（同 `tools/walk_pages.py` 的处置）。
6. 强调色次级色管道（ISS-162）、页内密度与命名第二刀（ISS-137）、门禁按属性名取证的歧义
   （ISS-169）本批未动。
7. 本机零杀毒（Defender 是被拆除的，不是关闭），故本文件**不写**「已验证无杀软误报」。
