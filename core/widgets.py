"""统一现代 Fluent UI 基础组件库（rank=0 base 层）。

仅依赖 PySide6 与同层 `core/ui.py`，严禁向上依赖 `core.framework` 或 `modules`。
所有样式通过 objectName 与 Qt 动态属性下发，由 `core/theme.py` 统一驱动。
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .ui import wrapped_need_height


def set_pill_tone(label: QLabel, text: str, tone: str = "neutral") -> None:
    """更新胶囊徽标文案与语义色调，并触发 QSS 重绘。"""
    label.setText(text)
    if label.property("tone") != tone:
        label.setProperty("tone", tone)
        style = label.style()
        if style is not None:
            style.unpolish(label)
            style.polish(label)


class StatusPill(QLabel):
    """语义状态胶囊（ok / warn / danger / accent / neutral）。"""

    def __init__(self, text: str = "", tone: str = "neutral", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("StatusPill")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setProperty("tone", tone)

    def set_status(self, text: str, tone: str = "neutral") -> None:
        set_pill_tone(self, text, tone)


class PageHeader(QFrame):
    """页面顶部 Fluent 标题横幅（标题 + 副标题 + 可选状态/动作插槽）。"""

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PageHeader")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(14)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        self.title_label.setWordWrap(True)
        left.addWidget(self.title_label)

        self.sub_label = QLabel(subtitle)
        self.sub_label.setObjectName("PageSub")
        self.sub_label.setWordWrap(True)
        self.sub_label.setVisible(bool(subtitle))
        left.addWidget(self.sub_label)
        outer.addLayout(left, 1)

        self._right = QHBoxLayout()
        self._right.setContentsMargins(0, 0, 0, 0)
        self._right.setSpacing(8)
        outer.addLayout(self._right)

    def add_action(self, widget: QWidget) -> None:
        self._right.addWidget(widget)


class SectionCard(QFrame):
    """现代无嵌套感表面卡片，统一替代陈旧 QGroupBox 边框堆叠。"""

    def __init__(self, title: str = "", subtitle: str = "",
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SectionCard")
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(16, 14, 16, 14)
        self._root.setSpacing(10)

        self._head_row = QHBoxLayout()
        self._head_row.setContentsMargins(0, 0, 0, 0)
        self._head_row.setSpacing(8)
        self._title_lbl: QLabel | None = None
        if title:
            self._title_lbl = QLabel(title)
            self._title_lbl.setObjectName("CardTitle")
            self._title_lbl.setWordWrap(True)
            self._head_row.addWidget(self._title_lbl, 1)
            self._root.addLayout(self._head_row)

        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("SubTitle")
            sub.setWordWrap(True)
            self._root.addWidget(sub)

        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(8)
        self._root.addLayout(self._body)

    def body_layout(self) -> QVBoxLayout:
        return self._body

    def add_header_widget(self, widget: QWidget) -> None:
        if self._title_lbl is None:
            self._root.insertLayout(0, self._head_row)
        self._head_row.addWidget(widget)

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        self._body.addWidget(widget, stretch)

    def add_layout(self, layout: QLayout, stretch: int = 0) -> None:
        self._body.addLayout(layout, stretch)


class FlowLayout(QLayout):
    """响应式流式布局：窄窗自动折行，消除多按钮/标签横排溢出裁切。"""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, spacing: int = 8):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self) -> None:
        while self._items:
            self._items.pop()

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), dry_run=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, dry_run=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, dry_run: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        for item in self._items:
            w_obj = item.widget()
            if w_obj is not None and w_obj.isHidden():
                continue
            hint = item.sizeHint()
            nxt_x = x + hint.width() + self._spacing
            if line_h > 0 and nxt_x - self._spacing > eff.right() and hint.width() <= eff.width():
                x = eff.x()
                y += line_h + self._spacing
                nxt_x = x + hint.width() + self._spacing
                line_h = 0
            if not dry_run:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = nxt_x
            line_h = max(line_h, hint.height())
        return (y + line_h - rect.y()) + m.bottom()


class ToggleSwitch(QAbstractButton):
    """Windows 11 Fluent 风格胶囊开关（QAbstractButton 子类，零外部库依赖）。"""

    def __init__(self, parent: QWidget | None = None, *, checked: bool = False):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 22)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(42, 22)

    def paintEvent(self, event) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        is_light = False
        accent = "#4a6cff"
        try:
            from .theme import MODE_LIGHT, accent_hex, resolve

            is_light = resolve() == MODE_LIGHT
            accent = accent_hex()
        except (ImportError, AttributeError, RuntimeError):
            pass

        checked = self.isChecked()
        enabled = self.isEnabled()
        hovered = self.underMouse()

        if checked:
            track_col = QColor(accent)
            if not enabled:
                track_col.setAlpha(110)
            elif hovered:
                track_col = track_col.lighter(110)
            border_col = track_col
        else:
            if is_light:
                track_col = QColor("#e3e7f0" if not hovered else "#d4daea")
                border_col = QColor("#9ca5ba")
            else:
                track_col = QColor("#252b3b" if not hovered else "#2f364b")
                border_col = QColor("#4d5670")
            if not enabled:
                track_col.setAlpha(100)
                border_col.setAlpha(100)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 10.0, 10.0)
        p.fillPath(path, track_col)
        p.setPen(border_col)
        p.drawPath(path)

        knob_d = 14.0
        knob_y = (self.height() - knob_d) / 2.0
        knob_x = (self.width() - knob_d - 4.0) if checked else 4.0
        if checked:
            knob_col = QColor("#ffffff")
        else:
            knob_col = QColor("#5c657c" if is_light else "#b8c0d4")
        if not enabled:
            knob_col.setAlpha(140)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(knob_col)
        p.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))
        p.end()


class EmptyStateWidget(QFrame):
    """Fluent 空状态 / 扫描引导占位框：消除冷冰冰的黑框留白并提供清晰 CTA。"""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        *,
        icon_text: str = "•",
        action_text: str = "",
        on_action=None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("EmptyState")
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 22, 20, 22)
        root.setSpacing(8)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        badge = QLabel(icon_text)
        badge.setObjectName("EmptyIconBadge")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setMinimumWidth(64)
        badge.setFixedHeight(34)
        badge.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        root.addWidget(badge, 0, Qt.AlignmentFlag.AlignHCenter)

        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("CardTitleCompact")
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_lbl.setWordWrap(True)
        self._title_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        root.addWidget(self._title_lbl)

        self._sub_lbl = QLabel(subtitle)
        self._sub_lbl.setObjectName("SubTitle")
        self._sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sub_lbl.setWordWrap(True)
        self._sub_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._sub_lbl.setVisible(bool(subtitle))
        root.addWidget(self._sub_lbl)

        self._action_btn: QPushButton | None = None
        if action_text:
            btn = QPushButton(action_text)
            btn.setObjectName("Primary")
            if callable(on_action):
                btn.clicked.connect(on_action)
            root.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            self._action_btn = btn

    def _sync_heights(self) -> None:
        for lbl in (self._title_lbl, self._sub_lbl):
            if lbl.isVisible():
                need = wrapped_need_height(lbl)
                if need > 0 and need != lbl.minimumHeight():
                    lbl.setMinimumHeight(need)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_heights()

    def set_message(self, title: str, subtitle: str = "") -> None:
        self._title_lbl.setText(title)
        self._sub_lbl.setText(subtitle)
        self._sub_lbl.setVisible(bool(subtitle))
        self._sync_heights()

