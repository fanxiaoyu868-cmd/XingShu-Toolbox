"""Win11 原生窗口外观集成（rank=0 base 层）。

通过 ``dwmapi.DwmSetWindowAttribute`` 为顶层 Qt 窗口启用：
* ``DWMWA_USE_IMMERSIVE_DARK_MODE`` (20 / Win10 18985+ 回退 19)：同步系统深/浅色标题栏；
* ``DWMWA_WINDOW_CORNER_PREFERENCE`` (33)：Win11 原生圆角窗口；
* ``DWMWA_CAPTION_COLOR`` / ``DWMWA_BORDER_COLOR`` (35 / 34)：让原生标题栏色带与边框
  贴合 ``core.theme`` 当前暗/亮卡片调色板，消除黑白割裂条；
* ``DWMWA_SYSTEMBACKDROP_TYPE`` (38)：Win11 22H2+ 可选云母（``DWMSBT_MAINWINDOW``）材质。

无头模式（``offscreen`` / 缺 ``dwmapi`` / 非 Windows）自动静默降级为无操作。
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

from .log import get_logger

logger = get_logger()

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMWCP_ROUND = 2
DWMSBT_TABBEDWINDOW = 4

# COLORREF = 0x00BBGGRR
_DARK_CAPTION_COLORREF = 0x00201A18   # #181a20 (与 #SideNav 一致)
_LIGHT_CAPTION_COLORREF = 0x00FAF5F3  # #f3f5fa (与浅色窗体背景一致)
_DARK_BORDER_COLORREF = 0x003E2B24    # #242b3e
_LIGHT_BORDER_COLORREF = 0x00EBDECD   # #cddeeb


def _is_headless() -> bool:
    return (
        sys.platform != "win32"
        or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
    )


def _get_dwm_set_attr():
    if _is_headless():
        return None
    try:
        dwmapi = ctypes.windll.dwmapi
        fn = dwmapi.DwmSetWindowAttribute
        fn.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        fn.restype = ctypes.c_long
        return fn
    except Exception as exc:
        logger.debug("加载 dwmapi 失败（跳过原生窗口装饰）: %s", exc)
        return None


def _set_dword(fn, hwnd: int, attr: int, val: int) -> bool:
    try:
        cval = wintypes.DWORD(int(val))
        hr = int(fn(wintypes.HWND(hwnd), wintypes.DWORD(attr), ctypes.byref(cval), ctypes.sizeof(cval)))
        return hr >= 0
    except Exception as exc:
        logger.debug("DwmSetWindowAttribute(%s) 失败: %s", attr, exc)
        return False


def apply_window_chrome(widget, *, dark: bool = True, backdrop: bool = False) -> bool:
    """将 Win11 原生深/浅标题栏、圆角与边框色应用到顶层窗口。

    返回 ``True`` 表示至少成功设置暗黑模式或圆角属性；无头/旧系统安全返回 ``False``。
    """
    if widget is None or _is_headless():
        return False
    try:
        if not hasattr(widget, "isWindow") or not widget.isWindow():
            return False
        hwnd = int(widget.winId())
        if hwnd <= 0:
            return False
    except Exception as exc:
        logger.debug("获取窗口句柄失败，跳过 DWM 装饰: %s", exc)
        return False

    fn = _get_dwm_set_attr()
    if fn is None:
        return False

    dark_val = 1 if dark else 0
    applied = _set_dword(fn, hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, dark_val)
    if not applied:
        applied = _set_dword(fn, hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, dark_val)

    _set_dword(fn, hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    _set_dword(
        fn,
        hwnd,
        DWMWA_CAPTION_COLOR,
        _DARK_CAPTION_COLORREF if dark else _LIGHT_CAPTION_COLORREF,
    )
    _set_dword(
        fn,
        hwnd,
        DWMWA_BORDER_COLOR,
        _DARK_BORDER_COLORREF if dark else _LIGHT_BORDER_COLORREF,
    )
    if backdrop:
        _set_dword(fn, hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_TABBEDWINDOW)
    return bool(applied)


def apply_app_chrome(app, *, dark: bool = True, backdrop: bool = False) -> int:
    """遍历应用现有顶层窗口并同步 DWM 外观，返回成功窗口数。"""
    if app is None or _is_headless() or not hasattr(app, "topLevelWidgets"):
        return 0
    count = 0
    try:
        windows = list(app.topLevelWidgets())
    except Exception as exc:
        logger.debug("读取 topLevelWidgets 失败: %s", exc)
        return 0
    for win in windows:
        try:
            if getattr(win, "isVisible", lambda: False)():
                if apply_window_chrome(win, dark=dark, backdrop=backdrop):
                    count += 1
        except Exception as exc:
            logger.debug("同步窗口 DWM 装饰失败: %s", exc)
    return count
