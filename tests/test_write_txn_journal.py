# -*- coding: utf-8 -*-
"""落盘 journal 的判据（ISS-205）：进程被杀后残留必须留得下、看得见、可重放。

全 mock / 临时目录，**不写系统、不建 QApplication**。核心反证是
「新建实例模拟重启仍能恢复」—— 旧实现的 restore 闭包只在内存里，这条必红。
"""
from __future__ import annotations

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

from chudong_toolbox.core.framework import write_txn as wt  # noqa: E402


class JournalCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "txn"
        self.audit = mock.Mock(return_value=True)

    def txn(self, **kw):
        return wt.WriteTxn("test", "act", audit=self.audit,
                           journal_dir=self.root, txn_id="fixed", **kw)

    def files(self):
        return sorted(p.name for p in self.root.glob("txn_*.json")) \
            if self.root.is_dir() else []

    def write_step(self, t, name="a", *, spec=None, restore=None):
        t.backup(name, "before-value")
        return t.write(name, lambda: True, restore=restore or (lambda: True),
                       restore_spec=spec)

    def test_default_no_journal_dir_is_noop(self):
        """回归：不开启时与旧实现逐字同行为，不许在用户目录偷偷落盘。"""
        t = wt.WriteTxn("test", "act", audit=self.audit)
        t.backup("a", "v")
        self.assertTrue(t.write("a", lambda: True).ok)
        self.assertTrue(t.commit().ok)
        self.assertFalse(self.root.exists())

    def test_journal_records_written_step(self):
        t = self.txn()
        self.write_step(t, spec={"kind": "set", "value": "before-value"})
        self.assertEqual(self.files(), ["txn_fixed.json"])
        data = json.loads((self.root / "txn_fixed.json").read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["steps"][0]["name"], "a")
        self.assertIn("before-value", data["steps"][0]["before"])
        self.assertEqual(data["steps"][0]["restore_spec"],
                         {"kind": "set", "value": "before-value"})

    def test_commit_success_clears_journal(self):
        t = self.txn()
        self.write_step(t, spec={"kind": "set"})
        self.assertTrue(t.commit().ok)
        self.assertEqual(self.files(), [], "全成功事务不该留一份假残留")

    def test_crash_before_commit_leaves_journal(self):
        """模拟进程在 commit 前被杀：不调 commit，直接换实例枚举。"""
        t = self.txn()
        self.write_step(t, spec={"kind": "set"})
        del t
        pending = wt.pending_journals(self.root)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["steps"][0]["name"], "a")

    def test_new_instance_replays_after_restart(self):
        """核心反证：旧实现 restore 闭包只在内存 ⇒ 新建实例后什么都恢复不了。"""
        t = self.txn()
        self.write_step(t, "a", spec={"kind": "set", "v": 1})
        self.write_step(t, "b", spec={"kind": "set", "v": 2})
        del t

        seen: list[dict] = []
        result = wt.replay_pending(self.root, lambda spec: seen.append(spec) or True)
        self.assertTrue(result["ok"], result)
        self.assertEqual([s["v"] for s in seen], [2, 1], "必须逆序回滚")
        self.assertEqual(result["cleared"], ["txn_fixed.json"])
        self.assertEqual(self.files(), [])

    def test_restore_failure_keeps_journal(self):
        t = self.txn()
        self.write_step(t, spec={"kind": "set"})
        del t
        r = wt.replay_pending(self.root, lambda spec: False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["failed"], ["a"])
        self.assertEqual(self.files(), ["txn_fixed.json"], "没恢复成功不许删证据")

    def test_closure_only_step_is_unrecoverable(self):
        """只给内存闭包、没给 restore_spec ⇒ 如实上报，不假称已恢复。"""
        t = self.txn()
        self.write_step(t)          # restore_spec=None
        del t
        r = wt.replay_pending(self.root, lambda spec: True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["unrecoverable"], ["a"])
        self.assertEqual(r["restored"], [])
        self.assertEqual(self.files(), ["txn_fixed.json"])

    def test_rollback_failure_keeps_journal(self):
        t = self.txn()
        t.backup("a", "v")
        t.write("a", lambda: True, restore=lambda: False,
                restore_spec={"kind": "set"})
        t.reject("b", "合成失败，触发回滚")
        r = t.commit()
        self.assertFalse(r.ok)
        self.assertIn("a", r.rollback_failed)
        self.assertEqual(self.files(), ["txn_fixed.json"],
                         "回滚没成功 ⇒ 冷启动必须看得见残留")

    def test_persist_lock_has_teeth(self):
        """变异反证：把落盘换成空操作，枚举必须为空（否则上面几条是空转）。"""
        with mock.patch.object(wt.WriteTxn, "_persist_journal", lambda self: None):
            t = self.txn()
            self.write_step(t, spec={"kind": "set"})
        self.assertEqual(self.files(), [])
        self.assertEqual(wt.pending_journals(self.root), [])

    def test_corrupt_journal_is_not_silently_dropped(self):
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "txn_bad.json").write_text("{ 不是 json", encoding="utf-8")
        self.assertEqual(wt.pending_journals(self.root), [],
                         "读不出的 journal 不能当成功恢复；本函数只枚举可解析的")
        self.assertTrue((self.root / "txn_bad.json").is_file(),
                        "坏文件必须留在盘上供人工排查")


if __name__ == "__main__":
    unittest.main(verbosity=2)
