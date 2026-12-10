"""反作弊优化区段：ACE 残留清理 + 进程优先级降级。

移植自 RyanCleanAOE（.NET WinForms），按本仓风格重写。

**为什么是"区段"而不是独立页面**：本仓约定「新功能挂既有页，不开新导航页」
（见 `tests/test_settings_ui_mounts.py::test_no_new_nav_page`），故本组件被
`modules/cleanup/panel.py` 嵌入到「系统清理」页底部，而不是自成一页。

两类能力：

* **残留清理** —— 扫描 ACE 目录里的旧版本驱动与日志缓存，选中后**移入隔离区**
  （不是删除，随时可一键还原）。
* **优先级降级** —— 通过 IFEO 把 ACE 相关进程（SGuard 等）设为最低 CPU 优先级，
  不再与游戏抢资源；可一键恢复。

安全约定（比原工具更保守）：
* 清理 = 移入隔离区，**不是删除**；
* **不自动停止反作弊服务/驱动**（那会让所有依赖 ACE 的游戏无法启动），只枚举提示；
* 驱动本体默认**不勾选**，需要用户显式勾选才会一并处理。
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.fsutil import fmt_size
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import SectionCard, StatusPill
from . import engine

logger = get_logger()

#: ``Qt.ItemDataRole.UserRole`` 的数值（避免每处都写长枚举）。
_USER_ROLE = int(Qt.ItemDataRole.UserRole)


class AceCleanSection(QWidget):
    """可嵌入的 ACE 反作弊优化区段（由「系统清理」页挂载）。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._items: list[dict] = []
        self._init_ui()
        self._refresh_status()
        self._do_scan()

    # ------------------------------------------------------------------ UI

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QLabel("反作弊优化（ACE）")
        head.setObjectName("Title")
        root.addWidget(head)
        sub = QLabel(
            "针对 ACE（AntiCheatExpert）反作弊：清理游戏更新后残留的旧版本驱动与日志缓存，"
            "并可把 ACE 进程设为最低优先级，减少与游戏抢资源。"
        )
        sub.setObjectName("SubTitle")
        sub.setWordWrap(True)
        root.addWidget(sub)

        # --- 状态 ---
        self._status_box = SectionCard("反作弊优化 · ACE 状态")
        self._prio_label = StatusPill("优先级检测中…", "neutral")
        self._prio_label.setWordWrap(True)
        self._status_box.add_header_widget(self._prio_label)
        sb = self._status_box.body_layout()
        self._dirs_label = QLabel("检测中…")
        self._dirs_label.setWordWrap(True)
        self._proc_label = QLabel("")
        self._proc_label.setWordWrap(True)
        for w in (self._dirs_label, self._proc_label):
            sb.addWidget(w)
        root.addWidget(self._status_box)

        # --- 残留清理 ---
        box = SectionCard("旧版本驱动 / 日志缓存")
        bv = box.body_layout()
        hint = QLabel(
            "勾选要处理的项。清理会**移入隔离区**（不是删除），随时可还原；"
            "驱动文件默认不勾选 —— 只清日志/缓存最安全。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        bv.addWidget(hint)

        self._list = QListWidget()
        self._list.setMinimumHeight(140)
        bv.addWidget(self._list)

        btns = QHBoxLayout()
        self._scan_btn = QPushButton("重新扫描")
        self._scan_btn.clicked.connect(self._do_scan)
        self._all_btn = QPushButton("全选缓存项")
        self._all_btn.clicked.connect(lambda: self._set_all(True))
        self._none_btn = QPushButton("全不选")
        self._none_btn.clicked.connect(lambda: self._set_all(False))
        self._clean_btn = QPushButton("清理选中项")
        self._clean_btn.clicked.connect(self._do_clean)
        for b in (self._scan_btn, self._all_btn, self._none_btn, self._clean_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        bv.addLayout(btns)

        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        bv.addWidget(self._msg)
        root.addWidget(box)

        # --- 隔离区 ---
        rbox = SectionCard("隔离区（可还原）")
        rv = rbox.body_layout()
        self._q_list = QListWidget()
        self._q_list.setMaximumHeight(80)
        rv.addWidget(self._q_list)
        rb = QHBoxLayout()
        self._q_refresh = QPushButton("刷新")
        self._q_refresh.clicked.connect(self._refresh_quarantine)
        self._q_restore = QPushButton("还原选中批次")
        self._q_restore.clicked.connect(self._do_restore)
        rb.addWidget(self._q_refresh)
        rb.addWidget(self._q_restore)
        rb.addStretch(1)
        rv.addLayout(rb)
        root.addWidget(rbox)

        # --- 优先级降级 ---
        pbox = SectionCard("ACE 进程优先级降级（IFEO）")
        pv = pbox.body_layout()
        ph = QLabel(
            "把 ACE 的托盘 / 扫盘进程（SGuard 等）设为最低 CPU 优先级，"
            "让它们不再与游戏抢 CPU、磁盘与内存。写注册表，重启后生效；可随时恢复。"
        )
        ph.setObjectName("SubTitle")
        ph.setWordWrap(True)
        pv.addWidget(ph)
        pb = QHBoxLayout()
        self._prio_apply = QPushButton("应用降级")
        self._prio_apply.clicked.connect(self._do_apply_prio)
        self._prio_restore = QPushButton("恢复默认")
        self._prio_restore.clicked.connect(self._do_restore_prio)
        pb.addWidget(self._prio_apply)
        pb.addWidget(self._prio_restore)
        pb.addStretch(1)
        pv.addLayout(pb)
        root.addWidget(pbox)

    # ------------------------------------------------------------------ 状态

    def _refresh_status(self) -> None:
        """三个状态探针**全部走后台线程**。

        判据不是风格而是实测：`running_ace()` 跑一次 `tasklist` 子进程 88.5 ms、
        `find_ace_dirs()` 枚举全部盘符 18 ms、`priority_status()` 读 4 个 HKLM 键 16 ms
        （本机 2026-10-06 量）。原来它们在 `__init__` 里同步调用，而这个区段是嵌在
        「系统清理」页里的 ⇒ 每次打开那一页界面线程停约 0.12 秒。
        引擎抛异常/读不到时按「读不到」画，不折成「没有」。
        """
        def work():
            return (engine.find_ace_dirs(), engine.running_ace(),
                    engine.priority_status())

        def on_done(bundle: tuple) -> None:
            if not shiboken6.isValid(self):
                return
            try:
                dirs, procs, prio = bundle
            except (TypeError, ValueError):
                on_error("状态探针返回结构异常")
                return
            self._render_status(dirs, procs, prio)

        def on_error(e: str) -> None:
            if not shiboken6.isValid(self):
                return
            self._dirs_label.setText("ACE 目录：读不到 —— " + error_tail(e))
            self._proc_label.setText("正在运行：读不到进程表 —— " + error_tail(e))
            self._prio_label.setText("优先级状态：读不到 —— " + error_tail(e))

        run_task(work, on_done, on_err=on_error)

    def _render_status(self, dirs: dict, procs: dict, prio: dict) -> None:
        """把三份探针结果画到界面上（纯渲染，可单测）。"""
        self._dirs_label.setText(
            "ACE 目录：" + "、".join(dirs["dirs"]) if dirs.get("dirs")
            else "ACE 目录：未检测到（未安装或不在常见位置）"
        )
        if not procs.get("ok", False):
            # 枚举失败时 engine 给的 running 是空表，照旧显示"无 ACE 进程"就是一句谎
            self._proc_label.setText("正在运行：读不到进程表 —— " + procs.get("msg", ""))
        elif procs.get("running"):
            self._proc_label.setText(
                "正在运行：" + "、".join(procs["running"])
                + "　（本工具不会结束它们；如需清理被占用的文件，请先正常退出游戏）"
            )
        else:
            self._proc_label.setText("正在运行：无 ACE 进程")
        pmsg = prio.get("msg", "")
        self._prio_label.set_status("优先级状态：" + pmsg, "ok" if "已降级" in pmsg else "neutral")

    # ------------------------------------------------------------------ 扫描

    def _do_scan(self) -> None:
        self._msg.setText("扫描中…")
        self._scan_btn.setEnabled(False)

        def on_done(res: dict) -> None:
            self._scan_btn.setEnabled(True)
            self._items = res.get("items", [])
            self._list.clear()
            for it in self._items:
                kind = "驱动" if it["kind"] == "driver" else "缓存"
                item = QListWidgetItem(f"[{kind}] {it['path']}　{fmt_size(it['size'])}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Unchecked if it["kind"] == "driver"
                    else Qt.CheckState.Checked
                )
                item.setData(_USER_ROLE, it)
                self._list.addItem(item)
            self._msg.setText(res.get("msg", ""))
            self._refresh_quarantine()
            self._refresh_status()

        def on_err(e: str) -> None:
            self._scan_btn.setEnabled(True)
            self._msg.setText("扫描失败：" + error_tail(e))

        run_task(engine.scan_leftovers, on_done, on_err=on_err)

    def _set_all(self, state: bool) -> None:
        for i in range(self._list.count()):
            item = self._list.item(i)
            data = item.data(_USER_ROLE) or {}
            # "全选缓存项" 只勾缓存，不碰驱动（避免误清驱动）
            if state and data.get("kind") == "driver":
                continue
            item.setCheckState(Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)

    def _checked_paths(self) -> list[str]:
        out = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                data = item.data(_USER_ROLE) or {}
                if data.get("path"):
                    out.append(data["path"])
        return out

    def _do_clean(self) -> None:
        picked = self._checked_paths()
        if not picked:
            self._msg.setText("请先勾选要处理的项。")
            return
        # 铁律：不可逆（或近不可逆）操作必须二次确认。
        if not confirm(
            self,
            "确认清理 ACE 残留",
            f"将把选中的 {len(picked)} 个文件**移入隔离区**（不是删除，可随时还原）。\n\n"
            "提示：\n"
            "· 若文件被 ACE 进程占用会跳过，请先正常退出游戏再试；\n"
            "· 驱动文件被清理后，游戏下次启动会自动重新下载安装 ACE；\n"
            "· 清理后**重启前请勿启动游戏**。\n\n确定继续吗？",
            danger=True,
        ):
            self._msg.setText("已取消。")
            return
        self._msg.setText("清理中…")
        self._clean_btn.setEnabled(False)

        def on_done(res: dict) -> None:
            self._clean_btn.setEnabled(True)
            self._msg.setText(res.get("msg", "完成"))
            self._do_scan()

        def on_err(e: str) -> None:
            self._clean_btn.setEnabled(True)
            self._msg.setText("清理失败：" + error_tail(e))

        run_task(lambda: engine.clean_leftovers(picked), on_done, on_err=on_err)

    # ------------------------------------------------------------------ 隔离区

    def _refresh_quarantine(self) -> None:
        self._q_list.clear()
        for b in engine.list_quarantine().get("batches", []):
            note = "" if b.get("exact", True) else "　缺原路径清单，还原位置不保证"
            item = QListWidgetItem(
                f"{b['name']}　{b['count']} 个文件　{fmt_size(b['bytes'])}{note}"
            )
            item.setData(_USER_ROLE, b["path"])
            self._q_list.addItem(item)

    def _do_restore(self) -> None:
        cur = self._q_list.currentItem()
        if cur is None:
            self._msg.setText("请先在隔离区列表里选一个批次。")
            return
        if not confirm(self, "确认还原",
                       f"将把批次 {cur.text()} 里的文件还原回 ACE 目录。\n\n确定继续吗？"):
            return
        self._msg.setText(engine.restore_quarantine(cur.data(_USER_ROLE))["msg"])
        self._refresh_quarantine()

    # ------------------------------------------------------------------ 优先级

    def _do_apply_prio(self) -> None:
        if not is_admin():
            self._msg.setText(admin_msg("设置 ACE 进程优先级"))
            return
        st = engine.priority_status()
        # 二次确认必须写出**这次点下去会覆盖谁**：本机实测四个 SGuard 键上带着
        # 别的程序配的 CpuPriorityClass（值 1=REALTIME），不写出来用户以为自己在"降自己的"。
        extra = ""
        counts = st.get("counts") or {}
        if counts.get("other"):
            others = [f"{e['exe']}={e['cpu_priority']}"
                      for e in st.get("entries", []) if e.get("kind") == "other"]
            extra = ("\n\n注意：以下进程当前带着**不是本工具设的**优先级（"
                     + "、".join(others) + "）。\n"
                     "本工具会先把原值记进改动前快照，「恢复默认」时按那个值**写回**"
                     "（不是删除）。")
        if not confirm(
            self,
            "确认应用优先级降级",
            "将把 ACE 相关进程（SGuard 等）的 CPU 优先级设为**最低**（写 HKLM 的 IFEO）。\n\n"
            "作用：减少它们与游戏抢 CPU / 磁盘 / 内存。\n"
            "重启后生效，可随时「恢复默认」。" + extra + "\n\n确定继续吗？",
        ):
            return
        self._msg.setText(engine.apply_priority_downgrade()["msg"])
        self._refresh_status()

    def _do_restore_prio(self) -> None:
        if not is_admin():
            self._msg.setText(admin_msg("恢复 ACE 进程优先级"))
            return
        if not confirm(self, "确认恢复默认优先级",
                       "将移除 ACE 相关进程的优先级降级设置，恢复系统默认。\n\n确定继续吗？"):
            return
        self._msg.setText(engine.restore_priority()["msg"])
        self._refresh_status()
