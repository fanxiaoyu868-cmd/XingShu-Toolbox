# -*- coding: utf-8 -*-
"""network 页状态视图用例层的单元判据（三期第三步第六刀）。

钉三份渲染逐字一致：
* HypoMux 状态三分支（运行中带网卡清单 / 未运行但有备份要给恢复入口 / 未运行）；
* 端口行（TCP 在前 UDP 在后、每行带协议标签）与空态占位文案及前景色同源；
* 诊断多行（ping 成功两行 / 失败一行、MTU 恒有一行、测速可选）——
  **测不出来不许用 0 冒充**。

外加"不导入 Qt"的运行时判据与面板接线静态核对。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.network.usecases import status_views as sv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.network.usecases.status_views')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestHypomuxStatus(unittest.TestCase):
    def test_running_lists_nics(self):
        st = {"running": True, "listening": "127.0.0.1:7897",
              "nics": [{"name": "以太网"}, {"name": "WLAN"}]}
        self.assertEqual(sv.hypomux_status_text(st, has_backup=False),
                         "运行中（监听 127.0.0.1:7897），参与网卡：以太网, WLAN")

    def test_stopped_with_backup_points_to_restore_entry(self):
        text = sv.hypomux_status_text({"running": False}, has_backup=True)
        self.assertIn("备份文件", text)
        self.assertIn("停止并恢复代理", text, "异常退出的恢复入口必须在文案里点名")

    def test_stopped_clean(self):
        self.assertEqual(sv.hypomux_status_text({"running": False}, has_backup=False),
                         "未运行。")


class TestPortRows(unittest.TestCase):
    def test_tcp_first_then_udp(self):
        r = {"tcp": [{"local": "127.0.0.1:80", "pid": 100, "name": "a"}],
             "udp": [{"local": "0.0.0.0:53", "pid": 200, "name": "b"}]}
        rows = sv.port_rows(r)
        self.assertEqual([proto for proto, _e in rows], ["TCP", "UDP"])
        self.assertEqual(rows[0][1]["local"], "127.0.0.1:80")

    def test_missing_keys_are_empty(self):
        self.assertEqual(sv.port_rows({}), [])
        self.assertEqual(sv.port_rows({"tcp": [1]}), [("TCP", 1)])

    def test_empty_placeholder_is_shared_constant(self):
        """占位文案与前景色**同源**——改文案不至于把颜色留在旧位置。"""
        self.assertTrue(sv.PORT_EMPTY_PLACEHOLDER)
        self.assertTrue(sv.PORT_EMPTY_COLOR.startswith("#"))


class TestDiagnosticsLines(unittest.TestCase):
    def test_ping_success_two_lines_plus_mtu(self):
        r = {"ping": {"ok": True, "rtt_min": 5.1, "rtt_avg": 6.2, "rtt_max": 8.9,
                      "jitter": 0.4, "loss": 0, "samples": 20},
             "mtu": {"msg": "1472"}}
        self.assertEqual(sv.diagnostics_lines(r),
                         ["延迟：最小 5.1 / 平均 6.2 / 最大 8.9 ms",
                          "抖动：0.4 ms    丢包：0%    （样本 20）",
                          "MTU：1472"])

    def test_ping_failure_is_said_not_zeroed(self):
        """测不出来必须说测不出来，不能用 0 冒充（显示与事实不符的边界）。"""
        r = {"ping": {"ok": False, "msg": "超时"}, "mtu": {"msg": "未知"}}
        self.assertEqual(sv.diagnostics_lines(r), ["Ping：超时", "MTU：未知"])

    def test_speed_line_optional(self):
        base = {"ping": {"ok": False, "msg": "x"}, "mtu": {"msg": "m"}}
        self.assertNotIn("测速：", "\n".join(sv.diagnostics_lines(base)))
        self.assertIn("测速：12.3 Mbps",
                      "\n".join(sv.diagnostics_lines({**base, "speed": {"msg": "12.3 Mbps"}})))

    def test_missing_mtu_msg_shows_unknown(self):
        r = {"ping": {"ok": False, "msg": "x"}, "mtu": {}}
        self.assertIn("MTU：未知", sv.diagnostics_lines(r))


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "network")
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "panel_tabs_ops.py", "panel_stack_ops.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_three_sites_use_usecase_layer(self):
        for fn in ("_refresh_hypomux_status", "_refresh_ports", "_run_diagnostics"):
            with self.subTest(fn=fn):
                self.assertIn("status_views", self._segment(fn), f"{fn} 没走用例层")

    def test_rendering_no_longer_inlined(self):
        self.assertNotIn("参与网卡：", self._segment("_refresh_hypomux_status"))
        self.assertNotIn("（暂无监听端口）", self._segment("_refresh_ports"))
        self.assertNotIn("延迟：最小 ", self._segment("_run_diagnostics"),
                         "诊断渲染还内联在面板里")


class TestNetworkUpgrades(unittest.TestCase):
    """新增视图筛选、协议栈双层核验、自定义 QoS 与电源方案探针回归测试。"""

    def test_dns_status_and_filter_port_rows_and_stack_summary(self):
        self.assertIn("未选择", sv.dns_status_text(None, ""))
        self.assertIn("自动获取 (DHCP)", sv.dns_status_text({"dhcp": True, "servers": ["223.5.5.5"]}, "WLAN"))
        self.assertIn("手动静态 DNS", sv.dns_status_text({"dhcp": False, "servers": ["119.29.29.29"]}, "以太网"))

        rows = [
            ("TCP", {"local": "127.0.0.1:10801", "pid": "100", "name": "jin.exe"}),
            ("UDP", {"local": "0.0.0.0:5353", "pid": "200", "name": "chrome.exe"}),
        ]
        self.assertEqual(len(sv.filter_port_rows(rows, "TCP", "")), 1)
        self.assertEqual(len(sv.filter_port_rows(rows, "全部", "10801")), 1)
        self.assertEqual(len(sv.filter_port_rows(rows, "UDP", "chrome")), 1)
        self.assertEqual(sv.filter_port_rows(rows, "TCP", "chrome"), [])

        self.assertEqual(sv.network_stack_summary({"active": 7, "total": 7})[1], "ok")
        self.assertEqual(sv.network_stack_summary({"active": 3, "total": 7})[1], "accent")
        self.assertEqual(sv.network_stack_summary({"active": 0, "total": 7})[1], "neutral")

    def test_probe_network_stack_mocked(self):
        from unittest import mock
        from chudong_toolbox.modules.network import optimizer

        with mock.patch.object(optimizer, "enumerate_subkeys", return_value=("ok", ["{FAKE-GUID}"])), \
             mock.patch.object(optimizer, "read_value", side_effect=[1, 1, 0]), \
             mock.patch.object(optimizer, "tcp_global_status", return_value=True), \
             mock.patch("chudong_toolbox.core.verify_probe.probe_value", return_value=("missing", None)):
            res = optimizer.probe_network_stack(include_netsh=True)
        self.assertEqual(res["total"], 7)
        by_key = {it["key"]: it for it in res["items"]}
        self.assertTrue(by_key["tcp"]["enabled"])
        self.assertTrue(by_key["netsh"]["enabled"])
        self.assertFalse(by_key["afd"]["enabled"])

    def test_custom_app_qos_validation_and_mock_apply(self):
        from unittest import mock
        from chudong_toolbox.modules.network import qos_policy

        with mock.patch.object(qos_policy, "is_admin", return_value=True):
            bad = qos_policy.apply_custom_app_qos("bad;cmd.exe")
            self.assertFalse(bad["ok"])
            with mock.patch.object(qos_policy, "_ps", return_value=(0, "###Jin_GameQoS_App_valorant=OK")), \
                 mock.patch.object(qos_policy, "backup_value"), \
                 mock.patch.object(qos_policy, "write_value", return_value=True):
                ok = qos_policy.apply_custom_app_qos("valorant")
        self.assertTrue(ok["ok"], ok.get("msg"))
        self.assertIn("valorant.exe", ok["msg"])

    def test_verify_audit_power_probe_reads_active_scheme(self):
        from unittest import mock
        from chudong_toolbox.modules.health import verify_audit

        fake_schemes = [
            {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "平衡", "active": False},
            {"guid": "91111111-1111-1111-1111-111111111111", "name": "PlaybookX", "active": True},
        ]
        with mock.patch("chudong_toolbox.modules.tweaks.rt.timer_engine.read_current", return_value={"current_ms": 0.5}), \
             mock.patch("chudong_toolbox.modules.network.optimizer.tcp_global_status", return_value=False), \
             mock.patch("chudong_toolbox.modules.network.hosts_opt.get_status", return_value={}), \
             mock.patch("chudong_toolbox.modules.power.powercfg.list_schemes", return_value=fake_schemes):
            probes = verify_audit._collect_runtime_probes()
        pwr = next(p for p in probes if p["label"] == "当前激活电源方案")
        self.assertEqual(pwr["tone"], "accent")
        self.assertIn("PlaybookX", pwr["value"])

    def test_hosts_opt_no_github_static_ip_and_stale_cleaner(self):
        import tempfile
        from unittest import mock
        from pathlib import Path
        from chudong_toolbox.modules.network import hosts_opt

        entries = hosts_opt._read_optimized_entries()
        self.assertGreater(len(entries), 10)
        for ip, host in entries:
            self.assertIn(ip, ("0.0.0.0", "127.0.0.1", "::1"))
            self.assertNotIn("github.com", host.lower())

        with tempfile.TemporaryDirectory() as td:
            hf = Path(td) / "hosts"
            bf = Path(td) / "hosts_backup.txt"
            hf.write_text(
                "127.0.0.1 localhost\n"
                "0.0.0.0 telemetry.microsoft.com\n"
                "140.82.114.3 github.com\n"
                "185.199.109.133 raw.githubusercontent.com\n",
                encoding="utf-8",
            )
            with mock.patch.object(hosts_opt, "HOSTS_PATH", str(hf)), \
                 mock.patch.object(hosts_opt, "BACKUP_PATH", str(bf)), \
                 mock.patch.object(hosts_opt, "_DATA_DIR", td), \
                 mock.patch.object(hosts_opt, "is_admin", return_value=True):
                scan = hosts_opt.scan_stale_static_hosts()
                self.assertEqual(scan["count"], 2)
                cleaned = hosts_opt.clean_stale_hosts_ips()
                self.assertTrue(cleaned["ok"], cleaned.get("msg"))
                after = hf.read_text(encoding="utf-8")
                self.assertIn("127.0.0.1 localhost", after)
                self.assertIn("0.0.0.0 telemetry.microsoft.com", after)
                self.assertNotIn("140.82.114.3", after)
                self.assertNotIn("185.199.109.133", after)

    def test_master_optimize_excludes_legacy_and_afd_requires_reboot(self):
        from unittest import mock
        from chudong_toolbox.modules.network import adapter_opt, optimizer

        res = optimizer.probe_network_stack(include_netsh=False)
        afd = next(r for r in res["items"] if r["key"] == "afd")
        self.assertTrue(afd["verify"]["requires_reboot"])

        with mock.patch.object(optimizer, "flush_dns", return_value=True), \
             mock.patch.object(optimizer, "afd_tweak", return_value=True), \
             mock.patch.object(optimizer, "ndis_tweak", return_value=True), \
             mock.patch.object(optimizer, "tcp_global_optimize", return_value=(0, "ok")), \
             mock.patch.object(optimizer, "tcp_fastopen_tweak", return_value=True), \
             mock.patch.object(optimizer, "tcp_timed_wait_delay", return_value=True), \
             mock.patch.object(optimizer, "tcp_tweak", return_value=True) as m_tcp, \
             mock.patch.object(optimizer, "tcp_windows_at_tcpip", return_value=True) as m_win, \
             mock.patch.object(optimizer, "is_admin", return_value=True), \
             mock.patch.object(adapter_opt, "apply_adapter_optimize", return_value={"ok": True, "msg": "ok"}):
            out = optimizer.master_optimize()
        self.assertTrue(out["ok"], out.get("msg"))
        m_tcp.assert_not_called()
        m_win.assert_not_called()


if __name__ == "__main__":
    unittest.main()
