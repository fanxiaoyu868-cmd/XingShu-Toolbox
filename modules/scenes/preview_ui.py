"""场景切换 Dry-Run 差异对比与快照确认弹窗（service 层，无 panel 逆向依赖）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.widgets import StatusPill
from .engine import preview_scene


class ScenePreviewDialog(QDialog):
    """在应用场景前展示结构化 Before→After 差异清单与快照说明。"""

    def __init__(
        self,
        scene_key: str,
        *,
        include_optional: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._scene_key = scene_key
        self._confirmed = False
        self.setWindowTitle("场景切换预演 · 差异对比")
        self.resize(680, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        top = QFrame()
        top.setObjectName("BentoCard")
        tv = QHBoxLayout(top)
        tv.setContentsMargins(14, 10, 14, 10)
        tv.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(2)
        self._title_lbl = QLabel("场景预演")
        self._title_lbl.setObjectName("CardTitle")
        self._desc_lbl = QLabel("")
        self._desc_lbl.setObjectName("SubTitle")
        self._desc_lbl.setWordWrap(True)
        col.addWidget(self._title_lbl)
        col.addWidget(self._desc_lbl)
        tv.addLayout(col, 1)
        self._snap_pill = StatusPill("将自动建快照", "accent")
        tv.addWidget(self._snap_pill)
        root.addWidget(top)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["影响模块", "当前状态", "目标变更", "风险等级"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self._table, 1)

        self._opt_chk = QCheckBox("包含该场景的可选深度步骤（如服务精简 / 内存工作集修剪）")
        self._opt_chk.setChecked(bool(include_optional))
        self._opt_chk.toggled.connect(lambda _=False: self._reload())
        root.addWidget(self._opt_chk)

        self._note_lbl = QLabel("")
        self._note_lbl.setObjectName("ToolDesc")
        self._note_lbl.setWordWrap(True)
        root.addWidget(self._note_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)
        apply_btn = QPushButton("创建快照并应用")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._on_accept)
        btns.addWidget(apply_btn)
        root.addLayout(btns)

        self._reload()

    def _reload(self) -> None:
        data = preview_scene(self._scene_key, include_optional=self._opt_chk.isChecked())
        self._title_lbl.setText(f"预演切换至「{data.get('title', self._scene_key)}」")
        self._desc_lbl.setText(str(data.get("desc", "")))
        self._note_lbl.setText(str(data.get("snapshot_note", "")))

        changes = data.get("changes") or []
        has_opt = any(bool(c.get("optional")) for c in changes)
        self._opt_chk.setVisible(has_opt)

        self._table.setRowCount(len(changes))
        for r, item in enumerate(changes):
            vals = (
                str(item.get("module", "")),
                str(item.get("before", "")),
                str(item.get("after", "")),
                str(item.get("risk", "")),
            )
            for c, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                if c == 3:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(r, c, cell)
        self._table.resizeRowsToContents()

    def include_optional(self) -> bool:
        return self._opt_chk.isChecked()

    def _on_accept(self) -> None:
        self._confirmed = True
        self.accept()
