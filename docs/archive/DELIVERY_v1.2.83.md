# 交付说明 v1.2.83（2026-10-11）

> 指纹权威：仓库根 `SHA256SUMS.txt`（本文件不抄 SHA/字节数，抄了必滞后 —— `AGENTS.md §6`）。
> 单测/门禁数量一律引命令输出。

## 1. 这一版装了什么

一笔产品代码修复 + 两处判据与文档收口，全部来自 2026-10-10 那份给 Claude 的诊断交接包（**修复与交付落在 10-11**：本会话跨了天，先按 `date` 校准再写台账 —— 这条纪律源自 ISS-095）。
共同形状是「**全套判据绿，但事实是错的**」，其中第一条只有真跑产物才看得见。

### 1.1 ISS-143（P1，产品代码）：无头自检的退出码排在 stdio 后面

`core/framework/bootstrap.py` 的自检收尾原本是这三句排在 `os._exit()` 之前：
`print(..., file=sys.stderr, flush=True)` → `sys.stdout.flush()` → `sys.stderr.flush()`。
windowed 打包在**不重定向**的启动方式下 `sys.stdout` / `sys.stderr` 都可能是 `None`，
任一句抛 `RuntimeError: lost sys.stdout` 就**既不退出也丢掉退出码**。

三态实测（同一个 onedir 产物、同一份 env `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1`）：

| 启动方式 | 修复前 | 关键取证 |
|---|---|---|
| stdout/stderr → 文件 | rc=0，1.8~2.0 s | 摘要进了文件 |
| 继承父进程 stdio | **20~25 s 不退出，必须 kill** | `jin.log` 里**有** `SELFTEST summary: built=14 failed=0` |
| `DETACHED_PROCESS`（无句柄） | **同样不退出** | 同上 |

后两行是本条的重点：日志证明代码**走到了**收尾分支，死在它后面那三句 stdio 上 ——
**不是"自检没跑完"，是"跑完了退不出来"**。把结论下到位要靠另一层的证据，
只看"进程还活着"会误诊成懒加载卡住。

**为什么二十几轮交付都没抓到**：`tools/build.py::run_selftest` 用 `capture_output=True`，
恰好永远给得到管道 ⇒ 交付门禁结构性看不见这个洞；而 `AGENTS.md §5` / `HANDOFF.md §1`
写的「手敲命令」照做就会撞上，历史上还被记成「windowed bootloader 的良性 RC 怪癖」，
把真因掩盖成了环境噪声。**这是「门禁绿 ≠ 门禁量了」的第 N 次兑现**（同 ISS-138/139）。

修法：抽 `_emit_selftest_summary(built, failed) -> int` —— 逐条流 `try`、为 `None` 就跳过、
写失败用 `logger.warning` **留痕**（不静默吞，所以 R3 仍是 109，**没抬基线**），
退出码由该函数返回，`os._exit()` 单出口调用。顺带把误导字段 `pages=`（打印的其实是失败页列表）
改成 `failed_pages=`。

### 1.2 ISS-142（P2，判据有洞）：`assertIn` 把「版本号出现过」当成了「自称是对的」

`test_version_consistent_across_docs` 只要求当前版本号在四份文档里出现过；而 `AGENTS.md:19`
是一行超长变更史，行首自称 `v1.2.79`、行尾这些年陆续追加了 80/81/82 ⇒ 落后三个版本而全套绿。
新增 `test_no_stale_self_declared_current_version`：扫四份文档的**自称式**声明逐条对齐
`__version__`，并带三层防空转 —— 分母断言（`total >= 2`）、阳性对照（过期样本必须被扫出）、
反向对照（散文「当前版本不得过期」与小节标题「## 当前版本」不算声明）。
**先红后修**：新判据第一次跑就红在 `AGENTS.md:19`（`First differing element '1.2.79' vs '1.2.82'`），
确认有牙才把那一行改对。

### 1.3 ISS-145（P2，账会骗人）

改状态字段时做批量替换，多改了四条 —— 回滚并比对 HEAD 才看清 **ISS-105/106/107/108 四行本来就还写着「源码已合入，待进产物」**，而它们对应的产品代码早已随 v1.2.78 进包、此后又重建过五轮。**不靠叙述下结论**：用 `CArchiveReader` 打开 v1.2.83 的 onefile，从 PYZ 取出对应模块的 code 对象，递归收集 `co_names` / `co_consts` 逐条取证 —— ISS-105 `set_config`、ISS-107 `start_game_optimize_boot` + `game_optimize_on_boot`、ISS-108 `is_reparse_point` + `lstat` + `st_file_attributes`、ISS-106 `inFontUcs4` 全部命中。（第一版探针把落点猜成 `modules.dashboard.net_latency`、拿 `QChar`/`horizontalAdvance` 去查，于是报「取证不到」—— **那是探针的错，不是产物的错**；回源码定位到 `modules/dashboard/panel.py` 才命中。）

**遗留（未修）**：台账状态字段没有任何判据核对「这条是否真进了产物」，本次靠人眼 + 一次性脚本抓出。根治要一条门禁：状态写「已进产物」的条目其符号必须能在当前产物 PYZ 里命中，写「待进产物」的条目反向核对（产物里已命中却仍标待进 ⇒ 红）。已列入 §4。

### 1.4 ISS-144（P2，过期事实）：三处文档「现行陈述」与代码不符

`README.md` 的功能架构表还在用 ISS-136 重排**之前**的组名（与唯一事实源
`core/framework/registry.py:27-34` 逐条不符）；`HANDOFF.md` 抄着「单测 847/847」；
`STATUS.md` 同一行里既写 `open 2` 又留着旧句子「open 已归零」。
三处按现行事实对齐，数字一律改成命令指针（不在第二份文档抄数）。
**历史交付说明 `docs/DELIVERY_v*.md` 与 `ACCEPTANCE_*.md` 一律不改** —— 那是当时版本的真实状态。

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新回归（含端到端） | `"$PY" -m unittest test_selftest_exit` | **7/7 OK**；其中端到端那条真起 Qt 子进程、把两条流置 `None`，必须在 60 s 内 0 退出 |
| 反证 | 把旧形状原地装回再跑端到端 | **变红**（rc=1，实测 120 s 未退出）；变异文件按 SHA256 校验还原，全程 `PYTHONDONTWRITEBYTECODE=1` 防等长同秒还原骗过 pyc |
| 全套 | `"$PY" tests/run_all.py --quick` | rc=0，`Ran 1221 tests / OK (skipped=1)`，31 个 SAFE verify 全 PASS、0 FAIL |
| 契约棘轮 | `"$PY" tests/verify_result_contract.py` | R1 违规 0；R2 = 基线 394；R2b = 基线 468；R3 = 基线 109 ⇒ **没抬基线** |
| 隔离闸射程 | `"$PY" tests/verify_tests_isolated.py` | 现场枚举**自动把新文件纳入**（`[PASS] tests/test_selftest_exit.py 通过`），逐文件 51 条、`SUMMARY pass 51 → 52`；真实用户数据目录前后逐字节不变 |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | 26/26（台账 144 项 = P0×9 / P1×43 / P2×92，fixed 139 / wontfix 3 / open 2；未入库 .py 扫 1 个且为 LF） |
| 双形态构建 + 自检 | `"$PY" tools/build.py --both --selftest` | rc=0；两形态自检均 `[SELFTEST] built=14 failed=0 failed_pages=[]`；交付说明存在性门禁通过；快捷方式 Description 由 v1.2.82 → v1.2.83，其余四项逐字未变 |
| **产物级**：不重定向 stdio 也能退出 | 两种形态 × 三种启动方式（重定向文件 / 继承父 stdio / `DETACHED_PROCESS`），两条流不可用的场景以 `jin.log` 是否出现 `SELFTEST summary` 判定「走到了收尾分支」 | **6/6 全部 rc=0**，onedir 约 2.0 s、onefile 约 2.8~3.0 s；修复前同样的六条里有 4 条 20~25 s 不退出必须 kill ⇒ **这是本笔的收口证明** |

## 3. 交付形态与指纹

双形态均已重建并部署：`dist/烬工具箱/`（onedir，默认交付形态，桌面快捷方式指向它）与 `dist/烬工具箱.exe`（onefile）。**SHA 一律见仓库根 `SHA256SUMS.txt`，本文件不抄**（重建即变，手抄必滞后 —— `AGENTS.md §6`）。构建元信息在 `dist/BUILD_INFO-onedir.json` / `BUILD_INFO-onefile.json`：本笔刻意**先提交源码与文档、再构建**，因此 `BUILD_INFO.git_head` 指向**已包含本笔全部源码与文档**的提交（见本节末的实测值），而不是像 R-9 那样指向一个「缺少本次改动」的提交。但 `dirty` 仍为 `true`：构建脚本按 `git status --porcelain` 判脏，会把两处**与源码无关**的项也算进去 —— 未入库的 `handoff/` 导出目录，以及构建自己即将改写的 `SHA256SUMS.txt`。剩下的问题因此变成「`dirty` 这个布尔分不出『源码有改动』和『树上有个导出目录』」，要根治得分别报 `source_dirty` / `untracked_present`（已列入 §4 后续项）。旧目录由构建脚本自动改名为 `dist/烬工具箱_old_<时间戳>` 作回滚点。

## 4. 未覆盖与边界

- **不重定向 stdio 的挂起路径已在源码态证死**；产物级复测在 §3 落实。
- `run_all --quick` 的 `test_exit_chain` 仍有 **0xC0000409 间歇崩**（今天 4 次全套 = 3 绿 1 红，
  单跑 5/5 绿）—— 与本笔无关，已在交接包登记为观察项，**未修**。
- **新增后续项（ISS-145 遗留）**：需要一条「台账进包状态 ⇄ 产物 PYZ 取证」的门禁，否则这类过期断言还会再长出来。
- ISS-143 的机制解释限定在「windowed + 未重定向」这一档；`DETACHED_PROCESS` 下
  Qt/事件循环是否还有别的退出阻碍，本笔没单独切分。

## 5. 回滚

`git revert e737283`（源码笔）+ 本笔发布提交即可回到 v1.2.82 的字节；
`dist/烬工具箱_old_<时间戳>` 是构建脚本自动留下的上一版目录，可直接回退。
