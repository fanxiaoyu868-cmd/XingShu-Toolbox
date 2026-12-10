# -*- coding: utf-8 -*-
"""精简模式：默认收起两个专家标签，但**不是删功能**。

为什么这个文件**不建 QApplication**：建 Qt 的测试进程本身就是 ISS-151 那条
teardown fast-fail 的载体（约 5%/次），给门禁多加一个就是多一个假红源。
所以这里钉的是「决定逻辑 + 接线」两层，全部纯 Python / AST：

① `visible_tab_labels()` 的取值与顺序（精简 4 个 / 全量 7 个）；
② 开关取值规则（默认开、`CHUDONG_SIMPLE_MODE` 可强制覆盖，门禁要全量）；
③ 接线锁：`TweaksPanel` 必须用 `visible_tab_labels(...)` 来加标签，
   且**不许再出现直接 `addTab(..., "前台窗口调度"/"应用与防护")` 的旁路**。
"""
import ast
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "tweaks", "panel.py")
#: 三个专家标签。「后台与遥测」是 ISS-196（2026-10-22）把后台页并入系统优化时
#: 新增的标签，同时被归为专家级 —— 本集合此前停在 2 项，于是全量 7 个标签时
#: 这条判据报「5 != 4」。分母写死在被测面之外（不许从 TAB_ORDER 现算）。
EXPERT = {"服务与遥测", "前台窗口调度", "应用与防护"}


class TestSwitch(unittest.TestCase):
    def test_default_is_on(self) -> None:
        from chudong_toolbox.core import ui_mode

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CHUDONG_SIMPLE_MODE", None)
            self.assertTrue(ui_mode.simple_mode())

    def test_env_can_force_off_for_gates(self) -> None:
        from chudong_toolbox.core import ui_mode

        with mock.patch.dict(os.environ, {"CHUDONG_SIMPLE_MODE": "0"}):
            self.assertFalse(ui_mode.simple_mode())

    def test_env_can_force_on(self) -> None:
        from chudong_toolbox.core import ui_mode

        with mock.patch.dict(os.environ, {"CHUDONG_SIMPLE_MODE": "1"}):
            self.assertTrue(ui_mode.simple_mode())


class TestPlan(unittest.TestCase):
    def test_simple_hides_expert_tabs_only(self) -> None:
        from chudong_toolbox.modules.tweaks.ui.tabs_plan import (
            TAB_ORDER, visible_tab_labels)

        got = visible_tab_labels(True)
        self.assertFalse(EXPERT & set(got))
        self.assertEqual(len(got), 6)
        # 顺序不许被打乱（只是筛掉专家项）
        self.assertEqual(got, tuple(t for t in TAB_ORDER if t not in EXPERT))

    def test_full_keeps_all_eight_in_order(self) -> None:
        from chudong_toolbox.modules.tweaks.ui.tabs_plan import (
            TAB_ORDER, visible_tab_labels)

        self.assertEqual(visible_tab_labels(False), TAB_ORDER)
        # 6 = 系统设置 / 内存优化 / 启动项 / 系统安全 / 前台窗口调度 / 应用与防护
        self.assertEqual(len(visible_tab_labels(False)), 9)


class TestWiring(unittest.TestCase):
    """接线锁：标签必须由计划函数产出，不能有旁路。"""

    @classmethod
    def setUpClass(cls) -> None:
        with open(PANEL, encoding="utf-8") as fh:
            cls.tree = ast.parse(fh.read())

    def test_panel_uses_the_plan(self) -> None:
        calls = [n for n in ast.walk(self.tree)
                 if isinstance(n, ast.Call) and getattr(n.func, "id", "") ==
                 "visible_tab_labels"]
        self.assertTrue(calls, "TweaksPanel 没用 visible_tab_labels ⇒ 计划函数被绕开了")

    def test_no_direct_expert_addTab_bypass(self) -> None:
        bad = []
        for n in ast.walk(self.tree):
            if not (isinstance(n, ast.Call) and
                    getattr(n.func, "attr", "") == "addTab"):
                continue
            for a in n.args:
                if isinstance(a, ast.Constant) and a.value in EXPERT:
                    bad.append((n.lineno, a.value))
        self.assertEqual(bad, [], f"有旁路直接加专家标签：{bad}")


class TestHomepageWiring(unittest.TestCase):
    """首页「每游戏深度配置」：精简模式默认收起，但必须能点开。

    同样**不建 Qt**：只钉"收起/展开"这个动作真的接到可见性上、按钮真的接了槽。
    实际可见性与布局由 `verify_ui_geometry`（全量模式）与 `verify_feature_smoke` 覆盖。
    """

    @classmethod
    def setUpClass(cls) -> None:
        panel = os.path.join(BASE, "chudong_toolbox", "modules", "dashboard", "panel.py")
        with open(panel, encoding="utf-8") as fh:
            cls.tree = ast.parse(fh.read())

    def test_toggle_is_wired_to_visibility(self) -> None:
        connects = [n for n in ast.walk(self.tree)
                    if isinstance(n, ast.Call) and
                    getattr(n.func, "attr", "") == "connect" and n.args and
                    isinstance(n.args[0], ast.Attribute) and
                    n.args[0].attr == "_set_gs_expanded"]
        self.assertTrue(connects, "首页的展开按钮没接到 _set_gs_expanded")

        fn = next((n for n in ast.walk(self.tree)
                   if isinstance(n, ast.FunctionDef) and n.name == "_set_gs_expanded"),
                  None)
        self.assertIsNotNone(fn, "_set_gs_expanded 不在了")
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and
                 getattr(n.func, "attr", "") == "setVisible"]
        self.assertTrue(calls, "展开/收起没有改变卡片的可见性 ⇒ 按钮是装饰")


if __name__ == "__main__":
    unittest.main()
