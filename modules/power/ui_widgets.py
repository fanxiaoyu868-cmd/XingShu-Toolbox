"""电源中心 UI 子组件与格式化工具。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
)

from ...core.log import get_logger

logger = get_logger()


def _fmt_mhz(v) -> str:
    """处理器频率可读化：0 表示「不限制」（Windows 的 0 = 自动/不限）。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return "—"
    return "不限制" if n <= 0 else f"{n} MHz"


def _fmt_scheme(guid) -> str:
    """电源方案 GUID → 友好名（查不到就退成短 GUID）。"""
    if not guid:
        return "—"
    try:
        from .powercfg import list_schemes

        for s in list_schemes() or []:
            if str(s.get("guid", "")).lower() == str(guid).lower():
                return str(s.get("name") or guid)[:24]
    except Exception as exc:  # noqa: BLE001 - 退成短 GUID，对照本身不受影响
        logger.debug("方案名查询失败 %s：%s: %s", guid, type(exc).__name__, exc)
    return str(guid)[:8]


def _fmt_boost(v) -> str:
    from .profiles import BOOST_MODE_LABELS

    try:
        return BOOST_MODE_LABELS.get(int(v), str(v))
    except (TypeError, ValueError):
        return "—"


def _fmt_aspm(v) -> str:
    return {0: "关闭 (最低延迟)", 1: "适度节能", 2: "最大节能"}.get(v, str(v) if v is not None else "—")


def _power_contrast(before, after) -> str:
    """电源页统一的前后对照文本（三个执行点共用，避免各写一遍）。"""
    from ..dashboard.system import format_contrast

    return format_contrast(before, after, [
        ("scheme", "电源方案", _fmt_scheme),
        ("ac", "处理器最高频率（接电）", _fmt_mhz),
        ("dc", "处理器最高频率（电池）", _fmt_mhz),
        ("boost", "Boost 提升策略", _fmt_boost),
        ("aspm", "PCIe ASPM 节能", _fmt_aspm),
    ])


def _chip_obj(tag: str) -> str:
    """按适配标签映射语义化对象名：AMD 橙 / Intel 蓝 / 通用灰。"""
    if "AMD" in tag:
        return "ChipAmd"
    if "Intel" in tag:
        return "ChipIntel"
    return "ChipDefault"


def _dev_label(dev: str) -> str:
    return {"desktop": "台式电脑", "laptop": "笔记本电脑", "unknown": "未知设备"}.get(dev, dev)


class _ProfileCard(QFrame):
    def __init__(self, name: str, desc: str, on_apply, src: str = "", tag: str = ""):
        super().__init__()
        self.setObjectName("SectionCard")
        self._name = name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(name)
        title.setObjectName("Title")
        head.addWidget(title)
        head.addStretch(1)
        if tag:
            chip = QLabel(tag)
            chip.setObjectName(_chip_obj(tag))
            head.addWidget(chip)
        layout.addLayout(head)
        desc_lbl = QLabel(desc)
        desc_lbl.setWordWrap(True)
        layout.addWidget(desc_lbl)
        if src:
            src_lbl = QLabel(src)
            src_lbl.setObjectName("SubTitle")
            layout.addWidget(src_lbl)
        btn = QPushButton("应用")
        btn.setObjectName("Primary")
        btn.clicked.connect(lambda: on_apply(name))
        layout.addWidget(btn)


class _EditorDialog(QDialog):
    """Create / edit a custom power plan."""

    def __init__(self, parent, plan: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("自定义电源模式" if plan is None else "编辑电源模式")
        self.resize(440, 430)
        p = (plan or {}).get("params", {})
        root = QVBoxLayout(self)

        self._name = QLineEdit(plan.get("name", "") if plan else "")
        self._name.setPlaceholderText("例如：FPS 低延迟模式")
        self._desc = QLineEdit(plan.get("desc", "") if plan else "")
        root.addWidget(QLabel("名称"))
        root.addWidget(self._name)
        root.addWidget(QLabel("说明"))
        root.addWidget(self._desc)

        from .profiles import BOOST_MODE_LABELS

        grid = QGridLayout()
        self._proc_min = QSlider(); self._proc_min.setOrientation(1); self._proc_min.setRange(0, 100)
        self._proc_max = QSlider(); self._proc_max.setOrientation(1); self._proc_max.setRange(0, 100)
        self._disk = QSpinBox(); self._disk.setRange(0, 1440); self._disk.setSuffix(" 分钟")
        self._standby = QSpinBox(); self._standby.setRange(0, 1440); self._standby.setSuffix(" 分钟")
        self._hiber = QSpinBox(); self._hiber.setRange(0, 1440); self._hiber.setSuffix(" 分钟")
        self._pcie = QCheckBox("PCIe 链路节能")
        self._park = QCheckBox("允许核心停放（关闭可降低游戏延迟）")
        self._boost = QComboBox()
        for idx in sorted(BOOST_MODE_LABELS):
            self._boost.addItem(BOOST_MODE_LABELS[idx], idx)
        self._usb = QCheckBox("允许 USB 选择性挂起（关闭可降低外设延迟）")
        for i, (lab, w) in enumerate(
            [
                ("最小处理器性能", self._proc_min),
                ("最大处理器性能", self._proc_max),
                ("硬盘关闭时间", self._disk),
                ("睡眠时间", self._standby),
                ("休眠时间", self._hiber),
            ]
        ):
            grid.addWidget(QLabel(lab), i, 0)
            grid.addWidget(w, i, 1)
        grid.addWidget(self._pcie, 5, 0, 1, 2)
        grid.addWidget(self._park, 6, 0, 1, 2)
        grid.addWidget(QLabel("处理器性能提升模式"), 7, 0)
        grid.addWidget(self._boost, 7, 1)
        grid.addWidget(self._usb, 8, 0, 1, 2)
        root.addLayout(grid)

        self._proc_min.setValue(p.get("proc_min", 5))
        self._proc_max.setValue(p.get("proc_max", 100))
        self._disk.setValue(p.get("disk_idle", 20))
        self._standby.setValue(p.get("standby_idle", 30))
        self._hiber.setValue(p.get("hibernate_idle", 0))
        self._pcie.setChecked(bool(p.get("pcie_aspm", 1)))
        self._park.setChecked(bool(p.get("core_parking", 1)))
        self._boost.setCurrentIndex(self._boost.findData(int(p.get("boost_mode", 1))))
        self._usb.setChecked(bool(p.get("usb_suspend", 1)))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def result_plan(self) -> dict:
        return {
            "name": self._name.text().strip() or "自定义模式",
            "desc": self._desc.text().strip(),
            "params": {
                "proc_min": self._proc_min.value(),
                "proc_max": self._proc_max.value(),
                "disk_idle": self._disk.value(),
                "standby_idle": self._standby.value(),
                "hibernate_idle": self._hiber.value(),
                "pcie_aspm": 1 if self._pcie.isChecked() else 0,
                "core_parking": 1 if self._park.isChecked() else 0,
                "boost_mode": int(self._boost.currentData()),
                "usb_suspend": 1 if self._usb.isChecked() else 0,
            },
        }
