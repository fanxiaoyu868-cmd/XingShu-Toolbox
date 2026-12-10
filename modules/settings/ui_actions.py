"""Settings panel secondary action handlers split from ``settings/panel.py``."""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QColorDialog, QFileDialog, QListWidgetItem

from ...core.admin import admin_msg, is_admin
from ...core.config import export_config, import_config, reset_config
from ...core.log import get_logger
from ...core.theme import (
    DEFAULT_ACCENT,
    MODE_SCHEDULE,
    apply,
    get_accent,
    get_mode,
    set_accent,
    set_mode,
    set_schedule,
)
from ...core.ui import error_tail

logger = get_logger()


class SettingsActionsMixin:
    """设置面板主题/审计/配置导入导出与高级检查动作。"""

    def _on_theme_changed(self, text: str) -> None:
        from PySide6.QtWidgets import QApplication
        from .usecases import general_view as gv

        mode = gv.theme_mode(text)
        set_mode(mode)
        apply(QApplication.instance(), mode)
        self._sync_schedule_enabled()
        if mode == MODE_SCHEDULE:
            self._save_schedule()

    def _sync_schedule_enabled(self) -> None:
        on = get_mode() == MODE_SCHEDULE
        self._dark_time.setEnabled(on)
        self._light_time.setEnabled(on)
        if not getattr(self, "_sched_time_connected", False):
            self._dark_time.timeChanged.connect(self._on_schedule_time_changed)
            self._light_time.timeChanged.connect(self._on_schedule_time_changed)
            self._sched_time_connected = True

    def _on_schedule_time_changed(self, *_args) -> None:
        if get_mode() == MODE_SCHEDULE:
            self._save_schedule()

    def _apply_accent(self, color: str) -> None:
        from PySide6.QtWidgets import QApplication

        set_accent(color)
        apply(QApplication.instance(), get_mode())
        self._update_accent_btn()

    def _pick_accent(self) -> None:
        from PySide6.QtGui import QColor

        col = QColorDialog.getColor(QColor(get_accent()), self, "选择强调色")
        if col.isValid():
            self._apply_accent(col.name())

    def _reset_accent(self) -> None:
        self._apply_accent(DEFAULT_ACCENT)

    def _update_accent_btn(self) -> None:
        acc = get_accent()
        self._accent_btn.setText(acc)
        self._accent_btn.setStyleSheet(f"color:{acc};")

    def _save_schedule(self) -> None:
        from .usecases import general_view as gv

        dark = self._dark_time.time().toString("HH:mm")
        light = self._light_time.time().toString("HH:mm")
        if not set_schedule(dark, light):
            a = gv.SCHEDULE_INVALID_ALERT
            self._sp_alert(self, a["title"], a["body"], level=a["level"])
            return

    def _check_update(self) -> None:
        from ... import __app_name__, __version__

        self._sp_alert(
            self, "检查更新",
            f"当前版本 v{__version__}\n\n{__app_name__}暂未提供在线更新通道，"
            "请关注项目发布页获取新版本。",
        )

    def _check_integrity(self) -> None:
        if not getattr(sys, "frozen", False):
            self._sp_alert(
                self, "校验程序完整性",
                "当前为源码运行模式（未打包），跳过文件校验。",
            )
            return
        self._integrity_btn.setEnabled(False)
        self._integrity_btn.setText("正在校验…")

        def work():
            import hashlib

            from ...core.result import Result

            path = sys.executable
            sha = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    sha.update(chunk)
            return Result(ok=True, msg="", extra={
                "path": path, "sha256": sha.hexdigest()}).as_dict()

        def on_done(res: dict) -> None:
            self._integrity_btn.setEnabled(True)
            self._integrity_btn.setText("校验程序完整性")
            self._sp_alert(
                self, "校验程序完整性",
                f"文件：{res.get('path', '')}\n\nSHA-256：\n{res.get('sha256', '')}\n\n"
                "请与官方发布页提供的哈希比对；若不一致说明文件可能已被篡改。",
            )

        def on_error(err: str) -> None:
            self._integrity_btn.setEnabled(True)
            self._integrity_btn.setText("校验程序完整性")
            self._sp_alert(self, "校验失败", f"读取文件失败：{error_tail(err)}", level="warn")

        self._sp_run_task(work, on_done, on_err=on_error)

    def _reset_settings(self) -> None:
        if not self._sp_confirm(
            self, "重置设置",
            "确定将所有设置恢复为默认吗？\n（不会撤销已应用的系统优化，仅重置工具箱配置）",
        ):
            return
        res = reset_config()
        if res["ok"]:
            try:
                from PySide6.QtWidgets import QApplication

                apply(QApplication.instance(), get_mode())
            except Exception as exc:  # noqa: BLE001
                logger.debug("reapply theme after reset failed: %s", exc)
            self._sp_alert(self, "重置完成", res["msg"] + "（主题已尝试即时生效；部分选项仍需重启）")
            self._load_values()
        else:
            self._sp_alert(self, "重置失败", res["msg"], level="warn")

    def _refresh_audit(self) -> None:
        """填充最近 N 条变更审计（新→旧）。"""
        from .usecases import audit_view as av

        if not hasattr(self, "_audit_list"):
            return
        self._audit_list.clear()
        for line in av.audit_rows(av.DEFAULT_LIMIT):
            self._audit_list.addItem(QListWidgetItem(line))

    def _export_audit(self) -> None:
        from ... import __app_name__

        path, selected = QFileDialog.getSaveFileName(
            self,
            "导出变更审计",
            f"{__app_name__}-变更审计.txt",
            "文本文件 (*.txt);;JSON 文件 (*.json)",
        )
        if not path:
            return
        fmt = "json" if (selected and "json" in selected.lower()) or path.lower().endswith(".json") else "txt"
        try:
            from ..audit.engine import export_changes

            res = export_changes(path, fmt)
        except Exception as exc:  # noqa: BLE001
            self._sp_alert(self, "导出失败", f"导出变更审计时出错：{error_tail(str(exc))}", level="warn")
            return
        if res.get("ok"):
            self._sp_alert(self, "导出成功", res.get("msg", ""))
        else:
            self._sp_alert(self, "导出失败", res.get("msg", "未知错误"), level="warn")

    def _open_backup_dir(self) -> None:
        path = self._backup_dir.text().strip()
        if os.path.isdir(path):
            os.startfile(path)
        else:
            self._sp_alert(self, "备份目录", f"目录不存在：{path}")

    def _on_restore_result(self, result: dict) -> None:
        msg = result.get("msg", "操作完成")
        if result.get("ok"):
            self._sp_alert(self, "恢复完成", msg)
        else:
            self._sp_alert(self, "恢复完成（部分失败）", msg, level="warn")

    def _create_restore_point(self) -> None:
        from ... import __app_name__

        if not is_admin():
            self._sp_alert(self, "需要管理员", admin_msg("创建系统还原点"), level="warn")
            return
        self._restore_point_btn.setEnabled(False)
        self._restore_point_btn.setText("正在创建…")

        def work():
            from ...core.restore_point import create_restore_point

            return create_restore_point(f"{__app_name__}-手动还原点")

        def on_done(r: dict) -> None:
            self._restore_point_btn.setEnabled(True)
            self._restore_point_btn.setText("创建系统还原点")
            if r.get("ok"):
                self._sp_alert(self, "系统还原点", r.get("msg", "已创建"))
            else:
                self._sp_alert(self, "创建失败", r.get("msg", "未知错误"), level="warn")

        def on_error(err: str) -> None:
            self._restore_point_btn.setEnabled(True)
            self._restore_point_btn.setText("创建系统还原点")
            self._sp_alert(self, "创建失败", f"创建系统还原点时发生错误：{error_tail(err)}", level="warn")

        self._sp_run_task(work, on_done, on_err=on_error)

    def _export_config(self) -> None:
        from ... import __app_name__

        path, _ = QFileDialog.getSaveFileName(
            self, "导出配置", f"{__app_name__}配置.json", "JSON 文件 (*.json)"
        )
        if not path:
            return
        res = export_config(path)
        if res["ok"]:
            self._sp_alert(self, "导出成功", res["msg"])
        else:
            self._sp_alert(self, "导出失败", res["msg"], level="warn")

    def _import_config(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入配置", "", "JSON 文件 (*.json)"
        )
        if not path:
            return
        res = import_config(path)
        if res["ok"]:
            try:
                from PySide6.QtWidgets import QApplication

                apply(QApplication.instance(), get_mode())
            except Exception as exc:  # noqa: BLE001
                logger.debug("reapply theme after import failed: %s", exc)
            self._sp_alert(self, "导入成功", res["msg"])
            self._load_values()
        else:
            self._sp_alert(self, "导入失败", res["msg"], level="warn")
