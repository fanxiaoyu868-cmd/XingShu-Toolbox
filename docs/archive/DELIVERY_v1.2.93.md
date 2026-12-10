# 烬工具箱 v1.2.93 交付说明（2026-10-15）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

只有一件产品行为变化，但它是 P1：**自动路径不再允许把进程提到「实时」优先级**。

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-185**（P1，fixed） | `PRIORITY_CLASSES["实时"] == 256` 面板可选、可存预设，`enforce.tick()` 每 5 秒**无人看管**重放，而 `engine._write_priority()` **零校验**（同文件 `_write_io` 校验 0-5、内存校验档位） | 存了「实时」的规则不再被后台悄悄写下去：该规则会被**停用**并在界面留下原因（「实时会抢占磁盘与网络驱动中断路径，卡的是整台机器」）。**在应用调度页当面点「应用」仍然可以实时** —— 那条路径有管理员 + 二次确认，是用户当面决定 |
| **ISS-186**（P2，wontfix） | 计划 S5 step 5 设想的"规则轮询 / gamesession / 场景档三方互相覆盖同一事实"经清点**不存在**（234 个产品文件里每进程优先级的写手只有 `modules/sched/engine.py` 一个，gamesession 命中 0 处） | 没有新增 `enforce.session_active()` 那道闸。做了的后果是**游戏开着的时候用户自己写的调度规则不生效** —— 那是回归，不是修复 |
| **ISS-183**（P2，open） | S5 路线②反向绑核保留域：**执行器 + 57 条判据 + 真机自进程探针已入库，但没有产品调用者** | 本版**用户点不到它**（`reserve.py` 不进产物）。接线的四个前置决定（开关位置 / 确认文案来源 / 退出是否自动解除 / "新建进程继承不到"怎么写给用户）在等点名 |
| **ISS-184**（P2，wontfix） | S5 路线③ powercfg 核心停车：`manager.py:82` 早已是 `CORE_PARKING_MIN/MAX` 的唯一写手，且 `CPMINCORES` 是全局百分比、**pin 不到具体核**（本机实测 AC=50% / DC=10%，0–100，增量 1，单位 %） | sched 侧不再开第二个写手。要"别停车"请用**电源页**那个核心停放开关 |

## 1. 本笔的范围
- 工作树里另有**另一路会话在途未提交**的 `tests/verify_tests_isolated.py`（已修改）与
  `tests/test_iss151_flake_accounting.py`（未跟踪），本笔**不碰、不代提**。
- `run_all --live` **未跑**（需用户点名）；本批唯一一次真机写是路线②的探针，
  且只动**探针自己 `Popen` 起的 3 个睡眠子进程**（详见 §3.1）。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick                      # 出包前全套
"$PY" -m unittest tests.test_sched_enforce           # 新护栏 7 条（共 27 条）
"$PY" tools/build.py --both --selftest               # 双形态构建 + 无头自检
"$PY" tests/verify_cli.py                            # 三形态：源码 + onedir + onefile
"$PY" tests/verify_frozen_bundle.py
"$PY" tests/verify_cli_imports_packaged.py
"$PY" tests/verify_ui_geometry.py
```

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前的全套
- 单元测试 **Ran 1705 / OK (skipped=1)**（v1.2.92 是 1698；+7 = 新护栏的 7 条）。
- 契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108** == 基线（**一行未抬**）。
- `verify_ledger_consistency` **28/28**（台账 186 项 = P0×9 / P1×49 / P2×128，
  fixed 174 / wontfix 5 / open 7）。
- 路线②的真机探针（上一批，本轮未重跑）：24/24 判定过，只动探针自己的 3 个子进程。
- 新护栏的**双向变异反证**：拿掉护栏 ⇒ 红；名单里去掉「实时」⇒ 红；
  **把名单扩成全档位** ⇒ 也红（少拦、多拦都抓得住；只测一个方向的护栏等于没有护栏）。

### 3.2 构建（`tools/build.py --both --selftest`）
- 退出码 **0**。两形态各一次无头自检，输出逐字相同：
  `✓ 自检：[SELFTEST] built=15 failed=0 failed_pages=[]`（页面数仍是 15，本版没加页）。
- 前置闸门：`✓ 交付说明存在：docs/DELIVERY_v1.2.93.md` → `✓ 已记录产物校验和 → SHA256SUMS.txt`。
- `SHA256SUMS.txt` 已重写为 v1.2.93：`# 版本: v1.2.93    生成时间: 2026-10-15 16:16:34`；
  两行指纹以该文件为**唯一权威**（onefile 34 918 380 B / onedir 3 540 890 B；
  比 v1.2.92 分别 +1 798 B / +647 B —— 与"只加了一个模块级常量 + 一个小函数 + tick 里
  几行判定"的量级一致，`reserve.py` 因无调用者**没进包**，所以涨幅里没有它）。
- `BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json` 均记 **commit d20d5af，工作树有未提交改动** ——
  本笔的文档与版本钉在构建之后才入库，产物里的 commit 比这次发布的提交早一笔；
  这是流程顺序的事实（交付说明必须先于构建，构建又必须先于实测数字），不是缺陷。
- 快捷方式：`✓ [OK] Description: '烬工具箱 v1.2.92 · 超频与游戏系统优化工具箱' -> '烬工具箱 v1.2.93 · …'；
  其余四项逐字未变`（目标/参数/工作目录/图标没被"顺手改"）。
- 旧产物处置：`dist` 删 1 份（`烬工具箱_old_20261015_161558`），保留份数 `keep=0`；
  `%TEMP%` 删 4 份；合计释放 0.24 GB。

### 3.3 构建之后的产物态核对
- `verify_cli`：**`SUMMARY pass=105 fail=0`**，覆盖面 `实际跑过 3 种形态 = ['源码','产物[onedir]','产物[onefile]']；SKIP 0 项 = []`。
  命令枚举仍是 **16 条**（本版**没有新增命令**）。
- `verify_frozen_bundle`：**`SUMMARY pass=1 fail=0`**（bundle 声明的 20 个模块全在 PYZ 内）。
- `verify_cli_imports_packaged`：懒导入目标 **95 个全覆盖、未覆盖 0**。
- **产物符号核对（取 code object 验符号，双向）**：两形态各 **2 个模块、必须命中的符号 8/8** ——
  `enforce` 的 `unattended_refusal` / `UNATTENDED_FORBIDDEN_PRIORITIES` / `tick` / `PROTECTED`
  与 `corex.panel` 的 4 个（证明"这一版的行为变化真的在产物里"，不是只在仓库里）。
  版本资源两 exe 均 `FileVersion=1.2.93.0 ProductVersion=1.2.93.0`。
- ⚠ **一条"必须缺席"的断言（本版新加）**：`chudong_toolbox.modules.sched.reserve`
  **不在产物里**，脚本对这种情况**直接判红而不是跳过** —— 它没有产品调用者（ISS-183 open），
  PyInstaller 的依赖图就是"从入口可达"。这条缺席断言的作用是让**接线那天它必须翻成
  "必须命中"**，否则"在仓库里"会又一次被说成"用户能用到"（v1.2.91 的 `threads.py` 就是前车之鉴）。
  反向项同批复跑：包里也没有 `thread_label` / `CODE_AMBIGUOUS` 这些被推翻的旧东西。
- `verify_ui_geometry`：**`SUMMARY pass=7 fail=0`**，覆盖面 15 页 / 426 条布局 / 1538 个可见带文本控件；
  侧栏 内容 814px / 视口 820px / 可滚 0px。**边界照实说**：这道闸没有产物分支，
  量的是**源码态面板**，不是 onedir exe 的界面。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. v1.2.92 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.92    生成时间: 2026-10-15 13:05:06
a6a912a173072485b636bc87663a4419fb13a43c9a4427f468741739fb5ad991  dist/烬工具箱.exe   # onefile, 34916582 bytes
1e494d9a5464ede27716e62ecc6d0888ec9aec2ab79b7627a5e28f94b8bba61a  dist/烬工具箱/烬工具箱.exe   # onedir, 3540243 bytes
```

## 6. 已知边界与遗留

1. **本版对"实时"的处理是拒整条规则，不是降级执行**：想同时要那几个核和实时，请走手动路径。
2. **保留域（路线②）仍未接线**（ISS-183）：`modules/sched/reserve.py` 没有产品调用者 ⇒
   **不在产物里**，本版它只是源码与判据（§3.3 会核这条"不在场"）。
3. **`session_active()` 不做**（ISS-186）：如果将来 gamesession / scenes 真的开始写每进程优先级，
   这条要翻，翻之前**重跑那份清点**，不要引用本文件当证据。
4. **进程级快照键仍是 `str(pid)`**（ISS-172 剩下那半条）。
5. **系统级保留核心仍是 blocked**（ISS-177）；`powercfg` 停车单一属主留在电源模块（ISS-184）。
6. **ISS-151 的 `0xC0000409` fast-fail** 仍未查根，本批未新增观测。
7. 强调色次级色管道（ISS-162）、页内密度与命名第二刀（ISS-137）本批未动。
