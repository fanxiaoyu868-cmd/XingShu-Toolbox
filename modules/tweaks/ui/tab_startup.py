"""「启动项」tab：注册表 Run + 启动文件夹的查看 / 禁用 / 启用。"""
from __future__ import annotations

import shiboken6

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ....core.admin import admin_msg, is_admin
from ....core.taskrun import run_task
from ....core.theme import MODE_LIGHT, resolve
from ....core.ui import error_tail
from ....core.widgets import FlowLayout
from .. import startup


class StartupTabMixin:
    """由 ``TweaksPanel`` 继承；``self`` 即主面板。"""

    def _build_startup_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(14)

        info = QFrame()
        info.setObjectName("SectionCard")
        iv = QVBoxLayout(info)
        iv.setContentsMargins(16, 14, 16, 14)
        iv.addWidget(QLabel("深度开机启动项与右键菜单扩展（对照 Autoruns / ShellExView）"))
        hint = QLabel(
            "聚合管理注册表 Run、开机触发计划任务、启动文件夹与资源管理器右键扩展（ContextMenuHandlers），"
            "自动校验指向文件是否存在；所有禁用操作均持久化备份，可随时一键恢复。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        iv.addWidget(hint)
        layout.addWidget(info)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self._startup_search = QLineEdit()
        self._startup_search.setPlaceholderText("搜索启动项（名称 / 命令 / 来源 / 右键扩展）…")
        self._startup_search.setClearButtonEnabled(True)
        self._startup_search_timer = QTimer(self)
        self._startup_search_timer.setSingleShot(True)
        self._startup_search_timer.setInterval(150)
        self._startup_search_timer.timeout.connect(self._filter_startup_table)
        self._startup_search.textChanged.connect(lambda _t: self._startup_search_timer.start())
        srow.addWidget(self._startup_search, 1)
        layout.addLayout(srow)

        self._startup_cat = "all"
        self._startup_chip_btns: dict[str, QPushButton] = {}
        chips = FlowLayout(spacing=6)
        for ckey, clabel in (
            ("all", "全部"),
            ("registry", "Run 注册表"),
            ("schtask", "计划任务"),
            ("shellex", "右键扩展"),
            ("file", "启动文件夹"),
            ("disabled", "已禁用 / 缺失"),
        ):
            cb = QPushButton(clabel)
            cb.setObjectName("ChipTag")
            cb.setProperty("active", ckey == "all")
            cb.clicked.connect(lambda _=False, k=ckey: self._set_startup_cat(k))
            self._startup_chip_btns[ckey] = cb
            chips.addWidget(cb)
        layout.addLayout(chips)

        self._startup_table = QTableWidget(0, 5)
        self._startup_table.setHorizontalHeaderLabels(["名称", "命令 / DLL 路径", "来源", "文件核验", "状态"])
        self._startup_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._startup_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._startup_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._startup_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self._startup_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._startup_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._startup_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        layout.addWidget(self._startup_table, 1)

        row = QHBoxLayout()
        disable_btn = QPushButton("禁用选中")
        disable_btn.setObjectName("Primary")
        disable_btn.clicked.connect(lambda: self._startup_set(False))
        enable_btn = QPushButton("启用选中")
        enable_btn.clicked.connect(lambda: self._startup_set(True))
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self._refresh_startup)
        row.addWidget(disable_btn)
        row.addWidget(enable_btn)
        row.addWidget(refresh_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._refresh_startup()
        return page

    def _refresh_startup(self) -> None:
        if not hasattr(self, "_startup_table"):
            return

        def work():
            return startup.list_startup()

        def on_done(r: dict) -> None:
            if not shiboken6.isValid(self):
                return
            items = r.get("items", [])
            self._startup_table.setRowCount(0)
            for it in items:
                row = self._startup_table.rowCount()
                self._startup_table.insertRow(row)
                self._startup_table.setItem(row, 0, QTableWidgetItem(it["name"]))
                cmd = QTableWidgetItem(it.get("command", ""))
                cmd.setToolTip(it.get("command", ""))
                self._startup_table.setItem(row, 1, cmd)
                self._startup_table.setItem(row, 2, QTableWidgetItem(it.get("source", "")))
                health_txt = str(it.get("health") or "—")
                health_item = QTableWidgetItem(health_txt)
                if "缺失" in health_txt:
                    red = "#c0392b" if resolve() == MODE_LIGHT else "#ff6b6b"
                    health_item.setForeground(QColor(red))
                self._startup_table.setItem(row, 3, health_item)
                state = QTableWidgetItem("已启用" if it["enabled"] else "已禁用")
                if not it["enabled"]:
                    red = "#c0392b" if resolve() == MODE_LIGHT else "#ff6b6b"
                    state.setForeground(QColor(red))
                self._startup_table.setItem(row, 4, state)
                self._startup_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, it["key"])
                self._startup_table.item(row, 0).setData(Qt.ItemDataRole.UserRole + 1, it)
            if not items:
                # 空态占位：明确提示无启动项
                self._startup_table.setRowCount(1)
                self._startup_table.setItem(0, 1, QTableWidgetItem("（未检测到启动项）"))
            self._filter_startup_table()
            self._status.setText(f"共 {len(items)} 个启动项")

        def on_err(tb: str) -> None:
            if not shiboken6.isValid(self):
                return
            # on_done 是闭包（无 __self__），run_task 的默认兜底拿不到 _status，
            # 若不显式接 error，读取失败会静默成空列表（v1.2.31 修复）。
            self._status.setText("读取启动项失败：" + error_tail(tb))

        run_task(work, on_done, on_err=on_err)

    def _set_startup_cat(self, ckey: str) -> None:
        self._startup_cat = ckey
        for k, btn in getattr(self, "_startup_chip_btns", {}).items():
            active = k == ckey
            if btn.property("active") != active:
                btn.setProperty("active", active)
                st = btn.style()
                if st is not None:
                    st.unpolish(btn)
                    st.polish(btn)
        self._filter_startup_table()

    def _filter_startup_table(self) -> None:
        if not hasattr(self, "_startup_search") or not hasattr(self, "_startup_table"):
            return
        q = self._startup_search.text().strip().lower()
        cat = getattr(self, "_startup_cat", "all")
        for r in range(self._startup_table.rowCount()):
            item0 = self._startup_table.item(r, 0)
            rec = item0.data(Qt.ItemDataRole.UserRole + 1) if item0 else None
            match_cat = True
            if cat != "all" and isinstance(rec, dict):
                if cat == "disabled":
                    match_cat = (not rec.get("enabled")) or ("缺失" in str(rec.get("health", "")))
                else:
                    match_cat = rec.get("type") == cat
            hay = " ".join(
                (self._startup_table.item(r, c).text() if self._startup_table.item(r, c) else "")
                for c in range(4)
            ).lower()
            match_q = (not q) or (q in hay)
            self._startup_table.setRowHidden(r, not (match_cat and match_q))

    def _startup_set(self, enabled: bool) -> None:
        rows = {i.row() for i in self._startup_table.selectedItems()}
        if not rows:
            self._status.setText("请先选中启动项行。")
            return
        records = []
        for r in sorted(rows):
            item = self._startup_table.item(r, 0)
            if item is not None:
                it = item.data(Qt.ItemDataRole.UserRole + 1)
                if it is not None:
                    records.append(it)
        if not records:
            return
        # HKLM 项写操作需管理员
        need_admin = any(
            ("HKLM" in (x.get("source") or "")) or (x.get("type") in ("schtask", "shellex"))
            for x in records
        )
        if need_admin and not is_admin():
            self._status.setText(admin_msg("修改 HKLM 启动项"))
            return
        verb = "启用" if enabled else "禁用"
        self._status.setText(f"正在{verb}…")

        def work(recs=records, en=enabled):
            ok, fail = 0, 0
            msgs = []
            for x in recs:
                r = startup.set_enabled(x["key"], en)
                if r.get("ok"):
                    ok += 1
                else:
                    fail += 1
                    msgs.append(r.get("msg", ""))
            return ok, fail, "; ".join(msgs)

        def on_done(res) -> None:
            if not shiboken6.isValid(self):
                return
            ok, fail, msgs = res
            self._status.setText(f"已{verb} {ok} 个" + (f"，失败 {fail}：{msgs}" if fail else ""))
            self._refresh_startup()

        run_task(
            work,
            on_done,
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}") if shiboken6.isValid(self) else None,
        )
