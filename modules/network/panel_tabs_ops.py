"""Network panel Hosts/QoS/HypoMux/Adapter/Port/Diagnostics handlers split from ``network/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTableWidgetItem

from ...core.admin import admin_msg, is_admin
from ...core.log import get_logger
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from . import adapter_opt, diagnostics, hosts_opt, hypomux, port_view, qos_policy

logger = get_logger()


class NetworkTabsOpsMixin:
    """Hosts、游戏 QoS、HypoMux、网卡属性、端口监控与路径测试交互动作。"""

    def _refresh_hosts_status(self) -> None:
        st = hosts_opt.get_status()
        scan = hosts_opt.scan_stale_static_hosts()
        stale_cnt = int(scan.get("count") or 0)
        telem_on = bool(st.get("telemetry_blocked"))
        if hasattr(self, "_hosts_telem"):
            self._hosts_telem.setText("移除遥测屏蔽" if telem_on else "屏蔽遥测域名")
        if stale_cnt > 0:
            self._hosts_status.setText(f"⚠ {scan.get('msg')}；建议点击「清理 GitHub/CDN 陈旧 Hosts」。")
            if hasattr(self, "_kpi_hosts_val"):
                self._kpi_hosts_val.setText(f"发现 {stale_cnt} 条静态污染")
            return
        if st["optimized"] or telem_on:
            parts = []
            if st["optimized"]:
                parts.append("安全黑洞")
            if telem_on:
                parts.append("遥测屏蔽")
            txt = " + ".join(parts)
            self._hosts_status.setText(f"当前已开启{txt}（共 {st['entry_count']} 条，零公网静态 IP），可随时还原。")
            if hasattr(self, "_kpi_hosts_val"):
                self._kpi_hosts_val.setText(f"{txt} ({st['entry_count']}条)")
        else:
            self._hosts_status.setText(
                f"内置 {hosts_opt.count_optimized()} 条安全 0.0.0.0 拦截 + {len(hosts_opt.TELEMETRY_DOMAINS)} 条遥测屏蔽（绝不写 GitHub/CDN 静态 IP）。"
            )
            if hasattr(self, "_kpi_hosts_val"):
                self._kpi_hosts_val.setText("干净（无静态污染）")

    def _clean_stale_hosts(self) -> None:
        scan = hosts_opt.scan_stale_static_hosts()
        if int(scan.get("count") or 0) == 0:
            self._set_feedback(scan.get("msg", "未检测到 GitHub/CDN 静态 IP 污染"))
            return
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback("正在清理陈旧 GitHub/CDN 静态 IP 条目…")
        run_task(
            hosts_opt.clean_stale_hosts_ips,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_hosts_status(),
            ),
            on_err=lambda e: self._set_feedback("清理 Hosts 失败：" + error_tail(e)),
        )

    def _toggle_hosts_telem(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        enable = not bool(hosts_opt.get_status().get("telemetry_blocked"))
        self._set_feedback("正在更新 Hosts 遥测屏蔽规则…")

        def work(e=enable):
            return hosts_opt.apply_telemetry_hosts(e)

        def on_ok(r: dict) -> None:
            self._set_feedback(r.get("msg", "完成"))
            self._refresh_hosts_status()

        run_task(
            work,
            on_ok,
            on_err=lambda e: self._set_feedback("更新遥测 Hosts 失败：" + error_tail(e)),
        )

    def _apply_hosts(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        conflicts = hosts_opt.preview_hosts_conflicts()
        if conflicts:
            sample = "\n".join(f"• {ln}" for ln in conflicts[:10])
            more = f"\n… 其余 {len(conflicts) - 10} 条" if len(conflicts) > 10 else ""
            if not confirm(
                self,
                "Hosts 写入前冲突预览",
                f"检测到 {len(conflicts)} 条现有条目将与工具块冲突或属陈旧静态 IP，写入前将备份原文件并接管替换：\n\n"
                + sample
                + more
                + "\n\n确认继续写入 Hosts 吗？",
                danger=True,
            ):
                return
        self._set_feedback("正在应用 Hosts 优化…")

        def work():
            return hosts_opt.apply_optimized_hosts()

        def on_ok(r: dict) -> None:
            self._set_feedback(r.get("msg", "完成"))
            self._refresh_hosts_status()

        run_task(
            work,
            on_ok,
            on_err=lambda e: self._set_feedback("Hosts 优化失败：" + error_tail(e)),
        )

    def _restore_hosts(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback("正在还原 Hosts…")

        def work():
            return hosts_opt.restore_hosts()

        def on_ok(r: dict) -> None:
            self._set_feedback(r.get("msg", "完成"))
            self._refresh_hosts_status()

        run_task(
            work,
            on_ok,
            on_err=lambda e: self._set_feedback("还原 Hosts 失败：" + error_tail(e)),
        )

    def _refresh_qos_status(self) -> None:
        """异步查询 QoS 策略并刷新状态标签（避免 PowerShell 阻塞页面构建）。"""
        self._qos_status.setText("正在查询 QoS 策略…")

        def work():
            try:
                return {"policies": qos_policy.list_qos_policies()}
            except Exception as exc:  # noqa: BLE001
                logger.warning("查询 QoS 策略异常：%s", exc)
                return {"policies": None}

        def on_ok(r: dict) -> None:
            if not shiboken6.isValid(self):
                return
            policies = r.get("policies")
            if policies is None:
                self._qos_status.setText("查询 QoS 策略失败，请稍后重试。")
                if hasattr(self, "_kpi_qos_val"):
                    self._kpi_qos_val.setText("读取失败")
            else:
                self._set_qos_status(policies)

        run_task(
            work,
            on_ok,
            on_err=lambda e: self._qos_status.setText("查询失败：" + error_tail(e)),
        )

    def _set_qos_status(self, policies: list) -> None:
        if policies:
            names = ", ".join(p.get("Name", "") for p in policies)
            self._qos_status.setText(f"已生效策略（{len(policies)} 条）：{names}")
            if hasattr(self, "_kpi_qos_val"):
                self._kpi_qos_val.setText(f"{len(policies)} 条生效")
        else:
            self._qos_status.setText("当前无游戏 QoS 策略。")
            if hasattr(self, "_kpi_qos_val"):
                self._kpi_qos_val.setText("0 条（未开启）")

    def _apply_qos(self, profile: str) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback(f"正在创建「{profile}」游戏 QoS 策略…")

        def work(p=profile):
            return qos_policy.apply_game_qos(p)

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_qos_status(),
            ),
            on_err=lambda e: self._set_feedback("应用 QoS 失败：" + error_tail(e)),
        )

    def _apply_custom_qos(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        exe = self._qos_custom_edit.text().strip()
        if not exe:
            self._set_feedback("请先输入游戏进程名（例如 cs2.exe）。")
            return
        self._set_feedback(f"正在为 {exe} 添加 DSCP 46 优先策略…")
        run_task(
            lambda e=exe: qos_policy.apply_custom_app_qos(e),
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_qos_status(),
            ),
            on_err=lambda e: self._set_feedback("添加自定义 QoS 失败：" + error_tail(e)),
        )

    def _remove_qos(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback("正在移除游戏 QoS 策略…")

        def work():
            return qos_policy.remove_game_qos(None)

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_qos_status(),
            ),
            on_err=lambda e: self._set_feedback("移除 QoS 失败：" + error_tail(e)),
        )

    def _start_hypomux(self) -> None:
        self._set_feedback("正在启动多网卡代理…")

        def work():
            return hypomux.get_proxy().start()

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_hypomux_status(),
            ),
            on_err=lambda e: self._set_feedback("启动 HypoMux 失败：" + error_tail(e)),
        )

    def _stop_hypomux(self) -> None:
        self._set_feedback("正在停止代理…")

        def work():
            return hypomux.get_proxy().stop()

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._refresh_hypomux_status(),
            ),
            on_err=lambda e: self._set_feedback("停止 HypoMux 失败：" + error_tail(e)),
        )

    def _refresh_hypomux_status(self) -> None:
        from .usecases import status_views as sv

        st = hypomux.get_proxy().status()
        self._hm_status.setText(sv.hypomux_status_text(st, hypomux.has_proxy_backup()))

    def _refresh_ports(self) -> None:
        self._port_status.setText("正在读取端口…")
        self._port_refresh.setEnabled(False)

        def work():
            return port_view.list_listeners()

        def on_done(r: dict) -> None:
            from .usecases import status_views as sv

            if not shiboken6.isValid(self):
                return
            self._port_refresh.setEnabled(True)
            if not r.get("ok"):
                self._port_status.setText("读取失败：" + r.get("msg", "未知错误"))
                return
            self._port_status.setText(r.get("msg", ""))
            self._port_rows_cache = sv.port_rows(r)
            self._apply_port_filter(placeholder=sv.PORT_EMPTY_PLACEHOLDER,
                                    empty_color=sv.PORT_EMPTY_COLOR)

        run_task(
            work,
            on_done,
            on_err=lambda e: (
                self._port_refresh.setEnabled(True),
                self._port_status.setText("读取失败：" + error_tail(e)),
            ),
        )

    def _set_feedback(self, msg: str) -> None:
        text = (msg or "").strip()
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _schedule_port_filter(self) -> None:
        self._port_filter_timer.start()

    def _apply_port_filter(
        self,
        *,
        placeholder: str | None = None,
        empty_color: str | None = None,
    ) -> None:
        from .usecases import status_views as sv

        rows = sv.filter_port_rows(
            self._port_rows_cache,
            self._port_proto.currentText(),
            self._port_filter.text(),
        )
        self._port_table.setRowCount(len(rows) or 1)
        for i, (proto, e) in enumerate(rows):
            self._port_table.setItem(i, 0, QTableWidgetItem(proto))
            self._port_table.setItem(i, 1, QTableWidgetItem(e.get("local", "")))
            self._port_table.setItem(i, 2, QTableWidgetItem(str(e.get("pid", ""))))
            self._port_table.setItem(i, 3, QTableWidgetItem(e.get("name", "")))
        if not rows:
            ph = placeholder or sv.PORT_EMPTY_PLACEHOLDER
            col = empty_color or sv.PORT_EMPTY_COLOR
            self._port_table.setItem(0, 0, QTableWidgetItem(ph))
            self._port_table.item(0, 0).setForeground(QColor(col))

    def _apply_adapter(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback("正在优化网卡…")

        def work():
            return adapter_opt.apply_adapter_optimize(None)

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._adapter_status.setText(r.get("msg", "")),
            ),
            on_err=lambda e: self._set_feedback("优化网卡失败：" + error_tail(e)),
        )

    def _restore_adapter(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._set_feedback("正在恢复网卡…")

        def work():
            return adapter_opt.restore_adapter_optimize(None)

        run_task(
            work,
            lambda r: (
                self._set_feedback(r.get("msg", "完成")),
                self._adapter_status.setText(r.get("msg", "")),
            ),
            on_err=lambda e: self._set_feedback("恢复网卡失败：" + error_tail(e)),
        )

    def _run_diagnostics(self) -> None:
        host = self._diag_host.text().strip() or "www.baidu.com"
        url = self._diag_speed_url.text().strip()
        self._set_feedback(f"正在测试 {host}…")

        def work(h=host, u=url):
            return diagnostics.run_diagnostics(h, speed=bool(u), speed_url=u)

        def on_done(r: dict) -> None:
            from .usecases import status_views as sv

            if not shiboken6.isValid(self):
                return
            lines = sv.diagnostics_lines(r)
            self._diag_out.setPlainText("\n".join(lines))
            ping = r.get("ping") or {}
            if ping.get("ok"):
                avg = ping.get("rtt_avg")
                self._diag_rtt_pill.set_status(
                    f"平均延迟 {avg} ms",
                    "ok" if isinstance(avg, (int, float)) and avg < 60 else "warn",
                )
                self._diag_jitter_pill.set_status(f"抖动 {ping.get('jitter')} ms", "accent")
                loss = ping.get("loss")
                self._diag_loss_pill.set_status(
                    f"丢包 {loss}%",
                    "ok" if loss == 0 else "danger",
                )
            else:
                self._diag_rtt_pill.set_status("Ping 失败", "danger")
                self._diag_jitter_pill.set_status("抖动：—", "neutral")
                self._diag_loss_pill.set_status("丢包：—", "danger")
            mtu = (r.get("mtu") or {}).get("mtu")
            self._diag_mtu_pill.set_status(f"MTU {mtu}" if mtu else "MTU 未知", "ok" if mtu else "neutral")
            self._set_feedback(f"{host} 网络路径测试完成。")

        run_task(
            work,
            on_done,
            on_err=lambda e: self._set_feedback("测试失败：" + error_tail(e)),
        )
