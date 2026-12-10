# -*- coding: utf-8 -*-
"""settings 审计时间线用例层的判据（三期第三步收尾刀）。

钉 `usecases/audit_view.py`：占位行、逐行渲染、以及"引擎读不到时不许让设置页崩"。
外加"不导入 Qt"的运行时判据与面板接线静态核对。
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.settings.usecases import audit_view as av  # noqa: E402

_MOD = "chudong_toolbox.modules.settings.usecases.audit_view"
_PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "settings", "panel.py")
_SRC = os.path.join(BASE, "chudong_toolbox", "modules", "settings",
                    "usecases", "audit_view.py")


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        code = ("import sys, importlib\n"
                f"importlib.import_module('{_MOD}')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")

    def test_no_qt_import_nodes(self):
        tree = ast.parse(open(_SRC, encoding="utf-8").read())
        banned = {"PySide6", "shiboken6"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.assertNotIn(a.name.split(".")[0], banned, f"第 {node.lineno} 行")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], banned, f"第 {node.lineno} 行")
                self.assertNotEqual(node.module, "core.ui", f"第 {node.lineno} 行")


class TestAuditRows(unittest.TestCase):
    def test_empty_gives_placeholder(self):
        with mock.patch.object(av, "_engine") as eng:
            eng.return_value.list_changes.return_value = []
            self.assertEqual(av.audit_rows(), [av.PLACEHOLDER_EMPTY])

    def test_rows_use_engine_format_line(self):
        """渲染必须与引擎**同源** —— 自己拼一遍就是两处真相。"""
        with mock.patch.object(av, "_engine") as eng:
            eng.return_value.list_changes.return_value = [{"a": 1}, {"a": 2}]
            eng.return_value.format_line.side_effect = lambda it: f"L{it['a']}"
            self.assertEqual(av.audit_rows(), ["L1", "L2"])
            self.assertEqual(eng.return_value.format_line.call_count, 2)

    def test_engine_failure_does_not_raise(self):
        """读不到审计不该让设置页崩 —— 但**必须说"读不到"**，不许冒充"没有记录"（ISS-129）。"""
        with mock.patch.object(av, "_engine", side_effect=OSError("坏了")):
            rows = av.audit_rows()
        self.assertEqual(len(rows), 1, "异常路径只该出一行占位")
        self.assertNotEqual(rows[0], av.PLACEHOLDER_EMPTY,
                            "把「读不到」折成「没有记录」= ISS-059 那一族")
        self.assertIn("读不到", rows[0], f"占位行没说出真实事实：{rows[0]}")
        self.assertIn("坏了", rows[0], "原因没带出来，用户与接手者都无从判断")

    def test_two_facts_two_wordings(self):
        """一条断言钉住"两种事实两种文案" —— 上面那条只证明它们不同。"""
        with mock.patch.object(av, "_engine") as eng:
            eng.return_value.list_changes.return_value = []
            empty = av.audit_rows()
        with mock.patch.object(av, "_engine", side_effect=PermissionError("拒绝访问")):
            unreadable = av.audit_rows()
        self.assertNotEqual(empty, unreadable)
        self.assertEqual(empty, [av.PLACEHOLDER_EMPTY])
        self.assertTrue(unreadable[0].startswith(av.UNREADABLE_PREFIX),
                        f"未读到的文案形状变了：{unreadable[0]}")

    def test_unreadable_line_stays_one_line_and_capped(self):
        """原因可能带换行与超长路径：占位行必须是**一行**且被截断。"""
        messy = OSError("第一行\n第二行堆栈\n" + "路" * 400)
        line = av.unreadable_line(messy)
        self.assertNotIn("\n", line, "占位行里出现了换行 ⇒ 列表项会被撑成一段")
        self.assertLessEqual(len(line), len(av.UNREADABLE_PREFIX) + av._REASON_MAX + 2)
        self.assertTrue(line.endswith("）"))
        self.assertEqual(av.unreadable_line(None)[-3:], "未知）")
        self.assertEqual(av.unreadable_line("   \n  ")[:len(av.UNREADABLE_PREFIX)],
                         av.UNREADABLE_PREFIX)

    def test_limit_passed_through(self):
        with mock.patch.object(av, "_engine") as eng:
            eng.return_value.list_changes.return_value = []
            av.audit_rows(7)
            eng.return_value.list_changes.assert_called_once_with(limit=7)

    def test_placeholder_wording(self):
        self.assertEqual(av.PLACEHOLDER_EMPTY, "（暂无变更审计记录）")
        self.assertNotEqual(av.UNREADABLE_PREFIX, av.PLACEHOLDER_EMPTY,
                            "两个占位若同句，ISS-129 的区分就只剩函数体在守")


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.dirname(_PANEL)
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "ui_extra.py", "ui_sections.py", "ui_actions.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_refresh_audit_uses_usecase_layer(self):
        seg = self._segment("_refresh_audit")
        self.assertIn("audit_view", seg)
        self.assertNotIn("list_changes", seg, "引擎调用该留在用例层")
        self.assertNotIn("（暂无变更审计记录）", seg, "占位文案该留在用例层")


if __name__ == "__main__":
    unittest.main(verbosity=2)
