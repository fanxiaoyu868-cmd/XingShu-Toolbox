"""System optimisation panel with tabs.

Tabs: 系统设置, 内存优化, 前台窗口调度, 启动项, 应用与防护, 系统安全.
系统安全自 v1.2.19 起作为本页 tab（原独立一级页已并入）。
「应用与防护」提供合规的应用管理 / Defender / Edge 入口。

各 tab 的构建与业务方法已拆分至 ``modules.tweaks.ui``；本文件保留
``TweaksPanel`` 主类骨架与共享操作生命周期（busy / 结果 / 错误 / TTL 状态刷新）。
"""
from __future__ import annotations

import shiboken6
import time

from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget

from ...core.admin import is_admin
from ...core.taskrun import run_task
from ...core.widgets import PageHeader
from .ui import (
    ApptoolsTabMixin,
    DebloatPanel,
    MemoryTabMixin,
    SettingsTabMixin,
    StartupTabMixin,
    Win32TabMixin,
    build_security_tab,
)
from .ui.tab_settings import SETTINGS_TWEAKS
from .ui.tweak_card import TweakCard


class TweaksPanel(
    SettingsTabMixin,
    MemoryTabMixin,
    Win32TabMixin,
    StartupTabMixin,
    ApptoolsTabMixin,
    QWidget,
):
    def __init__(self):
        super().__init__()
        self._cards: dict[str, TweakCard] = {}
        self._busy = 0
        self._states_at = 0.0
        self._refreshing_states = False
        self._init_ui()
        self._refresh_registry_states(force=True)

    def _init_ui(self) -> None:
        from ...core.ui_mode import simple_mode
        from .ui.tabs_plan import TAB_GROUPS, TAB_ORDER, visible_tab_labels

        simple = simple_mode()
        visible = visible_tab_labels(simple)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        sub_txt = ("开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 系统安全（精简模式）"
                   if simple else
                   "开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 服务遥测 · 专家工具")
        self._header = PageHeader("系统与去臃肿", sub_txt)
        self._mode_toggle_btn = QPushButton("精简模式" if simple else "极客全量")
        self._mode_toggle_btn.setObjectName("CompactBtn")
        self._mode_toggle_btn.setToolTip("即时切换精简模式 / 极客全量模式（无需重启）")
        self._mode_toggle_btn.clicked.connect(self._toggle_mode_inline)
        self._header.add_action(self._mode_toggle_btn)
        root.addWidget(self._header)

        self._admin_warn = QLabel("当前未以管理员身份运行，部分优化项无法应用。请关闭程序后右键 → 以管理员身份运行。")
        self._admin_warn.setObjectName("WarnLabel")
        self._admin_warn.setVisible(not is_admin())
        root.addWidget(self._admin_warn)

        _ = TAB_GROUPS
        builders = {
            "开箱去臃肿": self._build_debloat_tab,
            "系统设置": self._build_settings_tab,
            "外设与桌面": self._build_experience_tab,
            "启动与右键": self._build_startup_tab,
            "内存优化": self._build_memory_tab,
            "服务与遥测": self._build_services_backend_tab,
            "前台窗口调度": self._build_win32_tab,
            "应用与防护": self._build_apptools_tab,
        }
        self._tab_builders = builders
        tabs = QTabWidget()
        self._tabs = tabs
        self._built_tabs: dict[str, QWidget] = {}
        for label in visible:
            if label == "系统安全":
                # 系统安全（原独立一级页，v1.2.19 并入本页，保留原面板逻辑）
                self._security_panel = build_security_tab()
                w = self._security_panel
            else:
                w = builders[label]()
            self._built_tabs[label] = w
            tabs.addTab(w, label)
        root.addWidget(tabs, 1)
        hidden = [t for t in TAB_ORDER if t not in visible]
        self._simple_hint = QLabel(
            "精简模式：已隐藏专家标签（" + " / ".join(hidden) + "）；"
            "在「设置 → 常规与外观 → 精简模式」取消勾选或点右上角按钮即可即时显示。")
        self._simple_hint.setObjectName("ToolDesc")
        self._simple_hint.setWordWrap(True)
        self._simple_hint.setVisible(bool(simple and hidden))
        root.addWidget(self._simple_hint)

        self._status = QLabel("")
        self._status.setVisible(False)
        root.addWidget(self._status)

    def _build_debloat_tab(self) -> QWidget:
        return DebloatPanel(embedded=True, on_open_appx=lambda: self.select_tab_by_key("apptools"))

    def _build_experience_tab(self) -> QWidget:
        from ..experience.panel import ExperiencePanel

        return ExperiencePanel(embedded=True)

    def _build_services_backend_tab(self) -> QWidget:
        from ..backend.panel import BackendPanel
        from ..services.panel import ServicesPanel

        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        sub_tabs = QTabWidget()
        self._sub_services = ServicesPanel(embedded=True)
        self._sub_backend = BackendPanel(embedded=True)
        sub_tabs.addTab(self._sub_services, "系统服务预设")
        sub_tabs.addTab(self._sub_backend, "隐私与计划任务")
        lay.addWidget(sub_tabs, 1)
        box._sub_tabs = sub_tabs
        return box

    def select_tab_by_key(self, key: str) -> None:
        k = (key or "").strip().lower()
        target_map = {
            "debloat": "开箱去臃肿",
            "settings": "系统设置",
            "experience": "外设与桌面",
            "peripheral": "外设与桌面",
            "desktop": "外设与桌面",
            "startup": "启动与右键",
            "autoruns": "启动与右键",
            "memory": "内存优化",
            "security": "系统安全",
            "services": "服务与遥测",
            "backend": "服务与遥测",
            "privacy": "服务与遥测",
            "win32": "前台窗口调度",
            "apptools": "应用与防护",
            "appx": "应用与防护",
        }
        want = target_map.get(k, "开箱去臃肿")
        from .ui.tabs_plan import EXPERT_TABS

        if want in EXPERT_TABS and want not in self._built_tabs:
            self._toggle_mode_inline()
        if hasattr(self, "_tabs"):
            for i in range(self._tabs.count()):
                if self._tabs.tabText(i) == want:
                    self._tabs.setTabVisible(i, True)
                    self._tabs.setCurrentIndex(i)
                    if want == "服务与遥测":
                        w = self._tabs.widget(i)
                        st = getattr(w, "_sub_tabs", None)
                        if st is not None:
                            st.setCurrentIndex(1 if k in ("backend", "privacy") else 0)
                    break

    def _toggle_mode_inline(self) -> None:
        win = self.window()
        toggler = getattr(win, "toggle_simple_mode_live", None)
        if callable(toggler):
            toggler()
            return
        from ...core.config import set_config
        from ...core.ui_mode import simple_mode

        nxt = not simple_mode()
        set_config("simple_mode", nxt)
        self.apply_ui_mode(nxt)

    def apply_ui_mode(self, simple: bool) -> None:
        """热切换精简/极客标签可见性（懒构建缺失的专家页）。"""
        from .ui import tabs_plan

        simple = bool(simple)
        visible = set(tabs_plan.visible_tab_labels(simple))
        if hasattr(self, "_header"):
            self._header.sub_label.setText(
                "开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 系统安全（精简模式）"
                if simple else
                "开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 服务遥测 · 专家工具"
            )
        if hasattr(self, "_mode_toggle_btn"):
            self._mode_toggle_btn.setText("精简模式" if simple else "极客全量")
        if hasattr(self, "_tabs"):
            for label in tabs_plan.TAB_ORDER:
                if label in visible and label not in self._built_tabs:
                    if label == "系统安全":
                        self._security_panel = build_security_tab()
                        w = self._security_panel
                    else:
                        w = self._tab_builders[label]()
                    self._built_tabs[label] = w
                    self._tabs.addTab(w, label)
            for i in range(self._tabs.count()):
                lbl = self._tabs.tabText(i)
                self._tabs.setTabVisible(i, lbl in visible)
        if hasattr(self, "_simple_hint"):
            hidden = [t for t in tabs_plan.TAB_ORDER if t not in visible]
            self._simple_hint.setVisible(bool(simple and hidden))
            if hidden:
                self._simple_hint.setText(
                    "精简模式：已隐藏专家标签（" + " / ".join(hidden) + "）；"
                    "在「设置 → 常规与外观 → 精简模式」取消勾选或点右上角按钮即可即时显示。"
                )

    def apply_search_query(self, query: str) -> bool:
        """切回「系统设置」页签并把关键词填入搜索框定位卡片。"""
        if hasattr(self, "_tabs"):
            for i in range(self._tabs.count()):
                if self._tabs.tabText(i) == "系统设置":
                    self._tabs.setCurrentIndex(i)
                    break
        edits = self.findChildren(QLineEdit, "TweakSearchEdit")
        for ed in edits:
            ed.setText(str(query or ""))
        return bool(edits)

    # ------------------------------------------------------------------
    # Common
    # ------------------------------------------------------------------
    def _set_status(self, text: str) -> None:
        t = (text or "").strip()
        self._status.setText(t)
        self._status.setVisible(bool(t) and t != "就绪")

    def _begin_operation(self) -> bool:
        if self._busy > 0:
            self._set_status("上一项操作仍在进行，请稍候…")
            return False
        self._busy = 1
        return True

    def _end_operation(self) -> None:
        self._busy = 0

    def _on_worker_error(self, traceback_text: str) -> None:
        self._end_operation()
        from ...core.ui import error_tail

        self._set_status(f"操作失败：{error_tail(traceback_text)}")
        from ...core.log import get_logger

        get_logger().error("tweak task raised: %s", traceback_text)

    def _refresh_registry_states(self, force: bool = False) -> None:
        # 含 PowerShell/powercfg 慢查询：切页 60s 内不重复全量重查
        now = time.monotonic()
        if (
            not force
            and not self._refreshing_states
            and self._states_at
            and (now - self._states_at) < 60
        ):
            return
        if self._refreshing_states:
            return
        self._refreshing_states = True

        def work():
            #: 清单与建卡同源（`SETTINGS_TWEAKS`）—— 这里若只读注册表那 28 张，
            #: 新挂上来的音频卡会永远显示「检测中…」，而没有任何判据会红。
            return {t.id: t.read() for t in SETTINGS_TWEAKS}

        def on_done(states: dict) -> None:
            self._refreshing_states = False
            self._states_at = time.monotonic()
            if not shiboken6.isValid(self):
                return
            for tid, card in self._cards.items():
                card.update_state(states)
            self._set_status("已读取优化项状态")

        def on_error(err: str) -> None:
            self._refreshing_states = False
            self._states_at = time.monotonic()
            self._on_worker_error(err)

        run_task(work, on_done, on_err=on_error)

    def _on_result(self, result: dict) -> None:
        self._end_operation()
        if not isinstance(result, dict):
            result = {}
        ok = bool(result.get("ok", True))
        msg = result.get("msg", "操作完成")
        self._set_status(f"{'' if ok else '操作失败：'}{msg}")
        self._refresh_registry_states(force=True)
        # 应用/恢复 前台窗口调度后同步刷新"当前值"标签（此前需手动点"刷新状态"）
        if hasattr(self, "_win32_status"):
            self._refresh_win32()

    def showEvent(self, event):
        super().showEvent(event)
        self._admin_warn.setVisible(not is_admin())
        self._refresh_registry_states()
        #: 精简模式下「前台窗口调度」标签不构造 ⇒ 它的控件也不存在，
        #: 这里必须问一句，否则每次切到本页都会 AttributeError（实测撞到过）。
        if hasattr(self, "_win32_status"):
            self._refresh_win32()
        # 页面可见时才启动内存/自动清理轮询（不可见时暂停，省资源）
        if hasattr(self, "_cleanup_timer") and not self._cleanup_timer.isActive():
            self._cleanup_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "_cleanup_timer"):
            self._cleanup_timer.stop()
