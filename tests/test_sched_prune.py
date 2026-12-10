# -*- coding: utf-8 -*-
"""改动前快照的回收（`engine.prune_dead`，ISS-091）与它的启动接线。

问题的形状：`forget()` 只有一个调用点（恢复成功之后）。进程自己退出时它带的亲和性
随进程消失，那份快照从此**无从恢复也不必恢复**，却一直留在 `sched_state.json` 里 ——
用一次记一条，只增不减。除了清单变长，它还在**抬高 pid 撞上陌生实例的概率**
（pid 空间有限），而那正是 ISS-090 刚修掉的那类事故的前置条件。

要钉的形状有三类：
① **只在能可信地列出进程时才删**：枚举抛错、或枚举结果少到不可信 ⇒ 一条都不许动。
   「读不到进程表」不等于「这些进程都不在了」（ISS-059 的三态口径）；
② **写盘失败不许假装已清理**：失败时的 msg 必须说清「原样保留」；
③ **启动接线要真的在**：`bootstrap.startup` 必须调用回收，且能被配置关掉 ——
   用 AST 钉，因为「函数存在但从没被调用」是这类一次性动作最常见的死法（ISS-050）。
"""
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import engine as se  # noqa: E402

LIVE_PID = 4321
DEAD_PID = 9999


def many_procs(extra_dead=()):
    """一份**可信**的进程表：条数远超门槛，且包含 LIVE_PID。"""
    procs = [{"pid": LIVE_PID, "name": "game.exe"}]
    procs += [{"pid": 1000 + i, "name": "p%d.exe" % i} for i in range(199)]
    procs += [{"pid": d, "name": "dead%d.exe" % d} for d in extra_dead]
    return procs


class PruneCase(unittest.TestCase):
    def setUp(self):
        self.state = {
            str(LIVE_PID): {"ts": 1, "name": "game.exe", "start": 11, "affinity": 255},
            str(DEAD_PID): {"ts": 2, "name": "gone.exe", "start": 22, "affinity": 15},
        }
        self.saved = []

    def save(self, data):
        self.saved.append({k: dict(v) for k, v in data.items()})
        self.state = {k: dict(v) for k, v in data.items()}
        return True

    def call(self, procs=None, savable=True, load=None):
        import contextlib

        def _save(data):
            if not savable:
                return False
            return self.save(data)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                se, "_load_state", side_effect=load or (lambda: dict(self.state))))
            stack.enter_context(mock.patch.object(se, "_save_state", side_effect=_save))
            if procs is not None:
                stack.enter_context(mock.patch.object(se, "list_processes",
                                                      side_effect=lambda **kw: procs))
            return se.prune_dead()


class TestPruneRules(PruneCase):
    def test_empty_state_is_noop_and_never_writes(self):
        r = self.call(procs=many_procs(), load=lambda: {})
        self.assertTrue(r["noop"], r)
        self.assertFalse(r["ok"])
        self.assertEqual(self.saved, [], "没事可做也要写盘 = 白白重写用户文件")

    def test_drops_dead_keeps_live(self):
        r = self.call(procs=many_procs())
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual((r["pruned"], r["kept"]), (1, 1))
        self.assertEqual(sorted(self.state), [str(LIVE_PID)])
        self.assertIn("清理掉 1 条", r["msg"])

    def test_non_numeric_key_is_dropped(self):
        self.state["oops"] = {"ts": 3, "name": "x.exe"}
        r = self.call(procs=many_procs())
        self.assertTrue(r["ok"], r["msg"])
        self.assertNotIn("oops", self.state, "非数字键永远对不上任何进程，留着只会误导")

    def test_enumeration_error_deletes_nothing(self):
        def boom(**kw):
            raise OSError("CreateToolhelp32Snapshot failed")

        with mock.patch.object(se, "_load_state", side_effect=lambda: dict(self.state)), \
                mock.patch.object(se, "_save_state", side_effect=self.save), \
                mock.patch.object(se, "list_processes", side_effect=boom):
            r = se.prune_dead()
        self.assertFalse(r["ok"])
        self.assertFalse(r["noop"], "读不到是**失败**，不是「无需操作」")
        self.assertIn("读不到进程表", r["msg"])
        self.assertEqual(sorted(self.state), sorted([str(DEAD_PID), str(LIVE_PID)]))
        self.assertEqual(self.saved, [], "失败路径不许写盘")

    def test_suspiciously_small_enumeration_deletes_nothing(self):
        # 只有 3 条进程记录：正常 Windows 不可能这么少 ⇒ 这次枚举不可信。
        r = self.call(procs=[{"pid": LIVE_PID, "name": "game.exe"},
                             {"pid": 20, "name": "a.exe"}, {"pid": 24, "name": "b.exe"}])
        self.assertFalse(r["ok"])
        self.assertIn("少到不可信", r["msg"])
        self.assertIn("3", r["msg"], "要把这个数报出来，否则排查时只能猜")
        self.assertIn(str(DEAD_PID), self.state)
        self.assertEqual(self.saved, [])

    def test_save_failure_does_not_claim_success(self):
        r = self.call(procs=many_procs(), savable=False)
        self.assertFalse(r["ok"])
        self.assertIn("原样保留", r["msg"])
        self.assertIn(str(DEAD_PID), self.state)

    def test_idempotent_second_run_reports_noop(self):
        self.assertTrue(self.call(procs=many_procs())["ok"])
        r = self.call(procs=many_procs())
        self.assertTrue(r["noop"], r)
        self.assertIn(str(LIVE_PID), self.state)
        self.assertEqual(len(self.saved), 1, "第二次没得清却还在写盘")

    def test_all_still_alive_is_noop(self):
        r = self.call(procs=many_procs(extra_dead=(DEAD_PID,)))
        self.assertTrue(r["noop"], r)
        self.assertIn(str(DEAD_PID), self.state)
        self.assertEqual(self.saved, [])

    def test_threshold_is_a_named_constant(self):
        # 门槛必须写成有名字的常量并被测试引用，而不是散落在函数里的魔法数：
        # 调它的人应当一眼看到它管的是什么。
        self.assertGreater(se.MIN_PLAUSIBLE_PROCESS_COUNT, 2)
        self.assertFalse(self.call(
            procs=[{"pid": LIVE_PID, "name": "game.exe"}] * 1 +
                  [{"pid": 1000 + i, "name": "p%d.exe" % i}
                   for i in range(se.MIN_PLAUSIBLE_PROCESS_COUNT - 2)])["ok"])


class TestStartupWiring(unittest.TestCase):
    @staticmethod
    def _cfg(values):
        """模仿 `core.config.get(key, default)` 的取值形状。

        刻意写成"缺键就回落到调用方给的 default"，这样**默认开**这件事才是被测对象：
        用户没在 config.json 里写过这个键时，回收到底跑不跑，只有这种桩能量出来。
        """
        def cfg_get(key=None, default=None):
            if key is None:
                return dict(values)
            return values.get(key, default)
        return cfg_get

    def test_bootstrap_calls_the_prune_behind_a_config_gate(self):
        import ast

        path = os.path.join(BASE, "chudong_toolbox", "core", "framework",
                            "bootstrap.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        body = [n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "startup"][0]
        called = {getattr(n.func, "attr", "") for n in ast.walk(body) if isinstance(n, ast.Call)}
        self.assertIn("prune_sched_snapshots", called,
                      "回收函数写了但没人调用 = 这条泄漏原样留着")
        self.assertIn("sched_prune_on_boot", ast.dump(body),
                      "写盘动作必须能被配置关掉")

    def test_prune_switches_with_the_config(self):
        from chudong_toolbox.core.framework import bootstrap, lifecycle

        with mock.patch.object(lifecycle, "prune_sched_snapshots") as prune, \
                mock.patch.object(lifecycle, "start_power_lock"), \
                mock.patch.object(lifecycle, "start_persistent_tweaks"), \
                mock.patch.object(lifecycle, "start_scheduler_poller"), \
                mock.patch.object(lifecycle, "start_sched_rules"):
            bootstrap.startup(self._cfg({"sched_prune_on_boot": False}))
            self.assertEqual(prune.call_count, 0, "用户明令关掉后还在写盘")
            bootstrap.startup(self._cfg({"sched_prune_on_boot": True}))
            self.assertEqual(prune.call_count, 1)
            bootstrap.startup(self._cfg({}))
            self.assertEqual(prune.call_count, 2,
                             "用户没写过这个键 ⇒ 默认必须开（关了就没人回收这条泄漏）")

    def test_lifecycle_hook_swallows_nothing_silently(self):
        from chudong_toolbox.core.framework import lifecycle

        for res, level in (({"ok": True, "msg": "清理掉 2 条", "noop": False}, "info"),
                           ({"ok": False, "msg": "读不到进程表", "noop": False}, "warning"),
                           ({"ok": False, "msg": "没有待清理", "noop": True}, None)):
            with self.subTest(level=level), \
                    mock.patch.object(se, "prune_dead", return_value=res), \
                    mock.patch.object(lifecycle, "logger") as lg:
                lifecycle.prune_sched_snapshots()
                if level == "info":
                    lg.info.assert_called()
                elif level == "warning":
                    lg.warning.assert_called()
                else:
                    self.assertFalse(lg.warning.called, "无需操作不该被报成问题")

    def test_lifecycle_hook_never_raises(self):
        from chudong_toolbox.core.framework import lifecycle

        with mock.patch.object(se, "prune_dead", side_effect=RuntimeError("boom")), \
                mock.patch.object(lifecycle, "logger") as lg:
            lifecycle.prune_sched_snapshots()   # 启动路径：不许把异常抛给 bootstrap
        lg.exception.assert_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
