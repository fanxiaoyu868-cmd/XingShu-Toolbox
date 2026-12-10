# -*- coding: utf-8 -*-
"""C2 生产接线的判据（ISS-207）：journal 不再只是「源码里有机制」。

纯函数 / 临时目录 / AST 静态锁，**不建 QApplication、不写系统**。
核心是接线锁：C1 的 `journal_dir` 默认关闭，产品一行没传 ⇒ 机制等于不存在。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core.framework import journal  # noqa: E402
from chudong_toolbox.core import paths  # noqa: E402

FRAMEWORK = Path(BASE) / "core" / "framework"


class TestProductionPath(unittest.TestCase):
    def test_default_dir_is_absolute_and_under_app_data(self):
        p = journal.default_journal_dir()
        self.assertTrue(p.is_absolute())
        self.assertTrue(str(p).startswith(str(paths.app_data_dir())),
                        "journal 落点必须在用户数据目录，绝不能落 CWD")

    def test_summary_counts_a_real_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "txn_a.json").write_text(json.dumps({
                "version": 1, "txn_id": "a", "steps": [
                    {"name": "s1", "restore_spec": {"kind": "noop"}},
                    {"name": "s2", "restore_spec": None},
                ]}), encoding="utf-8")
            with mock.patch.object(journal, "default_journal_dir", return_value=root):
                s = journal.pending_summary()
        self.assertEqual(s["transactions"], 1)
        self.assertEqual(s["steps"], 2)
        self.assertEqual(s["recoverable"], 1)
        self.assertEqual(s["unrecoverable"], 1)
        self.assertEqual(s["ids"], ["a"])

    def test_empty_dir_reports_zero_not_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(journal, "default_journal_dir",
                                   return_value=Path(tmp)):
                s = journal.pending_summary()
                w = journal.warn_on_startup()   # 只读启动钩子，不许抛
        self.assertEqual(s["transactions"], 0)
        self.assertEqual(w["transactions"], 0)

    def test_recover_pending_replays_in_reverse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "txn_b.json").write_text(json.dumps({
                "version": 1, "txn_id": "b", "steps": [
                    {"name": "s1", "restore_spec": {"v": 1}},
                    {"name": "s2", "restore_spec": {"v": 2}},
                ]}), encoding="utf-8")
            seen = []
            with mock.patch.object(journal, "default_journal_dir", return_value=root):
                r = journal.recover_pending(lambda spec: seen.append(spec["v"]) or True)
            self.assertTrue(r["ok"], r)
            self.assertEqual(seen, [2, 1], "必须逆序回滚")
            self.assertEqual(r["cleared"], ["txn_b.json"])

    def test_unrecoverable_step_is_not_claimed_as_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "txn_c.json").write_text(json.dumps({
                "version": 1, "txn_id": "c",
                "steps": [{"name": "closure-only", "restore_spec": None}]}),
                encoding="utf-8")
            with mock.patch.object(journal, "default_journal_dir", return_value=root):
                r = journal.recover_pending(lambda spec: True)
            self.assertFalse(r["ok"])
            self.assertEqual(r["unrecoverable"], ["closure-only"])
            self.assertTrue((root / "txn_c.json").is_file(),
                            "没恢复成功不许删证据")


def _calls(src: str, name: str) -> int:
    return sum(1 for n in ast.walk(ast.parse(src))
               if isinstance(n, ast.Call) and getattr(n.func, "id", "") == name)


class TestWiring(unittest.TestCase):
    def setUp(self):
        self.op = (FRAMEWORK / "operation.py").read_text(encoding="utf-8")
        self.boot = (FRAMEWORK / "bootstrap.py").read_text(encoding="utf-8")
        self.cli = (FRAMEWORK / "cli.py").read_text(encoding="utf-8")

    def test_f6_passes_journal_dir(self):
        self.assertGreaterEqual(_calls(self.op, "default_journal_dir"), 1,
                                "F6 管线没注入 journal 落点 ⇒ 产品里机制仍关闭")
        tree = ast.parse(self.op)
        has_kw = any(isinstance(n, ast.Call)
                     and getattr(n.func, "id", "") == "WriteTxn"
                     and any(k.arg == "journal_dir" for k in n.keywords)
                     for n in ast.walk(tree))
        self.assertTrue(has_kw)

    def test_startup_warns_readonly(self):
        self.assertGreaterEqual(_calls(self.boot, "warn_on_startup"), 1)
        self.assertNotIn("recover_pending(", self.boot,
                         "启动路径不许擅自自动重放（会改系统）")

    def test_cli_command_is_registered_and_documented(self):
        self.assertIn('("--journal-status", _cmd_journal_status)', self.cli)
        self.assertIn("--journal-status [--json]", self.cli)
        self.assertIn('def _cmd_journal_status', self.cli)

    def test_wiring_lock_has_teeth(self):
        """变异反证：把 journal_dir 参数删掉，接线锁必须转红。"""
        mutant = self.op.replace(
            "    txn = WriteTxn(op.category or op.module, op.id, audit=audit,\n"
            "                   journal_dir=default_journal_dir())",
            "    txn = WriteTxn(op.category or op.module, op.id, audit=audit)")
        self.assertNotEqual(mutant, self.op, "变异没生效，下面会假绿")
        tree = ast.parse(mutant)
        has_kw = any(isinstance(n, ast.Call)
                     and getattr(n.func, "id", "") == "WriteTxn"
                     and any(k.arg == "journal_dir" for k in n.keywords)
                     for n in ast.walk(tree))
        self.assertFalse(has_kw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
