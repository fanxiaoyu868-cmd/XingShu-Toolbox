# -*- coding: utf-8 -*-
"""调度规则执行侧（`modules/sched/enforce.py`）的回归。

全部不碰真进程：`engine.list_processes` / `engine.apply` / `engine.restore` 一律打桩，
预设文件指到临时目录。要钉的是**常驻自动应用最容易出的那几类事故**：

1. 对同一个 pid 每 5 秒重写一次（假的"成功" + 审计刷屏 + 无谓开句柄）；
2. 把规则套到系统关键进程上（自动路径必须有名单，手动路径不受此限）；
3. 规则失败后被无限重试（必须把原因写回并停用，让界面看得见）；
4. 退出时**擅自**恢复还在跑的游戏（默认只报告，恢复要用户打开配置项）。
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402
from chudong_toolbox.modules.sched import enforce  # noqa: E402
from chudong_toolbox.modules.sched import presets  # noqa: E402


def threads8():
    return [{"cpu_set_id": 256 + i, "group": 0, "logical": i, "core": i // 2,
             "efficiency": 0, "physical_index": i // 2, "thread_index": i % 2,
             "is_hyperthread": i % 2 == 1} for i in range(8)]


class EnforceCase(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = str(Path(tempfile.mkdtemp(prefix="jin_enforce_test_")))
        self.keep = (presets._PRESETS_DIR, presets._PRESETS_PATH)
        presets._PRESETS_DIR = self.dir
        presets._PRESETS_PATH = self.dir + "/sched_presets.json"
        enforce.reset_state()
        self.addCleanup(self._down)

    def _down(self):
        presets._PRESETS_DIR, presets._PRESETS_PATH = self.keep
        enforce.reset_state()
        try:
            os.unlink(presets._PRESETS_PATH)
            os.rmdir(self.dir)
        except OSError:
            pass

    def _preset(self, name="大核", logicals=(0, 1, 2, 3)):
        self.assertTrue(presets.save_preset(name, logicals=list(logicals), priority=128,
                                            threads=threads8())["ok"])
        return name


class TestPlan(unittest.TestCase):
    """纯判定，不碰任何进程。"""

    def test_only_new_unprotected_targets_are_planned(self):
        rules = [{"exe": "game.exe", "preset": "A", "enabled": True},
                 {"exe": "svchost.exe", "preset": "A", "enabled": True},
                 {"exe": "off.exe", "preset": "A", "enabled": False}]
        procs = [{"name": "Game.exe", "pid": 11}, {"name": "game.exe", "pid": 12},
                 {"name": "svchost.exe", "pid": 13}, {"name": "off.exe", "pid": 14},
                 {"name": "game.exe", "pid": 4}]
        self.assertEqual(enforce.plan(rules, procs, applied={11}, self_pid=999),
                         [("game.exe", 12)], "去重/大小写/停用/系统名单/pid<=4 必须一起生效")

    def test_own_pid_is_never_a_target(self):
        rules = [{"exe": "python.exe", "preset": "A", "enabled": True}]
        procs = [{"name": "python.exe", "pid": 4242}]
        self.assertEqual(enforce.plan(rules, procs, applied=set(), self_pid=4242), [])

    def test_a_rule_whose_key_is_a_system_process_never_fires(self):
        """规则键归一化后落在名单里也要拦（双保险：名单可能后加，规则可能先建）。"""
        rules = [{"exe": "csrss.exe", "preset": "A", "enabled": True}]
        procs = [{"name": "csrss.exe", "pid": 777}]
        self.assertEqual(enforce.plan(rules, procs, applied=set(), self_pid=1), [])

    def test_prune_forgets_exited_pids_so_reused_pid_still_gets_applied(self):
        enforce._applied.update({11, 12})
        enforce.prune([{"name": "a.exe", "pid": 12}])
        self.assertEqual(enforce.applied_pids(), {12})


class TestTick(EnforceCase):
    def test_second_tick_does_not_rewrite_the_same_pid(self):
        name = self._preset()
        presets.set_rule("game.exe", name)
        procs = [{"name": "game.exe", "pid": 1234}]
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                               return_value={"ok": True, "msg": "已应用"}) as applied:
            lines1 = enforce.tick(processes=procs)
            lines2 = enforce.tick(processes=procs)
        self.assertEqual(applied.call_count, 1, "同一个 pid 被写了两次")
        self.assertEqual(len(lines1), 1)
        self.assertIn("game.exe", lines1[0])
        self.assertEqual(lines2, [])

    def test_failure_is_recorded_on_the_rule_and_stops_retrying(self):
        name = self._preset()
        presets.set_rule("game.exe", name)
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                               return_value={"ok": False, "msg": "无法打开目标进程（需要管理员）"}):
            lines = enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
        rule = presets.list_rules()[0]
        self.assertIn("需要管理员", rule["last_error"], "失败原因必须留在规则上，界面看得见")
        self.assertFalse(rule["enabled"], "连续失败还不停用 = 每 5 秒刷一条同样的审计")
        self.assertIn("停用", lines[0])

    def test_a_dangling_preset_disables_the_rule_without_touching_the_process(self):
        """方案被删（或换机后指纹不符）是**结构性**失败：重试不会突然变好。

        停用而不是只记错——只记错的话每 5 秒刷一条一样的审计、界面永远挂着同一条错。
        """
        name = self._preset()
        presets.set_rule("game.exe", name)
        presets.delete_preset(name)
        procs = [{"name": "game.exe", "pid": 1234}]
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                               side_effect=AssertionError("方案都没了还写进程")):
            first = enforce.tick(processes=procs)
            again = enforce.tick(processes=procs)
        self.assertIn("失败并停用", first[0])
        self.assertIn("读不到方案", presets.list_rules()[0]["last_error"])
        self.assertFalse(presets.list_rules()[0]["enabled"])
        self.assertEqual(again, [], "停用之后不该再来一遍")

    def test_the_fingerprint_gate_still_applies_to_the_unattended_path(self):
        """换机之后规则不许照套旧编号——这正是 ISS-085 的形状，自动路径更要拦。"""
        name = self._preset()
        presets.set_rule("game.exe", name)
        big = [{"cpu_set_id": 256 + i, "group": 0, "logical": i, "core": i,
                "efficiency": 0, "physical_index": i, "thread_index": 0,
                "is_hyperthread": False} for i in range(12)]
        with mock.patch.object(sched_engine, "topology", return_value={"threads": big}), \
             mock.patch.object(sched_engine, "apply",
                               side_effect=AssertionError("拓扑变了就不该写")):
            lines = enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
        self.assertIn("逻辑线程数 8→12", lines[0])


class TestExitPath(EnforceCase):
    """退出侧三条判据：报告要点名、恢复要有**磁盘**依据、pid 复用必须拒绝自动恢复。

    ISS-089 的形状：`_applied` 只在内存，改动却跟着进程寿命走 —— 重启工具后
    「报告 / 恢复 / 托盘一键恢复」如果只看内存，会把「我们没读到」演成「这台机器上
    没有本工具的改动」。所以下面几条**故意把内存清空、只留磁盘快照**来跑。
    """

    @staticmethod
    def _snap(pid, name):
        return {"pid": pid, "name": name, "affinity": 255, "priority": 128,
                "io": None, "memory": None, "ts": 1}

    def test_report_only_names_live_processes(self):
        # 先确认「没有快照 + 没有内存记录」时报告为空；tracked 必须一起打桩，
        # 否则这条断言测的是沙箱里 sched_state.json 的历史残留（飘红来源）。
        with mock.patch.object(sched_engine, "list_processes", return_value=[]), \
             mock.patch.object(sched_engine, "tracked", return_value=[]):
            self.assertEqual(enforce.report_live(), "")
        # 9999 故意**不在** list_processes 的返回里（它已经退出了）：
        # 快照可能留着死 pid，报告里再出现就是吓人的假"仍在改动"
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "game.exe", "pid": 1234}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(1234, "game.exe"),
                                             self._snap(9999, "dead.exe")]):
            enforce._applied.update({1234, 9999})
            line = enforce.report_live()
        self.assertIn("game.exe(1234)", line)
        self.assertNotIn("9999", line)
        self.assertIn("sched_restore_on_exit", line, "要告诉用户那条路能立刻还原")
        self.assertNotIn("只报告不自动恢复", line, "名单齐全时不该制造额外的担忧")

    def test_restore_only_runs_when_asked_and_counts_failures(self):
        enforce._applied.update({1234, 5678})
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "a.exe", "pid": 1234},
                                             {"name": "b.exe", "pid": 5678}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(1234, "a.exe"),
                                             self._snap(5678, "b.exe")]), \
             mock.patch.object(sched_engine, "restore",
                               side_effect=lambda pid: {"ok": pid == 1234, "msg": ""}):
            line = enforce.restore_live()
        self.assertIn("恢复 1 个进程", line)
        self.assertIn("1 个失败", line)
        self.assertEqual(enforce.applied_pids(), {5678}, "恢复失败的 pid 不能假装已还原")

    def test_disk_snapshot_survives_a_restart(self):
        """ISS-089 主判据：内存全空（新会话），磁盘快照仍在 ⇒ 退出侧必须看得见并能动它。"""
        enforce.reset_state()
        self.assertEqual(enforce.applied_pids(), set())
        alive = [{"name": "game.exe", "pid": 4321}]
        with mock.patch.object(sched_engine, "list_processes", return_value=alive), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(4321, "game.exe")]):
            line = enforce.report_live()
            self.assertIn("game.exe(4321)", line,
                          "重启后报告为空 = 把「没读到」演成「这台机器没有我们的改动」")
            seen = []
            with mock.patch.object(sched_engine, "restore",
                                   side_effect=lambda pid: seen.append(pid) or {"ok": True, "msg": ""}):
                out = enforce.restore_live()
        self.assertEqual(seen, [4321], "磁盘上的快照必须真的被恢复")
        self.assertIn("恢复 1 个进程", out)

    def test_reused_pid_is_reported_but_never_auto_restored(self):
        """pid 复用：快照记的名字与当前进程名不一致 ⇒ 报告要点名，自动恢复必须拒绝。"""
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "other.exe", "pid": 777}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(777, "oldgame.exe")]):
            line = enforce.report_live()
            self.assertIn("oldgame.exe", line, "报告要说清那份快照属于谁")
            with mock.patch.object(sched_engine, "restore",
                                   side_effect=AssertionError("名字对不上就不许写")):
                out = enforce.restore_live()
        self.assertIn("都没动", out)
        self.assertIn("777", out, "拒的是哪一个必须点名，不能只给个数量")
        self.assertIn("other.exe", out, "点名的要是**当前**那个进程，不是快照里的旧名字")
        self.assertIn("已被复用", out, "原因要按种类写进文案（ISS-093）")
        self.assertNotIn("恢复 1 个进程", out)

    def test_memory_only_target_is_not_auto_restored(self):
        """只有内存记录、磁盘没快照：报告点名，但不假装能还原。"""
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "game.exe", "pid": 1234}]), \
             mock.patch.object(sched_engine, "tracked", return_value=[]):
            enforce._applied.add(1234)
            line = enforce.report_live()
            self.assertIn("只报告不自动恢复", line)
            with mock.patch.object(sched_engine, "restore",
                                   side_effect=AssertionError("没有快照却去恢复")):
                out = enforce.restore_live()
        self.assertIn("1 个进程（game.exe(1234)）带着本工具的改动", out)
        self.assertIn("磁盘上没有改动前快照", out)
        self.assertNotIn("恢复 1 个进程", out)

    def test_mixed_refusal_reasons_are_counted_separately(self):
        """两种不同原因不许合并成一句话（ISS-093）。

        旧写法是 `{N} 个…（{items[0]['why']}）` —— 第一条的原因被安到了全体头上：
        明明一个是「没有快照」、另一个是「PID 被复用」，文案却说两个都是前者。
        """
        enforce._applied.add(5000)          # 只在内存：没有改动前快照
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "old.exe", "pid": 777},
                                             {"name": "now.exe", "pid": 5000}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(777, "ancient.exe")]), \
             mock.patch.object(sched_engine, "restore",
                               side_effect=AssertionError("两条都不该被自动恢复")):
            line = enforce.restore_live()
            rep = enforce.report_live()
        self.assertIn("磁盘上没有改动前快照 ×1", line)
        self.assertIn("PID 可能已被复用（快照属于另一个进程实例） ×1", line)
        self.assertIn("磁盘上没有改动前快照 ×1", rep)
        self.assertIn("PID 可能已被复用（快照属于另一个进程实例） ×1", rep)

    def test_dead_disk_snapshot_alone_reports_nothing(self):
        with mock.patch.object(sched_engine, "list_processes", return_value=[]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(9999, "gone.exe")]):
            self.assertEqual(enforce.report_live(), "",
                             "进程都退了，亲和性早随进程消失，别吓用户")

    def test_union_of_sources_counts_each_pid_once(self):
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "game.exe", "pid": 1234}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(1234, "game.exe")]):
            enforce._applied.add(1234)
            targets = enforce.exit_targets()
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]["source"], "both")
        calls = []
        with mock.patch.object(sched_engine, "list_processes",
                               return_value=[{"name": "game.exe", "pid": 1234}]), \
             mock.patch.object(sched_engine, "tracked",
                               return_value=[self._snap(1234, "game.exe")]), \
             mock.patch.object(sched_engine, "restore",
                               side_effect=lambda pid: calls.append(pid) or {"ok": True, "msg": ""}):
            enforce.restore_live()
        self.assertEqual(calls, [1234], "磁盘∩内存不能把同一个 pid 恢复两遍")

    def test_runtime_state_includes_the_sched_line(self):
        from chudong_toolbox.core.framework import lifecycle

        with mock.patch.object(lifecycle, "restore_hypomux_proxy", return_value=""), \
             mock.patch.object(lifecycle, "restore_game_sessions", return_value=""), \
             mock.patch.object(lifecycle, "restore_sched_rules",
                               return_value="调度：game.exe(1234) 仍带着本工具的改动"):
            out = lifecycle.restore_runtime_state()
        self.assertEqual(len(out), 1)
        self.assertIn("调度", out[0])

    def test_restore_sched_rules_honours_the_config_default_off(self):
        from chudong_toolbox.core.framework import lifecycle

        calls = []
        with mock.patch.object(enforce, "report_live", side_effect=lambda: calls.append("report") or "r"), \
             mock.patch.object(enforce, "restore_live", side_effect=lambda: calls.append("restore") or "x"):
            with mock.patch("chudong_toolbox.core.config.get", return_value=False):
                self.assertEqual(lifecycle.restore_sched_rules(), "r")
            with mock.patch("chudong_toolbox.core.config.get", return_value=True):
                self.assertEqual(lifecycle.restore_sched_rules(), "x")
        self.assertEqual(calls, ["report", "restore"],
                         "默认必须只报告；恢复是用户显式打开配置项之后的事")


class TestStartup(EnforceCase):
    def test_poller_starts_only_when_an_enabled_rule_exists(self):
        from chudong_toolbox.core.framework import lifecycle

        name = self._preset()
        with mock.patch.object(enforce, "start_poller", return_value=True) as starter:
            lifecycle.start_sched_rules()
            self.assertEqual(starter.call_count, 0, "没有规则也起线程 = 白跑一个轮询")
            presets.set_rule("game.exe", name, enabled=False)
            lifecycle.start_sched_rules()
            self.assertEqual(starter.call_count, 0, "规则存在但未启用也不该起")
            presets.set_rule_enabled("game.exe", True)
            lifecycle.start_sched_rules()
            self.assertEqual(starter.call_count, 1)

    def test_a_broken_store_cannot_break_startup(self):
        """配置/预设文件被写坏成非法 JSON 时，启动流程不许连带崩掉，也不许起轮询。"""
        from chudong_toolbox.core.framework import lifecycle

        Path(presets._PRESETS_PATH).write_text("{ not json", encoding="utf-8")
        with mock.patch.object(enforce, "start_poller") as starter:
            lifecycle.start_sched_rules()          # 不抛异常就是这条的全部断言
        self.assertEqual(starter.call_count, 0)


class TestUnattendedPriorityGuard(EnforceCase):
    """计划里那条真有对象的护栏：**实时优先级不进无人看管路径**。

    动手前先量了前提（234 个产品文件为分母的静态清点）：进程优先级 / IO / 内存优先级的
    写手全仓只有 `modules/sched/engine.py` 一个，gamesession 与 scenes 一处都不碰 ⇒
    计划设想的"三方互相覆盖同一事实"并不存在（所以没做 `session_active()` 那道闸 ——
    它只会在游戏正开着的时候关掉用户自己写的规则，是回归而不是修复）。
    但同一份清点抓到另一件事：面板下拉里有「实时」（`PRIORITY_CLASSES["实时"] == 256`），
    而 `tick()` 每 5 秒把它套到进程上时**零拦截**，`engine._write_priority` 也没有任何校验
    （对比 `_write_io` 校验 0-5、内存校验档位）。实时类进程抢占有包括磁盘与网络驱动
    中断路径在内的一切 —— 代价是一台机器假死，不是这一个游戏卡。
    """

    def _rule(self, priority):
        self.assertTrue(presets.save_preset(
            "实时档", logicals=[0, 1], priority=priority, threads=threads8())["ok"])
        presets.set_rule("game.exe", "实时档")

    def test_实时档位被拒且一个进程都不写(self):
        self._rule(sched_engine.PRIORITY_CLASSES["实时"])
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                              side_effect=AssertionError("实时被自动写下去了")):
            lines = enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("实时", lines[0])
        rule = presets.list_rules()[0]
        self.assertFalse(rule["enabled"], "不停用就是每 5 秒刷一条一样的审计")
        self.assertIn("实时", rule["last_error"], "原因必须留在规则上，界面看得见")

    def test_停用之后不再重试(self):
        self._rule(sched_engine.PRIORITY_CLASSES["实时"])
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                              side_effect=AssertionError("停用后还来")):
            enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
            again = enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
        self.assertEqual(again, [])

    def test_其余档位照常自动应用_闸不许顺手扩到全路径(self):
        """正向对照：只闸实时一个。把闸做成"自动路径一律不写"也照样能让上一条测试绿。"""
        self._rule(sched_engine.PRIORITY_CLASSES["高"])
        with mock.patch.object(sched_engine, "topology", return_value={"threads": threads8()}), \
             mock.patch.object(sched_engine, "apply",
                              return_value={"ok": True, "msg": "已应用"}) as applied:
            lines = enforce.tick(processes=[{"name": "game.exe", "pid": 1234}])
        self.assertEqual(applied.call_count, 1, applied.call_args_list)
        self.assertEqual(applied.call_args.kwargs["priority"],
                         sched_engine.PRIORITY_CLASSES["高"])
        self.assertIn("已套用方案", lines[0])
        self.assertTrue(presets.list_rules()[0]["enabled"])

    def test_名单只有实时一个且取值来自档位表(self):
        """不手抄 256：档位表改了这条跟着动；同时钉住"实时"就是 REALTIME(256)。"""
        self.assertEqual(sched_engine.PRIORITY_CLASSES["实时"], 256)
        self.assertEqual(enforce.UNATTENDED_FORBIDDEN_PRIORITIES, {256})
        self.assertEqual(len(enforce.UNATTENDED_FORBIDDEN_PRIORITIES), 1,
                         "往名单里加档位是产品决定，加之前先想清楚那一档会不会假死机器")

    def test_纯判定逐档(self):
        self.assertIn("实时", enforce.unattended_refusal(256))
        for value in sched_engine.PRIORITY_CLASSES.values():
            if value != 256:
                self.assertEqual(enforce.unattended_refusal(value), "", value)
        self.assertEqual(enforce.unattended_refusal(None), "")   # 规则没设优先级这一项

    def test_整条规则一起拒_不偷偷去掉一步(self):
        """拒成"只去掉优先级、亲和性照套"就是替用户改决定（ISS-182 那一族）。
        这里钉的是**文案**：它必须说"要用实时请去当面点"，而不是"已忽略优先级"。"""
        text = enforce.unattended_refusal(256)
        self.assertIn("当面", text)
        self.assertNotIn("已忽略", text)

    def test_手动路径没被顺手关掉(self):
        """闸只存在于自动侧：执行器本人不许引用这份名单。

        面板的「应用」是用户当面点的（管理员 + 二次确认），把它一起禁掉就是
        拿安全当理由削功能 —— 与 `PROTECTED` 那条"只管无人看管路径"同一个边界。
        """
        root = os.path.join(BASE, "chudong_toolbox", "modules", "sched")
        with open(os.path.join(root, "engine.py"), encoding="utf-8") as fh:
            eng = fh.read()
        with open(os.path.join(root, "panel.py"), encoding="utf-8") as fh:
            panel = fh.read()
        for src, who in ((eng, "engine.py"), (panel, "panel.py")):
            self.assertNotIn("UNATTENDED_FORBIDDEN_PRIORITIES", src,
                             f"{who} 引了自动名单 ⇒ 手动路径被一起禁了")


if __name__ == "__main__":
    unittest.main()
