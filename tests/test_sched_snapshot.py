# -*- coding: utf-8 -*-
"""改动前快照**属于哪个进程实例**的判定（ISS-090）。

问题的形状：`sched_state.json` 按 **pid** 存「改动前原值」，而 pid 会被 Windows 复用。
v1.2.73 之前 `apply()` 的规矩是无条件「首写为准」（`if str(pid) not in data`）——
这条规矩**只对同一个进程实例成立**。于是：

- 旧实例退出、pid 被新实例复用 ⇒ 盘上留着的是**死者**的原值；
- 新实例被本工具改动时不会覆盖那份快照 ⇒ 它自己的真实原值**永远丢了**；
- 用户点「恢复原始设置」⇒ 把死者的原值写到活进程上，还报告「已恢复」——
  这是「写错值 + 说假话」两连，比不改更糟。

修法只加一个信号：**进程创建时间**（`GetProcessTimes`，`PROCESS_QUERY_LIMITED_INFORMATION`
就够，无需管理员）。快照新增 `start` 字段；「这条快照还属于当前实例吗」的判定收成一个
纯函数 `engine.snapshot_is_stale()`，`apply` / `restore` / `enforce.exit_targets`
**三处共用**（同一口径只有一份，见最后一个测试类 —— ISS-087 那种「两个实现互相打架」
就是靠这种一致性测试挡住的）。

2026-10-15 追加（ISS-172 剩下的那半条，v1.2.95）：键本身从 `str(pid)` 升到
`pid@进程创建时间`（`engine.proc_state_key`）。上面那段历史**不改写** —— 它描述的
是当时的形状与当时的判断。新增的 `TestInstanceLevelKey` 钉的是换键最容易打断的
四条旧路径：旧键仍读得到（ISS-089 的承诺）、`tracked()` 解得出真实 pid、
`prune_dead` 不把活进程的复合键当垃圾删（旧写法 `not isdigit()` 会全删，
而它每次启动都跑）、`forget()` 只删命中的那一个键。
"""
import contextlib
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.audit import engine as au  # noqa: E402
from chudong_toolbox.modules.sched import engine as se  # noqa: E402
from chudong_toolbox.modules.sched import enforce  # noqa: E402

PID = 4321
ORIG = {"affinity": 0x0F, "priority": 0x20, "io": 2, "memory": 5}
THREADS = [{"logical": i, "ccx": 0, "ccd": 0, "group": 0} for i in range(4)]


def snap(name="game.exe", start=1000, **kw):
    entry = {"ts": 1, "name": name, "start": start,
             "affinity": 0xFF, "priority": 0x40, "io": None, "memory": None}
    entry.update(kw)
    return entry


class StalenessCase(unittest.TestCase):
    """共享夹具：apply / restore 全程打桩，零真进程、零真写盘。"""

    def setUp(self):
        self.state = {}
        self.writes = []
        self.cur = dict(ORIG)
        self.name = "game.exe"
        self.start = 2000          # 当前实例的创建时间

    def load(self):
        return {k: (dict(v) if isinstance(v, dict) else v)
                for k, v in self.state.items()}

    def save(self, data):
        # 真实现是**整份重写** sched_state.json，所以桩也必须整体替换：
        # 用 update() 的话 `forget()` 的删除永远表现不出来（第一版就被这样骗过一次，
        # 于是「恢复成功后快照应消失」这条断言红得像是产品缺陷）。
        self.state = {k: (dict(v) if isinstance(v, dict) else v)
                      for k, v in data.items()}
        return True

    def w(self, field, tag):
        def inner(pid, value):
            self.writes.append((tag, value))
            self.cur[field] = value
            return True
        return inner

    def w_affinity(self, pid, logicals, threads):
        mask = 0
        for lg in logicals:
            mask |= 1 << lg
        self.writes.append(("affinity", mask))
        self.cur["affinity"] = mask
        return True

    def call_apply(self, **kw):
        kw = kw or {"priority": 0x80}
        with mock.patch.object(au, "log_change", return_value=True), \
                mock.patch.object(se, "read_state", side_effect=lambda pid: dict(self.cur)), \
                mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_save_state", side_effect=self.save), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start), \
                mock.patch.object(se, "cpu_threads", return_value=THREADS), \
                mock.patch.object(se, "_write_affinity", side_effect=self.w_affinity), \
                mock.patch.object(se, "_write_priority",
                                  side_effect=self.w("priority", "priority")), \
                mock.patch.object(se, "_write_io", side_effect=self.w("io", "io")), \
                mock.patch.object(se, "_write_memory",
                                  side_effect=self.w("memory", "memory")):
            return se.apply(PID, **kw)

    def call_restore(self):
        def forbid(*a, **k):
            # 两个占位符配两个参数：写成单个 %r 时这行自己会抛 TypeError，
            # 而产品侧 restore() 的宽 except 会把它揉成「恢复失败：TypeError」——
            # 夹具的报警形状必须比被测代码更硬，否则连"谁违规了"都读不出来。
            raise AssertionError(
                "陈旧快照被拒之后不许再写任何接口：args=%r kwargs=%r" % (a, k))

        with mock.patch.object(au, "log_change", return_value=True), \
                mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_save_state", side_effect=self.save), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start), \
                mock.patch.object(se, "read_state", side_effect=lambda pid: dict(self.cur)), \
                mock.patch.object(se, "_write_affinity", side_effect=forbid), \
                mock.patch.object(se, "_write_priority", side_effect=forbid), \
                mock.patch.object(se, "_write_io", side_effect=forbid), \
                mock.patch.object(se, "_write_memory", side_effect=forbid), \
                mock.patch.object(se, "_restore_affinity", side_effect=forbid):
            return se.restore(PID)


class TestStalenessRule(StalenessCase):
    """纯函数：判据强度顺序与「拿不到信号就保守」都要钉住。"""

    def test_no_entry_is_stale(self):
        self.assertTrue(se.snapshot_is_stale(None, "a.exe", 1))
        self.assertTrue(se.snapshot_is_stale({}, "a.exe", 1))

    def test_start_time_decides_even_when_names_match(self):
        # 这条是名字比不出的形状：同一个 exe 重启后拿到同一个 pid。
        self.assertTrue(se.snapshot_is_stale(snap(start=1000), "game.exe", 2000),
                        "pid 复用 + 同名时必须靠创建时间分辨")

    def test_same_start_is_not_stale_even_if_name_differs(self):
        # 创建时间一致就是同一个实例（名字读空/改名都不该翻案）。
        self.assertFalse(se.snapshot_is_stale(snap(name="old.exe", start=2000),
                                              "game.exe", 2000))

    def test_name_fallback_when_snapshot_has_no_start(self):
        e = snap()
        e.pop("start")
        self.assertFalse(se.snapshot_is_stale(e, "game.exe", 2000))
        self.assertTrue(se.snapshot_is_stale(e, "other.exe", 2000))

    def test_name_fallback_when_live_start_unreadable(self):
        self.assertTrue(se.snapshot_is_stale(snap(name="game.exe", start=1000),
                                             "other.exe", None))
        self.assertFalse(se.snapshot_is_stale(snap(name="game.exe", start=1000),
                                              "GAME.exe", None))

    def test_conservative_when_nothing_comparable(self):
        # 老快照没名字也没有 start、当前又读不到 start ⇒ 判「不陈旧」：
        # 宁可不覆盖，也不能把一份**可能**有效的原值丢掉。
        self.assertFalse(se.snapshot_is_stale({"ts": 7, "affinity": 3}, "", None))

    def test_never_raises_on_garbage(self):
        for bad in ([1, 2], "x", None, {"start": "abc", "name": None}):
            with self.subTest(bad=bad):
                se.snapshot_is_stale(bad, "game.exe", 5)


class TestApplySnapshotLifecycle(StalenessCase):
    def test_recycled_pid_gets_a_fresh_snapshot(self):
        """核心回归：pid 被复用 ⇒ 用当前实例的原值替换死者的快照。"""
        self.state[str(PID)] = snap(name="game.exe", start=1000, affinity=0xFF)
        self.cur = dict(ORIG)                     # 新实例此刻的真实状态是 0x0F
        out = self.call_apply(priority=0x80)
        self.assertTrue(out["ok"], out["msg"])
        key = se.proc_state_key(PID, 2000)
        entry = self.state[key]
        self.assertEqual(entry["start"], 2000, "陈旧快照必须被换成当前实例的")
        self.assertEqual(entry["priority"], ORIG["priority"],
                         "存进去的必须是当前实例的原值，而不是死者的")
        # ISS-172：换键之后死者那条**必须被腾掉**，否则清单里同时挂着两条
        # "本工具改过 pid 4321"，而其中一条永远不可能被恢复（restore 会拒它）。
        self.assertNotIn(str(PID), self.state,
                         "旧键上的死者记录要随这次替换一起清掉")

    def test_same_instance_keeps_the_first_snapshot(self):
        """首写为准仍然成立：同一个实例改两次，原值不能被第二次的中间态覆盖。"""
        self.state[str(PID)] = snap(name="game.exe", start=2000, priority=0x20)
        self.cur = dict(ORIG, priority=0x80)      # 第一次改完之后的样子
        out = self.call_apply(priority=0x40)
        self.assertTrue(out["ok"], out["msg"])
        key = se.proc_state_key(PID, 2000)
        self.assertEqual(self.state[key]["priority"], 0x20,
                         "同实例重复 apply 把中间态当成了原值 ⇒ 恢复不到位")
        # 搬键不许改任何一个字段：整条目逐字段比对，比"priority 还是 0x20"强
        self.assertEqual(self.state[key]["affinity"], 0xFF)
        self.assertEqual(self.state[key]["ts"], 1, "搬动不许改时间戳")
        self.assertNotIn(str(PID), self.state, "惰性迁移完成后旧键必须消失")

    def test_snapshot_records_start_time(self):
        out = self.call_apply(priority=0x80)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(self.state[se.proc_state_key(PID, 2000)]["start"], 2000)

    def test_unreadable_start_keeps_old_entry(self):
        """读不到创建时间时不许乱覆盖（老快照可能仍有效）。"""
        self.start = None
        self.state[str(PID)] = snap(name="game.exe", start=1000, priority=0x20)
        out = self.call_apply(priority=0x40)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(self.state[str(PID)]["priority"], 0x20)


class TestRestoreRefusesForeignSnapshot(StalenessCase):
    def test_refuses_and_writes_nothing(self):
        self.state[str(PID)] = snap(name="game.exe", start=1000)
        self.start = 2000
        out = self.call_restore()
        self.assertFalse(out["ok"])
        self.assertIn("对不上号", out["msg"])
        self.assertEqual(self.writes, [])
        self.assertIn(str(PID), self.state, "拒绝恢复不该顺手把快照删掉")

    def test_refusal_says_which_snapshot_it_rejected(self):
        self.state[str(PID)] = snap(name="deadgame.exe", start=1000)
        self.start = 2000
        out = self.call_restore()
        self.assertIn("deadgame.exe", out["msg"], "要指名道姓，用户才能判断发生了什么")

    def test_allows_the_same_instance(self):
        self.state[str(PID)] = snap(name="game.exe", start=2000, priority=0x20)
        self.start = 2000

        # 写入桩必须**改动 self.cur**（那才是"写进去了"），因为 restore 现在会读回比对：
        # 旧桩只记 not-called，配上前版本"亲和性不读回"的实现刚好蒙得过——
        # 蒙过的结果就是这条测试看不见 ISS-164 那一族。
        with mock.patch.object(au, "log_change", return_value=True), \
                mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_save_state", side_effect=self.save), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start), \
                mock.patch.object(se, "read_state", side_effect=lambda pid: dict(self.cur)), \
                mock.patch.object(se, "_restore_affinity",
                                  side_effect=self.w("affinity", "affinity")), \
                mock.patch.object(se, "_write_priority",
                                  side_effect=self.w("priority", "priority")), \
                mock.patch.object(se, "_write_io", side_effect=self.w("io", "io")), \
                mock.patch.object(se, "_write_memory",
                                  side_effect=self.w("memory", "memory")):
            out = se.restore(PID)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual([(t, v) for t, v in self.writes],
                         [("affinity", 0xFF), ("priority", 0x20)],
                         "恢复必须逐项写回快照里的原值（io/memory 快照里是 None ⇒ 不动）")
        self.assertNotIn(str(PID), self.state, "恢复成功后必须把快照忘掉")


class TestExitTargetsUsesTheSameCaliber(StalenessCase):
    def test_auto_restore_blocked_by_start_time_only(self):
        """名字相同、只有创建时间能分辨时，无人看管的自动恢复必须停手。"""
        self.state[str(PID)] = snap(name="game.exe", start=1000)
        with mock.patch.object(se, "tracked",
                               return_value=[dict(self.state[str(PID)], pid=PID)]), \
                mock.patch.object(se, "list_processes",
                                  return_value=[{"pid": PID, "name": "game.exe"}]), \
                mock.patch.object(se, "_process_start_time", return_value=2000), \
                mock.patch.object(se, "restore",
                                  side_effect=AssertionError("同名的不同实例也不许自动恢复")):
            line = enforce.restore_live()
        self.assertIn("都没动", line)

    def test_auto_restore_allowed_when_start_matches(self):
        self.state[str(PID)] = snap(name="game.exe", start=2000)
        seen = []
        with mock.patch.object(se, "tracked",
                               return_value=[dict(self.state[str(PID)], pid=PID)]), \
                mock.patch.object(se, "list_processes",
                                  return_value=[{"pid": PID, "name": "game.exe"}]), \
                mock.patch.object(se, "_process_start_time", return_value=2000), \
                mock.patch.object(se, "restore",
                                  side_effect=lambda pid: seen.append(pid) or {"ok": True, "msg": ""}):
            line = enforce.restore_live()
        self.assertEqual(seen, [PID])
        self.assertIn("恢复 1 个进程", line)


class TestInstanceLevelKey(StalenessCase):
    """ISS-172 剩下的那半条：键从 `pid` 升到 `pid@进程创建时间`，旧形状永久保留读路径。

    这批断言真正的价值不在"新键能用"，而在**四条旧路径不被换键动作本身打断**：
    读得到旧条目（ISS-089 的承诺）、`tracked()` 从复合键解出**真实 pid**（旧写法
    `isdigit()` 一见 `@` 就报 0）、`prune_dead` 不许把活进程的复合键当成垃圾删掉
    （旧写法 `not isdigit()` 会**当场全删**，而这条路径每次启动都跑）、
    `forget()` 只删命中的那一个键。这四条里任何一条漏了，全套其他判据都是绿的。
    """

    def key(self, start):
        return se.proc_state_key(PID, start)

    # ---- 键本身的形状 ----
    def test_key_encodes_start_and_falls_back(self):
        self.assertEqual(self.key(2000), "4321@00000000000007d0")
        # 拿不到创建时间 ⇒ 退回旧形状，**不抛**：抛等于这次应用连原值都不留，
        # 把 ISS-089 修好的承诺换成新缺陷（与 threads 那侧"缺一项就拒写"刻意不同）。
        self.assertEqual(se.proc_state_key(7, None), "7")
        self.assertEqual(se.proc_state_key(7, True), "7")   # bool 不是合法时间
        self.assertEqual(se.proc_state_key(7, -1), "7")
        self.assertEqual(se.proc_state_key(7, "2000"), "7")  # 字符串也不算

    def test_key_pid_extraction_never_returns_zero_for_garbage(self):
        self.assertEqual(se.key_pid("4321@00000000000007d0"), 4321)
        self.assertEqual(se.key_pid("4321"), 4321)
        self.assertIsNone(se.key_pid("abc"))
        self.assertIsNone(se.key_pid(""))
        self.assertIsNone(se.key_pid(None))

    # ---- 两个实例不再抢同一个槽 ----
    def test_two_instances_of_one_pid_do_not_collide(self):
        """换键要买到的东西：同一 pid 的两个实例各留各的原值。"""
        self.start = 1000
        self.cur = dict(ORIG, affinity=0x11)
        self.assertTrue(self.call_apply(priority=0x80)["ok"])
        first = self.state[self.key(1000)]
        self.start = 2000
        self.cur = dict(ORIG, affinity=0x22)
        self.assertTrue(self.call_apply(priority=0x40)["ok"])
        self.assertEqual(len(self.state), 2,
                         "两条实例级记录必须同时在盘上：旧形状下第二次会把第一次覆盖掉")
        self.assertEqual(self.state[self.key(1000)]["priority"], ORIG["priority"])
        self.assertEqual(self.state[self.key(2000)]["priority"], ORIG["priority"])
        self.assertEqual(first["name"], "game.exe")

    def test_legacy_entry_is_migrated_not_recollected(self):
        """旧键 + 同一个实例 ⇒ 搬键，原值一个字段都不改。"""
        self.state[str(PID)] = snap(name="game.exe", start=2000, priority=0x20,
                                    affinity=0xAB, ts=42)
        self.assertTrue(self.call_apply(priority=0x40)["ok"])
        moved = self.state[self.key(2000)]
        self.assertEqual(moved["affinity"], 0xAB, "重采会把已改过的当前值当成原值")
        self.assertEqual(moved["ts"], 42, "搬动不许改时间戳")
        self.assertNotIn(str(PID), self.state)

    # ---- 读路径：旧条目必须还读得到 ----
    def test_saved_still_reads_legacy_key(self):
        self.state[str(PID)] = snap(name="game.exe", start=2000)
        with mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start):
            entry = se.saved(PID)
        self.assertIsNotNone(entry, "读不到 ISS-089 时期写下的条目 = 对用户的承诺食言")
        self.assertEqual(entry["priority"], 0x40)

    def test_foreign_record_is_still_visible_but_restore_refuses(self):
        """「有记录但不属于当前实例」不许在读取层被抹成「没改过」（ISS-093）。"""
        self.state[str(PID)] = snap(name="game.exe", start=1000)
        with mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start):
            self.assertIsNotNone(se.saved(PID))
            out = self.call_restore()
        self.assertFalse(out["ok"])
        self.assertIn("对不上号", out["msg"], "陈旧判定必须仍然由那一份口径说话")
        self.assertIn(str(PID), self.state, "被拒之后记录要留着，等 prune_dead 收")

    def test_startless_legacy_entry_still_migrates(self):
        """ISS-089 时代可能连着**没有 `start` 字段**的条目一起留下 ⇒ 只要名字对得上就照搬。"""
        self.state[str(PID)] = {"ts": 3, "name": "game.exe", "priority": 0x20,
                                "affinity": 0xAB, "io": None, "memory": None}
        self.assertTrue(self.call_apply(priority=0x40)["ok"])
        moved = self.state[self.key(2000)]
        self.assertEqual(moved["affinity"], 0xAB, "搬动不许重采")
        self.assertNotIn("start", moved, "条目里没这个字段就是没有，不许伪造")
        self.assertNotIn(str(PID), self.state)

    def test_corrupt_composite_entry_is_replaced_not_reused(self):
        """键说是这个实例、条目里的名字却对不上（手工改过盘/写坏）⇒ 不许当原值用。

        这条存在的理由：`proc_state_key` 让"复合键分支的陈旧判定"看着像死代码
        （键就是从同一个 `start` 拼出来的）。它不是死代码 —— 入口就是这种
        **键与值不一致**的形状。没有这条测试，把那一处的 `snapshot_is_stale` 删掉
        也照样全绿（我第一版变异表格就是这么被骗的：等价变异看着像"抓不到"，
        其实是我没有造出能走到那一支的输入）。
        """
        self.state[self.key(2000)] = snap(name="someone-else.exe", start=None,
                                          priority=0x99)
        self.cur = dict(ORIG)
        self.assertTrue(self.call_apply(priority=0x40)["ok"])
        entry = self.state[self.key(2000)]
        self.assertEqual(entry["name"], "game.exe", "对不上号的条目必须被当前实例的快照换掉")
        self.assertEqual(entry["priority"], ORIG["priority"],
                         "沿用陌生条目 = 把别人的原值当这个进程的原值存着")
        self.assertEqual(entry["start"], 2000)

    def test_composite_key_wins_over_legacy(self):
        self.state[str(PID)] = snap(name="game.exe", start=1000, priority=0x10)
        self.state[self.key(2000)] = snap(name="game.exe", start=2000, priority=0x20)
        with mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start):
            key, entry = se._lookup(PID)
        self.assertEqual(key, self.key(2000), "先按实例精确命中，再退旧键")
        self.assertEqual(entry["priority"], 0x20)

    def test_forget_removes_only_the_matched_key(self):
        self.state[str(PID)] = snap(name="game.exe", start=1000)
        self.state[self.key(2000)] = snap(name="game.exe", start=2000)
        with mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_save_state", side_effect=self.save), \
                mock.patch.object(se, "_process_name", return_value=self.name), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: self.start):
            se.forget(PID)
        self.assertNotIn(self.key(2000), self.state, "当前实例那份必须删掉")
        self.assertIn(str(PID), self.state, "另一实例的记录不归这次操作管")

    # ---- tracked()：清单读数不许因为换键而说谎 ----
    def _tracked(self):
        with mock.patch.object(se, "_load_state", side_effect=self.load):
            return se.tracked()

    def test_tracked_reports_real_pid_from_composite_key(self):
        self.state[self.key(2000)] = snap(name="game.exe", start=2000)
        rows = self._tracked()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pid"], PID,
                         "旧写法 isdigit() 一见 @ 就把 pid 报成 0 ⇒ 清单里是一个不存在的进程")
        self.assertEqual(rows[0]["key_shape"], "pid@start")
        self.assertNotIn("key_unreadable", rows[0])

    def test_tracked_keeps_legacy_shape_label(self):
        self.state[str(PID)] = snap()
        rows = self._tracked()
        self.assertEqual(rows[0]["pid"], PID)
        self.assertEqual(rows[0]["key_shape"], "pid", "能不能定到实例是两件事，得如实标")

    def test_tracked_flags_unparseable_key_instead_of_zero_pid(self):
        self.state["garbage-key"] = snap()
        rows = self._tracked()
        self.assertEqual(rows[0]["pid"], 0)
        self.assertTrue(rows[0].get("key_unreadable"),
                        "解不出 pid 必须带一个显式标记，不能只靠 0 这个巧合")

    # ---- prune_dead：换键最容易撞死的一条（每次启动都跑）----
    def _prune(self, alive):
        rows = [dict(pid=p, name="x") for p in alive]
        filler = 90000
        while len(rows) < se.MIN_PLAUSIBLE_PROCESS_COUNT:
            rows.append(dict(pid=filler, name="filler.exe"))
            filler += 1
        with mock.patch.object(se, "_load_state", side_effect=self.load), \
                mock.patch.object(se, "_save_state", side_effect=self.save):
            return se.prune_dead(processes=rows)

    def test_prune_keeps_live_composite_entry(self):
        """旧写法 `not str(k).isdigit()` 会把每一条复合键判成垃圾删光 —— 而且这条
        路径由 `lifecycle` 在**每次启动**时调用，所以它会静默清掉全部恢复依据。"""
        self.state[self.key(2000)] = snap(name="game.exe", start=2000)
        out = self._prune([PID])
        # 这里是 `noop=True`（没什么可删）而不是 ok=True（删成了）—— 两者在结果契约里
        # 是不同事实，混着断言就等于把"没动"和"动了但没删这条"当成同一句话。
        self.assertTrue(out.get("noop"), out["msg"])
        self.assertNotIn("pruned", out)
        self.assertIn(self.key(2000), self.state)

    def test_prune_deletes_dead_composite_entry(self):
        self.state[self.key(2000)] = snap(name="game.exe", start=2000)
        out = self._prune([PID + 1])
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(int(out.get("pruned", 0)), 1, "死实例的实例级记录要被回收")
        self.assertNotIn(self.key(2000), self.state)

    def test_prune_mix_keeps_live_and_deletes_dead(self):
        """真正的机器形状：同一份表里活实例与死实例的记录混在一起，只许删后者。"""
        self.state[self.key(2000)] = snap(name="game.exe", start=2000)
        self.state[se.proc_state_key(5555, 3000)] = snap(name="dead.exe", start=3000)
        self.state[str(6666)] = snap(name="legacy.exe", start=4000)   # 6666 已退出
        out = self._prune([PID])
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(int(out.get("pruned", 0)), 2,
                         f"该删的是死掉的 2 条，实删 {out.get('pruned')}：{out['msg']}")
        self.assertIn(self.key(2000), self.state, "活进程那条必须留下")
        self.assertNotIn(se.proc_state_key(5555, 3000), self.state)
        self.assertNotIn(str(6666), self.state)

    def test_prune_still_deletes_legacy_and_garbage(self):
        self.state[str(PID)] = snap(name="game.exe", start=2000)
        self.state["not-a-key"] = snap()
        out = self._prune([PID + 1])
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(int(out.get("pruned", 0)), 2,
                         "旧键与解不出 pid 的键仍然按原判定回收")


class TestOnDiskLegacyFile(StalenessCase):
    """拿**真的 JSON 文件**验一遍旧形状读得到（不是只在内存 dict 里演）。

    为什么还要这一层：`StalenessCase` 把 `_load_state/_save_state` 换成内存桩，
    于是"键形状"从来没有穿过真正的序列化边界。ISS-089 承诺的是
    "**重启后**仍能恢复"——重启读的就是磁盘上那份字节。
    写进 `tempfile.mkdtemp()` 并把 `engine._STATE_PATH` 指过去（同
    `tests/verify_live_sched_*.py` 的做法），**绝不碰用户目录里那份**。
    """

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path

        super().setUp()
        self.json = json
        self.dir = Path(tempfile.mkdtemp(prefix='jin_sched_state_test_'))
        self.path = self.dir / 'sched_state.json'

    def tearDown(self):
        import shutil

        shutil.rmtree(str(self.dir), ignore_errors=True)
        super().tearDown()

    def write_legacy_file(self, payload):
        self.path.write_text(self.json.dumps(payload, ensure_ascii=False),
                             encoding='utf-8')

    @contextlib.contextmanager
    def point_store_at_file(self):
        """把 `_STATE_PATH` **和** `_STATE_DIR` 一起指进临时目录。

        只指文件的话，`_save_state()` 里那句 `os.makedirs(_STATE_DIR, exist_ok=True)`
        仍然作用在真实用户目录上 —— 那是本仓"测试不许碰用户数据"的同一族越界（ISS-038）。
        """
        with mock.patch.object(se, '_STATE_PATH', str(self.path)), \
                mock.patch.object(se, '_STATE_DIR', str(self.dir)):
            yield

    def test_legacy_bytes_are_readable_and_migratable(self):
        self.write_legacy_file({str(PID): {
            "ts": 1, "name": "game.exe", "priority": 0x20, "affinity": 0xAB,
            "io": None, "memory": None}})          # 注意：没有 start 字段
        with self.point_store_at_file(), \
                mock.patch.object(se, "_process_name", return_value="game.exe"), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: 2000):
            self.assertIsNotNone(se.saved(PID), "磁盘上的 ISS-089 时期条目读不到 = 食言")
            rows = se.tracked()
        self.assertEqual(rows[0]["pid"], PID)
        self.assertEqual(rows[0]["key_shape"], "pid")
        self.assertNotIn("start", rows[0], "没有就是没有，读取侧不许伪造")

    def test_real_file_round_trip_after_migration(self):
        """迁移真的写进字节里：文件重新读一遍，旧键消失、新键带着同一个原值。"""
        legacy = {str(PID): {"ts": 7, "name": "game.exe", "priority": 0x20,
                             "affinity": 0xAB, "io": 2, "memory": 5}}
        self.write_legacy_file(legacy)
        with self.point_store_at_file(), \
                mock.patch.object(se, "_process_name", return_value="game.exe"), \
                mock.patch.object(se, "_process_start_time",
                                  side_effect=lambda pid: 2000):
            data = se._load_state()
            key = se.proc_state_key(PID, 2000)
            data[key] = dict(data[str(PID)])            # 与 apply 的搬运动作同形
            data.pop(str(PID), None)
            self.assertTrue(se._save_state(data))
            re_read = self.json.loads(self.path.read_text(encoding="utf-8"))
            entry = se.saved(PID)
        self.assertEqual(list(re_read), [key], "字节层面必须只剩实例级键")
        self.assertEqual(entry["affinity"], 0xAB, "穿过 json 之后原值不能变")
        self.assertEqual(entry["ts"], 7)

    def test_prune_against_real_file_keeps_live_composite(self):
        key = se.proc_state_key(PID, 2000)
        self.write_legacy_file({key: {"ts": 1, "name": "game.exe", "start": 2000,
                                      "priority": 0x20}})
        rows = [dict(pid=p, name="x") for p in [PID] + list(range(9000, 9030))]
        with self.point_store_at_file():
            out = se.prune_dead(processes=rows)
            still = se._load_state()
        self.assertTrue(out.get("noop"), "活进程的复合键没什么可删，必须报 noop 而不是删成")
        self.assertIn(key, still)


class TestSingleCaliberAcrossCallSites(unittest.TestCase):
    """「这条快照还属于当前实例吗」全仓只许有一份判定。

    三条实现各写各的 ⇒ 早晚对同一个 pid 给出相反结论（ISS-087 就是这么撞出来的：
    一个文件用 max(EfficiencyClass) 另一个用 min）。这里用 AST 而不是 grep，
    因为「文字出现在文件里」证明不了它被**调用**了。
    """

    @staticmethod
    def _tree(module):
        import ast

        with open(module, encoding="utf-8") as fh:
            return ast.parse(fh.read())

    @classmethod
    def _calls_in(cls, module, func_name, target, hops=2):
        """`func_name` 是否（直接或经**同一文件内**的辅助函数，最多 `hops` 跳）调用 `target`。

        为什么要跟着调用图走：ISS-172 把"这条记录属于哪个实例"收成了
        `_entries_for_pid()` **一个**出处，`apply` 因此不再亲手调 `snapshot_is_stale`。
        判据若只认字面直接调用，就会把"收得更紧"报成"判据丢了"（假红），
        下一个人为了绿会把判定重新抄回 apply 里 —— 那才是这条规矩真正的死法。

        **跳数有限制、且只在本文件内解析**：跨模块随便追下去等于"任何函数都算调用过"，
        断言会失去牙齿。反证（`tmp_key_mutations.py`）：把 `_entries_for_pid` 里那次调用
        删掉 ⇒ 本条必须红；只删 `apply` 里对 `_entries_for_pid` 的调用 ⇒ 也必须红。
        """
        import ast

        tree = cls._tree(module)
        calls = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                names = set()
                for call in ast.walk(node):
                    if isinstance(call, ast.Call):
                        names.add(getattr(call.func, "id",
                                          getattr(call.func, "attr", "")))
                calls[node.name] = names
        seen = {func_name}
        frontier = {func_name}
        for _ in range(hops + 1):
            if target in frontier:
                return True
            nxt = set()
            for fname in frontier:
                for callee in calls.get(fname, set()):
                    if callee not in seen:
                        seen.add(callee)
                        nxt.add(callee)
            frontier = nxt
            if not frontier:
                return False
        return False

    def test_apply_restore_and_exit_targets_all_call_it(self):
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.abspath(os.path.join(here, "..", ".."))
        eng = os.path.join(root, "chudong_toolbox", "modules", "sched", "engine.py")
        enf = os.path.join(root, "chudong_toolbox", "modules", "sched", "enforce.py")
        self.assertTrue(self._calls_in(eng, "apply", "snapshot_is_stale"),
                        "engine.apply 不再判陈旧 ⇒ pid 复用时会把死者的原值当成新实例的原值")
        self.assertTrue(self._calls_in(eng, "restore", "snapshot_is_stale"),
                        "engine.restore 不判 ⇒ 会把陌生进程的原值写到活进程上")
        self.assertTrue(self._calls_in(enf, "exit_targets", "snapshot_is_stale"),
                        "退出侧自己另写一份判定 ⇒ 三处口径会分叉")

    def test_no_second_copy_of_the_rule_exists(self):
        """全仓不许出现第二份实现（哪怕它此刻恰好等价）。"""
        import ast

        root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                            "..", ".."))
        hits = []
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, "chudong_toolbox")):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dirpath, fn)
                for node in ast.walk(self._tree(path)):
                    if isinstance(node, ast.FunctionDef) and node.name == "snapshot_is_stale":
                        hits.append(os.path.relpath(path, root))
        self.assertEqual(len(hits), 1, "定义出现了 %d 次：%s" % (len(hits), hits))


if __name__ == "__main__":
    unittest.main(verbosity=2)
