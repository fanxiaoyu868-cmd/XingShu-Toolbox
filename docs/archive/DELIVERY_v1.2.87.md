# 交付说明 v1.2.87（2026-10-12）

> 指纹权威：仓库根 `SHA256SUMS.txt`。数量一律引命令输出，不手抄。

## 1. 这一版装了什么

两笔，都来自「审视底层代码」的第三批逐行审计（本批读了 `core/registry.py`、
`core/result.py`、`core/paths.py`、`core/fsutil.py`；`cpu_topology.py` 与
`core/framework/*` 留给下一批）。

### ISS-153（P1）：子键枚举没有三态，`tcp_tweak` 因此在读不到时报成功

`core/registry.list_subkeys()` 的 `except OSError: pass` 把三种事实折成同一个 `[]`。
本机实测（**全程只读**，没有任何注册表写入）：

| 目标 | `list_subkeys` 返回 | `winreg` 直接开的真错误 |
|---|---|---|
| `SYSTEM\...\Tcpip\Parameters\Interfaces` | 87 条 | OpenKey OK，EnumKey 计数 87 |
| `SYSTEM\...\JinToolboxNoSuchKey2026` | `[]` | `FileNotFoundError`，`winerror=2` |
| `SECURITY` | `[]` | `PermissionError`，`winerror=5`（拒绝访问） |

危害在这句的形状里：`ok = True` → `for guid in list_subkeys(...)` → 逐项 `ok &= write_value(...)`
→ `return ok`。枚举失败时循环体一次都不执行 ⇒ 返回 True。而 `tcp_tweak` 的返回值喂三张脸：

- `modules/network/panel.py:708` 的「TCP 低延迟优化」按钮，
- `modules/gamesession/engine.py:482` 的进游戏自动应用，
- **`modules/tweaks/restore_all.py:132` 的一键恢复** —— 报「已恢复」而系统没被碰，
  比报「已应用」更疼，因为用户以为退路还在。

**根因是 ISS-059 那一族的另一半**：2026-10 那次给"值"补了三态 `probe_value`，
"子键"这一半一直没补 —— 同一个洞，另一扇门。

**本机现实性（不把理论风险写成事故）**：这台机器 Interfaces 能正常读 ⇒ **当前无在产故障**；
而且本机 UAC 全局关闭（`EnableLUA=0`），造不出标准用户上下文，所以 `winerror=5` 那条分支
只有「SECURITY 的只读实测 + 测试里的打桩」两级证据，**不写成"实机踩过"**。

修法（口径全部沿用本仓既有做法，不另立一套）：

1. `enumerate_subkeys(key, subkey) -> (status, names)`，`status` ∈ `ok/missing/error`，
   判据与 `probe_value` 逐字对齐（拿不到 `winerror` 一律保守判 `error`）；
   **枚举中途失败时 `names` 强制为空** —— 半截清单比没有清单更危险，调用方会把它当全体。
2. `list_subkeys` 降为 `enumerate_subkeys(...)[1]` 的薄壳：签名与宽松语义一字不改
   （历史调用方依赖"失败也给个列表"），于是**枚举实现全仓只剩一份**。
3. `tcp_tweak` 应用与回切**两个方向**都在 `status != "ok"` 时 `logger.warning` + `return False`，
   与它原有"备份失败就拒"那条分支同一种处理。

### ISS-154（P2）：交付门禁绿了 7/7，却因为接力退出码的一行崩成红的

`tests/verify_ui_geometry.py` 在 offscreen 平台量不到字体（量的是替身字形），于是带
`QT_QPA_PLATFORM=windows` 重新 exec 自己，再用 `os._exit(r.returncode)` 结束。
本机实测 `os._exit` 的可接受范围是 C `int`：

| 传入 | 结果 |
|---|---|
| `2147483647` | 正常 |
| `2147483648` | `OverflowError: Python int too large to convert to C int` |
| `3221226505`（`0xC0000409`） | 同上 |

Windows 上 Python 把子进程的**无符号**退出码原样交回 ⇒ 子进程一以 NTSTATUS 结束
（Qt 拆除阶段 fast-fail，ISS-081/ISS-151 同族），这一行就当场炸。现场：

```
[PASS] 侧栏导航… / [PASS] 灵敏度对照…
SUMMARY pass=7 fail=0
stderr: File "…/tests/verify_ui_geometry.py", line 267, in main
stderr:     os._exit(r.returncode)
stderr: OverflowError: Python int too large to convert to C int
[FAIL] verify_ui_geometry.py (exit=1)
```

⇒ **七条判据全绿、结论已经打在 stdout 上，交付门禁却因为一句接力假红**（单独跑 5 次不复现，
只在满套件上下文出现；我先按门禁的方式复跑子进程 5 次、再插桩量 `returncode` 才定位到接力行）。
这是同族的第三次：ISS-143（自检摘要挡住退出码）、ISS-081（walk_pages 结论已打印却死在拆除）、
本条（把别人的退出码交给自己时炸）—— 三次都是**结论正确、收尾接力不可靠**。

修法：纯函数 `_relay_code(code)` —— 折进 C `int`、**折出来是 0 必须顶成 1**（崩了绝不能变成
PASS）、非整数（含 `bool`，`True == 1` 会骗过数值比较）一律按失败处理；被折叠时打一行说明，
不把"码被动过手脚"留给读者猜。

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新回归（枚举三态） | `"$PY" -m unittest tests.test_subkeys_tristate` | **13/13 OK**；落点那几条全程 mock，**不碰真注册表** |
| 新回归（退出码接力） | `"$PY" -m unittest tests.test_exit_code_relay` | **8/8 OK**；e2e 真起子进程交出 `1073742857`、无 traceback |
| 射程 | 同上 `[den]` 行 | 枚举棘轮扫 **227 个产品 `.py`**（基线站点 2 处）；接力扫描扫 **337 个 `.py`**、要求 ≥300 |
| 不变量 | 706 个取值（含 700 个随机越界） | 破坏"在范围内 + 非零守恒"的 **0 个** |
| 全套 | `"$PY" tests/run_all.py --quick` | rc=0，`Ran 1288 tests / OK (skipped=1)`，verify 脚本全 PASS |
| 被改的那个门禁 | `"$PY" tests/verify_ui_geometry.py` | **7/7 rc=0** |
| 契约棘轮 | `"$PY" tests/verify_result_contract.py` | R1 0 / R2 394 / R2b 468 / R3 109 **全等于基线** |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | 26/26（154 项 = P0×9 / P1×45 / P2×100，fixed 148 / wontfix 3 / open 3） |
| 反证 ISS-153 | 独立脚本，`PYTHONDONTWRITEBYTECODE=1`，跑完逐文件 SHA256 还原 | **6 变异 6 抓**：退回宽松口（红 6 条，含两条正向对照）、枚举失败折成"成功且为空"、missing 折成 error、中途失败交半截清单、状态函数改沉默、扫描器弄瞎 |
| 反证 ISS-154 | 同上 | **6 变异 6 抓**：接回裸 `os._exit(r.returncode)`、归一化退化成永远返回 1、去掉"0 顶成 1"、去掉 bool 前置判断、弄瞎扫描器、取消合法写法豁免 |

**反证逼出来的两处我自己的错，都留在账上**：

1. ISS-153 的第一版判据**根本没测"中途失败交出半截清单"** —— 是 M4 那档变异没被抓住才暴露的。
   补了打桩用例（前两项成功、第三项抛 `winerror=5`）后 M4 才红得起来。
2. ISS-154 的 N5 档第一次跑**红的是 0 条**：把扫描器弄瞎后 `hits=[]`，`assertEqual(hits, [])`
   反而恒绿，而阳性对照因为**另写了一份解析逻辑**照样通过。 ⇒ 扫描与对照合并成同一个纯函数
   `_bare_relay_sites`，并给扫描加射程断言；合并后 N5（弄瞎）与 N6（过度报告）各红在对照上。
   这是本仓那条「新判据第一次不红，先怀疑它是空的」的第五次兑现。

## 3. 交付形态与指纹

双形态已重建部署：`tools/build.py --both --selftest` **rc=0**，两形态自检都是
`[SELFTEST] built=14 failed=0 failed_pages=[]`；快捷方式 Description
`烬工具箱 v1.2.86 · …` → `烬工具箱 v1.2.87 · …`，其余四项逐字未变；`%TEMP%` 构建临时目录清掉 4 份、释放 0.33 GB。

### ⚠ 本笔交付没有二进制回滚点（不是我做的，但影响的是我这次交付）

另一路会话把 `tools/build.py` 的 `KEEP_OLD` 从 `1` 改成 `0`（注释写「2026-10-12 用户确认改为 0」、
`mtime 12:40`，**未提交**，我没有碰它、也没有把它卷进我的任何提交 —— 三次提交都走
`git commit --only <显式 pathspec>`）。但**构建读的是工作树**，所以我这次构建照 `keep=0` 执行，
日志明写：`旧产物处置：dist 删 2 份（烬工具箱_old_20261012_132623、烬工具箱_old_20261012_122202），
留下 0 份` ⇒ **`dist/` 里现在没有 v1.2.86 的二进制了**，包括我自己上一轮留的回滚点。
回滚因此只剩一条路：`git revert` 相应提交后重新构建。这件事得由你拍板是否要把 `KEEP_OLD` 改回 1，
我不会去动别人在途的改动。

### 元信息与脏标记

`dist/BUILD_INFO-*.json` 两份都是 `git_head = 098fcc5`（含本笔全部源码、测试与文档的提交）、
`version = 1.2.87`。`dirty=true` 本轮有**两个**成因，与 v1.2.86 只剩一个不同：
① 构建自身改写 `SHA256SUMS.txt`；② 上面那条**另一路会话在途未提交的 `tools/build.py`**。
产品代码面是完整的：`098fcc5` 已包含本笔全部 `core/` 与 `modules/` 改动。

### 字节码核对（不只看叙述）

两条产物路径各自从 PYZ 取 code 对象、按函数名递归收集 `co_names`/`co_consts`：

| 检查项 | onefile | onedir |
|---|---|---|
| `core.registry` 里有 `enumerate_subkeys` | 是 | 是 |
| 其 `co_names` 含 `OpenKey` + `EnumKey`（枚举实现真的在这） | 是 | 是 |
| `list_subkeys` 是薄壳 | `co_names = ['enumerate_subkeys']`（不碰 OpenKey/EnumKey） | 同 |
| `'ok' / 'missing' / 'error'` 三个字面量都在枚举函数里 | 是 | 是 |
| `optimizer.tcp_tweak` 用三态、不再用宽松口 | `enumerate_subkeys=True, list_subkeys=False` | 同 |
| `optimizer.tcp_tweak_status` 同上 | 是 | 是 |

**预期不在产物里的一条**：ISS-154 修的 `_relay_code` 在 `tests/verify_ui_geometry.py`，
`tests/` 不打包 ⇒ 产物里没有它是**正确**的，不是缺失（写出来是因为"产物里查不到"这种读数
很容易被误当成漏交付）。

### 产物层回归

- ISS-143（自检退出不再被 stdio 拦住）未回退：两条路径 × 三种 stdio 共 **6/6 rc=0**，
  onedir 1.7~1.8 s、onefile 2.7~2.8 s，`redirect`/`detached` 两种都打出
  `[SELFTEST] built=14 failed=0 failed_pages=[]`。
- 体积：onefile `dist/烬工具箱.exe` 34,826,781 B、onedir 的 `烬工具箱.exe` 3,449,573 B。
  与 v1.2.86 的 34,824,584 B 相比 onefile **+2,197 B**（本笔只加了一个函数与两处调用改动，
  量级对得上）；**onedir 整目录无法对比** —— 上一版目录已按上面的保留策略被删。
- 指纹：`SHA256SUMS.txt` 头部 `# 版本: v1.2.87 生成时间: 2026-10-12 13:26:55`，
  两条 SHA 现场复算 **MATCH**（解析口径同 v1.2.86：`^([0-9a-f]{64})\s+(\S+)`，行尾备注不参与）。

## 4. 未覆盖与后续项

- **两处宽松口按基线留着**（棘轮只许减）：`gpu_registry.enumerate_gpus`、
  `services/panel._enum_services`。它们的失效表现是"界面显示没有显卡 / 没有服务"，
  不是假成功，但同样是把"读不到"当成"没有"。
- `tcp_tweak_status` 返回 bool，读不到时卡片标签仍是「未优化」——要等卡片支持三态
  （同 ISS-059 的 `reg_state`）才改得对。本笔**刻意不动卡片契约**。
- 接力棘轮看不见的形状：`code = r.returncode; os._exit(code)` 经变量中转的裸接力 ——
  而那正是修好后的正确写法，堵它要做数据流分析，不值，已写在判据 docstring 里。
- 本批**查出但没在本笔修**的一处（下一批第一条）：`core/framework/cli.py:88` 在同文件
  已经 `from ..result import CORE_KEYS`（第 34 行）的情况下，又抄了一份私有
  `_CORE_KEYS = ("ok", "msg", "noop")`，且 `_result_of()` 用的是抄的那份、
  第 362 行用的是正品 —— 两份过滤集合会漂，漂的表现正是 ISS-070 记录过的那个形状
  （`extra` 里混进核心键 ⇒ `Result.as_dict()` 抛 `ResultError` ⇒ CLI `rc=1`、stdout 空）。
  现有回归只钉了正品（`set(CORE_KEYS) == {"ok","msg","noop"}`），抄的那份没人看。
  本批没顺手改是因为它属于 ISS-150 同一条「口径只许一份」，我要单独一轮把它收干净
  （含 AST 判据钉"不得再有私有副本"），而不是塞进这批混合改动里。
  **【已收口 · 2026-10-13，ISS-156】**私有副本已删、过滤实现收成 `core/result.py::strip_core`
  一处、`cli.py` 六处 `extra=` 全走它；上面预告的 AST 判据确实建起来了（另加站点分类与
  端到端假引擎）。原文照留不改写历史，只在此加指针 —— 该轮还多查出**四处 `extra=<整个 dict>`
  完全没过滤**，以及另一路会话已把 ISS-155 这个编号用掉、故本条让号为 156。
  该笔**刻意未构建**（工作树里有另一路会话在途未提交的文件），随下一次干净构建进包。
- 本批**没查出问题**的两处也如实记：`core/paths.py` 的 `_ENV_FALLBACKS` 我先误判成死表，
  回磁盘重读后确认第 162 行在用、`env_dir` 的兜底落点对（**教训：结论出手前先重读源码，
  别按几分钟前的屏幕快照写**）；`core/fsutil.py` 30 行无问题
  （读不到属性按"是链接"处理，与 ISS-108 的修复口径一致）。
- `core/cpu_topology.py` 与 `core/framework/*`（含 779 行的 `cli.py`）仍未逐行。

## 5. 回滚

**代码**：`git revert 098fcc5 a5c4045` 可回到 v1.2.86 的源码状态，再 `tools/build.py --both --selftest` 重建。
**二进制**：没有可回退的旧副本 —— 上一版的 `dist/烬工具箱_old_*` 已按另一路会话**未提交**的
`KEEP_OLD = 0` 被本次构建删掉（详见 §3）。要恢复 v1.2.86 的字节只能 checkout 到 `cb72140`
之后重新构建，而重建产物与当时 `SHA256SUMS.txt` 记的两条 SHA 不会逐字节相同
（PyInstaller 的时间戳与临时路径参与决定，属固有性质，不是丢了东西）。
