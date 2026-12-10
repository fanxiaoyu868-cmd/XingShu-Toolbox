"""Theme handling (Fluent-style dark / light / system + custom accent + schedule).

Exposes a small API to:

* read the Windows app theme (``AppsUseLightTheme``) for *follow system*;
* persist the user's chosen mode (``system`` / ``dark`` / ``light`` /
  ``schedule``) to a JSON config under ``%APPDATA%/JinToolbox``;
* install a :class:`SystemThemeFilter` so that, while in *system* mode, the
  UI re-skins automatically when the OS theme flips;
* customise the **accent colour** (``set_accent``) — the single hue driving
  highlights, gradients, selection and sliders — persisted to config and
  injected into the stylesheet at apply time;
* schedule automatic light/dark switching by time-of-day (``schedule`` mode)
  via a lightweight :class:`ThemeScheduler` driven by one
  :class:`~PySide6.QtCore.QTimer`.

Both palettes are kept complete (every selector present in both stylesheets)
so the light theme is actually usable, not a half-styled afterthought.
"""
from __future__ import annotations

import colorsys
import ctypes
import re
from ctypes.wintypes import DWORD, HWND, LONG, LPARAM, UINT, WPARAM

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal
from PySide6.QtGui import QColor

from .config import get_config, set_config
from .log import get_logger
from .registry import HKEY_CURRENT_USER, read_value

logger = get_logger()

MODE_SYSTEM = "system"
MODE_DARK = "dark"
MODE_LIGHT = "light"
MODE_SCHEDULE = "schedule"

#: 默认强调色（跨主题保持辨识度）。
DEFAULT_ACCENT = "#4a6cff"

#: 定时切换缺省时间：18:00 切深色、06:00 切浅色。
DEFAULT_DARK_AT = "18:00"
DEFAULT_LIGHT_AT = "06:00"

#: 样式表中引用默认强调色的字面量；`apply()` 时统一替换为当前强调色。
_ACCENT_PLACEHOLDER = "#4a6cff"

#: 次级色**槽位** → 派生方式（第 2 个字段是变换参数）。ISS-162 的收口就在这里：
#: 以前 `_build_qss` 只替换上面那一个占位符加一个渐变端点，于是自定义主色之后
#: hover 边框、滑块 handle、列表选中、激活的导航项仍然是默认蓝 —— 界面一半跟着走、
#: 一半不跟，比"从来没做过"更容易被当成已完成。
#: 现在样式表里这些字面量**只是槽位**，渲染出来的颜色一律由主色派生。
#: 为什么留着字面量当槽位而不是换成 `@TOKEN@`：样式表在没跑 `apply()` 的时候也得能读
#: （人眼比色、Designer、单测里直接引用模板原文），槽位值就是"默认主色下的那个颜色"。
#: 参数旁的注释写**语义**不写差值：默认主色下"派生值 vs 原手写值"的差（Δ = RGB 三通道绝对差之和）
#: 由 `tests/test_no_dead_constant_branches.py` 逐条复核并打印成表 —— 差值会随变换参数改动而变，
#: 抄在这里就成了第二个真相（ISS-150 那一族）。
_SLOT_SPECS: dict[str, tuple[str, float]] = {
    "#5b78ff": ("lighter", 0.0),      # hover 边框 / 滑块 handle / CPU 瓦片顶边
    "#5a7bff": ("lighter", 0.0),      # 主按钮 hover 填充（与 hover 并成同一档）
    "#5a6bff": ("lighter", 0.0),      # 渐变次端点：三档并成一档，"按亮度派生"与"手工配的那对
    #                                  # 颜色"之间不再有漂移来源
    "#333c5c": ("mix_dark", 0.74),    # 暗色列表选中底
    "#2f3960": ("mix_dark", 0.74),    # 暗色标签选中底（与上并档）
    "#272e4d": ("mix_dark", 0.82),    # 暗色搜索框聚焦底
    "#2a4a7a": ("mix_dark", 0.62),    # 暗色核心按钮选中底
    "#e3e9ff": ("mix_light", 0.84),   # 浅色选中底
    "#e0e6ff": ("mix_light", 0.84),   # 浅色下拉选中
    "#dfe6ff": ("mix_light", 0.84),   # 浅色标签选中
    "#d7e6fb": ("mix_light", 0.78),   # 浅色核心按钮选中底
    "#2f3f9e": ("ink", 0.62),         # 浅色选中项文字
    "#1a4d8a": ("ink", 0.62),         # 浅色核心按钮文字（**并档是这批漂移最大的一处**：
                                      # 它原来是个偏青的独立蓝，现在跟主色走）
}
#: 暗色侧的"底"取卡片色：选中底是从主色**往卡片底方向压**出来的，不是往黑里压 ——
#: 往黑里压会得到一块脏斑，往卡片底压才仍然是"同一层被点亮"。
_DARK_BASE_RGB = (31, 33, 39)         # == #Card 的 #1f2127
_LIGHT_BASE_RGB = (255, 255, 255)

#: 合法颜色格式：``#RGB`` 或 ``#RRGGBB``（大小写不敏感）。
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")
#: 合法时间格式：``HH:MM``。
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


_VALID_MODES = (MODE_SYSTEM, MODE_DARK, MODE_LIGHT, MODE_SCHEDULE)


def get_mode() -> str:
    """Return the persisted theme mode, defaulting to *system*."""
    mode = get_config().get("theme_mode", MODE_SYSTEM)
    if mode not in _VALID_MODES:
        return MODE_SYSTEM
    return mode


def set_mode(mode: str) -> None:
    """Persist the chosen theme mode.

    Unknown values are coerced to ``system`` rather than written verbatim, so a
    hand-edited / stale config cannot wedge the app into an invalid state.
    """
    set_config("theme_mode", mode if mode in _VALID_MODES else MODE_SYSTEM)


def system_theme() -> str:
    """Return ``'light'`` or ``'dark'`` based on the Windows app theme."""
    try:
        val = read_value(
            HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            "AppsUseLightTheme",
            1,
        )
        return MODE_LIGHT if val == 1 else MODE_DARK
    except Exception:
        return MODE_DARK


# --- accent colour ---------------------------------------------------------


def get_accent() -> str:
    """Return the persisted accent colour, defaulting to ``DEFAULT_ACCENT``.

    Invalid stored values are discarded in favour of the default, so a broken
    config never yields an unparsable stylesheet.
    """
    accent = get_config().get("accent", DEFAULT_ACCENT)
    return accent if _is_valid_color(accent) else DEFAULT_ACCENT


def set_accent(accent: str) -> bool:
    """Persist the accent colour. Returns ``True`` only if the value is valid.

    ``accent`` must be ``#RGB`` or ``#RRGGBB``. On an invalid value nothing is
    written and ``False`` is returned so the caller can surface an error.
    """
    accent = (accent or "").strip()
    if not _is_valid_color(accent):
        return False
    set_config("accent", accent.lower())
    return True


def _is_valid_color(value) -> bool:
    return isinstance(value, str) and bool(_COLOR_RE.match(value))


def accent_color() -> QColor:
    """Return the current accent as a :class:`QColor`."""
    return QColor(get_accent())


def _rgb_of(value: str) -> tuple[int, int, int]:
    c = QColor(value)
    if not c.isValid():
        raise ValueError(f"不是合法颜色：{value!r}")
    return c.red(), c.green(), c.blue()


def _hex_of(triple) -> str:
    return QColor(*(max(0, min(255, int(round(v)))) for v in triple)).name()


def _lighter(accent: str) -> str:
    """主色的"亮一档"：在 HSV 里升明度、降饱和，**不是逐通道加常数**。

    原来那句 `QColor(r + 16, g + 16, b + 16)` 的问题是任何一通道接近 255 时被钳住，
    于是色相被推走（蓝色主色看不出问题，青色/品红主色会立刻得到"不属于这一家"的端点），
    而且它连默认主色都派生出第三个值（`#5a7cff`），与样式表手写的 `#5a6bff` / `#5a7bff`
    三个互不相等 —— 就是 ISS-162 钉过的"连默认色下都在漂"。
    HSV 这档对白色天然幂等（饱和度为 0、明度顶格 ⇒ 升无可升），不用再写特判。
    """
    r, g, b = _rgb_of(accent)
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return _hex_of(x * 255 for x in colorsys.hsv_to_rgb(h, max(0.0, s - 0.06),
                                                        min(1.0, v + 0.02)))


def _derive(token: str, accent: str) -> str:
    """按槽位定义从 ``accent`` 派生一个颜色。非法主色退回默认值，不抛。"""
    kind, arg = _SLOT_SPECS[token.lower()]
    if not _is_valid_color(accent):
        accent = DEFAULT_ACCENT
    if kind == "lighter":
        return _lighter(accent)
    if kind == "ink":
        return _hex_of(c * arg for c in _rgb_of(accent))
    base = _DARK_BASE_RGB if kind == "mix_dark" else _LIGHT_BASE_RGB
    return _hex_of(a + (bs - a) * arg
                   for a, bs in zip(_rgb_of(accent), base))


#: 槽位扫描表：主色占位符 + 全部次级色字面量，**单遍**替换用。
_SLOT_RE = re.compile(
    "|".join(re.escape(t) for t in (_ACCENT_PLACEHOLDER, *_SLOT_SPECS)), re.IGNORECASE)


def _build_qss(template: str, accent: str) -> str:
    """把主色与**全部**次级色槽位一次替换到位。

    为什么走一遍正则而不是连着 `str.replace`：某个槽位派生出来的值，可能正好是
    另一个槽位的字面量 —— 用户把主色选成 `#5b78ff`（hover 槽在默认主色下的值）就会撞上。
    链式替换会把刚写进去的颜色**再换一次**，表现为"个别控件颜色莫名不对"，
    而且只在特定主色下出现，默认色下完全看不出来。单遍扫描从根上排除这条。
    """
    color = accent if _is_valid_color(accent) else DEFAULT_ACCENT
    color = QColor(color).name()

    def _rep(match: re.Match) -> str:
        token = match.group(0).lower()
        return color if token == _ACCENT_PLACEHOLDER else _derive(token, color)

    return _SLOT_RE.sub(_rep, template)


def resolve(mode: str | None = None, *, now=None) -> str:
    """Map a mode to a concrete ``'dark'`` / ``'light'``.

    ``system`` follows the OS theme; ``schedule`` picks based on the configured
    time window (see :func:`scheduled_theme`); ``dark`` / ``light`` are
    returned verbatim. ``now`` (a :class:`datetime.time`) is an injectable,
    keyword-only override for testability; defaults to the current local time.
    """
    mode = mode or get_mode()
    if mode == MODE_SYSTEM:
        return system_theme()
    if mode == MODE_SCHEDULE:
        return scheduled_theme(now)
    return mode


# --- time-of-day scheduling ------------------------------------------------


def _parse_time(text: str) -> tuple[int, int] | None:
    m = _TIME_RE.match((text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def get_schedule() -> tuple[str, str]:
    """Return ``(dark_at, light_at)`` from config, defaulting to 18:00 / 06:00.

    Malformed values fall back to the defaults so the scheduler always has a
    well-formed window.
    """
    dark = get_config().get("schedule_dark_at", DEFAULT_DARK_AT)
    light = get_config().get("schedule_light_at", DEFAULT_LIGHT_AT)
    if _parse_time(dark) is None:
        dark = DEFAULT_DARK_AT
    if _parse_time(light) is None:
        light = DEFAULT_LIGHT_AT
    return dark, light


def set_schedule(dark_at: str, light_at: str) -> bool:
    """Persist the schedule window. Returns ``False`` if either time is invalid.

    Nothing is written on failure, leaving the previous (valid) window intact.
    """
    if _parse_time(dark_at) is None or _parse_time(light_at) is None:
        return False
    set_config("schedule_dark_at", dark_at.strip())
    set_config("schedule_light_at", light_at.strip())
    return True


def _in_dark_window(now) -> bool:
    """Whether ``now`` falls inside the dark window [dark_at, light_at).

    The dark window may wrap midnight (e.g. 18:00 → 06:00). A wrap is detected
    when ``dark_at >= light_at``.
    """
    dark_at, light_at = get_schedule()
    d = _parse_time(dark_at)
    l = _parse_time(light_at)
    if d is None or l is None:  # unreachable given get_schedule() guarantees
        return False
    cur = now.hour * 60 + now.minute
    dmin = d[0] * 60 + d[1]
    lmin = l[0] * 60 + l[1]
    if dmin >= lmin:  # wraps midnight: dark from dark_at, through midnight, to light_at
        return cur >= dmin or cur < lmin
    return lmin > cur >= dmin


def scheduled_theme(now=None) -> str:
    """Return the theme dictated by the schedule for ``now`` (default: now)."""
    import datetime

    now = now or datetime.datetime.now().time()
    return MODE_DARK if _in_dark_window(now) else MODE_LIGHT


_DARK_QSS = """
QWidget {
    background-color: #0b0f19;
    color: #eef2fa;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#SideNav {
    background-color: #111726;
    border: none;
    border-right: 2px solid #283452;
}
QFrame#NavBrandCard {
    background-color: #172034;
    border: 1.5px solid #2f3e63;
    border-radius: 13px;
}
QFrame#Content { background-color: #0b0f19; }
QFrame#PageHeader {
    background-color: #151c2d;
    border: 1.5px solid #2b3756;
    border-radius: 14px;
}
QFrame#SectionCard {
    background-color: #151c2c;
    border: 1.5px solid #2a3654;
    border-radius: 14px;
}
QFrame#SectionCard:hover { border-color: #3a4a73; }
QFrame#VerifyDrawer {
    background-color: #101522;
    border: 1.5px solid #28334e;
    border-radius: 10px;
}
QLabel#Title { font-size: 19px; font-weight: 700; color: #ffffff; letter-spacing: 0.4px; background: transparent; }
QLabel#SubTitle { color: #949eb8; font-size: 12.5px; margin-top: 2px; background: transparent; }
QPushButton {
    background-color: #1b2336; border: 1.5px solid #2f3c5d; border-radius: 10px;
    padding: 6px 14px; font-weight: 500; color: #eef2fb;
}
QPushButton:hover { background-color: #242f48; border-color: #5b78ff; }
QPushButton:pressed { background-color: #161d2e; }
QPushButton:disabled { color: #5b637a; background-color: #141926; border-color: #22293d; }
QPushButton#CompactBtn {
    background-color: #1b2336; border: 1.5px solid #2f3c5d; border-radius: 9px;
    padding: 5px 11px; font-size: 12px; font-weight: 500;
}
QPushButton#CompactBtn:hover { background-color: #242f48; border-color: #5b78ff; }
QPushButton#Primary {
    background-color: #4a6cff; border: 1.5px solid #5b78ff; color: #ffffff; font-weight: 600;
}
QPushButton#Primary:hover { background-color: #5a7bff; border-color: #5a7bff; }
QPushButton#CompactPrimary {
    background-color: #4a6cff; border: 1.5px solid #5b78ff; color: #ffffff; font-weight: 600;
    border-radius: 9px; padding: 5px 12px; font-size: 12px;
}
QPushButton#CompactPrimary:hover { background-color: #5a7bff; border-color: #5a7bff; }
QPushButton#NavBtn {
    background-color: transparent; border: 1.5px solid transparent; text-align: left; padding: 8px 13px;
    border-radius: 10px; font-size: 13.5px; color: #bec6dc;
}
QPushButton#NavBtn[compact="true"] { text-align: center; padding: 8px 0px; }
QPushButton#NavBtn:hover { background-color: #1a2237; border-color: #36476f; color: #ffffff; }
QPushButton#NavBtn[active="true"] {
    background-color: #272e4d;
    border: 1.5px solid #4a6cff;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#QuickNav {
    background-color: #151c2d; border: 1.5px solid #2a3654; text-align: left;
    padding: 6px 11px; border-radius: 10px; font-size: 12px; color: #ccd3e6;
}
QPushButton#QuickNav:hover { background-color: #1e2840; border-color: #5b78ff; }
QPushButton#ThemeBtn { background-color: #182033; border: 1.5px solid #2f3c5d; border-radius: 10px; padding: 6px 11px; }
QPushButton#ThemeBtn:hover { background-color: #222c46; border-color: #5b78ff; }
QListWidget, QTreeWidget, QTableWidget, QTextEdit, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox {
    background-color: #101624; border: 1.5px solid #2b3654; border-radius: 10px;
    padding: 6px 10px; selection-background-color: #4a6cff; color: #eef2fa;
}
QComboBox#NavSearch {
    background-color: #161d2f; border: 1.5px solid #2f3d60; border-radius: 11px;
    padding: 6px 10px; color: #eef2fa;
}
QComboBox#NavSearch:focus, QComboBox#NavSearch:hover { border-color: #4a6cff; }
QListWidget::item { padding: 8px 11px; border-radius: 6px; }
QListWidget::item:hover { background-color: #212636; }
QListWidget::item:selected { background-color: #333c5c; color: #ffffff; }
QComboBox QAbstractItemView { background-color: #1a1e2a; border: 1px solid #2e3548; border-radius: 8px; selection-background-color: #4a6cff; }
QSlider::groove:horizontal { height: 6px; background: #2c3244; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; height: 16px; background: #5b78ff; border-radius: 8px; margin: -5px 0; }
QGroupBox {
    border: 1px solid #242b3e; border-radius: 12px; margin-top: 12px;
    padding: 14px 16px 14px 16px;
    background-color: #171b26;
}
QGroupBox::title { subcontrol-origin: margin; left: 14px; color: #ffffff; font-weight: 700; font-size: 14.5px; padding: 0 6px; letter-spacing: 0.4px; }
QGroupBox::title:disabled { color: #6b6f7c; }
QGroupBox#SubGroup { background-color: transparent; border: none; }
QGroupBox#SubGroup::title { font-size: 13px; font-weight: 600; color: #8b91a0; }
/* ---- 语义化样式：胶囊状态 / 危险按钮 / 警告框 / 风险徽标 / 调度核按钮 ---- */
QLabel#StatusPill {
    border-radius: 10px; padding: 2px 9px; font-size: 11.5px; font-weight: 600;
    color: #9da6be; background-color: #1f2433; border: 1px solid #2d354a;
}
QLabel#StatusPill[tone="ok"] { color: #6ef0ad; background-color: #132a21; border: 1px solid #235841; }
QLabel#StatusPill[tone="warn"] { color: #ffd479; background-color: #2c2414; border: 1px solid #634d22; }
QLabel#StatusPill[tone="danger"] { color: #ff8585; background-color: #32181c; border: 1px solid #6b2931; }
QLabel#StatusPill[tone="accent"] { color: #cfd8ff; background-color: #272e4d; border: 1px solid #4a6cff; }
QLabel#StatusPill[tone="neutral"] { color: #9da6be; background-color: #1f2433; border: 1px solid #2d354a; }
QPushButton#AdminPill { border-radius: 10px; padding: 6px 11px; font-size: 12px; font-weight: 600; }
QPushButton#AdminPill[admin="true"] { color: #7CFFB2; background-color: #142c24; border: 1.5px solid #2c6d4f; }
QPushButton#AdminPill[admin="false"] { color: #ffcf6b; background-color: #2e2817; border: 1.5px solid #5c4d2f; }
QPushButton#DangerBtn {
    background-color: #e5484d; border: 1px solid #e5484d; color: #ffffff; font-weight: 600;
}
QPushButton#DangerBtn:hover { background-color: #f0545a; border-color: #f0545a; }
QPushButton#DangerBtn:pressed { background-color: #c93a3f; }
QLabel#WarnLabel { color:#ffcf6b; background:#2b2718; border:1px solid #4a3f2a; border-radius:8px; padding:9px 12px; }
QLabel#WarnLabelHigh { color:#ff6b6b; background:#3b1e1e; border:1px solid #5a2a2a; border-radius:8px; padding:9px 12px; }
QLabel#RiskLow { color:#7CFFB2; background:#152820; border:1px solid #265942; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#RiskMed { color:#ffcf6b; background:#2b2416; border:1px solid #5c4b23; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#RiskHigh { color:#ff6b6b; background:#361b1e; border:1px solid #68282f; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipAmd { color:#ffb86b; background:#3b2a1a; border:1px solid #6a4a2a; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipIntel { color:#7cc4ff; background:#1a2b3b; border:1px solid #2a4a6a; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipDefault { color:#9aa5b1; background:#232830; border:1px solid #3a4450; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QPushButton#CoreBtn {
    color:#7cc4ff; border:1px solid #2a5a8a; background:#12233a; border-radius:6px;
}
QPushButton#CoreBtn:checked { background:#2a4a7a; color:#fff; border-color:#4a6cff; }
QPushButton#CoreBtn:hover { border-color:#4a6cff; }
QPushButton#CoreBtnE {
    color:#ffb86b; border:1px solid #6a4a1a; background:#2b2012; border-radius:6px;
}
QPushButton#CoreBtnE:checked { background:#4a3a1a; color:#fff; border-color:#ffb86b; }
QPushButton#CoreBtnE:hover { border-color:#ffb86b; }
QTabWidget::pane { border: none; border-top: 1px solid #22293c; top: 0px; background-color: transparent; }
QTabBar::tab {
    background: transparent; padding: 8px 16px 9px 16px; margin-right: 4px; margin-bottom: 0px;
    border: none; border-bottom: 2px solid transparent; border-radius: 6px 6px 0 0; color: #8e96ac; font-weight: 500;
}
QTabBar::tab:hover { background-color: #1c2232; color: #eef1f8; }
QTabBar::tab:selected {
    background-color: #2f3960; color: #ffffff; font-weight: 600; border-bottom: 2px solid #4a6cff;
}
QProgressBar { background: #1c202d; border-radius: 6px; text-align: center; color: #ffffff; }
QProgressBar::chunk { background-color: #4a6cff; border-radius: 6px; }
#Card { background-color: #151c2c; border: 1.5px solid #2b3859; border-radius: 14px; padding: 16px; }
#Card:hover { border-color: #4a6cff; }
#TweakRowCard { background-color: #151c2c; border: 1.5px solid #293552; border-radius: 12px; }
#TweakRowCard:hover { border-color: #5b78ff; background-color: #1a2236; }
#TweakRowCard[applied="true"] { border: 1.5px solid #2f3e66; border-left: 4px solid #4a6cff; background-color: #172036; }
#SubToolbar { background-color: #141b2b; border: 1.5px solid #2a3654; border-radius: 12px; }
QLabel#CategoryDivider { color: #a4b0cc; font-size: 12px; font-weight: 700; padding: 8px 2px 4px 2px; border-bottom: 1.5px solid #293552; background: transparent; }
#ToolCard { background-color: #151c2c; border: 1.5px solid #293552; border-radius: 13px; padding: 4px; }
#ToolCard:hover { border-color: #4a6cff; background-color: #1b2338; }
#EmptyState { background-color: #111726; border: 1.5px dashed #324066; border-radius: 13px; }
QLabel#EmptyIconBadge {
    background-color: #1b243b; color: #9ab0ff; border: 1.5px solid #354778;
    border-radius: 17px; font-size: 14px; font-weight: 700;
}
#RebootBanner {
    background-color: #292214; border: 1.5px solid #755b26; border-radius: 11px;
}
#OnboardingBanner {
    background-color: #161f35; border: 1.5px solid #3c5694; border-radius: 14px;
}
#WizardCard {
    background-color: #151c2c; border: 1.5px solid #2b3859; border-radius: 13px;
}
#WizardCard:hover { border-color: #4a6cff; background-color: #1a2338; }
QPushButton#ChipTag {
    background-color: #192136; border: 1.5px solid #2f3c5d; border-radius: 15px;
    padding: 4px 12px; font-size: 12px; color: #b8c2da;
}
QPushButton#ChipTag:hover { border-color: #4a6cff; color: #ffffff; }
QPushButton#ChipTag[active="true"] {
    background-color: #272e4d; border: 1.5px solid #4a6cff; color: #eef2fa; font-weight: 600;
}
#ToolBadge { background-color: #4a6cff; color:#fff; border-radius:8px; padding:4px 10px; font-weight:600; font-size:12.5px; }
#CardTitle { font-size:14.5px; font-weight:700; color:#ffffff; background: transparent; }
#CardTitleCompact { font-size:13.5px; font-weight:700; color:#ffffff; background: transparent; }
QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 17px; height: 17px; border: 1px solid #4a5166; border-radius: 5px; background: transparent; }
QCheckBox::indicator:hover { border-color: #5b78ff; }
QCheckBox::indicator:checked { background-color: #4a6cff; border-color: #4a6cff; }
QLineEdit#NavSearch { background-color:#1a1f2d; border:1px solid #2b3246; border-radius:9px; padding:7px 11px; }
QLabel#NavSection { color:#7f869c; font-size:11px; font-weight:700; padding:8px 12px 1px; letter-spacing:1.4px; background: transparent; }
QPushButton#NavGroup { background:transparent; border:none; text-align:left; color:#7f869c; font-size:11px; font-weight:700; padding:8px 12px 1px; letter-spacing:1.4px; }
QPushButton#NavGroup:hover { color:#c8cedf; }
#Indicator { background:#4a6cff; border-radius:2px; }
QLabel#PageTitle { font-size:21px; font-weight:700; color:#ffffff; background: transparent; }
QLabel#PageSub { color:#8e96ac; font-size:12.5px; margin-top:2px; background: transparent; }
QLabel#ToolDesc { color:#8e96ac; font-size:12px; background: transparent; }
QLabel#ToolName { font-size:13.5px; font-weight:600; color:#eef1f8; background: transparent; }
#Mono { font-family:"Consolas","Cascadia Code",monospace; font-size:12.5px; background: transparent; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 6px; }
QScrollBar::handle:vertical { background: #343b4e; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #4a6cff; }
QScrollBar:horizontal { background: transparent; height: 6px; }
QScrollBar::handle:horizontal { background: #343b4e; border-radius: 3px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QToolTip { background-color: #182035; color: #eef2fa; border: 1.5px solid #4a6cff; border-radius: 8px; padding: 7px 10px; }
#MonitorTile { background-color: #151c2c; border: 1.5px solid #2a3654; border-radius: 14px; }
#MonitorTile:hover { border-color: #4a6cff; }
#MonitorTile[accent="cpu"] { border-top: 3px solid #5b78ff; }
#MonitorTile[accent="mem"] { border-top: 3px solid #3dd68c; }
#MonitorTile[accent="gpu"] { border-top: 3px solid #b06bff; }
#MonitorTile[accent="disk"] { border-top: 3px solid #ffb454; }
#MonitorTile[accent="net"] { border-top: 3px solid #35c4e8; }
#MonitorTile QLabel#Title { font-size: 24px; font-weight: 700; }
#InfoCardBadge { font-size: 18px; background: transparent; }
#InfoCardValue { font-size: 15.5px; font-weight: 600; color: #ffffff; background: transparent; }
#MonitorValue { font-size: 20px; font-weight: 700; color: #ffffff; background: transparent; }
#RiskNotice { background-color: #2b241a; border: 1.5px solid #8c6633; border-radius: 12px; }
#RiskNotice QLabel#Title { color: #ffb454; font-weight: 700; }
QHeaderView::section {
    background-color: #1a2235; color: #a3acc4; border: none;
    border-bottom: 1.5px solid #2d3a5a; padding: 8px 10px; font-weight: 600;
}
QTableWidget, QListWidget { gridline-color: #25304a; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #4a6cff; }
#ToastCard { background-color: #192136; border: 1.5px solid #354366; border-radius: 13px; }
#ToastCard[tone="ok"] { border-left: 4px solid #3dd68c; }
#ToastCard[tone="warn"] { border-left: 4px solid #ffb454; }
#ToastCard[tone="error"] { border-left: 4px solid #ff6b7a; }
#ToastCard[tone="info"] { border-left: 4px solid #4a6cff; }
#ToastBadge { border-radius: 11px; font-weight: 700; font-size: 12px; color: #ffffff; background: #4a6cff; }
#ToastBadge[tone="ok"] { background: #269d66; }
#ToastBadge[tone="warn"] { background: #c27d20; }
#ToastBadge[tone="error"] { background: #c93b4b; }
#ToastTitle { font-size: 13px; font-weight: 700; color: #ffffff; background: transparent; }
#ToastBody { font-size: 12px; color: #b5bdd3; background: transparent; }
QPushButton#ToastActionBtn { background: #272e4d; color: #d8e1ff; border: 1.5px solid #4a6cff; border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; }
QPushButton#ToastActionBtn:hover { background: #4a6cff; color: #ffffff; }
QPushButton#ToastCloseBtn { background: transparent; color: #8e96ac; border: none; border-radius: 6px; padding: 0; font-size: 12px; }
QPushButton#ToastCloseBtn:hover { background: #2a3145; color: #ffffff; }
#BentoCard { background-color: #151c2c; border: 1.5px solid #2b3859; border-radius: 14px; }
#BentoCard:hover { border-color: #4a6cff; }
#SceneCard { background-color: #141b2b; border: 1.5px solid #2b3756; border-radius: 13px; }
#SceneCard:hover { border-color: #5b78ff; background-color: #1a2338; }
#SceneCard[active="true"] { background-color: #1e2947; border: 2px solid #4a6cff; }
#HealthScoreCard { background-color: #141b2b; border: 1.5px solid #2b3756; border-radius: 14px; }
"""

_LIGHT_QSS = """
QWidget {
    background-color: #f2f5fc;
    color: #1c2130;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#SideNav { background-color: #e9eef8; border: none; border-right: 2px solid #cbd4ea; }
QFrame#NavBrandCard { background-color: #ffffff; border: 1.5px solid #cad4ea; border-radius: 13px; }
QFrame#Content { background-color: #f2f5fc; }
QFrame#PageHeader {
    background-color: #ffffff;
    border: 1.5px solid #d0d9ec;
    border-radius: 14px;
}
QFrame#SectionCard {
    background-color: #ffffff;
    border: 1.5px solid #d0d9ec;
    border-radius: 14px;
}
QFrame#SectionCard:hover { border-color: #aebce0; }
QFrame#VerifyDrawer {
    background-color: #f7f9fe;
    border: 1.5px solid #d5ddf0;
    border-radius: 10px;
}
QLabel#Title { font-size: 19px; font-weight: 700; color: #1c2130; letter-spacing: 0.3px; background: transparent; }
QLabel#SubTitle { color: #5f687e; font-size: 12.5px; margin-top: 2px; background: transparent; }
QPushButton {
    background-color: #ffffff; border: 1.5px solid #ccd5e8; border-radius: 10px;
    padding: 6px 14px; font-weight: 500; color: #242938;
}
QPushButton:hover { background-color: #eef3fc; border-color: #5b78ff; }
QPushButton:pressed { background-color: #e2e8f6; }
QPushButton:disabled { color: #aeb4c4; background-color: #f4f6fb; }
QPushButton#CompactBtn {
    background-color: #ffffff; border: 1.5px solid #ccd5e8; border-radius: 9px;
    padding: 5px 11px; font-size: 12px; font-weight: 500; color: #242938;
}
QPushButton#CompactBtn:hover { background-color: #eef3fc; border-color: #5b78ff; }
QPushButton#Primary {
    background-color: #4a6cff; border: 1.5px solid #4a6cff; color: #ffffff; font-weight: 600;
}
QPushButton#Primary:hover { background-color: #5a7bff; border-color: #5a7bff; }
QPushButton#CompactPrimary {
    background-color: #4a6cff; border: 1.5px solid #4a6cff; color: #ffffff; font-weight: 600;
    border-radius: 9px; padding: 5px 12px; font-size: 12px;
}
QPushButton#CompactPrimary:hover { background-color: #5a7bff; border-color: #5a7bff; }
QPushButton#NavBtn { background-color: transparent; border: 1.5px solid transparent; text-align: left; padding: 8px 13px; border-radius: 10px; font-size: 13.5px; color:#384054; }
QPushButton#NavBtn:hover { background-color: #dce4f4; border-color: #bcc8e6; }
QPushButton#NavBtn[active="true"] {
    background-color: #e3e9ff;
    border: 1.5px solid #4a6cff;
    color: #2f3f9e; font-weight:600;
}
QPushButton#QuickNav {
    background-color: #ffffff; border: 1.5px solid #cfd8eb; text-align: left;
    padding: 6px 11px; border-radius: 10px; font-size: 12px; color: #384054;
}
QPushButton#QuickNav:hover { background-color: #eef3fc; border-color: #5b78ff; }
QPushButton#ThemeBtn { background-color: #ffffff; border: 1.5px solid #ccd5e8; border-radius: 10px; padding: 6px 11px; }
QPushButton#ThemeBtn:hover { background-color: #eef3fc; border-color: #5b78ff; }
QListWidget, QTreeWidget, QTableWidget, QTextEdit, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox {
    background-color: #ffffff; border: 1.5px solid #cfd8eb; border-radius: 10px;
    padding: 6px 10px; selection-background-color: #4a6cff; color: #1c2130;
}
QComboBox#NavSearch {
    background-color: #ffffff; border: 1.5px solid #cad4ea; border-radius: 11px;
    padding: 6px 10px; color: #1c2130;
}
QComboBox#NavSearch:focus, QComboBox#NavSearch:hover { border-color: #4a6cff; }
QListWidget::item { padding: 8px 11px; border-radius: 6px; }
QListWidget::item:hover { background-color: #eceff7; }
QListWidget::item:selected { background-color: #e0e6ff; color: #2f3f9e; font-weight:500; }
QComboBox QAbstractItemView { background-color: #ffffff; border: 1px solid #dce0ec; border-radius: 8px; selection-background-color: #e0e6ff; }
QSlider::groove:horizontal { height: 6px; background: #dce0ec; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; height: 16px; background: #5b78ff; border-radius: 8px; margin: -5px 0; }
QGroupBox { border: 1px solid #e1e5f0; border-radius: 12px; margin-top: 12px; padding: 14px 16px 14px 16px; background-color: #ffffff; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; color: #1e222e; font-weight: 700; font-size: 14.5px; padding: 0 6px; letter-spacing: 0.4px; }
QGroupBox::title:disabled { color: #b0b3bf; }
QGroupBox#SubGroup { background-color: transparent; border: none; }
QGroupBox#SubGroup::title { font-size: 13px; font-weight: 600; color: #636b7e; }
/* ---- 语义化样式：胶囊状态 / 危险按钮 / 警告框 / 风险徽标 / 调度核按钮 ---- */
QLabel#StatusPill {
    border-radius: 10px; padding: 2px 9px; font-size: 11.5px; font-weight: 600;
    color: #5b6377; background-color: #eef1f7; border: 1px solid #d9dfec;
}
QLabel#StatusPill[tone="ok"] { color: #127041; background-color: #e6f6ee; border: 1px solid #a8dfc3; }
QLabel#StatusPill[tone="warn"] { color: #8c5a00; background-color: #fff6e0; border: 1px solid #ebd08c; }
QLabel#StatusPill[tone="danger"] { color: #b52b27; background-color: #fdecea; border: 1px solid #ebb2ac; }
QLabel#StatusPill[tone="accent"] { color: #2f3f9e; background-color: #e3e9ff; border: 1px solid #b5c5ff; }
QLabel#StatusPill[tone="neutral"] { color: #5b6377; background-color: #eef1f7; border: 1px solid #d9dfec; }
QPushButton#AdminPill { border-radius: 10px; padding: 6px 11px; font-size: 12px; font-weight: 600; }
QPushButton#AdminPill[admin="true"] { color: #1a7f4b; background-color: #e4f5ec; border: 1.5px solid #96d4b3; }
QPushButton#AdminPill[admin="false"] { color: #8a6a12; background-color: #fdf6e3; border: 1.5px solid #dfc36a; }
QPushButton#DangerBtn {
    background-color: #e5484d; border: 1px solid #e5484d; color: #ffffff; font-weight: 600;
}
QPushButton#DangerBtn:hover { background-color: #f0545a; border-color: #f0545a; }
QPushButton#DangerBtn:pressed { background-color: #c93a3f; }
QLabel#WarnLabel { color:#8a6a12; background:#fdf6e3; border:1px solid #e8d48a; border-radius:8px; padding:9px 12px; }
QLabel#WarnLabelHigh { color:#c0392b; background:#fdecea; border:1px solid #e8b4a8; border-radius:8px; padding:9px 12px; }
QLabel#RiskLow { color:#1a7f4b; background:#e6f4ec; border:1px solid #bcd9c8; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#RiskMed { color:#b8860b; background:#fdf3e0; border:1px solid #e8d48a; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#RiskHigh { color:#c0392b; background:#fdecea; border:1px solid #e8b4a8; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipAmd { color:#b06a00; background:#fdf0e0; border:1px solid #e8c88a; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipIntel { color:#1a6db5; background:#e6f1fb; border:1px solid #bcd4ea; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QLabel#ChipDefault { color:#5a6474; background:#eef0f4; border:1px solid #d5d8df; border-radius:6px; padding:2px 8px; font-size:11.5px; font-weight:600; }
QPushButton#CoreBtn {
    color:#1a6db5; border:1px solid #9cc3e8; background:#eef6fd; border-radius:6px;
}
QPushButton#CoreBtn:checked { background:#d7e6fb; color:#1a4d8a; border-color:#4a6cff; }
QPushButton#CoreBtn:hover { border-color:#4a6cff; }
QPushButton#CoreBtnE {
    color:#b06a00; border:1px solid #e8c88a; background:#fdf5e6; border-radius:6px;
}
QPushButton#CoreBtnE:checked { background:#f8e6c0; color:#8a5300; border-color:#ffb86b; }
QPushButton#CoreBtnE:hover { border-color:#ffb86b; }
QTabWidget::pane { border: none; border-top: 1px solid #e1e5f0; top: 0px; background-color: transparent; }
QTabBar::tab { background: transparent; padding: 8px 16px 9px 16px; margin-right: 4px; margin-bottom: 0px; border: none; border-bottom: 2px solid transparent; border-radius: 6px 6px 0 0; color:#636b7e; font-weight: 500; }
QTabBar::tab:hover { background-color: #e8ecf5; color: #1e222e; }
QTabBar::tab:selected { background-color: #dfe6ff; color: #2f3f9e; font-weight:600; border-bottom: 2px solid #4a6cff; }
QPushButton#NavBtn[compact="true"] { text-align: center; padding: 7px 0px; }
QProgressBar { background: #e8eaf2; border-radius: 6px; text-align: center; color: #1e222e; }
QProgressBar::chunk { background-color: #4a6cff; border-radius: 6px; }
#Card { background-color: #ffffff; border: 1px solid #e1e5f0; border-radius: 12px; padding: 16px; }
#Card:hover { border-color: #4a6cff; }
#TweakRowCard { background-color: #ffffff; border: 1.5px solid #d0d9ec; border-radius: 12px; }
#TweakRowCard:hover { border-color: #5b78ff; background-color: #f7f9ff; }
#TweakRowCard[applied="true"] { border: 1.5px solid #bfcaff; border-left: 4px solid #4a6cff; background-color: #f3f6ff; }
#SubToolbar { background-color: #ffffff; border: 1.5px solid #d0d9ec; border-radius: 12px; }
QLabel#CategoryDivider { color: #525b70; font-size: 12px; font-weight: 700; padding: 8px 2px 4px 2px; border-bottom: 1.5px solid #d6dff0; background: transparent; }
#ToolCard { background-color: #ffffff; border: 1.5px solid #d0d9ec; border-radius: 13px; padding: 4px; }
#ToolCard:hover { border-color: #4a6cff; background-color: #f9fbff; }
#EmptyState { background-color: #f6f8fe; border: 1.5px dashed #bfcbe6; border-radius: 13px; }
QLabel#EmptyIconBadge {
    background-color: #e6ecff; color: #3652d9; border: 1.5px solid #b5c6ff;
    border-radius: 17px; font-size: 14px; font-weight: 700;
}
#RebootBanner {
    background-color: #fff8e6; border: 1.5px solid #e5c36b; border-radius: 11px;
}
#OnboardingBanner {
    background-color: #edf2ff; border: 1.5px solid #adc2ff; border-radius: 14px;
}
#WizardCard {
    background-color: #ffffff; border: 1.5px solid #cfd8eb; border-radius: 13px;
}
#WizardCard:hover { border-color: #4a6cff; background-color: #f6f9ff; }
QPushButton#ChipTag {
    background-color: #eef2fa; border: 1.5px solid #ccd5e8; border-radius: 15px;
    padding: 4px 12px; font-size: 12px; color: #465068;
}
QPushButton#ChipTag:hover { border-color: #4a6cff; color: #1c2130; }
QPushButton#ChipTag[active="true"] {
    background-color: #dfe6ff; border: 1.5px solid #4a6cff; color: #24348f; font-weight: 600;
}
#ToolBadge { background-color: #4a6cff; color:#fff; border-radius:8px; padding:4px 10px; font-weight:600; font-size:12.5px; }
#CardTitle { font-size:14.5px; font-weight:700; color:#1e222e; background: transparent; }
#CardTitleCompact { font-size:13.5px; font-weight:700; color:#1e222e; background: transparent; }
QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 17px; height: 17px; border: 1px solid #c4c7d3; border-radius: 5px; background: transparent; }
QCheckBox::indicator:hover { border-color: #5b78ff; }
QCheckBox::indicator:checked { background-color: #4a6cff; border-color: #4a6cff; }
QLineEdit#NavSearch { background-color:#ffffff; border:1px solid #dce0ec; border-radius:9px; padding:7px 11px; }
QLabel#NavSection { color:#7f8598; font-size:11px; font-weight:700; padding:8px 12px 1px; letter-spacing:1.4px; background: transparent; }
QPushButton#NavGroup { background:transparent; border:none; text-align:left; color:#7f8598; font-size:11px; font-weight:700; padding:8px 12px 1px; letter-spacing:1.4px; }
QPushButton#NavGroup:hover { color:#4a5060; }
#Indicator { background:#4a6cff; border-radius:2px; }
QLabel#PageTitle { font-size:21px; font-weight:700; color:#1e222e; background: transparent; }
QLabel#PageSub { color:#636b7e; font-size:12.5px; margin-top:2px; background: transparent; }
QLabel#ToolDesc { color:#636b7e; font-size:12px; background: transparent; }
QLabel#ToolName { font-size:13.5px; font-weight:600; color:#1e222e; background: transparent; }
#Mono { font-family:"Consolas","Cascadia Code",monospace; font-size:12.5px; background: transparent; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 6px; }
QScrollBar::handle:vertical { background: #c9cedc; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #4a6cff; }
QScrollBar:horizontal { background: transparent; height: 6px; }
QScrollBar::handle:horizontal { background: #c9cedc; border-radius: 3px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QToolTip { background-color: #182035; color: #eef2fa; border: 1.5px solid #4a6cff; border-radius: 8px; padding: 7px 10px; }
#MonitorTile { background-color: #ffffff; border: 1.5px solid #cfd8eb; border-radius: 14px; }
#MonitorTile:hover { border-color: #4a6cff; }
#MonitorTile[accent="cpu"] { border-top: 3px solid #5b78ff; }
#MonitorTile[accent="mem"] { border-top: 3px solid #3dd68c; }
#MonitorTile[accent="gpu"] { border-top: 3px solid #b06bff; }
#MonitorTile[accent="disk"] { border-top: 3px solid #ffb454; }
#MonitorTile[accent="net"] { border-top: 3px solid #35c4e8; }
#MonitorTile QLabel#Title { font-size: 24px; font-weight: 700; }
#InfoCardBadge { font-size: 18px; background: transparent; }
#InfoCardValue { font-size: 15.5px; font-weight: 600; color: #1c2130; background: transparent; }
#MonitorValue { font-size: 20px; font-weight: 700; color: #1c2130; background: transparent; }
#RiskNotice { background-color: #fff7e6; border: 1.5px solid #d9a441; border-radius: 12px; }
#RiskNotice QLabel#Title { color: #8a5a00; font-weight: 700; }
QHeaderView::section {
    background-color: #ecf0f9; color: #566078; border: none;
    border-bottom: 1.5px solid #cfd8eb; padding: 8px 10px; font-weight: 600;
}
QTableWidget, QListWidget { gridline-color: #dfe5f2; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #4a6cff; }
#ToastCard { background-color: #ffffff; border: 1.5px solid #c9d4eb; border-radius: 13px; }
#ToastCard[tone="ok"] { border-left: 4px solid #219653; }
#ToastCard[tone="warn"] { border-left: 4px solid #d4821a; }
#ToastCard[tone="error"] { border-left: 4px solid #d93848; }
#ToastCard[tone="info"] { border-left: 4px solid #4a6cff; }
#ToastBadge { border-radius: 11px; font-weight: 700; font-size: 12px; color: #ffffff; background: #4a6cff; }
#ToastBadge[tone="ok"] { background: #219653; }
#ToastBadge[tone="warn"] { background: #d4821a; }
#ToastBadge[tone="error"] { background: #d93848; }
#ToastTitle { font-size: 13px; font-weight: 700; color: #1c2130; background: transparent; }
#ToastBody { font-size: 12px; color: #535b6e; background: transparent; }
QPushButton#ToastActionBtn { background: #e3e9ff; color: #2f3f9e; border: 1.5px solid #4a6cff; border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; }
QPushButton#ToastActionBtn:hover { background: #4a6cff; color: #ffffff; }
QPushButton#ToastCloseBtn { background: transparent; color: #6f778c; border: none; border-radius: 6px; padding: 0; font-size: 12px; }
QPushButton#ToastCloseBtn:hover { background: #eaedf5; color: #1c2130; }
#BentoCard { background-color: #ffffff; border: 1.5px solid #cfd8eb; border-radius: 14px; }
#BentoCard:hover { border-color: #4a6cff; }
#SceneCard { background-color: #f9fbff; border: 1.5px solid #cfd8eb; border-radius: 13px; }
#SceneCard:hover { border-color: #5b78ff; background-color: #f0f4ff; }
#SceneCard[active="true"] { background-color: #e3e9ff; border: 2px solid #4a6cff; }
#HealthScoreCard { background-color: #ffffff; border: 1.5px solid #cfd8eb; border-radius: 14px; }
"""


def apply(app, mode: str | None = None) -> str:
    """Install the QSS for ``mode`` (default: persisted). Returns resolved theme.

    The accent colour (see :func:`get_accent`) is injected into the stylesheet,
    replacing the default ``#4a6cff`` placeholder and its gradient partner.
    """
    resolved = resolve(mode)
    accent = get_accent()
    template = _DARK_QSS if resolved == MODE_DARK else _LIGHT_QSS
    app.setStyleSheet(_build_qss(template, accent))
    try:
        from .dwm import apply_app_chrome

        apply_app_chrome(app, dark=(resolved == MODE_DARK))
    except Exception as exc:
        logger.debug("DWM 应用壳装饰同步失败: %s", exc)
    logger.info(
        "Theme applied: mode=%s resolved=%s accent=%s",
        mode or get_mode(), resolved, accent,
    )
    return resolved


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", DWORD),
        ("pt_x", LONG),
        ("pt_y", LONG),
    ]


class SystemThemeFilter(QObject, QAbstractNativeEventFilter):
    """Emits :attr:`theme_changed` when Windows flips its app colour theme.

    ``QAbstractNativeEventFilter`` is not a ``QObject``, so we multiply-inherit
    ``QObject`` to gain working signals.
    """

    theme_changed = Signal()

    def __init__(self):
        QObject.__init__(self)
        QAbstractNativeEventFilter.__init__(self)

    def nativeEventFilter(self, event_type, message):  # noqa: D401 - Qt override
        if event_type == "windows_generic_MSG":
            try:
                msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
                if msg.message == 0x001A and msg.lParam:  # WM_SETTINGCHANGE
                    text = ctypes.wstring_at(msg.lParam)
                    if text and "ImmersiveColorSet" in text:
                        self.theme_changed.emit()
            except Exception as exc:
                logger.debug("nativeEventFilter 解析系统主题消息失败: %s", exc)
        return False, 0


class ThemeScheduler(QObject):
    """Drives automatic light/dark switching while in ``schedule`` mode.

    A single :class:`~PySide6.QtCore.QTimer` fires periodically (default 30 s);
    when the resolved theme no longer matches the configured time window it
    emits :attr:`theme_changed`, which the app connects to ``apply``.

    Usage::

        sched = ThemeScheduler(parent)
        sched.theme_changed.connect(lambda: apply(QApplication.instance()))
        sched.start()
    """

    theme_changed = Signal()

    def __init__(self, parent=None, interval_ms: int = 30_000):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._check)
        self._last = None

    def start(self) -> None:
        self._last = scheduled_theme()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._last = None

    def _check(self) -> None:
        current = scheduled_theme()
        if self._last is not None and current != self._last:
            logger.info("Schedule switched theme: %s -> %s", self._last, current)
            self.theme_changed.emit()
        self._last = current
