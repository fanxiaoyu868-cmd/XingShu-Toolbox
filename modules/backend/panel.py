"""后台与遥测：隐私保护 + 计划任务（v1.2.19 合并页）。

两者受众相同（减少后台抢占与遥测上报），TweakDef id 分别为
``privacy_*`` / ``tasks_*``，拼接无冲突。
"""
from __future__ import annotations

from ...core.tweak_panel import TweakCardsPanel
from ..privacy.engine import TWEAKS as PRIVACY_TWEAKS
from ..tasks.engine import TWEAKS as TASKS_TWEAKS


class BackendPanel(TweakCardsPanel):
    def __init__(self, embedded: bool = False) -> None:
        super().__init__()
        self._setup(
            "后台与遥测",
            "遥测与上云 · 应用权限 · 后台计划任务裁剪（两类合并成一页，全部可一键恢复）",
            list(PRIVACY_TWEAKS) + list(TASKS_TWEAKS),
            embedded=embedded,
        )
