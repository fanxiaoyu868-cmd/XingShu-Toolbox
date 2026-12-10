"""网络加速面板：总览 KPI、DNS 智选测速、TCP 协议栈双层核验、网卡/MTU、Hosts/QoS、路径测试与端口。

整合自 ALit-NetworkOptimizer 与 XLST NetworkOptimizer V3 开源能力，
统一采用 Fluent 卡片网格、逐项状态胶囊与可展开真伪核验抽屉。
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.reboot_queue import record_pending, remove_pending
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, StatusPill
from .optimizer import master_optimize, restore_network_optimize
from .panel_stack_ops import NetworkStackOpsMixin
from .panel_tabs_ops import NetworkTabsOpsMixin
from .ui_tabs import NetworkTabsMixin, _NetStackRow


class NetworkPanel(NetworkTabsMixin, NetworkTabsOpsMixin, NetworkStackOpsMixin, QWidget):
    def __init__(self):
        super().__init__()
        self._dns_buttons: dict[str, QPushButton] = {}
        self._dns_rtts: dict[str, float | None] = {}
        self._port_rows_cache: list[tuple[str, dict]] = []
        self._stack_rows: dict[str, _NetStackRow] = {}
        self._port_filter_timer = QTimer(self)
        self._port_filter_timer.setSingleShot(True)
        self._port_filter_timer.setInterval(150)
        self._port_filter_timer.timeout.connect(self._apply_port_filter)
        self._init_ui()
        self._refresh_adapters()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(20, 16, 20, 16)
        cl.setSpacing(12)

        header = PageHeader(
            "网络加速",
            "融合 DNS 智选测速、TCP/AFD/NDIS 协议栈调优与双层核验、网卡节能清理、Hosts、游戏 QoS 与路径测试。",
        )
        self._net_pill = StatusPill("核验中…", "neutral")
        self._refresh_all_btn = QPushButton("刷新全页状态")
        self._refresh_all_btn.setObjectName("CompactBtn")
        self._refresh_all_btn.clicked.connect(self._refresh_all_state)
        header.add_action(self._net_pill)
        header.add_action(self._refresh_all_btn)
        cl.addWidget(header)

        self._admin_warn = QLabel(
            "⚠ 当前非管理员：修改协议栈、DNS、适配器属性、Hosts、游戏 QoS 与堆栈重置需要管理员权限；只读测速与端口查看可直接使用。"
        )
        self._admin_warn.setObjectName("WarnLabel")
        self._admin_warn.setWordWrap(True)
        cl.addWidget(self._admin_warn)

        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)
        self._kpi_dns_val = self._make_kpi_tile(kpi_grid, 0, "活动网卡与 DNS", "读取中…", "net")
        self._kpi_stack_val = self._make_kpi_tile(kpi_grid, 1, "协议栈核验", "0 / 7", "cpu")
        self._kpi_hosts_val = self._make_kpi_tile(kpi_grid, 2, "Hosts 规则", "检测中…", "mem")
        self._kpi_qos_val = self._make_kpi_tile(kpi_grid, 3, "游戏 QoS (DSCP 46)", "查询中…", "disk")
        for c in range(4):
            kpi_grid.setColumnStretch(c, 1)
        cl.addLayout(kpi_grid)

        tabs = QTabWidget()
        page_fast, page_stack, page_flow, page_read = (
            QWidget(), QWidget(), QWidget(), QWidget()
        )
        v_fast, v_stack, v_flow, v_read = [
            self._make_tab_layout(p) for p in (page_fast, page_stack, page_flow, page_read)
        ]

        self._build_fast_tab(v_fast)
        self._build_stack_tab(v_stack)
        self._build_flow_tab(v_flow)
        self._build_read_tab(v_read)

        tabs.addTab(page_fast, "一键与 DNS")
        tabs.addTab(page_stack, "协议栈与网卡")
        tabs.addTab(page_flow, "Hosts · QoS · 高级")
        tabs.addTab(page_read, "路径测试与端口")
        cl.addWidget(tabs, 1)

        self._status = QLabel("")
        self._status.setObjectName("WarnLabel")
        self._status.setWordWrap(True)
        self._status.setVisible(False)
        cl.addWidget(self._status)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        self._refresh_hosts_status()
        self._refresh_qos_status()
        self._refresh_tcp_states()
        QTimer.singleShot(0, self, self._refresh_hypomux_status)

    def _run_cmd(self, fn, ok_msg: str, then=None) -> None:
        self._set_feedback("执行中…")

        def done(r):
            if not shiboken6.isValid(self):
                return
            self._set_feedback(ok_msg if r[0] == 0 else f"失败：{r[1]}")
            if then is not None:
                then()

        run_task(
            fn,
            done,
            on_err=lambda e: self._set_feedback("执行失败：" + error_tail(e)),
        )

    def _refresh_all_state(self) -> None:
        self._refresh_adapters()
        self._refresh_hosts_status()
        self._refresh_qos_status()
        self._refresh_tcp_states()
        self._refresh_hypomux_status()
        self._set_feedback("已触发全页状态核验刷新。")

    def _master_optimize(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        if not confirm(
            self,
            "确认一键网络加速",
            "将应用推荐的网络加速组合（TCP/AFD/NDIS 参数、Netsh 全局及优先 DNS；均会在修改前自动备份）。\n"
            "部分底层协议栈参数（如 AFD）需重启系统后完全生效。\n是否继续？",
        ):
            return
        self._set_feedback("正在执行一键网络加速…")
        self._master_btn.setEnabled(False)
        self._master_btn.setText("执行中…")

        def work():
            return master_optimize()

        def on_done(r) -> None:
            if not shiboken6.isValid(self):
                return
            self._master_btn.setEnabled(True)
            self._master_btn.setText("网络一键加速")
            self._set_feedback(r.get("msg", "完成"))
            if r.get("ok"):
                record_pending("net:master", "网络协议栈优化 (AFD/TCP)")
            self._refresh_tcp_states()
            self._refresh_current_dns()

        def on_error(e: str) -> None:
            if not shiboken6.isValid(self):
                return
            self._master_btn.setEnabled(True)
            self._master_btn.setText("网络一键加速")
            self._set_feedback("加速失败：" + error_tail(e))

        run_task(work, on_done, on_err=on_error)

    def _restore_network_all(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        if not confirm(
            self,
            "确认还原网络优化",
            "将把 TCP 协议栈、Netsh 全局、DNS、Hosts 与游戏 QoS 还原至修改前/默认状态。是否继续？",
        ):
            return
        self._set_feedback("正在还原网络默认设置…")
        self._restore_net_btn.setEnabled(False)

        def on_done(r: dict) -> None:
            if not shiboken6.isValid(self):
                return
            self._restore_net_btn.setEnabled(True)
            self._set_feedback(r.get("msg", "完成"))
            if r.get("ok"):
                remove_pending("net:master")
            self._refresh_tcp_states()
            self._refresh_hosts_status()
            self._refresh_qos_status()
            self._sync_dns_restore_btn()
            self._refresh_current_dns()

        run_task(
            restore_network_optimize,
            on_done,
            on_err=lambda e: (
                self._restore_net_btn.setEnabled(True),
                self._set_feedback("还原网络优化失败：" + error_tail(e)),
            ),
        )
