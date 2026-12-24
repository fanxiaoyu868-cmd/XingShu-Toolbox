"""系统清理面板：扫描可选位置、显示体积并安全清理。

覆盖：临时文件、浏览器/游戏缓存、Windows 更新与传递优化缓存、错误报告、
缩略图、CBS 日志、DirectX/NVIDIA 着色器缓存、NuGet/pip 缓存等；并支持
「深度清理」与「清空回收站」；另提供 DISM++ / HiBit 风格的「深度维护」：
WinSxS 组件商店清理。所有删除仅针对白名单目录，且跳过正在使用与符号链接
指向的系统目录。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import clear_layout, confirm, error_tail
from ...core.widgets import EmptyStateWidget, FlowLayout, PageHeader, SectionCard
from .space_tab import SpaceTabMixin
from .scanner import (
    clean,
    clean_component_store,
    dism_restore_health,
    empty_recycle_bin,
    fmt_size,
    scan,
    sfc_scannow,
)

logger = get_logger()

class CleanupPanel(SpaceTabMixin, QWidget):
    def __init__(self):
        super().__init__()
        self._items: list[dict] = []
        self._checks: list[QCheckBox] = []
        self._deep = False
        self._init_ui()
        self._do_scan()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        root.addWidget(PageHeader(
            "清理与大文件",
            "安全清理白名单缓存与 ACE 残留，并支持 C 盘大文件占用快速透视（跳过符号链接防误删）。",
        ))

        self._tabs = QTabWidget()

        cache_scroll = QScrollArea()
        cache_scroll.setWidgetResizable(True)
        cache_page = QWidget()
        cl = QVBoxLayout(cache_page)
        cl.setContentsMargins(6, 12, 6, 12)
        cl.setSpacing(12)

        # Controls row: deep mode + recycle bin
        ctrl = QHBoxLayout()
        self._deep_chk = QCheckBox("深度清理（含内存转储等）")
        self._deep_chk.toggled.connect(lambda _: self._do_scan())
        ctrl.addWidget(self._deep_chk)
        ctrl.addStretch(1)
        self._recycle_btn = QPushButton("清空回收站")
        self._recycle_btn.clicked.connect(self._empty_recycle)
        ctrl.addWidget(self._recycle_btn)
        cl.addLayout(ctrl)

        maint = FlowLayout(spacing=8)
        maint_lbl = QLabel("系统维护（需管理员）：")
        maint_lbl.setObjectName("SubTitle")
        maint.addWidget(maint_lbl)
        self._component_btn = QPushButton("清理 WinSxS 组件商店 (DISM++)")
        self._component_btn.clicked.connect(self._run_component_cleanup)
        self._dism_repair_btn = QPushButton("DISM 映像修复")
        self._dism_repair_btn.setToolTip("运行 DISM /Online /Cleanup-Image /RestoreHealth 修复系统组件映像")
        self._dism_repair_btn.clicked.connect(self._run_dism_restore)
        self._sfc_btn = QPushButton("SFC 系统文件修复")
        self._sfc_btn.setToolTip("运行 sfc /scannow 扫描并修复受损的系统受保护文件")
        self._sfc_btn.clicked.connect(self._run_sfc_scan)
        maint.addWidget(self._component_btn)
        maint.addWidget(self._dism_repair_btn)
        maint.addWidget(self._sfc_btn)
        cl.addLayout(maint)

        box = SectionCard("可清理项目（勾选需要清理的项）")
        box_layout = box.body_layout()

        self._clean_empty = EmptyStateWidget(
            "正在扫描可安全清理的缓存目录…",
            "仅扫描临时文件、浏览器/游戏/DirectX/NVIDIA 着色器及更新缓存，绝不触碰用户个人文件。",
            icon_text="扫描",
        )
        box_layout.addWidget(self._clean_empty)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(180)
        self._list_widget = QWidget()
        self._list_layout = QVBoxLayout(self._list_widget)
        self._list_layout.setSpacing(8)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._list_widget)
        self._clean_scroll = scroll
        self._clean_scroll.setVisible(False)
        box_layout.addWidget(scroll)
        cl.addWidget(box)

        row = FlowLayout(spacing=8)
        self._scan_btn = QPushButton("刷新列表")
        self._scan_btn.clicked.connect(self._do_scan)
        self._all_btn = QPushButton("全选")
        self._all_btn.clicked.connect(lambda: self._set_all(True))
        self._none_btn = QPushButton("清空选择")
        self._none_btn.clicked.connect(lambda: self._set_all(False))
        self._clean_btn = QPushButton("开始清理")
        self._clean_btn.setObjectName("Primary")
        self._clean_btn.clicked.connect(self._do_clean)
        for b in (self._scan_btn, self._all_btn, self._none_btn, self._clean_btn):
            row.addWidget(b)
        cl.addLayout(row)

        self._total = QLabel("正在统计可清理项…")
        cl.addWidget(self._total)

        self._status = QLabel("")
        self._status.setVisible(False)
        cl.addWidget(self._status)

        from ..aceclean.panel import AceCleanSection

        cl.addWidget(AceCleanSection())
        cl.addStretch(1)
        cache_scroll.setWidget(cache_page)

        self._tabs.addTab(cache_scroll, "缓存与反作弊清理")
        self._tabs.addTab(self._build_space_tab(), "C 盘大文件透视")
        root.addWidget(self._tabs, 1)

    def select_tab_by_key(self, key: str) -> None:
        if (key or "").strip().lower() == "space":
            self._tabs.setCurrentIndex(1)
        else:
            self._tabs.setCurrentIndex(0)

    def _set_status(self, text: str) -> None:
        t = (text or "").strip()
        self._status.setText(t)
        self._status.setVisible(bool(t) and t != "就绪")

    def _do_scan(self) -> None:
        self._deep = self._deep_chk.isChecked()
        self._set_status("正在扫描…")
        run_task(
            lambda: scan(self._deep),
            self._on_scan,
            on_err=lambda e: self._set_status("无法读取列表：" + error_tail(e)),
        )

    def _on_scan(self, items: list[dict]) -> None:
        self._items = items
        clear_layout(self._list_layout)
        self._checks.clear()

        has_items = bool(items)
        if hasattr(self, "_clean_empty") and hasattr(self, "_clean_scroll"):
            self._clean_empty.setVisible(not has_items)
            self._clean_scroll.setVisible(has_items)
            if not has_items:
                self._clean_empty.set_message(
                    "暂无待清理的缓存残留",
                    "白名单缓存目录均已很干净，可切换到「C 盘大文件透视」继续检查系统大文件。",
                )

        total = 0
        for it in items:
            row = QHBoxLayout()
            tag = "（深度）" if not it.get("safe", True) else ""
            chk = QCheckBox(f"{it['label']}{tag}  —  {fmt_size(it['size'])}（{it['count']} 个文件）")
            chk.setChecked(it["default"])
            row.addWidget(chk)
            self._checks.append(chk)
            self._list_layout.addLayout(row)
            total += it["size"]
        self._total.setText(f"合计可清理：{fmt_size(total)}（{len(items)} 个位置）")
        self._set_status("")

    def _set_all(self, state: bool) -> None:
        for c in self._checks:
            c.setChecked(state)

    def _set_op_buttons(self, enabled: bool) -> None:
        """清理/扫描/回收站/组件清理执行期间禁用操作按钮，防重复触发。"""
        for b in (self._scan_btn, self._clean_btn, self._recycle_btn, self._component_btn):
            b.setEnabled(enabled)

    def _do_clean(self) -> None:
        selected = [
            it["id"] for it, c in zip(self._items, self._checks) if c.isChecked()
        ]
        if not selected:
            self._set_status("未选择任何项目。")
            return
        # 清理是**永久删除**（os.remove，不进回收站、不可撤销），
        # 必须二次确认 —— 见 AGENTS.md 第 4 节铁律。
        if not confirm(
            self,
            "确认清理",
            f"即将永久删除所选 {len(selected)} 个类别下的文件。\n\n"
            "注意：这些文件将被直接删除，不进入回收站，无法撤销。\n\n确定继续吗？",
            danger=True,
        ):
            self._set_status("已取消。")
            return
        # 效果对照：在动手**之前**留一份系统盘快照，清理完再采一份对出来
        # （v1.2.72）。get_disk_usage 走 GetDiskFreeSpaceExW，耗时可忽略。
        from ..dashboard.system import get_disk_usage

        self._disk_before = get_disk_usage()
        self._set_status("清理中…")
        self._set_op_buttons(False)

        def work(ids=selected):
            return clean(ids)

        def on_done(res: dict) -> None:
            self._set_op_buttons(True)
            self._on_cleaned(res)

        def on_error(e: str) -> None:
            self._set_op_buttons(True)
            self._set_status("清理失败：" + error_tail(e))

        run_task(work, on_done, on_err=on_error)

    def _on_cleaned(self, res: dict) -> None:
        base = (
            f"已清理 {res['removed']} 个文件，释放 {fmt_size(res['freed'])}"
            + (f"（{res['errors']} 个跳过）" if res["errors"] else "")
        )
        # 前后对照：让用户看得见"这趟到底腾出了多少"（v1.2.72）
        from ..dashboard.system import disk_usage_delta, get_disk_usage

        d = disk_usage_delta(getattr(self, "_disk_before", None), get_disk_usage())
        if d and abs(d["free_delta_gb"]) >= 0.1:      # 过滤测量噪声
            sign = "+" if d["free_delta_gb"] > 0 else ""
            extra = f"，占用 {d['percent_before']}% → {d['percent_after']}%"
            if d["percent_delta"] is None:
                extra = ""
            base += (
                f"\n系统盘可用：{d['free_before']} → {d['free_after']} GB"
                f"（{sign}{d['free_delta_gb']} GB{extra}）"
            )
        self._set_status(base)
        self._status.setWordWrap(True)
        self._do_scan()

    def _empty_recycle(self) -> None:
        # 铁律（AGENTS.md §4）：不可逆操作必须二次确认。
        # 清空回收站会**永久删除**其中的文件且无法恢复，此前缺 confirm（2026-10-04 补）。
        if not confirm(
            self,
            "确认清空回收站",
            "即将清空回收站，其中的文件将被永久删除，无法恢复。\n\n确定继续吗？",
            danger=True,
        ):
            self._set_status("已取消。")
            return
        self._set_status("正在清空回收站…")
        self._recycle_btn.setEnabled(False)

        def on_done(r) -> None:
            self._recycle_btn.setEnabled(True)
            self._set_status(r.get("msg", "操作完成"))

        def on_error(e: str) -> None:
            self._recycle_btn.setEnabled(True)
            self._set_status("清空回收站失败：" + error_tail(e))

        run_task(empty_recycle_bin, on_done, on_err=on_error)

    def _run_component_cleanup(self) -> None:
        # 铁律（AGENTS.md §4）：系统级写操作三件套 = 权限校验 + 二次确认 + 可恢复性。
        # DISM /StartComponentCleanup 必须管理员；且清理后**无法回退到旧组件**，
        # 此前两者皆缺（2026-10-04 补）—— 非管理员下只会抛一句含糊的失败。
        if not is_admin():
            self._set_status(admin_msg("WinSxS 组件商店清理"))
            return
        if not confirm(
            self,
            "确认清理组件商店",
            "即将清理 WinSxS 组件商店（DISM /StartComponentCleanup）。\n\n"
            "注意：旧的组件版本将被删除，清理后无法回退，且可能耗时数分钟。\n\n"
            "确定继续吗？",
            danger=True,
        ):
            self._set_status("已取消。")
            return
        self._set_status("正在清理 WinSxS 组件商店（DISM 可能需要数分钟）…")
        self._component_btn.setEnabled(False)
        run_task(
            clean_component_store,
            lambda r: (self._set_status(r.get("msg", "操作完成")), self._component_btn.setEnabled(True)),
            on_err=lambda e: (self._set_status("组件商店清理失败：" + error_tail(e)), self._component_btn.setEnabled(True)),
        )

    def _run_dism_restore(self) -> None:
        if not is_admin():
            self._set_status(admin_msg("DISM 映像修复"))
            return
        if not confirm(
            self,
            "确认运行 DISM 映像修复",
            "将执行 DISM /Online /Cleanup-Image /RestoreHealth 检查并修复系统组件存储。\n"
            "过程可能持续数分钟（需要网络或本地组件源），确定继续吗？",
        ):
            self._set_status("已取消。")
            return
        self._set_status("正在运行 DISM /RestoreHealth（可能需要数分钟）…")
        self._dism_repair_btn.setEnabled(False)
        run_task(
            dism_restore_health,
            lambda r: (self._set_status(r.get("msg", "操作完成")), self._dism_repair_btn.setEnabled(True)),
            on_err=lambda e: (self._set_status("DISM 修复失败：" + error_tail(e)), self._dism_repair_btn.setEnabled(True)),
        )

    def _run_sfc_scan(self) -> None:
        if not is_admin():
            self._set_status(admin_msg("SFC 系统文件修复"))
            return
        if not confirm(
            self,
            "确认运行 SFC 系统文件校验",
            "将执行 sfc /scannow 扫描并修复受保护的系统文件，过程可能持续数分钟。\n确定继续吗？",
        ):
            self._set_status("已取消。")
            return
        self._set_status("正在运行 sfc /scannow（可能需要数分钟）…")
        self._sfc_btn.setEnabled(False)
        run_task(
            sfc_scannow,
            lambda r: (self._set_status(r.get("msg", "操作完成")), self._sfc_btn.setEnabled(True)),
            on_err=lambda e: (self._set_status("SFC 扫描失败：" + error_tail(e)), self._sfc_btn.setEnabled(True)),
        )
