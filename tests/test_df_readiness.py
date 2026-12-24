"""Tests for Delta Force compliance readiness check, overlay detection, and Defender exclusions."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
import _env_guard  # noqa: E402, F401 - must precede chudong_toolbox imports

from chudong_toolbox.core.tweaks_meta import get_tweak_meta  # noqa: E402
from chudong_toolbox.modules.champion import df_readiness  # noqa: E402


class TestOverlayDetection(unittest.TestCase):
    def test_detects_known_overlays_case_insensitive(self) -> None:
        res = df_readiness.detect_overlays({"Explorer.exe", "Discord.EXE", "rtss.exe"})
        self.assertTrue(res["ok"])
        found = {x["exe"] for x in res["detected"]}
        self.assertEqual(found, {"discord.exe", "rtss.exe"})

    def test_clean_when_no_overlays(self) -> None:
        res = df_readiness.detect_overlays({"explorer.exe", "dwm.exe"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["detected"], [])

    def test_reports_error_when_enum_fails(self) -> None:
        with mock.patch.object(df_readiness, "_list_running_process_names", return_value=(False, set(), "boom")):
            res = df_readiness.detect_overlays(None)
        self.assertFalse(res["ok"])
        self.assertIn("无法枚举", res["msg"])


class TestDefenderExclusionGuards(unittest.TestCase):
    def test_rejects_drive_root_and_relative_and_missing(self) -> None:
        ok, msg = df_readiness.validate_exclusion_path("")
        self.assertFalse(ok)
        ok, msg = df_readiness.validate_exclusion_path("relative/game")
        self.assertFalse(ok)
        ok, msg = df_readiness.validate_exclusion_path("C:\\")
        self.assertFalse(ok)
        self.assertIn("根目录", msg)
        ok, _ = df_readiness.validate_exclusion_path(r"C:\__definitely_missing_df_dir_2026__")
        self.assertFalse(ok)

    def test_accepts_normal_existing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_dir = Path(td) / "DeltaForce"
            game_dir.mkdir()
            ok, normalized = df_readiness.validate_exclusion_path(str(game_dir))
            self.assertTrue(ok)
            self.assertEqual(Path(normalized), game_dir)

    def test_rejects_system_root_env_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": td}):
                ok, msg = df_readiness.validate_exclusion_path(td)
                self.assertFalse(ok)
                self.assertIn("LOCALAPPDATA", msg)

    def test_add_requires_admin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(df_readiness, "is_admin", return_value=False):
                res = df_readiness.add_defender_exclusion(td)
            self.assertFalse(res["ok"])

    def test_add_and_remove_verify_readback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_dir = Path(td) / "DeltaForce"
            game_dir.mkdir()
            excl_file = str(Path(td) / "tracked.json")
            state = {"paths": []}

            def fake_ps(script: str, timeout: int = 20):
                if "Add-MpPreference" in script:
                    state["paths"].append(str(game_dir))
                    return subprocess.CompletedProcess([], 0, "", "")
                if "Remove-MpPreference" in script:
                    state["paths"] = [p for p in state["paths"] if p != str(game_dir)]
                    return subprocess.CompletedProcess([], 0, "", "")
                import json
                return subprocess.CompletedProcess([], 0, json.dumps(state["paths"]), "")

            with mock.patch.object(df_readiness, "is_admin", return_value=True), \
                 mock.patch.object(df_readiness, "_EXCL_RECORD_PATH", excl_file), \
                 mock.patch.object(df_readiness, "_run_ps_utf8", side_effect=fake_ps), \
                 mock.patch.object(df_readiness, "_log_excl_audit"):
                add_res = df_readiness.add_defender_exclusion(str(game_dir))
                self.assertTrue(add_res["ok"], add_res)
                self.assertEqual(df_readiness._load_tracked_exclusions(), [str(game_dir)])

                rem_res = df_readiness.remove_defender_exclusion(str(game_dir))
                self.assertTrue(rem_res["ok"], rem_res)
                self.assertEqual(df_readiness._load_tracked_exclusions(), [])

    def test_add_fails_honestly_when_readback_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_dir = Path(td) / "DeltaForce"
            game_dir.mkdir()
            excl_file = str(Path(td) / "tracked.json")

            def fake_ps(script: str, timeout: int = 20):
                return subprocess.CompletedProcess([], 0, "[]", "")

            with mock.patch.object(df_readiness, "is_admin", return_value=True), \
                 mock.patch.object(df_readiness, "_EXCL_RECORD_PATH", excl_file), \
                 mock.patch.object(df_readiness, "_run_ps_utf8", side_effect=fake_ps), \
                 mock.patch.object(df_readiness, "_log_excl_audit"):
                res = df_readiness.add_defender_exclusion(str(game_dir))
                self.assertFalse(res["ok"])
                self.assertIn("未在排除列表中核验到", res["msg"])


class TestReadinessAndMetadata(unittest.TestCase):
    def test_readiness_check_returns_structured_checks(self) -> None:
        with mock.patch("chudong_toolbox.modules.champion.psocleaner.detect",
                        return_value={"found": False}), \
             mock.patch("chudong_toolbox.modules.champion.graphics.shader_status",
                        return_value={"total_mb": 128}), \
             mock.patch.object(df_readiness, "probe_value", return_value=("missing", None)), \
             mock.patch("chudong_toolbox.modules.aceclean.engine.running_ace",
                        return_value={"ok": True, "running": []}), \
             mock.patch("chudong_toolbox.modules.aceclean.engine.priority_status",
                        return_value={"ok": True, "msg": "未降级"}), \
             mock.patch.object(df_readiness, "detect_overlays",
                               return_value={"ok": True, "msg": "清爽", "detected": []}), \
             mock.patch("chudong_toolbox.modules.sched.msi_mode.list_pci_msi_devices",
                        return_value=[]):
            res = df_readiness.run_readiness_check()
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["checks"]), 10)
        self.assertIn("严禁", res["compliance_note"]) if "严禁" in res["compliance_note"] else self.assertIn("绝不修改", res["compliance_note"])

    def test_expanded_gaming_tweaks_metadata_present(self) -> None:
        for tid in (
            "game_mode", "hags", "mpo", "mpo_win11", "game_task",
            "network", "qos", "power_throttling_off", "nvme_apst_off",
            "gpu_tdr_delay", "usb", "delivery_opt", "timer", "dyn_tick_off",
        ):
            meta = get_tweak_meta(tid)
            self.assertTrue(meta.get("impact"), f"missing impact for {tid}")
            self.assertTrue(meta.get("advice"), f"missing advice for {tid}")
            self.assertTrue(meta.get("rollback"), f"missing rollback for {tid}")


if __name__ == "__main__":
    unittest.main()
