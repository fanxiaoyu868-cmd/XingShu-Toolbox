"""Application shell: main window, grouped side navigation and page animation.

The window is split into a fixed-width navigation column and a content area
driven by a :class:`~PySide6.QtWidgets.QStackedWidget`. Navigation is organised
into logical groups (declared in :data:`core.framework.registry.NAV_LAYOUT`:
总览 / 性能与硬件 / 网络与外设 / 系统调优 / 维护与设置) with an
optional live search. The toolbox is now focused exclusively on overclocking /
gaming system optimisation: text / format / query / online tools have been
removed.
"""
from __future__ import annotations

import os

from PySide6.QtCore import (
    QEvent,
    Qt,
    QEasingCurve,
    QPropertyAnimation,
    QSize,
    QTimer,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from .admin import is_admin, relaunch_as_admin
from .config import get_config, get_favorites, set_config, set_favorites
from .icons import load_icon
from .log import get_logger
from .theme import (
    MODE_DARK,
    MODE_LIGHT,
    MODE_SCHEDULE,
    MODE_SYSTEM,
    SystemThemeFilter,
    ThemeScheduler,
    apply,
    get_mode,
    set_mode,
)
from .ui import confirm
from .framework import registry
from .framework.palette import build_palette_entries, search_palette

logger = get_logger()

# 导航 / 懒加载 / 全局搜索的唯一事实源在 core/framework/registry.py（F1）。
# 这三个名字是**派生视图**而非字面量：形状与旧的手工对齐常量逐项相等，由
# tests/test_framework.py::TestRegistryGolden 锁定。保留这三个名字是为了让本文件
# 的三处消费点零改动 —— 不要再在这里加回页面字面量。
NAV_GROUPS = registry.nav_groups()
_SEARCH_EXTRA = registry.search_extra()

#: 折叠状态按**组名**存（`nav_collapsed`），而组名会被重排改掉：ISS-136 改过一轮，
#: ISS-137 第 ② 步又把 6 个组名里的 5 个换了。所以配置里一定会留着上一版的旧组名 ——
#: 那些键永远匹配不到任何分组头，是**惰性**的，但会在每次重排后继续堆积。
#: 收在这里而不是散在两处消费点：读的时候只认当前存在的组，写的时候顺手把不认识的丢掉。
#: 为什么不"启动即清理磁盘"：那等于在渲染路径上写配置文件，收益只是让列表短一点。
_KNOWN_GROUPS = frozenset(g for g, _ in NAV_GROUPS)


def collapse_state(raw, known: frozenset[str] = _KNOWN_GROUPS) -> set[str]:
    """`nav_collapsed` 原始列表 → 只含当前存在的组名的集合。非字符串元素一并丢掉。"""
    return {t for t in (raw or []) if isinstance(t, str) and t in known}

_THEME_ORDER = (MODE_SYSTEM, MODE_DARK, MODE_LIGHT, MODE_SCHEDULE)
_THEME_LABEL = {MODE_SYSTEM: "跟随系统", MODE_DARK: "深色", MODE_LIGHT: "浅色", MODE_SCHEDULE: "定时"}
_THEME_ICON = {
    MODE_SYSTEM: "theme_auto",
    MODE_DARK: "theme_dark",
    MODE_LIGHT: "theme_light",
    MODE_SCHEDULE: "theme_auto",
}


class _NavButton(QPushButton):
    """Side-navigation entry with an ``active`` visual state and an icon."""

    def __init__(self, text: str, sub: str, icon_name: str, index: int):
        super().__init__(text)
        self.setObjectName("NavBtn")
        self.setIcon(load_icon(icon_name))
        self.setIconSize(QSize(20, 20))
        self.setToolTip(sub)
        self._full_text = text
        self._sub_text = sub
        self._index = index
        self._active = False
        self._compact = False
        self.setProperty("active", False)
        self.setProperty("compact", False)

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self.setProperty("compact", self._compact)
        if self._compact:
            self.setText("")
            self.setToolTip(f"{self._full_text} — {self._sub_text}")
        else:
            self.setText(self._full_text)
            self.setToolTip(self._sub_text)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_active(self, active: bool) -> None:
        if self._active == active:
            return
        self._active = active
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)


class _CommandPaletteDialog(QDialog):
    """全局命令面板（Ctrl+K）：一次检索全部页面、优化项与快捷动作。"""

    _KIND_TAG = {"page": "页面", "capability": "优化项", "action": "动作"}

    def __init__(self, entries, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("命令面板 (Ctrl+K)")
        self.setModal(True)
        self.resize(560, 440)
        self._entries = list(entries)
        self.selected_item = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self._input = QLineEdit()
        self._input.setPlaceholderText("输入页面名、优化项关键词或动作（如：延迟 / 遥测 / 回滚 / 主题）…")
        self._input.textChanged.connect(self._refresh)
        self._input.installEventFilter(self)
        root.addWidget(self._input)

        self._list = QListWidget()
        self._list.setWordWrap(True)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemActivated.connect(self._accept_item)
        root.addWidget(self._list, 1)

        hint = QLabel("↑/↓ 选择 · Enter 执行/跳转 · Esc 关闭")
        hint.setObjectName("SubTitle")
        root.addWidget(hint)

        self._refresh("")
        self._input.setFocus()

    def _refresh(self, query: str) -> None:
        hits = search_palette(self._entries, query, limit=30)
        self._list.clear()
        for entry in hits:
            tag = self._KIND_TAG.get(entry.kind, entry.kind)
            text = f"[{tag}] {entry.title}"
            if entry.subtitle:
                text += f"  —  {entry.subtitle}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self._list.addItem(item)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def _accept_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        self.selected_item = item.data(Qt.ItemDataRole.UserRole)
        self.accept()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            count = self._list.count()
            if key == Qt.Key.Key_Down and count > 0:
                self._list.setCurrentRow((self._list.currentRow() + 1) % count)
                return True
            if key == Qt.Key.Key_Up and count > 0:
                self._list.setCurrentRow((self._list.currentRow() - 1) % count)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._accept_item(self._list.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, event)


class MainWindow(QMainWindow):
    """Primary window hosting every feature panel."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1280, 820)
        self.setMinimumSize(980, 640)

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.nav = QFrame()
        self.nav.setObjectName("SideNav")
        self.nav.setFixedWidth(258)
        nav_root = QVBoxLayout(self.nav)
        nav_root.setContentsMargins(0, 0, 0, 0)
        nav_root.setSpacing(0)
        # 导航内容放入可滚动区域：容纳精简 3 组 7 页 + 搜索 + 收藏快捷区而不溢出。
        self._nav_scroll = QScrollArea()
        self._nav_scroll.setWidgetResizable(True)
        self._nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_content = QWidget()
        nav_layout = QVBoxLayout(nav_content)
        nav_layout.setContentsMargins(14, 16, 14, 14)
        nav_layout.setSpacing(6)
        self._nav_scroll.setWidget(nav_content)
        nav_root.addWidget(self._nav_scroll)
        root.addWidget(self.nav)

        content_shell = QWidget()
        shell_layout = QVBoxLayout(content_shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self._reboot_dismissed_count = 0
        self._reboot_banner = self._build_reboot_banner()
        self._reboot_banner.setVisible(False)
        shell_layout.addWidget(self._reboot_banner)

        self._stack = QStackedWidget()
        self._stack.setObjectName("Content")
        # 内容区放入可滚动容器：页面内容超高时可滚动，避免底部被裁切。
        self._content_scroll = QScrollArea()
        self._content_scroll.setWidgetResizable(True)
        self._content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._content_scroll.setWidget(self._stack)
        shell_layout.addWidget(self._content_scroll, 1)
        root.addWidget(content_shell, 1)

        from .reboot_queue import subscribe as _sub_reboot

        _sub_reboot(self._on_reboot_queue_changed)

        self._nav_buttons: list[_NavButton] = []
        self._nav_groups: list[tuple[QPushButton, list[_NavButton]]] = []
        self._group_header: dict[str, QPushButton] = {}  # 分组名 → 折叠头按钮
        self._nav_titles: list[str] = []  # 每页标题（与页索引一一对应）
        self._nav_subs: list[str] = []  # 每页副标题（搜索用）
        # 指示器放入可滚动内容，坐标与按钮同空间（随滚动移动）。
        self._indicator = QFrame(nav_content)
        self._indicator.setObjectName("Indicator")
        # 样式走 theme QSS 的 #Indicator 规则（跟随强调色自定义），
        # 勿内联硬编码颜色：内联样式不经过 apply() 的强调色替换管道。
        self._indicator.setFixedSize(4, 38)
        self._indicator.hide()
        # 动画实例复用：快速切换页面时 stop 旧动画再启动新的，避免多实例叠加。
        self._indicator_anim: QPropertyAnimation | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._fade_widget: QWidget | None = None

        # 收藏 / 自检模式（「最近使用」已于 v1.2.9 移除，此处勿再恢复）
        # 页面合并后旧配置可能残留已删标题。ISS-204：先按 core/favorites.py 的
        # LEGACY_TITLE_MAP 迁移（「后台与遥测」→「系统优化」），再过滤彻底失效的，
        # 避免升级后用户收藏凭空少一项、还得手动重新收藏。
        valid_titles = {
            item[0]
            for _g, items in NAV_GROUPS
            for item in items
        }
        from .favorites import migrate_favorites  # noqa: PLC0415  规则层无 Qt，按需导入

        stored = get_favorites()
        migrated, _notes = migrate_favorites(stored, valid_titles)
        if migrated != stored:
            set_favorites(migrated)        # 一次性写回，旧键不会每次启动都重迁
        self._fav_titles: set[str] = set(migrated)
        self._selftest = bool(os.environ.get("CHUDONG_SELFTEST"))

        from .toast import install_toast_manager

        install_toast_manager(self)

        self._build_nav_header(nav_layout)
        self._build_nav_buttons(nav_layout)
        self._build_pages()
        self._build_tray()
        self._install_theme_watcher()

        self._render_quick()
        # 全局命令面板快捷键（Ctrl+K）：检索全部页面、F3 能力与壳级快捷动作。
        self._palette_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self._palette_shortcut.activated.connect(self._open_command_palette)
        # 三参重载（带 context）是必须的：二参版 `singleShot(0, lambda: self…)` 会把
        # 窗口攥在闭包里，窗口先被销毁时回调照样开火，打在半死的 `_stack` 上
        # —— 实测 `RuntimeError: ... QStackedWidget already deleted`（ISS-192）。
        QTimer.singleShot(0, self, lambda: (self._switch_page(0, animate=False), self._sync_window_chrome()))

        # 真正退出前恢复后台运行时状态（HypoMux 系统代理等）。
        # 挂 aboutToQuit 而非 closeEvent：托盘「退出程序」走 QApplication.quit()，
        # 不经过 closeEvent；aboutToQuit 对「窗口关闭退出」「托盘退出」两条路径都生效。
        self._exit_restore_sched = False
        QApplication.instance().aboutToQuit.connect(self._cleanup_on_exit)

    def _cleanup_on_exit(self) -> None:
        """退出前清理：停止 HypoMux 代理并还原系统代理设置。

        代理工作线程全部是 daemon，进程退出即死；若不还原注册表里的系统代理，
        代理地址将指向一个已死端口，用户浏览器等应用会**整机断网**。
        幂等保护：多条退出路径（closeEvent→quit / 托盘 quit）只执行一次。

        除正常停止外，还需处理**上次异常退出（崩溃/强杀）的残留**：此时进程
        早已不在（``running=False``），但注册表仍指向本工具的端口且磁盘留有备份，
        不还原同样导致断网。该还原走 HKCU，**不需要管理员权限**。
        """
        if getattr(self, "_exit_cleaned", False):
            return
        self._exit_cleaned = True
        # 运行态回切（代理 / gamesession）统一交给 F4 lifecycle：那里的**调用顺序**
        # 是 ISS-022/034 的口径所在，收成一个可测函数而不是留在本 Qt 槽里靠注释维持。
        # core→modules 的反向依赖仍留在 lifecycle 内部按函数惰性导入。
        from .framework import lifecycle

        lifecycle.restore_runtime_state(
            restore_sched=True if self._exit_restore_sched else None
        )

        # 各页面若持有需要显式还原的运行时系统修改（如显示器 Gamma 查找表），
        # 在此统一还原。页面是懒加载的，只有已实例化的才需要处理。
        for page in getattr(self, "_page_widgets", ()) or ():
            cleanup = getattr(page, "cleanup_on_exit", None)
            if callable(cleanup):
                try:
                    cleanup()
                except Exception:  # noqa: BLE001 - 清理失败不阻断退出
                    logger.exception("exit cleanup failed: %s", type(page).__name__)

    # --- navigation --------------------------------------------------------

    def _build_nav_header(self, layout: QVBoxLayout) -> None:
        brand_card = QFrame()
        brand_card.setObjectName("NavBrandCard")
        brand_row = QHBoxLayout(brand_card)
        brand_row.setContentsMargins(9, 9, 9, 9)
        brand_row.setSpacing(9)
        self._nav_logo = QLabel()
        self._nav_logo.setPixmap(load_icon("app").pixmap(QSize(30, 30)))
        self._nav_logo.setFixedSize(30, 30)
        brand_row.addWidget(self._nav_logo)

        self._nav_brand_box = QWidget()
        title_col = QVBoxLayout(self._nav_brand_box)
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        title = QLabel(__app_name__)
        title.setObjectName("Title")
        sub = QLabel(f"v{__version__} · 游戏与系统调优")
        sub.setObjectName("ToolDesc")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        brand_row.addWidget(self._nav_brand_box, 1)

        self._nav_compact = False
        self._nav_manual_override: bool | None = None
        self._nav_collapse_btn = QPushButton("«")
        self._nav_collapse_btn.setObjectName("CompactBtn")
        self._nav_collapse_btn.setFixedWidth(38)
        self._nav_collapse_btn.setToolTip("折叠 / 展开左侧导航栏")
        self._nav_collapse_btn.clicked.connect(self._toggle_nav_compact)
        brand_row.addWidget(self._nav_collapse_btn)
        layout.addWidget(brand_card)
        layout.addSpacing(4)

        self._nav_top_widget = QWidget()
        top_row = QHBoxLayout(self._nav_top_widget)
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)
        self._admin_pill = QPushButton()
        self._admin_pill.setObjectName("AdminPill")
        self._refresh_admin_pill()
        self._admin_pill.clicked.connect(self._on_admin_clicked)
        top_row.addWidget(self._admin_pill, 1)

        self._theme_btn = QPushButton()
        self._theme_btn.setObjectName("ThemeBtn")
        self._theme_btn.clicked.connect(self._on_theme_clicked)
        self._update_theme_btn()
        top_row.addWidget(self._theme_btn)

        # 收藏当前页星标
        self._fav_btn = QPushButton()
        self._fav_btn.setObjectName("ThemeBtn")
        self._fav_btn.setFixedWidth(42)
        self._fav_btn.setToolTip("收藏 / 取消收藏当前页面")
        self._fav_btn.clicked.connect(self._toggle_fav)
        top_row.addWidget(self._fav_btn)
        layout.addWidget(self._nav_top_widget)

        # 全局搜索：可编辑下拉，输入即过滤、回车/选择即跳转
        self._search_box = QComboBox()
        self._search_box.setObjectName("NavSearch")
        self._search_box.setEditable(True)
        self._search_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._search_box.lineEdit().setPlaceholderText("搜索工具… (Ctrl+K)")
        self._search_box.setToolTip("输入关键词快速跳转，或按 Ctrl+K 打开全局命令面板")
        self._search_box.lineEdit().textChanged.connect(self._on_search_changed)
        self._search_box.activated.connect(self._on_search_activated)
        self._search_box.lineEdit().returnPressed.connect(self._on_search_enter)
        layout.addWidget(self._search_box)
        layout.addSpacing(4)

        # 收藏快捷区（内容由 _render_quick 动态重建）
        self._quick = QWidget()
        self._quick_layout = QVBoxLayout(self._quick)
        self._quick_layout.setContentsMargins(0, 0, 0, 0)
        self._quick_layout.setSpacing(4)
        layout.addWidget(self._quick)
        layout.addSpacing(4)

    def _render_quick(self) -> None:
        """重建「收藏」快捷区（无内容时不显示）。"""
        # 清空旧内容
        while self._quick_layout.count():
            item = self._quick_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        def add_section(label: str, titles: list[str]) -> None:
            if not titles:
                return
            sec = QLabel(label)
            sec.setObjectName("NavSection")
            self._quick_layout.addWidget(sec)
            for t in titles:
                btn = QPushButton(t)
                btn.setObjectName("QuickNav")
                btn.setToolTip(f"前往：{t}")
                btn.clicked.connect(lambda _=False, title=t: self._jump_to_title(title))
                self._quick_layout.addWidget(btn)

        # 启动时已迁移并写回；这里仍走一次纯函数：配置被外部手工改回旧标题、
        # 或未来又并入新页时，快捷区也不会静默少一项 / 多出死按钮。
        from .favorites import migrate_favorites  # noqa: PLC0415

        filtered, _ = migrate_favorites(get_favorites(), self._nav_titles)
        add_section("收藏", filtered)
        self._quick.setVisible(self._quick_layout.count() > 0)

    def _jump_to_title(self, title: str) -> None:
        try:
            idx = self._nav_titles.index(title)
        except ValueError:
            return
        self._switch_page(idx)

    def _toggle_fav(self) -> None:
        if not self._nav_titles:
            return
        idx = self._stack.currentIndex()
        title = self._nav_titles[idx]
        favs = list(get_favorites())
        if title in self._fav_titles:
            self._fav_titles.discard(title)
            favs = [t for t in favs if t != title]
        else:
            self._fav_titles.add(title)
            favs.append(title)
        set_favorites(favs)
        self._update_fav_btn()
        self._render_quick()

    def _update_fav_btn(self) -> None:
        title = self._nav_titles[self._stack.currentIndex()] if self._nav_titles else ""
        self._fav_btn.setText("★" if title in self._fav_titles else "☆")

    # --- 全局搜索 ---------------------------------------------------------
    def _build_search_index(self) -> None:
        """按页面标题/副标题 + 额外关键词建立搜索索引。"""
        self._search_index: list[dict] = []
        for i, title in enumerate(self._nav_titles):
            sub = self._nav_subs[i] if i < len(self._nav_subs) else ""
            kws = set((title + " " + sub).split())
            kws.update(_SEARCH_EXTRA.get(title, ()))
            self._search_index.append({
                "title": title,
                "index": i,
                "keywords": " ".join(sorted(x.lower() for x in kws)),
            })

    def _on_search_changed(self, text: str) -> None:
        text = text.strip().lower()
        box = self._search_box
        edit = box.lineEdit()
        # 往可编辑 QComboBox 里 addItem 会把 currentIndex 置 0，Qt 随即用该候选项
        # 的文本覆盖 lineEdit —— 用户每敲一个字，输入就被「前往：XXX」替换掉，
        # 搜索框因此完全不可用。重建候选后必须把用户原文写回。
        # 另：blockSignals 加在 box 上无效（信号来自 lineEdit 而非 box），
        # 不阻塞 lineEdit 会递归触发本函数。
        edit.blockSignals(True)
        box.blockSignals(True)
        try:
            typed = edit.text()
            box.clear()
            if text:
                for entry in self._search_index:
                    if text in entry["keywords"]:
                        box.addItem(f"前往：{entry['title']}", entry["index"])
            edit.setText(typed)
        finally:
            edit.blockSignals(False)
            box.blockSignals(False)

    def _on_search_activated(self, index: int) -> None:
        page = self._search_box.itemData(index)
        if page is not None:
            self._switch_page(int(page))
            self._search_box.clearEditText()
            self._search_box.clear()

    def _on_search_enter(self) -> None:
        # 回车：跳转到第一个匹配项（若有）。
        if self._search_box.count() > 0:
            self._on_search_activated(0)

    def _open_command_palette(self) -> None:
        """弹出全局命令面板（Ctrl+K），按用户选择执行跳转或壳级快捷动作。"""
        entries = build_palette_entries(include_capabilities=True)
        dlg = _CommandPaletteDialog(entries, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_item is not None:
            self._execute_palette_item(dlg.selected_item)

    def _execute_palette_item(self, item) -> None:
        """执行命令面板选中的条目（纯分发，不绕过任何写操作确认门）。"""
        action = getattr(item, "action_id", "") or ""
        if action == "theme_cycle":
            self._on_theme_clicked()
            return
        if action == "toggle_fav":
            self._toggle_fav()
            return
        if action == "toggle_simple_mode":
            self.toggle_simple_mode_live()
            return
        if action.startswith("scene:"):
            scene_cmd = action.split(":", 1)[1]
            page = self._ensure_page(0)
            self._switch_page(0)
            if scene_cmd == "restore":
                fn = getattr(page, "restore_scene_from_external", None)
                if callable(fn):
                    fn()
            else:
                fn = getattr(page, "preview_and_apply_scene", None)
                if callable(fn):
                    fn(scene_cmd)
            return
        if action.startswith("nav:"):
            parts = action.split(":", 2)
            if len(parts) >= 2:
                self.navigate_to(parts[1], parts[2] if len(parts) > 2 else "")
            return
        if action == "export_bundle":
            s_idx = registry.page_index_by_id("settings")
            if s_idx is None:
                s_idx = len(self._nav_buttons) - 1
            page = self._ensure_page(s_idx)
            self._switch_page(s_idx)
            fn = getattr(page, "export_config_bundle", None)
            if callable(fn):
                fn()
            return
        page_index = getattr(item, "page_index", None)
        if page_index is not None:
            self._switch_page(int(page_index))
        if getattr(item, "kind", "") == "capability" and page_index is not None:
            page_w = self._page_widgets[int(page_index)]
            applier = getattr(page_w, "apply_search_query", None)
            if callable(applier):
                applier(getattr(item, "title", ""))
            self.toast("已定位优化项", f"「{getattr(item, 'title', '')}」已打开到当前页面", tone="info")
        if action == "rollback_center":
            page = self._ensure_page(0)
            opener = getattr(page, "open_rollback_center", None)
            if callable(opener):
                opener()
        elif action == "run_diagnose":
            page = self._ensure_page(0)
            runner = getattr(page, "run_diagnose_from_palette", None)
            if callable(runner):
                runner()
        elif action == "full_verify":
            page = self._ensure_page(0)
            opener = getattr(page, "open_verify_audit", None)
            if callable(opener):
                opener()

    def _update_theme_btn(self) -> None:
        mode = get_mode()
        self._theme_btn.setIcon(load_icon(_THEME_ICON[mode]))
        self._theme_btn.setIconSize(QSize(18, 18))
        self._theme_btn.setText(_THEME_LABEL[mode])

    def toggle_simple_mode_live(self, target: bool | None = None) -> bool:
        """即时热切换精简 / 极客全量模式（无需重启）。"""
        from .ui_mode import simple_mode

        nxt = (not simple_mode()) if target is None else bool(target)
        set_config("simple_mode", nxt)
        for pw in getattr(self, "_page_widgets", ()) or ():
            if pw is None:
                continue
            hot = getattr(pw, "apply_ui_mode", None)
            if callable(hot):
                try:
                    hot(nxt)
                except Exception as exc:
                    logger.debug("热更新页面模式失败 (%s): %s", type(pw).__name__, exc)
        self.toast(
            "界面模式已即时切换",
            f"当前已切换为「{'精简模式（安全精选）' if nxt else '极客模式（全量功能）'}」，所有专家标签已实时刷新。",
            tone="ok",
        )
        return nxt

    def _on_theme_clicked(self) -> None:
        cur = get_mode()
        nxt = _THEME_ORDER[(_THEME_ORDER.index(cur) + 1) % len(_THEME_ORDER)]
        set_mode(nxt)
        apply(QApplication.instance(), nxt)
        self._sync_window_chrome()
        self._update_theme_btn()
        self.toast("主题已切换", f"当前外观模式：{_THEME_LABEL.get(nxt, nxt)}", tone="info")

    def _refresh_admin_pill(self) -> None:
        adm = bool(is_admin())
        self._admin_pill.setText("管理员" if adm else "非管理员")
        self._admin_pill.setToolTip("当前已具备管理员权限" if adm else "点击以管理员身份重新启动")
        if self._admin_pill.property("admin") != adm:
            self._admin_pill.setProperty("admin", adm)
            style = self._admin_pill.style()
            if style is not None:
                style.unpolish(self._admin_pill)
                style.polish(self._admin_pill)

    def _on_admin_clicked(self) -> None:
        if is_admin():
            return
        if relaunch_as_admin():
            QApplication.instance().quit()

    def _build_nav_buttons(self, layout: QVBoxLayout) -> None:
        from .ui_mode import simple_mode

        collapsed = collapse_state(get_config().get("nav_collapsed", []))
        for group, items in NAV_GROUPS:
            # 分组标题是可点击按钮：点击折叠 / 展开该分组（状态持久化）。
            # 「组标题一定非空」由 tests/test_framework.py 的布局不变量守住，
            # 这里不再为空标题兜一层 None —— 旧布局的尾组正是因为没有标题，
            # 设置 / 反馈两页在侧栏上看起来"无家可归"（ISS-136）。
            header = QPushButton("▾  " + group if group not in collapsed else "▸  " + group)
            header.setObjectName("NavGroup")
            header.setToolTip("点击折叠 / 展开此分组")
            header.clicked.connect(lambda _=False, g=group: self._toggle_group(g))
            layout.addWidget(header)
            self._group_header[group] = header
            btns: list[_NavButton] = []
            for title, sub, icon_name in items:
                idx = len(self._nav_buttons)
                btn = _NavButton(title, sub, icon_name, idx)
                btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
                btns.append(btn)
                self._nav_buttons.append(btn)
                self._nav_titles.append(title)
                self._nav_subs.append(sub)
                layout.addWidget(btn)
                if group in collapsed:
                    btn.setVisible(False)
            self._nav_groups.append((header, btns))
        layout.addStretch(1)
        self._build_search_index()

    def _apply_nav_compact(self, compact: bool) -> None:
        compact = bool(compact)
        if getattr(self, "_nav_compact", False) == compact:
            return
        self._nav_compact = compact
        self.nav.setFixedWidth(84 if compact else 258)
        self._nav_logo.setVisible(not compact)
        self._nav_brand_box.setVisible(not compact)
        self._nav_top_widget.setVisible(not compact)
        self._search_box.setVisible(not compact)
        self._quick.setVisible(not compact and self._quick_layout.count() > 0)
        self._nav_collapse_btn.setText("»" if compact else "«")
        self._nav_collapse_btn.setToolTip("展开导航栏" if compact else "折叠为图标导航栏")
        for header, btns in self._nav_groups:
            header.setVisible(not compact)
            for b in btns:
                b.set_compact(compact)
                if compact:
                    b.setVisible(True)
        if not compact:
            collapsed = collapse_state(get_config().get("nav_collapsed", []))
            for group, _items in NAV_GROUPS:
                hdr = self._group_header.get(group)
                for sec, btns in self._nav_groups:
                    if sec is hdr:
                        for b in btns:
                            b.setVisible(group not in collapsed)
        QTimer.singleShot(0, self, lambda: self._move_indicator(self._stack.currentIndex()))

    def _toggle_nav_compact(self) -> None:
        compact = not getattr(self, "_nav_compact", False)
        self._nav_manual_override = compact
        self._apply_nav_compact(compact)

    def resizeEvent(self, event):  # noqa: D401 - Qt override
        super().resizeEvent(event)
        if getattr(self, "_nav_manual_override", None) is None and hasattr(self, "nav"):
            self._apply_nav_compact(event.size().width() < 1180)

    def _toggle_group(self, group: str) -> None:
        """折叠 / 展开一个导航分组（持久化到配置）。

        读进来先过 `collapse_state`：上一次分组重排留下的旧组名在这次写回时**顺手丢掉**，
        于是死键不会无限堆积（渲染行为不变——那些键本来就匹配不到任何分组头）。
        """
        collapsed = collapse_state(get_config().get("nav_collapsed", []))
        if group in collapsed:
            collapsed.discard(group)
        else:
            collapsed.add(group)
        set_config("nav_collapsed", sorted(collapsed))
        header = self._group_header.get(group)
        if header is not None:
            header.setText("▸  " + group if group in collapsed else "▾  " + group)
        for sec, btns in self._nav_groups:
            if sec is header:
                for b in btns:
                    b.setVisible(group not in collapsed)
        # 若当前页按钮被折叠隐藏，同步指示器
        self._move_indicator(self._stack.currentIndex())

    def _build_pages(self) -> None:
        # 懒加载：只登记「模块路径 + 类名」，页面在首次切换时才导入并实例化，
        # 显著降低启动时的内存占用与导入开销。占位 QWidget 维持导航索引稳定。
        self._page_specs = registry.page_specs()
        self._page_widgets: list[QWidget | None] = []
        self._placeholders: list[QWidget] = []
        for _ in self._page_specs:
            ph = QWidget()
            self._stack.addWidget(ph)
            self._placeholders.append(ph)
            self._page_widgets.append(None)

    def _ensure_page(self, index: int) -> QWidget:
        """Build the real panel for ``index`` on first access (lazy load)."""
        if self._page_widgets[index] is not None:
            return self._page_widgets[index]
        module_name, class_name = self._page_specs[index]
        try:
            import importlib

            module = importlib.import_module(module_name, __package__)
            cls = getattr(module, class_name)
            real = cls()
        except Exception:  # noqa: BLE001 - keep the UI alive on a bad module
            logger.exception("failed to build page %s", class_name)
            return self._placeholders[index]
        ph = self._placeholders[index]
        self._stack.removeWidget(ph)
        ph.deleteLater()
        self._stack.insertWidget(index, real)
        self._placeholders[index] = None
        self._page_widgets[index] = real
        return real

    def _switch_page(self, index: int, animate: bool = True) -> None:
        if index == self._stack.currentIndex() and animate:
            return
        widget = self._ensure_page(index)
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.set_active(i == index)
        self._move_indicator(index, animate=animate)
        if animate:
            self._fade_in(widget)
        # 刷新收藏星标
        self._update_fav_btn()

    def _move_indicator(self, index: int, animate: bool = True) -> None:
        btn = self._nav_buttons[index]
        if not btn.isVisible():
            # 当前页所属分组被折叠：隐藏指示器
            if self._indicator_anim is not None:
                self._indicator_anim.stop()
            self._indicator.hide()
            return
        y = btn.y() + (btn.height() - self._indicator.height()) // 2
        self._indicator.show()
        target = self._indicator.pos().__class__(btn.x(), y)
        if not animate:
            if self._indicator_anim is not None:
                self._indicator_anim.stop()
            self._indicator.move(target)
            return
        if self._indicator_anim is None:
            self._indicator_anim = QPropertyAnimation(self._indicator, b"pos", self)
            self._indicator_anim.setDuration(220)
            self._indicator_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:
            self._indicator_anim.stop()
        self._indicator_anim.setEndValue(target)
        self._indicator_anim.start()

    def _fade_in(self, widget: QWidget) -> None:
        # 先停掉上一次淡入（若仍在跑），避免多动画叠加导致闪烁/泄漏。
        if self._fade_anim is not None:
            self._fade_anim.stop()
            if self._fade_widget is not None and self._fade_widget is not widget:
                self._fade_widget.setGraphicsEffect(None)
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        self._fade_widget = widget
        if self._fade_anim is None:
            self._fade_anim = QPropertyAnimation(self)
            self._fade_anim.setDuration(260)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.finished.connect(self._on_fade_finished)
        self._fade_anim.setTargetObject(effect)
        self._fade_anim.setPropertyName(b"opacity")
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def _on_fade_finished(self) -> None:
        w = self._fade_widget
        self._fade_widget = None
        if w is not None:
            w.setGraphicsEffect(None)

    # --- theme -------------------------------------------------------------

    def _install_theme_watcher(self) -> None:
        self._theme_filter = SystemThemeFilter()
        self._theme_filter.theme_changed.connect(self._on_system_theme_changed)
        QApplication.instance().installNativeEventFilter(self._theme_filter)
        # 定时切换：仅在 schedule 模式生效，ThemeScheduler 内部按时间窗判断。
        self._theme_scheduler = ThemeScheduler(self)
        self._theme_scheduler.theme_changed.connect(self._on_schedule_theme_changed)
        self._theme_scheduler.start()

    def _sync_window_chrome(self) -> None:
        from .dwm import apply_window_chrome
        from .theme import MODE_DARK, resolve

        try:
            apply_window_chrome(self, dark=(resolve() == MODE_DARK))
        except Exception as exc:  # noqa: BLE001
            logger.debug("同步主窗口 DWM 装饰失败: %s", exc)

    def _build_reboot_banner(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("RebootBanner")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(10)
        self._reboot_lbl = QLabel("已有系统级优化写入，重启后完全生效。")
        self._reboot_lbl.setWordWrap(True)
        lay.addWidget(self._reboot_lbl, 1)

        detail_btn = QPushButton("待重启清单")
        detail_btn.setObjectName("CompactBtn")
        detail_btn.clicked.connect(self._show_reboot_details)
        now_btn = QPushButton("立即重启")
        now_btn.setObjectName("CompactPrimary")
        now_btn.clicked.connect(self._reboot_now)
        hide_btn = QPushButton("稍后")
        hide_btn.setObjectName("CompactBtn")
        hide_btn.clicked.connect(self._dismiss_reboot_banner)
        lay.addWidget(detail_btn)
        lay.addWidget(now_btn)
        lay.addWidget(hide_btn)
        return bar

    def _on_reboot_queue_changed(self) -> None:
        import shiboken6

        if not shiboken6.isValid(self) or not hasattr(self, "_reboot_banner"):
            return
        from .reboot_queue import list_pending

        items = list_pending()
        cnt = len(items)
        if cnt == 0:
            self._reboot_dismissed_count = 0
            self._reboot_banner.setVisible(False)
            return
        if cnt <= self._reboot_dismissed_count:
            return
        preview = "、".join(it["label"] for it in items[:2])
        suffix = f" 等 {cnt} 项" if cnt > 2 else f"（{cnt} 项）"
        self._reboot_lbl.setText(f"⏳ 待重启生效：{preview}{suffix}已写入系统，重启电脑后完全接管。")
        self._reboot_banner.setVisible(True)

    def _dismiss_reboot_banner(self) -> None:
        from .reboot_queue import pending_count

        self._reboot_dismissed_count = pending_count()
        self._reboot_banner.setVisible(False)

    def _show_reboot_details(self) -> None:
        from .reboot_queue import list_pending
        from .ui import alert

        items = list_pending()
        if not items:
            alert(self, "待重启清单", "当前会话没有待重启的系统优化项。")
            return
        lines = [f"• {it['label']}：{it['reason']}" for it in items]
        alert(self, f"待重启生效清单（{len(items)} 项）", "\n".join(lines))

    def _reboot_now(self) -> None:
        from .reboot_queue import list_pending, trigger_system_reboot
        from .ui import alert

        items = list_pending()
        msg = (
            f"当前共有 {len(items)} 项系统级优化等待重启后完全生效。\n"
            "点击确认后将在 3 秒内重启电脑，请先保存所有文档和游戏进度。"
        )
        if not confirm(self, "确认重启电脑", msg, danger=True):
            return
        res = trigger_system_reboot(3)
        if res.get("ok"):
            self.toast("正在准备重启", res.get("msg", ""), tone="warn")
        else:
            alert(self, "重启失败", res.get("msg", "触发系统重启失败"), level="warn")

    def navigate_to(self, page_id: str, query: str = "") -> bool:
        """按页面 ID 跳转，支持旧页面 ID 别名、``tab:<key>`` 直达子页签及搜索筛选。"""
        alias = {
            "corex": ("power", "tab:corex"),
            "sched": ("power", "tab:corex"),
            "experience": ("tweaks", "tab:experience"),
            "services": ("tweaks", "tab:services"),
            "backend": ("tweaks", "tab:services"),
        }
        pid = (page_id or "").strip()
        effective_query = query
        if registry.page_index_by_id(pid) is None and pid in alias:
            pid, default_q = alias[pid]
            if not effective_query:
                effective_query = default_q
        idx = registry.page_index_by_id(pid)
        if idx is None:
            return False
        page = self._ensure_page(idx)
        self._switch_page(idx)
        if effective_query:
            if effective_query.startswith("tab:"):
                tab_key = effective_query.split(":", 1)[1]
                selector = getattr(page, "select_tab_by_key", None)
                if callable(selector):
                    selector(tab_key)
            else:
                applier = getattr(page, "apply_search_query", None)
                if callable(applier):
                    applier(effective_query)
        return True

    def toast(self, title: str, message: str = "", *, tone: str = "info",
              action_text: str = "", on_action=None) -> None:
        from .toast import show_toast

        show_toast(self, title, message, tone=tone, action_text=action_text, on_action=on_action)

    def _on_system_theme_changed(self) -> None:
        if get_mode() == MODE_SYSTEM:
            apply(QApplication.instance(), MODE_SYSTEM)
            self._sync_window_chrome()
            self._update_theme_btn()

    def _on_schedule_theme_changed(self) -> None:
        if get_mode() == MODE_SCHEDULE:
            apply(QApplication.instance(), MODE_SCHEDULE)
            self._update_theme_btn()

    # --- tray --------------------------------------------------------------

    def showEvent(self, event):  # noqa: D401 - Qt override
        super().showEvent(event)
        if getattr(self, "_nav_buttons", None):
            self._move_indicator(self._stack.currentIndex())

    def _build_tray(self) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        from ..tray.tray_manager import TrayManager

        if QSystemTrayIcon.isSystemTrayAvailable():
            self._has_tray = True
            self.tray = TrayManager(self)
            self.tray.show()
        else:
            self._has_tray = False

    def closeEvent(self, event):
        force = getattr(self, "_force_close", False)
        has_tray = getattr(self, "_has_tray", False)
        minimize = get_config().get("minimize_to_tray", True)
        # 点击 × 会真正退出（无托盘或关闭了托盘最小化）且开启了退出确认时，先询问。
        will_exit = force or (not has_tray) or (not minimize)
        if will_exit and not force and get_config().get("confirm_on_exit", False):
            if not confirm(self, "退出确认", f"确定要退出{__app_name__}吗？"):
                event.ignore()
                return
        if force or not has_tray:
            event.accept()
            return
        if minimize:
            self.hide()
            event.ignore()
        else:
            event.accept()

    def quit_from_tray(self, restore_sched: bool = False) -> None:
        self._force_close = True
        # 托盘两条退出路径的差别只有这一个旗：它决定 aboutToQuit 里那份统一回切
        # 要不要**强制**恢复进程调度，而不是听 sched_restore_on_exit。恢复仍旧只
        # 覆盖「本工具改过且仍活着」的进程，不碰已退出的。
        self._exit_restore_sched = bool(restore_sched)
        # 直接结束事件循环，避免依赖 closeEvent→quitOnLastWindowClosed 链路，
        # 确保托盘「退出程序」必定生效。
        from PySide6.QtWidgets import QApplication

        QApplication.instance().quit()
