# 交付说明 v1.2.88（2026-10-13）

> 本版两笔入库：`5ba7fb3`（KEEP_OLD 1→0，代 10-12 另一路会话落地、用户当天确认）与
> `4aea557`（另一路会话的 T2 收口 + T4 落地）。**产品代码改动本版只有一笔**：
> `41f0010` —— 转接清单 T3，power / services 两个面板的 apply 入口切到 F6 固定管线（ISS-127 收口）。

## 1. 这一版装了什么

### ISS-127（P2）：两个面板绕过 F6 管线，部分失败保留已改状态

三期已把三资源族（power / network / services）迁入 F6 固定管线（全有或全无 + 失败逆序回滚 +
读回校验 + 审计 + dry-run），但**面板入口仍是旧的并行直调**：

- `modules/power/panel.py:493`：`run_task(unlock_engine.unlock, …)`
- `modules/services/panel.py:317`：`r = svc_backend.apply_group(n)`

两者都不经管线。中途某步失败时**已写项保留**，用户处在一个「有些改了、有些没改」的状态，
面板只报一句 msg；services 更彻底 —— 旧 `apply_group` 连 `WriteTxn` 都不走，无审计。
属正确性 / 可解释性盲区，P2。

**本笔改动**：两族 apply 入口分别切到 `run_unlock_operation`（power）与
`run_group_operation`（services），并新增 `tests/test_panel_f6_switch.py`（9 项判据）。

**两处按面板现状注入的参数**：

- `admin_ok=is_admin()` —— power 面板本来就自查管理员并**真弹过确认**，故
  `confirm=lambda: True` 恒真（不双重弹窗）；
- services 面板**本就没有确认弹窗**，`confirm=lambda: True` 的语义是「按钮点击即确认」，
  保持了默认行为。

**如实申报的两处行为变化**（合并前请知悉）：

1. services 切过去会**新增审计记录** —— 旧路径不经 `WriteTxn`。裁决为接受：
   审计可见性正是 F6 的目的，不用 `audit=lambda: True` 假抑制。
2. services 的 `confirm=lambda: True` 弱于 power 的显式弹窗 —— 建议后续补一个真确认框。

**刻意不切 network**：`master_optimize` 是 8+1 步（DNS 刷新 / netsh / FastOpen / 网卡），
而 F6 操作只覆盖 5 个注册表族，直切会**静默缩减功能**，违背「默认行为不变」底线。
network 留作后续单独评估。

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新回归（面板切换） | `"$PY" -m unittest tests.test_panel_f6_switch` | **9/9 OK**；静态接线核对 + 假 self 捕获 `run_task` 实参，**不碰真实系统** |
| 阳性对照 | 只 `git checkout` 还原两个面板、保留新测试 | **6/9 变红**（判据有牙）；重新应用后 9/9 回绿 |
| 搁置 4 天后可应用性 | `git apply --check docs/patches/2026-10-09-f6-panel-switch-power-services.patch` | 无输出（目标区域 4 天未被触碰） |
| 全套 | `"$PY" tests/run_all.py` | `Ran 1297 tests / OK (skipped=1)`（基线 1288 + 新增 9） |
| 安全组 | `"$PY" tests/run_all.py --quick` | rc=0，单元 + verify 全 PASS |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | **28/28**（155 项 = P0×9 / P1×45 / P2×101，fixed 150 / wontfix 3 / open 2） |
| 冻结包 bundle | `"$PY" tests/verify_frozen_bundle.py` | 见 §3（随双形态重建复跑） |

**阳性对照为什么重要**：本仓「新判据第一次不红，先怀疑它是空的」那条教训的又一次兑现 ——
9 项里 6 项在面板还原后如期变红，证明它们真接在面板代码上，不是空转的静态断言。

## 3. 交付形态与指纹

<!-- BUILD_RESULTS -->
双形态已重建部署：`tools/build.py --both --selftest` **rc=0**；两形态自检、字节码核对、
指纹、体积与快捷方式状态见本笔 `chore(artifacts)` 提交回填的表格。
构建读的是工作树，`KEEP_OLD=0` 已于 `5ba7fb3` 入库（不再构成 dirty 成因）。
<!-- /BUILD_RESULTS -->

### ⚠ 本笔交付没有二进制回滚点

`KEEP_OLD=0`（用户 10-12 拍板）⇒ 构建时 `prune_old(keep=0)` **删光** `dist/烬工具箱_old_*`：
本笔构建会清掉 v1.2.87 留在 `dist/` 的两份产物。回滚因此只剩一条路：
`git revert` 相应提交后重新构建。这与 v1.2.87 交付说明 §3 里那段警告是同一策略的延续，
非本笔新决策。

### 元信息与脏标记

`dist/BUILD_INFO-*.json` 预期 `git_head` = 本笔 artifacts 提交、`version = 1.2.88`、
`dirty=false`（`KEEP_OLD` 已入库，`SHA256SUMS.txt` 属构建自身改写，见 v1.2.87 同款说明）。

### 字节码核对（不只看叙述）

两条产物路径各自从 PYZ 取 code 对象、按函数名递归收集 `co_names`/`co_consts`，
预期（构建后实测回填）：

| 检查项 | onefile | onedir |
|---|---|---|
| `modules.power.panel` 的 `co_names` 含 `run_unlock_operation` | 待回填 | 待回填 |
| 同上入口函数不再含裸 `unlock` | 待回填 | 待回填 |
| `modules.services.panel` 的 `co_names` 含 `run_group_operation` | 待回填 | 待回填 |
| 同上入口函数不再含裸 `apply_group` | 待回填 | 待回填 |

**预期不在产物里的一条**：`tests/test_panel_f6_switch.py` 在 `tests/` 下，不打包 ⇒
产物里没有它是**正确**的，不是缺失。

## 4. 未覆盖与后续项

- **network 面板入口未切**（ISS-127 范围内已声明）：`master_optimize` 8+1 步 vs F6 5 个注册表族，
  范围不一致，需先对齐范围再切；留作后续单独评估。
- **services 的确认语义**：`confirm=lambda: True` 弱于 power 的显式弹窗，建议合并后补真确认框。
- 转接清单 T6（JIN_SLIM 产物实测，可选）、T7（插件式工具，等用户需求）未动。
- ledger 剩余 open 2：ISS-137（能力散落与页内密度，命名第二刀）、ISS-151
  （`test_exit_chain.py` 满套件顺序扫描 fast-fail，只登记形状不写根因）。

## 5. 回滚

- 源码：`git revert 41f0010`（面板切换）即恢复旧直调；`4aea557` / `5ba7fb3` 各自独立可 revert。
- 产物：**无二进制回滚点**（见 §3）—— revert 后重新构建，或从 git 历史里的 SHA 重新校验。
