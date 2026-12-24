"""Dashboard scene presets, diagnosis & A/B compare sections split from ``dashboard/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
)

from ...core.admin import admin_msg, is_admin
from ...core.ui import error_tail, notify
from ...core.widgets import StatusPill


class DashboardAbDiagnoseMixin:
    """场景档一键切换、诊断推荐、盘点回滚与效果 A/B 对比。"""

    def _build_scene_card(self) -> QFrame:
        box = QFrame()
        box.setObjectName("SectionCard")
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("场景档（一键切换）")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self._scene_badge = StatusPill("未应用", "neutral")
        head.addWidget(self._scene_badge)
        v.addLayout(head)

        hint = QLabel(
            "点击任意场景卡弹出「Before→After 差异预演」，确认后自动建快照并应用；"
            "支持从首页/托盘 1 键还原上个场景。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        self._scene_btns: dict[str, QPushButton] = {}
        self._scene_cards: dict[str, QFrame] = {}
        self._scene_labels: dict[str, str] = {
            "esports": "极致竞技",
            "unbox": "新机开箱",
            "meeting": "创作办公",
            "silent": "静音续航",
        }
        _scene_sub = {
            "esports": "高性能 · 前台 · 网络加速",
            "unbox": "均衡 · 低风险推荐调优",
            "meeting": "均衡 · CPU 活跃 · 不动网卡",
            "silent": "静音省电 · 温和内存清理",
        }
        for key, label in self._scene_labels.items():
            card = QFrame()
            card.setObjectName("SceneCard")
            card.setProperty("active", False)
            cv = QVBoxLayout(card)
            cv.setContentsMargins(12, 10, 12, 10)
            cv.setSpacing(4)
            btn = QPushButton(label)
            btn.setObjectName("CompactBtn")
            btn.setToolTip(f"预演并切换「{label}」场景档")
            btn.clicked.connect(lambda _=False, k=key: self._run_scene(k))
            sub_lbl = QLabel(_scene_sub[key])
            sub_lbl.setObjectName("ToolDesc")
            sub_lbl.setWordWrap(True)
            cv.addWidget(btn)
            cv.addWidget(sub_lbl)
            self._scene_btns[key] = btn
            self._scene_cards[key] = card
            row.addWidget(card, 1)
        v.addLayout(row)

        opt_row = QHBoxLayout()
        self._scene_opt = QCheckBox("预演默认勾选可选深度步骤（如服务精简 / 内存修剪）")
        self._scene_opt.setToolTip(
            "电竞：「游戏机推荐精简」服务组；静音：内存工作集清理。"
        )
        opt_row.addWidget(self._scene_opt)
        opt_row.addStretch(1)
        v.addLayout(opt_row)

        row2 = QHBoxLayout()
        self._scene_restore = QPushButton("恢复场景前状态")
        self._scene_restore.setToolTip("回切应用场景档前的电源方案；若曾应用可选服务组则一并还原")
        self._scene_restore.clicked.connect(self._run_scene_restore)
        row2.addWidget(self._scene_restore)
        self._diagnose_btn = QPushButton("一键诊断")
        self._diagnose_btn.setToolTip(
            "只读采样延迟/可用内存/GPU/CPU，启发式识别瓶颈并推荐场景档或网络加速；"
            "诊断本身不改系统，应用推荐需管理员并二次确认。"
        )
        self._diagnose_btn.clicked.connect(self._run_diagnose)
        row2.addWidget(self._diagnose_btn)
        self._diag_apply_btn = QPushButton("应用推荐")
        self._diag_apply_btn.setToolTip("应用「一键诊断」给出的推荐（系统级写需管理员 + 二次确认）")
        self._diag_apply_btn.clicked.connect(self._run_apply_diagnosis)
        self._diag_apply_btn.setEnabled(False)
        row2.addWidget(self._diag_apply_btn)
        self._rollback_btn = QPushButton("已改项盘点")
        self._rollback_btn.setToolTip("只读盘点当前各模块已生效的可恢复备份条目，不修改系统")
        self._rollback_btn.clicked.connect(self._run_rollback_inspect)
        row2.addWidget(self._rollback_btn)
        self._rollback_detail_btn = QPushButton("改动明细")
        self._rollback_detail_btn.setToolTip("打开「我的改动」可视化回滚中心：查看备份与审计，并按模块精准还原")
        self._rollback_detail_btn.clicked.connect(self.open_rollback_center)
        row2.addWidget(self._rollback_detail_btn)
        row2.addStretch(1)
        v.addLayout(row2)

        self._scene_detail = QLabel("")
        self._scene_detail.setObjectName("SubTitle")
        self._scene_detail.setWordWrap(True)
        v.addWidget(self._scene_detail)

        health_row = QHBoxLayout()
        health_cap = QLabel("系统健康与问题直达（点击异常项可一键修复或定位调优页）")
        health_cap.setObjectName("CardTitle")
        health_row.addWidget(health_cap, 1)
        self._health_fix_btn = QPushButton("定位 / 修复选中项")
        self._health_fix_btn.setObjectName("CompactPrimary")
        self._health_fix_btn.setEnabled(False)
        self._health_fix_btn.clicked.connect(self._run_health_fix)
        health_row.addWidget(self._health_fix_btn)
        v.addLayout(health_row)

        self._health_empty_hint = QLabel("尚未体检 — 点击上方「一键诊断」或「立即体检」后在此展示异常项与直达入口")
        self._health_empty_hint.setObjectName("ToolDesc")
        self._health_empty_hint.setWordWrap(True)
        v.addWidget(self._health_empty_hint)

        self._health_list = QListWidget()
        self._health_list.setWordWrap(True)
        self._health_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._health_list.setMaximumHeight(175)
        self._health_list.setVisible(False)
        self._health_list.currentItemChanged.connect(self._on_health_item_changed)
        self._health_list.itemDoubleClicked.connect(lambda _it: self._run_health_fix())
        v.addWidget(self._health_list)

        self._scene_busy = False
        self._diag_busy = False
        self._rollback_busy = False
        self._diag_result: dict | None = None
        self._health_items: list[dict] = []
        self._refresh_scene_badge()
        return box

    def _on_health_item_changed(self, current, _prev=None) -> None:
        item_data = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        can_act = isinstance(item_data, dict) and not bool(item_data.get("ok", True))
        self._health_fix_btn.setEnabled(can_act)

    def _run_health_fix(self) -> None:
        cur = self._health_list.currentItem()
        data = cur.data(Qt.ItemDataRole.UserRole) if cur is not None else None
        if not isinstance(data, dict):
            return
        key = str(data.get("key") or "")
        win = self.window()
        nav = getattr(win, "navigate_to", None)

        if key == "restore_points":
            if not is_admin():
                self._dp_alert(self, "需要管理员", admin_msg("创建系统还原点"))
                return
            if not self._dp_confirm(
                self, "创建系统还原点",
                "检测到近期无系统还原点，是否立即调用 Windows 系统保护创建还原点？",
            ):
                return
            from ...core.restore_point import create_restore_point

            self._dp_run_task(
                lambda: create_restore_point("星枢工具箱-健康体检修复"),
                lambda res: notify(
                    self,
                    "还原点已创建" if res.get("ok") else "创建未成功",
                    str(res.get("msg", "")),
                    tone="ok" if res.get("ok") else "warn",
                ),
                on_err=lambda e: notify(self, "创建失败", error_tail(e), tone="error"),
            )
            return
        if key == "gaming_readiness":
            self._run_scene("unbox")
            return
        target_map = {
            "vbs": ("tweaks", "VBS"),
            "pagefile": ("tweaks", "内存"),
            "uac": ("tweaks", ""),
            "windows_update": ("tweaks", "更新"),
            "gpu_driver": ("dlss", ""),
        }
        if key in target_map and callable(nav):
            pid, q = target_map[key]
            nav(pid, q)
            notify(self, "已定位优化模块", f"已为你跳转到对应页面排查「{data.get('label', key)}」", tone="info")
            return
        notify(self, "提示", str(data.get("hint") or "请根据右侧体检说明手动核查"), tone="info")

    def _run_apply_diagnosis(self) -> None:
        if self._diag_busy or self._scene_busy:
            return
        r = self._diag_result
        if not r:
            self._dp_alert(self, "一键诊断", "请先执行「一键诊断」。", level="warn")
            return
        from ..diagnose import engine as diag

        recs = r.get("recommendations") or []
        target = next(
            (x for x in recs if x.get("key") != "keep_current" and (x.get("scene") or x.get("action"))),
            None,
        )
        if not target:
            self._dp_alert(self, "一键诊断", "当前推荐为「保持现状」，无需应用。")
            return
        key = str(target.get("key") or "")
        need_admin = bool(target.get("scene"))
        if need_admin and not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("应用场景档推荐"))
            return
        if not self._dp_confirm(
            self,
            "确认应用诊断推荐",
            f"推荐：{target.get('steps_desc') or target.get('key')}\n"
            f"理由：{target.get('reason') or ''}\n\n"
            "可能修改电源/网络等系统设置，是否继续？",
            danger=True,
        ):
            return

        def work(k=key):
            return diag.apply_recommendation(k)

        def on_done(res: dict) -> None:
            if not shiboken6.isValid(self):
                return
            self._diag_apply_btn.setEnabled(False)
            self._scene_detail.setText(str((res or {}).get("msg", "")))
            self._refresh_scene_badge()

        def on_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._scene_detail.setText(error_tail(e))

        self._dp_run_task(work, on_done, on_err=on_err)

    def _run_rollback_inspect(self) -> None:
        if self._rollback_busy or self._diag_busy or self._scene_busy:
            return
        self._rollback_busy = True
        self._rollback_btn.setEnabled(False)
        self._rollback_btn.setText("盘点中…")
        if shiboken6.isValid(self):
            self._scene_detail.setText("正在只读盘点各模块备份存储…")

        def work():
            from ..tweaks import rollback_report
            return rollback_report.build_report()

        def on_done(r: dict) -> None:
            self._rollback_busy = False
            if shiboken6.isValid(self):
                self._rollback_btn.setEnabled(True)
                self._rollback_btn.setText("已改项盘点")
                from ..tweaks import rollback_report
                self._scene_detail.setText(rollback_report.format_summary(r))

        def on_err(e: str) -> None:
            self._rollback_busy = False
            if shiboken6.isValid(self):
                self._rollback_btn.setEnabled(True)
                self._rollback_btn.setText("已改项盘点")
                self._scene_detail.setText(f"盘点失败：{error_tail(e)}")

        self._dp_run_task(work, on_done, on_err=on_err)

    def _refresh_scene_badge(self) -> None:
        active_key = ""
        try:
            from ..scenes.engine import SCENES, get_current_scene

            key = get_current_scene()
            if key and key in SCENES:
                active_key = key
                self._scene_badge.set_status(SCENES[key]["name"], "accent")
            else:
                self._scene_badge.set_status("未应用", "neutral")
        except Exception:  # noqa: BLE001
            self._scene_badge.set_status("未应用", "neutral")
        for k, card in getattr(self, "_scene_cards", {}).items():
            is_act = bool(k == active_key)
            if card.property("active") != is_act:
                card.setProperty("active", is_act)
                st = card.style()
                if st is not None:
                    st.unpolish(card)
                    st.polish(card)

    def _run_scene(self, key: str) -> None:
        if self._scene_busy:
            return
        if not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("场景档"))
            return
        from ..scenes.engine import SCENES
        from ..scenes.preview_ui import ScenePreviewDialog

        cfg = SCENES.get(key)
        if not cfg:
            self._dp_alert(self, "场景档", f"未知场景：{key}", level="warn")
            return
        dlg_preview = ScenePreviewDialog(
            key,
            include_optional=self._scene_opt.isChecked(),
            parent=self,
        )
        if dlg_preview.exec() != dlg_preview.DialogCode.Accepted:
            return
        include_optional = dlg_preview.include_optional()
        self._scene_opt.setChecked(include_optional)
        from ...core.multistep import MultiStepController, MultiStepDialog
        from ..scenes import engine as scenes

        n = 1
        if cfg.get("win32"):
            n += 1
        if cfg.get("network_master"):
            n += 1
        if cfg.get("safe_tweaks_only"):
            n += 1
        if include_optional and (cfg.get("optional_services") or cfg.get("optional_working_set")):
            n += 1
        ctrl = MultiStepController()
        dlg = MultiStepDialog(self, f"场景档 · {cfg['name']}", max(1, n))
        dlg.bind(ctrl)

        def work(c=ctrl, k=key, opt=include_optional):
            return scenes.apply_scene(k, c, include_optional=opt)

        def on_done(r: dict) -> None:
            self._scene_busy = False
            if not shiboken6.isValid(self):
                return
            for b in self._scene_btns.values():
                b.setEnabled(True)
            self._scene_detail.setText(r.get("msg", ""))
            self._refresh_scene_badge()
            notify(
                self,
                f"已切换至「{cfg['name']}」" if r.get("ok") else "场景切换部分失败",
                "快照已保存，可随时一键还原",
                tone="ok" if r.get("ok") else "warn",
                action_text="撤销回滚",
                on_action=self._run_scene_restore,
            )

        def on_err(e: str) -> None:
            self._scene_busy = False
            if not shiboken6.isValid(self):
                return
            for b in self._scene_btns.values():
                b.setEnabled(True)
            self._scene_detail.setText(error_tail(e))

        self._scene_busy = True
        for b in self._scene_btns.values():
            b.setEnabled(False)
        self._dp_run_task(work, on_done, on_err=on_err)
        dlg.exec()

    def _run_scene_restore(self) -> None:
        if self._scene_busy:
            return
        if not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("恢复场景档"))
            return
        if not self._dp_confirm(
            self,
            "确认恢复场景前状态",
            "将回切场景档应用前的电源方案（若曾应用可选服务组则一并还原）。\n是否继续？",
            danger=True,
        ):
            return
        from ..scenes import engine as scenes

        def work():
            return scenes.restore_scene()

        def on_done(r: dict) -> None:
            if shiboken6.isValid(self):
                self._scene_detail.setText(r.get("msg", ""))
                self._refresh_scene_badge()

        def on_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._scene_detail.setText(error_tail(e))

        self._dp_run_task(work, on_done, on_err=on_err)

    def _ab_load_initial(self) -> None:
        from .effect_ab import load_last_compare

        def work():
            return load_last_compare()

        def on_done(data: dict | None) -> None:
            if not shiboken6.isValid(self) or self._ab_busy:
                return
            self._ab_fill_from_store(data)

        def on_err(_e: str) -> None:
            pass

        self._dp_run_task(work, on_done, on_err=on_err)

    def _ab_fill_from_store(self, data: dict | None) -> None:
        from .ab_score import format_result_text
        from .effect_ab import apply_fill_result

        data_d = data if isinstance(data, dict) else {}
        self._ab_baseline_snap, body, self._ab_baseline_t0 = apply_fill_result(
            self._ab_baseline_snap, data, self._ab_baseline_t0
        )
        if data_d.get("summary") and data_d.get("after"):
            body = format_result_text(
                str(data_d["summary"]),
                data_d.get("before"),
                data_d.get("after"),
            )
            self._ab_last_summary = body
        else:
            self._ab_last_summary = ""
        self._ab_result.setText(f"效果对比：{body}")

    def _ab_redraw_from_memory(self) -> None:
        from .effect_ab import snap_inline

        if self._ab_last_summary:
            self._ab_result.setText(f"效果对比：{self._ab_last_summary}")
        elif isinstance(self._ab_baseline_snap, dict):
            self._ab_result.setText(
                "效果对比：基线已记录 — " + snap_inline(self._ab_baseline_snap)
            )
        else:
            self._ab_result.setText("效果对比：未记录基线")

    def _ab_mark_baseline(self) -> None:
        self._ab_start_capture(kind="baseline")

    def _ab_retest_compare(self) -> None:
        self._ab_start_capture(kind="compare")

    def _ab_start_capture(self, kind: str, auto: bool = False) -> None:
        if self._ab_busy:
            return
        from .effect_ab import capture_snapshot

        self._ab_busy = True
        self._ab_baseline.setEnabled(False)
        self._ab_retest.setEnabled(False)
        self._ab_result.setText("效果对比：采样中…")

        def work():
            return capture_snapshot()

        def on_done(snap: dict) -> None:
            self._ab_busy = False
            if not shiboken6.isValid(self):
                return
            self._ab_baseline.setEnabled(True)
            self._ab_retest.setEnabled(True)
            self._ab_finish_capture(kind, snap, auto=auto)

        def on_err(e: str) -> None:
            self._ab_busy = False
            if not shiboken6.isValid(self):
                return
            self._ab_baseline.setEnabled(True)
            self._ab_retest.setEnabled(True)
            if auto:
                return
            self._ab_result.setText(f"效果对比：采样失败 — {error_tail(e)}")

        self._dp_run_task(work, on_done, on_err=on_err)

    def _ab_finish_capture(self, kind: str, snap: dict, auto: bool = False) -> None:
        from .ab_score import format_result_text
        from .effect_ab import (
            build_baseline_payload,
            build_compare_payload,
            load_last_compare,
            save_last_compare,
            snap_inline,
        )

        if not snap.get("ok"):
            if auto:
                return
            self._ab_result.setText(
                f"效果对比：三项指标均采样失败（{snap.get('msg', '')}）"
            )
            return
        if kind == "baseline":
            payload = build_baseline_payload(snap)
            saved = save_last_compare(payload)
            self._ab_baseline_snap = dict(snap)
            self._ab_baseline_t0 = payload["t0"]
            self._ab_last_summary = ""
            prefix = "应用后已自动记基线" if auto else "基线已记录"
            self._ab_result.setText(
                f"效果对比：{prefix} — "
                + snap_inline(snap)
                + ("" if saved else "（落盘失败，仅本次会话有效）")
            )
            return
        before = self._ab_baseline_snap
        before_t0 = self._ab_baseline_t0
        if not isinstance(before, dict):
            stored = load_last_compare() or {}
            cand = stored.get("before")
            before = cand if isinstance(cand, dict) else None
            if isinstance(before, dict):
                t0 = stored.get("t0")
                before_t0 = t0 if isinstance(t0, str) and t0 else None
        if not before:
            self._ab_result.setText(
                "效果对比：尚无基线，请先点「记基线」再「复测对比」。"
            )
            return
        payload = build_compare_payload(before, snap, t0=before_t0)
        saved = save_last_compare(payload)
        self._ab_baseline_snap = dict(snap)
        self._ab_baseline_t0 = payload["t1"]
        body = format_result_text(payload["summary"], before, snap)
        self._ab_last_summary = body
        text = f"效果对比：{body}"
        if not saved:
            text += "（落盘失败，仅本次会话有效）"
        self._ab_result.setText(text)

    def _ab_auto_baseline_after_apply(self) -> None:
        self._ab_start_capture(kind="baseline", auto=True)
