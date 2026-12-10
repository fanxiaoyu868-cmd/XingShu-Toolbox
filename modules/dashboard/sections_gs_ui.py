"""Dashboard GameSession card builder & list form helpers split from ``dashboard/panel.py``."""
from __future__ import annotations

import os
import shiboken6
from PySide6.QtCore import Qt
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
    QVBoxLayout,
)

from ...core.log import get_logger
from ...core.ui import error_tail

logger = get_logger()


class DashboardGameSessionUIMixin:
    """每游戏深度配置卡片搭建、档案列表同步与表单收集。"""

    def _build_game_session_card(self) -> QFrame:
        box = QFrame()
        box.setObjectName("Card")
        v = QVBoxLayout(box)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("每游戏深度配置 · 进程自动应用")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self._gs_badge = QLabel("关闭")
        self._gs_badge.setObjectName("ToolBadge")
        head.addWidget(self._gs_badge)
        v.addLayout(head)

        hint = QLabel(
            "按 exe 绑定电源 GUID/params、TCP 开关、网卡快照、备注；"
            "开启自动模式后检测到进程启动即应用（一次）。"
            "Reflex/帧生成仅只读提示，请到 NVIDIA 面板修改。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        row1 = QHBoxLayout()
        self._gs_import = QPushButton("从游戏库导入")
        self._gs_import.setToolTip("把已扫描到的游戏 exe 建成最小 profile，再「抓取深配置」补全电源/网络快照")
        self._gs_import.clicked.connect(self._gs_import_from_games)
        self._gs_capture = QPushButton("抓取深配置")
        self._gs_capture.setToolTip("对选中 exe：记录当前电源 GUID+params、TCP 状态、网卡快照子集")
        self._gs_capture.clicked.connect(self._gs_capture_sel)
        self._gs_preview = QPushButton("预览")
        self._gs_preview.clicked.connect(self._gs_preview_sel)
        self._gs_apply = QPushButton("应用选中")
        self._gs_apply.clicked.connect(self._gs_apply_sel)
        self._gs_del = QPushButton("删除")
        self._gs_del.clicked.connect(self._gs_delete_sel)
        self._gs_auto = QPushButton("开启自动侦测")
        self._gs_auto.clicked.connect(self._gs_toggle_auto)
        self._gs_restore = QPushButton("回切电源")
        self._gs_restore.setToolTip("把选中游戏应用深配置前记下的电源 GUID 激活回来")
        self._gs_restore.clicked.connect(self._gs_restore_power)
        for b in (
            self._gs_import, self._gs_capture, self._gs_preview,
            self._gs_apply, self._gs_del, self._gs_auto, self._gs_restore,
        ):
            row1.addWidget(b)
        row1.addStretch(1)
        v.addLayout(row1)

        self._gs_list = QListWidget()
        self._gs_list.setMaximumHeight(100)
        self._gs_list.currentItemChanged.connect(self._gs_on_select)
        v.addWidget(self._gs_list)

        edit = QHBoxLayout()
        edit.setSpacing(8)
        edit.addWidget(QLabel("exe"))
        self._gs_exe = QLineEdit()
        self._gs_exe.setPlaceholderText("game.exe")
        self._gs_exe.setMaximumWidth(180)
        edit.addWidget(self._gs_exe)
        edit.addWidget(QLabel("名称"))
        self._gs_name = QLineEdit()
        self._gs_name.setPlaceholderText("显示名")
        self._gs_name.setMaximumWidth(140)
        edit.addWidget(self._gs_name)
        edit.addWidget(QLabel("电源"))
        self._gs_power = QComboBox()
        self._gs_power.addItem("（不动电源）")
        try:
            from ..power.profiles import PROFILES

            for plan in PROFILES:
                self._gs_power.addItem(plan)
        except Exception as exc:  # noqa: BLE001
            logger.debug("加载电源档案列表失败：%s", exc)
        self._gs_power.setMaximumWidth(150)
        edit.addWidget(self._gs_power)
        edit.addWidget(QLabel("CoreX"))
        self._gs_sched = QComboBox()
        self._gs_sched.addItem("（不动调度）")
        try:
            from ..sched import presets as sched_presets

            for pr in sched_presets.list_presets():
                pname = pr.get("name") if isinstance(pr, dict) else str(pr)
                if pname:
                    self._gs_sched.addItem(pname)
        except Exception as exc:  # noqa: BLE001 - 调度预设读取失败时仅保留默认选项
            logger.debug("加载 CoreX 调度预设失败：%s", exc)
        self._gs_sched.setToolTip("进游戏自动套用所选 CoreX 调度预设，退出时自动回切")
        self._gs_sched.setMaximumWidth(150)
        edit.addWidget(self._gs_sched)
        edit.addStretch(1)
        v.addLayout(edit)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self._gs_net_tcp = QCheckBox("TCP")
        self._gs_net_afd = QCheckBox("AFD")
        self._gs_net_ndis = QCheckBox("NDIS")
        self._gs_net_tw = QCheckBox("TimedWait")
        self._gs_net_win = QCheckBox("窗口")
        self._gs_win32 = QCheckBox("Win32 前台")
        self._gs_mem = QCheckBox("工作集")
        self._gs_adapter = QCheckBox("网卡优化")
        for w in (
            self._gs_net_tcp, self._gs_net_afd, self._gs_net_ndis,
            self._gs_net_tw, self._gs_net_win, self._gs_win32,
            self._gs_mem, self._gs_adapter,
        ):
            row2.addWidget(w)
        row2.addStretch(1)
        v.addLayout(row2)

        notes_row = QHBoxLayout()
        notes_row.setSpacing(8)
        notes_row.addWidget(QLabel("备注"))
        self._gs_notes = QLineEdit()
        self._gs_notes.setPlaceholderText("例如：FPS 竞技时用 / 日常不自动开")
        notes_row.addWidget(self._gs_notes, 1)
        self._gs_save = QPushButton("保存编辑")
        self._gs_save.clicked.connect(self._gs_save_edit)
        notes_row.addWidget(self._gs_save)
        v.addLayout(notes_row)

        ab_row = QHBoxLayout()
        ab_row.setSpacing(8)
        self._ab_baseline = QPushButton("记基线")
        self._ab_baseline.setToolTip(
            "采一次延迟 / 可用内存 / GPU 占用作为基线（只读，不改系统）"
        )
        self._ab_baseline.clicked.connect(self._ab_mark_baseline)
        ab_row.addWidget(self._ab_baseline)
        self._ab_retest = QPushButton("复测对比")
        self._ab_retest.setToolTip(
            "再采一次与基线对比，写入 effect_ab.json 并展示 delta 文案"
        )
        self._ab_retest.clicked.connect(self._ab_retest_compare)
        ab_row.addWidget(self._ab_retest)
        ab_row.addStretch(1)
        v.addLayout(ab_row)

        self._ab_result = QLabel("效果对比：未记录基线")
        self._ab_result.setObjectName("SubTitle")
        self._ab_result.setWordWrap(True)
        v.addWidget(self._ab_result)

        self._gs_reflex = QLabel("Reflex：检测中…")
        self._gs_reflex.setObjectName("SubTitle")
        self._gs_reflex.setWordWrap(True)
        v.addWidget(self._gs_reflex)

        self._gs_detail = QLabel("")
        self._gs_detail.setObjectName("SubTitle")
        self._gs_detail.setWordWrap(True)
        v.addWidget(self._gs_detail)

        self._gs_watcher = None
        self._gs_timer = None
        self._gs_tick_busy = False
        self._games: list[dict] = []
        self._ab_busy = False
        self._ab_baseline_snap: dict | None = None
        self._ab_baseline_t0: str | None = None
        self._ab_last_summary: str = ""
        self._gs_reload_profiles()
        self._ab_load_initial()

        def _refl_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._gs_reflex.setText("Reflex：检测失败（" + error_tail(e) + "）")

        self._dp_run_task(self._gs_load_reflex, self._gs_on_reflex, on_err=_refl_err)
        return box

    def _gs_reload_profiles(self) -> None:
        from ..gamesession import engine as gs

        self._gs_list.blockSignals(True)
        self._gs_list.clear()
        for p in gs.load_profiles():
            power = p.get("power") or {}
            plan = power.get("plan") or (power.get("guid") or "")[:8]
            item = QListWidgetItem(
                f"{p['name']}  ·  {p['exe']}" + (f"  [{plan}]" if plan else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, p["exe"])
            self._gs_list.addItem(item)
        self._gs_list.blockSignals(False)
        if self._gs_list.count() == 0:
            self._gs_list.addItem(QListWidgetItem("（暂无——先「从游戏库导入」，再「抓取深配置」）"))
        elif self._gs_list.currentRow() < 0:
            self._gs_list.setCurrentRow(0)

    def _gs_on_select(self, current: QListWidgetItem | None, _prev=None) -> None:
        if current is None:
            return
        exe = current.data(Qt.ItemDataRole.UserRole)
        if not exe:
            return
        from ..gamesession import engine as gs

        p = gs.get_profile(exe)
        if not p:
            return
        self._gs_exe.setText(p["exe"])
        self._gs_name.setText(p["name"])
        self._gs_notes.setText(p.get("notes") or "")
        power = p.get("power") or {}
        plan = power.get("plan") or ""
        idx = self._gs_power.findText(plan) if plan else 0
        self._gs_power.setCurrentIndex(max(0, idx))
        sp = str(p.get("sched_preset") or "")
        sidx = self._gs_sched.findText(sp) if sp else 0
        self._gs_sched.setCurrentIndex(max(0, sidx))
        net = p.get("network") or {}
        self._gs_net_tcp.setChecked(bool(net.get("tcp")))
        self._gs_net_afd.setChecked(bool(net.get("afd")))
        self._gs_net_ndis.setChecked(bool(net.get("ndis")))
        self._gs_net_tw.setChecked(bool(net.get("timed_wait")))
        self._gs_net_win.setChecked(bool(net.get("windows")))
        self._gs_win32.setChecked(bool(p.get("win32_foreground")))
        self._gs_mem.setChecked(bool(p.get("clean_working_set")))
        self._gs_adapter.setChecked(bool(p.get("adapter_opt")))
        self._ab_redraw_from_memory()

    def _gs_import_from_games(self) -> None:
        from ...core.ui import error_tail, notify

        self._gs_detail.setText("正在扫描 Steam / Epic / 本地游戏库…")

        def work():
            from ...core.result import Result
            from ..gamesession import engine as gs
            from ..gamesession.library_scan import discover_installed_games

            dlss_list = list(self._games or [])
            if not dlss_list:
                try:
                    from ..dlss import games as dlss_games

                    dlss_list = list((dlss_games.scan_games() or {}).get("games") or [])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("auto scan dlss games failed: %s", exc)
                    dlss_list = []

            discovered = discover_installed_games(dlss_list)
            added = 0
            sources: set[str] = set()
            for item in discovered:
                res = gs.upsert_profile(
                    {
                        "exe": item["exe"],
                        "name": item.get("name") or item["exe"],
                        "clean_working_set": True,
                    },
                    merge=True,
                )
                if res.get("ok"):
                    added += 1
                    sources.add(str(item.get("source") or "本地"))
            if added == 0:
                seeds = [
                    "deltaforceclient-win64-shipping.exe",
                    "naraka.bladepoint.exe",
                ]
                r = gs.import_from_disk_scan(seeds)
                return Result(
                    ok=True,
                    msg=r.get("msg", "导入完成"),
                    extra={"dlss": dlss_list, "added": len(seeds), "fallback": True},
                ).as_dict()
            src_txt = " / ".join(sorted(sources))
            return Result(
                ok=True,
                msg=f"已从 {src_txt} 发现并合并 {added} 款游戏配置（绝不覆盖已有深配置）",
                extra={"dlss": dlss_list, "added": added, "fallback": False},
            ).as_dict()

        def on_done(payload: dict) -> None:
            if not shiboken6.isValid(self):
                return
            self._games = list(payload.get("dlss") or [])
            msg = str(payload.get("msg") or "导入完成")
            self._gs_detail.setText(msg)
            self._gs_reload_profiles()
            notify(
                self,
                "游戏库扫描完成",
                msg,
                tone="ok" if not payload.get("fallback") else "info",
            )

        def on_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._gs_detail.setText(f"扫描失败：{error_tail(e)}")

        self._dp_run_task(work, on_done, on_err=on_err)

    def _gs_collect_form(self) -> dict | None:
        exe = self._gs_exe.text().strip().lower()
        if not exe.endswith(".exe") and exe:
            exe = exe + ".exe"
        if not exe:
            self._gs_detail.setText("请填写 exe 文件名（如 game.exe）。")
            return None
        plan = self._gs_power.currentText()
        if plan.startswith("（"):
            plan = ""
        sched_preset = self._gs_sched.currentText()
        if sched_preset.startswith("（"):
            sched_preset = ""
        return {
            "exe": exe,
            "name": self._gs_name.text().strip() or exe,
            "notes": self._gs_notes.text().strip(),
            "power_plan": plan,
            "power": {"plan": plan},
            "sched_preset": sched_preset,
            "network": {
                "tcp": self._gs_net_tcp.isChecked(),
                "afd": self._gs_net_afd.isChecked(),
                "ndis": self._gs_net_ndis.isChecked(),
                "timed_wait": self._gs_net_tw.isChecked(),
                "windows": self._gs_net_win.isChecked(),
            },
            "win32_foreground": self._gs_win32.isChecked(),
            "clean_working_set": self._gs_mem.isChecked(),
            "adapter_opt": self._gs_adapter.isChecked(),
        }

    def _gs_save_edit(self) -> None:
        from ..gamesession import engine as gs

        data = self._gs_collect_form()
        if not data:
            return
        old = gs.get_profile(data["exe"]) or {}
        power_old = old.get("power") or {}
        if not data["power_plan"]:
            data["power"] = {
                "plan": "",
                "guid": power_old.get("guid") or "",
                "params": power_old.get("params"),
                "scheme_snapshot": power_old.get("scheme_snapshot"),
            }
        if old.get("adapter_snapshot") is not None:
            data["adapter_snapshot"] = old["adapter_snapshot"]
        r = self._gs_store(gs.upsert_profile, data)
        self._gs_detail.setText(r.get("msg", ""))
        self._gs_reload_profiles()
