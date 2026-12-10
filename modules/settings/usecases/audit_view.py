r"""变更审计时间线的**用例层**：占位行与逐行渲染（无 Qt）。

三期第三步收尾刀。抽的是 `SettingsPanel._refresh_audit` 里那段
"读审计 → 空则占位 → 逐行 format_line"的渲染逻辑。

为什么要单独立一个模块（而不是并进 `general_view`）：它与 `system_views` 同型
（都是"引擎给数据 → 渲染成行"），但主题不同（审计 ≠ 体检/驱动）。
本仓已有先例：`log_view` 也是从"日志"这一主题独立成模块的。

边界（与 `system_views` / `log_view` 同一条）：

* **不 import PySide6 / core.ui**；
* 引擎经**惰性** `_engine()` 取用（同 `scheduler_jobs._engine`），
  且 `modules/audit/engine.py` 本身无 Qt（已核）；
* **两种事实两种文案**（ISS-129 收口的就是这条）：「确实一条记录都没有」与
  「审计文件读不到」在界面上不许长一样 —— 与 ISS-059（把「读不到」折成「没有」）同一条纪律。
  抽取前两者都是同一句占位行，那等于告诉用户"这台机器没做过任何改动"，
  而实际可能是文件缺失/损坏/权限不足。
"""
from __future__ import annotations

#: 没有可显示记录时的占位行（逐字保留原面板文案）。
PLACEHOLDER_EMPTY = "（暂无变更审计记录）"

#: 面板默认取多少条（与抽取前一致）。
DEFAULT_LIMIT = 50

#: 读不到审计时的占位行前缀。**必须与 `PLACEHOLDER_EMPTY` 不同句**（ISS-129）。
UNREADABLE_PREFIX = "（读不到变更审计："

#: 原因文案最长留多少：异常串可能带堆栈/换行，一行列表项塞不下。
_REASON_MAX = 120


def unreadable_line(reason: object) -> str:
    """把「读不到」的原因渲染成**一行**占位文案。

    只取首行并截断：文件/权限类异常的 `str()` 可能带换行与长路径，
    直接塞进 `QListWidgetItem` 会把一行撑成一段。
    """
    parts = str(reason if reason is not None else "未知").strip().splitlines()
    first = parts[0].strip() if parts and parts[0].strip() else "未知"
    if len(first) > _REASON_MAX:
        first = first[:_REASON_MAX] + "…"
    return f"{UNREADABLE_PREFIX}{first}）"


def _engine():
    """惰性取审计引擎。

    惰性而非顶层：用例层的干净子进程判据要求"import 本模块不拉进 Qt"，
    而顶层 import 会把引擎的依赖链一并拉进来。`scheduler_jobs` 用的是同一形状。
    """
    from ...audit import engine

    return engine


def audit_rows(limit: int = DEFAULT_LIMIT) -> list[str]:
    """最近 N 条变更审计（新→旧），渲染成行。

    两种事实两种文案（ISS-129）：

    * 引擎**读不到**（文件缺失/损坏/权限）⇒ `unreadable_line(原因)`，
      把原因说出来，并且**仍然不外抛** —— 设置页不该因为一张只读卡片崩掉；
    * 确实**一条记录都没有** ⇒ `PLACEHOLDER_EMPTY`。

    抽取前两者是同一句「（暂无变更审计记录）」，那等于对着一台审计文件读不出来的
    机器说"你什么都没改过" —— 与 ISS-059 同一条纪律。
    """
    try:
        engine = _engine()
        items = engine.list_changes(limit=limit)
    except Exception as exc:  # noqa: BLE001 - 读不到要说读不到，但不许让设置页崩
        return [unreadable_line(exc)]
    if not items:
        return [PLACEHOLDER_EMPTY]
    return [engine.format_line(it) for it in items]
