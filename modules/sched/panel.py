"""进程调度（应用调度）页面：亲和性 / 优先级 / IO 优先级 / 内存优先级。

与全仓铁律一致：写进程状态前先 `is_admin()` 校验 + `core/ui.confirm` 二次确认，
并提供「恢复原始设置」路径（改前原值落盘，见 ``engine.saved``）。

为什么用「逻辑处理器按钮网格」而不是输入掩码：让用户直接点核心，选到什么就绑什么，
不必理解位掩码。**但跨处理器组（>64 逻辑线程）时本页拒绝写亲和性**：`logical`
是组内编号（组 0 与组 1 都有「CPU 3」），而唯一的公开回读接口
`GetProcessAffinityMask` 只能给出当前组相对的 64 位掩码——按「读不回来就不许改」
的铁律，这类机器上这一项直接关掉（判定与理由见 `engine.affinity_writable`），
优先级 / I/O / 内存三项不受影响。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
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

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, SectionCard
from . import engine
from . import enforce
from . import presets
from .core_load_widget import PerCoreLoadWidget


class SchedPanel(QWidget):
    """把选中进程限制到指定核心，并调整调度优先级。"""

    def __init__(self, embedded: bool = False):
        super().__init__()
        self._embedded = embedded
        self._threads: list[dict] = []
        self._ccds: list[list[int]] = []
        self._selected: set[int] = set()
        self._core_buttons: dict[int, QPushButton] = {}
        #: 跨处理器组时置 False（亲和性不可靠），优先级三项不受影响
        self._affinity_ok = True
        self._init_ui()
        self._refresh_all()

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
                "应用调度",
                "把指定进程绑定到选定的 CPU 核心，并调整其调度优先级、I/O 优先级与内存优先级。",
            ))

        self._topo = QLabel("正在读取 CPU 拓扑…")
        self._topo.setObjectName("SectionCard")
        self._topo.setWordWrap(True)
        root.addWidget(self._topo)

        root.addWidget(self._build_process_card())
        root.addWidget(self._build_core_card())
        root.addWidget(self._build_priority_card())
        root.addWidget(self._build_tracked_card())

        self._status = QLabel("")
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        root.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _build_process_card(self) -> QFrame:
        box = SectionCard("目标进程")
        v = box.body_layout()

        row = QHBoxLayout()
        self._proc_filter = QLineEdit()
        self._proc_filter.setPlaceholderText("筛选进程名，如 game、delta、valorant")
        self._proc_filter.textChanged.connect(self._render_processes)
        row.addWidget(self._proc_filter, 1)
        refresh = QPushButton("刷新进程列表")
        refresh.clicked.connect(self._refresh_all)
        row.addWidget(refresh)
        v.addLayout(row)

        self._proc_list = QListWidget()
        self._proc_list.setMaximumHeight(180)
        self._proc_list.currentRowChanged.connect(self._on_process_changed)
        v.addWidget(self._proc_list)

        self._proc_state = QLabel("未选择进程。")
        self._proc_state.setObjectName("Mono")
        self._proc_state.setWordWrap(True)
        v.addWidget(self._proc_state)
        return box

    def _build_core_card(self) -> QFrame:
        box = SectionCard("CPU 核心绑定")
        v = box.body_layout()

        hint = QLabel(
            "点击核心卡片切换选中状态（已选=限制到这些核心）。点「全选」恢复为不限制。\n"
            "AMD 平台按 CCD 分组显示（同一 CCD 内共享 L3、跨 CCD 延迟更高）；"
            "Intel 混合架构按能效等级分组并给出「只选性能核」一键方案。\n"
            "逻辑处理器跨处理器组（>64 线程）时本页不提供核心绑定，理由显示在下方。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self._load_chart = PerCoreLoadWidget()
        v.addWidget(self._load_chart)

        self._core_area = QWidget()
        self._core_layout = QGridLayout(self._core_area)
        self._core_layout.setSpacing(8)
        v.addWidget(self._core_area)

        row = QHBoxLayout()
        self._pre_group_btn = QPushButton("只选性能组")
        self._pre_group_btn.clicked.connect(lambda: self._apply_preset(free_first=False))
        self._pre_free0_btn = QPushButton("只选性能组·腾出 CPU 0")
        self._pre_free0_btn.setToolTip("把系统/输入法/音频中断常挤在第 0 号核上的活儿让出来")
        self._pre_free0_btn.clicked.connect(lambda: self._apply_preset(free_first=True))
        all_btn = QPushButton("全选")
        all_btn.clicked.connect(self._select_all_cores)
        none_btn = QPushButton("清空")
        none_btn.clicked.connect(self._clear_cores)
        row.addWidget(self._pre_group_btn)
        row.addWidget(self._pre_free0_btn)
        row.addWidget(all_btn)
        row.addWidget(none_btn)
        row.addStretch(1)
        v.addLayout(row)

        # 预设：存的是「这一组核心 + 三档优先级」，载入只填界面、不写系统
        srow = QHBoxLayout()
        self._preset_pick = QComboBox()
        self._preset_pick.setMinimumWidth(200)
        self._preset_name = QLineEdit()
        self._preset_name.setPlaceholderText("方案名，如：大核·腾0")
        self._preset_name.setMaximumWidth(160)
        self._preset_save_btn = QPushButton("存为方案")
        self._preset_save_btn.clicked.connect(self._save_preset)
        self._preset_load_btn = QPushButton("载入方案")
        self._preset_load_btn.setToolTip("只把选择填回界面；仍要点「应用调度设置」并二次确认才生效")
        self._preset_load_btn.clicked.connect(self._load_preset)
        self._preset_del_btn = QPushButton("删除方案")
        self._preset_del_btn.clicked.connect(self._delete_preset)
        srow.addWidget(QLabel("预设："))
        srow.addWidget(self._preset_pick, 1)
        srow.addWidget(self._preset_name)
        self._preset_overwrite = QCheckBox("覆盖同名")
        srow.addWidget(self._preset_overwrite)
        srow.addWidget(self._preset_save_btn)
        srow.addWidget(self._preset_load_btn)
        srow.addWidget(self._preset_del_btn)
        v.addLayout(srow)

        # 规则：进程名 → 方案，常驻自动套用（判定与执行都在 `enforce.py`，界面只管增删启停）
        rrow = QHBoxLayout()
        self._rule_bind_btn = QPushButton("为当前进程建规则")
        self._rule_bind_btn.setToolTip("把上面选中的进程与下拉里选中的方案绑成规则，"
                                       "之后该进程一出现就自动套用（需管理员）")
        self._rule_bind_btn.clicked.connect(self._bind_rule)
        self._rule_toggle_btn = QPushButton("启用/停用")
        self._rule_toggle_btn.clicked.connect(self._toggle_rule)
        self._rule_del_btn = QPushButton("删除规则")
        self._rule_del_btn.clicked.connect(self._delete_rule)
        rrow.addWidget(self._rule_bind_btn)
        rrow.addWidget(self._rule_toggle_btn)
        rrow.addWidget(self._rule_del_btn)
        rrow.addStretch(1)
        v.addLayout(rrow)
        self._rule_list = QListWidget()
        self._rule_list.setMaximumHeight(96)
        v.addWidget(self._rule_list)
        self._refresh_preset_list()
        self._refresh_rules()
        self._refresh_presets()
        return box

    def _build_priority_card(self) -> QFrame:
        box = SectionCard("调度优先级")
        g = QGridLayout()
        g.setSpacing(10)

        g.addWidget(QLabel("进程优先级"), 0, 0)
        self._prio = QComboBox()
        self._prio.addItem("（不修改）", None)
        for name, value in engine.PRIORITY_CLASSES.items():
            self._prio.addItem(name, value)
        g.addWidget(self._prio, 0, 1)

        g.addWidget(QLabel("I/O 优先级"), 1, 0)
        self._io = QComboBox()
        self._io.addItem("（不修改）", None)
        for name, value in engine.IO_PRIORITY_LEVELS.items():
            self._io.addItem(name, value)
        g.addWidget(self._io, 1, 1)

        g.addWidget(QLabel("内存优先级"), 2, 0)
        self._mem = QComboBox()
        self._mem.addItem("（不修改）", None)
        for name, value in engine.MEMORY_PRIORITY_LEVELS.items():
            self._mem.addItem(name, value)
        g.addWidget(self._mem, 2, 1)

        hint = QLabel(
            "内存优先级决定工作集页面被裁剪的先后：值越低越先被换出。"
            "实测本机不支持「极低(0)」，可选区间为 1–5。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        g.addWidget(hint, 3, 0, 1, 2)

        row = QHBoxLayout()
        apply_btn = QPushButton("应用调度设置")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._on_apply)
        restore_btn = QPushButton("恢复原始设置")
        restore_btn.clicked.connect(self._on_restore)
        row.addWidget(apply_btn)
        row.addWidget(restore_btn)
        row.addStretch(1)
        g.addLayout(row, 4, 0, 1, 2)
        box.add_layout(g)
        return box

    def _build_tracked_card(self) -> QFrame:
        box = SectionCard("本工具改过的进程")
        v = box.body_layout()
        hint = QLabel("这里列出改前原值已落盘的进程，并标注这一条此刻能不能用来恢复："
                      "在运行 / 已退出（设置随进程消失）/ PID 现在属于别人（恢复会被拒绝）。"
                      "判定依据是最近一次读到的进程表；在那之前一律标「未核对」，"
                      "不猜。进程若已退出，恢复也会如实失败而不是假装成功。")
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self._tracked_list = QListWidget()
        self._tracked_list.setMaximumHeight(120)
        v.addWidget(self._tracked_list)
        return box

    # --- 数据刷新 -------------------------------------------------------

    def _refresh_all(self) -> None:
        self._status.setText("正在读取 CPU 拓扑与进程列表…")
        run_task(self._collect, self._on_collected, on_err=self._on_err)

    def _collect(self) -> dict:
        topo = engine.topology(refresh=True)
        return {"topo": topo, "procs": engine.list_processes(), "tracked": engine.tracked()}

    def _on_err(self, tb: str) -> None:
        self._status.setText(f"读取失败：{error_tail(tb)}")

    def _on_collected(self, data: dict) -> None:
        from .usecases import panel_views as pv

        topo = data["topo"]
        self._threads = topo.get("threads") or []
        classes = engine.efficiency_classes(self._threads)
        self._affinity_ok, why = engine.affinity_writable(self._threads)
        self._topo.setText(pv.topo_text(topo, classes, affinity_ok=self._affinity_ok,
                                        why=why))

        self._procs = data["procs"]
        self._ccds = topo.get("ccds") or []
        self._render_processes()
        self._build_core_grid(self._ccds)
        self._refresh_presets()
        self._refresh_preset_list()
        self._render_tracked(data["tracked"])
        self._status.setText(f"已读取 {len(self._procs)} 个进程、{len(self._threads)} 个逻辑处理器。")

    def _render_processes(self) -> None:
        from .usecases import panel_views as pv

        self._proc_list.clear()
        key = self._proc_filter.text().strip()
        for p in pv.filtered_processes(getattr(self, "_procs", []), key):
            item = QListWidgetItem(f"{p['name']}    (PID {p['pid']})")
            item.setData(Qt.ItemDataRole.UserRole, p)
            self._proc_list.addItem(item)

    def _render_tracked(self, tracked: list[dict]) -> None:
        """列出改动前快照，并标注**这一条此刻能不能用来恢复**。

        四态标注（含「未核对」不能偷偷当成「已退出」）在用例层
        ``panel_views.tracked_notes``；那条规则有自己的单测。
        """
        from .usecases import panel_views as pv

        self._tracked_list.clear()
        procs = getattr(self, "_procs", None)          # 最近一次采集到的进程表
        for row in pv.tracked_notes(tracked, procs):
            self._tracked_list.addItem(QListWidgetItem(row["text"]))

    def _build_core_grid(self, ccds: list[list[int]]) -> None:
        while self._core_layout.count():
            item = self._core_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._core_buttons.clear()
        self._selected.clear()
        if not self._threads:
            self._core_layout.addWidget(QLabel("未读取到 CPU 拓扑"), 0, 0)
            return
        _ok, why = engine.affinity_writable(self._threads)
        if not _ok:
            # 不画卡片网格：组 0 与组 1 的「CPU 3」在这套按 logical 建键的网格里
            # 会互相覆盖，画出来就是一张骗人的图。
            lab = QLabel(why)
            lab.setObjectName("SubTitle")
            lab.setWordWrap(True)
            self._core_layout.addWidget(lab, 0, 0, 1, 8)
            return

        groups: list[tuple[str, list[int]]] = []
        if ccds:
            assigned: set[int] = set()
            for i, group in enumerate(ccds):
                groups.append((f"CCD {i}", list(group)))
                assigned.update(group)
            rest = [t["logical"] for t in self._threads if t["logical"] not in assigned]
            if rest:
                groups.append(("其它", rest))
        else:
            classes = engine.efficiency_classes(self._threads)
            if len(classes) < 2:
                groups.append(("逻辑处理器", [t["logical"] for t in self._threads]))
            else:
                top = max(classes)
                for eff in sorted(classes, reverse=True):
                    # 只有"恰好两档"才有公认的性能核/能效核叫法；三档以上
                    # 照实写等级号，不替 Windows 编名字。
                    name = ("性能核" if eff == top else "能效核") if len(classes) == 2 else "核心"
                    groups.append((f"{name}（等级 {eff}）", classes[eff]))

        row = 0
        for label, logicals in groups:
            caption = QLabel(f"{label}（{len(logicals)} 线程）")
            caption.setObjectName("SubTitle")
            self._core_layout.addWidget(caption, row, 0, 1, 8)
            row += 1
            for index, logical in enumerate(logicals):
                thread = next((t for t in self._threads if t["logical"] == logical), None)
                text = f"CPU {logical}"
                if thread and thread.get("is_hyperthread"):
                    text += "\n(HT)"
                btn = QPushButton(text)
                btn.setObjectName("CoreBtn")
                btn.setCheckable(True)
                btn.setMinimumWidth(64)
                btn.toggled.connect(lambda checked, n=logical: self._toggle_core(n, checked))
                self._core_layout.addWidget(btn, row + index // 8, index % 8)
                self._core_buttons[logical] = btn
            row += (len(logicals) + 7) // 8

    def _toggle_core(self, logical: int, checked: bool) -> None:
        if checked:
            self._selected.add(logical)
        else:
            self._selected.discard(logical)
        if hasattr(self, "_load_chart"):
            self._load_chart.set_selected_cores(self._selected)

    def _select_all_cores(self) -> None:
        for logical, btn in self._core_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(True)
            btn.blockSignals(False)
            self._selected.add(logical)
        if hasattr(self, "_load_chart"):
            self._load_chart.set_selected_cores(self._selected)

    def _clear_cores(self) -> None:
        for btn in self._core_buttons.values():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
        self._selected.clear()
        if hasattr(self, "_load_chart"):
            self._load_chart.set_selected_cores(self._selected)

    def _refresh_presets(self) -> None:
        """一键方案的文字与可用性都问引擎要，界面不另算一套分组口径。"""
        label, members = engine.preferred_group(self._threads, self._ccds)
        full = {t["logical"] for t in self._threads}
        useful = bool(members) and set(members) != full
        for btn in (self._pre_group_btn, self._pre_free0_btn):
            btn.setEnabled(self._affinity_ok and useful)
        if not self._affinity_ok:
            tip = "本机逻辑处理器跨处理器组，本页不提供核心绑定（理由见上方拓扑）"
        elif not useful:
            tip = "本机所有逻辑处理器同一组，无需筛选"
        else:
            tip = f"选中{label}的 {len(members)} 个逻辑处理器；腾出 CPU 0 = 再排除 0 号核"
        self._pre_group_btn.setText(f"只选{label}")
        self._pre_free0_btn.setText(f"只选{label}·腾出 CPU 0")
        self._pre_group_btn.setToolTip(tip)
        self._pre_free0_btn.setToolTip(tip)

    def _apply_preset(self, free_first: bool) -> None:
        _label, members = engine.preferred_group(self._threads, self._ccds)
        chosen = [n for n in members if not (free_first and n == 0)]
        if not chosen:
            self._status.setText("这一组只有 CPU 0，腾出它就没有核心可选了。")
            return
        self._clear_cores()
        for n in chosen:
            btn = self._core_buttons.get(n)
            if btn is not None:
                btn.setChecked(True)      # toggled 信号负责同步 _selected，这里不双记账
        picked = len(self._selected)
        if picked != len(chosen):
            # 网格里没有对应卡片 = 界面与拓扑对不上，宁可不选也不能少绑
            self._clear_cores()
            self._status.setText(f"界面里缺 {len(chosen) - picked} 张核心卡片，"
                                 f"已放弃本次筛选（请点「刷新进程列表」重试）。")

    # --- 预设（只填界面，不写系统；写系统仍走「应用调度设置」的二次确认） -----

    def _refresh_preset_list(self) -> None:
        """列出方案，并把**本机不可载入**的标出来（原因放进 tooltip，不吞掉条目）。"""
        keep = self._preset_pick.currentData()
        self._preset_pick.clear()
        for entry in presets.list_presets():
            name = entry.get("name") or ""
            # 拓扑还没读到时**不下"可用"结论**：判据要求的是本机事实，读不到就是判不了
            res = presets.resolve(name, self._threads) if self._threads else None
            ok = bool(res and res.get("ok"))
            msg = res.get("msg", "") if res else "本机拓扑还没读到，无法判断这条方案是否适用"
            self._preset_pick.addItem(f"{name}" if ok else f"{name}（不适用）", name)
            idx = self._preset_pick.count() - 1
            self._preset_pick.setItemData(idx, msg, Qt.ToolTipRole)
            if not ok:
                # 置灰要走 model 的 flags：Qt 里**没有** `Qt.EnabledRole` 这个东西
                # （那是 PyQt 习惯写法，PySide6 直接 AttributeError）
                item = self._preset_pick.model().item(idx)
                if item is not None:
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
        if keep:
            i = self._preset_pick.findData(keep)
            if i >= 0:
                self._preset_pick.setCurrentIndex(i)

    def _save_preset(self) -> None:
        if not self._selected:
            self._status.setText("先选核心（或用上面的「只选…」）再存方案：什么都不选不构成一个方案。")
            return
        res = presets.save_preset(
            self._preset_name.text(),
            logicals=sorted(self._selected),
            priority=self._prio.currentData(),
            io=self._io.currentData(),
            memory=self._mem.currentData(),
            threads=self._threads,
            overwrite=self._preset_overwrite.isChecked())
        self._status.setText(res.get("msg") or "保存未返回结果")
        if res.get("ok"):
            self._preset_name.clear()
            self._refresh_preset_list()

    def _load_preset(self) -> None:
        name = self._preset_pick.currentData()
        if not name:
            self._status.setText("没有可载入的方案。")
            return
        res = presets.resolve(name, self._threads)
        if not res.get("ok"):
            # 指纹不符时**一个核心都不选**：照套旧编号就是 ISS-085 那个绑错核的形状
            self._status.setText(res.get("msg") or "该方案无法载入")
            return
        self._clear_cores()
        for n in res.get("logicals") or []:
            btn = self._core_buttons.get(n)
            if btn is not None:
                btn.setChecked(True)
        for combo, key in ((self._prio, "priority"), (self._io, "io"), (self._mem, "memory")):
            value = res.get(key)
            idx = 0 if value is None else combo.findData(value)
            combo.setCurrentIndex(idx if idx >= 0 else 0)   # 档位在本机不存在 ⇒ 退回"不修改"
        self._status.setText(
            f"已载入方案「{name}」：{len(self._selected)} 个核心 + 三档优先级已填回界面。"
            f"还没改任何进程——要点「应用调度设置」并二次确认才生效。")

    def _delete_preset(self) -> None:
        name = self._preset_pick.currentData()
        if not name:
            self._status.setText("没有可删除的方案。")
            return
        if not confirm(self, "删除调度方案", f"删除方案「{name}」？文件里没有备份，删掉就找不回来。"):
            return
        res = presets.delete_preset(name)
        self._status.setText(res.get("msg") or "删除未返回结果")
        self._refresh_preset_list()
        self._refresh_rules()        # 删方案会留下引用它的规则，列表必须同步反映

    # --- 规则（进程名 → 方案，常驻自动套用） --------------------------------

    def _current_rule(self) -> str:
        item = self._rule_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else ""

    def _refresh_rules(self) -> None:
        keep = self._current_rule()
        self._rule_list.clear()
        for rule in presets.list_rules():
            err = str(rule.get("last_error") or "")
            text = (f"{rule['exe']} → 「{rule.get('preset')}」"
                    f"（{'启用' if rule.get('enabled') else '已停用'}）")
            if err:
                text += f"　上次失败：{err[:70]}"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, rule["exe"])
            self._rule_list.addItem(item)
        if keep:
            for i in range(self._rule_list.count()):
                if self._rule_list.item(i).data(Qt.UserRole) == keep:
                    self._rule_list.setCurrentRow(i)
                    break

    def _bind_rule(self) -> None:
        proc = self._current_process()
        if not proc:
            self._status.setText("先在「目标进程」里选中一个进程，再建规则。")
            return
        preset = self._preset_pick.currentData()
        if not preset:
            self._status.setText("先在上方下拉里选一个已存的方案（没有就先「存为方案」）。")
            return
        res = presets.resolve(preset, self._threads)
        if not res.get("ok"):
            # 绑一个本机用不了的方案 = 造一条每 5 秒失败一次的僵尸规则，当场就拒
            self._status.setText(f"规则没有创建：{res.get('msg')}")
            return
        out = presets.set_rule(proc["name"], preset, enabled=True)
        self._status.setText(out.get("msg") or "建规则未返回结果")
        if out.get("ok"):
            # 轮询线程只在启动时按"有没有规则"判断过一次；不当场补起，
            # 本次新建的第一条规则就要等下次启动才生效
            enforce.start_poller()
            self._refresh_rules()

    def _toggle_rule(self) -> None:
        exe = self._current_rule()
        if not exe:
            self._status.setText("先在规则列表里选中一条规则。")
            return
        current = next((r for r in presets.list_rules() if r["exe"] == exe), None)
        if current is None:
            self._status.setText("这条规则已经不在了。")
            return
        res = presets.set_rule_enabled(exe, not current.get("enabled"))
        self._status.setText(res.get("msg") or "切换未返回结果")
        if res.get("ok") and not current.get("enabled"):
            enforce.start_poller()      # 重新启用 = 让它立刻再有机会生效
        self._refresh_rules()

    def _delete_rule(self) -> None:
        exe = self._current_rule()
        if not exe:
            self._status.setText("先在规则列表里选中一条规则。")
            return
        if not confirm(self, "删除调度规则",
                       f"删除 {exe} 的自动调度规则？已套用出去的改动不会因此回退。"):
            return
        res = presets.delete_rule(exe)
        self._status.setText(res.get("msg") or "删除未返回结果")
        self._refresh_rules()

    # --- 选择 / 应用 ----------------------------------------------------

    def _current_process(self) -> dict | None:
        item = self._proc_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _on_process_changed(self, _row: int) -> None:
        proc = self._current_process()
        if not proc:
            self._proc_state.setText("未选择进程。")
            return
        self._proc_state.setText("正在读取当前状态…")
        run_task(engine.read_state, lambda st, p=proc: self._show_state(p, st),
                 proc["pid"], on_err=self._on_err)

    def _show_state(self, proc: dict, state: dict) -> None:
        if state.get("error"):
            self._proc_state.setText(f"{proc['name']}（PID {proc['pid']}）：{state['error']}")
            return
        mask = state.get("affinity")
        cores = "全部（未限制）" if mask is None else f"{bin(mask).count('1')} 个逻辑处理器"
        self._proc_state.setText(
            f"{proc['name']}（PID {proc['pid']}）\n"
            f"优先级：{engine.label_of(engine.PRIORITY_CLASSES, state.get('priority'))}　"
            f"I/O：{engine.label_of(engine.IO_PRIORITY_LEVELS, state.get('io'))}　"
            f"内存：{engine.label_of(engine.MEMORY_PRIORITY_LEVELS, state.get('memory'))}　"
            f"亲和性：{cores}"
        )

    def _on_apply(self) -> None:
        proc = self._current_process()
        if not proc:
            self._status.setText("请先选择一个目标进程。")
            return
        if not is_admin():
            self._status.setText(admin_msg("修改其它进程的调度设置"))
            return
        logicals = sorted(self._selected) if self._selected else None
        priority = self._prio.currentData()
        io = self._io.currentData()
        memory = self._mem.currentData()
        if logicals is None and priority is None and io is None and memory is None:
            self._status.setText("请至少选择一项要修改的设置（核心绑定或某个优先级）。")
            return
        parts = []
        if logicals is not None:
            parts.append(f"绑定到 {len(logicals)} 个核心")
        if priority is not None:
            parts.append(f"优先级={self._prio.currentText()}")
        if io is not None:
            parts.append(f"I/O={self._io.currentText()}")
        if memory is not None:
            parts.append(f"内存={self._mem.currentText()}")
        if not confirm(self, "确认修改调度设置",
                       f"目标进程：{proc['name']}（PID {proc['pid']}）\n\n" + "\n".join(parts) +
                       "\n\n进程退出后设置自动失效；改前原值会落盘，可点「恢复原始设置」回退。\n\n继续？",
                       danger=True):
            return
        self._status.setText("正在应用…")
        run_task(engine.apply, self._on_applied, proc["pid"],
                 logicals=logicals, priority=priority, io=io, memory=memory,
                 on_err=self._on_err)

    def _on_applied(self, result: dict) -> None:
        self._status.setText(result.get("msg", ""))
        proc = self._current_process()
        if proc:
            self._on_process_changed(0)
        self._render_tracked(engine.tracked())

    def _on_restore(self) -> None:
        proc = self._current_process()
        if not proc:
            self._status.setText("请先选择要恢复的进程。")
            return
        if not is_admin():
            self._status.setText(admin_msg("恢复其它进程的调度设置"))
            return
        if not engine.saved(proc["pid"]):
            self._status.setText(f"{proc['name']} 没有改前快照（未用本工具改过，或已恢复过）。")
            return
        if not confirm(self, "确认恢复", f"把 {proc['name']}（PID {proc['pid']}）恢复到本工具改动前的调度设置？"):
            return
        run_task(engine.restore, self._on_applied, proc["pid"], on_err=self._on_err)
