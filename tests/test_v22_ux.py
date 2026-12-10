# -*- coding: utf-8 -*-
"""v2.2 用户体验重构、极简侧栏、待重启队列与 GitHub 开源刚需模块回归测试。"""
from __future__ import annotations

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


class TestRebootQueueAndWidgets(unittest.TestCase):
    def test_reboot_queue_tracks_add_remove_clear(self):
        from chudong_toolbox.core import reboot_queue

        reboot_queue.clear_pending()
        seen: list[int] = []
        cb = lambda: seen.append(reboot_queue.pending_count())
        reboot_queue.subscribe(cb)
        try:
            reboot_queue.record_pending("tweak:vbs", "VBS 关闭")
            self.assertEqual(reboot_queue.pending_count(), 1)
            reboot_queue.record_pending("net:master", "网络协议栈优化")
            self.assertEqual(reboot_queue.pending_count(), 2)
            reboot_queue.remove_pending("tweak:vbs")
            self.assertEqual(reboot_queue.pending_count(), 1)
            reboot_queue.clear_pending()
            self.assertEqual(reboot_queue.pending_count(), 0)
            self.assertEqual(seen, [1, 2, 1, 0])
        finally:
            reboot_queue.unsubscribe(cb)
            reboot_queue.clear_pending()

    def test_widgets_flow_switch_and_empty_state(self):
        from PySide6.QtWidgets import QApplication, QPushButton, QWidget
        from chudong_toolbox.core.widgets import EmptyStateWidget, FlowLayout, ToggleSwitch

        _ = QApplication.instance() or QApplication([])
        host = QWidget()
        flow = FlowLayout(host)
        flow.addWidget(QPushButton("A"))
        flow.addWidget(QPushButton("B"))
        self.assertEqual(flow.count(), 2)
        self.assertGreater(flow.heightForWidth(60), 0)

        sw = ToggleSwitch(checked=True)
        self.assertTrue(sw.isChecked())
        sw.setChecked(False)
        self.assertFalse(sw.isChecked())

        hit = []
        es = EmptyStateWidget("暂无内容", "请先扫描", action_text="开始", on_action=lambda: hit.append(1))
        es._action_btn.click()
        self.assertEqual(hit, [1])


class TestSpaceAnalyzerAndWinget(unittest.TestCase):
    def test_analyze_drive_scans_real_temp_tree_and_protects_system_files(self):
        from chudong_toolbox.modules.cleanup import space_analyzer

        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "logs"
            sub.mkdir()
            big = sub / "dump.bin"
            big.write_bytes(b"x" * (2 * 1024 * 1024))
            small = sub / "small.txt"
            small.write_text("ok", encoding="utf-8")

            res = space_analyzer.analyze_drive(tmp, min_file_mb=1)
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["large_files"]), 1)
            self.assertEqual(res["large_files"][0]["name"], "dump.bin")
            self.assertTrue(res["large_files"][0]["deletable"])
            self.assertGreaterEqual(len(res["top_dirs"]), 1)

            ok_sys, reason = space_analyzer._is_safe_to_delete(r"C:\hiberfil.sys")
            if os.path.exists(r"C:\hiberfil.sys"):
                self.assertFalse(ok_sys)
                self.assertIn("hiberfil", reason.lower())

            del_res = space_analyzer.delete_large_file(str(big))
            self.assertTrue(del_res["ok"])
            self.assertFalse(big.exists())

    def test_winget_catalog_and_missing_winget_fallback(self):
        from chudong_toolbox.modules.settings import winget_apps

        self.assertGreaterEqual(len(winget_apps.CATALOG), 8)
        with mock.patch("shutil.which", return_value=None):
            st = winget_apps.probe_winget_status()
            self.assertFalse(st["ok"])
            self.assertFalse(st["winget_available"])
            ins = winget_apps.install_apps(["Microsoft.VCRedist.2015+.x64"])
            self.assertFalse(ins["ok"])


class TestStartupExtendedAndHealth(unittest.TestCase):
    def test_command_health_and_clsid_helpers(self):
        from chudong_toolbox.modules.tweaks import startup

        self.assertEqual(startup._check_command_health(sys.executable + " --flag"), "正常存在")
        self.assertEqual(
            startup._check_command_health(r'"C:\non_existent_folder_12345\ghost_app.exe" /silent'),
            "文件已缺失",
        )


if __name__ == "__main__":
    unittest.main()
