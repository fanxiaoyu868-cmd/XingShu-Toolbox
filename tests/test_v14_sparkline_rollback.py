"""v1.4 原生自绘折线图与「我的改动」精准回滚中心单测。"""
from __future__ import annotations

import math
import os
import subprocess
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

from chudong_toolbox.modules.dashboard.usecases import panel_view as pv  # noqa: E402
from chudong_toolbox.modules.dashboard.usecases import rollback_view as rv  # noqa: E402
from chudong_toolbox.modules.tweaks import restore_all  # noqa: E402


class TestRollbackViewNoQt(unittest.TestCase):
    """rollback_view 用例层必须零 Qt 依赖。"""

    def test_clean_subprocess_imports_no_pyside6(self):
        code = (
            "import sys; "
            f"sys.path.insert(0, {str(_PKG_ROOT)!r}); "
            "import chudong_toolbox.modules.dashboard.usecases.rollback_view as rv; "
            "qt = [m for m in sys.modules if m.startswith('PySide6')]; "
            "print('QT=' + str(len(qt)))"
        )
        r = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, check=True,
        )
        self.assertIn("QT=0", r.stdout)


class TestSparklineNormalizeAndCanvas(unittest.TestCase):
    """折线归一化数学与 QPainter 自绘控件。"""

    def test_normalize_filters_invalid_and_scales_bounds(self):
        self.assertEqual(pv.normalize_sparkline_points([10], 100, 24), [])
        self.assertEqual(pv.normalize_sparkline_points([None, True, math.nan, math.inf], 100, 24), [])

        pts = pv.normalize_sparkline_points([0, 50, 100], 104, 24, pad=2.0)
        self.assertEqual(len(pts), 3)
        self.assertEqual(pts[0], (2.0, 22.0))
        self.assertEqual(pts[1], (52.0, 12.0))
        self.assertEqual(pts[2], (102.0, 2.0))

    def test_normalize_flat_series_centers_vertically(self):
        pts = pv.normalize_sparkline_points([42, 42, 42], 104, 24, pad=2.0)
        self.assertEqual([y for _, y in pts], [12.0, 12.0, 12.0])

    def test_canvas_push_cap_and_offscreen_paint(self):
        from PySide6.QtWidgets import QApplication
        from chudong_toolbox.modules.dashboard.panel import _SparklineCanvas

        app = QApplication.instance() or QApplication([])
        c = _SparklineCanvas("#35c4e8", max_points=6)
        try:
            c.resize(120, 24)
            c.push(None)
            c.push(True)
            c.push(float("nan"))
            for i in range(10):
                c.push(i * 5.0)
            self.assertEqual(len(c.samples()), 6)
            self.assertEqual(c.samples()[0], 20.0)
            pix = c.grab()
            self.assertFalse(pix.isNull())
        finally:
            c.deleteLater()
            app.processEvents()


class TestRollbackViewAndRestoreStore(unittest.TestCase):
    """回滚中心展示行生成、审计格式化与单模块还原守卫。"""

    def test_build_store_rows_sorts_and_marks_restorable(self):
        report = {
            "ok": False,
            "stores": [
                {"key": "tasks", "label": "计划任务", "status": "absent", "entries": 0, "note": ""},
                {"key": "power_plan", "label": "激活电源方案", "status": "present", "entries": 1, "note": ""},
                {"key": "tweaks", "label": "注册表优化项", "status": "present", "entries": 5, "note": ""},
                {"key": "services", "label": "服务开关", "status": "corrupt", "entries": None, "note": "坏JSON"},
            ],
        }
        rows = rv.build_store_rows(report)
        self.assertEqual([r["key"] for r in rows], ["tweaks", "power_plan", "services", "tasks"])
        by_key = {r["key"]: r for r in rows}
        self.assertTrue(by_key["tweaks"]["restorable"])
        self.assertFalse(by_key["power_plan"]["restorable"])
        self.assertIn("请在对应功能页单独恢复", by_key["power_plan"]["display_text"])
        self.assertFalse(by_key["services"]["restorable"])
        self.assertFalse(by_key["tasks"]["restorable"])

    def test_format_audit_rows_and_confirm_text(self):
        self.assertEqual(rv.format_audit_rows([]), ["（暂无变更审计记录）"])
        lines = rv.format_audit_rows([
            {"ts": "2026-11-25T20:00:00", "module": "tweaks", "action": "apply", "ok": True, "msg": "ok1"},
            {"ts": "2026-11-25T20:01:00", "module": "network", "action": "dns", "ok": False, "msg": "err2"},
        ])
        self.assertEqual(len(lines), 2)
        self.assertIn("[失败] network · dns", lines[0])
        self.assertIn("[成功] tweaks · apply", lines[1])

        title, body = rv.restore_confirm_text({"key": "tweaks", "label": "注册表优化项", "entries": 3})
        self.assertIn("注册表优化项", title)
        self.assertIn("3 条", body)

    def test_restore_store_guards_non_admin_and_unknown_key(self):
        with mock.patch.object(restore_all, "is_admin", return_value=False):
            r = restore_all.restore_store("memory")
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])

        with mock.patch.object(restore_all, "is_admin", return_value=True):
            r2 = restore_all.restore_store("unknown_store_xyz")
        self.assertFalse(r2["ok"])
        self.assertIn("不支持", r2["msg"])

    def test_restore_store_dispatches_and_logs_audit(self):
        from chudong_toolbox.modules.tweaks import memory

        with mock.patch.object(restore_all, "is_admin", return_value=True), \
             mock.patch.object(memory, "restore",
                               return_value={"ok": True, "msg": "已还原内存优化"}) as m_restore, \
             mock.patch("chudong_toolbox.modules.audit.engine.log_change") as m_audit:
            r = restore_all.restore_store("memory")
        self.assertTrue(r["ok"])
        m_restore.assert_called_once()
        m_audit.assert_called_once()

    def test_rollback_dialog_requires_admin_and_confirm(self):
        from PySide6.QtWidgets import QApplication
        from chudong_toolbox.modules.dashboard.panel import _RollbackCenterDialog

        app = QApplication.instance() or QApplication([])
        fake_report = {
            "ok": True,
            "stores": [
                {"key": "memory", "label": "内存优化", "status": "present", "entries": 1, "note": ""},
            ],
            "summary": {"stores_total": 1, "stores_readable": 1, "stores_with_backup": 1, "entries_total": 1},
        }

        def sync_run_task(work, on_ok, *args, on_err=None, **kwargs):
            on_ok(work())
            return None

        with mock.patch("chudong_toolbox.modules.dashboard.ui_sections.run_task", side_effect=sync_run_task), \
             mock.patch("chudong_toolbox.modules.tweaks.rollback_report.build_report", return_value=fake_report), \
             mock.patch("chudong_toolbox.modules.audit.engine.list_changes", return_value=[]):
            dlg = _RollbackCenterDialog()
        try:
            self.assertTrue(dlg._restore_btn.isEnabled())
            # 1) 非管理员拒绝
            with mock.patch("chudong_toolbox.modules.dashboard.ui_sections.is_admin", return_value=False), \
                 mock.patch("chudong_toolbox.modules.dashboard.ui_sections.alert") as m_alert, \
                 mock.patch("chudong_toolbox.modules.tweaks.restore_all.restore_store") as m_rs:
                dlg._on_restore_selected()
            m_alert.assert_called_once()
            m_rs.assert_not_called()

            # 2) 二次确认选否取消
            with mock.patch("chudong_toolbox.modules.dashboard.ui_sections.is_admin", return_value=True), \
                 mock.patch("chudong_toolbox.modules.dashboard.ui_sections.confirm", return_value=False), \
                 mock.patch("chudong_toolbox.modules.tweaks.restore_all.restore_store") as m_rs:
                dlg._on_restore_selected()
            m_rs.assert_not_called()

            # 3) 二次确认选是则调用 restore_store
            with mock.patch("chudong_toolbox.modules.dashboard.ui_sections.is_admin", return_value=True), \
                 mock.patch("chudong_toolbox.modules.dashboard.ui_sections.confirm", return_value=True), \
                 mock.patch("chudong_toolbox.modules.dashboard.ui_sections.alert"), \
                 mock.patch("chudong_toolbox.modules.dashboard.ui_sections.run_task", side_effect=sync_run_task), \
                 mock.patch("chudong_toolbox.modules.tweaks.rollback_report.build_report", return_value=fake_report), \
                 mock.patch("chudong_toolbox.modules.audit.engine.list_changes", return_value=[]), \
                 mock.patch("chudong_toolbox.modules.tweaks.restore_all.restore_store",
                            return_value={"ok": True, "msg": "ok"}) as m_rs:
                dlg._on_restore_selected()
            m_rs.assert_called_once_with("memory")
        finally:
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

    def test_sched_msi_restore_and_capable_stores_sync(self):
        from chudong_toolbox.modules.dashboard.usecases import rollback_view
        from chudong_toolbox.modules.tweaks import rollback_report

        store_keys = {k for k, *_rest in rollback_report._STORES}
        self.assertNotIn("gpu_name", rollback_view.RESTORE_CAPABLE_STORES)
        for k in rollback_view.RESTORE_CAPABLE_STORES:
            self.assertIn(k, store_keys)

        noop_res = restore_all._restore_sched_msi({})
        self.assertTrue(noop_res["ok"])
        self.assertTrue(noop_res.get("noop"))

        with mock.patch("chudong_toolbox.modules.sched.msi_mode._enable_privileges"), \
             mock.patch("chudong_toolbox.modules.sched.msi_mode.restore_value", return_value=True) as m_rv:
            res = restore_all._restore_sched_msi({"sched_msi_mode": {"PCI\\DEV1::msi": {}}})
        self.assertTrue(res["ok"])
        m_rv.assert_called_once_with("sched_msi_mode", "PCI\\DEV1::msi")


if __name__ == "__main__":
    unittest.main()
