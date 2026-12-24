# -*- coding: utf-8 -*-
"""Post-v2.2.0 升级专项回归测试：WinGet 升级与清单、Win11 AI 去臃肿、Dry-Run 预览与 CI 工作流。"""
from __future__ import annotations

import json
import os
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

import _env_guard  # noqa: E402,F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from chudong_toolbox.core import tweak_panel, tweaks_meta  # noqa: E402
from chudong_toolbox.modules.privacy import engine as privacy_engine  # noqa: E402
from chudong_toolbox.modules.settings import winget_apps  # noqa: E402
from chudong_toolbox.modules.tweaks.rt import _defs as rt_defs  # noqa: E402
from chudong_toolbox.modules.tweaks.ui import tab_debloat  # noqa: E402


class TestWingetUpgradeAndManifest(unittest.TestCase):
    def test_parse_winget_upgrade_english_and_chinese(self):
        en_out = (
            "   - \n"
            "Name                    Id                   Version  Available  Source\n"
            "-----------------------------------------------------------------------\n"
            "7-Zip 24.08 (x64)       7zip.7zip            24.08    24.09      winget\n"
            "Visual Studio Code      Microsoft.VSCode     1.95.0   1.96.2     winget\n"
            "2 upgrades available.\n"
        )
        rows = winget_apps.parse_winget_upgrade_output(en_out)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "7zip.7zip")
        self.assertEqual(rows[0]["version"], "24.08")
        self.assertEqual(rows[0]["available"], "24.09")
        self.assertEqual(rows[1]["id"], "Microsoft.VSCode")

        zh_out = (
            "名称            ID                  版本    可用    源\n"
            "--------------------------------------------------------\n"
            "Everything      voidtools.Everything 1.4.1  1.4.2   winget\n"
            "1 个升级可用。\n"
        )
        zh_rows = winget_apps.parse_winget_upgrade_output(zh_out)
        self.assertEqual(len(zh_rows), 1)
        self.assertEqual(zh_rows[0]["id"], "voidtools.Everything")
        self.assertEqual(zh_rows[0]["available"], "1.4.2")

    def test_probe_upgrade_export_import_fallbacks(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(winget_apps.probe_winget_upgrades()["ok"])
            self.assertFalse(winget_apps.upgrade_apps(["7zip.7zip"])["ok"])
            self.assertFalse(winget_apps.export_manifest("demo.json")["ok"])
            self.assertFalse(winget_apps.import_manifest("demo.json")["ok"])

        with tempfile.TemporaryDirectory() as td:
            bad_json = Path(td) / "bad.json"
            bad_json.write_text('{"foo": 1}', encoding="utf-8")
            with mock.patch("shutil.which", return_value="winget"):
                res_bad = winget_apps.import_manifest(str(bad_json))
                self.assertFalse(res_bad["ok"])
                self.assertIn("Sources", res_bad["msg"])

                good_json = Path(td) / "manifest.json"
                good_json.write_text(json.dumps({"Sources": []}), encoding="utf-8")
                fake_ok = mock.Mock(returncode=0, stdout="", stderr="")
                with mock.patch.object(winget_apps.subprocess, "run", return_value=fake_ok):
                    res_imp = winget_apps.import_manifest(str(good_json))
                    self.assertTrue(res_imp["ok"])
                    out_json = Path(td) / "exported.json"
                    out_json.write_text(json.dumps({"Sources": []}), encoding="utf-8")
                    res_exp = winget_apps.export_manifest(str(out_json))
                    self.assertTrue(res_exp["ok"])
                    res_upg = winget_apps.upgrade_apps(["7zip.7zip"])
                    self.assertTrue(res_upg["ok"])
                    self.assertEqual(res_upg["upgraded"], ["7zip.7zip"])


class TestWin11AiTweaksAndMeta(unittest.TestCase):
    def test_new_ai_tweaks_registered_and_in_debloat(self):
        by_id = {t.id: t for t in privacy_engine.TWEAKS}
        for tid in ("privacy_paint_ai", "privacy_notepad_ai", "privacy_wsai_fabric"):
            self.assertIn(tid, by_id)
            self.assertIn(tid, tab_debloat._DEBLOAT_IDS)
            with mock.patch("chudong_toolbox.core.tweaks_kit.probe_value", return_value=("missing", None)):
                st = by_id[tid].read()
            self.assertIn("state", st)
        self.assertIn("desk_end_task", tab_debloat._DEBLOAT_IDS)

    def test_timer_and_dyn_tick_have_uefi_hpet_advice(self):
        by_id = {t.id: t for t in rt_defs.REGISTRY_TWEAKS}
        self.assertIn("HPET", by_id["timer"].desc)
        self.assertIn("HPET", by_id["dyn_tick_off"].desc)

    def test_tweaks_meta_and_dry_run_preview(self):
        all_meta = tweaks_meta.load_all_meta()
        for tid in ("vbs", "fse", "timer", "dyn_tick_off", "privacy_paint_ai",
                    "privacy_notepad_ai", "privacy_wsai_fabric"):
            self.assertIn(tid, all_meta)
            self.assertTrue(all_meta[tid].get("impact"))
            self.assertTrue(all_meta[tid].get("rollback"))

        tw = next(t for t in privacy_engine.TWEAKS if t.id == "privacy_wsai_fabric")
        verify_sample = {
            "requires_reboot": True,
            "items": [{
                "path": r"HKLM\SYSTEM\CurrentControlSet\Services\WSAIFabricSvc\Start",
                "expected": "4",
                "actual": "2",
                "matched": False,
            }],
        }
        txt = tweak_panel.format_dry_run_preview(tw, verify_sample)
        self.assertIn("WSAIFabricSvc", txt)
        self.assertIn("Dry-Run", txt)
        self.assertIn("回滚方案", txt)
        self.assertIn("待修改", txt)

    def test_dry_run_dialog_smoke_offscreen(self):
        from PySide6.QtWidgets import QApplication

        _ = QApplication.instance() or QApplication([])
        tw = next(t for t in privacy_engine.TWEAKS if t.id == "privacy_notepad_ai")
        dlg = tweak_panel._DryRunPreviewDialog(tw, None, is_applied=False)
        self.assertIn("Dry-Run", dlg.windowTitle())
        dlg.close()


class TestOpenSourceWorkflowsAndDocs(unittest.TestCase):
    def test_ci_release_and_english_readme(self):
        root = Path(_BASE)
        ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("actions/checkout@v6", ci)
        self.assertIn("actions/setup-python@v6", ci)
        self.assertIn("actions/upload-artifact@v7", ci)

        rel = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("gh release", rel)
        self.assertIn("SHA256SUMS.txt", rel)

        en = (root / "README.en.md").read_text(encoding="utf-8")
        self.assertIn("XingShu Toolbox", en)
        self.assertIn("GPL-3.0", en)
        zh = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("README.en.md", zh)


if __name__ == "__main__":
    unittest.main()
