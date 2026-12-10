"""System tray integration.

Provides a tray icon (rendered from the brand SVG) with a context menu: open
the main window, quit, or quit **and** restore the process affinities this tool
applied (the one-click version of what `sched_restore_on_exit` only does at
exit time).
"""
from __future__ import annotations

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..core.icons import app_icon
from .. import __app_name__, __version__


def _make_icon():
    """Brand icon (rendered from ``app.svg``)."""
    return app_icon()


class TrayManager(QSystemTrayIcon):
    def __init__(self, main_window):
        super().__init__(_make_icon(), main_window)
        self._main = main_window
        self.setToolTip(f"{__app_name__} v{__version__} · 超频与游戏系统优化工具箱")

        menu = QMenu()
        open_action = QAction("打开主界面", menu)
        open_action.triggered.connect(self._open)

        scene_menu = QMenu("快速切换场景", menu)
        for key, label in (
            ("esports", "极致竞技档"),
            ("unbox", "新机开箱推荐"),
            ("meeting", "创作办公档"),
            ("silent", "静音续航档"),
        ):
            act = QAction(label, scene_menu)
            act.triggered.connect(lambda _=False, k=key: self._trigger_scene(k))
            scene_menu.addAction(act)
        scene_menu.addSeparator()
        restore_scene_act = QAction("一键还原上个场景", scene_menu)
        restore_scene_act.triggered.connect(self._trigger_restore_scene)
        scene_menu.addAction(restore_scene_act)

        quit_action = QAction("退出程序", menu)
        quit_action.triggered.connect(self._quit)
        quit_restore_action = QAction("退出并恢复调度状态", menu)
        quit_restore_action.triggered.connect(self._quit_restore)
        menu.addAction(open_action)
        menu.addMenu(scene_menu)
        menu.addSeparator()
        menu.addAction(quit_action)
        menu.addAction(quit_restore_action)
        self._scene_menu = scene_menu
        # 必须持有菜单引用：QSystemTrayIcon.setContextMenu 不接管所有权，
        # 若局部变量被 GC，右键托盘将无菜单，导致「无法退出」。
        self._menu = menu
        self.setContextMenu(menu)
        self.activated.connect(self._on_activate)

    def _on_activate(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._open()

    def _open(self):
        self._main.showNormal()
        self._main.raise_()
        self._main.activateWindow()

    def _trigger_scene(self, scene_key: str) -> None:
        self._open()
        page = self._main._ensure_page(0)
        self._main._switch_page(0, animate=False)
        fn = getattr(page, "preview_and_apply_scene", None)
        if callable(fn):
            fn(scene_key)

    def _trigger_restore_scene(self) -> None:
        self._open()
        page = self._main._ensure_page(0)
        self._main._switch_page(0, animate=False)
        fn = getattr(page, "restore_scene_from_external", None)
        if callable(fn):
            fn()

    def _quit(self):
        self._main.quit_from_tray()

    def _quit_restore(self):
        self._main.quit_from_tray(restore_sched=True)
