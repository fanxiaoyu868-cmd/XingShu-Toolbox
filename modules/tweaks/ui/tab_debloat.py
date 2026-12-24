"""「开箱去臃肿」面板（Win11Debloat / Winhance 思路）。

聚合 Copilot / Recall / AI 组件 / 广告推荐 / Edge 后台 / OneDrive / 经典右键菜单 /
任务栏资讯小组件等高频去臃肿项，直接复用各引擎的 ``TweakDef`` 与双层核验开关。
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QPushButton

from ....core.tweak_panel import TweakCardsPanel
from ...desktop.engine import TWEAKS as DESKTOP_TWEAKS
from ...privacy.engine import TWEAKS as PRIVACY_TWEAKS

_DEBLOAT_IDS: tuple[str, ...] = (
    "privacy_copilot",
    "privacy_recall",
    "privacy_ai_24h2",
    "privacy_paint_ai",
    "privacy_notepad_ai",
    "privacy_wsai_fabric",
    "privacy_advertising_id",
    "privacy_cloud_content",
    "privacy_tailored",
    "privacy_edge_debloat",
    "privacy_store_autoupdate",
    "privacy_onedrive",
    "websearch",
    "desk_classic_menu",
    "desk_end_task",
    "desk_hide_widgets",
    "desk_search_ads",
    "desk_suggested_apps",
    "desk_tips",
)


def _collect_debloat_tweaks() -> list:
    by_id = {t.id: t for t in (*PRIVACY_TWEAKS, *DESKTOP_TWEAKS)}
    return [by_id[tid] for tid in _DEBLOAT_IDS if tid in by_id]


class DebloatPanel(TweakCardsPanel):
    """Win11 开箱去臃肿工作台（全部项自动备份、可一键还原）。"""

    def __init__(self, embedded: bool = False, on_open_appx=None) -> None:
        super().__init__()
        self._on_open_appx = on_open_appx
        tweaks = _collect_debloat_tweaks()
        self._setup(
            "开箱去臃肿",
            "禁用 Copilot / Recall / 画图与记事本 AI / WSAIFabricSvc / 开始菜单广告 / 小组件 / OneDrive，开启经典右键与任务栏结束任务（全部可逆）",
            tweaks,
            embedded=embedded,
        )
        if callable(on_open_appx):
            bar = QHBoxLayout()
            appx_btn = QPushButton("批量卸载预装 UWP 应用 (Appx) →")
            appx_btn.setObjectName("CompactPrimary")
            appx_btn.setToolTip("打开预装 Appx 卸载面板（需管理员；支持勾选推荐垃圾包）")
            appx_btn.clicked.connect(on_open_appx)
            bar.addWidget(appx_btn)
            bar.addStretch(1)
            self.layout().insertLayout(1, bar)
