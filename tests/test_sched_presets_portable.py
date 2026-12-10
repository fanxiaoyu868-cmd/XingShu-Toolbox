# -*- coding: utf-8 -*-
r"""预设从「存编号」改成「存意图」之后的判据（S2）。

这一层要防的失效有两种，方向相反，所以两边都要钉：

**A. 变宽松的方向 —— 换机静默绑错核（ISS-085）。**
`logical` 是组内编号，同一份「CPU 0-3」在 8 核与 32 核机器上指向完全不同的东西。
今天靠"指纹不符就整条拒载"挡住。S2 引入重编译之后，这道闸**只在意图自洽重放通过时**
才允许放宽，而且放宽的只是"编号从哪来"，不是"要不要问机器"。

**B. 变保守的方向 —— 迁移/包装时把证据抹掉。**
迁移一条只有编号的旧条目要用当前拓扑当"存档拓扑快照"。如果此刻已经换了机器，
这一步会把存档机器的证据替换成当前机器 ⇒ **自洽重放退化成自证**
（拿当前拓扑算一遍，再和当前拓扑算出的结果比，永远一致），护栏从此恒真。
所以迁移只接受"存档指纹 == 当前指纹"的条目，其余保持旧格式并照旧拒载。
这条是本文件最重的一判（`TestMigrationKeepsEvidence`）。

包装只做无损那一种：`explicit`（钉死编号）+ `portable=False`。
从编号反推开关是**拟合不是还原** —— 本机这类「LP0-15」既可能是"每物理核留一个"
也可能是"就要这 16 个编号"，两种解释都能对上存档编号，而它们在另一台机器上给出
完全不同的集合。挑一个当用户的意图就是编造（`test_包装不许把编号猜成开关` 钉住这一点）。

夹具把 `cpu_vendor` / `ccd_groups` 打桩成固定值，所以断言与跑测试的这台机器无关。
"""
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import compiler as C  # noqa: E402
from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402
from chudong_toolbox.modules.sched import presets as P  # noqa: E402


def make_threads(count: int, group: int = 0, eff: int = 0, start: int = 0) -> list[dict]:
    """手写一份 `cpu_threads()` 形状的数据（每两个相邻编号一个物理核）。"""
    return [{"cpu_set_id": 256 * (group + 1) + start + i, "group": group,
             "logical": start + i, "core": (start + i) // 2, "efficiency": eff,
             "physical_index": (start + i) // 2, "thread_index": (start + i) % 2,
             "is_hyperthread": (start + i) % 2 == 1} for i in range(count)]


class _Case(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path as _P

        self.dir = str(_P(tempfile.mkdtemp(prefix="jin_intent_test_")))
        self.keep = (P._PRESETS_DIR, P._PRESETS_PATH)
        P._PRESETS_DIR = self.dir
        P._PRESETS_PATH = os.path.join(self.dir, "sched_presets.json")
        # 厂商与 L3 分组按固定值给：否则断言会随跑测试的机器变（本机是 AMD + 两个 CCD）
        self.patches = [
            mock.patch.object(sched_engine, "cpu_vendor", lambda: "AMD"),
            mock.patch.object(sched_engine, "ccd_groups", lambda: []),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])
        self.eight = make_threads(8)
        self.twelve = make_threads(12)

    def tearDown(self):
        P._PRESETS_DIR, P._PRESETS_PATH = self.keep
        for name in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, name))
        os.rmdir(self.dir)

    def _entry(self, name="A"):
        found = [e for e in P.list_presets() if e["name"] == name]
        self.assertEqual(len(found), 1, f"应当恰好有一条 {name}：{found}")
        return found[0]

    def _raw(self):
        import json
        with open(P._PRESETS_PATH, encoding="utf-8") as fh:
            return json.load(fh)

    def _write_raw(self, data):
        import json
        with open(P._PRESETS_PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)


# ------------------------------------------------------------------ A 方向：可移植


class TestPortableIntent(_Case):
    def test_按编号存的是钉死意图且不可移植(self):
        out = P.save_preset("A", logicals=[0, 1, 2, 3], threads=self.eight)
        self.assertTrue(out["ok"], out["msg"])
        entry = self._entry()
        self.assertEqual(entry["intent"]["explicit"], [0, 1, 2, 3])
        self.assertEqual(entry["intent"]["flags"], [])
        self.assertFalse(entry["intent"]["portable"],
                         "按编号存的预设天生不可移植，声称可移植就是编造意图")
        self.assertEqual(entry["derived_by"], "explicit")
        self.assertIn("钉的是编号", out["msg"])

    def test_按开关存的是可移植意图(self):
        it = C.Intent(name="A", flags=("drop_smt_sibling",), priority=128)
        out = P.save_preset("A", intent=it, threads=self.eight)
        self.assertTrue(out["ok"], out["msg"])
        entry = self._entry()
        self.assertEqual(entry["intent"]["flags"], ["drop_smt_sibling"])
        self.assertTrue(entry["intent"]["portable"])
        # make_threads 的形状是 core = logical//2 ⇒ 每核两个线程 (0,1)(2,3)(4,5)(6,7)，
        # "每核留编号小的那个"就是 [0, 2, 4, 6]，不是 [0, 1, 2, 3]
        self.assertEqual(entry["compiled"]["logicals"], [0, 2, 4, 6])
        # 档位存在意图里（一条账本），条目顶层那份是同一份的副本
        self.assertEqual(entry["priority"], 128)
        self.assertEqual(entry["intent"]["priority"], 128)

    def test_换机可移植意图重编译成新机器的编号(self):
        P.save_preset("A", intent=C.Intent(name="A", flags=("drop_smt_sibling",)),
                      threads=self.eight)
        out = P.resolve("A", self.twelve)
        self.assertTrue(out["ok"], out["msg"])
        self.assertTrue(out["recompiled"])
        self.assertEqual(out["logicals"], [0, 2, 4, 6, 8, 10],
                         "12 线程 6 个核 ⇒ 每核一个应当重编译成 6 个编号（编号小的那个）")
        self.assertIn("重编译", out["msg"])

    def test_重编译不是照抄存档编号(self):
        """反向对照（这条功能的牙）：换机路径必须**给出不同的集合**，
        而不是把"重编译"写在消息里却返回旧编号。"""
        P.save_preset("A", intent=C.Intent(name="A", flags=("avoid_lead_core",)),
                      threads=self.eight)
        out = P.resolve("A", self.twelve)
        self.assertTrue(out["ok"], out["msg"])
        self.assertNotIn(0, out["logicals"])
        self.assertEqual(len(out["logicals"]), 11, "12 个线程减拓扑首线程应当剩 11 个")
        self.assertEqual(out["logicals"], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])

    def test_换机但不可移植时仍然整条拒载(self):
        P.save_preset("A", logicals=[0, 1, 2, 3], threads=self.eight)
        out = P.resolve("A", self.twelve)
        self.assertFalse(out["ok"])
        self.assertIn("逻辑线程数 8→12", out["msg"])
        self.assertIn("钉的是编号", out["msg"])
        self.assertIn("ISS-085", out["msg"], "拒绝的理由要指出绑错核这件事")

    def test_自洽重放不过就拒载(self):
        """存档编号被改过一个 ⇒ 意图与结果不再配套 ⇒ 不许换机重编译。"""
        P.save_preset("A", intent=C.Intent(name="A", flags=("drop_smt_sibling",)),
                      threads=self.eight)
        data = self._raw()
        data["presets"]["A"]["logicals"] = [0, 1, 2]
        self._write_raw(data)
        out = P.resolve("A", self.twelve)
        self.assertFalse(out["ok"])
        self.assertIn("不自洽", out["msg"])

    def test_重编译在本机编不出时拒而不是退回旧编号(self):
        """可移植意图遇到"这台机器根本给不出答案"时必须拒，
        **不许**悄悄退回存档编号照套（那正是 ISS-085 的形状）。"""
        P.save_preset("A", intent=C.Intent(name="A", explicit=(7, 11), portable=True),
                      threads=self.twelve)
        out = P.resolve("A", self.eight)       # 7 与 11 里有一个不在 8 线程机器上
        self.assertFalse(out["ok"])
        self.assertIn("重编译失败", out["msg"])
        self.assertIn("explicit_cores_not_in_topology", out["msg"])


# ------------------------------------------------------------------ B 方向：迁移


class TestMigrationKeepsEvidence(_Case):
    V1 = {
        "presets": {
            "老方案": {"logicals": [0, 1, 2, 3], "priority": 128, "io": None,
                       "memory": None, "fp": {"vendor": "AMD", "logical": 8, "groups": 1,
                                              "classes": {"0": 8}, "ccds": []},
                       "saved_at": 1},
        },
        "rules": {},
    }

    def test_包装只用无损那一种(self):
        self._write_raw(self.V1)
        out = P.migrate_to_intents(threads=self.eight)
        self.assertTrue(out["ok"], out["msg"])
        entry = self._entry("老方案")
        self.assertEqual(entry["intent"]["explicit"], [0, 1, 2, 3])
        self.assertFalse(entry["intent"]["portable"])
        self.assertEqual(entry["derived_by"], "v0-wrap")
        self.assertEqual(entry["saved_at"], 1, "原条目的时间戳不能被迁移改掉")
        self.assertEqual(entry["priority"], 128, "三档优先级必须原样带过去")

    def test_包装不许把编号猜成开关(self):
        """「LP0-3」在这份拓扑上**正好等于**「每物理核留一个」，仍然不许推成开关。

        推了就会在换机时给出一个看起来合理、其实没人要求的集合 ——
        而这条推断在数据里看不出来（`flags` 是猜的），所以判据只能钉"必须为空"。
        """
        self._write_raw(self.V1)
        P.migrate_to_intents(threads=self.eight)
        entry = self._entry("老方案")
        self.assertEqual(entry["intent"]["flags"], [],
                         "能从编号唯一对上某个开关 ≠ 用户要的就是那个开关")

    def test_存档指纹必须沿用旧的不是换成的(self):
        self._write_raw(self.V1)
        P.migrate_to_intents(threads=self.eight)
        self.assertEqual(self._entry("老方案")["fp"]["logical"], 8)

    def test_换了机器时不迁移并保留旧格式(self):
        """**本文件最重要的一条**：用当前拓扑当"存档快照"会抹掉存档机器的证据，
        自洽重放随即退化成自证。所以指纹不符就不动它。"""
        self._write_raw(self.V1)
        out = P.migrate_to_intents(threads=self.twelve)
        self.assertFalse(out["migrated"], out["msg"])
        entry = self._entry("老方案")
        self.assertNotIn("intent", entry, "被硬包装了：指纹不符时应当原样留着")
        self.assertIn("老方案", out["kept"])
        # 而且行为不变：这条仍然在换机时被拒
        self.assertFalse(P.resolve("老方案", self.twelve)["ok"])

    def test_先落备份且原文件字节不变(self):
        self._write_raw(self.V1)
        before = open(P._PRESETS_PATH, "rb").read()
        out = P.migrate_to_intents(threads=self.eight)
        self.assertTrue(out["ok"], out["msg"])
        backup = out["backup"]
        self.assertTrue(os.path.isfile(backup))
        with open(backup, "rb") as fh:
            self.assertEqual(fh.read(), before, "备份必须是被迁移前的原样字节")
        self.assertNotEqual(open(P._PRESETS_PATH, "rb").read(), before)

    def test_写失败时磁盘上还是原来那份(self):
        self._write_raw(self.V1)
        before = open(P._PRESETS_PATH, "rb").read()
        with mock.patch.object(P, "_save", return_value=False):
            out = P.migrate_to_intents(threads=self.eight)
        self.assertFalse(out["ok"])
        self.assertIn("落盘", out["msg"])
        self.assertEqual(open(P._PRESETS_PATH, "rb").read(), before,
                         "迁移失败必须整批放弃，不留半 v2 半 v1")

    def test_备份写不成就不碰原文件(self):
        """用"备份路径上站着一个目录"制造写失败。

        不用 `mock.patch(builtins.open)`：那会把迁移**第一步的读盘**也打断，
        测到的是"读不到文件"而不是"备份写不成"（第一版就是这样，报的是 TypeError）。
        """
        self._write_raw(self.V1)
        before = open(P._PRESETS_PATH, "rb").read()
        os.mkdir(P._PRESETS_PATH + ".bak")
        try:
            out = P.migrate_to_intents(threads=self.eight)
            self.assertFalse(out["ok"])
            self.assertIn("备份", out["msg"])
            self.assertEqual(open(P._PRESETS_PATH, "rb").read(), before,
                             "备份失败时原文件必须一个字节都没动")
            self.assertNotIn("intent", self._entry("老方案"), "没落盘就不该出现 v2 条目")
        finally:
            os.rmdir(P._PRESETS_PATH + ".bak")

    def test_再跑一次是空操作(self):
        self._write_raw(self.V1)
        first = P.migrate_to_intents(threads=self.eight)
        self.assertTrue(first["ok"], first["msg"])
        second = P.migrate_to_intents(threads=self.eight)
        self.assertFalse(second["ok"], "没有待迁移条目应当走 skipped（ok=False）而不是假装成功")
        self.assertIn("没有待迁移", second["msg"])
        self.assertEqual(len(P.list_presets()), 1, "重复迁移不许造出第二条")

    def test_存档编号本身就编不出自己时不硬包(self):
        self._write_raw({"presets": {"坏条目": {"logicals": [0, 77], "fp": {
            "vendor": "AMD", "logical": 8, "groups": 1, "classes": {"0": 8}, "ccds": []}}},
            "rules": {}})
        out = P.migrate_to_intents(threads=self.eight)
        self.assertFalse(out["migrated"], out["msg"])
        self.assertIn("坏条目", out["kept"])


# ---------------------------------------------------------------- 保存阶段的拒


class TestSaveRefusals(_Case):
    def test_本机编不出结果的意图不许存(self):
        """存一条僵尸预设 = 让规则/界面以后挂着一个永远不动的东西（ISS-050）。"""
        it = C.Intent(name="A", flags=("single_l3",), portable=True)
        out = P.save_preset("A", intent=it, threads=self.eight)
        self.assertFalse(out["ok"])
        self.assertIn("编不出结果", out["msg"])
        self.assertEqual(P.list_presets(), [], "被拒的写入不该留下任何东西")

    def test_档位两个来源同时给时拒绝(self):
        it = C.Intent(name="A", flags=("drop_smt_sibling",), priority=128)
        out = P.save_preset("A", intent=it, priority=32, threads=self.eight)
        self.assertFalse(out["ok"])
        self.assertIn("以意图里的为准", out["msg"])

    def test_什么都不选不构成方案(self):
        self.assertFalse(P.save_preset("A", threads=self.eight)["ok"])
        self.assertFalse(P.save_preset("A", logicals=[], threads=self.eight)["ok"])

    def test_编号不在本机时拒且点名(self):
        out = P.save_preset("A", logicals=[0, 99], threads=self.eight)
        self.assertFalse(out["ok"])
        self.assertIn("99", out["msg"])

    def test_意图往返无损(self):
        it = C.Intent(name="A", flags=("drop_smt_sibling", "avoid_lead_core"),
                      max_cores=3, anchors=(6, 2), priority=128, io=1, memory=5,
                      portable=True)
        P.save_preset("A", intent=it, threads=self.twelve)
        back = P.intent_of(self._entry("A"))
        self.assertEqual(back, it)


if __name__ == "__main__":
    unittest.main(verbosity=2)
