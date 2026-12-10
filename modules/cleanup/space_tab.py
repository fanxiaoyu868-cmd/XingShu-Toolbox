"""「C 盘大文件透视」页签切片（WizTree / SpaceSniffer 思路）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import EmptyStateWidget, FlowLayout, SectionCard, StatusPill
from . import space_analyzer
from .scanner import fmt_size


class SpaceTabMixin:
    """由 ``CleanupPanel`` 混入的「C 盘大文件透视」UI 与动作。"""

    def _build_space_tab(self) -> QWidget:
        area = QScrollArea()
        area.setWidgetResizable(True)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 12, 6, 12)
        lay.setSpacing(12)

        head_card = SectionCard(
            "磁盘大文件与空间占比透视（只读安全定位）",
            "快速盘点系统盘 Top 大目录、>=50MB 大文件及 Windows.old / 休眠文件 / 驱动解包残留；跳过符号链接防止死循环。",
        )
        self._space_pill = StatusPill("未扫描", "neutral")
        head_card.add_header_widget(self._space_pill)
        hl = head_card.body_layout()

        bar = FlowLayout(spacing=8)
        bar.addWidget(QLabel("目标磁盘："))
        self._space_drive = QComboBox()
        for drv in space_analyzer.list_fixed_drives():
            self._space_drive.addItem(drv, drv)
        bar.addWidget(self._space_drive)

        self._space_scan_btn = QPushButton("开始空间透视")
        self._space_scan_btn.setObjectName("Primary")
        self._space_scan_btn.clicked.connect(self._run_space_scan)
        bar.addWidget(self._space_scan_btn)

        self._space_open_btn = QPushButton("打开所在位置")
        self._space_open_btn.setObjectName("CompactBtn")
        self._space_open_btn.clicked.connect(self._open_selected_space_item)
        bar.addWidget(self._space_open_btn)

        self._space_del_btn = QPushButton("删除选中大文件")
        self._space_del_btn.setObjectName("DangerBtn")
        self._space_del_btn.clicked.connect(self._delete_selected_large_file)
        bar.addWidget(self._space_del_btn)
        hl.addLayout(bar)

        self._space_summary = QLabel("提示：先点「开始空间透视」查看全盘 Top 占用与可清理大文件。")
        self._space_summary.setObjectName("SubTitle")
        self._space_summary.setWordWrap(True)
        hl.addWidget(self._space_summary)
        lay.addWidget(head_card)

        self._space_empty = EmptyStateWidget(
            "尚未进行空间占用扫描",
            "点击「开始空间透视」快速找出占用几十 GB 的目录（如 Windows.old、休眠文件、NVIDIA 解包缓存或大镜像）。",
            icon_text="C:",
            action_text="开始空间透视",
            on_action=self._run_space_scan,
        )
        lay.addWidget(self._space_empty)

        dirs_box = SectionCard("空间占用 Top 目录")
        dl = dirs_box.body_layout()
        self._space_dirs_table = QTableWidget(0, 4)
        self._space_dirs_table.setHorizontalHeaderLabels(["目录路径", "占比", "体积", "类型提示"])
        hdr = self._space_dirs_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._space_dirs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._space_dirs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._space_dirs_table.setMinimumHeight(210)
        dl.addWidget(self._space_dirs_table)
        self._space_dirs_box = dirs_box
        self._space_dirs_box.setVisible(False)
        lay.addWidget(self._space_dirs_box)

        files_box = SectionCard("大文件清单（>= 50 MB）")
        fl = files_box.body_layout()
        self._space_files_table = QTableWidget(0, 4)
        self._space_files_table.setHorizontalHeaderLabels(["文件路径", "大小", "分类", "安全建议"])
        fhdr = self._space_files_table.horizontalHeader()
        fhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        fhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        fhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        fhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._space_files_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._space_files_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._space_files_table.setMinimumHeight(210)
        fl.addWidget(self._space_files_table)
        self._space_files_box = files_box
        self._space_files_box.setVisible(False)
        lay.addWidget(self._space_files_box)

        lay.addStretch(1)
        area.setWidget(page)
        return area

    def _run_space_scan(self) -> None:
        root_dir = self._space_drive.currentData() or self._space_drive.currentText()
        self._space_scan_btn.setEnabled(False)
        self._space_pill.set_status("扫描中…", "accent")
        self._space_summary.setText(f"正在快速扫描 {root_dir}，请稍候…")

        def work():
            return space_analyzer.analyze_drive(root_dir)

        def on_done(res: dict) -> None:
            self._space_scan_btn.setEnabled(True)
            if not res.get("ok"):
                self._space_pill.set_status("扫描失败", "warn")
                self._space_summary.setText(res.get("msg", "扫描失败"))
                return
            used = fmt_size(int(res.get("used_bytes", 0)))
            free = fmt_size(int(res.get("free_bytes", 0)))
            free_pct = res.get("free_pct", 0.0)
            self._space_pill.set_status(
                f"可用 {free} ({free_pct}%)",
                "warn" if float(free_pct) < 15.0 else "ok",
            )
            self._space_summary.setText(f"{res.get('msg', '')} 已用 {used} · 剩余 {free}。")

            top_dirs = res.get("top_dirs", [])
            large_files = res.get("large_files", [])
            has_data = bool(top_dirs or large_files)
            self._space_empty.setVisible(not has_data)
            self._space_dirs_box.setVisible(bool(top_dirs))
            self._space_files_box.setVisible(bool(large_files))

            self._space_dirs_table.setRowCount(len(top_dirs))
            for i, d in enumerate(top_dirs):
                p_item = QTableWidgetItem(d["path"])
                p_item.setToolTip(d["path"])
                p_item.setData(Qt.ItemDataRole.UserRole, d["path"])
                self._space_dirs_table.setItem(i, 0, p_item)
                self._space_dirs_table.setItem(i, 1, QTableWidgetItem(f"{d['share_pct']}%"))
                self._space_dirs_table.setItem(i, 2, QTableWidgetItem(d["size_fmt"]))
                self._space_dirs_table.setItem(i, 3, QTableWidgetItem(d["category"]))

            self._space_files_table.setRowCount(len(large_files))
            for i, f in enumerate(large_files):
                p_item = QTableWidgetItem(f["path"])
                p_item.setToolTip(f["path"])
                p_item.setData(Qt.ItemDataRole.UserRole, f)
                self._space_files_table.setItem(i, 0, p_item)
                self._space_files_table.setItem(i, 1, QTableWidgetItem(f["size_fmt"]))
                self._space_files_table.setItem(i, 2, QTableWidgetItem(f["category"]))
                self._space_files_table.setItem(i, 3, QTableWidgetItem(f["hint"]))

        def on_err(tb: str) -> None:
            self._space_scan_btn.setEnabled(True)
            self._space_pill.set_status("扫描失败", "warn")
            self._space_summary.setText("扫描失败：" + error_tail(tb))

        run_task(work, on_done, on_err=on_err)

    def _selected_space_path(self) -> tuple[str, dict | None]:
        row_f = self._space_files_table.currentRow()
        if row_f >= 0 and self._space_files_table.hasFocus():
            it = self._space_files_table.item(row_f, 0)
            if it is not None and isinstance(it.data(Qt.ItemDataRole.UserRole), dict):
                info = it.data(Qt.ItemDataRole.UserRole)
                return info["path"], info
        row_d = self._space_dirs_table.currentRow()
        if row_d >= 0 and self._space_dirs_table.hasFocus():
            it = self._space_dirs_table.item(row_d, 0)
            if it is not None:
                return str(it.data(Qt.ItemDataRole.UserRole) or it.text()), None
        if row_f >= 0:
            it = self._space_files_table.item(row_f, 0)
            if it is not None and isinstance(it.data(Qt.ItemDataRole.UserRole), dict):
                info = it.data(Qt.ItemDataRole.UserRole)
                return info["path"], info
        if row_d >= 0:
            it = self._space_dirs_table.item(row_d, 0)
            if it is not None:
                return str(it.data(Qt.ItemDataRole.UserRole) or it.text()), None
        return "", None

    def _open_selected_space_item(self) -> None:
        path, _ = self._selected_space_path()
        if not path:
            self._space_summary.setText("请先选中一条目录或大文件。")
            return
        res = space_analyzer.open_in_explorer(path)
        self._space_summary.setText(res.get("msg", ""))

    def _delete_selected_large_file(self) -> None:
        row_f = self._space_files_table.currentRow()
        if row_f < 0:
            self._space_summary.setText("请先在下方「大文件清单」选中要删除的单个大文件。")
            return
        it = self._space_files_table.item(row_f, 0)
        info = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        if not isinstance(info, dict):
            return
        if not info.get("deletable", False):
            self._space_summary.setText(info.get("hint", "该文件受系统保护，禁止直接删除。"))
            return
        path = info["path"]
        if not confirm(
            self,
            "确认永久删除大文件",
            f"即将永久删除：\n{path}\n（大小 {info['size_fmt']}，不进回收站，不可撤销）\n\n确认删除吗？",
            danger=True,
        ):
            return
        res = space_analyzer.delete_large_file(path)
        self._space_summary.setText(res.get("msg", ""))
        if res.get("ok"):
            self._run_space_scan()
