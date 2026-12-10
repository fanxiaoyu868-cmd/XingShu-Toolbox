# -*- coding: utf-8 -*-
"""journal 真崩溃一致性：子进程写半途被杀，残留必须留得下、看得见、可重放。

此前只在同进程里「不调 commit」模拟中断（ISS-205 的判据）；这里用独立子进程
+ ``os._exit`` 跳过所有 atexit/析构，验证**跨进程**落盘确实生效。
全程只写临时目录，不碰注册表、服务或任何系统设置。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core.framework import write_txn as wt  # noqa: E402

_CHILD = r'''
import os
import sys
from chudong_toolbox.core.framework.write_txn import WriteTxn

t = WriteTxn("crashtest", "apply", audit=lambda *a: True,
             journal_dir=sys.argv[1], txn_id="crash01")
t.backup("step-a", "before")   # 键必须与 write 的 target（省略时=name）一致
t.write("step-a", lambda: True, restore=lambda: True,
        restore_spec={"kind": "noop", "v": 1})
if sys.argv[2] == "commit":
    t.commit()
    sys.exit(0)
os._exit(9)          # 跳过 atexit / 析构，模拟硬崩溃
'''


class TestCrashConsistency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _child(self, mode: str):
        return subprocess.run(
            [sys.executable, "-c", _CHILD, str(self.root), mode],
            cwd=PKG_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)

    def files(self):
        return sorted(p.name for p in self.root.glob("txn_*.json"))

    def test_crash_leaves_one_recoverable_journal(self):
        r = self._child("kill")
        self.assertEqual(r.returncode, 9, r.stderr)
        self.assertEqual(self.files(), ["txn_crash01.json"])
        entries = wt.pending_journals(self.root)
        self.assertEqual(len(entries), 1)
        steps = entries[0]["steps"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["restore_spec"], {"kind": "noop", "v": 1})

    def test_crash_residue_can_be_replayed_and_cleared(self):
        self.assertEqual(self._child("kill").returncode, 9)
        seen: list[dict] = []
        res = wt.replay_pending(self.root, lambda spec: seen.append(spec) or True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(seen, [{"kind": "noop", "v": 1}])
        self.assertEqual(res["restored"], ["step-a"])
        self.assertEqual(self.files(), [], "恢复成功后必须清掉证据")

    def test_failed_restore_keeps_the_journal(self):
        self.assertEqual(self._child("kill").returncode, 9)
        res = wt.replay_pending(self.root, lambda spec: False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["failed"], ["step-a"])
        self.assertEqual(self.files(), ["txn_crash01.json"])

    def test_clean_commit_leaves_no_residue(self):
        r = self._child("commit")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.files(), [], "正常收口的事务不该留假残留")
        self.assertEqual(wt.pending_journals(self.root), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
