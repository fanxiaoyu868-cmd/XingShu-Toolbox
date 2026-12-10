"""全站非阻塞 Fluent Toast 轻量通知系统（rank=0 base 层）。

设计目标：
* 替代非破坏性的阻塞式 ``QMessageBox.information`` / ``alert``，保留操作流连续性；
* 仅依赖 ``PySide6`` 与同层 ``core.log``，严守 R1 分层 0 违规；
* 支持 4 种语义色调（``info`` / ``ok`` / ``warn`` / ``error``）、可选动作按钮
  （如「撤销」「查看」「定位到页面」）、堆叠上限与自动回收。
"""
from __future__ import annotations

from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .log import get_logger

logger = get_logger()

_MAX_VISIBLE = 3
_CARD_WIDTH = 360
_MARGIN_RIGHT = 20
_MARGIN_BOTTOM = 18
_GAP = 10

_TONE_BADGE = {
    "info": "i",
    "ok": "✓",
    "warn": "!",
    "error": "×",
}


class ToastCard(QFrame):
    """单条非阻塞通知卡片。"""

    def __init__(
        self,
        title: str,
        message: str = "",
        *,
        tone: str = "info",
        duration_ms: int = 4500,
        action_text: str = "",
        on_action: Callable[[], None] | None = None,
        on_closed: Callable[["ToastCard"], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("ToastCard")
        self.setProperty("tone", tone if tone in _TONE_BADGE else "info")
        self.setFixedWidth(_CARD_WIDTH)
        self._on_closed = on_closed
        self._on_action = on_action
        self._closed = False

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 11, 12, 11)
        root.setSpacing(10)

        badge = QLabel(_TONE_BADGE.get(tone, "i"))
        badge.setObjectName("ToastBadge")
        badge.setProperty("tone", self.property("tone"))
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(22, 22)
        root.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(3)

        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(6)
        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("ToastTitle")
        self._title_lbl.setWordWrap(True)
        head_row.addWidget(self._title_lbl, 1)

        close_btn = QPushButton("✕")
        close_btn.setObjectName("ToastCloseBtn")
        close_btn.setFixedSize(22, 22)
        close_btn.setToolTip("关闭通知")
        close_btn.clicked.connect(self.dismiss)
        head_row.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(head_row)

        if message:
            msg_lbl = QLabel(message)
            msg_lbl.setObjectName("ToastBody")
            msg_lbl.setWordWrap(True)
            body.addWidget(msg_lbl)

        if action_text and callable(on_action):
            act_row = QHBoxLayout()
            act_row.setContentsMargins(0, 4, 0, 0)
            act_row.addStretch(1)
            act_btn = QPushButton(action_text)
            act_btn.setObjectName("ToastActionBtn")
            act_btn.clicked.connect(self._handle_action)
            act_row.addWidget(act_btn)
            body.addLayout(act_row)

        root.addLayout(body, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        if duration_ms > 0:
            self._timer.start(int(duration_ms))

    def _handle_action(self) -> None:
        cb = self._on_action
        self.dismiss()
        if callable(cb):
            try:
                cb()
            except Exception as exc:
                logger.warning("Toast 动作回调异常: %s", exc)

    def dismiss(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        if callable(self._on_closed):
            self._on_closed(self)
        if shiboken6.isValid(self):
            self.hide()
            self.deleteLater()


class ToastManager(QObject):
    """宿主窗口级 Toast 队列管理器（固定锚定右下角、自动随窗体缩放重排）。"""

    def __init__(self, host: QWidget):
        super().__init__(host)
        self._host = host
        self._cards: list[ToastCard] = []
        host.installEventFilter(self)

    def push(
        self,
        title: str,
        message: str = "",
        *,
        tone: str = "info",
        duration_ms: int | None = None,
        action_text: str = "",
        on_action: Callable[[], None] | None = None,
    ) -> ToastCard | None:
        if not shiboken6.isValid(self._host):
            return None
        if duration_ms is None:
            duration_ms = 8000 if (action_text and callable(on_action)) else 4500

        while len(self._cards) >= _MAX_VISIBLE:
            oldest = self._cards.pop(0)
            if shiboken6.isValid(oldest):
                oldest._on_closed = None
                oldest.dismiss()

        card = ToastCard(
            title,
            message,
            tone=tone,
            duration_ms=duration_ms,
            action_text=action_text,
            on_action=on_action,
            on_closed=self._on_card_closed,
            parent=self._host,
        )
        self._cards.append(card)
        card.adjustSize()
        self._relayout()
        card.show()
        card.raise_()
        return card

    def active_count(self) -> int:
        self._cards = [c for c in self._cards if shiboken6.isValid(c) and not c._closed]
        return len(self._cards)

    def _on_card_closed(self, card: ToastCard) -> None:
        self._cards = [c for c in self._cards if c is not card and shiboken6.isValid(c)]
        self._relayout()

    def _relayout(self) -> None:
        if not shiboken6.isValid(self._host):
            return
        host_w = max(self._host.width(), _CARD_WIDTH + _MARGIN_RIGHT * 2)
        host_h = max(self._host.height(), 200)
        y_bottom = host_h - _MARGIN_BOTTOM
        for card in reversed(self._cards):
            if not shiboken6.isValid(card):
                continue
            card.adjustSize()
            h = max(card.sizeHint().height(), 56)
            y_top = max(12, y_bottom - h)
            x_left = max(12, host_w - _CARD_WIDTH - _MARGIN_RIGHT)
            card.setGeometry(x_left, y_top, _CARD_WIDTH, h)
            card.raise_()
            y_bottom = y_top - _GAP

    def eventFilter(self, obj, event) -> bool:  # noqa: D401 - Qt override
        if obj is self._host and event.type() == QEvent.Type.Resize:
            self._relayout()
        return super().eventFilter(obj, event)


def install_toast_manager(window: QWidget) -> ToastManager:
    """为顶层窗口安装（或复用）唯一的 :class:`ToastManager`。"""
    mgr = getattr(window, "_toast_manager", None)
    if isinstance(mgr, ToastManager) and shiboken6.isValid(mgr):
        return mgr
    mgr = ToastManager(window)
    window._toast_manager = mgr
    return mgr


def show_toast(
    target: QWidget | None,
    title: str,
    message: str = "",
    *,
    tone: str = "info",
    duration_ms: int | None = None,
    action_text: str = "",
    on_action: Callable[[], None] | None = None,
) -> ToastCard | None:
    """从任意子控件向所属顶层窗口发送一条非阻塞 Toast 通知。"""
    if target is None or not shiboken6.isValid(target):
        return None
    win = target.window() if hasattr(target, "window") else target
    if win is None or not shiboken6.isValid(win):
        return None
    mgr = install_toast_manager(win)
    return mgr.push(
        title,
        message,
        tone=tone,
        duration_ms=duration_ms,
        action_text=action_text,
        on_action=on_action,
    )
