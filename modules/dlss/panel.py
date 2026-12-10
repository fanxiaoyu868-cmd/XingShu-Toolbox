"""显卡与游戏优化面板（v1.2.9 统一入口）。

v1.2.9 起本页合并原「显卡与 DLSS」与「三角洲优化」两个页面，统一入口与布局：

* 游戏 DLSS 管理：扫描游戏库、替换/还原 DLSS DLL（dlss-swapper 思路）。
* NVIDIA 驱动预设（nProfile）：扫描 .nip 预设；**v1.2.9 新增原生应用引擎**——
  直接通过 NvAPI DRS 写入驱动配置，**无需安装/运行 NVIDIA Profile Inspector**，
  内置预设（如 Dun极意）在其它机器上开箱即用；写前自动快照，支持精确还原。
* 三角洲优化卡片组（内嵌 ``ChampionPanel``）：PSO 清理、着色器缓存、
  显卡型号伪装、三角洲 K 模型（v1.2.9 起同样走原生引擎，应用/还原不依赖 NIP）。

v1.2.9 移除：「全局 DLSS 版本覆盖」（含 DLSS 指示器）与「恢复设置」两个区块——
前者依赖外部下载 DLL 且与「游戏 DLSS 管理」职责重叠，后者的 DRS 备份/恢复、
P-State 恢复、驱动硬锁解除功能由驱动预设原生引擎的快照还原机制取代。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import EmptyStateWidget, FlowLayout, PageHeader, SectionCard, StatusPill
from . import games as dlss_games
from ..champion.panel import ChampionPanel
from ..color.panel import ColorPanel
from ..gpu import nprofile
from ..gpu import nvidia


class DlssPanel(QWidget):
    def _on_game_worker_error(self, err_text: str) -> None:
        """游戏 DLL 等非 nProfile 任务失败：不碰 _np_busy。"""
        lines = (err_text or "").strip().splitlines()
        detail = lines[-1] if lines else "未知错误"
        self._games_status.setText("操作失败：" + detail)

    def _on_worker_error(self, err_text: str) -> None:
        """nProfile 任务异常：结束防重入并写状态。"""
        if hasattr(self, "_end_np"):
            self._end_np()
        lines = (err_text or "").strip().splitlines()
        detail = lines[-1] if lines else "未知错误"
        self._set_page_status("操作失败：" + detail)

    def __init__(self):
        super().__init__()
        self._games: list[dict] = []
        self._extra_roots: list[str] = []
        self._init_ui()
        self._refresh_game_sources()
        self._refresh_nprofiles()
        self._refresh_pstate()

    @staticmethod
    def _scroll_tab(*widgets: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(6, 12, 6, 12)
        lay.setSpacing(14)
        for w in widgets:
            lay.addWidget(w)
        lay.addStretch(1)
        area.setWidget(content)
        return area

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        root.addWidget(PageHeader(
            "显卡与游戏",
            "DLSS 替换 · NVIDIA 驱动预设与频率 · 三角洲专项 · 显卡色彩",
        ))

        # 游戏 DLSS DLL 管理（dlss-swapper 思路）
        game_box = SectionCard("游戏 DLSS 管理（扫描 · 替换 · 还原）")
        gv = game_box.body_layout()

        gintro = QLabel(
            "扫描 Steam / Epic / GOG / Battle.net / EA / Ubisoft / Xbox 等游戏库，"
            "以及各磁盘上的独立安装目录（如自定义路径的三角洲）中的 DLSS DLL。"
            "可把某款游戏的 DLL 替换为其它版本（来源可选全局已安装版本或本地文件），"
            "替换前自动备份原文件为 .jinbak，可一键还原。个别反作弊游戏可能校验文件，请谨慎操作。"
        )
        gintro.setWordWrap(True)
        gintro.setObjectName("SubTitle")
        gv.addWidget(gintro)

        grow = QHBoxLayout()
        scan_btn = QPushButton("扫描游戏库")
        scan_btn.setObjectName("Primary")
        scan_btn.clicked.connect(self._scan_games)
        grow.addWidget(scan_btn)
        add_dir_btn = QPushButton("添加目录…")
        add_dir_btn.clicked.connect(self._add_game_dir)
        grow.addWidget(add_dir_btn)
        self._src_combo = QComboBox()
        self._src_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._src_combo.setMinimumContentsLength(14)
        self._src_combo.setToolTip("替换来源：选择已安装的 DLSS 版本")
        grow.addWidget(self._src_combo, 1)
        gv.addLayout(grow)

        self._dlss_empty = EmptyStateWidget(
            "尚未扫描本机游戏 DLSS",
            "自动探测 Steam / Epic / GOG / Battle.net / Xbox 与自定义目录中的 nvngx_dlss*.dll，替换前自动留备份。",
            icon_text="DLSS",
            action_text="立即扫描游戏库",
            on_action=self._scan_games,
        )
        gv.addWidget(self._dlss_empty)

        self._game_table = QTableWidget(0, 4)
        self._game_table.setHorizontalHeaderLabels(["游戏", "DLL 文件", "当前版本", "备份"])
        self._game_table.setColumnWidth(0, 200)
        self._game_table.setColumnWidth(1, 180)
        self._game_table.setColumnWidth(2, 95)
        self._game_table.setColumnWidth(3, 68)
        self._game_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._game_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._game_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._game_table.setMaximumHeight(220)
        self._game_table.setVisible(False)
        gv.addWidget(self._game_table)

        gact = QHBoxLayout()
        self._swap_btn = QPushButton("替换为所选版本")
        self._swap_btn.setObjectName("Primary")
        self._swap_btn.clicked.connect(self._swap_game_dll)
        gact.addWidget(self._swap_btn)
        file_swap_btn = QPushButton("从文件选择替换…")
        file_swap_btn.clicked.connect(self._swap_game_dll_from_file)
        gact.addWidget(file_swap_btn)
        self._restore_btn = QPushButton("还原原始 DLL")
        self._restore_btn.clicked.connect(self._restore_game_dll)
        gact.addWidget(self._restore_btn)
        gact.addStretch(1)
        gv.addLayout(gact)

        self._games_status = QLabel("点击「扫描游戏库」开始检测。")
        self._games_status.setObjectName("SubTitle")
        self._games_status.setWordWrap(True)
        gv.addWidget(self._games_status)

        # NVIDIA 驱动预设（nProfile）
        np_box = SectionCard("NVIDIA 驱动预设（已安装的英伟达驱动预设）")
        npv = np_box.body_layout()

        npintro = QLabel(
            "扫描本地磁盘中的 NVIDIA Profile Inspector 配置（.nip，驱动级预设），"
            "内置预设（如 Dun极意）开箱即用。「原生应用」直接写入驱动数据库，"
            "**无需安装或运行 Profile Inspector**；应用前自动生成快照，可一键精确还原。"
        )
        npintro.setWordWrap(True)
        npintro.setObjectName("SubTitle")
        npv.addWidget(npintro)

        nprow = FlowLayout(spacing=8)
        nprow.addWidget(QLabel("可用驱动预设："))
        self._np_combo = QComboBox()
        self._np_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._np_combo.setMinimumContentsLength(18)
        self._np_combo.setToolTip("选择一个 .nip 驱动预设（含内置预设）")
        nprow.addWidget(self._np_combo)
        np_native = QPushButton("原生应用（推荐）")
        np_native.setObjectName("Primary")
        np_native.setToolTip("通过内置 NvAPI 引擎直接写入驱动，不依赖 Profile Inspector")
        np_native.clicked.connect(self._apply_nprofile_native)
        nprow.addWidget(np_native)
        self._np_native_btn = np_native
        np_apply = QPushButton("用 Profile Inspector 打开")
        np_apply.setToolTip("调用本机安装的 NVIDIA Profile Inspector（如已安装）")
        np_apply.clicked.connect(self._apply_nprofile)
        nprow.addWidget(np_apply)
        self._np_apply_btn = np_apply
        self._np_rescan = QPushButton("重新扫描")
        self._np_rescan.clicked.connect(self._refresh_nprofiles)
        nprow.addWidget(self._np_rescan)
        npv.addLayout(nprow)

        nprow2 = QHBoxLayout()
        self._np_restore_btn = QPushButton("还原上次原生应用")
        self._np_restore_btn.clicked.connect(self._restore_nprofile_native)
        nprow2.addWidget(self._np_restore_btn)
        nprow2.addStretch(1)
        npv.addLayout(nprow2)
        self._np_busy = False

        self._np_status = QLabel("正在扫描驱动预设…")
        self._np_status.setObjectName("SubTitle")
        self._np_status.setWordWrap(True)
        npv.addWidget(self._np_status)

        # GPU 频率锁定（动态 P-State）
        # 后端 nvidia.disable_pstate / enable_pstate / pstate_status 早已写好，
        # 但 v1.2.9 移除「恢复设置」区块后**从未接 UI**，导致三者长期零引用
        # （enable_pstate 仅被 restore_all.py 防御性调用）。此处补上入口与状态反馈。
        pst_box = SectionCard("GPU 频率锁定（动态 P-State）")
        self._pst_pill = StatusPill("检测中…", "neutral")
        pst_box.add_header_widget(self._pst_pill)
        pstv = pst_box.body_layout()

        pst_intro = QLabel(
            "把显卡图形频率锁定在最高值，减少频率波动造成的帧时间抖动；"
            "「恢复」用 nvidia-smi -rgc 解除。需要管理员权限，重启后自动失效。"
        )
        pst_intro.setWordWrap(True)
        pst_intro.setObjectName("SubTitle")
        pstv.addWidget(pst_intro)

        pstrow = QHBoxLayout()
        self._pst_lock_btn = QPushButton("锁定频率")
        self._pst_lock_btn.setObjectName("Primary")
        self._pst_lock_btn.setToolTip("nvidia-smi -lgc 锁定到最高图形频率（禁用动态 P-State）")
        self._pst_lock_btn.clicked.connect(self._lock_pstate)
        pstrow.addWidget(self._pst_lock_btn)
        self._pst_unlock_btn = QPushButton("恢复动态 P-State")
        self._pst_unlock_btn.setToolTip("nvidia-smi -rgc 解除频率锁定")
        self._pst_unlock_btn.clicked.connect(self._unlock_pstate)
        pstrow.addWidget(self._pst_unlock_btn)
        self._pst_refresh_btn = QPushButton("刷新状态")
        self._pst_refresh_btn.clicked.connect(self._refresh_pstate)
        pstrow.addWidget(self._pst_refresh_btn)
        pstrow.addStretch(1)
        pstv.addLayout(pstrow)

        pstrow2 = QHBoxLayout()
        self._pst_reg_lock_btn = QPushButton("持久锁 P0(注册表)")
        self._pst_reg_lock_btn.setToolTip(
            "XLST 方案：在显示适配器注册表写入 DisableDynamicPstate=1，重启后依然生效"
        )
        self._pst_reg_lock_btn.clicked.connect(self._lock_pstate_reg)
        pstrow2.addWidget(self._pst_reg_lock_btn)

        self._pst_reg_unlock_btn = QPushButton("还原 P0")
        self._pst_reg_unlock_btn.setToolTip("按备份还原注册表动态 P-State 设置")
        self._pst_reg_unlock_btn.clicked.connect(self._unlock_pstate_reg)
        pstrow2.addWidget(self._pst_reg_unlock_btn)

        self._nv_telem_off_btn = QPushButton("关闭 NV 遥测")
        self._nv_telem_off_btn.setToolTip("XLST 方案：关闭 NVIDIA 驱动与控制面板遥测上报（可还原）")
        self._nv_telem_off_btn.clicked.connect(self._disable_nv_telemetry)
        pstrow2.addWidget(self._nv_telem_off_btn)

        self._nv_telem_restore_btn = QPushButton("还原遥测")
        self._nv_telem_restore_btn.setToolTip("按备份还原 NVIDIA 遥测注册表设置")
        self._nv_telem_restore_btn.clicked.connect(self._restore_nv_telemetry)
        pstrow2.addWidget(self._nv_telem_restore_btn)
        pstrow2.addStretch(1)
        pstv.addLayout(pstrow2)

        self._pst_status = QLabel("正在检测 P-State 状态…")
        self._pst_status.setObjectName("SubTitle")
        self._pst_status.setWordWrap(True)
        pstv.addWidget(self._pst_status)

        # 底部汇总状态：默认隐藏；nProfile 操作提示统一走 _np_status
        self._status = QLabel("")
        self._status.setVisible(False)

        tabs = QTabWidget()
        tabs.addTab(self._scroll_tab(game_box), "游戏 DLSS")
        tabs.addTab(self._scroll_tab(np_box, pst_box, self._status), "驱动预设与频率")

        # 三角洲优化（内嵌）
        self._champion = ChampionPanel(embedded=True)
        tabs.addTab(self._scroll_tab(self._champion), "三角洲专项")

        # 显卡色彩（原独立侧栏页并入，自身已含 QScrollArea）
        self._color_panel = ColorPanel(embedded=True)
        tabs.addTab(self._color_panel, "显卡色彩")

        root.addWidget(tabs, 1)

    def _set_page_status(self, text: str) -> None:
        """nProfile 等页级提示：写入 _np_status，隐藏底部冗余状态条。"""
        if text and text.strip() not in {"", "就绪"}:
            self._np_status.setText(text)
        self._status.setVisible(False)

    # ------------------------------------------------------------------
    # GPU 频率锁定（动态 P-State）
    # ------------------------------------------------------------------
    def _on_pst_error(self, err_text: str) -> None:
        """P-State 任务失败：只写本分组的状态标签，不碰 nProfile 的防重入。"""
        lines = (err_text or "").strip().splitlines()
        detail = lines[-1] if lines else "未知错误"
        self._pst_status.setText("操作失败：" + detail)

    def _refresh_pstate(self) -> None:
        """异步读取当前 P-State 锁定状态（nvidia-smi 较慢，必须走后台）。"""

        def work():
            return (
                nvidia.pstate_status(),
                nvidia.get_registry_p0_status(),
                nvidia.nv_telemetry_status(),
            )

        def on_done(info: tuple[str, str, str]) -> None:
            smi_s, reg_s, tel_s = info
            locked = ("已锁" in smi_s) or ("已锁" in reg_s) or ("DisableDynamicPstate=1" in reg_s)
            self._pst_pill.set_status("已启用锁定" if locked else "动态默认", "ok" if locked else "neutral")
            self._pst_status.setText(
                f"当前状态：{smi_s} ｜ 注册表 P0：{reg_s} ｜ NV 遥测：{tel_s}"
            )

        self._pst_status.setText("正在检测 P-State 与 NV 遥测状态…")
        run_task(work, on_done, on_err=self._on_pst_error)

    def _lock_pstate(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("锁定 GPU 频率"))
            return
        if not confirm(
            self,
            "确认锁定 GPU 频率",
            "将把显卡图形频率锁定在最高值（禁用动态 P-State），功耗与温度会上升。\n\n"
            "重启后自动失效；也可随时点「恢复动态 P-State」解除。",
            danger=True,
        ):
            return

        def work():
            return nvidia.disable_pstate()

        def on_done(r: dict) -> None:
            self._pst_status.setText(r.get("msg", "完成"))
            self._refresh_pstate()

        run_task(work, on_done, on_err=self._on_pst_error)

    def _unlock_pstate(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("恢复动态 P-State"))
            return

        def work():
            return nvidia.enable_pstate()

        def on_done(r: dict) -> None:
            self._pst_status.setText(r.get("msg", "完成"))
            self._refresh_pstate()

        run_task(work, on_done, on_err=self._on_pst_error)

    def _lock_pstate_reg(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("持久锁定注册表 P0"))
            return
        if not confirm(
            self,
            "确认持久锁定 P0 状态",
            "将在 NVIDIA 显示适配器注册表项写入 DisableDynamicPstate=1（写入前自动备份）。\n\n"
            "重启驱动或系统后长期生效，可随时点击「还原 P0」恢复。",
            danger=True,
        ):
            return
        run_task(
            nvidia.set_registry_p0_lock,
            lambda r: (self._pst_status.setText(r.get("msg", "完成")), self._refresh_pstate()),
            on_err=self._on_pst_error,
        )

    def _unlock_pstate_reg(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("还原注册表 P0"))
            return
        if not confirm(
            self,
            "确认还原注册表 P0",
            "将按备份还原 DisableDynamicPstate 注册表值，恢复默认动态 P-State。",
            danger=False,
        ):
            return
        run_task(
            nvidia.restore_registry_p0_lock,
            lambda r: (self._pst_status.setText(r.get("msg", "完成")), self._refresh_pstate()),
            on_err=self._on_pst_error,
        )

    def _disable_nv_telemetry(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("关闭 NVIDIA 遥测"))
            return
        if not confirm(
            self,
            "确认关闭 NVIDIA 遥测",
            "将通过注册表关闭 NvControlPanel2 / FTS / nvlddmkm 遥测上报（写入前自动备份）。\n\n"
            "可随时点击「还原遥测」恢复。",
            danger=False,
        ):
            return
        run_task(
            nvidia.apply_nv_telemetry_off,
            lambda r: (self._pst_status.setText(r.get("msg", "完成")), self._refresh_pstate()),
            on_err=self._on_pst_error,
        )

    def _restore_nv_telemetry(self) -> None:
        if not is_admin():
            self._pst_status.setText(admin_msg("还原 NVIDIA 遥测"))
            return
        if not confirm(
            self,
            "确认还原 NVIDIA 遥测",
            "将按备份还原 NVIDIA 驱动与控制面板遥测注册表设置。",
            danger=False,
        ):
            return
        run_task(
            nvidia.restore_nv_telemetry,
            lambda r: (self._pst_status.setText(r.get("msg", "完成")), self._refresh_pstate()),
            on_err=self._on_pst_error,
        )

    # ------------------------------------------------------------------
    # 游戏 DLSS 管理
    # ------------------------------------------------------------------
    def _refresh_game_sources(self) -> None:
        """把全局已安装的 DLSS 版本填充到来源下拉框。"""
        run_task(
            dlss_games.available_versions,
            self._on_sources,
            on_err=self._on_game_worker_error,
        )

    def _on_sources(self, sources: list[dict]) -> None:
        self._src_combo.clear()
        for s in sources:
            self._src_combo.addItem(s["label"], s["path"])
        # 仅在状态条仍像初始/来源说明时更新，避免覆盖「扫描完成…N 款游戏」
        cur = self._games_status.text()
        if ("扫描" in cur and "完成" in cur) or cur.startswith("发现"):
            return
        if sources:
            self._games_status.setText(
                f"可用替换来源：{len(sources)} 个版本。"
            )
        else:
            self._games_status.setText(
                "暂无全局安装版本：可使用「从文件选择替换…」指定本地 DLL。"
            )

    def _scan_games(self) -> None:
        self._games_status.setText("正在扫描游戏库（首次可能需要几秒）…")
        roots = list(self._extra_roots)

        def work(r=roots):
            return dlss_games.scan_games(r)

        def on_done(r: dict) -> None:
            self._games = r.get("games", [])
            self._games_status.setText(r.get("msg", "扫描完成"))
            self._rebuild_game_table()
            self._refresh_game_sources()

        run_task(work, on_done, on_err=self._on_game_worker_error)

    def _add_game_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择游戏目录（含 nvngx_dlss*.dll）")
        if not path:
            return
        if path not in self._extra_roots:
            self._extra_roots.append(path)
        self._scan_games()

    def _rebuild_game_table(self) -> None:
        self._game_table.setRowCount(0)
        has_games = bool(self._games)
        self._dlss_empty.setVisible(not has_games)
        self._game_table.setVisible(has_games)
        if not has_games:
            self._dlss_empty.set_message(
                "未发现含 DLSS 的游戏",
                "可点击「添加目录…」指定手动安装的游戏文件夹，或重新扫描游戏库。",
            )
            return
        for g in self._games:
            row = self._game_table.rowCount()
            self._game_table.insertRow(row)
            self._game_table.setItem(row, 0, QTableWidgetItem(g["game"]))
            self._game_table.setItem(row, 1, QTableWidgetItem(g["dll_name"]))
            self._game_table.setItem(row, 2, QTableWidgetItem(g["version"]))
            self._game_table.setItem(
                row, 3, QTableWidgetItem("有备份" if dlss_games.has_backup(g["dll_path"]) else "—")
            )
            self._game_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, g)

    def _selected_game(self) -> dict | None:
        row = self._game_table.currentRow()
        if row < 0:
            self._games_status.setText("请先在表格中选择一个游戏 DLL。")
            return None
        return self._game_table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _swap_game_dll(self) -> None:
        target = self._selected_game()
        if not target:
            return
        if not self._src_combo.currentData():
            self._games_status.setText("没有可选的替换来源，请使用「从文件选择替换…」。")
            return
        if not is_admin():
            self._games_status.setText(admin_msg("替换 DLSS DLL"))
            return
        if not confirm(
            self,
            "确认替换 DLSS",
            f"将替换：\n{target.get('dll_path')}\n\n原文件会备份为 .jinbak。反作弊游戏可能校验文件。",
            danger=True,
        ):
            return
        source = self._src_combo.currentData()

        def work(t=target, s=source):
            return dlss_games.swap_dll(t["dll_path"], s)

        def on_done(r: dict) -> None:
            self._games_status.setText(r.get("msg", "完成"))
            self._rebuild_game_table()

        run_task(work, on_done, on_err=self._on_game_worker_error)

    def _swap_game_dll_from_file(self) -> None:
        target = self._selected_game()
        if not target:
            return
        if not is_admin():
            self._games_status.setText(admin_msg("替换 DLSS DLL"))
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要替换的 DLSS DLL", "", "DLSS 动态库 (nvngx_dlss*.dll);;所有文件 (*.*)"
        )
        if not path:
            return
        if not confirm(
            self,
            "确认替换 DLSS",
            f"将替换：\n{target.get('dll_path')}\n\n原文件会备份为 .jinbak。",
            danger=True,
        ):
            return

        def work(t=target, s=path):
            return dlss_games.swap_dll(t["dll_path"], s)

        def on_done(r: dict) -> None:
            self._games_status.setText(r.get("msg", "完成"))
            self._rebuild_game_table()

        run_task(work, on_done, on_err=self._on_game_worker_error)

    def _restore_game_dll(self) -> None:
        target = self._selected_game()
        if not target:
            return

        def work(t=target):
            return dlss_games.restore_dll(t["dll_path"])

        def on_done(r: dict) -> None:
            self._games_status.setText(r.get("msg", "完成"))
            self._rebuild_game_table()

        run_task(work, on_done, on_err=self._on_game_worker_error)

    # ------------------------------------------------------------------
    # NVIDIA 驱动预设（nProfile）
    # ------------------------------------------------------------------
    def _refresh_nprofiles(self) -> None:
        self._np_status.setText("正在扫描驱动预设…")
        # 扫描失败不碰 _np_busy（未进入写路径）
        run_task(
            nprofile.scan_nprofiles,
            self._on_nprofiles,
            on_err=lambda e: self._np_status.setText("扫描失败：" + error_tail(e)),
        )

    def _on_nprofiles(self, items: list[dict]) -> None:
        self._np_combo.clear()
        for it in items:
            src = os.path.basename(it["source"])
            label = (
                f"{it['file']}　·　{src}　"
                f"（{len(it['profiles'])} 个配置 · {it['settings']} 项参数）"
            )
            self._np_combo.addItem(label, it["path"])
        if items:
            self._np_status.setText(f"已发现 {len(items)} 个 NVIDIA 驱动预设（.nip）。")
        else:
            self._np_status.setText(
                "未发现 .nip 驱动预设。请将配置文件放到预设目录后重新扫描。"
            )

    def _begin_np(self) -> bool:
        if self._np_busy:
            self._np_status.setText("上一项驱动预设操作仍在进行，请稍候…")
            return False
        self._np_busy = True
        for b in (self._np_native_btn, self._np_apply_btn, self._np_restore_btn, self._np_rescan):
            b.setEnabled(False)
        return True

    def _end_np(self) -> None:
        self._np_busy = False
        for b in (self._np_native_btn, self._np_apply_btn, self._np_restore_btn, self._np_rescan):
            b.setEnabled(True)

    def _apply_nprofile_native(self) -> None:
        """原生应用选中的 .nip（内置 NvAPI 引擎，不依赖 Profile Inspector）。"""
        path = self._np_combo.currentData()
        if not path:
            self._set_page_status("没有可应用的驱动预设。")
            return
        if not self._begin_np():
            return
        self._set_page_status("正在原生写入驱动设置…")
        if not is_admin():
            self._set_page_status(admin_msg("原生写入驱动设置"))
            self._end_np()
            return
        if not confirm(
            self,
            "确认写入驱动预设",
            "将通过 NvAPI 写入 NVIDIA DRS 驱动数据库（应用前自动快照）。是否继续？",
            danger=True,
        ):
            self._end_np()
            return
        run_task(
            lambda p=path: nprofile.apply_nprofile_native(p),
            self._on_result,
            on_err=self._on_worker_error,
        )

    def _restore_nprofile_native(self) -> None:
        """按快照还原选中的预设所属 profile 的最近一次原生应用。"""
        path = self._np_combo.currentData()
        if not path:
            self._set_page_status("没有可还原的驱动预设。")
            return
        if not self._begin_np():
            return

        def work(p=path):
            names = nprofile.parse_nprofile(p).get("profiles") or []
            if not names:
                return {"ok": False, "msg": "无法识别该预设的配置名。"}
            # 逐个还原预设内出现的 profile（通常只有一个）
            msgs = []
            ok_all = True
            for nm in names:
                r = nprofile.restore_native(nm)
                ok_all = ok_all and bool(r.get("ok"))
                msgs.append(f"{nm}：{r.get('msg', '')}")
            return {"ok": ok_all, "msg": " ｜ ".join(msgs)}

        self._set_page_status("正在还原驱动设置…")
        run_task(work, self._on_result, on_err=self._on_worker_error)

    def _apply_nprofile(self) -> None:
        """（兼容保留）调用本机 Profile Inspector 打开导入。"""
        path = self._np_combo.currentData()
        if not path:
            self._set_page_status("没有可应用的驱动预设。")
            return
        if not self._begin_np():
            return
        run_task(
            lambda p=path: nprofile.apply_nprofile(p),
            self._on_result,
            on_err=self._on_worker_error,
        )

    def _on_result(self, result: dict) -> None:
        self._end_np()
        self._set_page_status(result.get("msg", "操作完成"))

