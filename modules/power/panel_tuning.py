"""Power panel frequency / unlock / lock tuning Mixin split from ``power/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
)

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import SectionCard, StatusPill
from . import unlock as unlock_engine
from .lock import (
    get_active_scheme,
    load_lock_state,
    read_max_frequency,
    save_lock_state,
    set_max_frequency,
    snapshot_scheme,
)
from .ui_widgets import _fmt_mhz, _power_contrast


class PowerTuningMixin:
    """频率调节、隐藏电源项解锁与防漂移锁 UI/逻辑。"""

    def _build_freq_card(self) -> QFrame:
        """处理器最高频率（AC/DC）独立控制：0=不限，1000–7000 MHz。"""
        box = SectionCard(
            "处理器最高频率（AC / DC）",
            "直接设置当前电源计划的最大处理器频率（MHz）：0 = 不限制（系统默认），1000–7000 MHz 可选；写后自动回读校验。",
        )
        v = box.body_layout()

        self._freq_status = QLabel("读取中…")
        self._freq_status.setObjectName("ToolName")
        v.addWidget(self._freq_status)

        row = QHBoxLayout()
        row.addWidget(QLabel("最高频率"))
        self._freq_spin = QSpinBox()
        self._freq_spin.setRange(0, 7000)
        self._freq_spin.setSuffix(" MHz")
        self._freq_spin.setSpecialValueText("0（不限制）")
        row.addWidget(self._freq_spin, 1)
        apply_btn = QPushButton("应用 AC + DC")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._freq_apply)
        restore_btn = QPushButton("恢复默认（0）")
        restore_btn.clicked.connect(lambda: self._freq_apply(0))
        row.addWidget(apply_btn)
        row.addWidget(restore_btn)
        v.addLayout(row)
        return box

    def _build_unlock_card(self) -> QFrame:
        """解锁 Windows 隐藏的高级电源项（写 PowerSettings 的 Attributes 位）。"""
        box = SectionCard(
            "隐藏电源项解锁",
            "Windows 默认通过 Attributes bit0 隐藏高级电源项；清掉隐藏位后可在控制面板查看，写入前逐条备份。",
        )
        v = box.body_layout()

        self._unlock_state = QLabel("尚未扫描。")
        self._unlock_state.setObjectName("Mono")
        self._unlock_state.setWordWrap(True)
        v.addWidget(self._unlock_state)

        self._unlock_list = QListWidget()
        self._unlock_list.setMaximumHeight(140)
        v.addWidget(self._unlock_list)

        row = QHBoxLayout()
        scan_btn = QPushButton("扫描（只读）")
        scan_btn.clicked.connect(self._unlock_scan)
        clear_btn = QPushButton("解锁隐藏项")
        clear_btn.setObjectName("Primary")
        clear_btn.clicked.connect(lambda: self._unlock_apply(False))
        force_btn = QPushButton("强制全部可见")
        force_btn.clicked.connect(lambda: self._unlock_apply(True))
        restore_btn = QPushButton("还原可见性")
        restore_btn.clicked.connect(self._unlock_restore)
        for b in (scan_btn, clear_btn, force_btn, restore_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _unlock_scan(self) -> None:
        self._unlock_state.setText("正在扫描电源设置…")
        run_task(unlock_engine.scan, self._on_unlock_scanned, on_err=self._on_unlock_err)

    def _on_unlock_err(self, tb: str) -> None:
        self._unlock_state.setText(f"操作失败：{error_tail(tb)}")

    def _on_unlock_scanned(self, result: dict) -> None:
        from .usecases import panel_view as pvv

        self._unlock_state.setText(pvv.unlock_scan_text(
            result, has_backup=unlock_engine.has_backup(),
            backup_count=unlock_engine.backup_count()))
        self._unlock_list.clear()
        for row in pvv.unlock_hidden_rows(result, unlock_engine.resolve_name):
            self._unlock_list.addItem(QListWidgetItem(row))

    def _on_unlock_applied(self, result: dict) -> None:
        msg = result.get("msg", "")
        self._status.setText(msg)
        self._unlock_state.setText(msg)
        self._unlock_scan()

    def _unlock_restore(self) -> None:
        from .usecases import panel_view as pvv

        if not is_admin():
            self._status.setText(admin_msg("还原电源设置可见性"))
            return
        guard = pvv.unlock_restore_guard(unlock_engine.has_backup())
        if guard:
            self._unlock_state.setText(guard)
            return
        if not confirm(self, "确认还原", "按备份把电源设置的可见性还原到解锁前（含删除原本不存在的属性）？"):
            return
        self._status.setText("正在还原…")
        run_task(unlock_engine.restore, self._on_unlock_restored, on_err=self._on_unlock_err)

    def _on_unlock_restored(self, result: dict) -> None:
        self._status.setText(result.get("msg", ""))
        self._unlock_state.setText(result.get("msg", ""))
        self._unlock_scan()

    def _freq_apply(self, value: int | None = None) -> None:
        if not is_admin():
            self._status.setText(admin_msg("设置处理器最高频率"))
            return
        if value is None:
            value = self._freq_spin.value()
            if not confirm(
                self, "确认设置最高频率",
                f"将把当前电源计划的最大处理器频率设为 {value} MHz（AC 与 DC 均生效）。\n"
                "过低的频率会限制性能；确认理解后继续？",
                danger=True,
            ):
                return
        self._status.setText("正在写入处理器最高频率…")

        def work(v=value):
            guid = get_active_scheme()
            if not guid:
                return {"ok": False, "msg": "读取当前电源计划失败"}
            before = read_max_frequency(guid)
            cur = set_max_frequency(guid, v, v)
            return {"ok": True, "msg": "已应用", "cur": cur, "before": before}

        def on_done(res: dict) -> None:
            if res.get("ok"):
                self._freq_render(res["cur"])
                from ..dashboard.system import format_contrast

                text = format_contrast(
                    res.get("before"), res.get("cur"),
                    [("ac", "处理器最高频率（接电）", _fmt_mhz),
                     ("dc", "处理器最高频率（电池）", _fmt_mhz)],
                )
                self._status.setText("已应用" + ("\n" + text if text else ""))
            else:
                self._status.setText(res.get("msg", "完成"))
                self._freq_status.setText(res.get("msg", "设置失败"))

        def on_error(err: str) -> None:
            self._status.setText(f"设置失败：{error_tail(err)}")
            self._freq_refresh()

        run_task(work, on_done, on_err=on_error)

    def _freq_refresh(self) -> None:
        if not hasattr(self, "_freq_spin"):
            return

        def work():
            guid = get_active_scheme()
            if not guid:
                return {}
            return read_max_frequency(guid)

        def on_done(cur: dict) -> None:
            if not (shiboken6.isValid(self)):
                return
            self._freq_render(cur)

        run_task(
            work,
            on_done,
            on_err=lambda e: self._freq_status.setText(f"读取失败：{error_tail(e)}")
            if hasattr(self, "_freq_status")
            else None,
        )

    def _freq_render(self, cur: dict) -> None:
        from .usecases import panel_view as pvv

        if not hasattr(self, "_freq_spin"):
            return
        self._freq_status.setText(pvv.freq_status_text(cur))
        prefill = pvv.freq_prefill(cur)
        if prefill is not None:
            self._freq_spin.setValue(prefill)

    def _build_lock_card(self) -> QFrame:
        box = SectionCard(
            "电源计划防漂移锁",
            "快照当前电源计划的全部 AC/DC 设置并周期复核，被其他软件或系统自动重置时立即纠正。",
        )
        self._lock_state = StatusPill("未开启", "neutral")
        box.add_header_widget(self._lock_state)
        v = box.body_layout()

        row = QHBoxLayout()
        row.setSpacing(10)
        self._lock_btn = QPushButton("开启防漂移锁")
        self._lock_btn.setObjectName("Primary")
        self._lock_btn.clicked.connect(self._toggle_lock)
        row.addWidget(self._lock_btn)
        row.addWidget(QLabel("复核间隔"))
        self._lock_interval = QSpinBox()
        self._lock_interval.setRange(5, 60)
        self._lock_interval.setSuffix(" 秒")
        self._lock_interval.valueChanged.connect(self._on_lock_interval)
        row.addWidget(self._lock_interval)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _restore_lock_state(self) -> None:
        from .usecases import panel_view as pvv

        state = load_lock_state()
        view = pvv.lock_restore_view(state)
        self._lock_interval.setValue(pvv.lock_interval_seconds(state))
        if view["start"]:
            self._lock_engine.start(state["scheme_guid"], state["snapshot"],
                                    state.get("interval_ms", 10000))
            self._lock_btn.setText(view["btn_text"])
            self._lock_state.set_status(view["state_text"], "ok")

    def _on_lock_status(self, text: str) -> None:
        from .usecases import panel_view as pvv

        if hasattr(self, "_status"):
            self._status.setText(text)
        badge = pvv.lock_status_badge(text)
        if badge is not None and hasattr(self, "_lock_state"):
            tone = "warn" if ("异常" in badge or "失败" in badge) else ("ok" if "已" in badge else "neutral")
            self._lock_state.set_status(badge, tone)

    def _on_lock_interval(self, value: int) -> None:
        self._lock_engine.set_interval(value * 1000)
        self._lock_save_timer.start(400)

    def _flush_lock_interval(self) -> None:
        state = load_lock_state()
        state["interval_ms"] = self._lock_interval.value() * 1000
        save_lock_state(state)

    def _toggle_lock(self) -> None:
        if self._lock_engine.is_running:
            self._lock_engine.stop()
            self._lock_btn.setText("开启防漂移锁")
            self._lock_state.set_status("未开启", "neutral")
            state = load_lock_state()
            state["enabled"] = False
            save_lock_state(state)
            self._status.setText("电源防漂移锁已关闭")
            return
        if not is_admin():
            self._status.setText(admin_msg("开启电源防漂移锁"))
            return
        active = get_active_scheme()
        if not active:
            self._status.setText("读取当前电源计划失败，无法开启锁定。")
            return
        self._lock_btn.setEnabled(False)
        self._status.setText("正在快照当前电源计划…")

        def work(guid=active):
            return snapshot_scheme(guid)

        run_task(
            work,
            self._on_lock_snapshotted,
            on_err=lambda e: (
                self._lock_btn.setEnabled(True),
                self._status.setText(f"快照电源计划失败：{error_tail(e)}"),
            ),
        )

    def _on_lock_snapshotted(self, snap: dict) -> None:
        self._lock_btn.setEnabled(True)
        if not snap:
            self._status.setText("快照为空：当前计划没有可锁定的设置项。")
            return
        interval = self._lock_interval.value() * 1000
        active = get_active_scheme() or ""
        self._lock_engine.start(active, snap, interval)
        self._lock_btn.setText("关闭防漂移锁")
        self._lock_state.set_status("已开启", "ok")
        save_lock_state({
            "enabled": True,
            "scheme_guid": active,
            "snapshot": snap,
            "interval_ms": interval,
        })
        self._status.setText(f"防漂移锁已开启：{len(snap)} 项设置已锁定。")
