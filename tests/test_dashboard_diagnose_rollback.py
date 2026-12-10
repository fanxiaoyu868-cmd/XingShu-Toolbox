"""首页「一键诊断 → 应用推荐」接线修复与「已改项盘点」只读概览单测。"""
from __future__ import annotations

import os
import sys
import unittest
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

from chudong_toolbox.modules.dashboard.panel import DashboardPanel  # noqa: E402
from chudong_toolbox.modules.tweaks import rollback_report as RR  # noqa: E402


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestRollbackFormatSummary(unittest.TestCase):
    """rollback_report.format_summary 纯函数输出格式。"""

    def test_with_active_backups_and_broken_store(self):
        report = {
            "ok": False,
            "stores": [
                {"key": "tweaks", "label": "注册表优化", "status": "present", "entries": 12, "note": "含 2 条删除还原"},
                {"key": "services", "label": "系统服务", "status": "present", "entries": 0, "note": ""},
                {"key": "network", "label": "网络优化", "status": "corrupt", "entries": None, "note": ""},
            ],
            "summary": {
                "stores_total": 3,
                "stores_readable": 2,
                "stores_with_backup": 1,
                "entries_total": 12,
            },
        }
        text = RR.format_summary(report)
        self.assertIn("2/3 个备份存储", text)
        self.assertIn("1 个模块有可恢复备份（合计 12 条）", text)
        self.assertIn("注册表优化：12 条（含 2 条删除还原）", text)
        self.assertNotIn("系统服务：0 条", text)
        self.assertIn("以下备份存储读取异常：网络优化", text)
        self.assertIn("一键恢复", text)

    def test_without_any_backups(self):
        report = {
            "ok": True,
            "stores": [
                {"key": "tweaks", "label": "注册表优化", "status": "absent", "entries": 0, "note": ""},
            ],
            "summary": {
                "stores_total": 1,
                "stores_readable": 1,
                "stores_with_backup": 0,
                "entries_total": 0,
            },
        }
        text = RR.format_summary(report)
        self.assertIn("0 个模块有可恢复备份（合计 0 条）", text)
        self.assertIn("当前无待恢复的模块备份", text)


class TestDashboardDiagnoseAndRollbackUI(unittest.TestCase):
    """DashboardPanel 诊断推荐按钮启用与已改项盘点只读流。"""

    def setUp(self):
        _app()
        with mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._refresh"), \
             mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._ab_load_initial"), \
             mock.patch("chudong_toolbox.modules.dashboard.panel.DashboardPanel._gs_load_reflex"):
            self.panel = DashboardPanel()

    def tearDown(self):
        self.panel.hide()
        self.panel.deleteLater()

    def test_diagnose_enables_apply_btn_for_actionable_recommendation(self):
        fake_diag = {
            "recommendations": [
                {
                    "key": "scene.esports",
                    "scene": "esports",
                    "steps_desc": "电竞场景档",
                    "reason": "GPU 负载高",
                }
            ],
            "probes": {},
        }
        fake_health = {"ok": True, "score": 100, "items": []}

        def sync_run_task(work, on_ok, *args, on_err=None, **kwargs):
            on_ok(work())
            return None

        with mock.patch("chudong_toolbox.modules.dashboard.panel.run_task", side_effect=sync_run_task), \
             mock.patch("chudong_toolbox.modules.diagnose.engine.diagnose", return_value=fake_diag), \
             mock.patch("chudong_toolbox.modules.diagnose.engine.format_report", return_value="诊断完成"), \
             mock.patch("chudong_toolbox.modules.health.engine.summarize", return_value=fake_health), \
             mock.patch("chudong_toolbox.modules.health.views.health_rows", return_value=["一切正常"]):
            self.panel._run_diagnose()

        self.assertTrue(self.panel._diag_apply_btn.isEnabled())
        self.assertIs(self.panel._diag_result, fake_diag)

    def test_diagnose_keeps_apply_btn_disabled_for_keep_current(self):
        fake_diag = {
            "recommendations": [{"key": "keep_current", "reason": "状态良好"}],
            "probes": {},
        }
        fake_health = {"ok": True, "score": 100, "items": []}

        def sync_run_task(work, on_ok, *args, on_err=None, **kwargs):
            on_ok(work())
            return None

        with mock.patch("chudong_toolbox.modules.dashboard.panel.run_task", side_effect=sync_run_task), \
             mock.patch("chudong_toolbox.modules.diagnose.engine.diagnose", return_value=fake_diag), \
             mock.patch("chudong_toolbox.modules.diagnose.engine.format_report", return_value="保持现状"), \
             mock.patch("chudong_toolbox.modules.health.engine.summarize", return_value=fake_health), \
             mock.patch("chudong_toolbox.modules.health.views.health_rows", return_value=["一切正常"]):
            self.panel._run_diagnose()

        self.assertFalse(self.panel._diag_apply_btn.isEnabled())

    def test_rollback_inspect_renders_summary_and_restores_button(self):
        fake_report = {
            "ok": True,
            "stores": [
                {"key": "tweaks", "label": "注册表优化", "status": "present", "entries": 4, "note": ""},
            ],
            "summary": {
                "stores_total": 1,
                "stores_readable": 1,
                "stores_with_backup": 1,
                "entries_total": 4,
            },
        }

        def sync_run_task(work, on_ok, *args, on_err=None, **kwargs):
            on_ok(work())
            return None

        with mock.patch("chudong_toolbox.modules.dashboard.panel.run_task", side_effect=sync_run_task), \
             mock.patch("chudong_toolbox.modules.tweaks.rollback_report.build_report", return_value=fake_report):
            self.panel._run_rollback_inspect()

        self.assertTrue(self.panel._rollback_btn.isEnabled())
        self.assertEqual(self.panel._rollback_btn.text(), "已改项盘点")
        self.assertIn("注册表优化：4 条", self.panel._scene_detail.text())

    def test_rollback_inspect_error_restores_button(self):
        def err_run_task(work, on_ok, *args, on_err=None, **kwargs):
            if on_err is not None:
                on_err("RuntimeError: boom")
            return None

        with mock.patch("chudong_toolbox.modules.dashboard.panel.run_task", side_effect=err_run_task):
            self.panel._run_rollback_inspect()

        self.assertTrue(self.panel._rollback_btn.isEnabled())
        self.assertEqual(self.panel._rollback_btn.text(), "已改项盘点")
        self.assertIn("盘点失败：", self.panel._scene_detail.text())
