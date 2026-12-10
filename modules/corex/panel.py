# -*- coding: utf-8 -*-
"""核心调度台（第 15 页）：按**意图**选核 → 预览编译 → 显式应用 → 快照恢复。

与「应用调度」那一页的分工是刻意的，两边不抄对方的逻辑：
- 「应用调度」= 按编号点核（面板摊出一串核，引擎照编号写掩码）；
- 本页 = 按意图（开关集合）：编译交给 `compiler.compile_intent`，**读侧口径交给
  `planner`** —— 也就是命令行 `--sched-plan` 用的同一份门面。界面自己再算一遍
  "这次会绑到几个核"就是第二份口径（同 ISS-150/156/166/168 那条病：一份事实散成多份，
  迟早对不上）。

三条不让的规矩
------------
1. **写入前 `is_admin()` + `confirm(danger=True)`**，而确认文案里写的是**编译产物本人**
   （几个核、哪个掩码、软绑还是硬掩码），不是界面的复述。
2. **主线程定核只在这一次点击里发生**：不进 `enforce.tick`、不进场景档、不进一键优化
   （判据 `TestAutoPathsStayClean` 钉着）。`threads.pin_main_thread` 的 `protected`
   参数**没有默认值**，所以本页必须显式传 `enforce.PROTECTED` —— 漏传是 TypeError，
   不是"顺便什么进程都能钉"。
3. **快照清单要核对存活**：进程已经退出的线程记录没有恢复价值，留着只会让
   "还有 N 条待恢复"这个读数说谎（ISS-092 同族），所以这里有
   `threads.prune_dead_threads` 的按钮，枚举不可信时它一条都不删。
4. **保留域是全机动作**（S5 路线②）：它改的是"除保护名单外每一个进程"的允许集合，
   所以它**不要求选目标进程**（那会误导成"只影响选中的那一个"），也不进任何自动路径。
   施加前必须先看「预览保留域」算出的那份计划 —— 确认框里的进程数与核数就是下发的那份
   （ISS-182 的同一条要求）。退出/崩溃后这套记录靠「解除保留域」收，
   且 **pid 被复用的那条一律不写**（引擎侧用同一份 `snapshot_is_stale` 口径）。
"""
from __future__ import annotations

import time

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.widgets import FlowLayout, PageHeader, SectionCard, StatusPill
from ..sched.msi_panel import MsiPanel
from ..sched.panel import SchedPanel
from ...core.ui import confirm, error_tail
from ..sched import engine, enforce, planner, reserve, threads

_SNAP_LINES = 10

#: 保留域确认框里最多列几个"会被跳过"的样本：全列出来会把框撑成一堵墙，
#: 一个都不列又等于"没告诉你会跳过谁"（ISS-093 那条"合并成一个说法"）。
_RESERVE_SAMPLE = 4


def prune_both() -> dict:
    """一次点击清两个存储（线程级 + 保留域）。

    为什么合成一个按钮：「清理已退出」对用户是**一件事**（把没用的记录收掉）。
    分成两个按钮就会有人只点一个，剩下那一半继续把"还有 N 条待恢复"这个读数抬高
    （ISS-091/092 那条病的又一个入口）。
    """
    thread = threads.prune_dead_threads()
    res = reserve.prune_dead_reserved()
    return {"deleted": int(thread.get("deleted", 0)) + int(res.get("deleted", 0)),
            "kept": int(thread.get("kept", 0)) + int(res.get("kept", 0)),
            "thread": thread, "reserve": res}

logger = get_logger()


def _same_artifact(got, plan: dict) -> bool:
    """重算出来的产物与预览那份**是不是同一份**（编号、软绑与否、掩码三项全等）。

    只比 `logicals` 不够：`soft` 决定执行器走哪条写路径，`mask` 是硬掩码那条真正下发的值。
    任何一项缺失或类型不对都算不一致 —— 这里不许抛，因为它是"能不能写"的闸门，
    闸门自己被 TypeError 打死就等于没有闸门。
    """
    want = [int(n) for n in (plan.get("logicals") or [])]
    if not want:
        return False          # 空集合永远不算"与预览一致"：一份都不绑不是一次应用
    got_log = [int(n) for n in (getattr(got, "logicals", ()) or [])]
    got_mask = getattr(got, "mask", None)
    want_mask = plan.get("mask", None)
    if not isinstance(got_mask, int) or not isinstance(want_mask, int):
        return False
    return (got_log == want
            and bool(getattr(got, "soft", None)) == bool(plan.get("soft"))
            and got_mask == want_mask)


class CorexPanel(QWidget):
    """意图编译预览 + 应用（硬掩码/软绑）+ 主线程定核 + 两侧快照。"""

    def __init__(self, parent: QWidget | None = None, *, embedded: bool = False) -> None:
        super().__init__(parent)
        self._embedded = embedded
        self._plan: dict = {}
        #: 「预览保留域」算出的那份计划。施加时只认这一份（同 ISS-182 的同源要求），
        #: 所以它在 __init__ 里就存在，而不是靠 getattr 的隐式默认。
        self._reserve_plan: dict = {}
        self._procs: list[dict] = []
        self._jitter_baseline: float | None = None
        self._build_ui()
        self._reload_targets()
        self._reload_processes()
        self._refresh_snapshots()
        self._set_status("选一个场景向导或 V1-V9 方案点「预览编译」；写入前会二次确认，改前原值落盘可回退。")

    # ---------------------------------------------------------------- 界面
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        if self._embedded:
            outer.setContentsMargins(0, 8, 0, 0)
            outer.setSpacing(10)
        else:
            outer.setContentsMargins(24, 20, 24, 20)
            outer.setSpacing(14)
            outer.addWidget(PageHeader(
                "核心调度台 · CoreX",
                "FlexCore V1–V9 全模式调度 · 动态核心隔离（保留域） · 进程亲和性与优先级规则；写入前二次确认，改前原值落盘可回退。",
            ))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(6, 12, 6, 12)
        root.setSpacing(14)

        # 卡片 0：场景向导与调度延迟对比基准（对照 Process Lasso / LatencyMon）
        c_wiz = SectionCard(
            "0. 智能调度向导与实时响应基准（新手推荐）",
            "不用背 V1-V9 术语：按你的使用场景一键推荐选核方案并实时测量定时器唤醒抖动。",
        )
        self._jitter_pill = StatusPill("未测延迟", "neutral")
        c_wiz.add_header_widget(self._jitter_pill)
        vw = c_wiz.body_layout()
        w_flow = FlowLayout(spacing=8)
        for label, key_hints, tip in (
            ("竞技 FPS 低延迟向导", ("esports", "gaming", "fps", "性能", "v1"), "避开中断首核与小核，优先绑定高速物理核"),
            ("3A 单机稳帧向导", ("single", "balanced", "game", "大核"), "屏蔽节能杂项占用，降低帧时间突刺"),
            ("直播 / 多开隔离向导", ("stream", "isolat", "保留", "后台"), "把游戏主进程与推流/后台应用隔离开核心域"),
        ):
            wb = QPushButton(label)
            wb.setObjectName("CompactBtn")
            wb.setToolTip(tip)
            wb.clicked.connect(lambda _=False, hints=key_hints: self._apply_wizard_hint(hints))
            w_flow.addWidget(wb)
        self._btn_jitter = QPushButton("实测调度唤醒抖动")
        self._btn_jitter.setObjectName("CompactPrimary")
        self._btn_jitter.clicked.connect(self._measure_dispatch_jitter)
        w_flow.addWidget(self._btn_jitter)
        vw.addLayout(w_flow)
        self._jitter_lbl = QLabel("提示：先点「实测调度唤醒抖动」记下基线，再应用向导或绑核方案后二次复测对比。")
        self._jitter_lbl.setObjectName("SubTitle")
        self._jitter_lbl.setWordWrap(True)
        vw.addWidget(self._jitter_lbl)
        root.addWidget(c_wiz)

        # 卡片 1：V1-V9 调度模式与意图编译
        c_plan = SectionCard("1. V1–V9 调度模式与意图编译")
        v1 = c_plan.body_layout()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("方案"))
        self._target = QComboBox()
        self._target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._target.setMinimumContentsLength(14)
        row.addWidget(self._target, 1)
        self._btn_preview = QPushButton("预览编译")
        self._btn_preview.setObjectName("Primary")
        self._btn_preview.clicked.connect(self._on_preview)
        row.addWidget(self._btn_preview)
        self._btn_targets = QPushButton("刷新方案")
        self._btn_targets.clicked.connect(self._reload_targets)
        row.addWidget(self._btn_targets)
        v1.addLayout(row)

        self._preview = QPlainTextEdit()
        self._preview.setObjectName("Mono")
        self._preview.setReadOnly(True)
        self._preview.setMaximumHeight(110)
        self._preview.setPlaceholderText("尚未预览编译 — 可点击上方场景向导，或选好方案后点「预览编译」查看核心拓扑分配。")
        v1.addWidget(self._preview)
        root.addWidget(c_plan)

        # 卡片 2：进程与主线程定核
        c_proc = SectionCard("2. 目标进程与主线程定核")
        v2 = c_proc.body_layout()
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("目标进程"))
        self._proc = QComboBox()
        self._proc.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._proc.setMinimumContentsLength(14)
        row2.addWidget(self._proc, 1)
        self._btn_procs = QPushButton("刷新进程")
        self._btn_procs.clicked.connect(self._reload_processes)
        row2.addWidget(self._btn_procs)
        v2.addLayout(row2)

        row3 = FlowLayout(spacing=8)
        self._btn_apply = QPushButton("应用意图")
        self._btn_apply.setObjectName("Primary")
        self._btn_apply.clicked.connect(self._on_apply)
        row3.addWidget(self._btn_apply)
        self._btn_pin = QPushButton("钉住主线程")
        self._btn_pin.clicked.connect(self._on_pin)
        row3.addWidget(self._btn_pin)
        self._btn_unpin = QPushButton("恢复主线程")
        self._btn_unpin.clicked.connect(self._on_restore_thread)
        row3.addWidget(self._btn_unpin)
        self._btn_restore = QPushButton("恢复进程设置")
        self._btn_restore.clicked.connect(self._on_restore_proc)
        row3.addWidget(self._btn_restore)
        v2.addLayout(row3)
        root.addWidget(c_proc)

        # 卡片 3：动态核心隔离（保留域）与改动前快照
        c_res = SectionCard("3. 动态核心隔离（保留域）与快照回退")
        v3 = c_res.body_layout()

        row5 = FlowLayout(spacing=8)
        self._btn_res_preview = QPushButton("预览保留域")
        self._btn_res_preview.clicked.connect(self._on_reserve_preview)
        row5.addWidget(self._btn_res_preview)
        self._btn_res_apply = QPushButton("施加保留域")
        self._btn_res_apply.clicked.connect(self._on_reserve_apply)
        row5.addWidget(self._btn_res_apply)
        self._btn_res_release = QPushButton("解除保留域")
        self._btn_res_release.clicked.connect(self._on_reserve_release)
        row5.addWidget(self._btn_res_release)
        v3.addLayout(row5)

        row4 = QHBoxLayout()
        row4.setSpacing(8)
        row4.addWidget(QLabel("改动前快照"))
        self._btn_snap = QPushButton("刷新快照")
        self._btn_snap.clicked.connect(self._refresh_snapshots)
        row4.addWidget(self._btn_snap)
        self._btn_prune = QPushButton("清理已退出")
        self._btn_prune.clicked.connect(self._on_prune)
        row4.addWidget(self._btn_prune)
        row4.addStretch(1)
        v3.addLayout(row4)

        self._snap = QPlainTextEdit()
        self._snap.setObjectName("Mono")
        self._snap.setReadOnly(True)
        self._snap.setMaximumHeight(110)
        self._snap.setPlaceholderText("暂无进行中的调度快照：只有施加了调度/保留域后才会在此列出可逆快照。")
        v3.addWidget(self._snap)
        root.addWidget(c_res)

        self._status = QLabel("")
        self._status.setObjectName("SubTitle")
        self._status.setWordWrap(True)
        self._status.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        root.addWidget(self._status)
        root.addStretch(1)

        scroll.setWidget(content)
        self._tabs = QTabWidget()
        self._tabs.addTab(scroll, "智能调度 (V1-V9 & 隔离)")
        self._sched_panel = SchedPanel(embedded=True)
        self._tabs.addTab(self._sched_panel, "进程绑核与规则")
        self._msi_panel = MsiPanel(embedded=True)
        self._tabs.addTab(self._msi_panel, "设备 MSI 中断")
        outer.addWidget(self._tabs, 1)

    def select_tab_by_key(self, key: str) -> None:
        k = (key or "").strip().lower()
        if k in ("rules", "sched"):
            self._tabs.setCurrentIndex(1)
        elif k == "msi":
            self._tabs.setCurrentIndex(2)
        else:
            self._tabs.setCurrentIndex(0)

    def _apply_wizard_hint(self, hints: tuple[str, ...]) -> None:
        count = self._target.count()
        matched_idx = 0
        for i in range(count):
            text = self._target.itemText(i).lower()
            if any(h in text for h in hints):
                matched_idx = i
                break
        if count > 0:
            self._target.setCurrentIndex(matched_idx)
            self._on_preview()
            self._set_status(f"向导已选中推荐方案「{self._target.currentText()}」并完成预览编译，确认后可选择目标进程点击「应用意图」。")

    def _measure_dispatch_jitter(self) -> None:
        self._btn_jitter.setEnabled(False)
        self._jitter_pill.set_status("测算中…", "accent")

        def work():
            deltas: list[float] = []
            target = 0.002
            for _ in range(40):
                t0 = time.perf_counter()
                time.sleep(target)
                dt = (time.perf_counter() - t0 - target) * 1000.0
                deltas.append(max(0.0, dt))
            deltas.sort()
            avg_ms = sum(deltas) / len(deltas)
            p95_ms = deltas[int(len(deltas) * 0.95)]
            return {"avg": avg_ms, "p95": p95_ms}

        def done(res: dict) -> None:
            self._btn_jitter.setEnabled(True)
            avg_ms = float(res.get("avg", 0.0))
            p95_ms = float(res.get("p95", 0.0))
            if self._jitter_baseline is None:
                self._jitter_baseline = avg_ms
                self._jitter_lbl.setText(
                    f"已记录基线：平均调度漂移 {avg_ms:.2f} ms ｜ P95 峰值 {p95_ms:.2f} ms（应用调度或高定时精度后再测一次即可看对比）。"
                )
            else:
                diff = self._jitter_baseline - avg_ms
                trend = f"降低 {diff:.2f} ms" if diff >= 0 else f"上升 {-diff:.2f} ms"
                self._jitter_lbl.setText(
                    f"对比基线 ({self._jitter_baseline:.2f} ms) → 当前 {avg_ms:.2f} ms（{trend}）｜ P95 峰值 {p95_ms:.2f} ms。"
                )
            tone = "ok" if avg_ms < 2.0 else ("warn" if avg_ms < 8.0 else "danger")
            self._jitter_pill.set_status(f"抖动 {avg_ms:.2f} ms", tone)

        def err(tb: str) -> None:
            self._btn_jitter.setEnabled(True)
            self._jitter_pill.set_status("测算失败", "warn")
            self._set_status("测算调度抖动失败：" + error_tail(tb))

        run_task(work, done, on_err=err)

    def _set_status(self, text: str) -> None:
        self._status.setText(text)

    # ---------------------------------------------------------------- 取数
    def _reload_targets(self) -> None:
        current = self._target.currentData()
        self._target.clear()
        try:
            rows = planner.available()
        except Exception as exc:  # noqa: BLE001 - 拓扑读不到时界面不许崩
            # 留痕是必须的：只把异常变成一行状态文字，用户看得到、日志里没有，
            # 下一轮"为什么这页永远是空的"就没有任何证据可查（R3 的口径）。
            logger.warning("核心调度台读方案失败：%s: %s", type(exc).__name__, exc)
            self._set_status(f"读不到可编译方案：{type(exc).__name__}: {exc}")
            return
        for row in rows:
            self._target.addItem(f"[{row['source']}] {row['name']}", row['name'])
        if current:
            idx = self._target.findData(current)
            if idx >= 0:
                self._target.setCurrentIndex(idx)
        self._preview.setPlainText("（还没编译）" if rows else "本机读不到 CPU 拓扑")

    def _reload_processes(self) -> None:
        try:
            self._procs = engine.list_processes()
        except OSError as exc:
            self._set_status(f"进程列表读不到：{exc}")
            return
        self._proc.clear()
        for item in self._procs[:400]:
            self._proc.addItem(f"{item['name']}（PID {item['pid']}）", item['pid'])

    def _current_pid(self) -> int | None:
        pid = self._proc.currentData()
        return int(pid) if isinstance(pid, int) else None

    def _current_process(self) -> dict | None:
        pid = self._current_pid()
        if pid is None:
            return None
        return next((p for p in self._procs if int(p['pid']) == pid), None)

    def _refresh_snapshots(self) -> None:
        lines = []
        try:
            procs = engine.tracked()
        except Exception as exc:  # noqa: BLE001
            logger.warning("核心调度台读进程快照失败：%s: %s", type(exc).__name__, exc)
            procs = []
            lines.append(f"进程快照读不到：{type(exc).__name__}: {exc}")
        for entry in procs[:_SNAP_LINES]:
            lines.append(f"进程 pid={entry.get('pid')} {entry.get('name') or ''} "
                         f"phase={entry.get('phase') or '—'}")
        try:
            for entry in threads.tracked_threads()[:_SNAP_LINES]:
                lines.append(f"线程 tid={entry.get('tid')} pid={entry.get('pid')} "
                             f"phase={entry.get('phase')} logical={entry.get('logical')}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("核心调度台读线程快照失败：%s: %s", type(exc).__name__, exc)
            lines.append(f"线程快照读不到：{type(exc).__name__}: {exc}")
        # 第三类：保留域。它的记录是"哪些进程各自被摘了哪几个核"，不列出来就等于
        # 让"还有多少东西没解除"这个读数说谎（ISS-091/092 同族）。
        try:
            tracked = reserve.tracked_reserved()
            for entry in tracked[:_SNAP_LINES]:
                lines.append(f"保留域 pid={entry.get('pid')} {entry.get('name') or ''} "
                             f"phase={entry.get('phase')} 摘掉={entry.get('reserved')}")
            if len(tracked) > _SNAP_LINES:
                lines.append(f"……保留域还有 {len(tracked) - _SNAP_LINES} 条")
        except Exception as exc:  # noqa: BLE001
            logger.warning("核心调度台读保留域快照失败：%s: %s", type(exc).__name__, exc)
            lines.append(f"保留域快照读不到：{type(exc).__name__}: {exc}")
        self._snap.setPlainText("\n".join(lines) or "没有本工具留下的改动前快照")

    # ---------------------------------------------------------------- 预览
    def _on_preview(self) -> None:
        name = str(self._target.currentData() or "")
        self._set_status("正在编译…")
        run_task(planner.plan, self._on_previewed, name=name)

    def _on_previewed(self, result: dict) -> None:
        self._plan = result if isinstance(result, dict) else {}
        ok = bool(self._plan.get("ok"))
        lines = [self._plan.get("msg", "")]
        extra = self._plan
        if "logicals" in extra:
            logicals = list(extra.get("logicals") or [])
            lines.append(f"来源：{extra.get('source')}；开关：{extra.get('flags') or '（无）'}")
            lines.append(f"逻辑处理器 {len(logicals)} 个：{logicals}")
            lines.append(f"掩码 {extra.get('mask_hex')}；CPU Set 标识 {extra.get('cpu_set_ids') or '—'}")
            lines.append("方式：" + ("软绑（CPU Set，可被系统再平衡）" if extra.get("soft")
                                     else "硬掩码（锁死允许集合）"))
            if extra.get("main_thread"):
                lines.append("这条意图要求主线程定核：用「钉住主线程」单独执行（本页不自动连带做）")
            for reason in list(extra.get("reasons") or [])[:4]:
                lines.append(f"依据：{reason}")
            if not extra.get("cpuset_lookup_ok", True) and extra.get("soft"):
                lines.append("⚠ 本机查不到某个编号的 CPU Set 标识 ⇒ 软绑会被引擎拒绝")
        elif extra.get("items") is not None:
            for item in list(extra.get("items") or [])[:_SNAP_LINES]:
                lines.append(f"[{item.get('source')}] {item.get('name')}")
        self._preview.setPlainText("\n".join(lines))
        self._set_status(("编译预览就绪：" if ok else "拒绝编译：")
                         + str(self._plan.get("msg", "")))

    # ---------------------------------------------------------------- 写入
    def _guard(self, action: str) -> dict | None:
        proc = self._current_process()
        if proc is None:
            self._set_status("请先在「目标进程」里选一个进程。")
            return None
        if not is_admin():
            self._set_status(admin_msg(action))
            return None
        return proc

    def _confirm(self, title: str, proc: dict, extra: str) -> bool:
        return confirm(
            self, title,
            f"目标进程：{proc['name']}（PID {proc['pid']}）\n\n{extra}\n\n"
            f"进程退出后设置自动失效；改前原值会落盘，可用本页或「应用调度」页回退。\n\n继续？",
            danger=True)

    def _on_apply(self) -> None:
        plan = self._plan
        if not plan.get("ok") or "logicals" not in plan:
            self._set_status("先点「预览编译」并等它给出可用结果 —— 没编译过就不写。")
            return
        proc = self._guard("修改其它进程的调度设置")
        if proc is None:
            return
        logicals = [int(n) for n in plan.get("logicals") or []]
        soft = bool(plan.get("soft"))
        how = "软绑（进程 CPU Set 集合）" if soft else "硬掩码亲和性"
        if not self._confirm("确认按意图应用", proc,
                             f"方式：{how}\n核数：{len(logicals)} 个 → {logicals}\n"
                             f"掩码：{plan.get('mask_hex')}\n方案：{plan.get('source')} "
                             f"{plan.get('name') or self._target.currentText()}"):
            return
        self._set_status("正在应用…")
        if soft or plan.get("source") in ("内置", "临时"):
            # ⚠ 确认文案是**预览**那份产物，而下发的是此刻重算的那份 —— 两次编译之间
            # 拓扑若变了（或这条来源根本重算不出来，例如"预设 + 软绑"：`compiled()`
            # 只认内置与临时开关），就是"界面说 7 个核、真下发另一份掩码"。
            # 所以这里比对产物本人：**一致才下发**；不一致时只有"硬掩码 + 预览那份编号"
            # 可以退回 `engine.apply`（它写的仍是文案里列出的那些核），软绑一律拒绝。
            got = planner.compiled(str(plan.get("name") or ""),
                                   flags_text=",".join(plan.get("flags") or []))
            if got is not None and _same_artifact(got, plan):
                run_task(engine.apply_compiled, self._on_applied, proc["pid"], got)
            elif soft:
                self._set_status(
                    "拒绝写入：这条软绑方案在应用时重算不出与预览一致的产物"
                    "（预设的软绑属于此类）。请改用内置意图重新预览，"
                    "或到「应用调度」页按编号应用（那是硬掩码，本页面不冒充软绑）。")
            else:
                run_task(engine.apply, self._on_applied, proc["pid"], logicals=logicals)
        else:
            run_task(engine.apply, self._on_applied, proc["pid"], logicals=logicals)

    def _on_applied(self, result: dict) -> None:
        self._set_status(str(result.get("msg", "")))
        self._refresh_snapshots()

    def _on_pin(self) -> None:
        plan = self._plan
        logicals = [int(n) for n in plan.get("logicals") or []]
        if not plan.get("ok") or not logicals:
            self._set_status("先编译出一个可用方案，再钉主线程。")
            return
        proc = self._guard("修改其它进程的线程亲和性")
        if proc is None:
            return
        anchor = logicals[0]
        if not self._confirm(
                "确认钉住主线程（高危）", proc,
                f"把主线程钉到逻辑处理器 {anchor}（集合里的第一个核作为锚点）。\n"
                f"绑错线程的后果是卡顿与爆音，不是「设置没生效」；引擎会先认定主线程"
                f"（创建时间唯一最早 + 离进程创建时间 ≤1 毫秒），判不定就一个字节都不写。\n"
                f"这一步**不进**自动轮询、**不进**场景档，只在此刻生效一次。"):
            return
        self._set_status("正在钉主线程…")
        run_task(threads.pin_main_thread, self._on_pinned, proc["pid"], anchor,
                 protected=enforce.PROTECTED, on_err=self._on_error)

    def _on_pinned(self, result) -> None:
        as_dict = result.as_dict() if hasattr(result, "as_dict") else dict(result or {})
        self._set_status(str(as_dict.get("msg", "")))
        self._refresh_snapshots()

    def _on_restore_thread(self) -> None:
        proc = self._guard("恢复其它进程的线程亲和性")
        if proc is None:
            return
        self._set_status("正在恢复线程…")
        run_task(threads.restore_thread, self._on_pinned, proc["pid"],
                 on_err=self._on_error)

    def _on_restore_proc(self) -> None:
        proc = self._guard("恢复其它进程的调度设置")
        if proc is None:
            return
        if not engine.saved(proc["pid"]):
            self._set_status(f"pid {proc['pid']} 没有本工具留下的改动前快照，没什么可恢复。")
            return
        self._set_status("正在恢复…")
        run_task(engine.restore, self._on_applied, proc["pid"], on_err=self._on_error)

    def _on_prune(self) -> None:
        self._set_status("正在核对存活…")
        run_task(prune_both, self._on_pruned, on_err=self._on_error)

    def _on_pruned(self, result: dict) -> None:
        parts = []
        for store, label in (("thread", "线程"), ("reserve", "保留域")):
            got = result.get(store) or {}
            parts.append(f"{label} {int(got.get('deleted', 0))} 条"
                         + (f"（{got.get('reason')}）" if got.get("reason") else ""))
        self._set_status(f"清掉 {int(result.get('deleted', 0))} 条已退出进程的记录："
                         + "、".join(parts)
                         + f"；留下 {int(result.get('kept', 0))} 条")
        self._refresh_snapshots()

    # ------------------------------------------------------------ 保留域（S5 路线②）
    def _reserved_from_plan(self) -> list[int] | None:
        """要保留哪些核 = **当前那份编译产物**选出的核，界面不自己算第二遍。"""
        plan = self._plan
        if not plan.get("ok") or "logicals" not in plan:
            self._set_status("先点「预览编译」并等它给出可用结果 —— "
                             "保留域要保留的就是那份核，不替你猜。")
            return None
        return [int(n) for n in plan.get("logicals") or []]

    def _admin_only(self, action: str) -> bool:
        """保留域是全机动作，**不选目标进程** ⇒ 用的是另一道闸（只问管理员）。

        为什么不能复用 `_guard()`：那个函数的前提是"用户已经点了某个进程"，
        而保留域改的是别人之外的**每一个**进程 —— 拿它当闸门会让人误以为
        "只会影响下拉里选中的那一个"，那正是最危险的一种误解。
        """
        if not is_admin():
            self._set_status(admin_msg(action))
            return False
        return True

    def _on_reserve_preview(self) -> None:
        reserved = self._reserved_from_plan()
        if reserved is None:
            return
        self._set_status("正在算保留域会改到哪些进程…")
        run_task(reserve.preview, self._on_reserve_planned, reserved,
                 protected=enforce.PROTECTED, on_err=self._on_error)

    def _on_reserve_planned(self, result: dict) -> None:
        self._reserve_plan = result if isinstance(result, dict) else {}
        reserved = list(self._reserve_plan.get("reserved") or [])
        planned = list(self._reserve_plan.get("planned") or [])
        refused = list(self._reserve_plan.get("refused") or [])
        guarded = list(self._reserve_plan.get("skipped_protected") or [])
        block = [f"保留核 {reserved}：会改写 {len(planned)} 个进程，"
                 f"跳过 {len(refused)} 个（摘完就没有可用核 / 读不到原值）",
                 f"PROTECTED 硬闸挡掉 {len(guarded)} 个进程（系统服务、explorer 等）"]
        if planned:
            block.append("样本：" + "、".join(
                f"pid{p.get('pid')} {p.get('before')}→{p.get('after')}"
                for p in planned[:_RESERVE_SAMPLE]))
        self._preview.setPlainText(self._preview.toPlainText()
                                   + "\n\n—— 保留域计划 ——\n" + "\n".join(block))
        self._set_status(self._reserve_plan.get("msg") or "保留域计划已算出")

    def _on_reserve_apply(self) -> None:
        reserved = self._reserved_from_plan()
        if reserved is None:
            return
        plan = self._reserve_plan
        if not plan.get("ok") or list(plan.get("reserved") or []) != reserved:
            # ISS-182 的同一条要求搬到这里：确认的必须是**将要下发**的那份。
            # 用户可能先预览了保留域、又换了另一个编译方案 ⇒ 那份计划已经作废。
            self._set_status("保留域计划与当前编译产物不是同一批核 —— "
                             "请先点「预览保留域」再施加，别按旧计划写。")
            return
        planned = list(plan.get("planned") or [])
        if not planned:
            self._set_status("没有任何进程需要改写（这些核本来就没人用），不施加。")
            return
        if not self._admin_only("改写其它进程的调度设置"):
            return
        guarded = len(plan.get("skipped_protected") or [])
        if not confirm(
                self, "确认施加保留域（全机动作）",
                f"把核 {reserved} 从**每一个非保护进程**的允许集合里摘掉，"
                f"共 {len(planned)} 个进程；PROTECTED 硬闸挡掉 {guarded} 个。\n\n"
                "三条必须说清的：\n"
                "① 新建的进程**继承不到**这个限制（它从父进程拿掩码），要维持得再点一次；\n"
                "② 每个进程至少还留 1 个可用核，摘不动的会被跳过而不是把整件事否掉；\n"
                "③ 改前原值落盘，可用「解除保留域」一键加回；进程自己退出后限制随进程消失。\n\n"
                "中途若有进程写失败，已写成的会**按逆序回滚**（不会留下半套保留域）。",
                danger=True):
            return
        self._set_status("正在施加保留域…")
        run_task(reserve.apply_reserved, self._on_reserved_done, reserved,
                 protected=enforce.PROTECTED, dry_run=False, on_err=self._on_error)

    def _on_reserved_done(self, result: dict) -> None:
        self._set_status(str(result.get("msg", "")))
        self._reserve_plan = {}      # 这份计划已经用掉了，下次必须重新预览
        self._refresh_snapshots()

    def _on_reserve_release(self) -> None:
        if not self._admin_only("恢复其它进程的调度设置"):
            return
        tracked = reserve.tracked_reserved()
        if not tracked:
            self._set_status("没有本工具施加的保留域记录，无需解除。")
            return
        if not confirm(self, "确认解除保留域",
                       f"把摘掉的核加回 {len(tracked)} 个进程的允许集合。\n\n"
                       "pid 已被复用的那一条**不会被写**（记录会留着并说明原因），"
                       "以免把陌生进程的原值改掉。",
                       danger=True):
            return
        self._set_status("正在解除保留域…")
        run_task(reserve.restore_reserved, self._on_reserved_done, on_err=self._on_error)

    def _on_error(self, tb: str) -> None:
        self._set_status(f"操作失败：{error_tail(tb)}")
        self._refresh_snapshots()
