# -*- coding: utf-8 -*-
"""`--audit-tail` 命令的单元判据（四期 P3：审计可见性 CLI 化，只读）。

钉的是命令的解析与渲染边界：
* N 的解析：默认 20、合法值、非法值如实拒绝、上限夹取 1000
  （``--audit-tail=abc`` 不能静默退成默认值——拼错就该报错）；
* 引擎调用形状：``list_changes(limit=N)`` 的 N 必须是解析后的那个；
* 渲染与设置页同源（``audit.format_line`` 被调用），JSON 时给原始条目。

打桩纪律：audit 引擎用 mock（不碰真实审计文件），命令函数返回码层面验证。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.core.framework import cli  # noqa: E402

_ITEMS = [{"ts": "2026-10-08 18:00:01", "ok": True, "category": "power",
           "action": "apply", "detail": "已应用"},
          {"ts": "2026-10-08 17:59:00", "ok": False, "category": "network",
           "action": "write", "detail": "被拒"}]


def _engine(items=None, formatted=None):
    mod = mock.Mock()
    mod.list_changes.return_value = items if items is not None else list(_ITEMS)
    mod.format_line.side_effect = (
        formatted if formatted is not None
        else lambda it: f"{it['ts']} ✓ {it['category']}/{it['action']}")
    return mod


class TestCommandRegistered(unittest.TestCase):
    def test_command_in_dispatch_and_help(self):
        self.assertIn("--audit-tail", cli.CLI_COMMANDS)
        self.assertIn("--audit-tail", cli._HELP,
                      "命令必须在帮助里——分层后 _HELP 与分派表是同一层真相")


class TestNumberParsing(unittest.TestCase):
    def _run(self, args):
        mod = _engine()
        with mock.patch.object(cli.hooks, "provider", return_value=mod):
            code = cli._cmd_audit_tail(args)
        return code, mod

    def test_default_is_20(self):
        code, mod = self._run(["--audit-tail"])
        self.assertEqual(code, 0)
        mod.list_changes.assert_called_once_with(limit=20)

    def test_explicit_number(self):
        code, mod = self._run(["--audit-tail", "7"])
        mod.list_changes.assert_called_once_with(limit=7)

    def test_equals_form(self):
        code, mod = self._run(["--audit-tail=42"])
        mod.list_changes.assert_called_once_with(limit=42)

    def test_invalid_number_refused(self):
        code, mod = self._run(["--audit-tail", "abc"])
        self.assertEqual(code, 1, "拼错的数字必须报错，不能静默退成默认值")
        mod.list_changes.assert_not_called()

    def test_clamped_to_1000(self):
        code, mod = self._run(["--audit-tail", "99999"])
        mod.list_changes.assert_called_once_with(limit=1000)


class TestRendering(unittest.TestCase):
    def test_human_lines_use_shared_format_line(self):
        """渲染与设置页同源——format_line 必须被调用（换了渲染就是两处真相）。"""
        mod = _engine()
        captured: list[str] = []
        with mock.patch.object(cli.hooks, "provider", return_value=mod), \
                mock.patch.object(cli, "_emit_human", side_effect=captured.extend):
            code = cli._cmd_audit_tail(["--audit-tail"])
        self.assertEqual(code, 0)
        self.assertEqual(mod.format_line.call_count, 2)
        self.assertTrue(any("2026-10-08 18:00:01" in ln for ln in captured))

    def test_empty_history_is_stated(self):
        mod = _engine(items=[])
        captured: list[str] = []
        with mock.patch.object(cli.hooks, "provider", return_value=mod), \
                mock.patch.object(cli, "_emit_human", side_effect=captured.extend):
            cli._cmd_audit_tail(["--audit-tail"])
        self.assertIn("（暂无记录）", captured)


if __name__ == "__main__":
    unittest.main()
