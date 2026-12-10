# -*- coding: utf-8 -*-
"""判据普查工具的自证（ISS-218）：分类必须完整、变异必须被抓到。"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
TOOL = Path(BASE) / "tools" / "audit_gates.py"

spec = importlib.util.spec_from_file_location("audit_gates_tool", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class TestCoverage(unittest.TestCase):
    def setUp(self):
        self.r = tool.audit()

    def test_every_verify_script_is_classified(self):
        self.assertEqual(self.r["untracked"], [],
                         "有 verify 脚本没被 run_all 任何分组认领")
        self.assertEqual(self.r["total"], len(list(tool.TESTS.glob("verify_*.py"))))

    def test_manual_only_recognized(self):
        self.assertEqual(self.r["manual_only"], ["verify_effect_sample.py"])

    def test_counts_are_bounded(self):
        self.assertGreater(self.r["total"], 30)
        self.assertGreater(self.r["tracked_with_mutation"], 0)
        self.assertLessEqual(self.r["tracked_with_mutation"], self.r["tracked"])


class TestMutation(unittest.TestCase):
    def test_new_script_without_classification_is_detected(self):
        """变异反证：把 SAFE_VERIFIES 清空，runner 分组解析必须抓不到脚本。"""
        src = tool.RUNNER.read_text(encoding="utf-8")
        mutant = src.replace("SAFE_VERIFIES = [", "SAFE_VERIFIES = []  # [", 1)
        self.assertNotEqual(mutant, src)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "run_all.py"
            p.write_text(mutant, encoding="utf-8")
            with mock.patch.object(tool, "RUNNER", p):
                groups = tool._runner_groups()
        self.assertFalse(any("verify_log.py" in v for v in groups.values()),
                         "分类锁对『新脚本忘记登记』没有牙")


if __name__ == "__main__":
    unittest.main(verbosity=2)
