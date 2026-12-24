"""「装机运行库 (WinGet)」页签切片（ChrisTitusTech/winutil 思路）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import EmptyStateWidget, FlowLayout, SectionCard, StatusPill
from . import winget_apps


class WingetTabMixin:
    """由 ``SettingsPanel`` 混入的 WinGet 装机运行库一键部署视图。"""

    def _build_winget_tab(self) -> QScrollArea:
        box = SectionCard(
            "装机必备运行库与口碑工具部署（原生 WinGet 源）",
            "新机/重装后一键补齐 VC++ 2015–2022、DirectX、.NET 8 与 7-Zip / Everything / CPU-Z / GPU-Z 等纯净装机工具。",
        )
        self._wg_pill = StatusPill("未检测", "neutral")
        box.add_header_widget(self._wg_pill)
        bl = box.body_layout()

        bar = FlowLayout(spacing=8)
        self._wg_probe_btn = QPushButton("检测安装状态")
        self._wg_probe_btn.setObjectName("CompactBtn")
        self._wg_probe_btn.clicked.connect(self._probe_winget_catalog)
        bar.addWidget(self._wg_probe_btn)

        self._wg_pick_ess_btn = QPushButton("一键勾选缺失运行库")
        self._wg_pick_ess_btn.setObjectName("CompactBtn")
        self._wg_pick_ess_btn.setToolTip("自动选中尚未安装的 VC++ / DirectX / .NET 必备运行库")
        self._wg_pick_ess_btn.clicked.connect(self._select_missing_essentials)
        bar.addWidget(self._wg_pick_ess_btn)

        self._wg_install_btn = QPushButton("静默安装选中项")
        self._wg_install_btn.setObjectName("Primary")
        self._wg_install_btn.clicked.connect(self._install_selected_winget)
        bar.addWidget(self._wg_install_btn)
        bl.addLayout(bar)

        self._wg_empty = EmptyStateWidget(
            "当前系统未检测到 WinGet CLI",
            "可在 Microsoft Store 搜索并更新「应用安装程序 (App Installer)」，更新后点击「检测安装状态」即可启用一键装机。",
            icon_text="WG",
            action_text="重新检测 WinGet",
            on_action=self._probe_winget_catalog,
        )
        self._wg_empty.setVisible(False)
        bl.addWidget(self._wg_empty)

        self._wg_table = QTableWidget(len(winget_apps.CATALOG), 5)
        self._wg_table.setHorizontalHeaderLabels(["选择", "名称", "分类", "说明", "当前状态"])
        hdr = self._wg_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._wg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._wg_table.setMinimumHeight(340)

        for i, item in enumerate(winget_apps.CATALOG):
            chk = QTableWidgetItem()
            chk.setFlags(chk.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, item)
            self._wg_table.setItem(i, 0, chk)
            self._wg_table.setItem(i, 1, QTableWidgetItem(item["name"]))
            self._wg_table.setItem(i, 2, QTableWidgetItem(item["group"]))
            self._wg_table.setItem(i, 3, QTableWidgetItem(item["desc"]))
            self._wg_table.setItem(i, 4, QTableWidgetItem("待检测"))
        bl.addWidget(self._wg_table)

        self._wg_status = QLabel("点击「检测安装状态」比对本机已装运行库，或勾选后点「静默安装选中项」。")
        self._wg_status.setObjectName("SubTitle")
        self._wg_status.setWordWrap(True)
        bl.addWidget(self._wg_status)

        upg_box = SectionCard(
            "软件更新预览与装机清单备份（WinGet）",
            "只读扫描可升级软件并按需批量静默更新；支持导出/导入官方 JSON 装机清单以便重装恢复。",
        )
        self._wg_upg_pill = StatusPill("未扫描", "neutral")
        upg_box.add_header_widget(self._wg_upg_pill)
        ul = upg_box.body_layout()

        ubar = FlowLayout(spacing=8)
        self._wg_upg_probe_btn = QPushButton("检查可更新")
        self._wg_upg_probe_btn.setObjectName("CompactBtn")
        self._wg_upg_probe_btn.clicked.connect(self._probe_winget_upgrades)
        ubar.addWidget(self._wg_upg_probe_btn)

        self._wg_upg_pick_btn = QPushButton("全选/清空更新")
        self._wg_upg_pick_btn.setObjectName("CompactBtn")
        self._wg_upg_pick_btn.clicked.connect(self._toggle_all_upgrades)
        ubar.addWidget(self._wg_upg_pick_btn)

        self._wg_upg_run_btn = QPushButton("升级选中软件")
        self._wg_upg_run_btn.setObjectName("CompactPrimary")
        self._wg_upg_run_btn.setEnabled(False)
        self._wg_upg_run_btn.clicked.connect(self._upgrade_selected_winget)
        ubar.addWidget(self._wg_upg_run_btn)

        self._wg_export_btn = QPushButton("导出装机清单 JSON")
        self._wg_export_btn.setObjectName("CompactBtn")
        self._wg_export_btn.clicked.connect(self._export_winget_manifest)
        ubar.addWidget(self._wg_export_btn)

        self._wg_import_btn = QPushButton("导入装机清单 JSON")
        self._wg_import_btn.setObjectName("CompactBtn")
        self._wg_import_btn.clicked.connect(self._import_winget_manifest)
        ubar.addWidget(self._wg_import_btn)
        ul.addLayout(ubar)

        self._wg_upg_table = QTableWidget(0, 5)
        self._wg_upg_table.setHorizontalHeaderLabels(["选择", "软件名称", "包 ID", "当前版本", "可用新版本"])
        uhdr = self._wg_upg_table.horizontalHeader()
        uhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        uhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        uhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        uhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        uhdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._wg_upg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._wg_upg_table.setMinimumHeight(200)
        ul.addWidget(self._wg_upg_table)

        self._wg_upg_status = QLabel("点击「检查可更新」执行只读预览，不会自动更新任何软件。")
        self._wg_upg_status.setObjectName("SubTitle")
        self._wg_upg_status.setWordWrap(True)
        ul.addWidget(self._wg_upg_status)

        area = QScrollArea()
        area.setWidgetResizable(True)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(4, 14, 4, 14)
        lay.setSpacing(14)
        lay.addWidget(box)
        lay.addWidget(upg_box)
        lay.addStretch(1)
        area.setWidget(content)
        return area

    def _probe_winget_catalog(self) -> None:
        self._wg_probe_btn.setEnabled(False)
        self._wg_pill.set_status("探测中…", "accent")
        self._wg_status.setText("正在通过原生 winget 查询本机已安装运行库，请稍候…")

        def done(res: dict) -> None:
            self._wg_probe_btn.setEnabled(True)
            avail = bool(res.get("winget_available"))
            self._wg_empty.setVisible(not avail)
            self._wg_table.setVisible(avail)
            self._wg_install_btn.setEnabled(avail)
            self._wg_pick_ess_btn.setEnabled(avail)
            if not avail:
                self._wg_pill.set_status("缺少 WinGet", "warn")
                self._wg_status.setText(res.get("msg", ""))
                return
            installed = {aid.lower() for aid in res.get("installed_ids", [])}
            for i in range(self._wg_table.rowCount()):
                chk = self._wg_table.item(i, 0)
                meta = chk.data(Qt.ItemDataRole.UserRole) if chk else None
                if not isinstance(meta, dict):
                    continue
                is_inst = meta["id"].lower() in installed
                self._wg_table.setItem(i, 4, QTableWidgetItem("已安装" if is_inst else "未安装"))
                if chk is not None:
                    chk.setCheckState(Qt.CheckState.Unchecked if is_inst else chk.checkState())
            self._wg_pill.set_status(f"就绪 ({len(installed)}/{len(winget_apps.CATALOG)})", "ok")
            self._wg_status.setText(res.get("msg", ""))

        def err(tb: str) -> None:
            self._wg_probe_btn.setEnabled(True)
            self._wg_pill.set_status("检测失败", "warn")
            self._wg_status.setText("WinGet 探测异常：" + error_tail(tb))

        run_task(winget_apps.probe_winget_status, done, on_err=err)

    def _select_missing_essentials(self) -> None:
        picked = 0
        for i in range(self._wg_table.rowCount()):
            chk = self._wg_table.item(i, 0)
            st = self._wg_table.item(i, 4)
            meta = chk.data(Qt.ItemDataRole.UserRole) if chk else None
            if not isinstance(meta, dict) or chk is None:
                continue
            status_txt = st.text() if st else ""
            if meta.get("essential") == "1" and status_txt != "已安装":
                chk.setCheckState(Qt.CheckState.Checked)
                picked += 1
        self._wg_status.setText(f"已自动勾选 {picked} 个尚未安装的必备运行库。")

    def _install_selected_winget(self) -> None:
        ids: list[str] = []
        names: list[str] = []
        for i in range(self._wg_table.rowCount()):
            chk = self._wg_table.item(i, 0)
            meta = chk.data(Qt.ItemDataRole.UserRole) if chk else None
            if chk is not None and chk.checkState() == Qt.CheckState.Checked and isinstance(meta, dict):
                ids.append(meta["id"])
                names.append(meta["name"])
        if not ids:
            self._wg_status.setText("请先勾选至少 1 项要安装的运行库或装机工具。")
            return
        if not confirm(
            self,
            "确认调用 WinGet 安装选中项",
            f"将静默下载安装以下 {len(ids)} 项官方组件：\n" + "\n".join(f"• {n}" for n in names),
        ):
            return
        self._wg_install_btn.setEnabled(False)
        self._wg_pill.set_status("安装中…", "accent")
        self._wg_status.setText(f"正在安装 {len(ids)} 项组件（可能耗时 1~3 分钟）…")

        def done(res: dict) -> None:
            self._wg_install_btn.setEnabled(True)
            self._wg_status.setText(res.get("msg", "安装完成"))
            self._probe_winget_catalog()

        def err(tb: str) -> None:
            self._wg_install_btn.setEnabled(True)
            self._wg_pill.set_status("安装出错", "warn")
            self._wg_status.setText("WinGet 安装失败：" + error_tail(tb))

        run_task(winget_apps.install_apps, done, ids, on_err=err)

    def _probe_winget_upgrades(self) -> None:
        self._wg_upg_probe_btn.setEnabled(False)
        self._wg_upg_pill.set_status("扫描中…", "accent")
        self._wg_upg_status.setText("正在只读执行 winget upgrade 检查可用更新…")

        def done(res: dict) -> None:
            self._wg_upg_probe_btn.setEnabled(True)
            rows = res.get("upgrades") or []
            self._wg_upg_table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                chk = QTableWidgetItem()
                chk.setFlags(chk.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                chk.setCheckState(Qt.CheckState.Unchecked)
                chk.setData(Qt.ItemDataRole.UserRole, row)
                self._wg_upg_table.setItem(i, 0, chk)
                self._wg_upg_table.setItem(i, 1, QTableWidgetItem(row.get("name", "")))
                self._wg_upg_table.setItem(i, 2, QTableWidgetItem(row.get("id", "")))
                self._wg_upg_table.setItem(i, 3, QTableWidgetItem(row.get("version", "")))
                self._wg_upg_table.setItem(i, 4, QTableWidgetItem(row.get("available", "")))
            self._wg_upg_run_btn.setEnabled(bool(rows))
            if not res.get("winget_available"):
                self._wg_upg_pill.set_status("缺少 WinGet", "warn")
            elif rows:
                self._wg_upg_pill.set_status(f"可更新 {len(rows)} 项", "warn")
            else:
                self._wg_upg_pill.set_status("已最新", "ok")
            self._wg_upg_status.setText(res.get("msg", ""))

        def err(tb: str) -> None:
            self._wg_upg_probe_btn.setEnabled(True)
            self._wg_upg_pill.set_status("扫描失败", "warn")
            self._wg_upg_status.setText("WinGet 更新检查失败：" + error_tail(tb))

        run_task(winget_apps.probe_winget_upgrades, done, on_err=err)

    def _toggle_all_upgrades(self) -> None:
        total = self._wg_upg_table.rowCount()
        if total == 0:
            return
        any_unchecked = any(
            (it := self._wg_upg_table.item(i, 0)) is not None
            and it.checkState() != Qt.CheckState.Checked
            for i in range(total)
        )
        target = Qt.CheckState.Checked if any_unchecked else Qt.CheckState.Unchecked
        for i in range(total):
            it = self._wg_upg_table.item(i, 0)
            if it is not None:
                it.setCheckState(target)

    def _upgrade_selected_winget(self) -> None:
        ids: list[str] = []
        labels: list[str] = []
        for i in range(self._wg_upg_table.rowCount()):
            chk = self._wg_upg_table.item(i, 0)
            meta = chk.data(Qt.ItemDataRole.UserRole) if chk else None
            if chk is not None and chk.checkState() == Qt.CheckState.Checked and isinstance(meta, dict):
                ids.append(meta.get("id", ""))
                labels.append(f"{meta.get('name', meta.get('id', ''))} ({meta.get('version', '?')} → {meta.get('available', '?')})")
        if not ids:
            self._wg_upg_status.setText("请先勾选至少 1 项要升级的软件。")
            return
        if not confirm(
            self,
            "确认调用 WinGet 批量升级",
            f"将静默升级以下 {len(ids)} 项软件（升级前建议关闭对应程序）：\n"
            + "\n".join(f"• {lb}" for lb in labels[:12])
            + ("\n…" if len(labels) > 12 else ""),
        ):
            return
        self._wg_upg_run_btn.setEnabled(False)
        self._wg_upg_pill.set_status("升级中…", "accent")
        self._wg_upg_status.setText(f"正在升级 {len(ids)} 项软件，请稍候…")

        def done(res: dict) -> None:
            self._wg_upg_run_btn.setEnabled(True)
            self._wg_upg_status.setText(res.get("msg", "升级完成"))
            self._probe_winget_upgrades()

        def err(tb: str) -> None:
            self._wg_upg_run_btn.setEnabled(True)
            self._wg_upg_pill.set_status("升级失败", "warn")
            self._wg_upg_status.setText("WinGet 升级失败：" + error_tail(tb))

        run_task(winget_apps.upgrade_apps, done, ids, on_err=err)

    def _export_winget_manifest(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出 WinGet 装机清单",
            "winget-manifest.json",
            "JSON 清单 (*.json)",
        )
        if not path:
            return
        self._wg_export_btn.setEnabled(False)
        self._wg_upg_status.setText("正在导出本机 WinGet 装机清单…")

        def done(res: dict) -> None:
            self._wg_export_btn.setEnabled(True)
            self._wg_upg_status.setText(res.get("msg", ""))

        def err(tb: str) -> None:
            self._wg_export_btn.setEnabled(True)
            self._wg_upg_status.setText("导出清单失败：" + error_tail(tb))

        run_task(winget_apps.export_manifest, done, path, on_err=err)

    def _import_winget_manifest(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要导入的 WinGet 装机清单",
            "",
            "JSON 清单 (*.json)",
        )
        if not path:
            return
        if not confirm(
            self,
            "确认导入 WinGet 装机清单",
            f"将调用原生 winget import 批量安装清单中尚未安装的软件：\n{path}",
        ):
            return
        self._wg_import_btn.setEnabled(False)
        self._wg_upg_pill.set_status("导入中…", "accent")
        self._wg_upg_status.setText("正在按 JSON 清单导入软件…")

        def done(res: dict) -> None:
            self._wg_import_btn.setEnabled(True)
            self._wg_upg_pill.set_status("导入完成" if res.get("ok") else "导入失败", "ok" if res.get("ok") else "warn")
            self._wg_upg_status.setText(res.get("msg", ""))

        def err(tb: str) -> None:
            self._wg_import_btn.setEnabled(True)
            self._wg_upg_pill.set_status("导入异常", "warn")
            self._wg_upg_status.setText("导入清单失败：" + error_tail(tb))

        run_task(winget_apps.import_manifest, done, path, on_err=err)
