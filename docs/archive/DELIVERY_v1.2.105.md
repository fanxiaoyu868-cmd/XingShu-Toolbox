# 交付说明 v1.2.105（构建于 2026-10-19 上午；改动做于 10-18 晚）

> 版本：`chudong_toolbox/__init__.py` 的 `__version__ = "1.2.105"`
> 源码提交：`2bc2ee5`（ISS-192 产品修复 + 判据）、`04dd1f3`（补提交号）；本轮台账更正与
> 产物字节门禁随本笔一起进包。**未 bump 前的三笔**（`8c2e229` / `0f0d224` / `e2cdf72` /
> `1bae8ce`）都是门禁与测试面，`tests/` 不打包 ⇒ 产物里没有它们的字节（属预期，同 ISS-154）。

---

## 0. 这一版交付什么（一句话）

**只有一条产品代码修复**：`QTimer.singleShot` 的三处延后回调全部改带 context ——
二参版会把窗口攥在闭包里，窗口析构后回调照样开火，实测抛
`RuntimeError: Internal C++ object (QStackedWidget) already deleted` **且异常是从 Qt
定时器回调的 C++ 帧里逃出来的**（windowed 产物里没人接得住）。其余是台账与门禁。

## 1. 改动点

| 面 | 改动 | 落点 |
|---|---|---|
| 产品（进包） | 首屏切换的延后回调带 context：`singleShot(0, self, lambda: self._switch_page(0, animate=False))` | [core/app.py](file:///<repo-root>/core/app.py) |
| 产品（进包） | SELFTEST 逐页步进的递归回调带 context（两处，同一个窗口对象当 context） | [core/framework/bootstrap.py](file:///<repo-root>/core/framework/bootstrap.py) |
| 判据（不打包） | 新门禁：台账里「已进 / 待进产物」这句话必须与**产物字节**对得上 | [tests/verify_artifact_ledger.py](file:///<repo-root>/tests/verify_artifact_ledger.py)（已入 `run_all` SAFE 清单） |
| 判据（不打包） | ISS-192 的四格真值表 + 形状锁 + 站点点名（8 条） | [tests/test_single_shot_context.py](file:///<repo-root>/tests/test_single_shot_context.py) |
| 台账（不打包） | **18 行假「源码已合入，待进产物」改回「已在产物 v1.2.104」**、2 行判据类改为「不打包属预期」；新登记 ISS-192 / ISS-193；ISS-151 补出路① 实测推进 | `ISSUES.md` / `STATUS.md` / `AGENTS.md` |

## 2. 用户可见的变化

- 正常启动**看不出任何差别**：首屏仍然切到第 0 页，SELFTEST 仍然逐页走完。
- 变化只在"窗口已经不该存在了"的那一刻：以前会往已析构的控件上开火（抛异常），
  现在 Qt 在 context 析构时直接取消这次回调。
- 无新增界面、无配置键变化、无系统写入路径变化。

## 3. 构建与产物读数

v1.2.105 双形态重建（`tools/build.py --both --selftest`，构建日志逐行摘自现场）：

| 项 | onedir（默认分发形态） | onefile |
|---|---|---|
| PyInstaller | 完成（退出码 0） | 完成（退出码 0） |
| 无头自检 | `built=15 failed=0 failed_pages=[]` | `built=15 failed=0 failed_pages=[]` |
| 部署 | `dist/烬工具箱/` | `dist/烬工具箱.exe` |
| 体积 | 3,577,109 B（3.4 MiB） | 34,925,370 B（33.3 MiB） |
| `--version` 实测 | `烬工具箱 v1.2.105（冻结版）` | `烬工具箱 v1.2.105（冻结版）` |
| BUILD_INFO | `version=1.2.105 head=04dd1f3 dirty=True` | 同左 |

* `dirty=True` 是**预期形状**：构建发生在版本提交之前，工作树里正是本笔未提交的文档与门禁；
  本笔提交后 HEAD 即 `04dd1f3` 之后的一笔。
* 交付闸：`✓ 交付说明存在：docs/DELIVERY_v1.2.105.md`（没有这份文档构建会拒绝出包）。
* `SHA256SUMS.txt` 由构建脚本在部署后重写，是 SHA 的唯一权威来源：
  onefile `83e29f878791e9e56f683d768fed5afbfc10f803732cb1ab66114b7907f2e561`、
  onedir `8b3a2772ebf4e6f92f8225386235aa03e5611bd01d7732ac50351187ad35d776`。
* 桌面快捷方式：`Description` 从 `烬工具箱 v1.2.104 · …` 改成 `v1.2.105 · …`，
  **其余四项（Target/WorkingFolder/Icon/Hotkey）逐字未变**，Target 仍指向
  `dist\烬工具箱\烬工具箱.exe`（onedir 是默认形态）。

### 3.1 「修复真进包」不靠叙述：逐模块字节签名

`tests/verify_artifact_ledger.py` 在构建后实测：

```
[PASS] PYZ 解出 211 个包内模块，与当前源码同构 211、不同构 0
[FAIL] 声称「待进产物」的行，点名文件确实还没同构（1 行） — ISS-192→['core/app.py', 'core/framework/bootstrap.py']
```

第二行**是预期的红**：它在催台账改口。把 ISS-192 转成「已进产物 v1.2.105」并把
`PENDING_ALLOWED` 清空后，门禁 `SUMMARY pass=7 fail=0 skip=0`，`--positive` 两条也全过（点名变红 + 逐字节还原）；
**构建后最终树另跑一次全套**：单元 `Ran 1804 / OK (skipped=1)`、verify 全 PASS（含本条门禁）、rc=0。
这条链的顺序值得记：**先构建 → 让门禁证明"同构 211/211" → 再改台账**，
反过来（先写"已进产物"再构建）就又是 ISS-145 那一族的复发。

## 4. 验证方式与命令（除构建外均已跑）

```bash
PY="python"
cd <repo-root>
"$PY" tests/run_all.py --quick                       # 单元 + SAFE 门禁
"$PY" tests/test_single_shot_context.py              # ISS-192 真值表 8 条
"$PY" tests/verify_artifact_ledger.py                # 台账声明 ↔ 产物字节
"$PY" tests/verify_artifact_ledger.py --positive     # 阳性对照（点名变红 + 逐字节还原）
"$PY" tests/verify_ledger_consistency.py --positive  # 台账三组对照
```

**实测读数（构建前那一次全套，最终树另见 §3）**

| 项 | 读数 |
|---|---|
| `run_all --quick`（**构建前那棵树**，已含新增的 8 条单测） | 单元 `Ran 1804 / OK (skipped=1)`，单元 PASS + verify 全 PASS、rc=0 |
| `verify_artifact_ledger` | `SUMMARY pass=7 fail=0 skip=0`（改台账**前**是 `pass=5 fail=2`，两条红各点名 20 行假话——先红后改） |
| `--positive` | 点名变红 + 逐字节还原 PASS |
| ISS-192 变异反证 | 3/3（M1/M2 各把一处退回二参 ⇒ 形状锁 + 站点点名双红；M3 弄瞎采集器 ⇒ 只有阳性对照红） |
| `verify_tests_isolated` | `SUMMARY pass=80 fail=0 flake=0`（新判据文件自动进射程） |
| 棘轮 | R1 0 / R2 391 / R2b 465 / R3 108，**一行未抬** |
| `--live` | **未跑**；本轮零系统写入 |

## 5. 这一轮真正的收获不是那条修复，是两把量具

1. **`compile()` 会继承调用方 frame 的 `__future__` 标记**。判据文件顶部写了
   `from __future__ import annotations`，于是"当前源码"那一侧被编成不求值注解，而产物
   那侧是求值的 ⇒ 凭空多出 3 个假 DIFF。两份各自稳定却互相矛盾的实现，差的就是这一面。
   量具必须 `dont_inherit=True`，并把"f 参标记继承会改变字节码"做成自检格。
2. **`repr(frozenset)` 的元素顺序随进程哈希种子变**。第一版把它直接塞进签名，于是 DIFF
   数在 8/7/5 之间跳，三次跑出三个结论，差点被拿去指控 5 个自 v1.2.104 之后根本没改过的
   文件。修法：frozenset 常量排序后再比 + 自检格「两种书写顺序必须同签名」。
3. **ISS-145（2026-10-11）当年写的"要根治需要一条门禁"没建**，于是同一条病从 4 行长到
   18 行。本轮建了（`verify_artifact_ledger`），并加了一条它当时没想到的锁：**声称
   「已在产物」只能核存在性，不能核同构** —— 今天的源码比当时新，不等于那句话是假话
   （第一版就在这误红过 ISS-149）。

## 6. 已知限制（别当成"都查清了"）

1. **ISS-151 的 fast-fail 根因仍未定位**。本轮把它那句「只在扫描上下文里发作」否证成
   样本错觉（单独重跑 174 次崩 3 次），并带分母排除了六个候选（活线程 / 活 QThread /
   泄漏窗口数 / 事件循环次数 / CPU 负载 / 收尾停表），但 gate 级历史率与 standalone 率之间
   **约一个数量级的差额没有解释**。再往下需要 native 插桩（本机 WER 静默，要开
   LocalDumps 属系统改动，需用户点名）或约 30 轮满套件。
2. **台账的「已进产物 vX」只核到"文件在包里"这一级**，不是"那一版的修复代码在包里"——
   要做后者需要 per-行的取证符号表（本轮未建，`PENDING_ALLOWED` 只锁住了反方向）。
3. `verify_ui_geometry` / `walk_pages` 仍**没有产物分支**（只在源码树量），所以
   "打包后界面变了没"这类问题它们看不见。
4. ISS-177 仍 blocked（系统级保留核心没有文档化写出口，本机三个写 API 实测缺席）。
5. 音频那 7 张卡挂在「系统优化 → 性能与内存」是**在侧栏不滚动这条不变量之下**做的取舍，
   不是恢复了独立音频页。
