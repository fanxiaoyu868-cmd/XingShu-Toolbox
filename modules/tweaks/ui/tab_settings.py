"""「系统设置」tab：快速入口 + 风险图例 + 注册表优化卡片网格 + 游戏一键优化。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ....core.admin import admin_msg, is_admin
from ....core.taskrun import run_task
from ....core.tweak_panel import build_card_grid
from ....core.ui import build_risk_legend
from ...audio import engine as audio_engine
from .. import registry_tweaks
from ..engine import open_device_manager, open_dxdiag

#: 这一页**实际挂出来的**卡片清单（ISS-191：把 7 张音频卡接上界面）。
#:
#: 为什么只许有一份：`panel._refresh_registry_states` 读状态的清单、与这里喂给
#: `self._cards` 的建卡清单必须是同一份，否则新挂的卡会永远停在「检测中…」，
#: 而"卡片建了、状态没人刷"正是本仓反复踩的"数据 vs 代码不判是否被读"那一族。
#:
#: 音频这 7 项以前只有两条路：`restore_all` 能把它们**恢复**、配置档导入能把它们
#: **整批应用**，但界面上没有任何一处能单独看、单独按 —— 用户在一键恢复里
#: 看到「音频优化」这一步被回滚，却找不到那 7 张卡在哪。
SETTINGS_TWEAKS = (*registry_tweaks.REGISTRY_TWEAKS, *audio_engine.TWEAKS)

#: 「系统设置」页里这 35 张卡的分页。键是页签名，值是并入该页的 `TweakDef.category`。
#:
#: 引擎侧的 7 个类别（系统 14 / 网络 4 / 显示 3 / 输入 2 / 游戏 2 / 隐私 2 / 多媒体 1）
#: 直接分页就是 7 个页签、其中 5 个只装 ≤4 张卡 = 碎片化。按"用户来改的是什么"合成三页，
#: 每页都够一站到底（15 / 7 / 6）。「输入」并进游戏那页是因为那两项（关鼠标加速、
#: 提定时器分辨率）在这套卡里只服务于手感；不同意就改这张表和上面的理由 ——
#: 漏掉任何类别会由 `plan_card_tabs` 在构建期直接抛，不会静默少卡。
#: 「音频」并入「性能与内存」：那 7 项改的是增强/独占/缓冲/采样率，
#: 与「多媒体」那一张（禁用自动播放之类的媒体行为）是同一类用户意图，
#: 且单独成页只有 7 张里挑 7 张、页签宽度也放不下第四个页签。
REGISTRY_TAB_GROUPS = {
    "系统与存储": ("系统", "多媒体", "音频"),
    "游戏与显示": ("游戏", "显示", "输入"),
    "网络策略": ("网络",),
}


class SettingsTabMixin:
    """由 ``TweaksPanel`` 继承；``self`` 即主面板。"""

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(14)

        quick = QHBoxLayout()
        for label, tip, fn in (
            ("设备管理器", "检查设备、驱动和硬件状态", open_device_manager),
            ("DirectX 诊断", "查看 GPU / 驱动 / 系统信息（dxdiag）", open_dxdiag),
        ):
            card = QFrame()
            card.setObjectName("SectionCard")
            cv = QVBoxLayout(card)
            cv.setContentsMargins(14, 12, 14, 12)
            cv.addWidget(QLabel(label))
            cv.addWidget(QLabel(tip))
            btn = QPushButton("打开")
            btn.clicked.connect(fn)
            cv.addWidget(btn)
            quick.addWidget(card)

        boost_card = QFrame()
        boost_card.setObjectName("SectionCard")
        bcv = QVBoxLayout(boost_card)
        bcv.setContentsMargins(14, 12, 14, 12)
        bcv.addWidget(QLabel("游戏一键优化（注册表）"))
        bcv.addWidget(QLabel("套用推荐优化集：游戏模式、HAGS、关闭全屏优化 / Game Bar / 遥测等（区别于「网络一键加速」）"))
        boost_btn = QPushButton("立即优化")
        boost_btn.setObjectName("Primary")
        boost_btn.clicked.connect(self._game_boost)
        bcv.addWidget(boost_btn)
        self._boost_btn = boost_btn
        quick.addWidget(boost_card)
        quick.addStretch(1)
        layout.addLayout(quick)

        # 安全等级图例（与 core/tweak_panel 共用）
        layout.addWidget(build_risk_legend())

        # 35 张卡（28 注册表 + 7 音频）以前分两拨：注册表卡在这页，音频卡哪儿都不在
        # （14 行一屏滚到底的历史问题见 v1.2.100）。分页走共用实现：
        # 卡片网格 + 分页规则 + "类别一个不许漏"的校验都在 `core.tweak_panel`，
        # 这一页只声明怎么按**用户要改的东西**合并（引擎侧的类别不是用户的分法）。
        layout.addWidget(
            build_card_grid(SETTINGS_TWEAKS, self, self._cards,
                            tab_groups=REGISTRY_TAB_GROUPS, where="系统设置"),
            1,
        )
        return page

    def _game_boost(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        self._status.setText("正在套用推荐游戏优化…")
        self._boost_btn.setEnabled(False)
        self._boost_btn.setText("执行中…")
        ids = [tid for tid, _ in registry_tweaks.GAME_OPT_TWEAKS]

        def work():
            return registry_tweaks.apply_tweak_set(ids)

        def on_done(res: dict) -> None:
            self._boost_btn.setEnabled(True)
            self._boost_btn.setText("立即优化")
            self._on_result(res)

        def on_error(err: str) -> None:
            self._boost_btn.setEnabled(True)
            self._boost_btn.setText("立即优化")
            self._on_worker_error(err)

        run_task(work, on_done, on_err=on_error)
