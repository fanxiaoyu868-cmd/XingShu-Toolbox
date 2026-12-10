"""System-settings registry tweaks used by the "系统设置" tab.

Every tweak here follows the same pattern: read current state, apply an
optimised value while backing up the original, and restore from backup.
All operations use only the Python stdlib and ``winreg``.

Thin facade re-exporting the public API from the ``rt`` package.
"""
from __future__ import annotations

from .rt import GAME_OPT_TWEAKS, REGISTRY_TWEAKS, apply_tweak_set

#: 统一约定名：供 ``modules/capabilities.py`` 等按 ``mod.TWEAKS`` 统一派生能力清单。
TWEAKS = REGISTRY_TWEAKS

__all__ = ["TWEAKS", "REGISTRY_TWEAKS", "GAME_OPT_TWEAKS", "apply_tweak_set"]
