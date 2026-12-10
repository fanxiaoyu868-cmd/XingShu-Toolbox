"""首页总览可复用 Fluent 控件与弹窗（遥测卡片、回滚中心、全站真伪核验弹窗）。"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import alert, confirm, error_tail, notify
from ...core.widgets import StatusPill

logger = get_logger()


class _InfoCard(QFrame):
    """紧凑型信息卡：图标+标题一行、大数值、副信息（首页单行硬件摘要用）。"""

    def __init__(self, icon: str, title: str, value: str, sub: str = ""):
        super().__init__()
        self.setObjectName("SectionCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel(icon)
        badge.setObjectName("InfoCardBadge")
        top.addWidget(badge)
        self._title = QLabel(title)
        self._title.setObjectName("SubTitle")
        top.addWidget(self._title)
        top.addStretch(1)
        layout.addLayout(top)

        self._value = QLabel(value)
        self._value.setObjectName("InfoCardValue")
        self._value.setWordWrap(True)
        self._value.setMinimumWidth(0)
        layout.addWidget(self._value)

        self._sub = QLabel(sub)
        self._sub.setObjectName("SubTitle")
        self._sub.setWordWrap(True)
        layout.addWidget(self._sub)

    def set_value(self, value: str) -> None:
        self._value.setText(value)

    def set_sub(self, sub: str) -> None:
        self._sub.setText(sub)


class _SparklineCanvas(QWidget):
    """原生自绘迷你折线图（QPainter，24px 固定高度，无字体字形依赖）。"""

    def __init__(self, accent_color: str = "#4a6cff", max_points: int = 24):
        super().__init__()
        self._color = QColor(accent_color or "#4a6cff")
        self._max_points = max(4, int(max_points))
        self._samples: list[float] = []
        self.setFixedHeight(24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def push(self, value) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        fv = float(value)
        if fv != fv or fv in (float("inf"), float("-inf")):
            return
        self._samples.append(fv)
        if len(self._samples) > self._max_points:
            self._samples = self._samples[-self._max_points:]
        self.update()

    def samples(self) -> list[float]:
        return list(self._samples)

    def paintEvent(self, event) -> None:
        from .usecases import panel_view as pv

        pts = pv.normalize_sparkline_points(self._samples, self.width(), self.height(), pad=2.0)
        if len(pts) < 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            line_path = QPainterPath(QPointF(pts[0][0], pts[0][1]))
            for x, y in pts[1:]:
                line_path.lineTo(QPointF(x, y))

            fill_path = QPainterPath(line_path)
            fill_path.lineTo(QPointF(pts[-1][0], self.height() - 1.0))
            fill_path.lineTo(QPointF(pts[0][0], self.height() - 1.0))
            fill_path.closeSubpath()

            grad = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
            c_top = QColor(self._color)
            c_top.setAlpha(72)
            c_bot = QColor(self._color)
            c_bot.setAlpha(6)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)
            painter.fillPath(fill_path, grad)

            pen = QPen(self._color, 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(line_path)
        finally:
            painter.end()


class _MonitorTile(QFrame):
    """实时监控小卡：标签 + 大数值 + 副信息 + 原生折线图（首页顶部监控条用）。"""

    def __init__(self, label: str, accent: str = "", accent_color: str = ""):
        super().__init__()
        self.setObjectName("MonitorTile")
        if accent:
            self.setProperty("accent", accent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 8)
        layout.setSpacing(2)

        self._label = QLabel(label)
        self._label.setObjectName("SubTitle")
        layout.addWidget(self._label)

        self._value = QLabel("—")
        self._value.setObjectName("MonitorValue")
        if accent_color:
            self._value.setStyleSheet(f"color:{accent_color};")
        layout.addWidget(self._value)

        self._sub = QLabel("")
        self._sub.setObjectName("SubTitle")
        self._sub.setWordWrap(True)
        layout.addWidget(self._sub)

        self._chart = _SparklineCanvas(accent_color or "#4a6cff")
        layout.addWidget(self._chart)

    def set_value(self, value: str) -> None:
        self._value.setText(value)

    def set_sub(self, sub: str) -> None:
        self._sub.setText(sub)

    def push_sample(self, value) -> None:
        self._chart.push(value)


class _HealthScoreCard(QFrame):
    """首页 Bento 系统健康评分环卡片（原生 QPainter 发光圆环，无外部图表依赖）。"""

    def __init__(self, on_diagnose=None, on_rollback=None):
        super().__init__()
        self.setObjectName("HealthScoreCard")
        self._score: int | None = None
        self._issue_count = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("星枢健康评分")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self._pill = StatusPill("待体检", "neutral")
        head.addWidget(self._pill)
        root.addLayout(head)

        mid = QHBoxLayout()
        mid.setSpacing(12)
        self._ring = _ScoreRingCanvas()
        mid.addWidget(self._ring)

        info = QVBoxLayout()
        info.setSpacing(3)
        self._verdict = QLabel("点击「一键诊断」生成实测评分")
        self._verdict.setObjectName("ToolName")
        self._verdict.setWordWrap(True)
        self._sub = QLabel("探测硬件驱动、VBS/UAC、还原点、页面文件与游戏就绪度")
        self._sub.setObjectName("SubTitle")
        self._sub.setWordWrap(True)
        info.addWidget(self._verdict)
        info.addWidget(self._sub)
        mid.addLayout(info, 1)
        root.addLayout(mid)

        act = QHBoxLayout()
        act.setSpacing(6)
        self._diag_btn = QPushButton("立即体检")
        self._diag_btn.setObjectName("CompactPrimary")
        if callable(on_diagnose):
            self._diag_btn.clicked.connect(on_diagnose)
        act.addWidget(self._diag_btn)
        self._rb_btn = QPushButton("快照与回滚")
        self._rb_btn.setObjectName("CompactBtn")
        if callable(on_rollback):
            self._rb_btn.clicked.connect(on_rollback)
        act.addWidget(self._rb_btn)
        act.addStretch(1)
        root.addLayout(act)

    def set_score(self, score: int | None, issue_count: int = 0, note: str = "") -> None:
        self._score = score
        self._issue_count = max(0, int(issue_count))
        self._ring.set_score(score)
        if score is None:
            self._pill.set_status("待体检", "neutral")
            self._verdict.setText("尚未运行实测体检")
        elif score >= 85:
            self._pill.set_status("状态优秀", "ok")
            self._verdict.setText(f"系统健康 {score}/100 · 环境畅通")
        elif score >= 65:
            self._pill.set_status(f"{self._issue_count} 项可调优", "accent")
            self._verdict.setText(f"系统健康 {score}/100 · 有 {self._issue_count} 项可优化")
        else:
            self._pill.set_status(f"{self._issue_count} 项待关注", "warn")
            self._verdict.setText(f"系统健康 {score}/100 · 建议优先处理异常项")
        if note:
            self._sub.setText(note)


class _ScoreRingCanvas(QWidget):
    """原生自绘 64x64 圆环评分表。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._score: int | None = None
        self.setFixedSize(64, 64)

    def set_score(self, score: int | None) -> None:
        self._score = None if score is None else max(0, min(100, int(score)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(6, 6, -6, -6)

        bg_pen = QPen(QColor(130, 145, 175, 55), 6.0)
        bg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(bg_pen)
        p.drawArc(rect, 0, 360 * 16)

        if self._score is not None:
            if self._score >= 85:
                color = QColor("#3dd68c")
            elif self._score >= 65:
                color = QColor("#4a6cff")
            else:
                color = QColor("#ffb454")
            fg_pen = QPen(color, 6.0)
            fg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(fg_pen)
            span = int(-360 * 16 * (self._score / 100.0))
            p.drawArc(rect, 90 * 16, span)
            txt = str(self._score)
        else:
            color = QColor("#8e96ac")
            txt = "—"

        p.setPen(color)
        font = p.font()
        font.setPointSize(13)
        font.setBold(True)
        p.setFont(font)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, txt)


class _RollbackCenterDialog(QDialog):
    """「我的改动」可视化盘点与单模块精准回滚中心。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("我的改动 · 盘点与精准回滚")
        self.setModal(True)
        self.resize(680, 520)
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("当前本机已备份模块（可按项精准还原）")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self._refresh_btn = QPushButton("刷新盘点")
        self._refresh_btn.setObjectName("CompactBtn")
        self._refresh_btn.clicked.connect(self.reload)
        head.addWidget(self._refresh_btn)
        root.addLayout(head)

        self._summary = QLabel("正在加载备份存储与变更审计…")
        self._summary.setObjectName("SubTitle")
        self._summary.setWordWrap(True)
        root.addWidget(self._summary)

        self._store_list = QListWidget()
        self._store_list.setWordWrap(True)
        self._store_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._store_list.currentItemChanged.connect(self._on_selection_changed)
        root.addWidget(self._store_list, 3)

        act_row = QHBoxLayout()
        self._restore_btn = QPushButton("还原所选模块")
        self._restore_btn.setObjectName("DangerBtn")
        self._restore_btn.setEnabled(False)
        self._restore_btn.clicked.connect(self._on_restore_selected)
        act_row.addWidget(self._restore_btn)
        self._scene_rb_btn = QPushButton("还原上个场景快照")
        self._scene_rb_btn.setObjectName("CompactBtn")
        self._scene_rb_btn.clicked.connect(self._on_restore_scene_snapshot)
        act_row.addWidget(self._scene_rb_btn)
        act_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        act_row.addWidget(close_btn)
        root.addLayout(act_row)

        snap_cap = QLabel("场景快照与近期变更审计（只读时间线）")
        snap_cap.setObjectName("CardTitle")
        root.addWidget(snap_cap)

        self._audit_list = QListWidget()
        self._audit_list.setWordWrap(True)
        self._audit_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._audit_list.setMaximumHeight(150)
        root.addWidget(self._audit_list, 2)

        self.reload()

    def _on_selection_changed(self, current: QListWidgetItem | None, _prev=None) -> None:
        row = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        can = bool(isinstance(row, dict) and row.get("restorable")) and not self._busy
        self._restore_btn.setEnabled(can)

    def reload(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._refresh_btn.setEnabled(False)
        self._restore_btn.setEnabled(False)

        def work():
            from ..tweaks import rollback_report
            from ..audit import engine as audit_engine
            from ..scenes import engine as scenes_engine

            report = rollback_report.build_report()
            try:
                audits = audit_engine.list_changes(limit=20)
            except Exception as exc:  # noqa: BLE001 - 审计读不到不阻塞备份展示
                logger.warning("回滚中心读取审计失败：%s", exc)
                audits = []
            try:
                scene_hist = scenes_engine.get_scene_history()
            except Exception as exc:
                logger.warning("回滚中心读取场景快照失败：%s", exc)
                scene_hist = []
            return report, audits, scene_hist

        def on_done(payload) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._refresh_btn.setEnabled(True)
            report, audits, scene_hist = payload
            from ..tweaks import rollback_report
            from .usecases import rollback_view as rv

            self._summary.setText(rollback_report.format_summary(report))
            self._store_list.clear()
            for row in rv.build_store_rows(report):
                item = QListWidgetItem(row["display_text"])
                item.setData(Qt.ItemDataRole.UserRole, row)
                self._store_list.addItem(item)
            if self._store_list.count() > 0:
                self._store_list.setCurrentRow(0)
            self._on_selection_changed(self._store_list.currentItem())

            self._audit_list.clear()
            for sh in scene_hist[:5]:
                frm = sh.get("from_scene") or "默认状态"
                self._audit_list.addItem(
                    f"[场景快照] {sh.get('ts', '')} · {frm} → {sh.get('title', sh.get('to_scene', ''))}"
                )
            for line in rv.format_audit_rows(audits, limit=20):
                self._audit_list.addItem(line)

        def on_err(err: str) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._refresh_btn.setEnabled(True)
            self._summary.setText(f"盘点加载失败：{error_tail(err)}")

        run_task(work, on_done, on_err=on_err)

    def _on_restore_selected(self) -> None:
        item = self._store_list.currentItem()
        row = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not isinstance(row, dict) or not row.get("restorable"):
            return
        if not is_admin():
            alert(self, "需要管理员权限", admin_msg(), level="warn")
            return
        from .usecases import rollback_view as rv

        title, body = rv.restore_confirm_text(row)
        if not confirm(self, title, body, danger=True, confirm_text="确认还原"):
            return
        store_key = str(row["key"])
        self._busy = True
        self._restore_btn.setEnabled(False)
        self._refresh_btn.setEnabled(False)

        def work():
            from ..tweaks import restore_all

            return restore_all.restore_store(store_key)

        def on_done(res: dict) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._refresh_btn.setEnabled(True)
            ok = bool(res.get("ok"))
            notify(
                self,
                "模块还原完成" if ok else "还原未完全成功",
                str(res.get("msg") or ""),
                tone="ok" if ok else "warn",
            )
            self.reload()

        def on_err(err: str) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._refresh_btn.setEnabled(True)
            alert(self, "还原失败", error_tail(err), level="warn")
            self._on_selection_changed(self._store_list.currentItem())

        run_task(work, on_done, on_err=on_err)

    def _on_restore_scene_snapshot(self) -> None:
        if self._busy:
            return
        if not is_admin():
            alert(self, "需要管理员权限", admin_msg("还原场景快照"), level="warn")
            return
        if not confirm(
            self,
            "还原场景快照",
            "将回切应用场景前保存的电源方案，并还原已开启的可选服务组。\n是否继续？",
            danger=True,
        ):
            return
        self._busy = True
        self._scene_rb_btn.setEnabled(False)

        def work():
            from ..scenes import engine as scenes_engine

            return scenes_engine.restore_scene()

        def on_done(res: dict) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._scene_rb_btn.setEnabled(True)
            ok = bool(res.get("ok"))
            notify(self, "场景快照已还原" if ok else "场景还原受阻",
                   str(res.get("msg") or ""), tone="ok" if ok else "warn")
            self.reload()

        def on_err(err: str) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._scene_rb_btn.setEnabled(True)
            alert(self, "还原失败", error_tail(err), level="warn")

        run_task(work, on_done, on_err=on_err)


class _VerifyAuditDialog(QDialog):
    """「全站真伪核验」弹窗：只读实测全站注册表多键与实时运行态指标。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("全站真伪核验报告（只读实测）")
        self.setModal(True)
        self.resize(760, 560)
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("底层多键与运行态真伪核验")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        self._pill_live = StatusPill("核验中…", "neutral")
        self._pill_reboot = StatusPill("待重启 0", "neutral")
        self._pill_partial = StatusPill("部分生效 0", "neutral")
        for pill in (self._pill_live, self._pill_reboot, self._pill_partial):
            head.addWidget(pill)
        head.addStretch(1)
        self._rerun_btn = QPushButton("重新核验")
        self._rerun_btn.setObjectName("CompactPrimary")
        self._rerun_btn.clicked.connect(self.reload)
        head.addWidget(self._rerun_btn)
        root.addLayout(head)

        self._summary = QLabel("正在逐项读取注册表预期值并探测内核定时器 / TCP / 电源方案 / Hosts…")
        self._summary.setObjectName("SubTitle")
        self._summary.setWordWrap(True)
        root.addWidget(self._summary)

        self._report = QTextEdit()
        self._report.setReadOnly(True)
        self._report.setObjectName("Mono")
        root.addWidget(self._report, 1)

        foot = QHBoxLayout()
        copy_btn = QPushButton("复制报告")
        copy_btn.setObjectName("CompactBtn")
        copy_btn.clicked.connect(self._copy_report)
        foot.addWidget(copy_btn)
        foot.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        foot.addWidget(close_btn)
        root.addLayout(foot)

        self.reload()

    def reload(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._rerun_btn.setEnabled(False)
        self._summary.setText("正在逐项读取全站注册表与实时运行态探针…")

        def work():
            from ..health import verify_audit

            res = verify_audit.run_full_verify()
            return res, verify_audit.format_verify_report(res)

        def on_done(payload) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._rerun_btn.setEnabled(True)
            res, text = payload
            extra = res.get("extra") or {}
            sm = extra.get("summary") or {}
            total = int(sm.get("total", 0))
            live = int(sm.get("verified_live", 0))
            reb = int(sm.get("reboot_pending", 0))
            part = int(sm.get("partial", 0))
            self._pill_live.set_status(f"实测生效 {live}/{total}", "ok" if live else "neutral")
            self._pill_reboot.set_status(f"待重启 {reb}", "warn" if reb else "neutral")
            self._pill_partial.set_status(f"部分生效 {part}", "warn" if part else "neutral")
            self._summary.setText(str(res.get("msg") or "全站核验完成"))
            self._report.setPlainText(text)

        def on_err(err: str) -> None:
            self._busy = False
            if not shiboken6.isValid(self):
                return
            self._rerun_btn.setEnabled(True)
            self._pill_live.set_status("核验失败", "danger")
            self._summary.setText(f"全站真伪核验异常：{error_tail(err)}")

        run_task(work, on_done, on_err=on_err)

    def _copy_report(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._report.toPlainText())
        self._summary.setText("已复制全站真伪核验报告到剪贴板")
