"""「装机运行库 (WinGet)」页签切片（ChrisTitusTech/winutil 思路）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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

        area = QScrollArea()
        area.setWidgetResizable(True)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(4, 14, 4, 14)
        lay.setSpacing(14)
        lay.addWidget(box)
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
