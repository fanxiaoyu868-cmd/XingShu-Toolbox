"""Central icon loader for 烬工具箱.

Icons ship as small SVG files under ``assets/icons`` (bundled into the single
exe via PyInstaller ``datas``). They use a ``__COLOR__`` token so we can tint
them at load time. This module resolves the correct on-disk location whether
running from source or from a frozen one-file build.
"""
from __future__ import annotations

import os
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer

# Accent-tinted, theme-independent icons keep the UI visually consistent.
DEFAULT_COLOR = "#4a6cff"
_ICON_SIZE = 22
_cache: dict[tuple[str, str, int], QIcon] = {}


def icons_dir() -> str:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        return os.path.join(base, "assets", "icons")
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "assets", "icons"))


_APP_ICON_CACHE: QIcon | None = None


def app_icon() -> QIcon:
    """Return the brand/app icon (used for the window, taskbar and tray).

    Renders ``app.svg`` over a ``background.svg``-free design; falls back to an
    accent rounded-square pixmap if the asset is missing.
    """
    global _APP_ICON_CACHE
    if _APP_ICON_CACHE is not None:
        return _APP_ICON_CACHE
    path = os.path.join(icons_dir(), "app.svg")
    icon = QIcon()
    if os.path.isfile(path):
        try:
            with open(path, "rb") as fh:
                renderer = QSvgRenderer(bytearray(fh.read()))
            size = 256
            pixmap = QPixmap(size, size)
            pixmap.fill(QColor(0, 0, 0, 0))
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            icon = QIcon(pixmap)
        except Exception:  # noqa: BLE001 - 尽力而为：矢量渲染失败就退回下面的兜底徽标
            icon = QIcon()
    # 兜底：纯色圆角徽标
    if icon.isNull():
        from .theme import accent_color
        pix = QPixmap(64, 64)
        pix.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(accent_color()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
        painter.end()
        icon = QIcon(pix)
    _APP_ICON_CACHE = icon
    return icon


def load_icon(name: str, color: str = DEFAULT_COLOR, size: int = _ICON_SIZE) -> QIcon:
    key = (name, color, size)
    cached = _cache.get(key)
    if cached is not None:
        return cached

    path = os.path.join(icons_dir(), name + ".svg")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            svg = fh.read().replace("__COLOR__", color)
    except FileNotFoundError:
        return QIcon()

    renderer = QSvgRenderer(bytearray(svg.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    icon = QIcon(pixmap)
    _cache[key] = icon
    return icon
