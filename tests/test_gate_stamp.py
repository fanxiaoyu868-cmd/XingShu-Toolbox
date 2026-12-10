# -*- coding: utf-8 -*-
"""门禁戳（`tools/gate_stamp.py`）的判据 —— ISS-198。

为什么要单独测：这道闸的价值全在**拒绝**上。它若恒返回 True，就等于没装；
若恒返回 False，构建会被永久挡住，下一个人只会把 `--no-gate-check` 当成常规开关。
所以四条拒绝路径（没戳 / HEAD 不符 / 工作树不符 / 没跑 verify）与一条通过路径
必须逐条钉住，并且**每条都断言理由文字指向正确的成因** —— 只断言 `ok is False`
的话，四条路径互换了也发现不了。

本文件**不建 QApplication**（同 `test_simple_mode.py` 的理由：别给门禁添假红源）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(BASE, "tools"))

import gate_stamp  # noqa: E402


class TestStampLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_no_stamp_is_refused(self):
        ok, why = gate_stamp.check(self.repo, head="a" * 40, worktree="b" * 64)
        self.assertFalse(ok)
        self.assertIn("没有门禁戳", why)

    def test_fresh_stamp_passes(self):
        # 临时目录不是 git 仓库 ⇒ head/worktree 都取到空串，正好用来做"完全一致"的基线
        gate_stamp.write_stamp(self.repo, mode="quick", tests=1812, verify="PASS")
        ok, why = gate_stamp.check(self.repo, head="", worktree=gate_stamp.worktree_digest(self.repo))
        self.assertTrue(ok, why)
        self.assertIn("1812", why)

    def test_head_mismatch_is_refused(self):
        gate_stamp.write_stamp(self.repo, mode="quick", tests=1, verify="PASS")
        ok, why = gate_stamp.check(self.repo, head="f" * 40,
                                   worktree=gate_stamp.worktree_digest(self.repo))
        self.assertFalse(ok)
        self.assertIn("当前 HEAD", why)

    def test_worktree_mismatch_is_refused(self):
        gate_stamp.write_stamp(self.repo, mode="quick", tests=1, verify="PASS")
        ok, why = gate_stamp.check(self.repo, head="", worktree="0" * 64)
        self.assertFalse(ok)
        self.assertIn("工作树变过", why)

    def test_stamp_without_verify_is_refused(self):
        # 默认模式（只跑单测、没跑 verify 组）不许当成交付前的证据
        gate_stamp.write_stamp(self.repo, mode="unit", tests=1, verify="")
        ok, why = gate_stamp.check(self.repo, head="", worktree=gate_stamp.worktree_digest(self.repo))
        self.assertFalse(ok)
        self.assertIn("verify", why)

    def test_red_run_clears_previous_green(self):
        """跑红必须删戳 —— 留着上一次的绿是最危险的假证据。"""
        gate_stamp.write_stamp(self.repo, mode="quick", tests=1, verify="PASS")
        self.assertIsNotNone(gate_stamp.read_stamp(self.repo))
        gate_stamp.clear_stamp(self.repo)
        self.assertIsNone(gate_stamp.read_stamp(self.repo))
        ok, _why = gate_stamp.check(self.repo, head="", worktree="")
        self.assertFalse(ok)

    def test_write_is_atomic_and_leaves_no_temp(self):
        gate_stamp.write_stamp(self.repo, mode="quick", tests=7, verify="PASS")
        names = sorted(p.name for p in self.repo.iterdir())
        self.assertEqual(names, [gate_stamp.STAMP_NAME], names)
        info = json.loads((self.repo / gate_stamp.STAMP_NAME).read_text(encoding="utf-8"))
        self.assertEqual(info["tests"], 7)
        self.assertEqual(info["verify"], "PASS")

    def test_corrupt_stamp_is_treated_as_missing(self):
        (self.repo / gate_stamp.STAMP_NAME).write_text("{ 不是 json", encoding="utf-8")
        ok, why = gate_stamp.check(self.repo, head="", worktree="")
        self.assertFalse(ok)
        self.assertIn("没有门禁戳", why)


class TestContentDigestRealGit(unittest.TestCase):
    """真实 git 仓反证：porcelain 文本不变、内容变了 ⇒ 戳必须失效。

    上面那些用例都把 head/worktree 当字符串注入，测不到指纹函数本身；
    这里造一个真仓库，专门打 2026-11-04 那个「测完又改代码」的漏网形状。
    """
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)

        def git(*args):
            return subprocess.run(
                ["git", *args], cwd=str(self.repo), capture_output=True,
                text=True, encoding="utf-8", errors="replace", check=True)

        git("init", "-q")
        git("config", "user.email", "gate@local")
        git("config", "user.name", "gate")
        # 忽略戳文件本身，否则它自己会让 porcelain 变化，反证就打偏了
        (self.repo / ".gitignore").write_text(".gate-stamp.json\n", encoding="utf-8")
        (self.repo / "tracked.txt").write_text("v1", encoding="utf-8")
        git("add", ".gitignore", "tracked.txt")
        git("commit", "-q", "-m", "init")

    def _status(self):
        return gate_stamp._porcelain(self.repo).rstrip("\r\n")

    def test_content_change_with_same_status_text_invalidates_stamp(self):
        (self.repo / "tracked.txt").write_text("v2", encoding="utf-8")
        gate_stamp.write_stamp(self.repo, mode="quick", tests=7, verify="PASS")
        status1 = self._status()
        (self.repo / "tracked.txt").write_text("v3", encoding="utf-8")
        status2 = self._status()
        self.assertEqual(status1, status2,
                         "状态行若也变了，这条只测到旧逻辑，没打到漏网形状")
        ok, why = gate_stamp.check(self.repo, head=gate_stamp.git_head(self.repo))
        self.assertFalse(ok, "只改已跟踪文件的内容，戳也必须失效")
        self.assertIn("工作树变过", why)

    def test_digest_changes_when_only_content_changes(self):
        (self.repo / "tracked.txt").write_text("v2", encoding="utf-8")
        d1 = gate_stamp.worktree_digest(self.repo)
        (self.repo / "tracked.txt").write_text("v3", encoding="utf-8")
        self.assertNotEqual(gate_stamp.worktree_digest(self.repo), d1)

    def test_untracked_dir_content_change_changes_digest(self):
        d = self.repo / "newdir"
        d.mkdir()
        (d / "x.bin").write_bytes(b"a")
        d1 = gate_stamp.worktree_digest(self.repo)
        (d / "x.bin").write_bytes(b"b")
        self.assertNotEqual(gate_stamp.worktree_digest(self.repo), d1)

    def test_clean_tree_digest_is_stable(self):
        self.assertEqual(gate_stamp.worktree_digest(self.repo),
                         gate_stamp.worktree_digest(self.repo))


if __name__ == "__main__":
    unittest.main()
