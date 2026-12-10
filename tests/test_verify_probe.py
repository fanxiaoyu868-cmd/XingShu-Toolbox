# -*- coding: utf-8 -*-
"""双层真伪核验引擎、全站核验、K 模型探针与 TweakCard 抽屉专项回归测试。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_PKG_ROOT = os.path.dirname(_BASE)
for _p in (_PKG_ROOT, _TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: E402,F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from chudong_toolbox.core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE  # noqa: E402
from chudong_toolbox.core.verify_probe import summarize_verify, verify_reg_entries  # noqa: E402
from chudong_toolbox.modules.champion import k_model  # noqa: E402
from chudong_toolbox.modules.health import verify_audit  # noqa: E402


class TestVerifyProbe(unittest.TestCase):
    def test_verified_live_vs_reboot_pending_and_partial(self):
        entries = [
            ("a", HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseSpeed", "0"),
            ("b", HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff", 1),
        ]

        # 1) 全匹配 + 无需重启
        with mock.patch("chudong_toolbox.core.verify_probe.probe_value", side_effect=[("ok", "0"), ("ok", 1)]):
            res = verify_reg_entries(entries, requires_reboot=False)
        self.assertEqual(res["verify"]["status"], "verified_live")
        self.assertEqual(res["verify"]["tone"], "ok")
        self.assertEqual(res["verify"]["matched"], 2)

        # 2) 全匹配但需重启且无 live_ok
        with mock.patch("chudong_toolbox.core.verify_probe.probe_value", side_effect=[("ok", "0"), ("ok", 1)]):
            res_reb = verify_reg_entries(entries, requires_reboot=True)
        self.assertEqual(res_reb["verify"]["status"], "reboot_pending")
        self.assertEqual(res_reb["verify"]["tone"], "warn")

        # 3) 部分命中
        with mock.patch("chudong_toolbox.core.verify_probe.probe_value", side_effect=[("ok", "0"), ("missing", None)]):
            res_part = verify_reg_entries(entries)
        self.assertEqual(res_part["verify"]["status"], "partial")
        self.assertIn("1/2", res_part["verify"]["badge"])

        # 4) 读取受限
        with mock.patch("chudong_toolbox.core.verify_probe.probe_value", side_effect=[("error", None), ("error", None)]):
            res_err = verify_reg_entries(entries)
        self.assertEqual(res_err["verify"]["status"], "error")
        self.assertEqual(res_err["verify"]["tone"], "danger")

        # 5) 摘要可读正文
        summary = summarize_verify(res_part["verify"])
        self.assertIn("期望: 1", summary)
        self.assertIn("<未设置>", summary)


class TestChampionKModelProbe(unittest.TestCase):
    def test_probe_k_model_reports_matched_count(self):
        from chudong_toolbox.modules.gpu import df_presets, nvdrs

        settings = df_presets.k_model_settings()
        values = {s["id"]: s["value"] for s in settings}
        with mock.patch.object(nvdrs, "available", return_value=(True, "")), \
             mock.patch.object(nvdrs, "latest_snapshot", return_value="snap.json"), \
             mock.patch.object(nvdrs, "read_settings_by_ids", return_value={"ok": True, "values": values}):
            st = k_model.probe_k_model()
        self.assertEqual(st["tone"], "ok")
        self.assertIn("已核验", st["badge"])


class TestFullVerifyAudit(unittest.TestCase):
    def test_run_full_verify_and_format_report(self):
        fake_res = {
            "state": "部分生效 (1/2)",
            "verify": {
                "status": "partial",
                "tone": "warn",
                "badge": "部分生效 (1/2)",
                "matched": 1,
                "total": 2,
                "requires_reboot": False,
                "runtime_note": "实时实测：部分已就位",
                "items": [{"path": "HKCU\\Demo\\Val", "expected": "1", "actual": "<未设置>", "matched": False}],
            },
        }
        fake_tw = mock.Mock()
        fake_tw.id = "demo_tw"
        fake_tw.name = "示例项"
        fake_tw.category = "示例类"
        fake_tw.read.return_value = fake_res

        with mock.patch.object(verify_audit, "_iter_all_tweak_groups", return_value=[("示例组", [fake_tw])]), \
             mock.patch.object(verify_audit, "_collect_runtime_probes", return_value=[{"label": "系统内核定时器精度", "value": "0.500 ms", "tone": "ok"}]):
            out = verify_audit.run_full_verify()
        self.assertTrue(out["ok"])
        report = verify_audit.format_verify_report(out)
        self.assertIn("全站核验完成", report)
        self.assertIn("运行时核心状态实测", report)
        self.assertIn("示例项", report)
        self.assertIn("0.500 ms", report)

    def test_runtime_probe_handles_tcp_bool_true_and_false(self):
        for flag, expected_text, expected_tone in (
            (True, "已启用", "ok"),
            (False, "系统默认", "neutral"),
        ):
            with mock.patch("chudong_toolbox.modules.tweaks.rt.timer_engine.read_current", return_value={"current_ms": 0.5}), \
                 mock.patch("chudong_toolbox.modules.network.optimizer.tcp_global_status", return_value=flag), \
                 mock.patch("chudong_toolbox.modules.network.hosts_opt.get_status", return_value={}), \
                 mock.patch("chudong_toolbox.modules.power.powercfg.list_schemes", return_value=[]):
                probes = verify_audit._collect_runtime_probes()
            tcp = next(p for p in probes if p["label"] == "Netsh TCP 全局优化态")
            self.assertEqual(tcp["value"], expected_text)
            self.assertEqual(tcp["tone"], expected_tone)


class TestTweakCardVerifyDrawer(unittest.TestCase):
    def test_card_updates_pill_and_drawer_text(self):
        from PySide6.QtWidgets import QApplication
        from chudong_toolbox.core.tweak_panel import TweakCard

        _ = QApplication.instance() or QApplication([])
        tw = mock.Mock()
        tw.id = "demo"
        tw.name = "测试卡"
        tw.desc = "测试双层核验"
        tw.risk = "低风险"
        parent = mock.Mock()
        card = TweakCard(tw, parent)
        card.update_state({
            "demo": {
                "state": "部分生效 (1/2)",
                "verify": {
                    "status": "partial",
                    "tone": "warn",
                    "badge": "部分生效 (1/2)",
                    "matched": 1,
                    "total": 2,
                    "requires_reboot": False,
                    "runtime_note": "实时实测：部分已就位",
                    "items": [],
                },
            }
        })
        self.assertEqual(card._pill.text(), "部分生效 (1/2)")
        self.assertEqual(card._pill.property("tone"), "warn")
        card._inspect_btn.setChecked(True)
        self.assertFalse(card._drawer.isHidden())
        self.assertIn("实时实测", card._verify_detail.text())


if __name__ == "__main__":
    unittest.main()
