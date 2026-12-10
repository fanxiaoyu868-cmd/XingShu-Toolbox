"""电源中心面板：内置电源模式卡片、智能匹配、自定义模式编辑 / 导入 / 导出。"""
from __future__ import annotations

import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, SectionCard, StatusPill
from . import unlock as unlock_engine
from .lock import get_active_scheme, read_max_frequency, read_value_index_native
from .panel_plans import PowerPlansMixin
from .panel_tuning import PowerTuningMixin
from .powercfg import BOOST_MODE, PCIE_ASPM, SUB_PCIE, SUB_PROCESSOR
from .profiles import POW_PLANS
from .serializer import load_plans
from .ui_widgets import _ProfileCard, _fmt_scheme

_ = _fmt_scheme  # re-exported for tests/test_effect_contrast.py

logger = get_logger()

_SCHEME_PREFIX = "烬-"

# 参考 .pow 电源计划扫描目录（仅用户通用路径，勿写机器专属盘符）
_REF_DIRS = [
    os.path.join(os.path.expanduser("~"), "电源计划"),
    os.path.join(os.path.expanduser("~"), "Documents", "电源计划"),
    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "电源计划"),
]


def _power_snapshot() -> dict:
    """电源状态快照（**只读**）：活动方案 + 处理器最高频率 + Boost/ASPM 真值。"""
    out: dict = {}
    try:
        guid = get_active_scheme()
    except Exception as exc:  # noqa: BLE001
        logger.warning("电源快照读不到活动方案：%s: %s", type(exc).__name__, exc)
        guid = None
    out["scheme"] = guid
    if guid:
        try:
            out.update(read_max_frequency(guid) or {})
        except Exception as exc:  # noqa: BLE001
            logger.warning("电源快照读不到处理器最高频率：%s: %s", type(exc).__name__, exc)
        boost = read_value_index_native(guid, SUB_PROCESSOR, BOOST_MODE, "AC")
        if boost is not None:
            out["boost"] = boost
        aspm = read_value_index_native(guid, SUB_PCIE, PCIE_ASPM, "AC")
        if aspm is not None:
            out["aspm"] = aspm
    return out


class PowerPanel(PowerTuningMixin, PowerPlansMixin, QWidget):
    def _pp_power_snapshot(self) -> dict:
        return _power_snapshot()

    def _pp_scheme_prefix(self) -> str:
        return _SCHEME_PREFIX

    def _pp_ref_dirs(self) -> list[str]:
        return _REF_DIRS

    def _unlock_apply(self, force_visible: bool) -> None:
        from .usecases import panel_view as pvv

        if not is_admin():
            self._status.setText(admin_msg("解锁隐藏电源设置"))
            return
        if not unlock_engine.has_backup():
            self._unlock_scan()
        check = pvv.unlock_apply_confirm(force_visible)
        if not confirm(self, check["title"], check["body"], danger=check["danger"]):
            return
        self._status.setText("正在解锁…")
        run_task(unlock_engine.run_unlock_operation, self._on_unlock_applied,
                 force_visible=force_visible, admin_ok=True, confirm=lambda: True,
                 on_err=self._on_unlock_err)

    def __init__(self):
        super().__init__()
        self._plans = load_plans()
        from .lock_service import get_lock_engine

        self._lock_engine = get_lock_engine()
        self._lock_engine.status_changed.connect(self._on_lock_status)
        self._lock_save_timer = QTimer(self)
        self._lock_save_timer.setSingleShot(True)
        self._lock_save_timer.timeout.connect(self._flush_lock_interval)
        self._init_ui()
        self._refresh()
        self._restore_lock_state()

    @staticmethod
    def _wrap_tab(*widgets) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 12, 6, 12)
        v.setSpacing(12)
        for wid in widgets:
            if isinstance(wid, QHBoxLayout):
                v.addLayout(wid)
            else:
                v.addWidget(wid)
        v.addStretch(1)
        area.setWidget(w)
        return area

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        header = PageHeader("电源与调度", "智能匹配电源方案、控制频率防漂移，内置 CoreX 智能调度向导与 MSI 中断优化。")
        self._active_pill = StatusPill("读取方案中…", "neutral")
        header.add_action(self._active_pill)
        root.addWidget(header)

        info_card = SectionCard("当前硬件拓扑与活动电源计划")
        self._info = QLabel("正在检测硬件…")
        self._info.setObjectName("SubTitle")
        self._info.setWordWrap(True)
        info_card.add_widget(self._info)
        root.addWidget(info_card)

        rec_row = QHBoxLayout()
        self._rec_btn = QPushButton("智能匹配")
        self._rec_btn.setObjectName("Primary")
        self._rec_btn.clicked.connect(self._smart_match)
        self._rec_label = QLabel("")
        self._rec_label.setObjectName("SubTitle")
        rec_row.addWidget(self._rec_btn)
        rec_row.addWidget(self._rec_label)
        rec_row.addStretch(1)

        featured = SectionCard("精选电源方案（本地 .pow 合集 · 点击应用）")
        fg = QGridLayout()
        fg.setSpacing(14)
        fg.setColumnStretch(0, 1)
        fg.setColumnStretch(1, 1)
        for i, plan in enumerate(POW_PLANS):
            fg.addWidget(
                _ProfileCard(plan["name"], plan["desc"], self._apply_featured, tag=plan.get("tag", "")),
                i // 2, i % 2,
            )
        featured.add_layout(fg)

        local_pow = SectionCard("本地电源计划（.pow 一键导入，双击应用）")
        lpw = local_pow.body_layout()
        pow_head = QHBoxLayout()
        pow_hint = QLabel("扫描参考文件夹中的现成电源方案，导入即写入系统电源列表，随时可切回，安全可逆。")
        pow_hint.setObjectName("SubTitle")
        pow_hint.setWordWrap(True)
        pow_head.addWidget(pow_hint, 1)
        self._pow_import_btn = QPushButton("导入 .pow 文件…")
        self._pow_import_btn.clicked.connect(self._import_pow_file)
        self._pow_import_btn.setToolTip("打开任意 .pow 电源方案文件导入")
        pow_head.addWidget(self._pow_import_btn)
        lpw.addLayout(pow_head)
        self._pow_list = QListWidget()
        self._pow_list.setMaximumHeight(200)
        self._pow_list.itemDoubleClicked.connect(self._apply_pow_file)
        self._pow_list.setToolTip("双击应用该电源方案（会写入系统）")
        lpw.addWidget(self._pow_list)

        custom = SectionCard("我的模式")
        cv = custom.body_layout()
        self._plan_list = QListWidget()
        self._plan_list.itemDoubleClicked.connect(self._apply_custom)
        cv.addWidget(self._plan_list)
        self._new_btn = QPushButton("＋ 创建自定义模式")
        self._new_btn.clicked.connect(self._create)
        self._edit_btn = QPushButton("编辑")
        self._edit_btn.clicked.connect(self._edit)
        self._del_btn = QPushButton("删除")
        self._del_btn.clicked.connect(self._delete)
        crow1 = QHBoxLayout()
        crow1.setSpacing(10)
        for b in (self._new_btn, self._edit_btn, self._del_btn):
            crow1.addWidget(b)
        crow1.addStretch(1)
        cv.addLayout(crow1)
        self._imp_btn = QPushButton("导入")
        self._imp_btn.clicked.connect(self._import)
        self._exp_btn = QPushButton("导出")
        self._exp_btn.clicked.connect(self._export)
        crow2 = QHBoxLayout()
        crow2.setSpacing(10)
        crow2.addWidget(self._imp_btn)
        crow2.addWidget(self._exp_btn)
        crow2.addStretch(1)
        cv.addLayout(crow2)

        from ..corex.panel import CorexPanel

        self._tabs = QTabWidget()
        self._tabs.addTab(self._wrap_tab(rec_row, featured, local_pow), "电源方案与匹配")
        self._tabs.addTab(self._wrap_tab(self._build_lock_card(), self._build_freq_card()), "频率与防漂移")
        self._corex_panel = CorexPanel(embedded=True)
        self._tabs.addTab(self._corex_panel, "CoreX 智能调度")
        self._tabs.addTab(self._wrap_tab(self._build_unlock_card(), custom), "隐藏项与自定义")
        root.addWidget(self._tabs, 1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        root.addWidget(self._status)

    def select_tab_by_key(self, key: str) -> None:
        k = (key or "").strip().lower()
        if k in ("corex", "sched", "rules", "msi"):
            self._tabs.setCurrentIndex(2)
            self._corex_panel.select_tab_by_key(k)
        elif k == "lock":
            self._tabs.setCurrentIndex(1)
        elif k in ("unlock", "custom"):
            self._tabs.setCurrentIndex(3)
        else:
            self._tabs.setCurrentIndex(0)
