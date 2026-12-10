# 评审补丁说明：面板入口切 F6 管线（power + services）

| 项 | 值 |
|---|---|
| 补丁文件 | `docs/patches/2026-10-09-f6-panel-switch-power-services.patch` |
| 产出日期 | 2026-10-09 |
| 台账条目 | **ISS-127**（状态 `open` —— 补丁已产出但**未合并**，待用户实机验证） |
| 基线 | `defd127`（工作树干净、单测 1168 全绿） |
| **状态** | **不合并**。等用户实机验证后再决定是否落地 |

## 1. 这个补丁做什么

把 **power** 与 **services** 两族面板的 **apply 入口**，从旧的「并行直调」切到 F6 管线的 `run_*` 包装器。
**唯一的目的**：让这两族的写入获得管线的**全有或全无 + 失败逆序回滚**语义。

| 族 | 位置 | 改前 | 改后 |
|---|---|---|---|
| power | `modules/power/panel.py:493`（`_unlock_apply`） | `run_task(unlock_engine.unlock, …)` | `run_task(unlock_engine.run_unlock_operation, …, admin_ok=True, confirm=lambda: True)` |
| services | `modules/services/panel.py:317`（`_apply_group` 的 `work` 内） | `r = svc_backend.apply_group(n)` | `r = svc_backend.run_group_operation(n, admin_ok=True, confirm=lambda: True)` |

补丁同时新增 `tests/test_panel_f6_switch.py`（9 项判据，合成桩/静态核对，不碰真实系统）。
**测试必须随补丁一起进出**：基线面板调的是旧名，单独提交这些测试会让基线必红。

## 2. 行为差异（合并前必须读）

### 2.1 主要变更：原子性

| | 旧（直调） | 新（F6 管线） |
|---|---|---|
| 中途某步失败 | **保留已改的部分**（部分生效，无回滚） | **全有或全无**：失败则**逆序回滚**已写项 |
| 审计 | power 有（旧 `unlock()` 本就用 `WriteTxn`）；services **无** | 两族都有 |
| dry-run | 无 | 有（`dry_run=True` 时零写入） |

这正是本补丁的价值：旧的「部分生效」会让用户处于一个**说不清的状态** —— 有些项改了、有些没改，
而面板只报一句 msg。

### 2.2 ⚠ 第二处变更：services 会**新增审计记录**

旧 `apply_group`（`modules/tweaks/services.py:182-220`）直接 `_set_start_type` + `save_backup`，
**不经 `WriteTxn`**；F6 管线默认写审计（`core/framework/write_txn.py:205-215`）。
⇒ 切过去后 services 的每次应用都会落一条 `change_audit.jsonl`。

**裁决：接受，不抑制。** 审计可见性正是 F6 的目的。
**不用** `audit=lambda *a: True` 去抑制 —— 那会让 `audit_ok=True` 而实际没记录，属不诚实。
（power 旧路径 `unlock()` 本就用 `WriteTxn`，**审计行为不变**。）

### 2.3 ⚠ 第三处：services 面板**没有确认弹窗**

`_apply_group` 只有 `is_admin()` 自查（`modules/services/panel.py:308`），**全文件 `confirm` 零命中**；
而 F6 描述符是 `requires_confirm=True`（`modules/tweaks/services.py:418`）。

补丁注入 `confirm=lambda: True`，语义是「**按钮点击即确认**」——
这**保持了默认行为不变**（不新增弹窗），但**弱于 power 的显式确认弹窗**（`panel.py:490`）。

> **建议合并前补一个确认弹窗**，让两族的确认强度一致。本次刻意不补：加弹窗属于**新增 UI 行为**，
> 超出「默认行为不变」这条底线，应由你决定。

### 2.4 为什么注入 `admin_ok=True` / `confirm=lambda: True`

- `admin_ok=True`：两面板入口**上方**已做过 `is_admin()` 门（power 484 / services 308），
  避免后台线程二次检测。
- `confirm=lambda: True`：**必须注入**。`requires_confirm=True` 而 `confirm=None` ⇒ 管线**拒绝执行**
  （`core/framework/operation.py:175-181`），漏注入等于把面板弄失效。
  且 `execute` 在**后台线程**调 `confirm()`，那里注入 Qt 弹窗会**跨线程操作控件**——
  面板既有模式是「主线程先弹窗 → 再起任务」，故注入 `lambda: True` 是正确形态。

## 3. 刻意**不做**的部分

### 3.1 network 不切

`master_optimize`（`modules/network/optimizer.py:600-654`）含 DNS 刷新 / netsh / FastOpen / 网卡共 **8+1 步**，
而 F6 操作只覆盖 **5 个注册表族**（`_NETWORK_OP_STEPS` 704-710）。
直接切会**静默缩减功能范围**，违背本补丁「默认行为不变」的底线。⇒ 留作后续单独评估
（候选：新增一个「5 族批量」按钮走 F6，保留 `master_optimize` 不动）。

### 3.2 restore 入口不动

power `panel.py:515`、services `panel.py:349` 的还原入口**不在范围** —— F6 只有 apply 操作，没有对应的 restore。
（还原路径本身有独立的备份/回滚机制。）

## 4. 怎么验证

```bash
PY="python"
cd /d/ai/烬工具箱/chudong_toolbox

# ① 基线（补丁未应用）
git apply --check docs/patches/2026-10-09-f6-panel-switch-power-services.patch   # 应无输出
"$PY" tests/run_all.py        # 期望 Ran 1168 / OK (skipped=1)
"$PY" tests/run_all.py --quick

# ② 应用
git apply docs/patches/2026-10-09-f6-panel-switch-power-services.patch
"$PY" tests/run_all.py        # 期望 Ran 1177 / OK（1168 + 新增 9）

# ③ 还原
git apply -R docs/patches/2026-10-09-f6-panel-switch-power-services.patch
```

### 已实测的结果

| 步骤 | 结果 |
|---|---|
| `git apply --check` | 无输出 ✓ |
| ① 基线 | `Ran 1168 tests` / `OK (skipped=1)` / rc=0 |
| ② 应用后 | `Ran 1177 tests` / `OK (skipped=1)` / rc=0 |
| **阳性对照**：只还原面板、保留新测试 | **6/9 变红** ✓（判据确实钉住了切换点） |
| ③ `git apply -R` | 还原后工作树干净 ✓ |

### 合并后建议补的实机验证（本补丁无法自证）

补丁只能证明「调用形状对了」，**不能**证明 F6 管线在真实系统上的行为。
建议实机验证：
1. 在一个**可控的**操作上制造中途失败（如临时占用某个注册表键），确认**已写项被回滚**、
   面板报的 msg 说明「已回滚 N 项」；
2. 确认 services 应用后 `change_audit.jsonl` 确有新记录；
3. 确认 power 的确认弹窗仍只弹**一次**（没有因为管线而二次弹）。

## 5. 回滚方式

```bash
git apply -R docs/patches/2026-10-09-f6-panel-switch-power-services.patch
```
若已合并进某分支：`git revert <merge-commit>`（补丁是纯源码改动，无数据迁移，回滚无副作用）。
