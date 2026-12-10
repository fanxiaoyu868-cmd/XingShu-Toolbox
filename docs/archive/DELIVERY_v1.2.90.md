# 烬工具箱 v1.2.90 交付说明（2026-10-14）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

这一版是**核心调度重构的前四个阶段（S0–S3）第一次进产物**，外加一条被新判据当场抓出来的
P1。用户给的指令是把范围推到最激进（意图编译器 / CPU Sets / 线程级绑核 / 系统级保留域 /
新页面 / 每阶段出包），学法的是 FlexCore 那篇文档的**分层架构**，
只学架构与微软文档化的 Win32 用法，**不复制第三方软件的源码、资源、界面文案、商标、
混淆名与 V1–V9 编号** —— 这条边界写在 `modules/sched/intents.py` 的 docstring 里。

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-164**（P1，fixed） | `sched` 的「恢复」此前把**唯一没有写后复读**的那一项（CPU 亲和性）留在事务之外 | **点「恢复」现在会逐项读回比对**，没恢复干净就保留快照并明说；旧桩只记「被调用过」，恰好蒙得过不读回的实现 |
| **ISS-165**（P2，fixed） | 只改过亲和性的进程，恢复时撞上 `apply()` 四项全 `None` 的早退 | **恢复做完后不再谎报失败**，快照也不再永久残留 |
| **ISS-166 / ISS-168**（P2，fixed） | 「掩码 ↔ 逻辑编号」在全仓有**五份**手写（其中一份在 `core/cpu_topology.py`，判据第一版看不见它） | 收成 `core/cpu_mask.py` 一份并对越界编号抛错（「绑 70 号核」以前会静默变成别的位）；唯一性判据扩到全产品 228 个文件 |
| **ISS-167**（P2，fixed） | `enforce` 注释拿 `svc*.exe` 通配当既成事实，而实现只认精确相等 | 通配规则**真的会命中了**（含"过宽键在无人看管路径跳过"与 `PROTECTED` 硬闸） |
| **ISS-169**（P2，**open**） | 门禁 `verify_service_manifest` 按**属性名**取证，`pool.remove(x)` 被报成"删文件" | 本版只让产品代码避开歧义名，**门禁的取证口径没改** —— 下一个人写 `for x in xs: xs.remove(x)` 还会被误报，所以这条是 open 而不是 fixed |
| **ISS-170**（P2，fixed） | 新增 `modules/sched/intents.py` 模式目录 + `compiler.py` 纯函数编译器；预设条目升 v2 存**意图** | **同一份选择在另一台机器上可重编译**（此前只能整条拒载）；v0 存量按"钉死编号"无损包装、不猜意图 |
| **ISS-171**（P1，fixed） | `GetProcessMemoryInfo` 声明在 `_psapi`、调用写在 `_kernel32`（那个导出在 kernel32 里不存在），异常被逐进程的 `except Exception` 吞掉 | **「收缩工作集」第一次真的生效**（面板一键清理、能力 `working_set`、游戏会话三条路此前从来没动过） |
| **ISS-172**（P2，**open**） | 软绑（进程级 CPU Sets）执行面与判据已就位；缺的是新页面/CLI 接线与快照键迁移 | 本版**没有**用户可感知的软绑入口 —— 自动路径仍走硬掩码，这是刻意的（见 §6） |
| 新增判据 | `tests/test_sched_compiler.py`（55）/ `test_sched_presets_portable.py`（21）/ `test_sched_mask_single_source.py`（8）/ `test_sched_cpu_sets.py`（16）/ `test_sched_apply_compiled.py`（13）/ `test_sched_pinvoke_symbols.py`（10）/ `test_cleanup_working_set.py`（4）/ `test_sched_restore_txn.py`（20） | 单元总数 **Ran 1515**（v1.2.89 是 1368） |

## 1. 本笔的范围

- 工作树里另有**另一路会话在途未提交**的两个文件（`tests/verify_tests_isolated.py` 已修改、
  `tests/test_iss151_flake_accounting.py` 未跟踪），本笔**不碰、不代提**；
  提交一律走 `tools/ai_lock.py` + `git commit --only` 显式 pathspec。
- 构建前 `tests/run_all.py --quick` 必须 rc=0。本批实测**两次**跑法都记：
  一次 rc=1（唯一红 = 台账已登记的 ISS-151 已知 fast-fail，`test_exit_chain.py`
  断言全过但 Qt 拆除阶段崩 rc=0xC0000409），一次 rc=0。
  归因测量：带本批改动 22 次红 6、摘掉本批新增的模块级 logger 后 10 次红 2，
  Fisher p≈0.7 ⇒ 差异在样本量噪声内；红照旧挂着，基线一行不抬。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick                      # 出包前全套
"$PY" tools/build.py --both --selftest              # 双形态构建 + 无头自检
"$PY" tests/verify_cli.py                           # 三形态：源码 + onefile + onedir
"$PY" tests/verify_frozen_bundle.py                 # build.spec 声明的模块都在 PYZ 里
"$PY" tests/verify_ui_geometry.py                   # 界面几何 7/7（源码态面板，见 §3.3 的边界）
# 产物里新符号在场：用 PyInstaller CArchiveReader 取 code object 验（明文扫 exe 是假阴性）
```

## 3. 验证结果（数字均取自当轮命令输出，构建后填写）

### 3.1 出包前的全套
- 单元测试：**Ran 1515 / OK (skipped=1)**；`verify_ledger_consistency` 28/28；
  契约棘轮 R1 0 / R2 391 / R2b 465 / R3 108（v1.2.89 是 394/468，本批往下还债）。

### 3.2 构建（`tools/build.py --both --selftest`）
- 退出码 **0**。两形态各跑一次无头自检，输出逐字相同：
  `✓ 自检：[SELFTEST] built=14 failed=0 failed_pages=[]`（页面数仍是 **14** —— 新页面「核心调度台」属 S6，本批没做，
  所以 S0–S3 的代码在包里是**只有执行面、没有入口**的状态，与 §6.1 一致）。
- 前置闸门按顺序全过：`✓ 交付说明存在：docs/DELIVERY_v1.2.90.md` → `✓ 已记录产物校验和 → SHA256SUMS.txt`。
- `SHA256SUMS.txt` 已重写为 v1.2.90：`# 版本: v1.2.90    生成时间: 2026-10-14 15:45:43`；
  两行指纹以该文件为**唯一权威**，本文不另抄（重建即变，人工同步必滞后）。
- 构建元信息：`BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json` 均记 **commit d1f3eb5，工作树有未提交改动** ——
  本批文档在构建之后才落，所以产物里的 commit 比这次发布的提交早一笔，这是流程顺序的事实（交付说明必须先于构建，
  而构建又必须先于文档的实测数字），不是缺陷。
- 快捷方式：`✓ [OK] Description: '烬工具箱 v1.2.89 · 超频与游戏系统优化工具箱' -> '烬工具箱 v1.2.90 · …'；其余四项逐字未变`
  —— 目标/参数/工作目录/图标没被"顺手改"。
- 旧产物处置：`dist` 删 1 份（`烬工具箱_old_20261014_154507`），保留份数 `keep=0`；`%TEMP%` 删 4 份；
  合计释放 0.24 GB。

### 3.3 构建之后的产物态核对
- `verify_frozen_bundle`：**`SUMMARY pass=1 fail=0`** —— bundle 声明的 **20 个模块全部在 PYZ 归档内**。
- 产物符号核对（`CArchiveReader` 取 PYZ → `ZlibArchiveReader` 逐模块取 **code object** 验符号，
  明文扫 exe 是假阴性）：两形态各 `PYZ=PYZ.pyz 模块 6 个、新符号命中 19/19`；
  反向一项也过 —— 被收成一份的旧副本 `core.cpu_topology::_bit_indices` **在包里已查不到**。
- 版本资源：两 exe 均 `FileVersion=1.2.90.0 ProductVersion=1.2.90.0`。
  ⚠ 这里的读数本身刚修过一个错：`VS_FIXEDFILEINFO` 的每个版本号是**两个 32 位 DWORD 各装两个 16 位半字**，
  第一版按 48/32/16/0 切一个 DWORD，把 `1.2.90.0` 读成 `0.0.1.2` —— 假红且是"工具自己算错"那种。
- `verify_cli`：**`SUMMARY pass=102 fail=0`**，覆盖面一行 `实际跑过 3 种形态 = ['源码', '产物[onedir]', '产物[onefile]']；SKIP 0 项 = []`
  —— 命令全枚举 × `--json`，三形态都真跑过。
- `verify_ui_geometry`：**`SUMMARY pass=7 fail=0`**，覆盖面 `14 页、415 条布局、标签页 10 个、可见带文本控件 1524 个`，
  横向裁字 0、侧栏裁字 0、侧栏不滚动（内容 809px / 视口 820px），灵敏度对照（压到 500px 高）会红。
  **边界要说清**：这道闸**没有产物分支**（文件里只有 `QT_QPA_PLATFORM=windows` 的自我重跑标记，没有 `dist/` 路径），
  所以它量的是**源码态面板**，不是 onedir exe 里的界面 —— v1.2.89 的交付说明也是这么写的，本批照此口径，不假装量了产物。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile，34 869 136 B）与 `烬工具箱/烬工具箱.exe`（onedir，3 492 401 B）；
  指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 **onedir**，描述已同步到 v1.2.90；开机自启**没有开**（用户 2026-10 明确"不要在我的电脑上开机自启"，
  该功能仍是关闭态的可选开关）。
- 本版**没有**新增用户可感知的入口：S0–S3 是执行面 + 编译器 + 预设存意图 + 判据，
  入口在 S6（新页面 / `--sched-plan` CLI）那一批。

## 5. v1.2.89 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.89    生成时间: 2026-10-14 11:49:42
af76cde639442f94bcf7ff0b2f4ad778c4314b36a609e5cd50839f3b68698ade  dist/烬工具箱.exe   # onefile, 34830556 bytes
d8b847b7f01c9e62d178812cdbd78ed8275cba6bd79072b12f11c43079e85155  dist/烬工具箱/烬工具箱.exe   # onedir, 3453700 bytes
```

## 6. 已知边界与遗留

1. **软绑没有入口**（ISS-172）：执行面、事务、读回、恢复都在，面板与 CLI 还没接 ——
   自动路径 `enforce.tick` 刻意仍走硬掩码。
2. **改动前快照的键仍是 `str(pid)`**（ISS-172 内）：pid 复用的危害由 `snapshot_is_stale()`
   一处口径挡住；改键要动四条生产读取路径与 15 处夹具，而旧键的读取路径必须长期保留 ——
   盘上仍有 v1.2.89 时期写下的条目，那是 ISS-089「重启后仍能恢复」承诺的对象。
3. **线程级绑核（S4）与系统级保留域（S5）未做**；S5 三条路里"文档化 API 直接保留核"
   那条本机已实测无出口（`SetSystemCpuSetInformation` / `SetProcessCpuSet` 都不在 kernel32）。
4. **ISS-137 / ISS-151 / ISS-162 / ISS-169 / ISS-172 五条仍 open**；ISS-162 的强调色次级色管道
   要改样式表并带同机位 A/B 截图，单独一批。
5. 真机端到端（LIVE 闸）本批**未跑**：`run_all --live` 需要用户点名。CPU Sets 的三态读回、
   访问位、`(NULL, 0)` 崩溃形状全部是在**探针进程自己**上量的，没有触碰任何用户进程。
