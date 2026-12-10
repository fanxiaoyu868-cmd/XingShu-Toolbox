# -*- coding: utf-8 -*-
"""全面架构清理、故障修复与 GitHub 工具箱升级专项回归测试（全 mock，零写系统）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_PKG_ROOT = os.path.dirname(_BASE)
for _p in (_PKG_ROOT, _TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import fsutil  # noqa: E402
from chudong_toolbox.core.framework import cli  # noqa: E402
from chudong_toolbox.modules.cleanup import scanner  # noqa: E402
from chudong_toolbox.modules.health import engine as health_engine  # noqa: E402
from chudong_toolbox.modules.network import hosts_opt  # noqa: E402
from chudong_toolbox.modules.privacy import engine as privacy_engine  # noqa: E402
from chudong_toolbox.modules.tweaks import restore_all, startup, system_tools, win32sched  # noqa: E402
from chudong_toolbox.modules.tweaks.rt import _defs as rt_defs, _game as rt_game, _system as rt_sys  # noqa: E402


class TestFaultFixes(unittest.TestCase):
    """验证本次排查出的关键代码与 UI 故障修复。"""

    def test_game_task_uses_dword_and_honest_read(self):
        gpu_entry = next(e for e in rt_game._GAME_TASK if e[3] == "GPU Priority")
        prio_entry = next(e for e in rt_game._GAME_TASK if e[3] == "Priority")
        self.assertIsInstance(gpu_entry[4], int)
        self.assertEqual(gpu_entry[4], 8)
        self.assertIsInstance(prio_entry[4], int)
        self.assertEqual(prio_entry[4], 6)

        with mock.patch("chudong_toolbox.core.tweaks_kit.probe_value", return_value=("missing", None)):
            st = rt_game._game_task_read()["state"]
        self.assertNotIn("已优化", st)

    def test_win32sched_apply_value_validates_and_writes(self):
        with mock.patch.object(win32sched, "run_elevated_if_needed", return_value=None):
            bad = win32sched.apply_value(99)
            self.assertFalse(bad["ok"])
            bad2 = win32sched.apply_value("abc")
            self.assertFalse(bad2["ok"])

            with mock.patch.object(win32sched, "backup_value"), \
                 mock.patch.object(win32sched, "write_value", return_value=True) as m_write, \
                 mock.patch.object(win32sched, "get_current_value", return_value=0x28):
                ok = win32sched.apply_value(0x28)
        self.assertTrue(ok["ok"])
        self.assertIn("0x28", ok["msg"])
        m_write.assert_called_once()

    def test_cleanup_thumbnails_filter_preserves_iconcache(self):
        with tempfile.TemporaryDirectory() as td:
            exp_dir = Path(td) / "Explorer"
            exp_dir.mkdir(parents=True)
            thumb = exp_dir / "thumbcache_256.db"
            icon = exp_dir / "iconcache_32.db"
            thumb.write_bytes(b"12345")
            icon.write_bytes(b"keep-me")

            fake_targets = [
                {"id": "thumbnails", "label": "缩略图缓存", "path": str(exp_dir),
                 "pattern": "thumbcache_*.db", "default": False, "safe": True}
            ]
            with mock.patch.object(scanner, "_candidate_targets", return_value=fake_targets):
                rows = scanner.scan(deep=False)
                self.assertEqual(rows[0]["count"], 1)
                self.assertEqual(rows[0]["size"], 5)
                res = scanner.clean(["thumbnails"])
                self.assertEqual(res["removed"], 1)
                self.assertFalse(thumb.exists())
                self.assertTrue(icon.exists())

    def test_startup_disable_file_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "demo.lnk.disabled"
            f.write_text("x", encoding="utf-8")
            r = startup._set_file(f"启动文件夹|{f}", False)
            self.assertTrue(r["ok"])
            self.assertTrue(r.get("noop"))
            self.assertTrue(f.exists())
            self.assertFalse((Path(td) / "demo.lnk.disabled.disabled").exists())

    def test_cli_timer_measure_invalid_rounds_no_crash(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.dispatch(["jin", "--timer", "measure", "--rounds", "abc", "--json"])
        self.assertEqual(rc, 1)
        self.assertIn("--rounds", buf.getvalue())

    def test_restore_all_handles_missing_nvidia_cleanly(self):
        fake_res = {"ok": True, "noop": True, "msg": "无需恢复"}
        with mock.patch.object(restore_all, "is_admin", return_value=True), \
             mock.patch.object(restore_all, "_load_backup", return_value={}), \
             mock.patch.object(restore_all, "_restore_defs", return_value=fake_res), \
             mock.patch.object(restore_all.win32sched, "restore", return_value=fake_res), \
             mock.patch.object(restore_all.services, "SERVICE_GROUPS", {}), \
             mock.patch.object(restore_all.services, "restore_all_individuals", return_value=fake_res), \
             mock.patch.object(restore_all, "_restore_startup", return_value=fake_res), \
             mock.patch.object(restore_all, "_restore_hypomux", return_value=fake_res), \
             mock.patch.object(restore_all, "_restore_network_stack", return_value=fake_res), \
             mock.patch.object(restore_all.nvidia, "has_nvidia_gpu", return_value=False), \
             mock.patch.object(restore_all.nvidia, "_DRS_DIR", Path("Z:/no_such_drs_dir_2026")), \
             mock.patch("chudong_toolbox.modules.gamesession.engine.restore_all_sessions", return_value=fake_res), \
             mock.patch("chudong_toolbox.modules.tweaks.memory.restore", return_value=fake_res), \
             mock.patch("chudong_toolbox.modules.tweaks.memory.restore_pool_limits", return_value=fake_res), \
             mock.patch("chudong_toolbox.modules.tweaks.memory.set_svc_split", return_value=fake_res), \
             mock.patch("chudong_toolbox.modules.audio.engine.TWEAKS", []), \
             mock.patch("chudong_toolbox.modules.desktop.engine.TWEAKS", []), \
             mock.patch("chudong_toolbox.modules.privacy.engine.TWEAKS", []), \
             mock.patch("chudong_toolbox.modules.power.powercfg.restore_recorded_active", return_value=fake_res), \
             mock.patch("chudong_toolbox.modules.audit.engine.log_change"):
            res = restore_all.restore_all()
        self.assertTrue(res["ok"])
        nv = dict(res["details"])["NVIDIA"]
        self.assertTrue(nv["ok"])
        self.assertTrue(nv.get("noop"))

    def test_ui_panel_bindings_cleaned_up(self):
        svc_src = (Path(_BASE) / "modules" / "services" / "panel.py").read_text(encoding="utf-8")
        self.assertNotIn("CheckState.Checked", svc_src)
        self.assertIn("chk.toggled.connect", svc_src)

        cln_src = (Path(_BASE) / "modules" / "cleanup" / "panel.py").read_text(encoding="utf-8")
        self.assertIn("clear_layout(self._list_layout)", cln_src)

        net_src = (Path(_BASE) / "modules" / "network" / "panel.py").read_text(encoding="utf-8")
        self.assertIn("QTimer.singleShot(0, self, self._refresh_hypomux_status)", net_src)
        self.assertIn("r[0] == 0", net_src)

        self.assertEqual(fsutil.fmt_size(1536), "1.5 KB")


class TestGitHubToolboxUpgrades(unittest.TestCase):
    """验证借鉴 WinUtil / Win11Debloat / Optimizer / Wintoys 的新增能力。"""

    def test_new_system_and_privacy_tweaks_registered(self):
        rt_ids = {t.id for t in rt_defs.REGISTRY_TWEAKS}
        for tid in ("mpo_win11", "ntfs_8dot3_off", "power_throttling_off"):
            self.assertIn(tid, rt_ids)
        priv_ids = {t.id for t in privacy_engine.TWEAKS}
        for tid in ("privacy_ai_24h2", "privacy_activity_history", "privacy_location"):
            self.assertIn(tid, priv_ids)
        # 确保 mpo_win11 / ntfs / power_throttling 可读且非空
        for tw in (rt_defs.REGISTRY_TWEAKS + privacy_engine.TWEAKS):
            if tw.id in ("mpo_win11", "ntfs_8dot3_off", "power_throttling_off",
                         "privacy_ai_24h2", "privacy_activity_history", "privacy_location"):
                with mock.patch("chudong_toolbox.core.tweaks_kit.probe_value", return_value=("missing", None)):
                    st = tw.read()
                self.assertIn("state", st)

    def test_appx_bloatware_list_expanded(self):
        for pkg in ("Clipchamp.Clipchamp", "Microsoft.Copilot", "MSTeams", "Microsoft.YourPhone"):
            self.assertIn(pkg, system_tools._REMOVABLE_FAMILIES)

    def test_dism_restore_health_and_sfc_scannow(self):
        fake_ok = mock.Mock(returncode=0, stdout="操作成功完成。\n", stderr="")
        with mock.patch.object(scanner.subprocess, "run", return_value=fake_ok):
            r1 = scanner.dism_restore_health()
            r2 = scanner.sfc_scannow()
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])

        with mock.patch.object(scanner.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("sfc", 600)):
            rt = scanner.sfc_scannow()
        self.assertFalse(rt["ok"])
        self.assertIn("超时", rt["msg"])

    def test_health_gaming_readiness_probe(self):
        self.assertIn("_probe_gaming_readiness", health_engine.PROBES)
        with mock.patch("chudong_toolbox.core.registry.probe_value", return_value=("missing", None)), \
             mock.patch("chudong_toolbox.modules.tweaks.rt.timer_engine.read_current",
                        return_value={"available": True, "current_ms": 1.0}):
            item = health_engine._probe_gaming_readiness()
        self.assertEqual(item["key"], "gaming_readiness")
        self.assertTrue(item["ok"])
        self.assertIn("定时器=1.0ms", item["value"])

    def test_hosts_telemetry_block_merge_and_remove(self):
        with tempfile.TemporaryDirectory() as td:
            hosts_f = Path(td) / "hosts"
            bak_f = Path(td) / "hosts_backup.txt"
            hosts_f.write_text("127.0.0.1\tlocalhost\n# my note\n", encoding="utf-8")
            with mock.patch.object(hosts_opt, "HOSTS_PATH", str(hosts_f)), \
                 mock.patch.object(hosts_opt, "BACKUP_PATH", str(bak_f)), \
                 mock.patch.object(hosts_opt, "_DATA_DIR", td), \
                 mock.patch.object(hosts_opt, "is_admin", return_value=True):
                r_on = hosts_opt.apply_telemetry_hosts(True)
                self.assertTrue(r_on["ok"])
                st1 = hosts_opt.get_status()
                self.assertTrue(st1["telemetry_blocked"])
                txt1 = hosts_f.read_text(encoding="utf-8")
                self.assertIn("127.0.0.1\tlocalhost", txt1)
                self.assertIn("0.0.0.0\tvortex.data.microsoft.com", txt1)

                r_off = hosts_opt.apply_telemetry_hosts(False)
                self.assertTrue(r_off["ok"])
                st2 = hosts_opt.get_status()
                self.assertFalse(st2["telemetry_blocked"])
                txt2 = hosts_f.read_text(encoding="utf-8")
                self.assertIn("127.0.0.1\tlocalhost", txt2)
                self.assertNotIn("vortex.data.microsoft.com", txt2)
