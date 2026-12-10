"""显卡色彩页面：Gamma Ramp 色彩调节 +（可选）AMD ADL 饱和度。

关于权限：本页**不做** `is_admin()` 闸。理由——``SetDeviceGammaRamp`` 是用户态
显示 API，非管理员同样可用；这里加一道管理员闸只会把普通用户挡在门外，而不会
提高任何安全性。可逆性仍严格保证：写入前自动快照原始曲线，页面上有「恢复原始色彩」，
且没有快照时**拒绝写入**（不用默认值硬写，避免把屏幕写黑）。

与全仓铁律的对应：仍走 `core/ui.confirm` 二次确认 + 落盘可恢复路径 + 如实报失败。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ...core.config import set_config
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, SectionCard
from . import engine

_SLIDERS = (
    # (键, 标题, 最小, 最大, 默认)
    ("brightness", "亮度", -100, 100, 0),
    ("contrast", "对比度", 1, 300, 100),
    ("gamma", "伽马", 1, 300, 100),
)


def adl_state_text(st: dict) -> str:
    """「AMD 区」状态行文案。**不依赖 Qt**，便于单测钉住分支。

    为什么拆成两行而不是 if/elif 短路：桥文件"是不是那个桥"与本机有没有活动 AMD
    适配器是两件独立的事——校验只读文件字节。原先 `if not amd_active` 排在最前，
    NVIDIA 机器上永远只显示"不适用"，v1.2.64 新加的分级文案根本没机会出现，
    连带验收清单第 11 节「指错文件必须被拒」这条在非 AMD 机器上照做也做不出来。
    """
    chk = st.get("bridge_check") or {}
    path = st.get("bridge_path") or ""
    if chk.get("ok"):
        # 只有静态校验通过（四个必需符号齐备）才说"就绪"；
        # 原先只看文件存在，指错文件也会显示"桥已就绪"。
        bridge = f"桥已就绪（{chk.get('reason')}）：{path}"
    elif st.get("bridge_available"):
        bridge = f"文件在，但不是本工具期望的桥（{chk.get('reason')}）：{path}"
    else:
        bridge = f"桥不可用（未找到文件）：{path}"
    amd = ("检测到活动 AMD 显示适配器。" if st.get("amd_active")
           else "当前没有活动的 AMD 显示适配器：桥可校验，但饱和度写入不可用。")
    return amd + "\n" + bridge


class ColorPanel(QWidget):
    """色彩调节面板。"""

    def __init__(self, embedded: bool = False):
        super().__init__()
        self._embedded = embedded
        self._sliders: dict[tuple[str, str], QSlider] = {}
        self._labels: dict[tuple[str, str], QLabel] = {}
        self._init_ui()
        self._refresh()

    # --- UI -------------------------------------------------------------

    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(8, 12, 8, 12) if self._embedded else root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        if not self._embedded:
            root.addWidget(PageHeader(
                "显卡色彩",
                "通过 Windows Gamma Ramp 调整画面亮度、对比度、伽马与色彩浓度，任意显卡通用。",
            ))

        dev_card = SectionCard("当前显示适配器与色彩状态")
        self._devices = QLabel("正在检测显示设备…")
        self._devices.setObjectName("SubTitle")
        self._devices.setWordWrap(True)
        dev_card.add_widget(self._devices)
        root.addWidget(dev_card)

        root.addWidget(self._build_main_card())
        root.addWidget(self._build_channel_card())
        root.addWidget(self._build_adl_card())

        row = QHBoxLayout()
        apply_btn = QPushButton("应用色彩")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._on_apply)
        reset_btn = QPushButton("预览中性（不写入）")
        reset_btn.clicked.connect(self._on_neutral)
        restore_btn = QPushButton("恢复原始色彩")
        restore_btn.clicked.connect(self._on_restore)
        row.addWidget(apply_btn)
        row.addWidget(reset_btn)
        row.addWidget(restore_btn)
        row.addStretch(1)
        root.addLayout(row)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        root.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _add_slider(self, grid: QGridLayout, row: int, key: str, group: str,
                    label: str, low: int, high: int, default: int) -> None:
        grid.addWidget(QLabel(label), row, 0)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(default)
        grid.addWidget(slider, row, 1)
        value = QLabel(str(default))
        value.setObjectName("Mono")
        value.setMinimumWidth(48)
        grid.addWidget(value, row, 2)
        slider.valueChanged.connect(lambda v, k=(group, key), lb=value: lb.setText(str(v)))
        self._sliders[(group, key)] = slider
        self._labels[(group, key)] = value

    def _build_main_card(self) -> QFrame:
        box = SectionCard("全局调整（作用于所有显示设备）")
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(1, 1)
        for row, (key, label, low, high, default) in enumerate(_SLIDERS):
            self._add_slider(grid, row, key, "all", label, low, high, default)
        self._add_slider(grid, len(_SLIDERS), "vibrance", "all", "色彩浓度", 0, 100, 50)
        hint = QLabel(
            "色彩浓度（数字振动）走的是同一条 Gamma 曲线：50 为原样，"
            "越高色彩分离越明显。它不是真正的色彩空间饱和度变换——那需要厂商驱动。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        grid.addWidget(hint, len(_SLIDERS) + 1, 0, 1, 3)
        box.add_layout(grid)
        return box

    def _build_channel_card(self) -> QFrame:
        box = SectionCard("单通道微调（R / G / B，叠加在全局之上）")
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(1, 1)
        row = 0
        for channel in ("R", "G", "B"):
            caption = QLabel(f"{channel} 通道")
            caption.setObjectName("SubTitle")
            grid.addWidget(caption, row, 0, 1, 3)
            row += 1
            for key, label, low, high, default in _SLIDERS:
                self._add_slider(grid, row, key, channel, label, low, high, default)
                row += 1
        box.add_layout(grid)
        return box

    def _build_adl_card(self) -> QFrame:
        box = SectionCard("AMD ADL 饱和度（可选 · 需要原生桥）")
        v = box.body_layout()
        self._adl_state = QLabel("正在检测…")
        self._adl_state.setObjectName("SubTitle")
        self._adl_state.setWordWrap(True)
        v.addWidget(self._adl_state)

        self._adl_hint = QLabel(
            "AMD 的饱和度是驱动级参数，需外置 amd_color_bridge.dll（本仓库不内置）。"
            "桥缺失时仅显示状态，不假报成功。"
        )
        self._adl_hint.setObjectName("SubTitle")
        self._adl_hint.setWordWrap(True)
        v.addWidget(self._adl_hint)

        row = QHBoxLayout()
        pick = QPushButton("指定桥 DLL…")
        pick.clicked.connect(self._on_pick_bridge)
        test = QPushButton("检测桥")
        test.clicked.connect(self._refresh)
        apply_adl = QPushButton("仅应用 AMD 饱和度")
        apply_adl.clicked.connect(self._on_apply_adl)
        for b in (pick, test, apply_adl):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return box

    # --- 状态 -----------------------------------------------------------

    def _refresh(self) -> None:
        run_task(engine.status, self._on_status, on_err=self._on_err)

    def _on_err(self, tb: str) -> None:
        self._status.setText(f"读取失败：{error_tail(tb)}")

    def _on_status(self, st: dict) -> None:
        lines = []
        for d in st.get("displays") or []:
            tag = "主" if d.primary else ("活动" if d.active else "未激活")
            lines.append(f"  · {d.name or '未知适配器'}（{d.vendor}，{tag}）")
        self._devices.setText(
            f"显示适配器：{len(st.get('displays') or [])} 个，活动 {st.get('active', 0)} 个\n"
            + ("\n".join(lines) if lines else "  （未检测到）")
            + f"\n原始曲线快照：{'已有，可恢复' if st.get('has_original') else '尚未创建（首次应用时自动保存）'}"
        )
        self._adl_state.setText(adl_state_text(st))
        self._adl_hint.setVisible(bool(st.get("amd_active")))
        self._status.setText("状态已刷新。")

    # --- 取值 / 应用 ----------------------------------------------------

    def _settings(self) -> engine.ColorSettings:
        channels: dict[str, engine.ChannelValues] = {}
        for group in ("all", "R", "G", "B"):
            channels[group] = engine.ChannelValues(
                brightness=self._sliders[(group, "brightness")].value(),
                contrast=self._sliders[(group, "contrast")].value(),
                gamma=self._sliders[(group, "gamma")].value(),
            )
        return engine.ColorSettings(vibrance=self._sliders[("all", "vibrance")].value(),
                                    channels=channels)

    def _on_neutral(self) -> None:
        for (group, key), slider in self._sliders.items():
            default = next((d for k, _l, _lo, _hi, d in _SLIDERS if k == key), 50)
            slider.setValue(default)
        self._status.setText("已把滑块复位为中性值（尚未写入显示设备，点「应用色彩」才生效）。")

    def _on_apply(self) -> None:
        if not confirm(self, "确认应用色彩",
                       "将向所有活动显示设备写入 Gamma 曲线。\n\n"
                       "首次应用会自动保存原始曲线，之后可随时「恢复原始色彩」。\n"
                       "若屏幕出现异常，直接点「恢复原始色彩」即可。\n\n继续？"):
            return
        self._status.setText("正在应用…")
        run_task(engine.apply, self._on_applied, self._settings(),
                 use_adl=engine.has_amd_active(), on_err=self._on_err)

    def _on_applied(self, result: dict) -> None:
        self._status.setText(result.get("msg", ""))
        if not result.get("ok"):
            self._refresh()

    def _on_restore(self) -> None:
        if not confirm(self, "确认恢复", "把所有显示设备恢复到本工具首次改动前的色彩曲线？"):
            return
        self._status.setText("正在恢复…")
        run_task(engine.restore, self._on_restored, on_err=self._on_err)

    def _on_restored(self, result: dict) -> None:
        self._status.setText(result.get("msg", ""))
        if result.get("ok"):
            self._on_neutral()

    # --- ADL ------------------------------------------------------------

    def _on_pick_bridge(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 amd_color_bridge.dll", "",
                                             "动态库 (*.dll);;所有文件 (*)")
        if not path:
            return
        set_config("color_bridge_dll", path)
        self._status.setText(f"已记录 AMD ADL 桥路径：{path}")
        self._refresh()

    def _on_apply_adl(self) -> None:
        value = self._sliders[("all", "vibrance")].value()
        if not confirm(self, "确认设置 AMD 饱和度",
                       f"将把 AMD 显示适配器的饱和度设为 {value}（驱动级写入，需 ADL 桥）。\n\n继续？",
                       danger=True):
            return
        self._status.setText("正在设置 AMD 饱和度…")
        run_task(engine.apply_amd_saturation, self._on_applied, value, on_err=self._on_err)
