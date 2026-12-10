# -*- coding: utf-8 -*-
"""首次启动风险声明的规则判据（无 Qt；GUI 真窗口属用户已接受的盲区）。"""
from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.dirname(BASE))
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.dashboard.usecases import risk_notice as rn  # noqa: E402


class TestRiskNotice(unittest.TestCase):
    def test_no_qt_import(self):
        """规则层源码不得静态导入 Qt——用 AST 扫自身，不看全局 sys.modules。

        全局 sys.modules 在 run_all 里已被其它测试导入 PySide6，拿它断言会假红；
        verify_tests_isolated 的独立子进程才是"干净进程"，但那条不跑本断言语义。
        """
        import ast
        from pathlib import Path

        src = Path(rn.__file__).read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.assertNotIn("PySide6", a.name,
                                     f"规则层静态导入了 Qt：{a.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn("PySide6", node.module,
                                 f"规则层静态导入了 Qt：{node.module}")

    def test_unacknowledged_by_default(self):
        self.assertFalse(rn.is_acknowledged({}))
        self.assertFalse(rn.is_acknowledged({"other": 1}))

    def test_ack_shapes(self):
        for v in (True, 1, "1", "true", "True"):
            with self.subTest(v=v):
                self.assertTrue(rn.is_acknowledged({rn.ACK_KEY: v}))
        for v in (False, 0, "", "0", "false", None):
            with self.subTest(v=v):
                self.assertFalse(rn.is_acknowledged({rn.ACK_KEY: v}))

    def test_broken_config_is_fail_closed(self):
        class Broken(dict):
            def get(self, *a, **kw):
                raise RuntimeError("broken")
        self.assertFalse(rn.is_acknowledged(Broken()))

    def test_ack_update_is_idempotent(self):
        upd = rn.ack_update()
        self.assertEqual(upd, {rn.ACK_KEY: True})
        self.assertTrue(rn.is_acknowledged(upd))

    def test_copy_mentions_key_risks(self):
        text = rn.CARD_BODY + rn.DIALOG_BODY
        for kw in ("注册表", "电源", "服务", "网络", "备份", "风险"):
            self.assertIn(kw, text, f"声明缺关键风险词：{kw}")

    def test_copy_never_claims_full_rollback(self):
        """不得承诺"保证恢复"——本项目如实标注恢复有边界。"""
        for text in (rn.CARD_BODY, rn.DIALOG_BODY):
            self.assertNotIn("保证恢复", text)
            self.assertNotIn("一定恢复", text)


if __name__ == "__main__":
    unittest.main()
