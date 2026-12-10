# -*- coding: utf-8 -*-
"""core/log.py 日志可见性 API 的单元判据（C1 的验收测试）。

背景：这份 API 来自另一 agent 的未提交工作（设置页日志查看的执行面），
为可观测性补验收测试并提交——**设计纪律照本工具全仓一致**：
读不到时返回空列表 + 原因（不抛异常）、统计如实报告丢了什么、
纯函数不碰文件系统、无 Qt。

钉的点：
* ``tail_lines``：空数据 / max_lines<=0 / 末尾换行不多吐空行 / 坏字节不整批炸；
* ``at_least``：级别门槛、认不出级别的行**保留**（多半是续行）；
* ``read_tail``：文件不存在返回空+原因（统计里 error 可见）、存在时四项统计齐全。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.core import log as core_log  # noqa: E402


class TestTailLines(unittest.TestCase):
    def test_empty_and_zero(self):
        self.assertEqual(core_log.tail_lines(b"", 5), [])
        self.assertEqual(core_log.tail_lines(b"a\nb\n", 0), [])

    def test_trailing_newline_is_not_an_extra_line(self):
        self.assertEqual(core_log.tail_lines(b"a\nb\n", 10), ["a", "b"])

    def test_no_trailing_newline_keeps_last_partial(self):
        self.assertEqual(core_log.tail_lines(b"a\nb", 10), ["a", "b"])

    def test_max_lines_takes_tail(self):
        self.assertEqual(core_log.tail_lines(b"1\n2\n3\n4\n", 2), ["3", "4"])

    def test_bad_bytes_do_not_kill_the_batch(self):
        lines = core_log.tail_lines(b"ok\xff\xfe\nline2\n", 10)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[-1], "line2")


class TestAtLeast(unittest.TestCase):
    _LINES = ["10:00 [INFO] 普通信息", "10:01 [WARNING] 警告",
              "10:02 [ERROR] 错误", "这是一条续行"]

    def test_info_keeps_everything(self):
        self.assertEqual(len(core_log.at_least(self._LINES, "INFO")), 4)

    def test_warning_drops_info(self):
        out = core_log.at_least(self._LINES, "WARNING")
        self.assertEqual(len(out), 3)
        self.assertNotIn("普通信息", "\n".join(out))

    def test_unknown_lines_are_kept(self):
        """认不出级别的行**保留**——多半是续行，丢了就是信息丢失。"""
        out = core_log.at_least(self._LINES, "ERROR")
        self.assertIn("这是一条续行", out)
        self.assertEqual(len(out), 2)

    def test_unknown_level_treated_as_debug(self):
        self.assertEqual(len(core_log.at_least(self._LINES, "SOMETHING")), 4)


class TestReadTail(unittest.TestCase):
    def test_missing_file_returns_empty_with_reason(self):
        """文件不存在时**不抛**：返回空 + 原因（由界面如实显示）。"""
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            fake = core_log.Path(td) / "no-such.log"
            with mock.patch.object(core_log, "_LOG_FILE", fake):
                lines, stats = core_log.read_tail()
        self.assertEqual(lines, [])
        self.assertFalse(stats["exists"])
        self.assertIn("还不存在", stats["error"])

    def test_stats_report_what_was_read(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            fake = core_log.Path(td) / "t.log"
            fake.write_bytes(b"[INFO] a\n[ERROR] b\n")
            with mock.patch.object(core_log, "_LOG_FILE", fake):
                lines, stats = core_log.read_tail(level="ERROR")
        self.assertTrue(stats["exists"])
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["shown"], 1)
        self.assertEqual(stats["dropped_by_level"], 1)
        self.assertEqual(stats["error"], "")
        self.assertEqual(lines, ["[ERROR] b"])


if __name__ == "__main__":
    unittest.main()
