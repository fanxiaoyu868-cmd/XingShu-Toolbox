"""「前台窗口调度」tab：CPU 调度相关系统策略的预设应用 / 恢复 / 状态刷新。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ....core.admin import admin_msg, is_admin
from ....core.taskrun import run_task
from ....core.widgets import SectionCard
from .. import win32sched


class Win32TabMixin:
    """由 ``TweaksPanel`` 继承；``self`` 即主面板。"""

    def _build_win32_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(14)

        info = SectionCard("Win32PrioritySeparation 调度说明")
        iv = info.body_layout()
        self._win32_status = QLabel("当前值：读取中…")
        self._win32_status.setObjectName("SubTitle")
        iv.addWidget(self._win32_status)
        iv.addWidget(QLabel("直接调整 Windows 系统调度设置；软件关闭后仍然有效，可恢复到首次修改前的值。"))
        layout.addWidget(info)

        preset_group = SectionCard("选择使用场景")
        pv = preset_group.body_layout()
        self._win32_combo = QComboBox()
        for name, (_, desc) in win32sched.PRESETS.items():
            self._win32_combo.addItem(f"{name} — {desc}")
        pv.addWidget(self._win32_combo)

        explain = QHBoxLayout()
        good = SectionCard("适合什么时候用")
        gv = good.body_layout()
        self._win32_good = QLabel()
        self._win32_good.setWordWrap(True)
        gv.addWidget(self._win32_good)
        explain.addWidget(good)
        bad = SectionCard("可能有什么影响")
        bv = bad.body_layout()
        self._win32_bad = QLabel("CPU 满载时后台任务可能获得更少处理时间；不会直接提高所有游戏帧率。")
        self._win32_bad.setWordWrap(True)
        bv.addWidget(self._win32_bad)
        explain.addWidget(bad)
        pv.addLayout(explain)
        layout.addWidget(preset_group)

        custom = QHBoxLayout()
        custom.addWidget(QLabel("自定义值"))
        self._win32_custom = QSpinBox()
        self._win32_custom.setRange(0, 63)
        self._win32_custom.setDisplayIntegerBase(16)
        custom.addWidget(self._win32_custom)
        custom.addWidget(QLabel("支持十进制 0-63 或十六进制 0x00-0x3F"))
        custom.addStretch(1)
        layout.addLayout(custom)

        btns = QHBoxLayout()
        restore_btn = QPushButton("恢复首次修改前设置")
        restore_btn.clicked.connect(self._win32_restore)
        apply_btn = QPushButton("应用所选方案")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._win32_apply)
        refresh_btn = QPushButton("刷新状态")
        refresh_btn.clicked.connect(self._refresh_win32)
        btns.addWidget(restore_btn)
        btns.addWidget(apply_btn)
        btns.addWidget(refresh_btn)
        btns.addStretch(1)
        layout.addLayout(btns)
        layout.addStretch(1)

        self._win32_combo.currentIndexChanged.connect(self._win32_desc_changed)
        self._win32_desc_changed()
        self._refresh_win32()
        return page

    def _win32_desc_changed(self) -> None:
        name = list(win32sched.PRESETS.keys())[self._win32_combo.currentIndex()]
        value, desc = win32sched.PRESETS[name]
        self._win32_good.setText(desc)
        self._win32_custom.setValue(value)

    def _refresh_win32(self) -> None:
        current = win32sched.get_current_preset()
        val = win32sched.get_current_value()
        self._win32_status.setText(
            f"当前值：{current}" + (f" (0x{val:02X} / {val})" if val is not None else "")
        )

    def _win32_apply(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg("应用前台窗口调度"))
            return
        if not self._begin_operation():
            return
        val = int(self._win32_custom.value())
        self._status.setText(f"正在应用 0x{val:02X}…")
        run_task(
            lambda v=val: win32sched.apply_value(v),
            lambda r: self._on_result(r),
            on_err=self._on_worker_error,
        )

    def _win32_restore(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg("恢复前台窗口调度"))
            return
        if not self._begin_operation():
            return
        run_task(
            win32sched.restore,
            lambda r: self._on_result(r),
            on_err=self._on_worker_error,
        )

    # 电源计划已迁移至「电源中心」独立模块，避免与「电源方案」入口重复。

    # NVIDIA 预设（DRS 备份恢复 / 动态 P-State / 驱动硬锁）已迁移至「DLSS 模型」模块，
    # 见 modules.dlss.panel 的「NVIDIA 全局预设」分组，避免与 DLSS 驱动级配置重复。
