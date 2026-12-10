"""设置页拓展切片：场景调度列表、日志回读、驱动盘点与配置档对照构建。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
)

from ...core import paths
from ...core.admin import admin_msg, is_admin
from ...core.config import set_config
from ...core.ui import error_tail
from ...core.widgets import SectionCard


class SettingsExtraMixin:
    """由 ``SettingsPanel`` 继承的次级工具标签与管理控件切片。"""

    def _refresh_scheduler_list(self) -> None:
        if not hasattr(self, "_sched_list"):
            return
        from .usecases import scheduler_jobs as uc

        state = uc.load_state()
        self._scheduler_enabled_chk.blockSignals(True)
        self._scheduler_enabled_chk.setChecked(bool(state.get("enabled")))
        self._scheduler_enabled_chk.blockSignals(False)
        self._sched_list.clear()
        for it in state.get("items") or []:
            row = QListWidgetItem(str(it.get("text") or ""))
            if it.get("id"):
                row.setData(0x0100, it["id"])
            self._sched_list.addItem(row)

    def _sched_selected_id(self) -> str | None:
        item = self._sched_list.currentItem() if hasattr(self, "_sched_list") else None
        if not item:
            return None
        jid = item.data(0x0100)
        return str(jid) if jid else None

    def _sched_save_master_switch(self) -> bool:
        from .usecases import scheduler_jobs as uc

        on = self._scheduler_enabled_chk.isChecked() if hasattr(self, "_scheduler_enabled_chk") else False
        rule = uc.master_switch_rule(on)
        if rule["warn_title"]:
            from . import panel as sp

            sp.alert(self, rule["warn_title"], rule["warn_body"], level="warn")
            self._scheduler_enabled_chk.blockSignals(True)
            self._scheduler_enabled_chk.setChecked(False)
            self._scheduler_enabled_chk.blockSignals(False)
        set_config("scheduler_enabled", bool(rule["on"]))
        return bool(rule["on"])

    def _sched_add_job(self) -> None:
        from . import panel as sp
        from .usecases import scheduler_jobs as uc

        if not self._sched_save_master_switch():
            sp.alert(self, "场景档定时", "请先勾选并保存「启用场景档定时」（需管理员）。", level="warn")
            return
        if not is_admin():
            sp.alert(self, "需要管理员", admin_msg("场景档定时"))
            return
        scene = self._sched_scene_combo.currentData()
        at = self._sched_time_edit.time().toString("HH:mm")
        once = self._sched_once_chk.isChecked()
        if not sp.confirm(
            self,
            "确认添加调度任务",
            f"将在每天/一次 {at} 应用「{self._sched_scene_combo.currentText()}」。\n"
            "需工具箱运行且总开关开启；会修改电源等系统设置。是否继续？",
            danger=True,
        ):
            return
        res = uc.add_job(scene, at, once)
        if res.get("exception"):
            sp.alert(self, "添加失败", error_tail(str(res.get("msg"))), level="warn")
            return
        if res.get("ok"):
            sp.alert(self, "调度", res.get("msg", "已添加"))
        else:
            sp.alert(self, "调度", res.get("msg", "添加失败"), level="warn")
        self._refresh_scheduler_list()

    def _sched_remove_job(self) -> None:
        from . import panel as sp
        from .usecases import scheduler_jobs as uc

        jid = self._sched_selected_id()
        if not jid:
            sp.alert(self, "场景档定时", "请先在列表中选中任务。", level="warn")
            return
        if not sp.confirm(self, "删除调度任务", f"确定删除任务 {jid} 吗？", danger=True):
            return
        res = uc.remove_job(jid)
        if res.get("exception"):
            sp.alert(self, "删除失败", error_tail(str(res.get("msg"))), level="warn")
            return
        if not res.get("ok"):
            sp.alert(self, "调度", res.get("msg", "删除失败"), level="warn")
        self._refresh_scheduler_list()

    def _sched_enable_job(self) -> None:
        from . import panel as sp
        from .usecases import scheduler_jobs as uc

        jid = self._sched_selected_id()
        if not jid:
            return
        res = uc.enable_job(jid)
        if res.get("exception"):
            sp.alert(self, "调度", error_tail(str(res.get("msg"))), level="warn")
        else:
            self._sched_save_master_switch()
        self._refresh_scheduler_list()

    def _sched_disable_job(self) -> None:
        from . import panel as sp
        from .usecases import scheduler_jobs as uc

        jid = self._sched_selected_id()
        if not jid:
            return
        res = uc.disable_job(jid)
        if res.get("exception"):
            sp.alert(self, "调度", error_tail(str(res.get("msg"))), level="warn")
        self._refresh_scheduler_list()

    def _build_logview(self) -> QFrame:
        box = SectionCard("日志查看")
        lv = box.body_layout()
        hint = QLabel(
            "回读本工具自己的日志（修复与警告都写在里面），只读，不打开外部程序。"
            "日志按 2MB×4 轮转；较大的日志只读到尾部一段，状态行会如实说明。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        lv.addWidget(hint)
        self._logview_path = QLabel("")
        self._logview_path.setObjectName("SubTitle")
        self._logview_path.setWordWrap(True)
        self._logview_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lv.addWidget(self._logview_path)
        row = QHBoxLayout()
        row.setSpacing(10)
        from .usecases import log_view as lv_

        row.addWidget(QLabel("级别"))
        self._logview_level = QComboBox()
        self._logview_level.addItems(list(lv_.LEVEL_OPTIONS))
        self._logview_level.currentIndexChanged.connect(self._refresh_log_view)
        row.addWidget(self._logview_level)
        row.addWidget(QLabel("行数"))
        self._logview_lines = QComboBox()
        self._logview_lines.addItems([str(n) for n in lv_.LINES_OPTIONS])
        self._logview_lines.setCurrentText("400")
        self._logview_lines.currentIndexChanged.connect(self._refresh_log_view)
        row.addWidget(self._logview_lines)
        self._logview_btn = QPushButton("刷新")
        self._logview_btn.clicked.connect(self._refresh_log_view)
        row.addWidget(self._logview_btn)
        row.addStretch(1)
        lv.addLayout(row)
        self._logview_status = QLabel("尚未读取。")
        self._logview_status.setObjectName("SubTitle")
        self._logview_status.setWordWrap(True)
        lv.addWidget(self._logview_status)
        self._logview_text = QPlainTextEdit()
        self._logview_text.setReadOnly(True)
        self._logview_text.setMaximumHeight(180)
        lv.addWidget(self._logview_text)
        return box

    def _refresh_log_view(self) -> None:
        if not hasattr(self, "_logview_text"):
            return
        from ...core import log as core_log
        from .usecases import log_view as lv_

        self._logview_path.setText(lv_.path_text(str(core_log.log_file()), str(core_log.log_dir())))
        level = lv_.level_param(self._logview_level.currentText())
        try:
            max_lines = int(self._logview_lines.currentText())
        except ValueError:
            max_lines = 400
        lines, stats = core_log.read_tail(max_lines=max_lines, level=level)
        self._logview_text.setPlainText("\n".join(lines))
        self._logview_status.setText(lv_.status_text(stats))

    def _build_health_pointer(self) -> QFrame:
        box = SectionCard("系统健康（已移至首页）")
        v = box.body_layout()
        tip = QLabel(
            "本工具的「系统健康」与首页的「一键诊断」用的是同一份只读探针层"
            "（`health.read_probes`）。现在体检项并入首页诊断结果一起给出，"
            "这一格只留去向说明；本页保留日志查看与驱动存储盘点。"
        )
        tip.setObjectName("SubTitle")
        tip.setWordWrap(True)
        v.addWidget(tip)
        return box

    def _build_drivers(self) -> QFrame:
        box = SectionCard("驱动存储盘点（只读）")
        dv = box.body_layout()
        hint = QLabel(
            "用 pnputil /enum-drivers 列出第三方驱动包，不改系统。"
            "导出是「装了新驱动之后想回去」唯一的原始依据；单包可达数 GiB，"
            "所以只能逐条点名导出，导出前会显示目标盘剩余空间。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        dv.addWidget(hint)
        self._drv_list = QListWidget()
        self._drv_list.setMaximumHeight(150)
        dv.addWidget(self._drv_list)
        self._drv_status = QLabel("尚未盘点。")
        self._drv_status.setWordWrap(True)
        self._drv_status.setObjectName("SubTitle")
        dv.addWidget(self._drv_status)
        drow = QHBoxLayout()
        self._drv_refresh_btn = QPushButton("刷新盘点")
        self._drv_refresh_btn.clicked.connect(self._refresh_drivers)
        drow.addWidget(self._drv_refresh_btn)
        self._drv_export_btn = QPushButton("导出选中项…")
        self._drv_export_btn.setToolTip("把选中的那一个驱动包原样复制到目录（不含删除动作，需选中一行）")
        self._drv_export_btn.clicked.connect(self._export_driver)
        drow.addWidget(self._drv_export_btn)
        drow.addStretch(1)
        dv.addLayout(drow)

        hint2 = QLabel(
            "自检本机环境共六项：管理员身份、显卡与驱动、驱动级设置、外部命令、"
            "系统还原、回滚快照。「驱动级设置」通过 NVIDIA 官方 nvapi64.dll 读写，"
            "其结构体尺寸为本机实测标定值。换显卡或换驱动后若不再匹配，"
            "本检测会明确指出，不会静默伪装。此检测只读、不改任何设置。"
        )
        hint2.setObjectName("SubTitle")
        hint2.setWordWrap(True)
        dv.addWidget(hint2)
        self._compat_status = QLabel("尚未检测。")
        self._compat_status.setWordWrap(True)
        self._compat_status.setObjectName("SubTitle")
        dv.addWidget(self._compat_status)
        crow = QHBoxLayout()
        self._compat_btn = QPushButton("环境能力自检")
        self._compat_btn.setToolTip(
            "只读自检六项：管理员身份 / 显卡与驱动 / 驱动级设置 / 外部命令 / "
            "系统还原 / 回滚快照。都不改任何设置。"
        )
        self._compat_btn.clicked.connect(self._refresh_compat)
        crow.addWidget(self._compat_btn)
        crow.addStretch(1)
        dv.addLayout(crow)
        return box

    def _refresh_compat(self) -> None:
        from . import panel as sp

        self._compat_btn.setEnabled(False)
        self._compat_btn.setText("自检中…")

        def work():
            from ..diagnose import engine as diag

            return diag.collect_capabilities()

        def on_done(rows) -> None:
            from .usecases import system_views as sv

            self._compat_btn.setEnabled(True)
            self._compat_btn.setText("环境能力自检")
            self._compat_status.setText(sv.compat_text(rows))

        def on_error(err: str) -> None:
            self._compat_btn.setEnabled(True)
            self._compat_btn.setText("环境能力自检")
            self._compat_status.setText("自检异常：" + error_tail(err))

        sp.run_task(work, on_done, on_err=on_error)

    def _refresh_drivers(self) -> None:
        from . import panel as sp

        self._drv_refresh_btn.setEnabled(False)
        self._drv_refresh_btn.setText("盘点中…")

        def work():
            from ..drivers import engine as drv

            return drv.list_drivers()

        def on_done(res: dict) -> None:
            from .usecases import system_views as sv

            self._drv_refresh_btn.setEnabled(True)
            self._drv_refresh_btn.setText("刷新盘点")
            items = res.get("items") or []
            self._drv_list.clear()
            for it in items:
                rendered = sv.driver_row(it)
                row = QListWidgetItem(rendered["text"])
                row.setToolTip(rendered["tooltip"])
                row.setData(Qt.UserRole, dict(it))
                self._drv_list.addItem(row)
            self._drv_status.setText(sv.driver_status_text(res))

        def on_error(err: str) -> None:
            self._drv_refresh_btn.setEnabled(True)
            self._drv_refresh_btn.setText("刷新盘点")
            self._drv_list.clear()
            self._drv_status.setText("盘点异常")
            sp.alert(self, "驱动盘点", f"盘点失败：{error_tail(err)}", level="warn")

        sp.run_task(work, on_done, on_err=on_error)

    def _build_profiles(self) -> QFrame:
        box = SectionCard("配置档（跨机分享这套优化组合）")
        pv = box.body_layout()
        hint = QLabel(
            "导出：把本机全部优化项连同读不出的状态一起记下来。\n"
            "对照：读别人给的档，列出「会改动 / 已相同 / 本机没有 / 需管理员 / 读不出依据」各几项。\n"
            "应用：只改「会改动」桶，且必须先对照过；单项失败不回滚已应用项。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        pv.addWidget(hint)
        self._prof_view = QListWidget()
        self._prof_view.setMaximumHeight(150)
        pv.addWidget(self._prof_view)
        prow = QHBoxLayout()
        self._prof_export_btn = QPushButton("导出本机配置档…")
        self._prof_export_btn.clicked.connect(self._export_profile)
        prow.addWidget(self._prof_export_btn)
        self._prof_plan_btn = QPushButton("对照配置档…")
        self._prof_plan_btn.clicked.connect(self._plan_profile)
        prow.addWidget(self._prof_plan_btn)
        self._prof_apply_btn = QPushButton("应用配置档…")
        self._prof_apply_btn.setToolTip("必须先「对照配置档」，应用按钮才会亮；应用走各卡自己的备份")
        self._prof_apply_btn.setEnabled(False)
        self._prof_apply_btn.clicked.connect(self._apply_profile)
        prow.addWidget(self._prof_apply_btn)
        prow.addStretch(1)
        pv.addLayout(prow)
        self._prof_path = ""
        self._prof_plan: dict | None = None
        return box

    def _build_xshub_bundle_card(self) -> QFrame:
        box = SectionCard("整机配置迁移包（.xshub）")
        bv = box.body_layout()
        hint = QLabel(
            "一键打包工具箱全部设置偏好（主题/强调色/精简模式/轮询周期）、"
            "每游戏护航库与优化状态快照，适合重装 Windows 或换机迁移。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        bv.addWidget(hint)
        bundle_row = QHBoxLayout()
        self._xshub_export_btn = QPushButton("导出整机迁移包 (.xshub)")
        self._xshub_export_btn.setObjectName("CompactPrimary")
        self._xshub_export_btn.setToolTip("打包全部设置偏好 + 游戏护航库 + 已应用优化项快照，重装系统一键迁移")
        self._xshub_export_btn.clicked.connect(self._export_xshub_bundle)
        bundle_row.addWidget(self._xshub_export_btn)
        self._xshub_import_btn = QPushButton("导入整机迁移包 (.xshub)…")
        self._xshub_import_btn.setObjectName("CompactBtn")
        self._xshub_import_btn.setToolTip("校验并合并导入工具箱配置与游戏护航配置")
        self._xshub_import_btn.clicked.connect(self._import_xshub_bundle)
        bundle_row.addWidget(self._xshub_import_btn)
        bundle_row.addStretch(1)
        bv.addLayout(bundle_row)
        return box

    def _export_xshub_bundle(self) -> None:
        from ...core.ui import notify
        from . import bundle_sync
        from . import panel as sp

        suggested = paths.app_data_path("xingshu_backup.xshub")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出整机配置迁移包", suggested, "星枢迁移包 (*.xshub);;JSON 文件 (*.json)"
        )
        if not path:
            return
        res = bundle_sync.export_bundle(path)
        self._prof_view.clear()
        self._prof_view.addItem(str(res.get("msg") or ""))
        if res.get("ok"):
            notify(self, "整机迁移包导出完成", str(res.get("msg") or ""), tone="ok")
        else:
            sp.alert(self, "导出迁移包", str(res.get("msg") or "导出失败"), level="warn")

    def _import_xshub_bundle(self) -> None:
        from ...core.ui import notify
        from . import bundle_sync
        from . import panel as sp

        path, _ = QFileDialog.getOpenFileName(
            self, "选择整机配置迁移包", paths.app_data_dir(), "星枢迁移包 (*.xshub);;JSON 文件 (*.json)"
        )
        if not path:
            return
        info = bundle_sync.inspect_bundle(path)
        if not info.get("ok"):
            sp.alert(self, "迁移包校验失败", str(info.get("msg") or "格式无效"), level="warn")
            return
        if not sp.confirm(
            self,
            "确认导入整机迁移包",
            f"来源版本：v{info.get('app_version') or '未知'} · 导出时间：{info.get('exported_at') or '未知'}\n"
            f"包含：{info.get('config_keys', 0)} 项设置偏好 · "
            f"{info.get('game_count', 0)} 个游戏配置 · {info.get('tweak_count', 0)} 条优化快照\n\n"
            "设置偏好将更新为包内值，游戏库采用安全合并（不覆盖已有深配置）。是否继续？",
        ):
            return
        res = bundle_sync.import_bundle(path)
        self._prof_view.clear()
        self._prof_view.addItem(str(res.get("msg") or ""))
        if res.get("ok"):
            self._load_values()
            notify(self, "整机迁移包已合并导入", str(res.get("msg") or ""), tone="ok")
        else:
            sp.alert(self, "导入失败", str(res.get("msg") or "导入失败"), level="warn")

    def _export_profile(self) -> None:
        from ..profiles import engine as prof
        from . import panel as sp

        suggested = paths.app_data_path("xingshu_profile.json")
        path, _ = QFileDialog.getSaveFileName(self, "导出配置档", suggested, "JSON 文件 (*.json)")
        if not path:
            return
        self._prof_export_btn.setEnabled(False)
        self._prof_export_btn.setText("导出中…")

        def work():
            return prof.export_profile(path)

        def on_done(res: dict) -> None:
            from .usecases import profiles_view as pv

            self._prof_export_btn.setEnabled(True)
            self._prof_export_btn.setText("导出本机配置档…")
            self._prof_view.clear()
            for line in pv.export_rows(res):
                self._prof_view.addItem(line)
            if not res.get("ok"):
                sp.alert(self, "导出配置档", str(res.get("msg") or "导出失败"), level="warn")

        def on_error(err: str) -> None:
            self._prof_export_btn.setEnabled(True)
            self._prof_export_btn.setText("导出本机配置档…")
            sp.alert(self, "导出配置档", f"导出失败：{error_tail(err)}", level="error")

        sp.run_task(work, on_done, on_err=on_error)

    def _plan_profile(self) -> None:
        from ..profiles import engine as prof
        from . import panel as sp

        path, _ = QFileDialog.getOpenFileName(
            self, "选择要对照的配置档", paths.app_data_dir(), "JSON 文件 (*.json)"
        )
        if not path:
            return
        self._prof_plan_btn.setEnabled(False)
        self._prof_plan_btn.setText("对照中…")

        def work():
            return prof.plan_profile(path)

        def on_done(res: dict) -> None:
            from .usecases import profiles_view as pv

            self._prof_plan_btn.setEnabled(True)
            self._prof_plan_btn.setText("对照配置档…")
            self._prof_view.clear()
            for line in pv.plan_rows(res):
                self._prof_view.addItem(line)
            if not res.get("ok"):
                self._prof_path = ""
                self._prof_plan = None
                self._prof_apply_btn.setEnabled(False)
                return
            self._prof_path = path
            self._prof_plan = res
            self._prof_apply_btn.setEnabled(True)

        def on_error(err: str) -> None:
            self._prof_plan_btn.setEnabled(True)
            self._prof_plan_btn.setText("对照配置档…")
            self._prof_apply_btn.setEnabled(False)
            sp.alert(self, "对照配置档", f"对照失败：{error_tail(err)}", level="warn")

        sp.run_task(work, on_done, on_err=on_error)
