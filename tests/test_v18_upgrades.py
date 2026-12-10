# -*- coding: utf-8 -*-
"""v1.8 全面升级回归：PCI MSI 中断管理、NIC 节能全关、QoS 扩展、Win11/AI 隐私与动态时钟。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_PKG_ROOT = os.path.dirname(_BASE)
for _p in (_PKG_ROOT, _TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.desktop import engine as desktop_eng  # noqa: E402
from chudong_toolbox.modules.gpu import _tables as gpu_tables, nvdrs  # noqa: E402
from chudong_toolbox.modules.network import adapter_opt, qos_policy  # noqa: E402
from chudong_toolbox.modules.power import profiles as power_profiles  # noqa: E402
from chudong_toolbox.modules.privacy import engine as privacy_eng  # noqa: E402
from chudong_toolbox.modules.sched import msi_mode  # noqa: E402
from chudong_toolbox.modules.tweaks.rt import _defs as rt_defs, _system as rt_sys  # noqa: E402


class TestPciMsiMode(unittest.TestCase):
    """PCI MSI 中断模块只读校验与受保护写入测试（零真实写注册表）。"""

    def test_clean_desc_and_validate_pnp_id(self):
        self.assertEqual(
            msi_mode.clean_device_desc("@oem14.inf,%nvidia_dev.2684%;NVIDIA GeForce RTX 4090"),
            "NVIDIA GeForce RTX 4090",
        )
        self.assertEqual(msi_mode.validate_pnp_id(r"PCI\VEN_10DE&DEV_2684\4&1234&0"),
                         r"PCI\VEN_10DE&DEV_2684\4&1234&0")
        for bad in ("", "USB\\VID_1234\\1", "PCI\\..\\..", "PCI\\DEV"):
            with self.assertRaises(ValueError):
                msi_mode.validate_pnp_id(bad)

    def test_apply_requires_admin(self):
        with mock.patch.object(msi_mode, "is_admin", return_value=False):
            r = msi_mode.apply_msi_mode(r"PCI\VEN_10DE&DEV_2684\4&1234&0", enable=True)
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])

    def test_apply_and_restore_use_write_txn(self):
        state = {"msi": 0, "prio": None}
        pid = r"PCI\VEN_10DE&DEV_2684\4&1234&0"

        def fake_read(_hk, sub, val_name, default=None):
            if val_name == "MSISupported":
                return state["msi"]
            if val_name == "DevicePriority":
                return state["prio"]
            return default

        def fake_write(_hk, _sub, val_name, val, _vt=4):
            if val_name == "MSISupported":
                state["msi"] = val
            elif val_name == "DevicePriority":
                state["prio"] = val
            return True

        def fake_restore(_k, alias):
            if alias.endswith("MSISupported"):
                state["msi"] = 0
            elif alias.endswith("DevicePriority"):
                state["prio"] = None
            return True

        with mock.patch.object(msi_mode, "is_admin", return_value=True), \
             mock.patch.object(msi_mode, "_enable_privileges", return_value=True), \
             mock.patch.object(msi_mode, "backup_value", return_value=True), \
             mock.patch.object(msi_mode, "read_value", side_effect=fake_read), \
             mock.patch.object(msi_mode, "write_value", side_effect=fake_write), \
             mock.patch.object(msi_mode, "restore_value", side_effect=fake_restore):
            res = msi_mode.apply_msi_mode(pid, enable=True, priority=3)
            self.assertTrue(res["ok"], res)
            self.assertEqual(state["msi"], 1)
            self.assertEqual(state["prio"], 3)
            res2 = msi_mode.restore_msi_mode(pid)
            self.assertTrue(res2["ok"], res2)
            self.assertEqual(state["msi"], 0)
            self.assertIsNone(state["prio"])

    def test_msi_panel_mounted_in_corex_tab3(self):
        code = "\n".join([
            "import json, os, sys",
            "from unittest import mock",
            "os.environ['QT_QPA_PLATFORM'] = 'offscreen'",
            f"sys.path.insert(0, {_PKG_ROOT!r})",
            f"sys.path.insert(0, {_TESTS_DIR!r})",
            "import _env_guard",
            "from PySide6.QtWidgets import QApplication, QTabWidget",
            "app = QApplication([])",
            "from chudong_toolbox.modules.corex.panel import CorexPanel",
            "from chudong_toolbox.modules.sched.msi_panel import MsiPanel",
            "with mock.patch('chudong_toolbox.modules.sched.msi_panel.run_task'), "
            "mock.patch('chudong_toolbox.modules.sched.panel.run_task'):",
            "    p = CorexPanel()",
            "titles = [tb.tabText(i) for tb in p.findChildren(QTabWidget) for i in range(tb.count())]",
            "print('RES=' + json.dumps({'titles': titles, 'msi': len(p.findChildren(MsiPanel))}, ensure_ascii=False), flush=True)",
            "os._exit(0)",
        ])
        r = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertIn("设备 MSI 中断", r.stdout)
        self.assertIn('"msi": 1', r.stdout)


class TestNetworkAndGpuPowerUpgrades(unittest.TestCase):
    """NIC 节能关闭、游戏 QoS 扩展与 BUILTIN_NIP / pow_tag 升级验证。"""

    def test_adapter_apply_includes_energy_saving_keys(self):
        script, steps = adapter_opt._build_apply_script("以太网")
        for kw, sid in adapter_opt._ENERGY_ADV:
            self.assertIn(sid, steps)
            self.assertIn(kw, script)

    def test_adapter_restore_handles_missing_and_present_energy_snapshots(self):
        # 旧快照缺节能项 → 不追加未存在的步骤
        script_min, steps_min = adapter_opt._build_restore_script("以太网", {"*ReceiveBuffers": {"RegistryValue": 512}})
        self.assertNotIn("eee", steps_min)
        self.assertNotIn("*EEE", script_min)

        # 新快照含 *EEE → 精确还原
        script_full, steps_full = adapter_opt._build_restore_script(
            "以太网", {"*EEE": {"DisplayValue": "Enabled", "RegistryValue": None}}
        )
        self.assertIn("eee", steps_full)
        self.assertIn('DisplayValue "Enabled"', script_full)

    def test_qos_includes_deltaforce_valorant_and_nla(self):
        self.assertIn("DeltaForceClient-Win64-Shipping.exe", qos_policy._FPS_APPS)
        self.assertIn("VALORANT-Win64-Shipping.exe", qos_policy._FPS_APPS)
        self.assertIn("NarakaBladepoint.exe", qos_policy._FPS_APPS)

        with mock.patch.object(qos_policy, "is_admin", return_value=True), \
             mock.patch.object(qos_policy, "_ps", return_value=(0, "###Jin_GameQoS_App_cs2=OK")), \
             mock.patch.object(qos_policy, "backup_value", return_value=True) as bk, \
             mock.patch.object(qos_policy, "write_value", return_value=True) as wr:
            res = qos_policy.apply_game_qos("fps")
        self.assertIn("Jin_GameQoS_App_cs2", res["created"])
        bk.assert_called_once()
        wr.assert_called_once()

    def test_builtin_nip_contains_xos_and_parses_settings(self):
        self.assertIn("XOS-低延迟电竞.nip", gpu_tables.BUILTIN_NIP)
        parsed = nvdrs.parse_settings_from_nip(gpu_tables.BUILTIN_NIP["XOS-低延迟电竞.nip"])
        self.assertGreaterEqual(len(parsed), 8)

    def test_pow_tag_recognizes_community_presets(self):
        self.assertEqual(power_profiles.pow_tag("PeakOS.pow"), "通用 · 电竞")
        self.assertEqual(power_profiles.pow_tag("xos.pow"), "通用 · 电竞")
        self.assertEqual(power_profiles.pow_tag("xlst amd单ccd.pow"), "AMD 台式机")


class TestWin11DebloatAndDynamicTick(unittest.TestCase):
    """Win11 经典菜单/AI 隐私开关与 bcdedit 动态时钟节拍开关验证。"""

    def test_desktop_and_privacy_new_tweaks_registered(self):
        desk_ids = {t.id for t in desktop_eng.TWEAKS}
        priv_ids = {t.id for t in privacy_eng.TWEAKS}
        rt_ids = {t.id for t in rt_defs.REGISTRY_TWEAKS}
        self.assertIn("desk_classic_menu", desk_ids)
        self.assertIn("desk_search_ads", desk_ids)
        self.assertIn("privacy_copilot", priv_ids)
        self.assertIn("privacy_recall", priv_ids)
        self.assertIn("dyn_tick_off", rt_ids)

    def test_dyn_tick_apply_and_restore_respect_original_state(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            m = mock.Mock()
            m.returncode = 0
            m.stdout = "" if "/set" in cmd or "/deletevalue" in cmd else "identifier {current}"
            m.stderr = ""
            return m

        flag_store = {}
        with mock.patch.object(rt_sys, "run_elevated_if_needed", return_value=None), \
             mock.patch.object(rt_sys.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(rt_sys, "_save_flag", side_effect=lambda k, f, v: flag_store.setdefault((k, f), v)), \
             mock.patch.object(rt_sys, "_load_flag", side_effect=lambda k, f: flag_store.get((k, f))), \
             mock.patch.object(rt_sys, "_clear_flag", side_effect=lambda k, f: flag_store.pop((k, f), None)):
            r1 = rt_sys._dyn_tick_apply()
            self.assertTrue(r1["ok"], r1)
            self.assertIn(["bcdedit", "/set", "disabledynamictick", "yes"], calls)
            r2 = rt_sys._dyn_tick_restore()
            self.assertTrue(r2["ok"], r2)
            self.assertIn(["bcdedit", "/deletevalue", "disabledynamictick"], calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
