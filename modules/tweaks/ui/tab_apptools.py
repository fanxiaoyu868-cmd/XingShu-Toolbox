"""「应用与防护」tab：Appx 预装清理 / Defender 临时暂停 / Edge 强制卸载。

参考 ZyperWinOptimize 的应用管理 / Defender / Edge；
明确不含任何激活破解；仅提供合规的「打开激活设置」入口（入口本身已移除）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ....core.admin import admin_msg, is_admin
from ....core.taskrun import run_task
from ....core.ui import confirm, error_tail
from ....core.widgets import EmptyStateWidget, SectionCard
from .. import system_tools

_RECOMMENDED_BLOAT_KEYWORDS = (
    "bing", "candy", "clipchamp", "cortana", "feedback", "gethelp",
    "news", "people", "solitaire", "teams", "todos", "weather", "xbox", "zune",
)


class ApptoolsTabMixin:
    """由 ``TweaksPanel`` 继承；``self`` 即主面板。"""

    def _build_apptools_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(14)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(14)

        # 2) Appx 预装应用清理
        appx = SectionCard("内置 / 预装应用清理（Appx）")
        ax = appx.body_layout()
        ax.addWidget(QLabel(
            "勾选需要移除的内置 / 预装应用（如 Xbox 组件、Candy Crush、天气等）。"
            "同时移除当前用户包与预置包以防止重新预装；删除后均可从 Microsoft Store 重新获取。"
        ))
        self._appx_search = QLineEdit()
        self._appx_search.setPlaceholderText("搜索应用名称或包名…")
        self._appx_search.setClearButtonEnabled(True)
        self._appx_search_timer = QTimer(self)
        self._appx_search_timer.setSingleShot(True)
        self._appx_search_timer.setInterval(150)
        self._appx_search_timer.timeout.connect(self._filter_appx_table)
        self._appx_search.textChanged.connect(lambda _t: self._appx_search_timer.start())
        ax.addWidget(self._appx_search)

        self._appx_empty = EmptyStateWidget(
            "尚未读取系统预装应用列表",
            "点击「刷新列表」读取当前可移除的预装 Appx 应用（如 Xbox / Clipchamp / 必应等），支持「勾选推荐垃圾预装」。",
            icon_text="Appx",
            action_text="立即扫描预装应用",
            on_action=self._refresh_appx,
        )
        ax.addWidget(self._appx_empty)

        self._appx_table = QTableWidget(0, 3)
        self._appx_table.setHorizontalHeaderLabels(["选择", "应用", "状态"])
        self._appx_table.setColumnWidth(0, 60)
        self._appx_table.setColumnWidth(2, 110)
        self._appx_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._appx_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self._appx_table.setVisible(False)
        ax.addWidget(self._appx_table)
        axr = QHBoxLayout()
        self._appx_refresh = QPushButton("刷新列表")
        self._appx_refresh.clicked.connect(self._refresh_appx)
        self._appx_pick_bloat = QPushButton("勾选推荐去臃肿")
        self._appx_pick_bloat.setObjectName("CompactBtn")
        self._appx_pick_bloat.setToolTip("自动勾选常见冗余预装应用，保留商店、终端与计算器")
        self._appx_pick_bloat.clicked.connect(self._select_recommended_bloat)
        self._appx_remove = QPushButton("卸载选中")
        self._appx_remove.setObjectName("Primary")
        self._appx_remove.clicked.connect(self._remove_appx)
        axr.addWidget(self._appx_refresh)
        axr.addWidget(self._appx_pick_bloat)
        axr.addWidget(self._appx_remove)
        axr.addStretch(1)
        ax.addLayout(axr)
        cl.addWidget(appx)

        # 3) Defender 实时防护（临时）—— 护栏：默认不构造这块 UI（用户拍板「保留但加护栏」）。
        # 引擎层 `defender_set_pause` 另拦一道，所以这里只是"看不见"，不是唯一防线。
        if not system_tools.defender_guard_off():
            dfd = SectionCard("Windows Defender 实时防护（临时）")
            dv = dfd.body_layout()
            dwarn = QLabel(
                "⚠ 暂停实时防护会降低系统安全性，仅建议在排查误报 / 兼容问题时临时使用；"
                "若开启「防篡改保护」则可能无效，且重启后通常会自动恢复。"
            )
            dwarn.setWordWrap(True)
            dwarn.setObjectName("WarnLabel")
            dv.addWidget(dwarn)
            self._defender_status = QLabel("状态：未检测")
            dv.addWidget(self._defender_status)
            dfr = QHBoxLayout()
            self._defender_pause = QPushButton("暂停实时防护")
            self._defender_pause.clicked.connect(lambda: self._defender_set(True))
            self._defender_resume = QPushButton("恢复实时防护")
            self._defender_resume.clicked.connect(lambda: self._defender_set(False))
            dfr.addWidget(self._defender_pause)
            dfr.addWidget(self._defender_resume)
            dfr.addStretch(1)
            dv.addLayout(dfr)
            cl.addWidget(dfd)

        # 4) Edge 卸载（高级）
        edge = SectionCard("Microsoft Edge 卸载（高级）")
        ev = edge.body_layout()
        ewarn = QLabel(
            "⚠ 强制卸载 Edge 可能破坏依赖 WebView2 的程序（如部分桌面应用、安装器、登录组件），"
            "且 Windows 可能在后续更新中重新安装。请确认确有需要再操作。"
        )
        ewarn.setWordWrap(True)
        ewarn.setObjectName("WarnLabelHigh")
        ev.addWidget(ewarn)
        self._edge_btn = QPushButton("强制卸载 Edge")
        self._edge_btn.setObjectName("Primary")
        self._edge_btn.clicked.connect(self._uninstall_edge)
        ev.addWidget(self._edge_btn)
        cl.addWidget(edge)

        cl.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        return page

    def _refresh_appx(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg("刷新应用列表"))
            return
        self._appx_refresh.setEnabled(False)

        def work():
            return system_tools.list_removable_apps()

        def on_done(r: dict) -> None:
            self._appx_refresh.setEnabled(True)
            self._appx_table.setRowCount(0)
            if not r.get("ok"):
                self._status.setText("刷新失败：" + r.get("msg", ""))
                return
            apps = r.get("apps", [])
            has_apps = bool(apps)
            self._appx_empty.setVisible(not has_apps)
            self._appx_table.setVisible(has_apps)
            if not has_apps:
                self._appx_empty.set_message(
                    "未检测到可卸载的内置 / 预装应用",
                    "当前用户与预置包列表均很干净，无需额外清理。",
                )
            else:
                self._appx_table.setRowCount(len(apps))
                for i, a in enumerate(apps):
                    item = QTableWidgetItem()
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    item.setData(Qt.ItemDataRole.UserRole, a.get("family", ""))
                    self._appx_table.setItem(i, 0, item)
                    self._appx_table.setItem(i, 1, QTableWidgetItem(a.get("display", a.get("family", ""))))
                    self._appx_table.setItem(
                        i, 2, QTableWidgetItem("已安装" if a.get("installed") else "仅预置")
                    )
            self._filter_appx_table()
            self._status.setText(r.get("msg", ""))

    def _select_recommended_bloat(self) -> None:
        if self._appx_table.rowCount() == 0:
            self._refresh_appx()
            return
        picked = 0
        for i in range(self._appx_table.rowCount()):
            item = self._appx_table.item(i, 0)
            disp = self._appx_table.item(i, 1)
            if item is None:
                continue
            hay = f"{item.data(Qt.ItemDataRole.UserRole) or ''} {disp.text() if disp else ''}".lower()
            if any(k in hay for k in _RECOMMENDED_BLOAT_KEYWORDS):
                item.setCheckState(Qt.CheckState.Checked)
                picked += 1
        self._status.setText(f"已自动勾选 {picked} 项常见预装应用（商店/计算器/终端已保留）。")

        def on_error(err: str) -> None:
            self._appx_refresh.setEnabled(True)
            self._status.setText("刷新失败：" + error_tail(err))

        run_task(work, on_done, on_err=on_error)

    def _filter_appx_table(self) -> None:
        if not hasattr(self, "_appx_search") or not hasattr(self, "_appx_table"):
            return
        q = self._appx_search.text().strip().lower()
        for r in range(self._appx_table.rowCount()):
            if not q:
                self._appx_table.setRowHidden(r, False)
                continue
            item0 = self._appx_table.item(r, 0)
            fam = str(item0.data(Qt.ItemDataRole.UserRole) or "") if item0 else ""
            disp = self._appx_table.item(r, 1).text() if self._appx_table.item(r, 1) else ""
            self._appx_table.setRowHidden(r, q not in f"{disp} {fam}".lower())

    def _remove_appx(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg("卸载应用"))
            return
        families: list[str] = []
        for i in range(self._appx_table.rowCount()):
            item = self._appx_table.item(i, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                fam = item.data(Qt.ItemDataRole.UserRole)
                if fam:
                    families.append(fam)
        if not families:
            self._status.setText("请先勾选要卸载的应用")
            return
        if not confirm(
            self, "确认卸载",
            f"确定要卸载选中的 {len(families)} 类应用吗？\n（删除后均可从 Microsoft Store 重新获取）",
            danger=True,
        ):
            return
        self._appx_remove.setEnabled(False)

        def work(fs=families):
            return system_tools.remove_apps(fs)

        def on_done(res: dict) -> None:
            self._appx_remove.setEnabled(True)
            self._status.setText(res.get("msg", "完成"))
            self._refresh_appx()

        def on_error(err: str) -> None:
            self._appx_remove.setEnabled(True)
            self._status.setText("卸载失败：" + error_tail(err))

        run_task(work, on_done, on_err=on_error)

    def _defender_set(self, pause: bool) -> None:
        if not is_admin():
            self._status.setText(admin_msg("修改 Defender"))
            return
        self._defender_status.setText("正在操作…")

        def work(p=pause):
            return system_tools.defender_set_pause(p)

        def on_done(r: dict) -> None:
            if r.get("ok"):
                self._defender_status.setText("状态：" + ("已暂停（临时）" if pause else "已恢复"))
            else:
                self._defender_status.setText("状态：操作失败 — " + r.get("msg", ""))
            self._status.setText(r.get("msg", "完成"))

        def on_error(err: str) -> None:
            self._defender_status.setText("状态：操作失败")
            self._status.setText("修改 Defender 失败：" + error_tail(err))

        run_task(work, on_done, on_err=on_error)

    def _uninstall_edge(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg("卸载 Edge"))
            return
        if not confirm(
            self, "确认卸载 Edge",
            "确认强制卸载 Microsoft Edge？\n可能破坏依赖 WebView2 的程序，且系统可能重新安装。",
            danger=True,
        ):
            return
        self._edge_btn.setEnabled(False)

        def work():
            return system_tools.uninstall_edge()

        def on_done(res: dict) -> None:
            self._edge_btn.setEnabled(True)
            self._status.setText(res.get("msg", "完成"))

        def on_error(err: str) -> None:
            self._edge_btn.setEnabled(True)
            self._status.setText("卸载 Edge 失败：" + error_tail(err))

        run_task(work, on_done, on_err=on_error)
