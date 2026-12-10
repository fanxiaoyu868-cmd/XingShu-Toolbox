# -*- coding: utf-8 -*-
"""ISS-151 出路的预制判据：`classify_exit` 纯函数单测 + 门禁汇总形状核对。

ISS-151 写明「两条出路都要人拍板」——本测试只钉**判定逻辑本身**（不依赖 flake
复现，ISS-151 实测复现率 3/5，没法在测试里稳定制造崩溃进程）。拍板记录落在
`ISSUES.md` 的 ISS-151 行（选了出路②，出路①根因未查）。
本文件头部原来写着「评审材料见 …-iss151-flake-accounting.md」，那份在 `docs/patches/`
下的文档**从未被写出**（2026-10-18 接手时该目录里只有 ISS-127 那两个文件），留着就是
一句引不到任何东西的承诺，故改指台账行。⚠ 这里刻意不把目录与文件名连写成一条完整
路径：`verify_ledger_consistency` 4b 会把 `docs/patches/` 开头的串当**活引用**判存在，
而墓碑（"这个名字底下没有东西"）不是引用——判据分不出两者，写法上让步即可，别去放宽判据。

钉的点：
* 豁免桶是**具名 + 具 rc 值 + 末行 OK** 三要素：只有登记过的那个文件、
  以登记过的那个 rc 退出、且 unittest 末行是 `OK`，才算 flake
  （接手时实现只比了 rc 值 ⇒ 任何文件同码退出都会**冒名**被判成已知 flake，
  `test_other_file_with_same_rc_is_not_flake` 就是钉这一条的）；
* 末行不是 OK / rc 值不匹配 / 别的文件 / 空输出 ⇒ 一律 fail（**恒真免检进不来**）；
* **键形必须与扫描面一致**（`TestKeyShape`）：登记册按裸文件名记账，`SUITES` 交出来的是
  `tests/x.py` —— 接手时实现直接 `.get(rel)`，于是真 flake 在生产路径上永远进不了桶，
  而本文件其余用例喂的都是裸文件名 ⇒ **全绿掩盖了一个死桶**。这条最值钱；
* flake 语义是「红得可读」而不是「算通过」—— 这个决定落在 `tally_exit` 上并单独有测试，
  因为只测 `classify_exit` 的话，`main()` 里把 `ok = verdict == "ok"` 改成
  `!= "fail"` 就没人抓得到（声明了却没接到执行路径上）。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

import verify_tests_isolated as V  # noqa: E402


class TestClassifyExit(unittest.TestCase):
    def test_zero_rc_is_ok(self):
        self.assertEqual(V.classify_exit("a.py", 0, "OK")[0], "ok")
        self.assertEqual(V.classify_exit("a.py", 0, "Ran 9 tests ... OK")[0], "ok")

    def test_registered_shape_is_flake(self):
        """ISS-151 实测形状：**登记的那个文件** + 登记的 rc 值 + 末行 OK。"""
        verdict, detail = V.classify_exit("test_exit_chain.py", 0xC0000409, "OK")
        self.assertEqual(verdict, "flake")
        self.assertIn("ISS-151", detail)
        self.assertIn("仍按失败计", detail)

    def test_other_file_with_same_rc_is_not_flake(self):
        """接手时修掉的**真 bug**：桶号称"具名 + 具值"，实现却只比 rc 值 ——
        于是任何文件以 0xC0000409 退出都会被判成已知 flake，还冒名报成
        `test_exit_chain.py`。摘掉名字这一半匹配，这条必须先红。"""
        verdict, detail = V.classify_exit("test_somebody_else.py", 0xC0000409, "OK")
        self.assertEqual(verdict, "fail")
        self.assertNotIn("test_exit_chain.py", detail)

    def test_last_line_not_ok_is_not_flake(self):
        """断言真的失败了 ⇒ 不是 flake，不许借桶脱身。"""
        self.assertEqual(
            V.classify_exit("test_exit_chain.py", 0xC0000409,
                            "FAILED (failures=1)")[0], "fail")

    def test_unregistered_rc_is_not_flake(self):
        """新 rc 值进不了桶（豁免桶不是 rc≠0 一律放行）。"""
        self.assertEqual(V.classify_exit("test_exit_chain.py", 0xC0000005, "OK")[0],
                         "fail")
        self.assertEqual(V.classify_exit("test_exit_chain.py", 1, "OK")[0], "fail")

    def test_empty_output_is_not_flake(self):
        self.assertEqual(V.classify_exit("test_exit_chain.py", 0xC0000409, "")[0],
                         "fail")

    def test_registry_is_named_and_valued(self):
        """登记册必须具名+具值——空册或空值等于把判据作废。"""
        self.assertTrue(V.KNOWN_FASTFAIL, "登记册为空 ⇒ 没有任何形状可被判 flake")
        for rel, rc in V.KNOWN_FASTFAIL.items():
            self.assertIsInstance(rc, int)
            self.assertNotEqual(rc, 0, "登记值 0 = 把正常退出也圈进桶")
            self.assertTrue(rel.endswith(".py"))


class TestFlakeStillFails(unittest.TestCase):
    """拍板的那个决定（「flake 仍算失败」）必须落在**被测试的执行路径**上。

    只测 `classify_exit` 不够：桶分对了，`main()` 那边写成 `ok = verdict != "fail"`
    也一样全绿 —— 那正是豁免桶变成放行桶的改法。
    """

    def test_flake_counts_as_failure_and_is_counted(self):
        hits: dict = {}
        ok, extra = V.tally_exit("test_exit_chain.py", 0xC0000409, "OK", hits)
        self.assertFalse(ok, "flake 被判成通过 ⇒ 豁免桶变成了放行桶")
        self.assertEqual(hits.get("test_exit_chain.py"), 1)
        self.assertIn("仍按失败计", extra)

    def test_clean_pass_is_not_counted_as_flake(self):
        hits: dict = {}
        ok, _extra = V.tally_exit("test_exit_chain.py", 0, "OK", hits)
        self.assertTrue(ok)
        self.assertEqual(hits, {}, "rc=0 也被记进 flake 册 ⇒ 计数没有意义")

    def test_real_failure_does_not_enter_bucket(self):
        hits: dict = {}
        ok, _extra = V.tally_exit("test_exit_chain.py", 0xC0000409,
                                 "FAILED (failures=1)", hits)
        self.assertFalse(ok)
        self.assertEqual(hits, {}, "末行不是 OK 却进了桶 ⇒ 桶在替真失败脱身")

    def test_other_file_same_rc_fails_without_counting(self):
        hits: dict = {}
        ok, _extra = V.tally_exit("test_somebody_else.py", 0xC0000409, "OK", hits)
        self.assertFalse(ok)
        self.assertEqual(hits, {}, "别的文件的崩溃被算成登记文件的 flake")


class TestKeyShape(unittest.TestCase):
    """登记册的键形必须与**扫描面交出来的**那个一致 —— 接手时真正错的地方。

    `SUITES` 交出 `tests/test_exit_chain.py`，登记册记的是裸文件名
    `test_exit_chain.py`。上一版直接 `.get(rel)` ⇒ 实跑路径永远查不到，真 flake
    照样判 `fail`，桶是死的；而上面那些测试喂的是裸文件名，**全绿**。
    "单测绿"与"生产能命中那条分支"是两件事，这里把后者钉成判据。
    """

    def test_registered_file_hits_when_scanned_by_path(self):
        """生产喂进来的形状是带目录的 ⇒ 必须照样判成 flake（这条能抓住死桶）。"""
        verdict, detail = V.classify_exit("tests/test_exit_chain.py", 0xC0000409, "OK")
        self.assertEqual(verdict, "flake",
                         "登记了却查不到 ⇒ 豁免桶在生产路径上是死的")
        self.assertIn("ISS-151", detail)

    def test_hits_are_keyed_by_normalized_name(self):
        """计数键必须归一化，否则提醒循环（按裸名比对）永远看不见命中。"""
        hits: dict = {}
        V.tally_exit("tests/test_exit_chain.py", 0xC0000409, "OK", hits)
        self.assertEqual(hits.get("test_exit_chain.py"), 1,
                         "计数键留着目录 ⇒ 汇总与自清提醒两头对不上")

    def test_every_registered_name_is_reachable_in_scan(self):
        """登记册自证：每项都必须真在射程里（文件改名/删了就成死登记）。"""
        in_range = {V.suite_key(s) for s in V.SUITES}
        self.assertTrue(in_range, "射程为空 ⇒ 本判据形同虚设")
        for rel in V.KNOWN_FASTFAIL:
            self.assertIn(rel, in_range,
                          f"{rel} 已不在射程内：这条登记没人能命中，请清掉")

    def test_suite_key_accepts_both_shapes(self):
        self.assertEqual(V.suite_key("tests/test_exit_chain.py"), "test_exit_chain.py")
        self.assertEqual(V.suite_key("test_exit_chain.py"), "test_exit_chain.py")
        self.assertEqual(V.suite_key(r"tests\test_exit_chain.py"), "test_exit_chain.py")
        # 反向对照：裸名与路径归一到同一个键，别"两边各认一种"
        self.assertEqual(V.suite_key("tests/a.py"), V.suite_key("a.py"))


if __name__ == "__main__":
    unittest.main()
