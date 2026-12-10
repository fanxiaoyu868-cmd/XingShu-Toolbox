# -*- coding: utf-8 -*-
"""v2.1 全面升级回归测试：DWM/Toast、命令面板与热切换、场景 Dry-Run 预演、游戏库发现与 .xshub 迁移包。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入


class TestDwmAndToast(unittest.TestCase):
    def test_dwm_safe_offscreen(self) -> None:
        from chudong_toolbox.core import dwm

        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            self.assertFalse(dwm.apply_window_chrome(None, dark=True))
            self.assertEqual(dwm.apply_app_chrome(None, dark=True), 0)

    def test_toast_manager_stack_limit_and_action(self) -> None:
        from PySide6.QtWidgets import QApplication, QWidget
        from chudong_toolbox.core.toast import ToastManager, show_toast

        _app = QApplication.instance() or QApplication([])
        host = QWidget()
        host.resize(900, 600)
        mgr = ToastManager(host)
        fired: list[str] = []
        c1 = mgr.push("T1", "m1", tone="ok", duration_ms=0, action_text="Undo", on_action=lambda: fired.append("u1"))
        mgr.push("T2", "m2", tone="warn", duration_ms=0)
        mgr.push("T3", "m3", tone="error", duration_ms=0)
        mgr.push("T4", "m4", tone="info", duration_ms=0)
        self.assertEqual(mgr.active_count(), 3)
        self.assertIsNotNone(c1)
        card = show_toast(host, "Direct", "hello", tone="ok", duration_ms=0)
        self.assertIsNotNone(card)
        host.close()
        host.deleteLater()


class TestScenePreviewAndUnbox(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        from chudong_toolbox.modules.scenes import engine as sc
        from chudong_toolbox.modules.audit import engine as au

        p1 = mock.patch.object(sc, "_STATE_PATH", os.path.join(self._tmp.name, "scene_state.json"))
        p2 = mock.patch.object(au, "_DATA_DIR", self._tmp.name)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.sc = sc

    def test_list_all_scenes_includes_unbox_while_keeping_legacy_three(self) -> None:
        self.assertEqual([x["key"] for x in self.sc.list_scenes()], ["esports", "meeting", "silent"])
        self.assertEqual([x["key"] for x in self.sc.list_all_scenes()], ["esports", "unbox", "meeting", "silent"])

    def test_preview_scene_returns_structured_diff_without_writes(self) -> None:
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid", return_value="AAA-111"), \
             mock.patch("chudong_toolbox.modules.power.powercfg.list_schemes", return_value=[{"guid": "AAA-111", "name": "平衡"}]), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.get_current_preset", return_value="默认"):
            diff = self.sc.preview_scene("esports", include_optional=True)
        self.assertTrue(diff["ok"])
        self.assertEqual(diff["scene"], "esports")
        modules = [c["module"] for c in diff["changes"]]
        self.assertIn("电源方案", modules)
        self.assertIn("前台窗口调度", modules)
        self.assertIn("网络栈加速", modules)
        self.assertTrue(any(c["optional"] for c in diff["changes"]))

    def test_apply_scene_records_snapshot_history(self) -> None:
        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile", return_value="G"), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset", return_value={"ok": True, "msg": "ok"}), \
             mock.patch("chudong_toolbox.modules.tweaks.registry_tweaks.apply_tweak_set", return_value={"ok": True, "msg": "ok"}), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid", return_value="ORIG-GUID"):
            r = self.sc.apply_scene("unbox")
        self.assertTrue(r["ok"], r["msg"])
        hist = self.sc.get_scene_history()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["to_scene"], "unbox")
        self.assertEqual(hist[0]["previous_power_guid"], "ORIG-GUID")


class TestPaletteAndRegistryV21(unittest.TestCase):
    def test_registry_page_index_and_palette_scenes(self) -> None:
        from chudong_toolbox.core.framework import palette, registry

        idx = registry.page_index_by_id("settings")
        self.assertIsNotNone(idx)
        self.assertEqual(registry.descriptors()[idx], registry.page_by_id("settings"))

        entries = palette.build_palette_entries(include_capabilities=False)
        aids = {e.action_id for e in entries if e.kind == palette.KIND_ACTION}
        for need in ("scene:esports", "scene:unbox", "scene:meeting", "scene:silent", "scene:restore", "export_bundle"):
            self.assertIn(need, aids)


class TestGameLibraryAndBundleSync(unittest.TestCase):
    def test_discover_game_dir_filters_installers(self) -> None:
        from chudong_toolbox.modules.gamesession.library_scan import _pick_main_exe

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "unins000.exe").write_bytes(b"0" * 5000)
            (root / "CrashReporter.exe").write_bytes(b"0" * 5000)
            (root / "GameClient-Win64-Shipping.exe").write_bytes(b"0" * 2048)
            self.assertEqual(_pick_main_exe(root), "gameclient-win64-shipping.exe")

    def test_export_inspect_import_bundle_roundtrip(self) -> None:
        from chudong_toolbox.modules.settings import bundle_sync

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "test.xshub"
            sample_cfg = {"theme_mode": "dark", "simple_mode": False}
            saved_cfg: dict = {}
            upserted: list[dict] = []

            with mock.patch.object(bundle_sync, "get_config", return_value=sample_cfg), \
                 mock.patch.object(bundle_sync, "set_config", side_effect=lambda k, v: saved_cfg.__setitem__(k, v)), \
                 mock.patch("chudong_toolbox.modules.gamesession.engine.load_profiles",
                            return_value=[{"exe": "valorant.exe", "name": "VALORANT"}]), \
                 mock.patch("chudong_toolbox.modules.gamesession.engine.upsert_profile",
                            side_effect=lambda gp, merge=False: (upserted.append((gp, merge)) or {"ok": True})), \
                 mock.patch("chudong_toolbox.modules.profiles.engine.collect_snapshot",
                            return_value={"items": [{"id": "t1"}]}, create=True):
                exp = bundle_sync.export_bundle(str(out))
                self.assertTrue(exp["ok"], exp["msg"])
                info = bundle_sync.inspect_bundle(str(out))
                self.assertTrue(info["ok"])
                self.assertEqual(info["config_keys"], 2)
                self.assertEqual(info["game_count"], 1)
                imp = bundle_sync.import_bundle(str(out))
                self.assertTrue(imp["ok"])
                self.assertEqual(saved_cfg, sample_cfg)
                self.assertEqual(len(upserted), 1)
                self.assertTrue(upserted[0][1])  # merge=True


if __name__ == "__main__":
    unittest.main()
