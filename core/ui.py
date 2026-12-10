"""Shared UI primitives (v1.2.4).

Small, theme-aware helpers reused across panels to keep confirmation dialogs
and risk badges consistent, and to avoid copy-pasted ``QMessageBox`` /
object-name mappings drifting out of sync with :mod:`core.theme`.

Currently provided:

* :func:`confirm` — a single entry point for destructive-action confirmation
  (``danger=True`` uses a warning icon and defaults to *No*);
* :func:`risk_object_name` — maps a Chinese risk label to the semantic QSS
  object name (``RiskLow`` / ``RiskMed`` / ``RiskHigh``);
* :func:`wrapped_need_height` — the one 需要多高 口径 for word-wrap labels
  (判据与修法共用，见其 docstring 里那条 `heightForWidth` 的实测坑)。

Adding helpers here is preferred over re-implementing per panel.
"""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

# 风险徽标语义化对象名（样式在 core/theme.py 定义）。
RISK_OBJECT_NAME = {
    "高风险": "RiskHigh",
    "低风险": "RiskLow",
    "中风险": "RiskMed",
}


def wrapped_need_height(w) -> int:
    """wordWrap 标签在**当前宽度**下需要多高；返回 0 表示量不了（宽度未定 / 无文本）。

    为什么不用 `QLabel::heightForWidth()`（本机 2026-10-18 实测，这条是踩出来的）：
    它会把**自己当前的高度**回读成"需要"。同一句话、同一个 516px 宽：
    标签被压到 27px 时它报 36，把标签撑到 200px 后再问它报 **200**，收回来又报 36。
    拿它当判据 ⇒ 结论随"上一次布局给了多少"漂移；拿它当修法 ⇒ **单向棘轮**
    （minH := hfw := 上一次的 minH，卡片每 resize 一次就长一截，实测 27 → 53）。
    所以这里按 `QFontMetrics.boundingRect(..., TextWordWrap)` 现算：Qt 自己的换行
    排版口径，且与当前高度无关。判据（`tests/verify_ui_geometry.py`）与修法
    （`core/tweak_panel.py`）**共用这一个函数**，不各写一套算法。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics

    if not w.text().strip():
        return 0
    m = w.contentsMargins()
    avail = w.width() - m.left() - m.right()
    if avail <= 0:
        return 0
    fm = QFontMetrics(w.font())
    rect = fm.boundingRect(0, 0, avail, 16000,
                           int(Qt.AlignLeft | Qt.TextWordWrap), w.text())
    return rect.height() + m.top() + m.bottom()


def risk_object_name(risk: str, default: str = "RiskMed") -> str:
    """Return the QSS object name for ``risk``.

    ``default`` covers unknown / missing risk labels. The services panel passes
    ``default="RiskLow"`` to preserve its historical fallback (its data only
    ever contains 中/高风险), while registry tweaks fall back to the more
    conservative ``RiskMed``.
    """
    return RISK_OBJECT_NAME.get(risk, default)


#: 提示等级 → Qt 图标。``error`` 供未来使用（当前迁移未改动任何图标）。
_ALERT_ICON = {
    "info": QMessageBox.Icon.Information,
    "warn": QMessageBox.Icon.Warning,
    "error": QMessageBox.Icon.Critical,
}


def alert(parent: QWidget | None, title: str, message: str, *, level: str = "info") -> None:
    """Show a **non-interactive** message dialog (information / warning / error).

    Unlike :func:`confirm` this never asks anything — it only informs, so there
    is no return value.

    ``level`` selects the icon: ``info`` (default) / ``warn`` / ``error``.

    Migration mapping that **preserves the original icons**:

    * ``QMessageBox.information(...)`` → ``alert(...)``  (level defaults to info)
    * ``QMessageBox.warning(...)``     → ``alert(..., level="warn")``

    Panels should not construct ``QMessageBox`` directly any more; route both
    confirmations and plain messages through this module so iconography and
    default-button policy stay consistent.
    """
    box = QMessageBox(parent)
    box.setIcon(_ALERT_ICON.get(level, QMessageBox.Icon.Information))
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def notify(
    parent: QWidget | None,
    title: str,
    message: str = "",
    *,
    tone: str = "info",
    duration_ms: int | None = None,
    action_text: str = "",
    on_action=None,
) -> None:
    """非阻塞 Fluent Toast 轻量提示（优先走 ``core.toast``，无宿主时安静跳过）。"""
    from .toast import show_toast

    show_toast(
        parent,
        title,
        message,
        tone=tone,
        duration_ms=duration_ms,
        action_text=action_text,
        on_action=on_action,
    )


def confirm(
    parent: QWidget | None,
    title: str,
    message: str,
    *,
    danger: bool = False,
    confirm_text: str = "确定",
    cancel_text: str = "取消",
) -> bool:
    """Show a confirmation dialog and return ``True`` only on explicit confirm.

    Destructive actions should pass ``danger=True``: the dialog then uses a
    warning icon and pre-selects the cancel button, so a stray Enter key does
    not trigger an irreversible system write.
    """
    if danger:
        reply = QMessageBox.warning(
            parent,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def error_tail(err: object, default: str = "未知错误") -> str:
    """取错误信息的最后一行用于状态栏展示；空内容时回退 ``default``。

    ``err.splitlines()[-1]`` 在 err 为空串时会抛 ``IndexError``，
    把一次普通的操作失败升级成未捕获异常、反而掩盖真实原因。
    全项目统一改走本函数。
    """
    lines = (str(err) if err else "").strip().splitlines()
    return lines[-1] if lines else default


def clear_layout(layout) -> None:
    """递归清空布局中的所有子控件与子布局，防止动态刷新时控件重叠/泄漏。"""
    if layout is None:
        return
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            w.deleteLater()
        sub = item.layout()
        if sub is not None:
            clear_layout(sub)
            sub.deleteLater()


def build_risk_legend() -> "QFrame":
    """安全等级图例条（低/中/高风险徽标 + 说明），供各卡片面板复用。"""
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

    legend = QFrame()
    legend.setObjectName("Card")
    lv = QHBoxLayout(legend)
    lv.setContentsMargins(16, 10, 16, 10)
    lv.setSpacing(10)
    lv.addWidget(QLabel("安全等级："))
    for text in ("低风险", "中风险", "高风险"):
        chip = QLabel(text)
        chip.setObjectName(risk_object_name(text))
        lv.addWidget(chip)
    lv.addSpacing(6)
    note = QLabel("低/中风险项可随时一键恢复；高风险项涉及系统级改动，应用前请确认理解其影响。")
    note.setObjectName("SubTitle")
    note.setWordWrap(True)
    lv.addWidget(note, 1)
    return legend
