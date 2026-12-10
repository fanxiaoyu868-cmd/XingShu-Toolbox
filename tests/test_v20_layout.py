# -*- coding: utf-8 -*-
"""v2.0 布局重塑与新增功能回归测试（无 Qt UI 弹窗）。

覆盖：
1. ``core.tweak_panel`` 状态归类、搜索过滤与批量风险判定纯函数；
2. ``modules.dashboard.usecases.quick_tools`` 鼠标连击评估与系统快捷工具枚举；
3. ``modules.desktop.engine`` 新增 6 项（任务栏/搜索/小组件/此电脑/紧凑模式）备份与读写契约；
4. ``modules.privacy.engine`` 新增 2 项（Edge 启动增强/商店自动推广）备份与读写契约。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.dirname(BASE))
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于 chudong_toolbox 导入


class TestTweakPanelFilterAndBatch(unittest.TestCase):
    def test_classify_tweak_state(self):
        from chudong_toolbox.core.tweak_panel import classify_tweak_state

        self.assertEqual(classify_tweak_state("检测中…"), "unknown")
        self.assertEqual(classify_tweak_state("未知"), "unknown")
        self.assertEqual(classify_tweak_state("系统默认 / 运行中"), "default")
        self.assertEqual(classify_tweak_state("未启用"), "default")
        self.assertEqual(classify_tweak_state("已优化"), "applied")
        self.assertEqual(classify_tweak_state("已禁用"), "applied")
        self.assertEqual(classify_tweak_state("已全部拒绝"), "applied")

    def test_matches_tweak_filter(self):
        from chudong_toolbox.core.tweak_panel import matches_tweak_filter
        from chudong_toolbox.core.tweaks_kit import TweakDef

        tw = TweakDef(
            "desk_tb_left",
            "体验",
            "任务栏图标靠左对齐（Win11）",
            "TaskbarAl=0 恢复左对齐。",
            "低风险",
            False,
            lambda: {"state": "系统默认"},
            lambda: {"ok": True, "msg": "ok"},
            lambda: {"ok": True, "msg": "ok"},
        )
        self.assertTrue(matches_tweak_filter(tw, "系统默认", "", "all"))
        self.assertTrue(matches_tweak_filter(tw, "系统默认", "任务栏 左对齐", "low"))
        self.assertTrue(matches_tweak_filter(tw, "系统默认", "taskbaral", "todo"))
        self.assertFalse(matches_tweak_filter(tw, "系统默认", "不存在的词", "all"))
        self.assertFalse(matches_tweak_filter(tw, "系统默认", "", "done"))
        self.assertTrue(matches_tweak_filter(tw, "已优化", "", "done"))

    def test_batch_confirm_needed_filters_low_risk(self):
        from chudong_toolbox.core.tweak_panel import batch_confirm_needed
        from chudong_toolbox.core.tweaks_kit import TweakDef

        low = TweakDef("a", "cat", "low", "d", "低风险", False, lambda: {}, lambda: {}, lambda: {})
        med = TweakDef("b", "cat", "med", "d", "中风险", False, lambda: {}, lambda: {}, lambda: {})
        high = TweakDef("c", "cat", "high", "d", "高风险", False, lambda: {}, lambda: {}, lambda: {})
        self.assertEqual(batch_confirm_needed([low]), [])
        self.assertEqual([t.id for t in batch_confirm_needed([low, med, high])], ["b", "c"])


class TestQuickTools(unittest.TestCase):
    def test_evaluate_click_intervals(self):
        from chudong_toolbox.modules.dashboard.usecases.quick_tools import (
            SCREEN_COLORS,
            discover_quick_tools,
            evaluate_click_intervals,
        )

        empty = evaluate_click_intervals([])
        self.assertEqual(empty["count"], 0)
        self.assertTrue(empty["healthy"])

        ok_res = evaluate_click_intervals([120.0, 150.5, 210.0])
        self.assertEqual(ok_res["fault_count"], 0)
        self.assertTrue(ok_res["healthy"])
        self.assertEqual(ok_res["min_ms"], 120.0)

        bad_res = evaluate_click_intervals([110.0, 24.5, 95.0, 62.0])
        self.assertEqual(bad_res["fault_count"], 2)
        self.assertFalse(bad_res["healthy"])
        self.assertEqual(bad_res["min_ms"], 24.5)

        self.assertGreaterEqual(len(SCREEN_COLORS), 6)
        tools = discover_quick_tools()
        ids = {t.id for t in tools}
        self.assertTrue({"devmgmt.msc", "dxdiag", "resmon", "perfmon"}.issubset(ids))


class TestV20DesktopAndPrivacyTweaks(unittest.TestCase):
    def test_new_desktop_tweaks_present_and_apply_with_txn(self):
        from chudong_toolbox.modules.desktop import engine as de

        new_ids = {
            "desk_taskbar_left",
            "desk_hide_search",
            "desk_hide_taskview",
            "desk_hide_widgets",
            "desk_explorer_thispc",
            "desk_compact_explorer",
        }
        by_id = {t.id: t for t in de.TWEAKS}
        self.assertTrue(new_ids.issubset(by_id))

        want_val = {
            "TaskbarAl": 0,
            "SearchboxTaskbarMode": 0,
            "ShowTaskViewButton": 0,
            "TaskbarDa": 0,
            "AllowNewsAndInterests": 0,
            "LaunchTo": 1,
            "UseCompactMode": 1,
        }
        with mock.patch.object(de, "run_elevated_if_needed", return_value=None), \
             mock.patch.object(de, "backup_value", return_value=None), \
             mock.patch.object(de, "_write", return_value=True), \
             mock.patch.object(de, "read_value", side_effect=lambda _h, _s, name, _d=None: want_val.get(name)):
            for tid in ("desk_taskbar_left", "desk_hide_search", "desk_hide_taskview",
                        "desk_hide_widgets", "desk_explorer_thispc", "desk_compact_explorer"):
                res = by_id[tid].apply()
                self.assertTrue(res["ok"], f"{tid} apply failed: {res}")

    def test_new_privacy_tweaks_present_and_apply_with_txn(self):
        from chudong_toolbox.modules.privacy import engine as pe

        by_id = {t.id: t for t in pe.TWEAKS}
        self.assertIn("privacy_edge_debloat", by_id)
        self.assertIn("privacy_store_autoupdate", by_id)

        with mock.patch.object(pe, "run_elevated_if_needed", return_value=None), \
             mock.patch.object(pe, "backup_value", return_value=None), \
             mock.patch.object(pe, "_write", return_value=True), \
             mock.patch.object(pe, "read_value", side_effect=[0, 0, 0, 2]):
            r1 = by_id["privacy_edge_debloat"].apply()
            r2 = by_id["privacy_store_autoupdate"].apply()
            self.assertTrue(r1["ok"], r1)
            self.assertTrue(r2["ok"], r2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
