"""系统服务优化。

采用「分组预设 → 常见服务 → 进阶完整列表」三层结构，避免一上来就把
几百项难懂的服务全部堆给用户。整页置于滚动区内，保证小窗口下不丢失内容：

* 推荐方案分组（tweaks.services.SERVICE_GROUPS）：按使用场景整理，带中文
  说明与风险等级，可整体套用 / 恢复，均可逆。
* 常见服务：识别度高、可单独开关的常用服务，逐项可逆。
* 完整列表：折叠在「进阶」分组里，默认收起，可按名称筛选。

所有修改都通过 Windows 原生 ``sc config`` 完成，需管理员权限。

实现约定
--------
* 写操作（分组套用 / 单项开关）**统一委托** ``tweaks.services`` 后端，
  本页不再自行拼装 ``sc`` 命令 —— 既避免令牌格式不一致，也保证分组与
  单项共用同一份持久化备份。
* 读操作（枚举全部服务）仍直接读注册表：``sc qc`` 需逐服务起子进程，
  数百项时过慢，而注册表读取既快又能拿到同样的 ``Start`` 值。
"""
from __future__ import annotations

import winreg

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import is_admin
from ...core.log import get_logger
from ...core.registry import list_subkeys, read_value
from ...core.ui import confirm, risk_object_name, error_tail
from ...core.taskrun import run_task
from ...core.widgets import PageHeader, SectionCard, StatusPill
from ..tweaks import services as svc_backend

logger = get_logger()

_SERVICES_KEY = r"SYSTEM\CurrentControlSet\Services"
_START_MAP = {0: "引导", 1: "系统", 2: "自动", 3: "手动", 4: "禁用"}
_START_REV = {v: k for k, v in _START_MAP.items()}

# 常见、识别度高、命名一目了然的服务（服务名，显示名，说明）。全为可逆项。
_COMMON = [
    ("SysMain", "超级预读 Superfetch", "常驻内存预读，游戏机可关以释放内存"),
    ("DiagTrack", "诊断跟踪（遥测）", "微软遥测上报，可关以减后台占用与保护隐私"),
    ("WSearch", "Windows 搜索索引", "后台索引磁盘，可关以回收 I/O（影响开始菜单搜索）"),
    ("Spooler", "后台打印服务", "无打印机 / 扫描设备时可关"),
    ("DmwAppPushSvc", "设备管理应用推送", "推送类服务，可关"),
    ("lmhosts", "TCP/IP NetBIOS 辅助", "无老旧 NetBIOS 需求时可禁"),
    ("BITS", "后台智能传输", "后台下载 / 同步任务，可关以减网络占用"),
    ("Fax", "传真服务", "几乎用不到，可安全禁用"),
]

def _set_start(name: str, start: int) -> str:
    """设置服务启动类型，返回可直接展示的中文消息。

    统一委托给 ``tweaks.services`` 后端，原因有两点：
    1) ``sc`` 只接受英文令牌（auto/demand/disabled），而 ``_START_MAP`` 的
       中文值仅用于界面显示，直接拼进命令会报「无效 start= 域」；
    2) 与分组功能共用同一份持久化备份，避免两份备份互不知情。
    """
    return svc_backend.set_start_type(name, start)


def _cur_start(name: str) -> int:
    try:
        val = read_value(winreg.HKEY_LOCAL_MACHINE, f"{_SERVICES_KEY}\\{name}", "Start", 3)
        return int(val)
    except (TypeError, ValueError):
        return 3


def _start_snapshot() -> dict:
    """服务启动类型快照（**只读**）：各类启动方式各有多少个。

    v1.2.72：用来给「禁用/恢复某组服务」配一个前后对照。刻意不按"组内名单"
    逐项对比——组内成员由后端 manifest 管，面板再去读一遍只会两处真相；
    这里用**全局分布**（已禁用/自动/手动各多少）说清"这台机器整体变了多少"，
    比逐条罗列更好读，也不会因为某个服务被系统自动改回而闪烁。
    """
    counts = {"disabled": 0, "auto": 0, "manual": 0}
    try:
        for svc in _enum_services():
            st = svc.get("start")
            if st == 4:
                counts["disabled"] += 1
            elif st == 2:
                counts["auto"] += 1
            else:
                counts["manual"] += 1
    except Exception as exc:  # noqa: BLE001 - 快照失败不该让服务操作本身失败
        logger.warning("服务启动类型快照失败，本次操作将没有前态对照：%s: %s",
                       type(exc).__name__, exc)
        return {}
    return counts


def _enum_services() -> list[dict]:
    out: list[dict] = []
    for name in list_subkeys(winreg.HKEY_LOCAL_MACHINE, _SERVICES_KEY):
        disp = read_value(winreg.HKEY_LOCAL_MACHINE, f"{_SERVICES_KEY}\\{name}", "DisplayName", name)
        out.append({"name": name, "display": str(disp), "start": _cur_start(name)})
    out.sort(key=lambda s: s["name"].lower())
    return out


class _ServiceItem(QListWidgetItem):
    def __init__(self, label: str, svc: dict):
        super().__init__(label)
        self.svc = svc


class ServicesPanel(QWidget):
    def __init__(self, embedded: bool = False):
        super().__init__()
        self._embedded = embedded
        self._services: list[dict] = []
        self._state_labels: dict[str, QLabel] = {}
        self._group_btns: list[QPushButton] = []  # 分组「禁用/恢复」按钮（busy 时禁用）
        self._busy = 0
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(self._apply_filter)
        self._init_ui()
        self._refresh_groups()

    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 10, 8, 10) if self._embedded else outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(14)

        if not self._embedded:
            outer.addWidget(PageHeader(
                "系统服务",
                "分组预设 · 常见服务 · 完整列表（全部可逆，修改通过 sc config 完成，需管理员权限）",
            ))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        if not is_admin():
            tip = QLabel("提示：修改服务需要管理员权限，当前为普通权限，操作会失败，请右键「以管理员身份运行」。")
            tip.setObjectName("Card")
            root.addWidget(tip)

        root.addWidget(self._build_groups())
        root.addWidget(self._build_repairs())
        root.addWidget(self._build_common())
        root.addWidget(self._build_full())

        self._status = QLabel("就绪")
        self._status.setObjectName("SubTitle")
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _build_groups(self) -> QFrame:
        box = SectionCard("推荐方案（按场景，可整体套用 / 恢复 / 查看状态）")
        grid = box.body_layout()
        for name, cfg in svc_backend.SERVICE_GROUPS.items():
            row = QFrame()
            row.setObjectName("TweakRowCard")
            rl = QVBoxLayout(row)
            rl.setContentsMargins(14, 12, 14, 12)
            rl.setSpacing(6)

            head = QHBoxLayout()
            title_lbl = QLabel(name)
            title_lbl.setObjectName("CardTitle")
            head.addWidget(title_lbl)
            head.addWidget(_risk_chip(cfg["risk"]))
            head.addStretch(1)
            state = StatusPill("检测中…", "neutral")
            head.addWidget(state)
            rl.addLayout(head)
            self._state_labels[name] = state

            desc = QLabel(cfg["desc"])
            desc.setObjectName("SubTitle")
            desc.setWordWrap(True)
            rl.addWidget(desc)

            v = QHBoxLayout()
            v.setSpacing(8)
            apply_btn = QPushButton("禁用")
            apply_btn.setObjectName("Primary")
            apply_btn.clicked.connect(lambda _=False, n=name: self._apply_group(n))
            restore_btn = QPushButton("恢复")
            restore_btn.clicked.connect(lambda _=False, n=name: self._restore_group(n))
            v.addWidget(apply_btn)
            v.addWidget(restore_btn)
            v.addStretch(1)
            rl.addLayout(v)
            self._group_btns.extend((apply_btn, restore_btn))
            grid.addWidget(row)
        return box

    def _build_repairs(self) -> QFrame:
        box = SectionCard("系统组件急救（XLST XExtra 服务与网络修复）")
        v = box.body_layout()
        hint = QLabel("针对精简版系统常见缺失：网络托盘服务恢复、摄像头内核流组件恢复、OBS NDI 组播开启。")
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        specs = (
            ("修复网络状态图标", "恢复 NetSetupSvc/Netman/netprofm/NlaSvc/NcbService",
             "恢复网络状态图标服务", "将把 NetSetupSvc、Netman、netprofm、NlaSvc、NcbService 设为按需/自动启动并拉起服务。",
             svc_backend.repair_network_icon_services),
            ("修复摄像头组件", "恢复 swenum 与 ksthunk 内核流服务",
             "修复摄像头流服务", "将把 swenum 与 ksthunk 服务启动类型恢复为按需启动。",
             svc_backend.repair_camera_services),
            ("修复 OBS NDI 组播", "netsh int ip set global mldlevel=all",
             "修复 OBS NDI 组播", "将执行 netsh int ip set global mldlevel=all 以开启组播发现。",
             svc_backend.repair_obs_ndi),
        )
        for text, tip, dlg_title, dlg_body, fn in specs:
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, t=dlg_title, b=dlg_body, f=fn: self._run_repair(t, b, f))
            row.addWidget(btn)
            self._group_btns.append(btn)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _run_repair(self, title: str, body: str, fn) -> None:
        if not is_admin():
            self._status.setText("需管理员权限")
            return
        if not confirm(self, f"确认{title}", body, danger=False):
            return
        if not self._begin_op():
            return
        self._status.setText(f"正在执行：{title}…")

        def on_done(res: dict) -> None:
            self._end_op()
            self._status.setText(res.get("msg", "完成"))

        def on_err(e: str) -> None:
            self._end_op()
            self._status.setText(f"失败：{error_tail(e)}")

        run_task(fn, on_done, on_err=on_err)

    def _build_common(self) -> QFrame:
        box = SectionCard("常见服务（单独开关，可逆）")
        cv = box.body_layout()
        for svc, disp, desc in _COMMON:
            chk = QCheckBox(f"{disp}  —  {desc}")
            chk.setToolTip(f"服务名：{svc}")
            chk.setChecked(_cur_start(svc) == 4)
            chk.toggled.connect(
                lambda checked, s=svc, cb=chk: self._on_opt_toggle(s, checked, cb))
            cv.addWidget(chk)
        return box

    def _build_full(self) -> QFrame:
        box = SectionCard("完整服务列表（进阶）")
        self._full_toggle = QCheckBox("展开全部系统服务（进阶筛选）")
        self._full_toggle.setChecked(False)
        self._full_toggle.toggled.connect(self._on_full_toggled)
        box.add_header_widget(self._full_toggle)
        self._full_box = box
        fv = box.body_layout()
        self._full_hint = QLabel("勾选右上角开关以展开数百项服务的完整列表，可按名称筛选。")
        self._full_hint.setObjectName("SubTitle")
        fv.addWidget(self._full_hint)

        self._filter = QLineEdit()
        self._filter.setPlaceholderText("按服务名筛选…")
        self._filter.textChanged.connect(lambda _t: self._filter_timer.start())
        fv.addWidget(self._filter)

        self._list = QListWidget()
        self._list.setMinimumHeight(200)
        self._list.itemClicked.connect(self._on_pick)
        fv.addWidget(self._list)

        dh = QHBoxLayout()
        dh.addWidget(QLabel("启动类型"))
        self._start_combo = QComboBox()
        self._start_combo.addItems(list(_START_MAP.values()))
        dh.addWidget(self._start_combo)
        self._apply_btn = QPushButton("应用到选中服务")
        self._apply_btn.setObjectName("Primary")
        self._apply_btn.clicked.connect(self._apply_selected)
        dh.addWidget(self._apply_btn)
        dh.addStretch(1)
        fv.addLayout(dh)

        for w in (self._filter, self._list, self._start_combo, self._apply_btn):
            w.setVisible(False)
        return box

    # --- 分组预设 ---------------------------------------------------------

    def _refresh_groups(self) -> None:
        def work():
            return svc_backend.get_group_states()

        run_task(
            work,
            self._on_group_states,
            on_err=lambda e: self._status.setText(f"读取分组状态失败：{error_tail(e)}"),
        )

    def _on_group_states(self, states: dict) -> None:
        for name, label in self._state_labels.items():
            st = states.get(name, {})
            label.setText(self._state_text(st))
        self._status.setText("已读取服务分组状态")

    @staticmethod
    def _state_text(st: dict) -> str:
        total = st.get("total", 0)
        if total == 0:
            return "无此类服务"
        disabled = st.get("disabled", 0)
        return f"{disabled}/{total} 已禁用"

    def _begin_op(self) -> bool:
        """进入操作期：已有操作在跑时拒绝；否则禁用全部分组操作按钮。"""
        if self._busy > 0:
            self._status.setText("上一项操作仍在进行，请稍候…")
            return False
        self._busy = 1
        for b in self._group_btns:
            b.setEnabled(False)
        self._apply_btn.setEnabled(False)
        return True

    def _end_op(self) -> None:
        self._busy = 0
        for b in self._group_btns:
            b.setEnabled(True)
        self._apply_btn.setEnabled(True)

    def _apply_group(self, name: str) -> None:
        if not is_admin():
            self._status.setText("需管理员权限")
            return
        if not self._begin_op():
            return
        self._status.setText(f"正在禁用 {name}…")

        def work(n=name):
            before = _start_snapshot()          # v1.2.72 对照用
            # 经 F6 管线（全有或全无 + 失败逆序回滚），替代旧的直调 apply_group()。
            # admin_ok=True：上面 308 行已做过 is_admin() 门。
            # confirm=lambda: True：本面板**没有**确认弹窗（旧路径也不需要），
            # 注入 True 即「按钮点击即确认」，保持默认行为不变（不新增弹窗）。
            # 注：切过来会新增审计记录（旧 apply_group 不经 WriteTxn）—— 已在补丁说明声明。
            r = svc_backend.run_group_operation(n, admin_ok=True, confirm=lambda: True)
            return r, before, _start_snapshot()

        def on_done(payload) -> None:
            self._end_op()
            r, before, after = payload
            from ..dashboard.system import format_contrast

            text = format_contrast(before, after, [
                ("disabled", "已禁用服务数（台）", lambda v: f"{v}"),
                ("auto", "自动启动服务数（台）", lambda v: f"{v}"),
            ])
            self._status.setText(r.get("msg", "") + ("\n" + text if text else ""))
            self._status.setWordWrap(True)
            self._refresh_groups()

        def on_error(e: str) -> None:
            self._end_op()
            self._status.setText(f"失败：{error_tail(e)}")

        run_task(work, on_done, on_err=on_error)

    def _restore_group(self, name: str) -> None:
        if not is_admin():
            self._status.setText("需管理员权限")
            return
        if not self._begin_op():
            return
        self._status.setText(f"正在恢复 {name}…")

        def work(n=name):
            before = _start_snapshot()          # v1.2.72 对照用
            r = svc_backend.restore_group(n)
            return r, before, _start_snapshot()

        def on_done(payload) -> None:
            self._end_op()
            r, before, after = payload
            from ..dashboard.system import format_contrast

            text = format_contrast(before, after, [
                ("disabled", "已禁用服务数（台）", lambda v: f"{v}"),
                ("auto", "自动启动服务数（台）", lambda v: f"{v}"),
            ])
            self._status.setText(r.get("msg", "") + ("\n" + text if text else ""))
            self._status.setWordWrap(True)
            self._refresh_groups()

        def on_error(e: str) -> None:
            self._end_op()
            self._status.setText(f"失败：{error_tail(e)}")

        run_task(work, on_done, on_err=on_error)

    # --- 常见服务单项 -----------------------------------------------------

    def _on_opt_toggle(self, svc: str, on: bool, chk: QCheckBox | None = None) -> None:
        if not is_admin():
            self._status.setText("需管理员权限")
            if chk is not None:
                chk.blockSignals(True)
                chk.setChecked(not on)
                chk.blockSignals(False)
            return
        if not self._begin_op():
            if chk is not None:
                chk.blockSignals(True)
                chk.setChecked(not on)
                chk.blockSignals(False)
            return

        def work(s=svc, o=on):
            # v1.2.72：单项开关也给前后对照（读回该服务自己的启动类型）
            before = {"start": _cur_start(s)}
            if o:
                # 原始值持久化到共享备份 —— 旧实现存于内存字典，重启后即丢失，
                # 会导致单项服务再也无法通过本工具还原。
                svc_backend.save_individual_original(s)
                msg = _set_start(s, 4)
            else:
                msg = svc_backend.restore_individual(s)
            return msg, before, {"start": _cur_start(s)}

        def on_done(payload) -> None:
            self._end_op()
            msg, before, after = payload
            from ..dashboard.system import format_contrast

            text = format_contrast(
                before, after,
                [("start", f"{svc} 启动类型", lambda v: _START_MAP.get(v, "手动"))],
            )
            self._status.setText(str(msg) + ("\n" + text if text else ""))
            self._status.setWordWrap(True)

        def on_error(e: str) -> None:
            self._end_op()
            self._status.setText("失败：" + error_tail(e))

        run_task(work, on_done, on_err=on_error)

    # --- 完整列表（进阶） ------------------------------------------------

    def _on_full_toggled(self, checked: bool) -> None:
        self._filter.setVisible(checked)
        self._list.setVisible(checked)
        self._start_combo.setVisible(checked)
        self._apply_btn.setVisible(checked)
        if checked and not self._services:
            self._refresh_full()
        self._full_hint.setText("在下面按名称找服务并调整启动类型（可逆）。" if checked else "勾选此项以展开完整列表。")

    def _refresh_full(self) -> None:
        self._status.setText("正在枚举全部服务…")
        run_task(
            _enum_services,
            self._on_enum,
            on_err=lambda e: self._status.setText(f"枚举失败：{error_tail(e)}"),
        )

    def _on_enum(self, services: list[dict]) -> None:
        self._services = services
        self._list.clear()
        if not services:
            # 空态占位：枚举结果为空时明确提示
            self._list.addItem(QListWidgetItem("（未检测到系统服务）"))
            self._status.setText("共 0 项服务")
            return
        for s in services:
            label = f"{s['name']}  [{_START_MAP.get(s['start'], '手动')}]  {s['display']}"
            self._list.addItem(_ServiceItem(label, s))
        self._status.setText(f"共 {len(services)} 项服务")

    def _apply_filter(self) -> None:
        text = self._filter.text().strip().lower()
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.setHidden(text not in item.text().lower())

    def _on_pick(self, item: QListWidgetItem) -> None:
        if not isinstance(item, _ServiceItem):
            return
        svc = item.svc
        self._start_combo.setCurrentText(_START_MAP.get(svc["start"], "手动"))
        self._status.setText(f"选中：{svc['name']}（{svc['display']}）当前「{_START_MAP.get(svc['start'], '手动')}」")

    def _apply_selected(self) -> None:
        if not is_admin():
            self._status.setText("需管理员权限")
            return
        item = self._list.currentItem()
        if item is None or not isinstance(item, _ServiceItem):
            self._status.setText("请先选择一项")
            return
        svc = item.svc
        start = _START_REV.get(self._start_combo.currentText(), 3)
        if not self._begin_op():
            return
        self._status.setText(f"正在设置 {svc['name']} 启动类型…")

        def work(n=svc["name"], s=start):
            return _set_start(n, s)

        def on_done(msg) -> None:
            self._end_op()
            self._status.setText(str(msg))
            self._refresh_full()

        def on_error(e: str) -> None:
            self._end_op()
            self._status.setText("失败：" + error_tail(e))

        run_task(work, on_done, on_err=on_error)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_groups()


def _risk_chip(risk: str) -> QLabel:
    chip = QLabel(risk)
    # 兜底 RiskLow：服务分组数据当前仅含 中/高风险，保持历史语义不变。
    chip.setObjectName(risk_object_name(risk, default="RiskLow"))
    return chip