# 烬工具箱 v1.2.91 交付说明（2026-10-15）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

这是「核心调度重构」的 **S4 + S5 前半 + 第一条只读命令行**。与 v1.2.90 的区别不在功能数量，
而在**两条设计前提被实测否证**、以及一条判据被发现"把 bug 当期望值钉住了"：

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-173**（P2，fixed） | 计划里"两个独立信号互证主线程"不成立：「同进程内最小 tid」在 7 个进程里只命中 **3**（tid 是系统级循环复用的槽号），备用的第二条与第一条**数学等价** | 线程级定核不再可能"钉错线程还报成功"。改用的两条闸是**创建时间唯一最早** + **离进程创建时间 ≤1 毫秒**（本机实测主线程偏差 0–30 个 100ns，第二名 2.0 毫秒起）；并列、缺读数、偏差过大一律**一个字节都不写** |
| **ISS-174**（P2，fixed） | 跨进程 `SetThreadIdealProcessorEx` 三种访问掩码 × 两种顺序**六次全 err=31**，而同一句柄上 `SetThreadSelectedCpuSets` 每次都成功 | 理想处理器这一步**默认关**并如实记成能力缺失；顺带钉住"单用文档写的 `0x0400` 是**能写不能读回**的盲写形状"⇒ 写掩码固定 `0x0C00` |
| **ISS-175**（P2，**open**） | 线程快照 `sched_thread_state.json` 只增不减（进程级那个存储同一个病记过 ISS-091） | 本版**不写**没有调用者的清理函数；随新页面的清单入口一起做 |
| **ISS-176**（P2，fixed） | 落点能力表 `EXECUTED_LANDINGS` 落后于执行面（S3 已实现软绑写入，表里还只有亲和性）⇒ `landing_ready(soft_cpuset)` 恒假；而**钉它的判据断言的正是那个过期常量**，承诺"改表会红"却从没红过 | 软绑这类"代码已经能做、读数却说不支持"的假拒绝被双向判据堵死：表落后红、表超前也红，新写入器自动进检查 |
| **ISS-177**（P2，**open / blocked**） | 系统级保留核心没有文档化写出口：`SetSystemCpuSetInformation` / `SetProcessCpuSet` / `SetProcessGroupAffinity` 本机 kernel32 全部缺席（连读侧 `GetProcessCpuSet` 也没有） | **不做**无法写后复读的系统级写入。剩下的两条路（反向绑核 / `powercfg` 核心停车）是绕道达成，界面上必须与"系统级保留"区分开 |
| **ISS-172**（P2，仍 open） | 读侧已经接线（新命令 `--sched-plan`），**写侧仍未接线** | 新命令 `--sched-plan` 只读打印选核方案的本机编号 / 掩码 / CPU Set 标识 / 软绑与否；点"应用"仍然是原有那条硬掩码路径 |
| 新增判据 | `tests/test_sched_threads_reuse.py`（68）/ `tests/test_sched_planner.py`（26）/ `tests/test_sched_compiler.py`（55 → 58，两条阶段锁常量换成双向对齐 + 行为对照） | 单元总数 **Ran 1611**（v1.2.90 是 1515）；台账 **177 项**（P0×9 / P1×47 / P2×121，fixed 167 / wontfix 3 / open 7） |

## 1. 本笔的范围

- 工作树里另有**另一路会话在途未提交**的两个文件（`tests/verify_tests_isolated.py` 已修改、
  `tests/test_iss151_flake_accounting.py` 未跟踪），本笔**不碰、不代提**；
  提交一律走 `tools/ai_lock.py` + `git commit --only` 显式 pathspec。
- 本笔共三笔提交入库：`fe81977`（S4）、`b51bd1c`（S5 前半）、`7d0b4c6`（只读门面 + CLI），
  产物构建点见 §3.2。
- **真机证据全部落在探针自己起的一次性子进程上**（唯一命名、随探针生灭、逐个读回确认已恢复），
  没有触碰任何用户进程；`run_all --live` **未跑**（需用户点名）。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick                      # 出包前全套
"$PY" tools/build.py --both --selftest              # 双形态构建 + 无头自检
"$PY" tests/verify_cli.py                           # 三形态：源码 + onedir + onefile
"$PY" tests/verify_frozen_bundle.py                 # build.spec 声明的模块都在 PYZ 里
"$PY" tests/verify_cli_imports_packaged.py          # 懒导入目标的打包归属全覆盖
"$PY" tests/verify_ui_geometry.py                   # 界面几何 7/7（源码态面板，见 §3.3 边界）
# 产物里新符号在场：用 PyInstaller CArchiveReader 取 code object 验（明文扫 exe 是假阴性）
```

## 3. 验证结果（数字均取自当轮命令输出，构建后填写）

### 3.1 出包前的全套
- 单元测试：**Ran 1611 / OK (skipped=1)**；`run_all --quick` rc=0。
- `verify_ledger_consistency` **28/28**；契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108**（一行未抬；
  S4 第一版手写 7 个 `{"ok": ...}` 曾被当场顶高到 398/472，改成 `MainGuess` dataclass 后回基线）。
- `verify_cli_imports_packaged`：全 modules 懒导入目标 **95 个，已覆盖 95、未覆盖 0**
  —— 新门面 `modules/sched/planner.py` 靠 `runtime_bindings` 里 `_mod(...)` 的字符串被同一套
  AST 规则派生，**不需要手工清单**（判据自带"派生命中 / 幽灵判未覆盖"的判别力对照）。

### 3.2 构建（`tools/build.py --both --selftest`）
- 退出码 **0**。两形态各一次无头自检，输出逐字相同：
  `✓ 自检：[SELFTEST] built=14 failed=0 failed_pages=[]` —— **页面数仍是 14**，
  「核心调度台」那一页是下一批（S6）的事。
- 前置闸门：`✓ 交付说明存在：docs/DELIVERY_v1.2.91.md` → `✓ 已记录产物校验和 → SHA256SUMS.txt`。
- `SHA256SUMS.txt` 已重写为 v1.2.91：`# 版本: v1.2.91    生成时间: 2026-10-15 11:34:02`；
  两行指纹以该文件为**唯一权威**（onefile 34 878 068 B / onedir 3 502 485 B），本文不另抄 SHA。
- `BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json` 均记 **commit 7d0b4c6，工作树有未提交改动** ——
  本笔的文档与版本钉在构建之后才落，所以产物里的 commit 比这次发布的提交早一笔；
  这是流程顺序的事实（交付说明必须先于构建，构建又必须先于实测数字），不是缺陷。
- 快捷方式：`✓ [OK] Description: '烬工具箱 v1.2.90 · 超频与游戏系统优化工具箱' -> '烬工具箱 v1.2.91 · …'；
  其余四项逐字未变`（目标/参数/工作目录/图标没被"顺手改"）。
- 旧产物处置：`dist` 删 1 份（`烬工具箱_old_20261015_113317`），保留份数 `keep=0`；
  `%TEMP%` 删 4 份；合计释放 0.24 GB。

### 3.3 构建之后的产物态核对
- `verify_cli`：**`SUMMARY pass=105 fail=0`**，覆盖面 `实际跑过 3 种形态 = ['源码','产物[onedir]','产物[onefile]']；SKIP 0 项 = []`。
  命令枚举 **16 条 = 顶层 13 + 只读子命令 3**（v1.2.90 是 102 项 / 顶层 12）；
  新命令在两个产物里都真跑过：`[PASS] [产物[onedir]] --sched-plan --json：JSON 解得开且 ok 是 bool`，
  输出体是 `{"count": 4, "items": [...]}` —— **打包链路（`runtime_bindings` 的 `_mod` 字符串 →
  build.spec 派生 → PYZ）端到端成立**，不只是静态判据过。
- `verify_frozen_bundle`：**`SUMMARY pass=1 fail=0`**（bundle 声明的 20 个模块全部在 PYZ 归档内）。
- 产物符号核对（`CArchiveReader` → `ZlibArchiveReader` → 逐模块取 **code object** 验符号）：
  两形态各 `模块 2 个、新符号命中 8/8`（`planner` 的 6 个 + `intents` 的
  `EXECUTED_LANDINGS` / `NOT_WIRED_LANDINGS`）；版本资源两 exe 均
  `FileVersion=1.2.91.0 ProductVersion=1.2.91.0`。
- ⚠ **一条必须写出来的"不在场证明"**：`chudong_toolbox.modules.sched.threads` **不在产物里** ——
  PyInstaller 只收"从入口可达"的模块，而线程级定核到今天**没有任何产品调用者**
  （ISS-172 / ISS-175 说的就是这件事）。所以本版的线程级代码是**源码与判据入库、产物里没有**，
  核对脚本把它列为 `REPORT_ONLY` 报告而不是断言：接线之后它会自己出现在包里，
  那时这条 INFO 会变成一条必须命中的断言。**不把"在仓库里"说成"在产物里"。**
- `verify_cli_imports_packaged`：全 modules 懒导入目标 **95 个全覆盖、未覆盖 0**，
  且自带判别力对照（派生命中 / 幽灵判未覆盖 / 非 panel·engine 不被派生）。
- `verify_ui_geometry`：**`SUMMARY pass=7 fail=0`**，覆盖面 `14 页、415 条布局、标签页 10 个、
  可见带文本控件 1524 个`。**边界照实说**：这道闸没有产物分支（只有 `QT_QPA_PLATFORM=windows`
  的自我重跑标记，没有 `dist/` 路径），量的是**源码态面板**，不是 onedir exe 的界面。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），
  指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 **onedir**（构建跟随主形态），描述已同步到 v1.2.91；
  **开机自启仍然关闭**（用户明确"不要在我的电脑上开机自启"，功能本身保留为默认关的开关）。
- 本版**新增的用户可感知入口只有一个**：命令行 `--sched-plan`（只读）。
  界面侧本版**没有任何改动** —— 页面数 14、布局数 415 与 v1.2.90 逐字相同，
  这正好是"新增能力全部在未接线的执行面 + 一条只读命令"这个状态的旁证。

## 5. v1.2.90 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.90    生成时间: 2026-10-14 15:45:43
bd29364e9b2e93df5c73177523d4d0f534812cb98d1b97c427be9e9ad6ee75bd  dist/烬工具箱.exe   # onefile, 34869136 bytes
7d9022557a70c4aac7f2e12415077d7265fea685443bf869ca3cfcfb908ca586  dist/烬工具箱/烬工具箱.exe   # onedir, 3492401 bytes
```

## 6. 已知边界与遗留

1. **写侧仍未接线**（ISS-172）：`engine.apply_compiled` 与 `threads.pin_main_thread` 到本笔为止
   没有任何产品调用者 —— `--sched-plan` 是**只读**门面，它自己也被一条 AST 判据钉死"不许出现
   任何写入调用"。新页面是下一批。
2. **线程快照只增不减**（ISS-175）：清理函数需要一个调用者才算实现，刻意不在本笔写。
3. **系统级保留核心 = blocked**（ISS-177）：不是"还没做"，是"没有可写后复读的出口所以不做"。
4. **主线程认定的置信度低于原设计**（ISS-173）：只剩一条时间信号 + 两道闸；
   因此线程级**只允许显式动作**，`enforce` 里出现 `threads` 引用会被判据直接打红。
5. **`verify_ui_geometry` 没有产物分支**（文件里只有 `QT_QPA_PLATFORM` 自我重跑标记，没有
   `dist/` 路径）⇒ 它量的是**源码态面板**，本文件不把它写成"量了 onedir"。
6. 页面数仍是 **14**；`docs/DELIVERY_v1.2.90.md` §6 那批遗留（强调色次级色管道 ISS-162、
   ISS-137 页内密度、ISS-151 的 Qt 拆除阶段 fast-fail）本批未动。
