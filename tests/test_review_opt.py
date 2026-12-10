# -*- coding: utf-8 -*-
"""2026-11-07 复盘优化批次 R-01~R-04 的判据（ISS-209）。

不建 QApplication、不写系统；UI 文案用 AST/源码锁，行为用临时目录与 mock。
每项都配变异反证，防止「判据恒绿」。
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core.framework import cli  # noqa: E402

CLI_PY = Path(BASE) / "core" / "framework" / "cli.py"
PANEL_PY = Path(BASE) / "modules" / "tweaks" / "panel.py"


# ---- R-01：精简模式提示必须指向「分组」，不是已不存在的并列标签 ----

def hint_source(src: str) -> str:
    """只取 `_simple_hint = QLabel(...)` 的实参——注释里解释旧措辞不算数。"""
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Attribute) and t.attr == "_simple_hint"
                for t in n.targets):
            return ast.get_source_segment(src, n.value) or ""
    return ""


def hint_is_group_aware(src: str) -> bool:
    hint = hint_source(src)
    return "已隐藏专家标签（" in hint and "设置 → 常规与外观 → 精简模式" in hint


class TestR01SimpleHint(unittest.TestCase):
    def setUp(self):
        self.src = PANEL_PY.read_text(encoding="utf-8")

    def test_real_hint_is_group_aware(self):
        self.assertTrue(hint_is_group_aware(self.src))

    def test_lock_has_teeth(self):
        mutant = self.src.replace("已隐藏专家标签（", "已隐藏（").replace(
            "在「设置 → 常规与外观 → 精简模式」", "在设置里"
        )
        self.assertNotEqual(mutant, self.src)
        self.assertFalse(hint_is_group_aware(mutant))


# ---- R-03：冻结态自检要解释「读不到」是预期降级 ----

class TestR03FrozenExplanation(unittest.TestCase):
    def setUp(self):
        self.src = CLI_PY.read_text(encoding="utf-8")

    def test_explanation_present(self):
        self.assertIn("上面的「读不到」是预期降级，不是文件缺失", self.src)
        self.assertIn('if r["mode"] == "frozen":', self.src)

    def test_lock_has_teeth(self):
        # 说明是跨行拼接的，只删第一行会留下孤立片段 ⇒ 直接删关键句。
        key = "上面的「读不到」是预期降级，不是文件缺失。"
        mutant = self.src.replace(key, "")
        self.assertNotEqual(mutant, self.src)
        self.assertIn(key, self.src)
        self.assertNotIn(key, mutant)


# ---- R-04：--doctor 汇总只读诊断 ----

DOCTOR_INT = {"ok": True, "mode": "source", "key_ok": True,
              "msg": "内置信任根完整性：通过", "matched": [], "mismatched": [],
              "missing": [], "source_mode": "full"}
DOCTOR_PEND = {"transactions": 0, "steps": 0, "recoverable": 0,
               "unrecoverable": 0, "ids": []}


class TestR04Doctor(unittest.TestCase):
    def _run(self, *, integrity=None, pend=None):
        payloads = [
            mock.patch("chudong_toolbox.core.integrity.verify_runtime",
                       return_value={**DOCTOR_INT, **(integrity or {})}),
            mock.patch("chudong_toolbox.core.framework.journal.pending_summary",
                       return_value={**DOCTOR_PEND, **(pend or {})}),
        ]
        for p in payloads:
            p.start()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli._cmd_doctor(["--doctor", "--json"])
            return rc, json.loads(buf.getvalue())
        finally:
            for p in reversed(payloads):
                p.stop()

    def test_happy_path_is_ok_and_free_edition_does_not_fail(self):
        rc, out = self._run()
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["integrity_ok"])

    def test_integrity_failure_makes_overall_fail(self):
        _rc, out = self._run(integrity={"ok": False})
        self.assertFalse(out["ok"])
        self.assertFalse(out["integrity_ok"])

    def test_pending_transaction_makes_overall_fail(self):
        _rc, out = self._run(pend={"transactions": 2, "steps": 3,
                                   "unrecoverable": 1})
        self.assertFalse(out["ok"])
        self.assertEqual(out["pending_transactions"], 2)

    def test_wiring_and_documentation(self):
        src = CLI_PY.read_text(encoding="utf-8")
        self.assertIn('("--doctor", _cmd_doctor)', src)
        self.assertIn("--doctor [--json]", src)
        self.assertIn("def _cmd_doctor", src)
        for name in ("verify_runtime", "pending_summary"):
            self.assertIn(name, src)

    def test_wiring_lock_has_teeth(self):
        src = CLI_PY.read_text(encoding="utf-8")
        mutant = src.replace('    ("--doctor", _cmd_doctor),\n', "")
        self.assertNotEqual(mutant, src)
        self.assertIn('("--doctor", _cmd_doctor)', src)
        self.assertNotIn('("--doctor", _cmd_doctor)', mutant)


if __name__ == "__main__":
    unittest.main(verbosity=2)
