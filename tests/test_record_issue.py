# -*- coding: utf-8 -*-
"""记账自动化判据（ISS-216）：在临时副本上验证，不碰真实台账。

核心是「状态列 6 种历史写法都要认对」——这是首版工具的真实失败点。
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
REPO = Path(BASE)
TOOL = REPO / "tools" / "record_issue.py"

spec = importlib.util.spec_from_file_location("record_issue_tool", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class TestRealLedger(unittest.TestCase):
    def test_check_agrees_with_real_ledger(self):
        issues = (REPO / "ISSUES.md").read_bytes()
        status = (REPO / "STATUS.md").read_bytes()
        ok, msg = tool.check(issues, status)
        self.assertTrue(ok, msg)

    def test_state_writes_all_recognized(self):
        sample = "\r\n".join([
            "| **ISS-1** | P2 | a | b | **fixed** | x |",
            "| **ISS-2** | P2 | a | b | fixed（源码已合入） | x |",
            "| **ISS-3** | P2 | a | b | fixed | x |",
            "| **ISS-4** | P2 | a | b | **fixed**（代码已含） | x |",
            "| **ISS-5** | P2 | a | b | **fixed（本轮）** | x |",
            "| **ISS-6** | P2 | a | b | **wontfix** | x |",
            "| **ISS-7** | P2 | a | b | open | x |",
        ]).encode("utf-8")
        c = tool.counts(sample)
        self.assertEqual((c["total"], c["fixed"], c["wontfix"], c["open"]),
                         (7, 5, 1, 1), c)


class TestTempCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        shutil.copy(REPO / "ISSUES.md", root / "ISSUES.md")
        shutil.copy(REPO / "STATUS.md", root / "STATUS.md")
        self.root = root
        # 编号从当前台账现算：记账后真实台账已是 ISS-216，不能再写死旧值。
        self.last_id = max(int(x) for x in tool.ROW_RE.findall(
            (self.root / "ISSUES.md").read_bytes()))
        self.next_id = self.last_id + 1
        self.new_row = f"| **ISS-{self.next_id}** | P2 | x | y | **fixed** | z |"

    def test_apply_and_check_roundtrip(self):
        issues = (self.root / "ISSUES.md").read_bytes()
        status = (self.root / "STATUS.md").read_bytes()
        before = tool.counts(issues)
        row = self.new_row.replace("| x | y |", "| 记账自动化自身 | 工具+判据 |")
        new_i, new_s, c = tool.apply(row, issues, status)
        self.assertEqual(c["total"], before["total"] + 1)
        self.assertEqual(c["fixed"], before["fixed"] + 1)
        ok, msg = tool.check(new_i, new_s)
        self.assertTrue(ok, msg)
        self.assertIn(f"ISS-{self.next_id}".encode(), new_i)

    def test_eol_preserved(self):
        issues = (self.root / "ISSUES.md").read_bytes()
        self.assertIn(b"\r\n", issues)
        status = (self.root / "STATUS.md").read_bytes()
        new_i, new_s, _ = tool.apply(self.new_row, issues, status)
        self.assertEqual(new_i.count(b"\n"), issues.count(b"\n") + 1)
        self.assertEqual(new_i.count(b"\r\n"), new_i.count(b"\n"))

    def test_duplicate_and_gap_rejected(self):
        issues = (self.root / "ISSUES.md").read_bytes()
        status = (self.root / "STATUS.md").read_bytes()
        # 假编号用 f-string 拼，避免写出不存在的 ISS 字面量被台账引用门禁扫到。
        gap_id = self.last_id + 1000
        for row in (f"| **ISS-{self.last_id}** | P2 | dup | x | **fixed** | z |",
                    f"| **ISS-{gap_id}** | P2 | gap | x | **fixed** | z |"):
            with self.subTest(row=row):
                with self.assertRaises(SystemExit):
                    tool.apply(row, issues, status)

    def test_check_detects_tampered_count(self):
        status = (self.root / "STATUS.md").read_bytes()
        m = tool.STATUS_RE.search(status)
        self.assertIsNotNone(m)
        bad = status.replace(b"fixed " + m.group(5) + b" /",
                             b"fixed 99999 /", 1)
        self.assertNotEqual(bad, status)
        ok, msg = tool.check((self.root / "ISSUES.md").read_bytes(), bad)
        self.assertFalse(ok)
        self.assertIn("不一致", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
