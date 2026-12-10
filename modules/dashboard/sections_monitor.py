"""Dashboard monitoring, visibility lifecycle & protection-state probes split from ``dashboard/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from ...core.config import poll_interval_ms
from ...core.registry import HKEY_LOCAL_MACHINE, read_value


def collect_protection_warnings() -> list[str]:
    """只读采集当前系统处于「降低防护」状态的条目（纯 HKLM 注册表快读）。"""
    warns: list[str] = []
    if read_value(
        HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
        "EnableLUA",
    ) == 0:
        warns.append("UAC 已关闭")
    if (
        read_value(
            HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Policies\Microsoft\Windows Defender\Real-Time Protection",
            "DisableRealtimeMonitoring",
        ) == 1
        or read_value(
            HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows Defender\Real-Time Protection",
            "DisableRealtimeMonitoring",
        ) == 1
    ):
        warns.append("Defender 实时防护已关闭")
    if (
        read_value(
            HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\DeviceGuard",
            "EnableVirtualizationBasedSecurity",
        ) == 0
    ):
        warns.append("VBS 虚拟化安全已关闭")
    if read_value(
        HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings",
        "PauseUpdatesExpiryTime",
    ):
        warns.append("Windows 更新已暂停")
    return warns


class DashboardMonitorMixin:
    """首页实时监控瓦片、GPU 状态、可见性周期控制与降低防护提示。"""

    def _build_gpu_monitor(self) -> QFrame:
        box = QFrame()
        box.setObjectName("SectionCard")
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        head = QHBoxLayout()
        name = QLabel("GPU 实时监控")
        name.setObjectName("CardTitle")
        head.addWidget(name)
        head.addStretch(1)
        self._gpu_mon_label = QLabel("检测中…")
        self._gpu_mon_label.setObjectName("ToolName")
        head.addWidget(self._gpu_mon_label)
        v.addLayout(head)

        self._gpu_mon_detail = QLabel("正在查询…")
        self._gpu_mon_detail.setObjectName("Mono")
        self._gpu_mon_detail.setWordWrap(True)
        v.addWidget(self._gpu_mon_detail)

        self._monitor_timer = QTimer(self)
        self._monitor_timer.setInterval(poll_interval_ms("monitor"))
        self._monitor_timer.timeout.connect(self._monitor_tick)
        self._gpu_timer = QTimer(self)
        self._gpu_timer.setInterval(poll_interval_ms("gpu"))
        self._gpu_timer.timeout.connect(self._gpu_tick)
        return box

    def _monitor_tick(self) -> None:
        if self._monitor_busy:
            return
        from ..tweaks.cleanup import memory_status
        from .system import get_cpu_usage, get_disk_usage

        def work():
            return {
                "cpu": get_cpu_usage(),
                "mem": memory_status(),
                "disk": get_disk_usage(),
            }

        def on_done(st: dict) -> None:
            from .usecases import panel_view as pv

            self._monitor_busy = False
            if not shiboken6.isValid(self):
                return
            tiles = pv.monitor_tiles(st)
            self._cpu_mon.set_value(tiles["cpu"][0])
            self._cpu_mon.set_sub(tiles["cpu"][1])
            self._cpu_mon.push_sample(st.get("cpu"))
            self._mem_mon.set_value(tiles["mem"][0])
            self._mem_mon.set_sub(tiles["mem"][1])
            self._mem_mon.push_sample((st.get("mem") or {}).get("used_percent"))
            self._disk_mon.set_value(tiles["disk"][0])
            self._disk_mon.set_sub(tiles["disk"][1])
            self._disk_mon.push_sample((st.get("disk") or {}).get("percent"))

        def on_error(_e: str) -> None:
            self._monitor_busy = False

        self._monitor_busy = True
        self._dp_run_task(work, on_done, on_err=on_error)

    def _gpu_tick(self) -> None:
        if self._gpu_busy:
            return
        from ..gpu.gpu_monitor import query_gpu
        from ...core.config import get

        index = int(get("gpu_monitor_index", 0) or 0)

        def work():
            return query_gpu(index=index)

        def on_done(gpu: dict) -> None:
            from .usecases import panel_view as pv

            self._gpu_busy = False
            if not shiboken6.isValid(self):
                return
            value, sub = pv.gpu_tile_live(gpu)
            self._gpu_mon.set_value(value)
            self._gpu_mon.set_sub(sub if gpu.get("available") else (sub or "不可用"))
            if gpu.get("available"):
                self._gpu_mon.push_sample(gpu.get("util_pct"))
            self._update_gpu_card(gpu)

        def on_error(_e: str) -> None:
            self._gpu_busy = False

        self._gpu_busy = True
        self._dp_run_task(work, on_done, on_err=on_error)

    def _update_gpu_card(self, st: dict) -> None:
        """刷新下方 GPU 监控卡（NVIDIA nvidia-smi 指标）。"""
        from .usecases import panel_view as pv

        label, detail = pv.gpu_card_texts(st)
        self._gpu_mon_label.setText(label)
        self._gpu_mon_detail.setText(detail)

    def _apply_protection_warns(self, warns: list[str]) -> None:
        if not hasattr(self, "_prot_warn_lbl"):
            return
        if warns:
            self._prot_warn_lbl.setText("⚠ 降低防护状态：" + " · ".join(warns))
            self._prot_warn_lbl.setVisible(True)
        else:
            self._prot_warn_lbl.setVisible(False)

    def showEvent(self, event):
        """首页可见：resume 轮询 + 立即刷一拍。"""
        super().showEvent(event)
        self._refresh()
        if hasattr(self, "_monitor_timer"):
            self._monitor_timer.setInterval(poll_interval_ms("monitor"))
            self._monitor_timer.start()
            self._monitor_tick()
        if hasattr(self, "_gpu_timer"):
            self._gpu_timer.setInterval(poll_interval_ms("gpu"))
            self._gpu_timer.start()
            self._gpu_tick()
        if hasattr(self, "_net_timer"):
            self._net_timer.setInterval(poll_interval_ms("net"))
            self._net_timer.start()
            self._net_tick()
        if self._gs_timer is not None:
            self._gs_timer.setInterval(poll_interval_ms("gs"))
            self._gs_timer.start()

    def hideEvent(self, event):
        """首页不可见：pause 全部监控 QTimer。"""
        super().hideEvent(event)
        if hasattr(self, "_monitor_timer"):
            self._monitor_timer.stop()
        if hasattr(self, "_gpu_timer"):
            self._gpu_timer.stop()
        if hasattr(self, "_net_timer"):
            self._net_timer.stop()
        if self._gs_timer is not None:
            self._gs_timer.stop()
