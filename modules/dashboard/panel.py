"""首页总览面板：硬件信息与环境摘要。"""
from __future__ import annotations

import os
import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.config import poll_interval_ms
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import alert, confirm, error_tail, notify
from ...core.widgets import PageHeader, StatusPill
from .sections_ab import DashboardAbDiagnoseMixin
from .sections_gs_ops import DashboardGameSessionOpsMixin
from .sections_gs_ui import DashboardGameSessionUIMixin
from .sections_monitor import DashboardMonitorMixin, collect_protection_warnings
from .sections_tools import DashboardToolsMixin
from .system import collect_summary
from .ui_sections import (
    _HealthScoreCard,
    _InfoCard,
    _MonitorTile,
    _RollbackCenterDialog,
    _SparklineCanvas,
    _VerifyAuditDialog,
)

_ = _SparklineCanvas  # re-exported for tests/test_v14_sparkline_rollback.py

logger = get_logger()

_SPARK_FITS: bool | None = None


def _sparkline_renderable(widget) -> bool:
    """字体认不认识块字符 —— 不认识就别画迷你曲线。"""
    global _SPARK_FITS
    if _SPARK_FITS is None:
        try:
            from PySide6.QtGui import QFontMetrics

            fm = QFontMetrics(widget.font())
            _SPARK_FITS = all(bool(fm.inFontUcs4(ord(c))) for c in ("▁", "█"))
        except Exception:  # noqa: BLE001 - 探测失败不许波及数据刷新
            logger.exception("sparkline 字形探测失败，按不可渲染处理")
            _SPARK_FITS = False
    return _SPARK_FITS


class DashboardPanel(
    DashboardToolsMixin,
    DashboardMonitorMixin,
    DashboardAbDiagnoseMixin,
    DashboardGameSessionUIMixin,
    DashboardGameSessionOpsMixin,
    QWidget,
):
    def __init__(self):
        super().__init__()
        self._monitor_busy = False
        self._gpu_busy = False
        self._net_busy = False
        self._init_ui()
        self._refresh()
        self._maybe_show_risk_notice()

    def _maybe_show_risk_notice(self) -> None:
        if os.environ.get("CHUDONG_SELFTEST") or \
                os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        try:
            from ...core.config import get_config, set_config
            from .usecases import risk_notice as rn

            if rn.is_acknowledged(get_config()):
                return
            title, body = rn.dialog_text()
            if not confirm(self, title, body, danger=True,
                           confirm_text="我已了解，风险自负"):
                return
            set_config(rn.ACK_KEY, True)
            logger.info("用户已确认首次风险告知")
        except Exception as exc:  # noqa: BLE001 - 声明失败不能挡住首页显示
            logger.warning("首次风险告知展示失败：%s: %s",
                           type(exc).__name__, exc)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)

        header = PageHeader("首页总览", "硬件拓扑、实时遥测与双层真伪核验")
        verify_btn = QPushButton("全站真伪核验")
        verify_btn.setObjectName("CompactPrimary")
        verify_btn.setToolTip("只读实测全站注册表多键及内核定时器 / TCP / 电源方案状态")
        verify_btn.clicked.connect(self.open_verify_audit)
        header.add_action(verify_btn)
        export_btn = QPushButton("导出报告")
        export_btn.setObjectName("CompactBtn")
        export_btn.setToolTip("把硬件 / 系统信息导出为文本报告")
        export_btn.clicked.connect(self._export_report)
        header.add_action(export_btn)
        refresh = QPushButton("刷新")
        refresh.setObjectName("CompactBtn")
        refresh.clicked.connect(self._refresh)
        header.add_action(refresh)
        root.addWidget(header)

        from ...core.config import get_config, set_config
        from ...core.widgets import FlowLayout
        from .usecases import risk_notice as rn

        # 新手 4 步开箱引导横幅（关闭后持久化不再打扰）
        self._onboard_banner = QFrame()
        self._onboard_banner.setObjectName("OnboardingBanner")
        ob_lay = QVBoxLayout(self._onboard_banner)
        ob_lay.setContentsMargins(14, 10, 14, 10)
        ob_lay.setSpacing(6)
        ob_top = QHBoxLayout()
        ob_title = QLabel("新机开箱 4 步快速就绪 · 全部更改均会先建快照，可随时一键还原")
        ob_title.setObjectName("CardTitleCompact")
        ob_title.setWordWrap(True)
        ob_top.addWidget(ob_title, 1)
        ob_dismiss = QPushButton("不再提示")
        ob_dismiss.setObjectName("CompactBtn")

        def _dismiss_onboard() -> None:
            set_config("onboarding_dismissed", True)
            self._onboard_banner.setVisible(False)

        ob_dismiss.clicked.connect(_dismiss_onboard)
        ob_top.addWidget(ob_dismiss)
        ob_lay.addLayout(ob_top)

        ob_acts = FlowLayout(spacing=8)
        ob_s1 = QPushButton("① 一键体检诊断")
        ob_s1.setObjectName("CompactPrimary")
        ob_s1.clicked.connect(self._run_diagnose)
        ob_s2 = QPushButton("② 新机开箱场景预设")
        ob_s2.setObjectName("CompactBtn")
        ob_s2.clicked.connect(lambda: self.preview_and_apply_scene("unbox"))
        ob_s3 = QPushButton("③ Win11 去臃肿工作台")
        ob_s3.setObjectName("CompactBtn")
        ob_s3.clicked.connect(lambda: self._jump_nav("tweaks", "tab:debloat"))
        ob_s4 = QPushButton("④ 装机运行库 (WinGet)")
        ob_s4.setObjectName("CompactBtn")
        ob_s4.clicked.connect(lambda: self._jump_nav("settings", "tab:winget"))
        for b in (ob_s1, ob_s2, ob_s3, ob_s4):
            ob_acts.addWidget(b)
        ob_lay.addLayout(ob_acts)
        self._onboard_banner.setVisible(not bool(get_config().get("onboarding_dismissed", False)))
        root.addWidget(self._onboard_banner)

        notice_title, notice_body = rn.card_text()
        notice = QFrame()
        notice.setObjectName("RiskNotice")
        notice_layout = QVBoxLayout(notice)
        notice_layout.setContentsMargins(12, 6, 12, 6)
        notice_layout.setSpacing(4)
        notice_head = QHBoxLayout()
        notice_h = QLabel(notice_title)
        notice_h.setObjectName("Title")
        notice_head.addWidget(notice_h)
        notice_head.addStretch(1)
        notice_toggle = QPushButton("展开详情" if rn.is_acknowledged(get_config()) else "收起")
        notice_toggle.setObjectName("ThemeBtn")
        notice_head.addWidget(notice_toggle)
        notice_layout.addLayout(notice_head)
        notice_b = QLabel(notice_body)
        notice_b.setObjectName("SubTitle")
        notice_b.setWordWrap(True)
        notice_b.setVisible(not rn.is_acknowledged(get_config()))
        notice_layout.addWidget(notice_b)

        def _toggle_notice() -> None:
            vis = not notice_b.isVisible()
            notice_b.setVisible(vis)
            notice_toggle.setText("收起" if vis else "展开详情")

        notice_toggle.clicked.connect(_toggle_notice)
        notice.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        root.addWidget(notice)

        self._prot_warn_lbl = QLabel("")
        self._prot_warn_lbl.setObjectName("WarnLabel")
        self._prot_warn_lbl.setWordWrap(True)
        self._prot_warn_lbl.setVisible(False)
        root.addWidget(self._prot_warn_lbl)

        mon_row = QHBoxLayout()
        mon_row.setSpacing(12)
        self._cpu_mon = _MonitorTile("CPU 占用", "cpu", "#5b78ff")
        self._mem_mon = _MonitorTile("内存占用", "mem", "#3dd68c")
        self._gpu_mon = _MonitorTile("GPU", "gpu", "#b06bff")
        self._disk_mon = _MonitorTile("磁盘占用", "disk", "#ffb454")
        self._net_mon = _MonitorTile("网络延迟", "net", "#35c4e8")
        for tile in (self._cpu_mon, self._mem_mon, self._gpu_mon, self._disk_mon, self._net_mon):
            tile.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            mon_row.addWidget(tile, 1)
        root.addLayout(mon_row)

        self._net_timer = QTimer(self)
        self._net_timer.setInterval(poll_interval_ms("net"))
        self._net_timer.timeout.connect(self._net_tick)

        info_row = QHBoxLayout()
        info_row.setSpacing(12)
        self._cpu_card = _InfoCard("🖥", "处理器", "检测中…", "")
        self._mem_card = _InfoCard("🧠", "内存", "检测中…", "")
        self._os_card = _InfoCard("🪟", "操作系统", "检测中…", "")
        self._gpu_card = _InfoCard("🎮", "显卡", "检测中…", "")
        for card in (self._cpu_card, self._mem_card, self._os_card, self._gpu_card):
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            info_row.addWidget(card, 1)
        root.addLayout(info_row)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self._health_score_card = _HealthScoreCard(
            on_diagnose=self._run_diagnose,
            on_rollback=self.open_rollback_center,
        )
        self._gpu_mon_card = self._build_gpu_monitor()
        self._gm_card = self._build_game_mode_card()
        for card, st in (
            (self._health_score_card, 5),
            (self._gpu_mon_card, 4),
            (self._gm_card, 4),
        ):
            card.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )
            bottom.addWidget(card, st)
        root.addLayout(bottom)

        # 黄金首屏优先放高频「场景档与健康直达」，重型「每游戏深度配置」默认折叠到下层
        self._scene_card = self._build_scene_card()
        root.addWidget(self._scene_card)

        self._quick_tools_card = self._build_quick_tools_card()
        root.addWidget(self._quick_tools_card)

        self._gs_card = self._build_game_session_card()
        self._gs_toggle = QToolButton()
        self._gs_toggle.setObjectName("ThemeBtn")
        self._gs_toggle.setCheckable(True)
        self._gs_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._gs_toggle.toggled.connect(self._set_gs_expanded)
        self._gs_toggle.setChecked(False)
        self._set_gs_expanded(False)
        root.addWidget(self._gs_toggle)
        root.addWidget(self._gs_card)

    def _dp_run_task(self, *a, **kw):
        return run_task(*a, **kw)

    def _dp_alert(self, *a, **kw):
        return alert(*a, **kw)

    def _dp_confirm(self, *a, **kw):
        return confirm(*a, **kw)

    def _set_gs_expanded(self, expanded: bool) -> None:
        """每游戏深度配置的展开/收起（只动可见性，不动逻辑）。"""
        self._gs_card.setVisible(expanded)
        self._gs_toggle.setText(
            "▾  每游戏深度配置 · 进阶（点击收起）" if expanded else
            "▸  每游戏深度配置 · 进阶（点击展开）")

    def _refresh(self) -> None:
        def work():
            data = collect_summary()
            data["_protection_warns"] = collect_protection_warnings()
            return data

        def on_error(e: str) -> None:
            if not shiboken6.isValid(self):
                return
            tip = f"读取系统信息失败：{error_tail(e)}"
            self._cpu_card.set_value("未知")
            self._cpu_card.set_sub(tip)
            self._mem_card.set_value("—")
            self._os_card.set_value("未知")
            self._gpu_card.set_value("未知")

        run_task(work, self._on_summary, on_err=on_error)

    def _on_summary(self, data: dict) -> None:
        from .usecases import panel_view as pv

        if not shiboken6.isValid(self):
            return
        cards = pv.summary_cards(data)
        self._cpu_card.set_value(cards["cpu"][0])
        self._cpu_card.set_sub(cards["cpu"][1])
        self._mem_card.set_value(cards["mem"][0])
        self._os_card.set_value(cards["os"][0])
        self._os_card.set_sub(cards["os"][1])
        self._gpu_card.set_value(cards["gpu"][0])
        self._gpu_card.set_sub(cards["gpu"][1])
        self._apply_protection_warns(list(data.get("_protection_warns") or ()))

    def _net_tick(self) -> None:
        if self._net_busy:
            return
        from .net_latency import DEFAULT_HOST, ping_latency

        def work():
            return ping_latency(DEFAULT_HOST)

        def on_done(r: dict) -> None:
            from .usecases import panel_view as pv
            from .net_latency import (DEFAULT_HOST as _DH, history_append,
                                      history_sparkline, latency_quality)

            self._net_busy = False
            if not shiboken6.isValid(self):
                return
            ok = r.get("ok")
            if ok:
                history_append(r.get("latency_ms"))
            quality = latency_quality(r.get("latency_ms")) if ok else ""
            value, sub = pv.net_tile(r, _DH, quality=quality)
            self._net_mon.set_value(value)
            if ok:
                self._net_mon.push_sample(r.get("latency_ms"))
                spark = history_sparkline() if _sparkline_renderable(self._net_mon) else ""
                self._net_mon.set_sub(pv.net_sub_with_spark(sub, spark))
            else:
                self._net_mon.set_sub(sub)

        def on_error(_e: str) -> None:
            self._net_busy = False

        self._net_busy = True
        run_task(work, on_done, on_err=on_error)

    def _build_game_mode_card(self) -> QFrame:
        box = QFrame()
        box.setObjectName("SectionCard")
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        head = QHBoxLayout()
        name = QLabel("游戏模式（一键编排）")
        name.setObjectName("CardTitle")
        head.addWidget(name)
        head.addStretch(1)
        self._gm_state = StatusPill("未执行", "neutral")
        head.addWidget(self._gm_state)
        v.addLayout(head)

        hint = QLabel(
            "组合套用：高性能电源方案 + 前台优先调度 + 网络一键加速。逐项隔离，单项失败不影响其余；需管理员权限。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        row = QHBoxLayout()
        self._gm_btn = QPushButton("一键开启游戏模式")
        self._gm_btn.setObjectName("Primary")
        self._gm_btn.clicked.connect(self._run_game_mode)
        row.addWidget(self._gm_btn)
        row.addStretch(1)
        v.addLayout(row)

        self._gm_detail = QLabel("")
        self._gm_detail.setObjectName("SubTitle")
        self._gm_detail.setWordWrap(True)
        v.addWidget(self._gm_detail)
        return box

    def _run_game_mode(self) -> None:
        if not is_admin():
            alert(self, "需要管理员", admin_msg("游戏模式"))
            return
        self._gm_btn.setEnabled(False)
        self._gm_btn.setText("执行中…")
        self._gm_state.set_status("执行中", "accent")

        from ...core.multistep import MultiStepController, MultiStepDialog

        ctrl = MultiStepController()
        dlg = MultiStepDialog(self, "游戏模式 · 多步进度", 3)
        dlg.bind(ctrl)

        def work(c=ctrl):
            from ..oneclick import game_mode
            return game_mode(c)

        def on_done(r: dict) -> None:
            self._gm_btn.setEnabled(True)
            self._gm_btn.setText("一键开启游戏模式")
            ok = bool(r.get("ok"))
            self._gm_state.set_status("已完成" if ok else "未完全成功", "ok" if ok else "warn")
            steps = r.get("steps", [])
            self._gm_detail.setText("\n".join(f"· {n}：{s}" for n, s in steps))

        def on_error(err: str) -> None:
            self._gm_btn.setEnabled(True)
            self._gm_btn.setText("一键开启游戏模式")
            self._gm_state.set_status("失败", "danger")
            self._gm_detail.setText(error_tail(err))

        run_task(work, on_done, on_err=on_error)
        dlg.exec()

    def _gs_preview_sel(self) -> None:
        self._gs_save_edit()
        p = self._selected_profile()
        if not p:
            return
        from ..gamesession import engine as gs

        r = gs.apply_profile(p, dry_run=True)
        steps = r.get("steps") or []
        self._gs_detail.setText("预览：\n" + "\n".join(f"· {n}：{s}" for n, s in steps))

    def _gs_apply_sel(self) -> None:
        self._gs_save_edit()
        if not is_admin():
            alert(self, "需要管理员", admin_msg("应用游戏配置"))
            return
        p = self._selected_profile()
        if not p:
            return
        if not confirm(
            self, "确认应用游戏配置",
            f"将按「{p['name']}」修改当前系统的电源 / 网络 / 进程设置。\n是否继续？",
            danger=True,
        ):
            return
        from ...core.multistep import MultiStepController, MultiStepDialog
        from ..gamesession import engine as gs

        net = p.get("network") or {}
        n = sum(1 for v in net.values() if v)
        if (p.get("power") or {}).get("plan") or (p.get("power") or {}).get("guid"):
            n += 1
        if p.get("win32_foreground"):
            n += 1
        if p.get("adapter_opt"):
            n += 1
        if p.get("clean_working_set"):
            n += 1
        ctrl = MultiStepController()
        dlg = MultiStepDialog(self, f"应用 {p['name']}", max(1, n))
        dlg.bind(ctrl)

        def work(c=ctrl):
            return gs.apply_profile(p, ctrl=c)

        def on_done(r: dict) -> None:
            if shiboken6.isValid(self):
                self._gs_detail.setText(r.get("msg", ""))
                if r.get("ok"):
                    self._ab_auto_baseline_after_apply()

        def on_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._gs_detail.setText(error_tail(e))

        run_task(work, on_done, on_err=on_err)
        dlg.exec()

    def open_rollback_center(self) -> None:
        """打开「我的改动」盘点与单模块精准回滚对话框（也可经 Ctrl+K 呼出）。"""
        dlg = _RollbackCenterDialog(self)
        dlg.exec()

    def open_verify_audit(self) -> None:
        """打开「全站真伪核验」报告弹窗（只读逐项实测）。"""
        dlg = _VerifyAuditDialog(self)
        dlg.exec()

    def run_diagnose_from_palette(self) -> None:
        """由全局命令面板触发一键诊断。"""
        self._run_diagnose()

    def preview_and_apply_scene(self, scene_key: str) -> None:
        """外部入口（命令面板 / 托盘）呼出场景差异预演并应用。"""
        self._run_scene(scene_key)

    def restore_scene_from_external(self) -> None:
        """外部入口（命令面板 / 托盘）触发一键还原上个场景。"""
        self._run_scene_restore()

    def _jump_nav(self, page_id: str, query: str = "") -> None:
        win = self.window()
        nav = getattr(win, "navigate_to", None)
        if callable(nav):
            nav(page_id, query)

    def apply_ui_mode(self, simple: bool) -> None:
        """热更新精简/极客模式下的每游戏配置提示，保持用户当前展开状态不被强行撑开。"""
        _ = simple

    def _run_diagnose(self) -> None:
        if self._diag_busy or self._scene_busy:
            return
        self._diag_busy = True
        self._diagnose_btn.setEnabled(False)
        if shiboken6.isValid(self):
            self._scene_detail.setText("诊断采样中…")

        def work():
            from ..diagnose import engine as diag
            from ..health import engine as health

            return {"diag": diag.diagnose(), "health": health.summarize()}

        def on_done(r: dict) -> None:
            self._diag_busy = False
            if not shiboken6.isValid(self):
                return
            self._diagnose_btn.setEnabled(True)
            payload = r if isinstance(r, dict) else {}
            res = payload.get("diag")
            self._diag_result = res if isinstance(res, dict) else None
            from ..diagnose import engine as diag
            from ..health import views as health_views

            self._scene_detail.setText(diag.format_report(res if isinstance(res, dict) else {}))
            health_d = payload.get("health") if isinstance(payload.get("health"), dict) else {}
            self._health_items = list(health_d.get("items") or [])
            rows = health_views.health_rows(health_d)
            self._health_list.clear()
            if rows:
                from PySide6.QtWidgets import QListWidgetItem

                for idx, line in enumerate(rows):
                    it = QListWidgetItem(line)
                    if idx < len(self._health_items):
                        it.setData(Qt.ItemDataRole.UserRole, self._health_items[idx])
                    self._health_list.addItem(it)
            else:
                self._health_list.addItem("体检探测没有返回条目")
            self._health_list.setVisible(True)
            if hasattr(self, "_health_empty_hint"):
                self._health_empty_hint.setVisible(False)
            issue_cnt = sum(1 for item in self._health_items if not item.get("ok"))
            if hasattr(self, "_health_score_card"):
                self._health_score_card.set_score(
                    health_d.get("score"),
                    issue_count=issue_cnt,
                    note="选中下方带 [!] 的异常项可直接定位或一键修复" if issue_cnt else "全部关键探针正常，建议保持或按需切换场景档",
                )
            recs = (res or {}).get("recommendations") or [] if isinstance(res, dict) else []
            has_apply = any(
                rec.get("scene") or rec.get("action")
                for rec in recs
                if rec.get("key") != "keep_current"
            )
            self._diag_apply_btn.setEnabled(has_apply)
            notify(
                self,
                "系统健康体检完成",
                f"健康评分：{health_d.get('score', '—')}/100（发现 {issue_cnt} 项可调优项）",
                tone="ok" if issue_cnt == 0 else "info",
            )

        def on_err(e: str) -> None:
            self._diag_busy = False
            if not shiboken6.isValid(self):
                return
            self._diagnose_btn.setEnabled(True)
            self._diag_apply_btn.setEnabled(False)
            self._health_list.setVisible(False)
            if hasattr(self, "_health_empty_hint"):
                self._health_empty_hint.setVisible(True)
            self._scene_detail.setText(error_tail(e))

        run_task(work, on_done, on_err=on_err)
