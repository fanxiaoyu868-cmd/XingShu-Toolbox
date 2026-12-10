# -*- coding: utf-8 -*-
"""PCI 设备 MSI 中断模式管理界面（内嵌于核心调度台第 3 页签）。"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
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

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import SectionCard
from . import msi_mode

logger = get_logger()

_FILTER_ITEMS = (
    ("全部关键设备", ""),
    ("待开启推荐设备（GPU/网卡/NVMe）", "_REC_PENDING"),
    ("显卡 (Display)", "Display"),
    ("网卡 (Net)", "Net"),
    ("USB 控制器 (USB)", "USB"),
    ("存储/音频控制器", "_STORAGE_MEDIA"),
)


class MsiPanel(QWidget):
    """PCI 设备 MSI 中断管理子面板（全异步读 / 管理员 + 二次确认写）。"""

    def __init__(self, embedded: bool = True) -> None:
        super().__init__()
        self._embedded = embedded
        self._devices: list[dict] = []
        self._filtered: list[dict] = []
        self._init_ui()
        self._refresh_devices()

    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(8, 12, 8, 12) if self._embedded else root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        box = SectionCard(
            "PCI 设备 MSI 中断与优先级（对标 MSI Utility v3）",
            "将显卡、网卡、USB 与存储控制器切换为 MSI 消息信号中断模式，减少传统共享 IRQ 排队导致的 DPC 延迟尖峰；改前自动备份，可单卡/全量还原。",
        )
        gv = box.body_layout()

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("类别筛选："))
        self._filter = QComboBox()
        for label, key in _FILTER_ITEMS:
            self._filter.addItem(label, key)
        self._filter.currentIndexChanged.connect(self._render_table)
        top.addWidget(self._filter)
        self._btn_refresh = QPushButton("刷新设备")
        self._btn_refresh.clicked.connect(self._refresh_devices)
        top.addWidget(self._btn_refresh)
        top.addStretch(1)
        gv.addLayout(top)

        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels(["类别", "设备名称", "MSI 状态", "中断优先级", "推荐建议", "设备 PnP ID"])
        self._table.setColumnWidth(0, 100)
        self._table.setColumnWidth(1, 220)
        self._table.setColumnWidth(2, 85)
        self._table.setColumnWidth(3, 90)
        self._table.setColumnWidth(4, 130)
        self._table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._table.setMinimumHeight(260)
        gv.addWidget(self._table)

        opt_row = QHBoxLayout()
        self._high_prio = QCheckBox("启用时同时设为高优先级 High（推荐仅对独立显卡/竞技网卡勾选）")
        self._high_prio.setChecked(False)
        opt_row.addWidget(self._high_prio)
        opt_row.addStretch(1)
        gv.addLayout(opt_row)

        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        self._btn_enable = QPushButton("启用 MSI 模式")
        self._btn_enable.setObjectName("Primary")
        self._btn_enable.clicked.connect(lambda: self._on_apply(True))
        act_row.addWidget(self._btn_enable)

        self._btn_disable = QPushButton("关闭 MSI 模式")
        self._btn_disable.clicked.connect(lambda: self._on_apply(False))
        act_row.addWidget(self._btn_disable)

        self._btn_restore = QPushButton("还原所选设备")
        self._btn_restore.clicked.connect(self._on_restore)
        act_row.addWidget(self._btn_restore)
        act_row.addStretch(1)
        gv.addLayout(act_row)

        self._status = QLabel("正在枚举 PCI 设备…")
        self._status.setObjectName("SubTitle")
        self._status.setWordWrap(True)
        gv.addWidget(self._status)

        root.addWidget(box)
        root.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _refresh_devices(self) -> None:
        self._status.setText("正在读取 PCI 中断表…")
        run_task(
            msi_mode.list_pci_msi_devices,
            self._on_devices_loaded,
            on_err=self._on_err,
        )

    def _on_devices_loaded(self, rows: list[dict]) -> None:
        if not shiboken6.isValid(self):
            return
        self._devices = list(rows or [])
        self._render_table()
        self._status.setText(f"已检测到 {len(self._devices)} 个支持中断管理的关键 PCI 设备。")

    def _on_err(self, err: str) -> None:
        logger.warning("MSI 设备操作异常：%s", err)
        if not shiboken6.isValid(self):
            return
        self._status.setText(f"操作失败：{error_tail(err)}")

    def _render_table(self) -> None:
        flt = str(self._filter.currentData() or "")
        if flt == "_REC_PENDING":
            shown = [
                d for d in self._devices
                if d["device_class"] in ("Display", "Net", "SCSIAdapter") and d["msi_supported"] != 1
            ]
        elif flt == "_STORAGE_MEDIA":
            shown = [d for d in self._devices if d["device_class"] in ("SCSIAdapter", "HDC", "MEDIA")]
        elif flt:
            shown = [d for d in self._devices if d["device_class"] == flt]
        else:
            shown = list(self._devices)
        self._filtered = shown

        self._table.setRowCount(len(shown))
        for r, item in enumerate(shown):
            msi_v = item["msi_supported"]
            msi_txt = "已启用" if msi_v == 1 else ("未启用" if msi_v == 0 else "未配置")
            vals = (
                item["class_label"],
                item["name"],
                msi_txt,
                item["priority_label"],
                item.get("recommend") or msi_mode.recommend_msi(item["device_class"], msi_v),
                item["pnp_id"],
            )
            for c, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                if c == 0:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(r, c, cell)
        if shown and self._table.currentRow() < 0:
            self._table.selectRow(0)

    def _selected_device(self) -> dict | None:
        row = self._table.currentRow()
        if 0 <= row < len(self._filtered):
            return self._filtered[row]
        return None

    def _on_apply(self, enable: bool) -> None:
        dev = self._selected_device()
        if not dev:
            self._status.setText("请先在列表中选择一个 PCI 设备。")
            return
        if not is_admin():
            self._status.setText(admin_msg("修改 PCI 设备 MSI 中断模式"))
            return
        prio = 3 if (enable and self._high_prio.isChecked()) else None
        action_cn = "启用 MSI 模式" if enable else "关闭 MSI 模式"
        extra = "\n同时将中断优先级设为：高 (3)" if prio == 3 else ""
        if not confirm(
            self,
            f"确认{action_cn}",
            f"设备：{dev['name']}\n标识：{dev['pnp_id']}{extra}\n\n"
            "写入前会自动备份原始值，可随时点「还原所选设备」撤销。\n"
            "注意：部分老旧集成声卡/网卡不支持 MSI 可能导致短暂无声或断网，确认继续？",
            danger=True,
        ):
            return
        self._status.setText(f"正在对 {dev['name']} {action_cn}…")
        run_task(
            lambda pid=dev["pnp_id"], en=enable, pr=prio: msi_mode.apply_msi_mode(
                pid, enable=en, priority=pr
            ),
            self._on_write_done,
            on_err=self._on_err,
        )

    def _on_restore(self) -> None:
        dev = self._selected_device()
        if not dev:
            self._status.setText("请先在列表中选择一个 PCI 设备。")
            return
        if not is_admin():
            self._status.setText(admin_msg("还原 PCI 设备 MSI 中断模式"))
            return
        if not confirm(
            self,
            "确认还原 MSI 设置",
            f"将 {dev['name']}（{dev['pnp_id']}）还原为工具首次修改前的原始设置？",
            danger=True,
        ):
            return
        self._status.setText(f"正在还原 {dev['name']}…")
        run_task(
            lambda pid=dev["pnp_id"]: msi_mode.restore_msi_mode(pid),
            self._on_write_done,
            on_err=self._on_err,
        )

    def _on_write_done(self, res: dict) -> None:
        if not shiboken6.isValid(self):
            return
        msg = res.get("msg", "操作完成")
        self._status.setText(msg)
        self._refresh_devices()
