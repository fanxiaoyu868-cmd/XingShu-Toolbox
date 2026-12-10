# -*- coding: utf-8 -*-
"""调度页「本工具改过的进程」这张卡片的显示回归（离屏，零真实进程改动）。

为什么值得单独钉：`engine.tracked()` 的注释一直写着「可能已退出，**由面板自行核对**」，
而 `_render_tracked()` 从来没核对过 —— 死进程与活进程在列表里长得一模一样。
这是显示层的假状态（ISS-059 那一族：把「我不知道」画成「它没事」），
也正是 ISS-091 那条泄漏的可见后果：清单只增不减，用户看到的"在改"越来越多。

四态必须各能画出来（本文件用四个用例把它们**分别**打出来，而不是只测其中一态）：
在运行 / 已退出 / PID 现在属于别人 / 未核对（还没读到进程表）。
「未核对」这一态是关键：没有更新的进程表时，把它偷偷算成「已退出」就是又一次
把「读不到」演成「没有」。
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402


def _sync_run_task(target, on_ok, *args, on_err=None, **kwargs):
    try:
        res = target(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 模拟 TaskWorker 的失败通道
        if on_err is not None:
            on_err(f"{type(exc).__name__}: {exc}")
        return None
    on_ok(res)
    return None


def make_threads(count: int) -> list[dict]:
    return [{"cpu_set_id": 256 + i, "group": 0, "logical": i, "core": i,
             "efficiency": 0, "physical_index": i, "thread_index": 0,
             "is_hyperthread": False} for i in range(count)]


TOPO = {"name": "Fake AMD", "vendor": "AuthenticAMD", "physical": 8, "logical": 8,
        "threads": make_threads(8), "ccds": [[0, 1, 2, 3, 4, 5, 6, 7]], "error": ""}


def snap(pid, name):
    return {"pid": pid, "name": name, "ts": 1, "affinity": 255, "start": None}


class TrackedCardCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        # 没有 QApplication 就构造 QWidget 是**硬崩**（进程直接没了，连不上报错信息）。
        cls.app = QApplication.instance() or QApplication([])

    def _build(self, procs, tracked):
        from chudong_toolbox.modules.sched import panel as sp

        self.sp = sp
        for p in (mock.patch.object(sp, "run_task", side_effect=_sync_run_task),
                  mock.patch.object(sp, "confirm", return_value=False),
                  mock.patch.object(sched_engine, "topology", return_value=TOPO),
                  mock.patch.object(sched_engine, "list_processes", return_value=procs),
                  mock.patch.object(sched_engine, "tracked", return_value=tracked)):
            p.start()
            self.addCleanup(p.stop)
        return sp.SchedPanel()

    def rows(self):
        w = self.panel._tracked_list
        return [w.item(i).text() for i in range(w.count())]

    def test_live_matching_process_is_marked_running(self):
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [snap(4321, "game.exe")])
        got = self.rows()
        self.assertEqual(len(got), 1)
        self.assertIn("在运行", got[0])
        self.assertNotIn("已退出", got[0], "活进程被标成已退出 = 反向假状态")

    def test_exited_process_is_marked_exited(self):
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [snap(4321, "game.exe"), snap(9999, "gone.exe")])
        got = self.rows()
        self.assertEqual(len(got), 2, "列表不许静默丢条目")
        self.assertIn("已退出", got[1])
        self.assertIn("9999", got[1])

    def test_reused_pid_names_the_current_owner(self):
        """pid 还在、但现在是另一个进程 —— 这正是 ISS-090 会被拒的那一条。"""
        self.panel = self._build([{"pid": 4321, "name": "otherapp.exe"}],
                                 [snap(4321, "game.exe")])
        got = self.rows()[0]
        self.assertIn("otherapp.exe", got, "要告诉用户这个 PID 现在是谁")
        self.assertIn("拒绝", got, "并说清点恢复会发生什么")
        self.assertNotIn("在运行", got)

    def test_no_process_table_yet_is_not_claimed_as_exited(self):
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [snap(4321, "game.exe")])
        del self.panel._procs            # 假装还没采集到进程表
        self.panel._render_tracked([snap(4321, "game.exe")])
        got = self.rows()[0]
        self.assertIn("未核对", got)
        self.assertNotIn("已退出", got, "「没读到」不许演成「它没了」")

    def test_case_difference_in_name_is_not_treated_as_reuse(self):
        """名字大小写不同**不是** PID 易主。

        夹具刻意把**快照那侧**写成大写：如果实现只在进程表那侧 `lower()`、
        拿快照原名去比，这条就会把同一个进程误判成「PID 现在属于别人」。
        （第一版这里两边都写小写，反证 R5「去掉大小写归一」跑出来是绿的 ——
        一条从没红过的断言和「没测」在证据上不可区分。）
        """
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [snap(4321, "Game.EXE")])
        got = self.rows()[0]
        self.assertIn("在运行", got)
        self.assertNotIn("易主", got)
        self.assertNotIn("拒绝", got)

    def test_garbage_pid_entry_does_not_break_the_list(self):
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [{"pid": "abc", "name": "x.exe"}, snap(4321, "game.exe")])
        got = self.rows()
        self.assertEqual(len(got), 2, "脏数据只能标成不认识，不能把整张列表搞崩")
        self.assertIn("已退出", got[0])

    def test_hint_tells_the_user_what_the_marks_mean(self):
        """状态词写在条目里，判据来源也必须写在卡片上 —— 否则「未核对」像故障。"""
        self.panel = self._build([{"pid": 4321, "name": "game.exe"}],
                                 [snap(4321, "game.exe")])
        texts = [w.text() for w in self.panel.findChildren(self.sp.QLabel)]
        joined = " ".join(t for t in texts if t and "改前原值" in t)
        self.assertIn("最近一次读到的进程表", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
