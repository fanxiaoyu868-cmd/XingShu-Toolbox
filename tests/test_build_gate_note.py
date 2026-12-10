# -*- coding: utf-8 -*-
"""构建元信息 `gate_stamp` 的三态记号 —— 不许把"没验过"写成 `unknown`（2026-11-04）。

缺陷形状：`tools/build.py` 曾把
``elif args.no_gate_check: GATE_NOTE = "bypassed"``
写在 ``if args.check_gates or not args.no_gate_check`` **里面** —— 逃生时整个 if
不成立，该 elif 恒不可达，`GATE_NOTE` 停在初值 ``"unknown"``。帮助文本和
`gate_stamp.py` docstring 却都承诺记 ``"bypassed"``。产物自带的可追溯记号于是
永远说不清"这轮到底验没验"。

判据分两层，缺一不可：
1. **真跑**：在测试进程里调 `main()`（把 PyInstaller 指成不存在的路径，
   因此绝不会真构建），断言 `--no-gate-check` 后 `GATE_NOTE == "bypassed"`；
2. **接线锁 + 变异反证**：纯函数写对了但 `main()` 没接上，一样等于没修。
   用 AST 扫真源码，并拿三种变异（删调用 / 改 False / 加回死 elif）逐条验判据会红。

本文件不建 QApplication，不碰真实 `dist/`。
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))          # chudong_toolbox/
PKG_ROOT = os.path.dirname(BASE)                          # 供 _env_guard 导入 chudong_toolbox
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(BASE, "tools"))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox / Qt 导入
import gate_stamp  # noqa: E402

BUILD_PY = Path(BASE) / "tools" / "build.py"
_SPEC = importlib.util.spec_from_file_location("jin_build_gate_note", str(BUILD_PY))
build = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build)


def dead_elif_branches(tree: ast.Module) -> list[ast.If]:
    """真正的 `elif ... no_gate_check` 分支（看 AST，不搜字符串）。

    源码注释里也在讲这个历史缺陷、会出现同样的字样；拿字符串搜会误报，
    与 `test_build_retention.py` 里 rmtree 注释的坑同族。
    """
    return [child for n in ast.walk(tree) if isinstance(n, ast.If)
            for child in n.orelse
            if isinstance(child, ast.If) and "no_gate_check" in ast.dump(child.test)]


def audit_build_source(src: str) -> tuple[bool, str]:
    """接线锁：`main()` 里必须同时接了"有效戳"与"显式逃生"两条路。"""
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return False, f"源码不可解析：{exc}"
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "gate_note"]
    if len(calls) < 2:
        return False, f"gate_note 只有 {len(calls)} 处调用，逃生路径没接上"
    if not any(k.arg == "bypassed" and isinstance(k.value, ast.Constant)
               and k.value.value is True
               for c in calls for k in c.keywords):
        return False, "没有一处显式 gate_note(bypassed=True)"
    if dead_elif_branches(tree):
        return False, "又出现恒不可达的 elif args.no_gate_check"
    return True, "两条路径都接上，且无死分支"


class TestGateNote(unittest.TestCase):
    def setUp(self):
        self.src = BUILD_PY.read_text(encoding="utf-8")

    # ---- 纯函数三态 ----
    def test_bypassed_is_explicit_not_unknown(self):
        self.assertEqual(gate_stamp.gate_note(bypassed=True), "bypassed")
        self.assertNotIn("unknown", gate_stamp.gate_note(bypassed=True))

    def test_bypassed_wins_over_a_valid_stamp(self):
        """反证：把 ok 判断放前面，逃生就会被一张恰好存在的绿戳洗白。"""
        self.assertEqual(gate_stamp.gate_note(bypassed=True, ok=True, head="a" * 40),
                         "bypassed")

    def test_valid_stamp_records_head_short_sha(self):
        self.assertEqual(gate_stamp.gate_note(ok=True, head="a" * 40 + "rest"), "aaaaaaaa")

    def test_valid_stamp_without_head_falls_back_to_ok(self):
        self.assertEqual(gate_stamp.gate_note(ok=True), "ok")

    def test_refused_is_explicit(self):
        self.assertEqual(gate_stamp.gate_note(ok=False), "refused")

    # ---- 真跑 main()（不构建）----
    def _run_main(self, argv: list[str], *, check: tuple[bool, str] | None = None):
        buf = io.StringIO()
        patches = [mock.patch.object(sys, "argv", ["build.py", *argv]),
                   mock.patch.object(build, "PYINSTALLER",
                                     Path(tempfile.gettempdir()) / "__no_such_pyinstaller__.exe")]
        if check is not None:
            patches.append(mock.patch.object(gate_stamp, "check", return_value=check))
            patches.append(mock.patch.object(gate_stamp, "read_stamp",
                                             return_value={"head": "b" * 40}))
        for p in patches:
            p.start()
        try:
            with contextlib.redirect_stdout(buf):
                rc = build.main()
        finally:
            for p in reversed(patches):
                p.stop()
        return rc, build.GATE_NOTE, buf.getvalue()

    def test_escape_path_really_writes_bypassed(self):
        rc, note, out = self._run_main(["--no-gate-check"])
        self.assertEqual(rc, 1, "PyInstaller 被指成不存在的路径，预期在此处提前返回")
        self.assertEqual(note, "bypassed")
        self.assertIn("bypassed", out, "逃生必须在日志里可见，别只写在元信息里")

    def test_valid_stamp_path_writes_head_short_sha(self):
        rc, note, _out = self._run_main(["--check-gates"], check=(True, "ok"))
        self.assertEqual(rc, 0)
        self.assertEqual(note, "b" * 8)

    def test_invalid_stamp_is_refused_before_build(self):
        rc, _note, out = self._run_main([], check=(False, "戳失效"))
        self.assertEqual(rc, 2)
        self.assertIn("--no-gate-check", out)

    # ---- 接线锁 + 变异反证 ----
    def test_real_source_is_wired(self):
        ok, why = audit_build_source(self.src)
        self.assertTrue(ok, why)

    def test_audit_rejects_missing_escape_call(self):
        mutant = self.src.replace(
            "GATE_NOTE = gate_stamp.gate_note(bypassed=True)",
            'GATE_NOTE = "bypassed"')
        self.assertNotEqual(mutant, self.src, "变异没生效，判据会假绿")
        ok, _why = audit_build_source(mutant)
        self.assertFalse(ok)

    def test_audit_rejects_bypass_false(self):
        mutant = self.src.replace("gate_note(bypassed=True)", "gate_note(bypassed=False)")
        self.assertNotEqual(mutant, self.src)
        ok, _why = audit_build_source(mutant)
        self.assertFalse(ok)

    def test_audit_rejects_dead_elif(self):
        mutant = self.src.replace("    else:\n        # 显式逃生",
                                  "    elif args.no_gate_check:\n        # 显式逃生")
        self.assertNotEqual(mutant, self.src)
        self.assertEqual(ast.parse(mutant).__class__, ast.Module, "变异必须仍是合法源码")
        ok, _why = audit_build_source(mutant)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
