# -*- coding: utf-8 -*-
"""收藏迁移的判据（ISS-204）：升级不丢收藏，且绝不制造死按钮。

本文件**不建 QApplication**（同 `test_simple_mode.py`：建 Qt 的测试是 ISS-151 的
假红载体）。规则层是 `core/favorites.py` 的纯函数，窗口层只做接线锁。
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import favorites  # noqa: E402

VALID = {"总览", "首页总览", "显卡与游戏", "电源与调度", "网络加速", "系统与去臃肿", "清理与大文件", "设置与装机"}
APP_PY = Path(BASE) / "core" / "app.py"
FRAMEWORK_PY = Path(HERE) / "test_framework.py"


class TestMigration(unittest.TestCase):
    def test_legacy_title_is_migrated(self):
        got, notes = favorites.migrate_favorites(["显卡色彩"], VALID)
        self.assertEqual(got, ["显卡与游戏"])
        self.assertIn("显卡色彩 → 显卡与游戏", notes)

    def test_valid_titles_are_untouched(self):
        src = ["总览", "系统与去臃肿"]
        got, notes = favorites.migrate_favorites(src, VALID)
        self.assertEqual(got, src)
        self.assertEqual(notes, [], "阳性：不该迁移的东西不许报迁移")

    def test_unknown_title_is_dropped(self):
        got, _ = favorites.migrate_favorites(["幽灵页", "总览"], VALID)
        self.assertEqual(got, ["总览"], "彻底失效的标题仍按旧行为丢弃")

    def test_mapping_collision_is_deduplicated(self):
        got, _ = favorites.migrate_favorites(["显卡色彩", "显卡与游戏"], VALID)
        self.assertEqual(got, ["显卡与游戏"], "映射撞车不能出现两个同名快捷入口")

    def test_target_must_be_a_live_page(self):
        got, _ = favorites.migrate_favorites(["显卡色彩"], {"总览"})
        self.assertEqual(got, [], "映射目标已不存在时必须丢弃，不许造死按钮")

    def test_order_is_stable(self):
        got, _ = favorites.migrate_favorites(["总览", "显卡色彩", "设置"], VALID)
        self.assertEqual(got, ["总览", "显卡与游戏", "设置与装机"])


class TestRemovedPagesAreCovered(unittest.TestCase):
    """反向锁：将来再删/并页却忘记登记迁移，这条会红。

    清单取自 `test_framework.py::REMOVED_PAGES_AFTER_20261004`（唯一真相，不抄第二份）。
    """

    def _removed_titles(self) -> list[str]:
        tree = ast.parse(FRAMEWORK_PY.read_text(encoding="utf-8"))
        for node in tree.body:
            if (isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name)
                            and t.id == "REMOVED_PAGES_AFTER_20261004"
                            for t in node.targets)):
                return [item[0] for item in ast.literal_eval(node.value)]
        self.fail("找不到 REMOVED_PAGES_AFTER_20261004，清单改名请同步本判据")

    def test_every_removed_page_has_a_mapping(self):
        removed = self._removed_titles()
        self.assertTrue(removed, "清单为空 ⇒ 这条判据会恒真空转")
        missing = [t for t in removed if t not in favorites.LEGACY_TITLE_MAP]
        self.assertEqual(missing, [], f"这些被删页没有收藏迁移：{missing}")

    def test_mapping_is_only_for_actually_removed_titles(self):
        """反向对照：映射表不许塞一个仍然存在的页（会把活收藏改错）。"""
        src = FRAMEWORK_PY.read_text(encoding="utf-8")
        for old in favorites.LEGACY_TITLE_MAP:
            self.assertIn(repr(old), src,
                          f"{old} 不在被删页清单里，映射表可能过期")


def app_call_count(src: str) -> int:
    tree = ast.parse(src)
    return sum(1 for n in ast.walk(tree)
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
               and n.func.id == "migrate_favorites")


class TestWiring(unittest.TestCase):
    def setUp(self):
        self.src = APP_PY.read_text(encoding="utf-8")

    def test_both_sites_call_migration(self):
        self.assertGreaterEqual(app_call_count(self.src), 2,
                                "启动写回与 _render_quick 容错两处都要接线")

    def test_old_silent_filter_did_not_come_back(self):
        self.assertNotIn("[t for t in get_favorites() if t in self._nav_titles]",
                         self.src, "静默丢弃旧收藏的旧写法回流")

    def test_wiring_lock_has_teeth(self):
        """变异反证：删掉 _render_quick 那处调用，接线锁必须转红。"""
        mutant = self.src.replace(
            "filtered, _ = migrate_favorites(get_favorites(), self._nav_titles)",
            "filtered = [t for t in get_favorites() if t in self._nav_titles]")
        self.assertNotEqual(mutant, self.src)
        self.assertGreaterEqual(app_call_count(self.src), 2)
        self.assertEqual(app_call_count(mutant), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
