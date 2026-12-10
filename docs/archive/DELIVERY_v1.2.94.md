# 烬工具箱 v1.2.94 交付说明（2026-10-15）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

一件：**S5 路线②「反向绑核保留域」从"源码入库、用户点不到"变成核心调度台上的一行按钮**
（ISS-183 open→fixed，P2）。

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-183**（P2，本批 fixed） | `modules/sched/reserve.py`（执行器 + 57 条判据 + 真机自进程探针）自 v1.2.93 起**没有产品调用者** ⇒ 不进产物；本版接上 `modules/corex/panel.py` | 核心调度台新增一行三钮：**预览保留域**（只读，算出"哪几个核要从别人手里摘掉、会改写几个进程、硬闸挡掉几个"）、**施加保留域**（写，需管理员 + 确认）、**解除保留域**（按备份逆序回滚）；快照清单新增第三类 `保留域 pid=… phase=… 摘掉=[…]`；「清理已退出」一次清**两个**存储（线程 + 保留域） |

保留的核**不是界面另选一遍**：`_reserved_from_plan()` 取的就是当前那份编译产物选出的
`plan["logicals"]`，且施加前必须与「预览保留域」当时算出的那批核**同一批**——换了方案，
旧计划自动作废。这条闸是 ISS-182（"确认的必须是将下发的那份"）在同一条链上的第二次应用。

## 1. 本笔的范围
- 工作树里另有**另一路会话在途未提交**的 `tests/verify_tests_isolated.py`（已修改）与
  `tests/test_iss151_flake_accounting.py`（未跟踪），本笔**不碰、不代提**。
- `run_all --live` **未跑**（需用户点名）。**本批零真机写**：界面接线只改面板代码，
  判据用假执行器；路线②的真机写证据仍是上一批那次探针（只动探针自己 `Popen` 起的 3 个睡眠子进程）。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick                      # 出包前全套
"$PY" -m unittest tests.test_corex_panel             # 面板判据 41 条（原 28）
"$PY" -m unittest tests.test_sched_reserve           # 执行器判据 57 条（本批未改）
"$PY" tools/build.py --both --selftest               # 双形态构建 + 无头自检
"$PY" tests/verify_cli.py                            # 三形态：源码 + onedir + onefile
"$PY" tests/verify_frozen_bundle.py
"$PY" tests/verify_cli_imports_packaged.py
"$PY" tests/verify_ui_geometry.py
```

真数据只读探针（已入库，随仓库可复跑）：

```
QT_QPA_PLATFORM=windows "$PY" tools/probe_reserve_panel_readonly.py
```

⚠ **变异反证那两份脚本没有入库**，本文件因此**不再给它们的路径**（给了也是悬空引用：
它们躺在本次会话的沙箱目录里，下一个会话打不开）。为什么不入库：它们的工作方式是
**在内存里替换面板源码的某一行**再跑判据，那种补丁与当时的行号/函数体绑死，
入库必然随重构腐烂。可复现的替代描述写在 §3.1 那三条变异各自的"拿掉哪条闸"里 ——
下一个人照那段描述手工把它拿掉、看判据是否变红，就是同一件事。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前的全套
- 单元测试 **Ran 1718 / OK (skipped=1)**（v1.2.93 是 1705；+13 = 面板新增 `TestReservedDomain` 13 条）。
- 面板判据 `tests/test_corex_panel.py` **28 → 41 条**（`Ran 41 ... OK`）：死键全集按钮数从 9 个变
  **12 个**（分母点名，不写"≥N"）、未编译不动、`protected` 传的是 `enforce.PROTECTED` **本人**、
  非管理员不写、同批核不符不写、确认文案含 `[0, 2, 4, 6]` / `1 个进程` / `继承不到` / `逆序回滚`、
  无计划不施加、解除要管理员 + 确认、清单看得见保留域、一次清两个存储。
- **变异反证 9 条全部如期变红，干净态 9/9**（原 6 条 + 保留域 3 条：拿掉"先预览"闸 /
  拿掉管理员闸 / 清理只清一半）。
- 契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108** == 基线（**一行未抬**）。
- `verify_ledger_consistency` **28/28**（台账 186 项 = P0×9 / P1×49 / P2×128，
  fixed 175 / wontfix 5 / open 6）。
- `verify_service_manifest` **32/32**：`EXTRA_WRITE_EVIDENCE["corex"]` 由"两个执行器"改为
  **三个**（`engine` / `threads.pin_main_thread` / `reserve.apply_reserved`）——
  面板新增写口后，这道闸的字段级双向核对若不同步就会红，本轮是**先补登记再构建**。
- `verify_ui_geometry` **`SUMMARY pass=7 fail=0`**：15 页 / 可见带文本控件 **1541**（v1.2.93 是 1538，
  +3 = 这一行三个按钮），无裁字；侧栏 内容 814px / 视口 820px / 可滚 0px（不滚的判据仍然成立）。
- 本轮**抓到两处我自己的工具性问题**（都记在这里，因为它们是会复发的形状）：
  ① 变异脚本 R1 第一版**配错了函数**——补的是 `_reserved_from_plan` 而不是那道"先预览"闸，
  它**不会红**，于是"没有牙"差点被报成"有牙"；是干净态对照 + "红点内容对不对"救的。
  ② 另一份变异脚本的 `except` 把**"变异本身炸了"（`NameError`）也算成抓到红**——
  这正是本仓登记过的门禁假绿形状，改成"炸了不算证据"。

### 3.2 构建（`tools/build.py --both --selftest`）
- 退出码 **0**。两形态各一次无头自检，输出逐字相同：
  `✓ 自检：[SELFTEST] built=15 failed=0 failed_pages=[]`（页面数仍是 15，本版没加页，只在那一页里加了一行）。
- 前置闸门：`✓ 交付说明存在：docs/DELIVERY_v1.2.94.md` → `✓ 已记录产物校验和 → SHA256SUMS.txt`。
  （**顺序事实**：本文件 §0–§3.1 先写完并通过门禁，构建才允许开始；§3.2/§3.3 是构建之后用实测输出回填的。）
- `SHA256SUMS.txt` 已重写为 v1.2.94：`# 版本: v1.2.94    生成时间: 2026-10-15 17:00:35`；
  两行指纹以该文件为**唯一权威**（onefile **34 937 697 B** / onedir **3 560 795 B**；
  比 v1.2.93 分别 **+19 317 B / +19 905 B** —— 与"新增一个 `reserve.py`（475 行）+ 面板一行三钮与它的处理器"
  的量级一致；上一版 `reserve.py` 因为没调用者**没进包**，
  这一版它进了，所以这次涨幅里有它，这正是预期的差别）。
- `BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json` 均记 **commit 1478dbe，工作树有未提交改动** ——
  本笔的代码、文档与版本钉在构建之后才入库，产物里的 commit 比这次发布的提交早一笔；
  这是流程顺序的事实（交付说明必须先于构建，构建又必须先于实测数字），不是缺陷。
- 快捷方式：`✓ [OK] Description: '烬工具箱 v1.2.93 · 超频与游戏系统优化工具箱' -> '烬工具箱 v1.2.94 · …'；
  其余四项逐字未变`（目标/参数/工作目录/图标没被"顺手改"）。
- 旧产物处置：`dist` 删 1 份（`烬工具箱_old_20261015_170002`），留下 0 份（`KEEP_OLD = 0`）；
  `%TEMP%` 删 4 份（pp_work、pp_work_old_1792054802、pp_dist、pp_dist_old_1792054802）；合计释放 0.24 GB。


### 3.3 构建之后的产物态核对
- `verify_cli`：**`SUMMARY pass=105 fail=0`**，覆盖面 `实际跑过 3 种形态 = ['源码','产物[onedir]','产物[onefile]']；SKIP 0 项 = []`。
  命令枚举仍是 **16 条**（顶层 13 + 只读子命令 3，本版**没有新增命令**；面板是 GUI 入口，不占 CLI 面）。
- `verify_frozen_bundle`：**`SUMMARY pass=1 fail=0`**（bundle 声明的 20 个模块全在 PYZ 内）。
- `verify_cli_imports_packaged`：懒导入目标 **95 个全覆盖、未覆盖 0**；阳性对照仍在
  （派生命中 / 幽灵判未覆盖 / 非 panel·engine 不被派生）。
- **产物符号核对（取 code object 验符号，双向）**：两形态各 **3 个模块、必须命中的符号 20/20** ——
  - `modules/sched/reserve`：`apply_reserved` / `preview` / `restore_reserved` / `plan_process` /
    `candidates` / `tracked_reserved` / `prune_dead_reserved` / `MIN_WORKING_CORES` / `LANDING`（9 个）
  - `modules/corex.panel`：`CorexPanel` / `prune_both` / `_reserved_from_plan` / `_admin_only` /
    `_on_reserve_preview` / `_on_reserve_apply` / `_on_reserve_release`（7 个）
  - `modules/sched.enforce`：`unattended_refusal` / `UNATTENDED_FORBIDDEN_PRIORITIES` / `tick` / `PROTECTED`（4 个，**回归项**：v1.2.93 的护栏不能因为本版就掉了）
  版本资源两 exe 均 `FileVersion=1.2.94.0 ProductVersion=1.2.94.0`。
- ⚠ **上一版那条"必须缺席"断言本版已翻**（这是当初设它的目的）：v1.2.93 的脚本把
  `chudong_toolbox.modules.sched.reserve` 放在 `MUST_BE_ABSENT`，理由写的是"接线那天它必须翻成
  必须命中，否则『在仓库里』会又一次被说成『用户能用到』"。本版它进 `NEED`，并且**同时要求面板那三个
  按钮的处理器命中** —— 只证明执行器在包里，证明不了用户点得到。
  缺席面换成了另一条真实的"不该在场"：`enforce` 里**不得出现 `session_active`**（ISS-186 判为 wontfix），
  实测两形态都没有 ⇒ 那条"不做"的决定没有被顺手实现。反向项同批复跑：包里也没有
  `thread_label` / `CODE_AMBIGUOUS`。
- `verify_ui_geometry`：**`SUMMARY pass=7 fail=0`**，覆盖面 15 页 / 426 条布局 / **1541** 个可见带文本控件
  （v1.2.93 是 1538，**+3 = 这一行的三个按钮**，说明新控件真的参与了量测、不是加了就被漏掉），横向裁字 0；
  侧栏 内容 814px / 视口 820px / 可滚 0px，灵敏度对照（窗口压到 500px 高）仍会红。
  **边界照实说**：这道闸没有产物分支，量的是**源码态面板**，不是 onedir exe 的界面。
- `verify_feature_smoke`：**`SUMMARY pass=26 fail=0`**，含 `[PASS] pages_all_built built=15`。
- 出包前全套：`tests/run_all.py --quick` **rc=0**（单元测试 `Ran 1718 / OK (skipped=1)`，
  verify 脚本全 PASS；台账 `28/28`、服务清单 `32/32`、契约棘轮 `R1 0 / R2 391 / R2b 465 / R3 108` 与基线逐字相等）。
- **构建之后同一套再跑一遍：仍然 rc=0**（这一遍 `verify_cli` 的产物分支不再是 SKIP ——
  源码与产物版本终于一致，覆盖面打的是 3 种形态、SKIP 0 项）。
  这不是重复劳动：交付说明里 §3.1 与 §3.2 之间夹着一次构建，构建会覆写 `SHA256SUMS.txt` 与 `dist/`，
  只有第二遍能证明"仓库里绿的"和"发出去的"是同一件事。


### 3.4 真数据只读探针（**假执行器证明不了的那一层**，已入库 `tools/probe_reserve_panel_readonly.py`）
面板那 13 条判据用的是 `_FakeReserve`：它证明"参数照那样传下去"，证明不了三件事 ——
真 `reserve.preview` 在这台机器的**真进程表**上跑不跑通（全撞 `unknown_current` 在假数据上也是绿的）、
**PROTECTED 硬闸在真数据上挡没挡住系统进程**（名单传错看不出来）、
以及**这条只读路径是否真的一步都不写**。所以补了这个探针并**入库**（同 `tools/walk_pages.py`
那类手工工具，不进 `run_all`：它会构造真 `QApplication`、真起 Qt 平台插件，放进套件会让
无人值守的门禁依赖 GUI）：真 panel、真 `planner`、真 `reserve`、真进程枚举，
把 7 个写口（`engine._write_affinity` / `engine.apply` / `engine.apply_compiled` /
`reserve.apply_reserved` / `reserve.restore_reserved` / `reserve._save` /
`threads.pin_main_thread`）全部换成"一调用就抛"。

**结果 `SUMMARY pass=17 fail=0 write_calls=0`，退出码 0**（`QT_QPA_PLATFORM=windows`，`fonts=167`）。
带上分母的实测读数：

- 本机拓扑 **32 个逻辑处理器**，方案下拉 **4 个**可编译对象；挑中的那份（`[内置] 每物理核只留一个线程`）
  编译出 **16 个核**、掩码 `0x55555555`。
- 保留域预览看到 **83 个候选进程 = 会改写 82 + 跳过 1**；**PROTECTED 硬闸当场挡掉 46 个**
  （样本 `csrss.exe` / `dwm.exe` / `explorer.exe`）。跳过的那条是 `unknown_current`
  （读不到当前允许集合 ⇒ 按"无读回即无写"不动它）；`would_strand` **0 个**。
- **82/82 条计划都带着改动前的真值**（`before` 为空的 0 条）⇒ 逆序回滚在这台机器上有依据，不是纸面承诺。
- `_reserve_plan['reserved']` 与编译产物 `logicals` **逐字相等** ⇒ "界面不另算一遍"在真数据上成立。
- 预览框里那段 `—— 保留域计划 ——` 打的**就是那份核**（用户看得见才叫接上了，不是只在 dict 里）。
- 另起一台**没先算计划**的面板点「施加保留域」⇒ 零写入，且状态行是
  `先点「预览编译」并等它给出可用结果` —— 这条特意在 `is_admin=True` 的机器上核过：
  管理员闸是开着的，所以那句拒绝**只能**来自计划闸本身，不是碰巧被另一道闸挡下（否则这条绿灯说明不了任何事）。
- 没有在册记录时点「解除保留域」⇒ 同样零写入。

⚠ **分母为什么会和更早那次不一样**：本批在写这个入库探针之前，先用一份同逻辑的沙箱脚本
跑过一次，那一次读到的是 `92 个候选 / 91 个会改写 / 46 个被挡`。
进程数本来就在动，所以判据写的是 `候选非空`、`计划里没有保护名单上的进程`、
`每条计划都带 before 真值`这类**关系**，没有一个进程数被钉成常量 ——
钉上就等于造一条"换台机器/隔几分钟就红"的假缺陷，那种红会淹掉真红。

**探针自己的桩有没有牙**（这是"零写入"这句话唯一的假绿成因：清单指错名字时桩等于没装）：
另跑一次变异 —— 把真 `preview` 包一层、让它返回前偷偷调一次 `reserve._save`
（异常咽掉，**变异本身炸了不算证据**）⇒ 探针 `fail=3`、`write_calls=1`、
点名 `['reserve._save']`、返回码 1；不包的那次 `fail=0 write_calls=0`。
两个方向都验过，那句"零写入"才是测量而不是祈祷。
- **本机控制台是 GBK**，所以探针在 `PYTHONIOENCODING=gbk` 下又跑了一遍 A/B：
  `rc=0 / SUMMARY pass=17 fail=0`，输出里**没有** `UnicodeEncodeError`。
  第一次跑的是 UTF-8，那条路径就算有非 GBK 字符也不会暴露问题 —— 这正是本仓登记过的
  "崩在打印语句上而不是业务逻辑上"的形状，所以打印字面量里的 `⇒` 已换成 ASCII `->`
  （docstring 里的符号不打印，留着）。


## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. v1.2.93 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.93    生成时间: 2026-10-15 16:16:34
548122c130d178e073ed4c7e42ea935b76218349db02be988cedf63a465ccdee  dist/烬工具箱.exe   # onefile, 34918380 bytes
914fe4e8a330da6fec1fbcd7e532c960793be16bc0a5cb77bd019fd4df73ed64  dist/烬工具箱/烬工具箱.exe   # onedir, 3540890 bytes
```

## 6. 已知边界与遗留

1. **保留域是"全机动作"，界面第一版就按这个形状做**：它不要求选目标进程（复用 `_guard()`
   会把"只影响下拉里选中的那一个"种进用户脑子里）。也因此它的确认框必须自己带清单。
2. **新建的进程继承不到这个限制**——写在确认框里，不是文档里。这是这个功能最容易被误解的地方：
   摘的是"当时存在的每个非保护进程"的允许集合，之后启动的程序拿到的是系统默认全集。
3. **不进自动路径**（`enforce.tick()` 不碰它）：全机改写绝不无人看管重放。判据里有一条
   `TestAutoPathsStayClean` 专门钉住这一点。
4. **pid 复用不写**：施加与解除之间进程若已退出、或进程创建时间对不上 ⇒ 跳过并计入读数，
   不"猜它还是同一个"。
5. **`dry_run` 默认仍是 True**，面板显式传 `False`；判据钉住那个默认值（`inspect.signature`）。
6. **进程级快照键仍是 `str(pid)`**（ISS-172 剩下那半条）。
7. **系统级保留核心仍是 blocked**（ISS-177）；`powercfg` 停车单一属主留在电源模块（ISS-184）；
   `session_active()` 不做（ISS-186）。
8. **ISS-151 的 `0xC0000409` fast-fail** 仍未查根（另一路会话正在做它的判据文件，本批不碰）。
9. 强调色次级色管道（ISS-162）、页内密度与命名第二刀（ISS-137）本批未动。
10. 本机零杀毒（Defender 是被拆除的，不是关闭），故本文件**不写**「已验证无杀软误报」——
    没有能给出这个结论的观测面。
