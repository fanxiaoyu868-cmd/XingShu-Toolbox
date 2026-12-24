"""CPUSetSetter 风格的实时单核 CPU 负载 / 停泊态可视柱图（原生 QPainter）。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget

from .core_load import CoreLoadSampler, is_likely_parked


class PerCoreLoadWidget(QWidget):
    """显示每个逻辑处理器实时占用百分比与闲置/疑似停泊标记（可见时 1s 刷新）。"""

    def __init__(self, parent: QWidget | None = None, interval_ms: int = 1000) -> None:
        super().__init__(parent)
        self._sampler = CoreLoadSampler()
        self._loads: list[float] = []
        self._parked_streak: list[int] = []
        self._selected: set[int] = set()
        self.setMinimumHeight(86)
        self.setMaximumHeight(110)
        self.setToolTip("实时单核负载（蓝色=已选中绑定核心，橙/红=高负载，暗灰 P=连续低活跃/疑似停泊）")

        self._timer = QTimer(self)
        self._timer.setInterval(max(250, int(interval_ms)))
        self._timer.timeout.connect(self.sample_once)

    def set_selected_cores(self, selected: set[int]) -> None:
        self._selected = set(selected)
        self.update()

    def sample_once(self) -> None:
        loads = self._sampler.poll()
        if loads is None:
            return
        if len(self._parked_streak) != len(loads):
            self._parked_streak = [0] * len(loads)
        for i, val in enumerate(loads):
            if is_likely_parked(val):
                self._parked_streak[i] = min(99, self._parked_streak[i] + 1)
            else:
                self._parked_streak[i] = 0
        self._loads = loads
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sampler.reset()
        self.sample_once()
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._timer.isActive():
            self._timer.stop()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(6, 6, -6, -6)

        # 背景框
        p.setPen(QColor(130, 145, 175, 55))
        p.setBrush(QColor(22, 25, 34, 90))
        p.drawRoundedRect(QRectF(rect), 8.0, 8.0)

        if not self._loads:
            p.setPen(QColor(148, 158, 180))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "正在采集每核实时负载…")
            p.end()
            return

        n = len(self._loads)
        inner = rect.adjusted(8, 18, -8, -18)
        gap = 3 if n <= 32 else 2
        bar_w = max(4.0, (inner.width() - gap * (n - 1)) / max(1, n))

        # 顶部摘要
        avg = sum(self._loads) / n
        mx = max(self._loads)
        hdr_font = QFont(self.font())
        hdr_font.setPointSize(max(7, hdr_font.pointSize() - 1))
        p.setFont(hdr_font)
        p.setPen(QColor(168, 178, 200))
        p.drawText(
            rect.adjusted(10, 2, -10, 0),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
            f"每核实时负载（{n} 线程 · 均值 {avg:.0f}% · 峰值 {mx:.0f}%）",
        )

        # 绘制各核心柱子
        for i, val in enumerate(self._loads):
            x = inner.left() + i * (bar_w + gap)
            bg_rect = QRectF(x, inner.top(), bar_w, inner.height())
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(130, 145, 175, 32))
            p.drawRoundedRect(bg_rect, 2.0, 2.0)

            parked = i < len(self._parked_streak) and self._parked_streak[i] >= 3
            fill_h = max(2.0 if val > 0.1 else 1.0, inner.height() * (val / 100.0))
            fg_rect = QRectF(x, inner.bottom() - fill_h, bar_w, fill_h)
            if val >= 80.0:
                color = QColor("#f16565")
            elif val >= 50.0:
                color = QColor("#ffb454")
            elif i in self._selected:
                color = QColor("#4a6cff")
            elif parked:
                color = QColor(110, 118, 138, 140)
            else:
                color = QColor("#3dd68c")
            p.setBrush(color)
            p.drawRoundedRect(fg_rect, 2.0, 2.0)

            # 底部编号（线程过多时隔一个标号）
            if n <= 24 or i % 2 == 0:
                lbl = f"{i}"
                p.setPen(QColor(140, 150, 172))
                p.drawText(
                    QRectF(x - 2, inner.bottom() + 2, bar_w + 4, 14),
                    Qt.AlignmentFlag.AlignCenter,
                    lbl,
                )
            if parked and bar_w >= 14:
                p.setPen(QColor(175, 182, 198, 200))
                p.drawText(bg_rect, Qt.AlignmentFlag.AlignCenter, "P")
        p.end()
