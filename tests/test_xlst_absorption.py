# -*- coding: utf-8 -*-
"""XLST 全量逆向吸收回归测试（零真实写系统 / 全 mock）。"""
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

from chudong_toolbox.modules.gpu import _tables as gpu_tables, nvdrs, nvidia  # noqa: E402
from chudong_toolbox.modules.network import adapter_opt, xlst_ext  # noqa: E402
from chudong_toolbox.modules.tweaks import services as svc_mod  # noqa: E402
from chudong_toolbox.modules.tweaks.rt import _defs as rt_defs, _system as rt_sys  # noqa: E402


class TestXlstNetworkAbsorption(unittest.TestCase):
    """XLST NetworkOptimizer V3 与 NIC 节能全量关键字测试。"""

    def test_dns_presets_and_benchmark_mocked(self):
        fake_rtts = {"223.5.5.5": 12.0, "1.1.1.1": 4.2}
        presets = {"阿里 DNS": ["223.5.5.5"], "Cloudflare": ["1.1.1.1"]}
        rows = xlst_ext.benchmark_dns_presets(presets, probe_fn=lambda ip: fake_rtts[ip])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "Cloudflare")
        self.assertEqual(rows[0]["rtt_ms"], 4.2)

    def test_detect_accelerators_readonly(self):
        self.assertGreaterEqual(len(xlst_ext.ACCELERATOR_SIGNATURES), 20)
        res = xlst_ext.detect_game_accelerators(
            running_procs=["uu_launcher.exe", "uu.exe"],
            installed_names=["雷神加速器 (Leigod)"],
        )
        self.assertTrue(res["ok"])
        self.assertIn("网易 UU 加速器", res["running"])
        self.assertIn("雷神", "".join(res["installed"]))

    def test_nic_energy_adv_covers_all_xlst_17_keywords(self):
        kws = {kw for kw, _sid in adapter_opt._ENERGY_ADV}
        for want in (
            "*EEE", "EEELinkAdvertisement", "EeePhyEnable",
            "AutoPowerSaveModeEnabled", "GigaLite", "PowerDownPll",
            "ReduceSpeedOnPowerDown", "SavePowerNowEnabled", "ULPMode",
            "EnableModernStandby", "*WakeOnMagicPacket", "*WakeOnPattern",
            "WakeOnLink",
        ):
            self.assertIn(want, kws)
        script, steps = adapter_opt._build_apply_script("以太网")
        self.assertIn("ULPMode", script)
        self.assertIn("ulp_mode", steps)


class TestXlstGpuAbsorption(unittest.TestCase):
    """XLST NVIDIA P0 注册表持久化、遥测关闭与 KernelOS v3 NIP 测试。"""

    def test_kernelos_v3_nip_is_hardware_agnostic(self):
        self.assertIn("KernelOS-v3性能.nip", gpu_tables.BUILTIN_NIP)
        raw = gpu_tables.BUILTIN_NIP["KernelOS-v3性能.nip"]
        self.assertNotIn("550564838", raw)
        parsed = nvdrs.parse_settings_from_nip(raw)
        self.assertEqual(len(parsed), 29)

    def test_registry_p0_status_and_write_txn(self):
        with mock.patch.object(nvidia, "_find_nvidia_class_subkeys", return_value=["0000"]), \
             mock.patch.object(nvidia, "probe_value", return_value=("ok", 1)):
            self.assertIn("已锁定", nvidia.get_registry_p0_status())

        with mock.patch.object(nvidia, "is_admin", return_value=False):
            r = nvidia.set_registry_p0_lock()
            self.assertFalse(r["ok"])

        with mock.patch.object(nvidia, "is_admin", return_value=True), \
             mock.patch.object(nvidia, "_find_nvidia_class_subkeys", return_value=["0000"]), \
             mock.patch.object(nvidia, "backup_value") as bk, \
             mock.patch.object(nvidia, "write_value", return_value=True) as wr, \
             mock.patch.object(nvidia, "probe_value", return_value=("ok", 1)), \
             mock.patch.object(nvidia, "restore_value", return_value=True) as rs:
            res = nvidia.set_registry_p0_lock()
            self.assertTrue(res["ok"], res.get("msg"))
            bk.assert_called_once()
            wr.assert_called_once()
            with mock.patch.object(nvidia, "_load_backup", return_value={"gpu_reg_p0": {"adapter_0000": {}}}):
                rr = nvidia.restore_registry_p0_lock()
            self.assertTrue(rr["ok"], rr.get("msg"))
            rs.assert_called_once()

    def test_nv_telemetry_off_and_restore(self):
        with mock.patch.object(nvidia, "is_admin", return_value=True), \
             mock.patch.object(nvidia, "backup_value") as bk, \
             mock.patch.object(nvidia, "write_value", return_value=True) as wr, \
             mock.patch.object(nvidia, "probe_value", return_value=("ok", 0)), \
             mock.patch.object(nvidia, "restore_value", return_value=True) as rs:
            res = nvidia.apply_nv_telemetry_off()
            self.assertTrue(res["ok"], res.get("msg"))
            self.assertEqual(bk.call_count, 5)
            self.assertEqual(wr.call_count, 5)
            rr = nvidia.restore_nv_telemetry()
            self.assertTrue(rr["ok"], rr.get("msg"))
            self.assertEqual(rs.call_count, 5)


class TestXlstSystemAndServicesAbsorption(unittest.TestCase):
    """XLST 系统调优项与 XExtra 服务组件急救测试。"""

    def test_rt_system_four_new_tweaks_registered(self):
        rt_ids = {t.id for t in rt_defs.REGISTRY_TWEAKS}
        for tid in ("nvme_apst_off", "wpad_off", "lanman_throttling_off", "gpu_tdr_delay"):
            self.assertIn(tid, rt_ids)
        with mock.patch.object(rt_sys, "run_txn_apply", return_value={"ok": True, "msg": "ok"}) as ap, \
             mock.patch.object(rt_sys, "run_txn_restore", return_value={"ok": True, "msg": "ok"}) as rs:
            for fn_ap, fn_rs in (
                (rt_sys._nvme_apst_apply, rt_sys._nvme_apst_restore),
                (rt_sys._wpad_apply, rt_sys._wpad_restore),
                (rt_sys._lanman_throttle_apply, rt_sys._lanman_throttle_restore),
                (rt_sys._gpu_tdr_apply, rt_sys._gpu_tdr_restore),
            ):
                self.assertTrue(fn_ap()["ok"])
                self.assertTrue(fn_rs()["ok"])
        self.assertEqual(ap.call_count, 4)
        self.assertEqual(rs.call_count, 4)

    def test_xextra_repairs_require_admin_and_invoke_sc_netsh(self):
        with mock.patch.object(svc_mod, "is_admin", return_value=False):
            self.assertFalse(svc_mod.repair_network_icon_services()["ok"])
            self.assertFalse(svc_mod.repair_camera_services()["ok"])
            self.assertFalse(svc_mod.repair_obs_ndi()["ok"])

        with mock.patch.object(svc_mod, "is_admin", return_value=True), \
             mock.patch.object(svc_mod, "_run_sc", return_value=(0, "", "")) as sc_mock:
            r1 = svc_mod.repair_network_icon_services()
            r2 = svc_mod.repair_camera_services()
        self.assertTrue(r1["ok"], r1.get("msg"))
        self.assertTrue(r2["ok"], r2.get("msg"))
        # 5 services*(config+start) + 2 services*(config+start) = 14 sc calls
        self.assertEqual(sc_mock.call_count, 14)

        cp = subprocess.CompletedProcess(["netsh"], 0, stdout="", stderr="")
        with mock.patch.object(svc_mod, "is_admin", return_value=True), \
             mock.patch.object(svc_mod.subprocess, "run", return_value=cp) as run_mock:
            r3 = svc_mod.repair_obs_ndi()
        self.assertTrue(r3["ok"], r3.get("msg"))
        run_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
