"""Registry tweaks package — public API re-exported for backward compatibility."""
from __future__ import annotations

from ._defs import GAME_OPT_TWEAKS, REGISTRY_TWEAKS, apply_tweak_set

__all__ = ["REGISTRY_TWEAKS", "GAME_OPT_TWEAKS", "apply_tweak_set"]
