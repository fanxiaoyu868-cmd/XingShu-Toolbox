"""Settings panel.

Sections:
* 常规        — 开机自启动、托盘、启动自动优化、日志级别、外观主题
* 备份与恢复  — 一键恢复所有改动、系统还原点、配置导入导出
* 高级        — 更新检查、重置设置
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QFileDialog,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core import paths
from ...core.admin import is_admin
from ...core.config import (
    get_config,
    is_startup_launch_enabled,
    set_config,
    set_startup_launch,
)
from ...core.taskrun import run_task
from ...core.theme import get_mode, get_schedule
from ...core.ui import alert, confirm, error_tail
from ...core.widgets import PageHeader
from .ui_actions import SettingsActionsMixin
from .ui_extra import SettingsExtraMixin
from .ui_sections import ACCENT_PRESETS as _ACCENT_PRESETS, SettingsSectionsMixin
from .ui_winget import WingetTabMixin

_ = _ACCENT_PRESETS  # re-exported for callers/theme tests if needed


class SettingsPanel(
    WingetTabMixin, SettingsSectionsMixin, SettingsActionsMixin, SettingsExtraMixin, QWidget
):
    def __init__(self):
        super().__init__()
        self._init_ui()
        self._load_values()

    def _sp_run_task(self, *a, **kw):
        return run_task(*a, **kw)

    def _sp_alert(self, *a, **kw):
        return alert(*a, **kw)

    def _sp_confirm(self, *a, **kw):
        return confirm(*a, **kw)

    def export_config_bundle(self) -> None:
        """命令面板呼出整机迁移包导出。"""
        self._export_xshub_bundle()

    def apply_ui_mode(self, simple: bool) -> None:
        """同步精简模式复选框状态（热切换时保持视图一致）。"""
        if hasattr(self, "_simple_mode_chk"):
            self._simple_mode_chk.blockSignals(True)
            self._simple_mode_chk.setChecked(bool(simple))
            self._simple_mode_chk.blockSignals(False)

    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(18)

        root.addWidget(PageHeader("设置与装机", "WinGet 装机运行库 · 工具箱外观与行为 · 备份与整机迁移"))

        self._tabs = QTabWidget()
        self._tabs.setMinimumHeight(560)
        self._tabs.addTab(self._scroll_tab(self._build_general()), "常规与外观")
        self._tabs.addTab(self._build_winget_tab(), "装机运行库 (WinGet)")
        self._tabs.addTab(self._scroll_tab(self._build_backup()), "备份与调度")
        self._tabs.addTab(
            self._scroll_tab(self._build_health_pointer(), self._build_logview(),
                             self._build_drivers()),
            "体检与日志")
        self._tabs.addTab(
            self._scroll_tab(
                self._build_profiles(),
                self._build_xshub_bundle_card(),
                self._build_advanced(),
            ),
            "配置档与高级")

        from ..feedback.panel import FeedbackPanel

        self._feedback_panel = FeedbackPanel(embedded=True)
        self._tabs.addTab(self._feedback_panel, "反馈与报告")

        root.addWidget(self._tabs, 1)
        outer.addWidget(page)

    def select_tab_by_key(self, key: str) -> None:
        k = (key or "").strip().lower()
        mapping = {
            "general": 0,
            "winget": 1,
            "backup": 2,
            "health": 3,
            "logs": 3,
            "bundle": 4,
            "profiles": 4,
            "feedback": 5,
        }
        if k in mapping and hasattr(self, "_tabs"):
            self._tabs.setCurrentIndex(mapping[k])

    @staticmethod
    def _scroll_tab(*boxes) -> QScrollArea:
        """把一个或多个既有分组装进一个可滚动的标签页。"""
        area = QScrollArea()
        area.setWidgetResizable(True)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(4, 14, 4, 14)
        lay.setSpacing(18)
        for box in boxes:
            lay.addWidget(box)
        lay.addStretch(1)
        area.setWidget(content)
        return area

    # ------------------------------------------------------------------
    # 加载 / 保存
    # ------------------------------------------------------------------
    def _load_values(self) -> None:
        from .usecases import general_view as gv

        cfg = get_config()
        self._startup_chk.setChecked(is_startup_launch_enabled())
        self._tray_chk.setChecked(cfg.get("minimize_to_tray", True))
        self._simple_mode_chk.setChecked(cfg.get("simple_mode", True))
        self._auto_apply_chk.setChecked(cfg.get("auto_apply_tweaks", False))
        self._game_boot_chk.setChecked(cfg.get("game_optimize_on_boot", False))
        self._net_boot_chk.setChecked(cfg.get("network_optimize_on_boot", False))
        self._gs_auto_chk.blockSignals(True)
        self._gs_auto_chk.setChecked(cfg.get("game_session_auto", False))
        self._gs_auto_chk.blockSignals(False)
        self._gs_restore_chk.setChecked(cfg.get("game_session_restore_exit", True))
        self._gs_restore_net_chk.setChecked(cfg.get("game_session_restore_network", True))
        self._gs_restore_adapter_chk.setChecked(cfg.get("game_session_restore_adapter", True))
        self._adv_defender_chk.setChecked(cfg.get("advanced_defender", False))
        self._exit_confirm_chk.setChecked(cfg.get("confirm_on_exit", False))
        self._log_combo.setCurrentText(cfg.get("log_level", "INFO"))
        want_idx = int(cfg.get("gpu_monitor_index", 0) or 0)
        avail = [self._gpu_combo.itemData(i) for i in range(self._gpu_combo.count())]
        gpu = gv.gpu_index_choice(want_idx, avail)
        if gpu["index"] is not None:
            self._gpu_combo.setCurrentIndex(self._gpu_combo.findData(gpu["index"]))
        if gpu["correct"]:
            set_config("gpu_monitor_index", gpu["correct_to"])

        self._theme_combo.blockSignals(True)
        self._theme_combo.setCurrentIndex(gv.theme_index(get_mode()))
        self._theme_combo.blockSignals(False)

        self._update_accent_btn()
        dark_at, light_at = get_schedule()
        self._dark_time.setTime(QTime.fromString(dark_at, "HH:mm"))
        self._light_time.setTime(QTime.fromString(light_at, "HH:mm"))
        self._sync_schedule_enabled()

        self._backup_dir.setText(gv.backup_dir_display(cfg.get("backup_dir", ""),
                                                       paths.app_data_dir()))

    def _on_gs_auto_toggled(self, checked: bool) -> None:
        from .usecases import general_view as gv

        g = gv.gs_auto_toggle_guard(checked, is_admin())
        if not g["revert"]:
            return
        a = g["alert"]
        alert(self, a["title"], a["body"], level=a["level"])
        self._gs_auto_chk.blockSignals(True)
        self._gs_auto_chk.setChecked(False)
        self._gs_auto_chk.blockSignals(False)

    def _save_general(self) -> None:
        from .usecases import general_view as gv

        wanted = self._startup_chk.isChecked()
        res = set_startup_launch(wanted)
        if not res["ok"]:
            alert(self, "开机自启动", res["msg"], level="warn")
        unsaved: list[str] = []

        def save(key: str, value) -> None:
            if not set_config(key, value):
                unsaved.append(key)

        save("minimize_to_tray", self._tray_chk.isChecked())
        save("simple_mode", self._simple_mode_chk.isChecked())
        save("auto_apply_tweaks", self._auto_apply_chk.isChecked())
        save("game_optimize_on_boot", self._game_boot_chk.isChecked())
        save("network_optimize_on_boot", self._net_boot_chk.isChecked())
        d = gv.gs_auto_decision(self._gs_auto_chk.isChecked(), is_admin())
        if d["alert"]:
            a = d["alert"]
            alert(self, a["title"], a["body"], level=a["level"])
        save("game_session_auto", d["value"])
        save("game_session_restore_exit", self._gs_restore_chk.isChecked())
        save("game_session_restore_network", self._gs_restore_net_chk.isChecked())
        save("game_session_restore_adapter", self._gs_restore_adapter_chk.isChecked())
        save("advanced_defender", self._adv_defender_chk.isChecked())
        save("confirm_on_exit", self._exit_confirm_chk.isChecked())
        save("log_level", self._log_combo.currentText())
        save("gpu_monitor_index", self._gpu_combo.currentData())
        if hasattr(self, "_scheduler_enabled_chk"):
            self._sched_save_master_switch()
        self._save_schedule()
        a = gv.unsaved_alert(unsaved) or gv.saved_alert()
        alert(self, a["title"], a["body"], level=a["level"])

    # ------------------------------------------------------------------
    # 危险写入口（保留在 SettingsPanel 上以便 verify_ui_confirm 审计）
    # ------------------------------------------------------------------
    def _export_driver(self) -> None:
        from ..dashboard.system import get_disk_usage
        from ..drivers import engine as drv
        from .usecases import system_views as sv

        cur = self._drv_list.currentItem()
        item = cur.data(Qt.UserRole) if cur is not None else None
        if not isinstance(item, dict):
            check0 = sv.export_precheck(None, "", None)
            alert(self, check0["title"], check0["body"], level=check0["warn_level"] or "warn")
            return
        published = str(item.get("published") or "")
        dest = QFileDialog.getExistingDirectory(self, "选择导出目录", drv.default_backup_dir())
        if not dest:
            return
        free_gb = (get_disk_usage(os.path.abspath(dest)[:2] + "\\") or {}).get("free_gb")
        check = sv.export_precheck(item, dest, free_gb)
        if not check["allow"]:
            if check["warn_level"]:
                alert(self, check["title"], check["body"], level=check["warn_level"])
            else:
                alert(self, check["title"], check["body"])
            return
        if not confirm(self, check["title"], check["body"], danger=check["danger"],
                       confirm_text="导出"):
            return

        self._drv_export_btn.setEnabled(False)
        self._drv_export_btn.setText("导出中…")

        def work():
            return drv.export_driver(published, dest)

        def on_done(res: dict) -> None:
            self._drv_export_btn.setEnabled(True)
            self._drv_export_btn.setText("导出选中项…")
            self._drv_status.setText(str(res.get("msg") or "导出未返回结果"))
            if not res.get("ok"):
                alert(self, "导出驱动包", str(res.get("msg") or "导出失败"), level="warn")

        def on_error(err: str) -> None:
            self._drv_export_btn.setEnabled(True)
            self._drv_export_btn.setText("导出选中项…")
            self._drv_status.setText("导出异常")
            alert(self, "导出驱动包", f"导出失败：{error_tail(err)}", level="error")

        run_task(work, on_done, on_err=on_error)

    def _apply_profile(self) -> None:
        from ..profiles import engine as prof
        from .usecases import profiles_view as pv

        check = pv.apply_precheck(self._prof_path, self._prof_plan)
        if not check["allow"]:
            level = check.get("warn_level") or ""
            if level:
                alert(self, check["title"], check["body"], level=level)
            else:
                alert(self, check["title"], check["body"])
            return
        if not confirm(self, check["title"], check["body"], danger=check["danger"],
                       confirm_text="确认应用"):
            return

        path = self._prof_path
        self._prof_apply_btn.setEnabled(False)
        self._prof_apply_btn.setText("应用中…")

        def work():
            return prof.apply_profile(path, confirm=True)

        def on_done(res: dict) -> None:
            self._prof_apply_btn.setEnabled(True)
            self._prof_apply_btn.setText("应用配置档…")
            self._prof_view.clear()
            for line in pv.apply_rows(res):
                self._prof_view.addItem(line)

        def on_error(err: str) -> None:
            self._prof_apply_btn.setEnabled(True)
            self._prof_apply_btn.setText("应用配置档…")
            alert(self, "应用配置档", f"应用异常：{error_tail(err)}", level="error")

        run_task(work, on_done, on_err=on_error)

    def _restore_all(self) -> None:
        from ..tweaks.restore_all import list_restore_items

        try:
            items = list_restore_items()
        except Exception:  # noqa: BLE001
            items = []
        lines = []
        for it in items:
            mark = "●" if it.get("present") else "○"
            detail = f"：{it['detail']}" if it.get("detail") else ""
            lines.append(f"{mark} {it['name']}{detail}")
        preview = "\n".join(lines) if lines else "（清单读取失败）"
        if not confirm(
            self,
            "一键恢复 — 变更清单预览",
            "将按下列范围尝试恢复（有备份才改写；无备份项可能「无需恢复」）：\n\n"
            + preview
            + "\n\n确定继续执行恢复吗？",
            danger=True,
        ):
            return
        self._restore_all_btn.setEnabled(False)

        def work():
            from ..tweaks.restore_all import restore_all

            return restore_all()

        def on_done(result: dict) -> None:
            self._restore_all_btn.setEnabled(True)
            self._on_restore_result(result)

        def on_error(err: str) -> None:
            self._restore_all_btn.setEnabled(True)
            alert(self, "恢复失败", f"恢复过程中发生错误：{error_tail(err)}", level="warn")

        run_task(work, on_done, on_err=on_error)
