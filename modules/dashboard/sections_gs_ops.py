"""Dashboard GameSession operations, auto-watcher & Reflex probe split from ``dashboard/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt, QTimer

from ...core.admin import admin_msg, is_admin
from ...core.config import poll_interval_ms
from ...core.log import get_logger
from ...core.ui import error_tail, notify

logger = get_logger()


class DashboardGameSessionOpsMixin:
    """每游戏深度配置抓取/删改、自动侦测 watcher 轮询与 Reflex 读取。"""

    def _gs_capture_sel(self) -> None:
        data = self._gs_collect_form()
        if not data:
            return
        if not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("抓取深配置（读电源方案快照）"))
            return
        from ..gamesession import engine as gs

        def work():
            plan = data.get("power_plan") or ""
            return gs.capture_deep(
                exe=data["exe"],
                name=data["name"],
                notes=data.get("notes") or "",
                power_plan=plan,
                network=data.get("network"),
                adapter_opt=bool(data.get("adapter_opt")),
            )

        def on_done(p: dict) -> None:
            if not shiboken6.isValid(self):
                return
            r = self._gs_store(gs.upsert_profile, p)
            self._gs_detail.setText(r.get("msg", ""))
            self._gs_reload_profiles()
            self._gs_on_select(self._gs_list.currentItem())

        def on_err(e: str) -> None:
            if shiboken6.isValid(self):
                self._gs_detail.setText(error_tail(e))

        self._dp_run_task(work, on_done, on_err=on_err)

    def _selected_profile(self) -> dict | None:
        row = self._gs_list.currentItem()
        if not row or not row.data(Qt.ItemDataRole.UserRole):
            self._gs_detail.setText("请先在列表中选择一个游戏配置。")
            return None
        exe = row.data(Qt.ItemDataRole.UserRole)
        from ..gamesession import engine as gs

        return gs.get_profile(exe)

    def _gs_store(self, op, *args, **kwargs) -> dict:
        """统一 profile 存取入口：把备份硬失败转成可见错误。"""
        try:
            return op(*args, **kwargs)
        except OSError as exc:
            logger.warning("profile store failed: %s", exc)
            return {"ok": False, "msg": f"保存失败（{exc}）；配置未改动"}

    def _gs_delete_sel(self) -> None:
        p = self._selected_profile()
        if not p:
            return
        from ..gamesession import engine as gs

        r = self._gs_store(gs.remove_profile, p["exe"])
        self._gs_detail.setText(r.get("msg", ""))
        self._gs_reload_profiles()

    def _gs_restore_power(self) -> None:
        p = self._selected_profile()
        if not p:
            return
        if not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("回切电源"))
            return
        if not self._dp_confirm(
            self, "确认回切电源",
            f"将把系统电源方案切回「{p['name']}」应用前的方案。\n是否继续？",
            danger=True,
        ):
            return
        from ..gamesession import engine as gs

        r = gs.restore_power_to_before(p["exe"])
        self._gs_detail.setText(r.get("msg", ""))

    def _gs_toggle_auto(self) -> None:
        from ..gamesession.watcher import get_shared_watcher

        if self._gs_timer is not None:
            self._gs_timer.stop()
            self._gs_timer = None
            _bg_running = self._gs_watcher is not None and not self._gs_watcher.stopped
            self._gs_badge.setText("后台运行中" if _bg_running else "关闭")
            self._gs_auto.setText("开启自动侦测")
            self._gs_detail.setText("首页轮询已停（若已开 game_session_auto，后台仍生效）")
            return
        if not is_admin():
            self._dp_alert(self, "需要管理员", admin_msg("自动侦测游戏"))
            return
        gs_ms = poll_interval_ms("gs")
        gs_sec = max(1, gs_ms // 1000)
        if not self._dp_confirm(
            self, "确认开启自动侦测",
            f"开启后每 {gs_sec} 秒检测已配置的游戏进程，命中时**自动应用**其深配置"
            "（改电源/网络/注册表），游戏退出时按配置回切。\n是否继续？",
            danger=True,
        ):
            return
        try:
            from ...core.config import get_config

            cfg = get_config()
            restore_exit = bool(cfg.get("game_session_restore_exit", True))
            restore_net = bool(cfg.get("game_session_restore_network", True))
            restore_adapter = bool(cfg.get("game_session_restore_adapter", True))
        except Exception:  # noqa: BLE001
            restore_exit = True
            restore_net = True
            restore_adapter = True
        self._gs_watcher = get_shared_watcher(
            interval_ms=gs_ms,
            restore_power_on_exit=restore_exit,
            restore_network_on_exit=restore_net,
            restore_adapter_on_exit=restore_adapter,
        )
        self._gs_timer = QTimer(self)
        self._gs_timer.setInterval(gs_ms)
        self._gs_timer.timeout.connect(self._gs_tick)
        self._gs_timer.start()
        self._gs_badge.setText("开启")
        self._gs_auto.setText("关闭自动侦测")
        self._gs_detail.setText(
            f"每 {gs_sec} 秒检查已配置的游戏进程…（共享 watcher）"
            + ("（退出回切电源：开）" if restore_exit else "（退出回切电源：关）")
            + ("（回切网络/网卡：开）" if (restore_net or restore_adapter) else "")
        )

    def _gs_tick(self) -> None:
        if self._gs_watcher is None or self._gs_tick_busy:
            return
        self._gs_tick_busy = True

        def work():
            return self._gs_watcher.tick()

        def on_done(hit) -> None:
            self._gs_tick_busy = False
            if not shiboken6.isValid(self):
                return
            if hit:
                self._gs_detail.setText(
                    f"检测到「{hit['name']}」并{'成功' if hit['ok'] else '尝试'}应用：{hit['msg']}"
                )
                notify(
                    self,
                    f"游戏护航已触发：{hit['name']}",
                    str(hit.get("msg", "")),
                    tone="ok" if hit.get("ok") else "warn",
                )
                return
            exit_info = self._gs_watcher.last_exit if self._gs_watcher else None
            if exit_info and not exit_info.get("noop"):
                self._gs_detail.setText(
                    f"「{exit_info['exe']}」已退出：{exit_info.get('msg', '')}"
                )
                notify(
                    self,
                    f"游戏已退出 · 已回切：{exit_info['exe']}",
                    str(exit_info.get("msg", "")),
                    tone="info",
                )

        def on_err(e: str) -> None:
            self._gs_tick_busy = False
            logger.debug("gs tick failed: %s", e)

        self._dp_run_task(work, on_done, on_err=on_err)

    def _gs_load_reflex(self) -> dict:
        from ..gamesession import reflex

        return reflex.detect_status()

    def _gs_on_reflex(self, r: dict) -> None:
        if not shiboken6.isValid(self):
            return
        items = r.get("items") or []
        if items:
            first = items[0]
            self._gs_reflex.setText(
                f"Reflex：{first.get('state', '—')} · {first.get('hint', '')[:60]}"
            )
        else:
            self._gs_reflex.setText("Reflex：未检测到可读键，请用 NVIDIA 面板查看")
