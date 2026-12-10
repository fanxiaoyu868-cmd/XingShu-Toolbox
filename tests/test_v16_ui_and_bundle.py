"""UI 减负、GameSession CoreX UI 绑定、命令面板新动作与排障包导出单测。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_PKG_ROOT = _TESTS_DIR.parents[1]
for _p in (str(_TESTS_DIR), str(_PKG_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: F401 - 必须在任何项目导入前重定向 LOCALAPPDATA/APPDATA

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from chudong_toolbox.core.framework import palette  # noqa: E402
from chudong_toolbox.modules.dashboard.panel import DashboardPanel  # noqa: E402
from chudong_toolbox.modules.feedback import store as fb_store  # noqa: E402


class TestSupportBundleAndRedaction(unittest.TestCase):
    """排障包导出与用户名脱敏。"""

    def test_redact_text_masks_username(self):
        with mock.patch.dict(os.environ, {"USERNAME": "AliceTest"}):
            masked = fb_store._redact_text(r"C:\Users\AliceTest\AppData\Local\jin.log")
        self.assertNotIn("AliceTest", masked)
        self.assertIn("<USER>", masked)

    def test_export_support_bundle_creates_valid_zip(self):
        with tempfile.TemporaryDirectory() as td:
            out_zip = os.path.join(td, "bundle.zip")
            with mock.patch.object(fb_store, "load_reports", return_value=[{"id": "1", "title": "t"}]), \
                 mock.patch("chudong_toolbox.modules.audit.engine.list_changes", return_value=[]), \
                 mock.patch("chudong_toolbox.core.log.tail_lines", return_value=["line1", "line2"]):
                res = fb_store.export_support_bundle(out_zip)

            self.assertTrue(res["ok"])
            self.assertTrue(os.path.isfile(out_zip))
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(names, {"meta.json", "audit_recent.json", "reports.json", "jin_tail.log"})
                self.assertIn("line1", zf.read("jin_tail.log").decode("utf-8"))


class TestDashboardCoreXUIBindingAndPalette(unittest.TestCase):
    """GameSession CoreX 下拉表单收集与命令面板新动作。"""

    def test_palette_includes_diagnose_and_simple_mode_actions(self):
        entries = palette.build_palette_entries(include_capabilities=False)
        action_ids = {e.action_id for e in entries if e.kind == palette.KIND_ACTION}
        self.assertIn("run_diagnose", action_ids)
        self.assertIn("toggle_simple_mode", action_ids)

    def test_dashboard_gs_collect_form_includes_sched_preset(self):
        app = QApplication.instance() or QApplication([])
        with mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._refresh"), \
             mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._ab_load_initial"), \
             mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._gs_load_reflex"):
            panel = DashboardPanel()
        try:
            panel._gs_exe.setText("cs2.exe")
            panel._gs_sched.addItem("FPS_CoreX")
            panel._gs_sched.setCurrentText("FPS_CoreX")
            form = panel._gs_collect_form()
            self.assertIsNotNone(form)
            self.assertEqual(form["sched_preset"], "FPS_CoreX")
        finally:
            panel.hide()
            panel.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
