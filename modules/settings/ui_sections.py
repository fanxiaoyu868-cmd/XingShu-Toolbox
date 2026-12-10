"""Settings panel section builders split from ``settings/panel.py``."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTimeEdit,
)

from ...core.config import poll_interval_ms
from ...core.theme import get_mode
from ...core.widgets import SectionCard

#: 图吧皮肤风格强调色主题预设（名称, HEX）。
ACCENT_PRESETS: tuple[tuple[str, str], ...] = (
    ("经典蓝", "#4a6cff"),
    ("玩家国度红", "#e53935"),
    ("NVIDIA 绿", "#76b900"),
    ("赛博紫", "#8a4fff"),
    ("琥珀橙", "#e67e22"),
    ("碧波青", "#2ec4b6"),
)


class SettingsSectionsMixin:
    """设置面板各区块（常规与外观、备份与调度、高级）UI 构建。"""

    def _build_general(self) -> QFrame:
        box = SectionCard("常规")
        gv = box.body_layout()

        boot_box = SectionCard("启动与运行")
        bv = boot_box.body_layout()
        self._startup_chk = QCheckBox("开机自动启动工具箱")
        self._startup_chk.setToolTip("登录 Windows 后自动运行本工具箱（写入当前用户注册表 Run 项）")
        bv.addWidget(self._startup_chk)
        self._tray_chk = QCheckBox("关闭窗口时最小化到系统托盘")
        self._tray_chk.setToolTip("不勾选则点击窗口 × 直接退出程序")
        bv.addWidget(self._tray_chk)
        self._exit_confirm_chk = QCheckBox("退出时弹出确认对话框")
        self._exit_confirm_chk.setToolTip("点击关闭或退出菜单时先询问，避免误关")
        bv.addWidget(self._exit_confirm_chk)
        self._simple_mode_chk = QCheckBox("精简模式（界面更简洁，推荐新手）")
        self._simple_mode_chk.setToolTip(
            "隐藏系统优化等页面的高风险专家标签，仅保留常用与安全功能；"
            "改动后重启工具箱生效。")
        bv.addWidget(self._simple_mode_chk)
        gv.addWidget(boot_box)

        opt_box = SectionCard("开机自动优化")
        ov = opt_box.body_layout()
        self._auto_apply_chk = QCheckBox("启动时自动应用持久化优化")
        self._auto_apply_chk.setToolTip("启动后自动启用推荐电源计划（XOS 性能方案）与前台窗口调度（不会自动改服务/注册表高风险项）")
        ov.addWidget(self._auto_apply_chk)
        self._game_boot_chk = QCheckBox("开机自动应用游戏优化（推荐项）")
        self._game_boot_chk.setToolTip("登录后自动套用游戏模式、HAGS、关闭全屏优化等推荐优化；需管理员权限")
        ov.addWidget(self._game_boot_chk)
        self._net_boot_chk = QCheckBox("开机自动执行网络优化（推荐）")
        self._net_boot_chk.setToolTip("登录后自动套用 DNS 刷新、TCP 优化、网卡优化等（需管理员权限）")
        ov.addWidget(self._net_boot_chk)
        self._gs_auto_chk = QCheckBox("进游戏自动应用深度配置（本机已保存的游戏档案）")
        _gs_sec = max(1, poll_interval_ms("gs") // 1000)
        self._gs_auto_chk.setToolTip(
            f"启动工具箱后每 {_gs_sec} 秒扫描进程；命中「每游戏深度配置」中的 exe 时应用一次电源/网络/工作集。"
            "需管理员。勾选后**重启本工具箱生效**（与首页「开启自动侦测」共用同一 watcher，不会双开）。"
        )
        self._gs_auto_chk.toggled.connect(self._on_gs_auto_toggled)
        ov.addWidget(self._gs_auto_chk)
        self._gs_restore_chk = QCheckBox("游戏退出后回切电源到进游戏前方案")
        self._gs_restore_chk.setToolTip(
            "仅回切电源计划；依赖应用时记录的进游戏前 GUID。"
        )
        ov.addWidget(self._gs_restore_chk)
        self._gs_restore_net_chk = QCheckBox("游戏退出后关闭进游戏时开启的网络项")
        self._gs_restore_net_chk.setToolTip(
            "默认开启。仅关闭「进游戏前为关、却被深配置打开」的 TCP/AFD 等；"
            "进游戏前已是开的项不会误关。"
        )
        ov.addWidget(self._gs_restore_net_chk)
        self._gs_restore_adapter_chk = QCheckBox(
            "游戏退出后还原网卡高级属性（仅本会话优化过的网卡）"
        )
        self._gs_restore_adapter_chk.setToolTip(
            "默认开启。若该游戏深配置勾选了网卡优化，退出时仅还原本会话实际"
            "优化过的网卡（adapter_snapshot_keys），不影响其它网卡/用户手动优化。"
        )
        ov.addWidget(self._gs_restore_adapter_chk)
        self._adv_defender_chk = QCheckBox("显示 Defender 相关操作（暂停实时防护 / 清理隔离历史）")
        self._adv_defender_chk.setToolTip(
            "默认关闭。开启后「应用与防护」页会出现临时暂停 Windows Defender 实时防护的按钮"
            "（若当前是精简模式，需先在「常规」里关闭精简模式，该页才会显示），"
            "深度清理也会出现「Defender 隔离历史」目标。\n"
            "⚠ 暂停实时防护会让本机在这段时间失去防护；若系统开了「防篡改保护」则该操作会被阻止。"
            "每次执行都会写入变更审计。"
        )
        ov.addWidget(self._adv_defender_chk)
        gv.addWidget(opt_box)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(10)
        theme_lbl = QLabel("外观主题")
        theme_lbl.setMinimumWidth(72)
        theme_row.addWidget(theme_lbl)
        self._theme_combo = QComboBox()
        self._theme_combo.addItems(["跟随系统", "深色", "浅色", "定时切换"])
        from .usecases import general_view as _gv

        self._theme_combo.setCurrentIndex(_gv.theme_index(get_mode()))
        self._theme_combo.currentTextChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self._theme_combo, 1)
        gv.addLayout(theme_row)

        accent_row = QHBoxLayout()
        accent_row.setSpacing(10)
        accent_lbl = QLabel("强调色")
        accent_lbl.setMinimumWidth(72)
        accent_row.addWidget(accent_lbl)
        self._accent_btn = QPushButton()
        self._accent_btn.setObjectName("ThemeBtn")
        self._accent_btn.setToolTip("自定义界面强调色（按钮渐变、选中态、滑块等高亮）")
        self._accent_btn.clicked.connect(self._pick_accent)
        accent_row.addWidget(self._accent_btn, 1)
        accent_reset = QPushButton("恢复默认")
        accent_reset.clicked.connect(self._reset_accent)
        accent_row.addWidget(accent_reset)
        gv.addLayout(accent_row)
        self._accent_presets = QHBoxLayout()
        self._accent_presets.setSpacing(8)
        for skin_name, col in ACCENT_PRESETS:
            sw = QPushButton(skin_name)
            sw.setToolTip(f"切换为「{skin_name}」主题配色（{col}）")
            sw.setStyleSheet(
                f"background-color:{col}; color:#ffffff; border:none; "
                "border-radius:12px; padding:4px 10px; font-size:12px; font-weight:600;"
            )
            sw.clicked.connect(lambda _=False, c=col: self._apply_accent(c))
            self._accent_presets.addWidget(sw)
        self._accent_presets.addStretch(1)
        gv.addLayout(self._accent_presets)

        sched_row = QHBoxLayout()
        sched_row.setSpacing(10)
        sched_lbl = QLabel("切换时间")
        sched_lbl.setMinimumWidth(72)
        sched_row.addWidget(sched_lbl)
        sched_row.addWidget(QLabel("深色自"))
        self._dark_time = QTimeEdit()
        self._dark_time.setDisplayFormat("HH:mm")
        sched_row.addWidget(self._dark_time)
        sched_row.addWidget(QLabel("浅色自"))
        self._light_time = QTimeEdit()
        self._light_time.setDisplayFormat("HH:mm")
        sched_row.addWidget(self._light_time)
        sched_row.addStretch(1)
        gv.addLayout(sched_row)
        sched_hint = QLabel("仅在「定时切换」模式下生效；深色时间段可跨午夜（如 18:00 → 06:00）。")
        sched_hint.setObjectName("ToolDesc")
        sched_hint.setWordWrap(True)
        gv.addWidget(sched_hint)
        self._sync_schedule_enabled()

        gpu_row = QHBoxLayout()
        gpu_row.setSpacing(10)
        gpu_lbl = QLabel("监控显卡")
        gpu_lbl.setMinimumWidth(72)
        gpu_row.addWidget(gpu_lbl)
        self._gpu_combo = QComboBox()
        self._gpu_combo.setToolTip(
            "首页 GPU 监控读取哪张卡（NVML 设备索引）。多卡机器可在此选择；"
            "NVML 不可用或单卡时固定为自动（第一张）。"
        )
        try:
            from ..gpu.gpu_monitor import list_gpus

            gpus = list_gpus()
        except Exception:  # noqa: BLE001 - NVML 不可用等，退化为单「自动」项
            gpus = []
        if gpus:
            for g in gpus:
                self._gpu_combo.addItem(f"#{g['index']} {g['name']}", g["index"])
        else:
            self._gpu_combo.addItem("自动（第一张）", 0)
        gpu_row.addWidget(self._gpu_combo, 1)
        gv.addLayout(gpu_row)

        log_row = QHBoxLayout()
        log_row.setSpacing(10)
        log_lbl = QLabel("日志级别")
        log_lbl.setMinimumWidth(72)
        log_row.addWidget(log_lbl)
        self._log_combo = QComboBox()
        self._log_combo.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        log_row.addWidget(self._log_combo, 1)
        gv.addLayout(log_row)

        save_general = QPushButton("保存常规设置")
        save_general.setObjectName("Primary")
        save_general.clicked.connect(self._save_general)
        gv.addWidget(save_general)
        return box

    def _build_backup(self) -> QFrame:
        box = SectionCard("备份与恢复")
        bv = box.body_layout()

        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("备份目录"))
        self._backup_dir = QLineEdit()
        self._backup_dir.setReadOnly(True)
        dir_row.addWidget(self._backup_dir, 1)
        open_dir_btn = QPushButton("打开目录")
        open_dir_btn.clicked.connect(self._open_backup_dir)
        dir_row.addWidget(open_dir_btn)
        bv.addLayout(dir_row)

        restore_all_btn = QPushButton("一键恢复所有优化改动")
        restore_all_btn.setObjectName("DangerBtn")
        restore_all_btn.clicked.connect(self._restore_all)
        self._restore_all_btn = restore_all_btn
        bv.addWidget(restore_all_btn)
        hint = QLabel("会恢复注册表、前台窗口调度、服务组、NVIDIA 设置；电源计划需手动切回。")
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        bv.addWidget(hint)

        rp_row = QHBoxLayout()
        self._restore_point_btn = QPushButton("创建系统还原点")
        self._restore_point_btn.setToolTip("应用任何系统修改前建议先建立还原点（需管理员，对应 YuqiEngine 的还原点入口）")
        self._restore_point_btn.clicked.connect(self._create_restore_point)
        rp_row.addWidget(self._restore_point_btn)
        rp_row.addStretch(1)
        bv.addLayout(rp_row)
        rp_hint = QLabel("系统还原点由 Windows 系统保护管理，可在「系统属性→系统保护」中回退；与上方「一键恢复」互补。")
        rp_hint.setObjectName("SubTitle")
        rp_hint.setWordWrap(True)
        bv.addWidget(rp_hint)

        io_row = QHBoxLayout()
        export_btn = QPushButton("导出配置")
        export_btn.clicked.connect(self._export_config)
        import_btn = QPushButton("导入配置")
        import_btn.clicked.connect(self._import_config)
        io_row.addWidget(export_btn)
        io_row.addWidget(import_btn)
        io_row.addStretch(1)
        bv.addLayout(io_row)

        audit_box = SectionCard("变更审计")
        av = audit_box.body_layout()
        audit_hint = QLabel(
            "关键写路径（游戏模式 / gamesession / 场景档 / 一键恢复）的变更记录，"
            "仅追加审计，不参与系统还原。"
        )
        audit_hint.setObjectName("SubTitle")
        audit_hint.setWordWrap(True)
        av.addWidget(audit_hint)
        self._audit_list = QListWidget()
        self._audit_list.setMaximumHeight(140)
        av.addWidget(self._audit_list)
        arow = QHBoxLayout()
        refresh_audit = QPushButton("刷新审计")
        refresh_audit.clicked.connect(self._refresh_audit)
        export_audit = QPushButton("导出审计")
        export_audit.clicked.connect(self._export_audit)
        arow.addWidget(refresh_audit)
        arow.addWidget(export_audit)
        arow.addStretch(1)
        av.addLayout(arow)
        bv.addWidget(audit_box)

        sched_box = SectionCard("场景档定时（应用内轮询）")
        sv = sched_box.body_layout()
        sched_hint = QLabel(
            "应用内定时应用场景档（每分钟检查 HH:MM）；"
            "**不**写入 Windows 计划任务。执行时走场景档同一路径并记审计。"
        )
        sched_hint.setObjectName("SubTitle")
        sched_hint.setWordWrap(True)
        sv.addWidget(sched_hint)
        self._scheduler_enabled_chk = QCheckBox("启用场景档定时（总开关）")
        self._scheduler_enabled_chk.setToolTip(
            "默认关闭。开启后应用内后台线程每 60 秒检查到点任务；"
            "工具箱未运行时不会执行。"
        )
        sv.addWidget(self._scheduler_enabled_chk)
        self._sched_list = QListWidget()
        self._sched_list.setMaximumHeight(120)
        sv.addWidget(self._sched_list)
        srow = QHBoxLayout()
        self._sched_scene_combo = QComboBox()
        try:
            from ..scenes.engine import SCENES, SCENE_ORDER

            for k in SCENE_ORDER:
                cfg = SCENES.get(k)
                if cfg:
                    self._sched_scene_combo.addItem(cfg["name"], k)
        except Exception:  # noqa: BLE001
            self._sched_scene_combo.addItem("电竞档", "esports")
        srow.addWidget(self._sched_scene_combo, 1)
        self._sched_time_edit = QTimeEdit()
        self._sched_time_edit.setDisplayFormat("HH:mm")
        self._sched_time_edit.setToolTip("到点时刻（本地时钟 HH:MM）")
        srow.addWidget(self._sched_time_edit)
        self._sched_once_chk = QCheckBox("仅一次")
        self._sched_once_chk.setChecked(True)
        self._sched_once_chk.setToolTip("勾选=执行一次后删除；不勾选=每天到点执行")
        srow.addWidget(self._sched_once_chk)
        add_sched = QPushButton("添加")
        add_sched.clicked.connect(self._sched_add_job)
        srow.addWidget(add_sched)
        sv.addLayout(srow)
        srow2 = QHBoxLayout()
        del_sched = QPushButton("删除选中")
        del_sched.clicked.connect(self._sched_remove_job)
        srow2.addWidget(del_sched)
        en_sched = QPushButton("启用选中")
        en_sched.clicked.connect(self._sched_enable_job)
        srow2.addWidget(en_sched)
        dis_sched = QPushButton("停用选中")
        dis_sched.clicked.connect(self._sched_disable_job)
        srow2.addWidget(dis_sched)
        refresh_sched = QPushButton("刷新")
        refresh_sched.clicked.connect(self._refresh_scheduler_list)
        srow2.addWidget(refresh_sched)
        srow2.addStretch(1)
        sv.addLayout(srow2)
        bv.addWidget(sched_box)
        self._refresh_scheduler_list()
        self._refresh_audit()
        return box

    def _build_advanced(self) -> QFrame:
        box = SectionCard("高级")
        av = box.body_layout()

        self._check_update_btn = QPushButton("检查更新")
        self._check_update_btn.clicked.connect(self._check_update)
        av.addWidget(self._check_update_btn)

        self._integrity_btn = QPushButton("校验程序完整性")
        self._integrity_btn.setToolTip("计算本程序 exe 的 SHA-256，用于核对文件是否被篡改（约数秒，读文件较大）")
        self._integrity_btn.clicked.connect(self._check_integrity)
        av.addWidget(self._integrity_btn)

        self._reset_btn = QPushButton("重置所有设置")
        self._reset_btn.setObjectName("DangerBtn")
        self._reset_btn.clicked.connect(self._reset_settings)
        av.addWidget(self._reset_btn)
        hint = QLabel("重置仅恢复工具箱配置为默认（不会撤销已应用的系统优化），重启后生效。")
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        av.addWidget(hint)
        return box
