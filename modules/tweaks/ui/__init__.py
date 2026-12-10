"""系统优化页 UI 子模块：各 tab 构建与本地卡片组件。

``TweaksPanel``（``panel.py``）保留主类骨架与共享操作生命周期；
各 tab 的构建与业务方法按职责拆分到本包的 ``tab_*`` / ``tweak_card``。
"""
from __future__ import annotations

from .tweak_card import TweakCard as TweakCard
from .tab_debloat import DebloatPanel
from .tab_settings import SettingsTabMixin
from .tab_memory import MemoryTabMixin
from .tab_win32 import Win32TabMixin
from .tab_startup import StartupTabMixin
from .tab_apptools import ApptoolsTabMixin
from .tab_security import build_security_tab

__all__ = [
    "TweakCard",
    "DebloatPanel",
    "SettingsTabMixin",
    "MemoryTabMixin",
    "Win32TabMixin",
    "StartupTabMixin",
    "ApptoolsTabMixin",
    "build_security_tab",
]
