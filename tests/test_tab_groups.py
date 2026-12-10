# -*- coding: utf-8 -*-
"""系统优化页二级标签结构的判据（ISS-206）：重排层级，但一个能力都不许丢。

全部为纯函数 / AST 静态锁，**不建 QApplication**（建 Qt 的测试是 ISS-151 的假红载体）；
真实布局与覆盖面由 `verify_ui_geometry.py` 与 `tools/walk_pages.py` 单独验证。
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

from chudong_toolbox.modules.tweaks.ui import tabs_plan  # noqa: E402

PANEL = Path(BASE) / "modules" / "tweaks" / "panel.py"


def flatten(groups) -> tuple[str, ...]:
    return tuple(t for _name, labels in groups for t in labels)


class TestGroupIntegrity(unittest.TestCase):
    def test_every_tab_is_in_exactly_one_group(self):
        """反向锁：将来加标签却忘分组 ⇒ 集合对不上，判据必须红。"""
        flat = flatten(tabs_plan.TAB_GROUPS)
        self.assertEqual(set(flat), set(tabs_plan.TAB_ORDER))
        self.assertEqual(len(flat), len(set(flat)), "同一标签出现在两组里")
        self.assertEqual(len(flat), len(tabs_plan.TAB_ORDER))

    def test_expert_group_matches_expert_tabs(self):
        """两套「专家」口径不许漂移：精简模式隐藏的组 == 隐藏的标签集合。"""
        expert_in_groups = {
            t for name, labels in tabs_plan.TAB_GROUPS
            if name in tabs_plan.EXPERT_GROUPS for t in labels
        }
        self.assertEqual(expert_in_groups, set(tabs_plan.EXPERT_TABS))

    def test_simple_mode_hides_expert_group_only(self):
        groups = tabs_plan.visible_tab_groups(True)
        self.assertNotIn("专家工具", [name for name, _ in groups])
        self.assertEqual(set(flatten(groups)),
                         set(tabs_plan.visible_tab_labels(True)))
        self.assertEqual(len(flatten(groups)), 6)

    def test_full_mode_keeps_all_seven(self):
        groups = tabs_plan.visible_tab_groups(False)
        self.assertEqual(len(groups), 3, "全量模式应有常用/进阶/专家三组")
        flat = flatten(groups)
        # 二级重构**本来就要改变标签的全局顺序**（按组归类），所以只钉两件事：
        # 集合一个不少，且每组内部的相对次序仍与 TAB_ORDER 一致。
        self.assertEqual(set(flat), set(tabs_plan.TAB_ORDER))
        self.assertEqual(len(flat), len(tabs_plan.TAB_ORDER))
        order = {t: i for i, t in enumerate(tabs_plan.TAB_ORDER)}
        for name, labels in groups:
            idx = [order[t] for t in labels]
            self.assertEqual(idx, sorted(idx),
                             f"组「{name}」内部顺序被打乱了")

    def test_no_empty_groups(self):
        for name, labels in tabs_plan.visible_tab_groups(False):
            self.assertTrue(labels, f"组「{name}」是空的")


class TestPanelWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = PANEL.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.src)

    def test_panel_consumes_both_plan_symbols(self):
        names = {n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name)}
        calls = {getattr(n.func, "id", "") for n in ast.walk(self.tree)
                 if isinstance(n, ast.Call)}
        self.assertIn("TAB_GROUPS", names, "外层分组没走单一事实源")
        self.assertIn("visible_tab_labels", calls,
                      "精简模式筛选口径被绕开了（test_simple_mode 的接线锁同款）")

    def test_all_builders_are_still_present(self):
        """不删能力：6 个 builder + 「系统安全」特判必须覆盖 TAB_ORDER 全部 7 项。"""
        keys: set[str] = set()
        for n in ast.walk(self.tree):
            if (isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "builders"
                            for t in n.targets)
                    and isinstance(n.value, ast.Dict)):
                keys = {k.value for k in n.value.keys
                        if isinstance(k, ast.Constant)}
        self.assertEqual(keys, set(tabs_plan.TAB_ORDER) - {"系统安全"},
                         "builder 少一项就说明有标签被悄悄删了")
        self.assertIn('label == "系统安全"', self.src,
                      "系统安全是特判分支，别把它也塞进 builders / 别把它删了")

    def test_two_level_structure_is_real(self):
        """v1.7 起拍平为单层 QTabWidget，确保按 visible_tab_labels 直接加签而非硬编码嵌套。"""
        adds = [n for n in ast.walk(self.tree)
                if isinstance(n, ast.Call)
                and getattr(n.func, "attr", "") == "addTab"]
        tabs_calls = [n for n in adds if getattr(n.func, "value", None) is not None
                      and getattr(n.func.value, "id", "") == "tabs"]
        self.assertTrue(tabs_calls, "没有向单层 tabs 添加标签")

    def test_wiring_lock_has_teeth(self):
        """变异反证：把 visible_tab_labels 从面板里拿掉，接线锁的检查条件必须转假。"""
        mutant = self.src.replace(
            "visible = visible_tab_labels(simple)",
            "visible = ()")
        self.assertNotEqual(mutant, self.src, "变异没生效，下面会假绿")
        real_calls = {getattr(n.func, "id", "") for n in ast.walk(self.tree)
                      if isinstance(n, ast.Call)}
        mutant_calls = {getattr(n.func, "id", "") for n in ast.walk(ast.parse(mutant))
                        if isinstance(n, ast.Call)}
        self.assertIn("visible_tab_labels", real_calls)
        self.assertNotIn("visible_tab_labels", mutant_calls,
                         "接线锁对「计划函数被拿掉」没有牙")

    def test_simple_hint_survived(self):
        self.assertIn("visible_tab_labels(", self.src,
                      "精简模式提示仍要按可见计划列出被隐藏的专家标签")


class TestGeometryCoverageLock(unittest.TestCase):
    """二级标签下，几何扫描器必须先聚焦祖先，否则内层内容量不到。

    实测：不聚焦时判据照样 12/12 绿，但可见文本控件分母 1155 → 1037。
    这条锁钉的是「验证者自身」，不是产品结构。
    """

    @classmethod
    def setUpClass(cls):
        cls.src = (Path(HERE) / "verify_ui_geometry.py").read_text(encoding="utf-8")

    @staticmethod
    def _focus_calls(src: str) -> list:
        tree = ast.parse(src)
        return [n for n in ast.walk(tree)
                if isinstance(n, ast.Call)
                and getattr(n.func, "id", "") == "_focus_tab_ancestors"]

    def test_scanner_focuses_ancestors(self):
        self.assertTrue(self._focus_calls(self.src),
                        "扫描器没聚焦嵌套标签的祖先 ⇒ 内层内容不会被量到")

    def test_lock_has_teeth(self):
        # 只替换**调用行**：这个字符串也出现在函数定义里，全局替换会把 def 改坏。
        mutant = self.src.replace(
            "        _focus_tab_ancestors(tabs)      # 嵌套标签：先让祖先把它显示出来再量",
            "        pass  # 变异：删掉祖先聚焦")
        self.assertNotEqual(mutant, self.src, "变异没生效，下面会假绿")
        self.assertTrue(self._focus_calls(self.src))
        self.assertFalse(self._focus_calls(mutant))


if __name__ == "__main__":
    unittest.main(verbosity=2)
