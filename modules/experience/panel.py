"""体验微调：外设调优 + 桌面体验（v1.2.19 合并页）。

删除独立「音频优化」后，把同构的注册表卡片页合并为一页，减少导航位。
TweakDef id 已带 per_/desk_ 前缀，可直接拼接。
"""
from __future__ import annotations

from ...core.tweak_panel import TweakCardsPanel
from ..desktop.engine import TWEAKS as DESKTOP_TWEAKS
from ..peripheral.engine import TWEAKS as PERIPHERAL_TWEAKS


#: 本页的合并分页：键是页签名，值是并入该页的 `TweakDef.category`。
#:
#: 引擎侧的 6 个类别（键鼠 7 / 输入延迟 2 / 辅助功能 3 / 资源管理器 3 / 体验 7 / 桌面记录 2）
#: 直接分页就是 6 个页签、其中 3 个只装 2~3 张卡 —— 那是碎片化。按**用户要改的东西**
#: 合成三页（9 / 10 / 5）。类别一个不许漏：漏了会由 `plan_card_tabs` 在构建期直接抛，
#: 因为"某张卡在哪个页签都找不到"等于功能静默消失。
EXPERIENCE_TAB_GROUPS = {
    "键鼠与外设": ("键鼠", "输入延迟", "辅助功能"),
    "桌面与资源管理器": ("资源管理器", "体验", "桌面记录"),
}


class ExperiencePanel(TweakCardsPanel):
    def __init__(self, embedded: bool = False) -> None:
        super().__init__()
        self._setup(
            "体验微调",
            "键鼠响应 · 输入延迟 · 资源管理器与系统提示（外设 + 桌面合并，全部可一键恢复）",
            list(PERIPHERAL_TWEAKS) + list(DESKTOP_TWEAKS),
            tab_groups=EXPERIENCE_TAB_GROUPS,
            embedded=embedded,
        )
