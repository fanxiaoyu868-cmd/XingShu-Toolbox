"""首页「图吧式原生外设与屏幕测具」及安全诊断工具拉起模块。"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPalette
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ...core.log import get_logger
from ...core.result import Result
from .usecases.quick_tools import (
    SCREEN_COLORS,
    discover_quick_tools,
    evaluate_click_intervals,
)

logger = get_logger()

_ALLOWED_COMMANDS = {e.target for e in discover_quick_tools() if e.id != "local_tuba"}


def launch_system_tool(target: str) -> dict:
    """安全拉起白名单系统诊断命令或已探测到的本机便携工具。"""
    t = (target or "").strip()
    if not t:
        return Result(ok=False, msg="未指定启动目标").as_dict()
    if t not in _ALLOWED_COMMANDS:
        # 便携工具必须真实存在且属于图吧探测结果
        found = {e.target for e in discover_quick_tools() if e.available}
        if t not in found or not os.path.isfile(t):
            return Result(ok=False, msg=f"目标不在允许列表或不存在：{t}").as_dict()
    try:
        os.startfile(t)  # noqa: S606 - 经白名单/探测结果严格校验
        return Result(ok=True, msg=f"已启动：{os.path.basename(t) or t}").as_dict()
    except OSError as exc:
        logger.warning("launch_system_tool failed (%s): %s", t, exc)
        return Result(ok=False, msg=f"启动失败：{exc}").as_dict()


class MouseTestDialog(QDialog):
    """原生鼠标单击变双击 / 连击抖动检测仪（参考图吧外设测试思路）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("鼠标连击与响应检测")
        self.resize(440, 300)
        self._last_ms: dict[str, float] = {}
        self._intervals: list[float] = []
        self._total_clicks = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        hint = QLabel("在下方区域连续点击鼠标左键或右键。间隔小于 80 ms 将记为疑似微动连击。")
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self._pad = QPushButton("在此快速点击测试（左键 / 右键）")
        self._pad.setMinimumHeight(120)
        self._pad.setObjectName("Primary")
        self._pad.installEventFilter(self)
        root.addWidget(self._pad, 1)

        self._stat = QLabel("已点击：0 次 · 最小间隔：— · 平均间隔：— · 连击异常：0 次")
        self._stat.setWordWrap(True)
        root.addWidget(self._stat)

        row = QHBoxLayout()
        reset_btn = QPushButton("重置统计")
        reset_btn.clicked.connect(self._reset)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        row.addWidget(reset_btn)
        row.addStretch(1)
        row.addWidget(close_btn)
        root.addLayout(row)

    def eventFilter(self, obj, event):
        if obj is self._pad and event.type() == event.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            btn = "R" if event.button() == Qt.MouseButton.RightButton else "L"
            now = time.perf_counter() * 1000.0
            self._total_clicks += 1
            prev = self._last_ms.get(btn)
            if prev is not None:
                self._intervals.append(now - prev)
            self._last_ms[btn] = now
            self._update_label()
            return True
        return super().eventFilter(obj, event)

    def _reset(self) -> None:
        self._last_ms.clear()
        self._intervals.clear()
        self._total_clicks = 0
        self._update_label()

    def _update_label(self) -> None:
        info = evaluate_click_intervals(self._intervals)
        mn = f"{info['min_ms']} ms" if info["min_ms"] is not None else "—"
        avg = f"{info['avg_ms']} ms" if info["avg_ms"] is not None else "—"
        warn = "正常" if info["healthy"] else f"疑似双击抖动（{info['fault_count']} 次 <80ms）"
        self._stat.setText(
            f"已点击：{self._total_clicks} 次 · 最小间隔：{mn} · 平均间隔：{avg} · 状态：{warn}"
        )


class ScreenTestDialog(QDialog):
    """原生全屏屏幕坏点与纯色均匀度检测器（点击/空格切色，Esc 退出）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("屏幕坏点纯色测试")
        self._idx = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._banner = QLabel()
        self._banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self._banner)
        self._apply_color()

    def _apply_color(self) -> None:
        name, bg, fg = SCREEN_COLORS[self._idx]
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(bg))
        self.setPalette(pal)
        self._banner.setStyleSheet(
            f"background: transparent; color: {fg}; font-size: 16px; font-weight: 600;"
        )
        self._banner.setText(
            f"{name}（{self._idx + 1}/{len(SCREEN_COLORS)}）\n"
            "鼠标左键 / 空格：下一颜色 · 右键 / Esc：退出"
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.accept()
            return
        self._idx = (self._idx + 1) % len(SCREEN_COLORS)
        self._apply_color()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        k = event.key()
        if k == Qt.Key.Key_Escape:
            self.accept()
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._idx = (self._idx - 1) % len(SCREEN_COLORS)
            self._apply_color()
        else:
            self._idx = (self._idx + 1) % len(SCREEN_COLORS)
            self._apply_color()
