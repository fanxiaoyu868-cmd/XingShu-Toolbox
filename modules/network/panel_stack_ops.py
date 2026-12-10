"""Network panel DNS, TCP protocol stack, Netsh & MTU actions split from ``network/panel.py``."""
from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import QPushButton

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from . import xlst_ext
from .optimizer import (
    DNS_PRESETS,
    afd_tweak,
    afd_tweak_status,
    detect_mtu,
    dns_backups,
    get_dns,
    list_adapters,
    ndis_tweak,
    ndis_tweak_status,
    probe_network_stack,
    restore_dns,
    set_dns,
    tcp_fastopen_status,
    tcp_fastopen_tweak,
    tcp_global_optimize,
    tcp_global_status,
    tcp_timed_wait_delay,
    tcp_timed_wait_status,
    tcp_tweak,
    tcp_tweak_status,
    tcp_windows_at_tcpip,
    tcp_windows_status,
)


class NetworkStackOpsMixin:
    """适配器 DNS 测速切换、TCP/AFD/NDIS/Netsh 双层核验与 MTU 探测逻辑。"""

    def _refresh_adapters(self) -> None:
        self._admin_warn.setVisible(not is_admin())
        run_task(
            list_adapters,
            self._on_adapters,
            on_err=lambda e: self._set_feedback("读取网卡失败：" + error_tail(e)),
        )

    def _on_adapters(self, names: list[str]) -> None:
        if not shiboken6.isValid(self):
            return
        cur = self._adapter.currentText()
        self._adapter.blockSignals(True)
        self._adapter.clear()
        self._adapter.addItems(names or ["（无可用适配器）"])
        if cur and cur in (names or []):
            self._adapter.setCurrentText(cur)
        self._adapter.blockSignals(False)
        self._refresh_current_dns()

    def _refresh_current_dns(self) -> None:
        from .usecases import status_views as sv

        adapter = self._adapter.currentText()
        if not adapter or adapter.startswith("（"):
            self._dns_current_lbl.setText(sv.dns_status_text(None, adapter))
            self._kpi_dns_val.setText("未检测到活动网卡")
            return
        self._dns_current_lbl.setText(f"正在读取网卡「{adapter}」当前 DNS…")

        def work(a=adapter):
            return get_dns(a)

        def on_ok(info) -> None:
            if not shiboken6.isValid(self):
                return
            self._dns_current_lbl.setText(sv.dns_status_text(info, adapter))
            if info:
                servers = info.get("servers") or []
                mode = "DHCP" if info.get("dhcp") else "静态"
                self._kpi_dns_val.setText(f"{adapter} · {mode}\n{servers[0] if servers else '自动'}")
            else:
                self._kpi_dns_val.setText(f"{adapter} · 读取受限")

        run_task(
            work,
            on_ok,
            on_err=lambda _e: self._dns_current_lbl.setText(sv.dns_status_text(None, adapter)),
        )

    def _apply_dns(self, name: str) -> None:
        adapter = self._adapter.currentText()
        if adapter.startswith("（"):
            self._set_feedback("请先选择网络适配器。")
            return
        servers = DNS_PRESETS[name]

        def work(a=adapter, s=servers):
            return set_dns(a, s)

        def done(r):
            if not shiboken6.isValid(self):
                return
            self._set_feedback(
                (("DNS 已设为" + name) + (r[1] or "")).strip()
                if r[0] == 0 else f"设置失败：{r[1]}"
            )
            self._sync_dns_restore_btn()
            self._refresh_current_dns()

        run_task(
            work,
            done,
            on_err=lambda e: self._set_feedback("设置 DNS 失败：" + error_tail(e)),
        )

    def _sync_dns_restore_btn(self) -> None:
        names = dns_backups()
        self._dns_restore_btn.setEnabled(bool(names))
        self._dns_restore_btn.setText(
            f"恢复原 DNS ({len(names)})" if names else "恢复原 DNS"
        )
        self._dns_restore_btn.setToolTip(
            ("可还原网卡：" + "、".join(names)) if names else "暂无本工具改写过的 DNS 备份记录"
        )

    def _restore_dns(self) -> None:
        names = dns_backups()
        if not names:
            self._set_feedback("没有本工具记录的原始 DNS，无需恢复。")
            return
        if not confirm(
            self,
            "确认恢复 DNS",
            f"将把 {len(names)} 个网卡写回本工具记录的原始 DNS：{'、'.join(names)}。是否继续？",
        ):
            return

        def work():
            ok = restore_dns()
            return (0, "已恢复原 DNS") if ok else (1, "部分网卡恢复失败，备份已保留可重试")

        self._run_cmd(
            work,
            "已恢复原 DNS",
            then=lambda: (self._sync_dns_restore_btn(), self._refresh_current_dns()),
        )

    def _benchmark_dns(self) -> None:
        self._set_feedback("正在并发测速内置公共 DNS（UDP/53）…")
        self._dns_bench_btn.setEnabled(False)

        def on_done(rows: list[dict]) -> None:
            if not shiboken6.isValid(self):
                return
            self._dns_bench_btn.setEnabled(True)
            best_name = None
            for r in rows:
                self._dns_rtts[r["name"]] = r["rtt_ms"]
                if best_name is None and r["rtt_ms"] is not None:
                    best_name = r["name"]
            for name, ips in DNS_PRESETS.items():
                btn = self._dns_buttons.get(name)
                if btn is None or not ips:
                    continue
                rtt = self._dns_rtts.get(name)
                tag = f"推荐 {rtt}ms" if name == best_name else (f"{rtt}ms" if rtt is not None else "超时")
                btn.setText(f"{name} · {tag}\n{ips[0]}")
            summary = " | ".join(
                f"{r['name']}({r['ip']}): " + (f"{r['rtt_ms']}ms" if r["rtt_ms"] is not None else "超时")
                for r in rows[:4]
            )
            self._set_feedback(f"DNS 测速排行：{summary}" if rows else "无可测速 DNS")

        run_task(
            lambda: xlst_ext.benchmark_dns_presets(DNS_PRESETS, samples=2),
            on_done,
            on_err=lambda e: (
                self._dns_bench_btn.setEnabled(True),
                self._set_feedback("DNS 测速失败：" + error_tail(e)),
            ),
        )

    def _detect_accelerators(self) -> None:
        self._set_feedback("正在扫描游戏加速器兼容状态…")
        run_task(
            xlst_ext.detect_game_accelerators,
            lambda r: self._set_feedback(r.get("msg", "检测完成")),
            on_err=lambda e: self._set_feedback("加速器检测失败：" + error_tail(e)),
        )

    def _confirm_run(self, fn, ok_msg: str) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        if not confirm(
            self,
            "确认",
            "此操作将重置网络组件，并需要重启电脑才能生效。是否继续？",
            danger=True,
        ):
            return
        self._run_cmd(fn, ok_msg)

    def _toggle_tcp(self) -> None:
        self._toggle_reg_button("TCP 低延迟优化", self._tcp_btn, tcp_tweak, tcp_tweak_status)

    def _toggle_afd(self) -> None:
        self._toggle_reg_button("AFD 缓冲优化", self._afd_btn, afd_tweak, afd_tweak_status)

    def _toggle_ndis(self) -> None:
        self._toggle_reg_button("NDIS 开销优化", self._ndis_btn, ndis_tweak, ndis_tweak_status)

    def _toggle_twt(self) -> None:
        self._toggle_reg_button("TcpTimedWaitDelay 优化", self._twt_btn, tcp_timed_wait_delay, tcp_timed_wait_status)

    def _toggle_tfo(self) -> None:
        self._toggle_reg_button("TCP Fast Open 优化", self._tfo_btn, tcp_fastopen_tweak, tcp_fastopen_status)

    def _toggle_tcpip_windows(self) -> None:
        self._toggle_reg_button("Tcpip 窗口优化", self._win_btn, tcp_windows_at_tcpip, tcp_windows_status)

    def _toggle_netsh(self) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        self._netsh_btn.setEnabled(False)

        def work():
            enable = not tcp_global_status()
            return enable, tcp_global_optimize(enable)

        def on_netsh_done(res) -> None:
            if not shiboken6.isValid(self):
                return
            self._netsh_btn.setEnabled(True)
            enable, r = res
            ok = isinstance(r, tuple) and len(r) >= 1 and r[0] == 0
            detail = (r[1] if isinstance(r, tuple) and len(r) > 1 else "") or ""
            if ok:
                msg = detail or ("已启用 Netsh 全局优化" if enable else "已恢复 Netsh 默认设置")
                self._set_feedback(msg)
            else:
                self._set_feedback(f"Netsh 全局优化失败：{detail or '命令执行失败'}")
            self._refresh_tcp_states()

        run_task(
            work,
            on_netsh_done,
            on_err=lambda e: (
                self._netsh_btn.setEnabled(True),
                self._set_feedback("Netsh 全局优化失败：" + error_tail(e)),
            ),
        )

    def _toggle_reg_button(self, label: str, btn: QPushButton, fn, status_fn) -> None:
        if not is_admin():
            self._set_feedback(admin_msg())
            return
        enable = not status_fn()
        btn.setEnabled(False)

        def work(e=enable):
            return fn(e)

        def on_done(ok: bool) -> None:
            if not shiboken6.isValid(self):
                return
            btn.setEnabled(True)
            self._set_feedback(
                f"已{('启用' if enable else '恢复')} {label}" if ok else f"{label} 操作失败"
            )
            self._refresh_tcp_states()

        run_task(
            work,
            on_done,
            on_err=lambda e: (
                btn.setEnabled(True),
                self._set_feedback(f"{label} 操作失败：" + error_tail(e)),
            ),
        )

    def _apply_stack_probe(self, probe: dict, *, netsh_querying: bool = False) -> None:
        from .usecases import status_views as sv

        for item in probe.get("items") or ():
            key = item["key"]
            row = self._stack_rows.get(key)
            if row is not None:
                row.update_verify(
                    bool(item.get("enabled")),
                    item.get("verify") or {},
                    querying=(key == "netsh" and netsh_querying),
                )
        summary_text, tone = sv.network_stack_summary(probe)
        self._stack_pill.set_status(summary_text, tone)
        self._net_pill.set_status(summary_text, tone)
        self._kpi_stack_val.setText(f"{probe.get('active', 0)} / {probe.get('total', 7)} 生效")

    def _refresh_tcp_states(self) -> None:
        """先毫秒级刷新 6 项注册表真伪核验，再异步刷新 netsh 全局状态。"""
        fast_probe = probe_network_stack(include_netsh=False)
        self._apply_stack_probe(fast_probe, netsh_querying=True)

        run_task(
            lambda: probe_network_stack(include_netsh=True),
            lambda full: self._apply_stack_probe(full, netsh_querying=False) if shiboken6.isValid(self) else None,
            on_err=lambda e: self._set_feedback("核验协议栈状态失败：" + error_tail(e)),
        )

    def _run_mtu(self) -> None:
        host = self._mtu_host.text().strip() or "www.baidu.com"
        self._mtu_pill.set_status("探测中…", "accent")
        self._set_feedback(f"正在探测到 {host} 的 MTU…")

        def work(h=host):
            return detect_mtu(h)

        def on_ok(r: dict) -> None:
            if not shiboken6.isValid(self):
                return
            mtu = r.get("mtu")
            if r.get("ok") and mtu:
                self._mtu_pill.set_status(f"推荐 MTU = {mtu}", "ok")
            else:
                self._mtu_pill.set_status("探测失败", "danger")
            self._set_feedback(r.get("msg", "探测完成"))

        run_task(
            work,
            on_ok,
            on_err=lambda e: (
                self._mtu_pill.set_status("探测失败", "danger"),
                self._set_feedback("MTU 探测失败：" + error_tail(e)),
            ),
        )
