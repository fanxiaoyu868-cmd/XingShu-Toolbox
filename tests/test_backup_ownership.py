"""备份键归属表（ISS-076）的单测：表可用、三态判定、以及"判不了 ≠ 全是孤儿"。

与门禁的分工：`verify_backup_key_ownership.py` 负责"表和代码双向一致"（静态、
从源码重新派生）；本文件负责**运行时语义**——冻结产物里没有 `.py` 可派生，
只有这张表 + `all_defs()`，所以那三条态度的分支必须在这里被钉住。

夹具里不放真实备份文件：只用键名字符串，读盘的部分归 `test_rollback_report.py`。
"""
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules import backup_ownership as BO  # noqa: E402


class TestTable(unittest.TestCase):
    def test_alias_key_is_in_the_table(self):
        """`audio_duck` 就是把我骗了的那个键：卡片 id 是 `audio_ducking`，
        备份键却是由 `_apply("audio_duck", ...)` 传进去的别名。
        表里必须有它，否则拿表去对账又会重演一次"17 个假孤儿"。"""
        self.assertIn("audio_duck", BO.literal_keys())
        self.assertEqual(BO.owner_of("audio_duck"), "modules/audio/engine.py")

    def test_owner_of_distinguishes_literal_from_def_id(self):
        self.assertEqual(BO.owner_of("timer"), "modules/tweaks/rt/_game.py")
        # 键名即卡片 id 的那批不在表里，owner_of 要答"来自 TweakDef id"而不是某个文件
        self.assertEqual(BO.owner_of("no_such_key_at_all"), "TweakDef id")

    def test_owned_keys_covers_literal_and_def_ids(self):
        owned = BO.owned_keys()
        self.assertTrue(BO.literal_keys() <= owned)
        self.assertGreater(len(owned), len(BO.literal_keys()),
                           "def id 侧必须真的并进来，否则表就是空转")

    def test_table_is_not_a_copy_of_the_def_ids(self):
        """两个集合有交集但不互相包含 ⇒ 证明"只看 def id"必然得出假结论。"""
        from chudong_toolbox.modules.profiles.engine import all_defs

        ids = {d.id for d in all_defs()}
        only_table = BO.literal_keys() - ids
        only_ids = ids - BO.literal_keys()
        self.assertTrue(only_table, "表里全是 def id 的话这张表没有意义")
        self.assertTrue(only_ids)
        self.assertTrue(BO.literal_keys() & ids, "完全不相交说明我对错了体系")


class TestUnownedOrUnknown(unittest.TestCase):
    def test_all_owned_returns_empty_list_not_none(self):
        unowned, note = BO.unowned_or_unknown(["audio_duck", "timer"])
        self.assertEqual(unowned, [])
        self.assertIn("有主键", note)

    def test_orphan_is_listed_and_sorted(self):
        unowned, _ = BO.unowned_or_unknown(["zz_orphan", "audio_duck", "aa_orphan"])
        self.assertEqual(unowned, ["aa_orphan", "zz_orphan"])

    def test_empty_input_is_all_owned(self):
        """空清单不触发归属读取（磁盘上没键就没有可问的东西）。"""
        unowned, _ = BO.unowned_or_unknown([])
        self.assertEqual(unowned, [])

    def test_unavailable_raises_instead_of_returning_empty(self):
        """`owned_keys()` 拿不到卡片清单时抛异常：返回空列表是一个**结论**
        （"全都有人负责"），而事实是我们不知道（ISS-059 同一条纪律）。"""
        from unittest import mock

        with mock.patch("chudong_toolbox.modules.profiles.engine.all_defs",
                        side_effect=RuntimeError("registry 坏了")):
            with self.assertRaises(BO.OwnershipUnavailable):
                BO.owned_keys()

    def test_empty_def_list_is_unavailable_not_partial(self):
        from unittest import mock

        with mock.patch("chudong_toolbox.modules.profiles.engine.all_defs",
                        return_value=[]):
            with self.assertRaises(BO.OwnershipUnavailable):
                BO.owned_keys()

    def test_unavailable_becomes_none_not_a_orphan_list(self):
        """上层拿到的是 `(None, 说明)`：None = 无法判定，[] = 确实没有孤儿。"""
        from unittest import mock

        with mock.patch("chudong_toolbox.modules.backup_ownership.owned_keys",
                        side_effect=BO.OwnershipUnavailable("造一个断")):
            unowned, note = BO.unowned_or_unknown(["audio_duck"])
        self.assertIsNone(unowned)
        self.assertIn("无法判定", note)


class TestTableShape(unittest.TestCase):
    def test_paths_are_real_files(self):
        """表里写的是"产品文件相对路径"，路径写错 = 门禁将来指着一个不存在的文件认领归属。"""
        repo = BASE
        for path in BO.OWNERS:
            self.assertFalse(os.path.isabs(path), path)
            self.assertTrue(path.endswith(".py"), path)
            self.assertTrue(os.path.isfile(os.path.join(repo, "chudong_toolbox", path)),
                            f"表里的出处不存在：{path}")

    def test_keys_are_sorted_and_deduped_within_a_module(self):
        for path, group in BO.OWNERS.items():
            self.assertEqual(list(group), sorted(set(group)), f"{path} 的键没排序或有重复")

    def test_key_arg_index_has_the_txn_second_arg_rule(self):
        """run_txn_apply / run_txn_restore 的首参是 category，不是备份键——
        我第一版就是按首参取，于是把 `rt_game` 当成了键。"""
        self.assertEqual(BO.KEY_ARG_INDEX["run_txn_apply"], 1)
        self.assertEqual(BO.KEY_ARG_INDEX["run_txn_restore"], 1)
        self.assertEqual(BO.KEY_ARG_INDEX["backup_value"], 0)


if __name__ == "__main__":
    unittest.main()
