# -*- coding: utf-8 -*-
"""CLI 只读契约：定时器 scan 分支不得再触发写注册表（ISS-212 / R-06）。

不建 QApplication、不写系统。核心是 AST 反向锁 + 变异反证。
"""
from __future__ import annotations

import ast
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

from chudong_toolbox.modules.tweaks.rt import timer_engine as te  # noqa: E402

CLI_PY = Path(BASE) / "core" / "framework" / "cli.py"

_FAKE_READ = {"available": True, "current_ms": 1.0, "coarsest_ms": 15.6,
              "finest_ms": 0.5, "reg_enabled": True, "msg": "ok"}


def _scan_calls(src: str) -> list[int]:
    return [n.lineno for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "scan"]


class TestPreviewScanPureRead(unittest.TestCase):
    def test_returns_presets_and_current_without_writing(self):
        with mock.patch.object(te, "read_current", return_value=_FAKE_READ) as rd:
            p = te.preview_scan()
        rd.assert_called_once_with()
        self.assertTrue(p["ok"])
        self.assertIs(p["writes_system"], False)
        self.assertEqual(p["presets_ms"], [float(v) for v in te.PRESETS_MS])
        self.assertEqual(p["current_ms"], 1.0)
        self.assertIn("不提供", p["note"])

    def test_custom_presets_are_respected(self):
        with mock.patch.object(te, "read_current", return_value=_FAKE_READ):
            p = te.preview_scan(presets_ms=(0.5, 1.0))
        self.assertEqual(p["presets_ms"], [0.5, 1.0])

    def test_unavailable_reading_fails_closed(self):
        with mock.patch.object(te, "read_current",
                               return_value={"available": False}):
            p = te.preview_scan()
        self.assertFalse(p["ok"])
        self.assertNotIn("presets_ms", p)

    def test_preview_never_calls_the_writing_scan(self):
        with mock.patch.object(te, "read_current", return_value=_FAKE_READ), \
                mock.patch.object(te, "scan", side_effect=AssertionError("写了系统")):
            p = te.preview_scan()
        self.assertTrue(p["ok"])


class TestCliReadonlyLock(unittest.TestCase):
    def setUp(self):
        self.src = CLI_PY.read_text(encoding="utf-8")

    def test_cli_has_no_scan_call(self):
        self.assertEqual(_scan_calls(self.src), [],
                         "CLI 重新出现了会写 HKLM 的 scan() 调用")
        self.assertIn("preview_scan()", self.src)

    def test_lock_has_teeth(self):
        mutant = self.src.replace("p = te.preview_scan()", "p = te.scan()")
        self.assertNotEqual(mutant, self.src, "变异没生效，下面会假绿")
        self.assertTrue(_scan_calls(mutant), "反向锁对写调用回流没有牙")

    def test_help_and_docstring_say_readonly(self):
        self.assertIn("只读预演", self.src)
        self.assertNotIn("会写注册表", self.src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
