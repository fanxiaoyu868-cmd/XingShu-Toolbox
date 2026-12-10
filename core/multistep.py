"""多步任务进度 UI：长操作逐步反馈，避免用户以为卡死。

用于「一键恢复」「游戏模式」等会跑多个子步骤的路径。
调用方在后台线程依次 report；UI 线程用 ``MultiStepDialog`` 展示。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QProgressBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class MultiStepController(QObject):
    """跨线程进度桥：worker 里 emit，主线程槽更新对话框。"""

    step_started = Signal(str)
    step_done = Signal(str, bool, str)  # title, ok, detail
    all_done = Signal()


class MultiStepDialog(QDialog):
    """固定高度的多步进度对话框（模态）。"""

    def __init__(self, parent: QWidget | None, title: str, total: int):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self.setModal(True)
        self._total = max(1, total)
        v = QVBoxLayout(self)
        self._title = QLabel(title)
        self._title.setObjectName("Title")
        v.addWidget(self._title)
        self._bar = QProgressBar()
        self._bar.setRange(0, self._total)
        self._bar.setValue(0)
        v.addWidget(self._bar)
        self._current = QLabel("准备中…")
        self._current.setWordWrap(True)
        v.addWidget(self._current)
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumHeight(160)
        v.addWidget(self._log)
        self._done = QLabel("")
        self._done.setWordWrap(True)
        v.addWidget(self._done)
        self._ok = 0
        self._fail = 0

    def bind(self, ctrl: MultiStepController) -> None:
        ctrl.step_started.connect(self._on_start)
        ctrl.step_done.connect(self._on_step)
        ctrl.all_done.connect(self._on_all)

    def _on_start(self, title: str) -> None:
        self._current.setText(f"进行中：{title}")

    def _on_step(self, title: str, ok: bool, detail: str) -> None:
        mark = "✓" if ok else "✗"
        self._log.append(f"{mark} {title} — {detail}")
        if ok:
            self._ok += 1
        else:
            self._fail += 1
        self._bar.setValue(self._ok + self._fail)

    def _on_all(self) -> None:
        if self._fail:
            self._done.setText(f"完成：成功 {self._ok}，失败 {self._fail}")
        else:
            self._done.setText(f"全部成功（{self._ok} 步）")
        self._current.setText("已结束")


def run_steps_blocking(steps: list[tuple[str, callable]], ctrl: MultiStepController) -> list[tuple[str, dict]]:
    """在**当前线程**顺序执行步骤，并通过 ctrl 通报进度。

    每步 ``fn()`` 应返回 ``dict``（至少含 ``ok``/``msg``）；异常视为失败。
    供 worker 线程调用，勿在 UI 线程直接跑耗时步骤。
    """
    results: list[tuple[str, dict]] = []
    for title, fn in steps:
        ctrl.step_started.emit(title)
        try:
            r = fn() or {}
            if not isinstance(r, dict):
                r = {"ok": bool(r), "msg": str(r)}
        except Exception as exc:  # noqa: BLE001
            r = {"ok": False, "msg": str(exc)}
        ok = bool(r.get("ok", True))
        ctrl.step_done.emit(title, ok, r.get("msg", ""))
        results.append((title, r))
    ctrl.all_done.emit()
    return results
