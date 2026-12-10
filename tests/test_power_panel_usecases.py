# -*- coding: utf-8 -*-
"""power 页用例层的单元判据（三期第三步第四刀）。

钉三族的显示与规则逐字一致：
* 频点：读不到说读不到、``0/None`` 显示"不限制"、AC 为正才预填；
* 解锁：扫描文案（含备份计数与全角空格）、只列隐藏项、确认文案两种模式、
  没有备份就不还原；
* 防漂移锁：间隔夹取 5–60、三个条件齐全才重启引擎、**纠正失败才动徽标**
  （普通状态文本不许把徽标刷成"已开启"）。

外加"不导入 Qt"的运行时判据与面板接线静态核对。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.power.usecases import panel_view as pvv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.power.usecases.panel_view')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestFreq(unittest.TestCase):
    def test_both_missing_says_unreadable(self):
        self.assertEqual(pvv.freq_status_text({"ac": None, "dc": None}),
                         "无法读取最高频率（此电源计划可能不包含该设置）")

    def test_values_rendered(self):
        self.assertEqual(pvv.freq_status_text({"ac": 3200, "dc": 1800}),
                         "当前：AC（插电）3200 MHz · DC（电池）1800 MHz")

    def test_zero_means_unlimited(self):
        self.assertEqual(pvv.freq_status_text({"ac": 0, "dc": 0}),
                         "当前：AC（插电）不限制 · DC（电池）不限制")
        self.assertEqual(pvv.freq_status_text({"ac": 3200, "dc": 0}),
                         "当前：AC（插电）3200 MHz · DC（电池）不限制")

    def test_one_side_missing_still_renders_other(self):
        self.assertEqual(pvv.freq_status_text({"ac": 3200, "dc": None}),
                         "当前：AC（插电）3200 MHz · DC（电池）不限制")

    def test_prefill_uses_ac_only_when_positive(self):
        self.assertEqual(pvv.freq_prefill({"ac": 3200, "dc": 1800}), 3200)
        self.assertIsNone(pvv.freq_prefill({"ac": 0, "dc": 1800}))
        self.assertIsNone(pvv.freq_prefill({"ac": None, "dc": 1800}))
        self.assertIsNone(pvv.freq_prefill({}))


class _Node:
    def __init__(self, hidden, attributes, sub="grp", setting="set"):
        self.hidden = hidden
        self.attributes = attributes
        self.subgroup_alias = sub
        self.setting_name = setting


class TestUnlock(unittest.TestCase):
    def test_scan_text_failure_passes_engine_message(self):
        self.assertEqual(pvv.unlock_scan_text({"ok": False, "msg": "访问被拒"},
                                              has_backup=False, backup_count=0), "访问被拒")

    def test_scan_text_success_with_backup_note(self):
        res = {"ok": True, "msg": "共 171 项", "clear_targets": 20, "force_targets": 45}
        text = pvv.unlock_scan_text(res, has_backup=True, backup_count=7)
        self.assertEqual(text,
                         "共 171 项\n"
                         "「解锁隐藏项」将改动 20 项；"
                         "「强制全部可见」将改动 45 项。　已备份 7 项")

    def test_scan_text_without_backup_has_no_note(self):
        res = {"ok": True, "msg": "m", "clear_targets": 1, "force_targets": 2}
        self.assertNotIn("已备份", pvv.unlock_scan_text(res, has_backup=False, backup_count=0))

    def test_hidden_rows_only_hidden_and_resolve_injected(self):
        nodes = [_Node(True, 1, "sub1", "set1"), _Node(False, 2, "sub2", "set2"),
                 _Node(True, 3, "sub3", "set3")]
        seen: list[str] = []

        def resolve(x):
            seen.append(x)
            return f"<{x}>"

        rows = pvv.unlock_hidden_rows({"ok": True, "nodes": nodes}, resolve)
        self.assertEqual(rows, ["<sub1> / <set1>    (Attributes=1)",
                                "<sub3> / <set3>    (Attributes=3)"])
        self.assertEqual(seen, ["sub1", "set1", "sub3", "set3"])

    def test_failed_scan_yields_no_rows(self):
        self.assertEqual(pvv.unlock_hidden_rows({"ok": False, "nodes": [_Node(True, 1)]},
                                                lambda x: x), [])

    def test_apply_confirm_two_modes(self):
        clear = pvv.unlock_apply_confirm(False)
        force = pvv.unlock_apply_confirm(True)
        self.assertTrue(clear["danger"])
        self.assertIn("解锁隐藏项（清隐藏位）", clear["body"])
        self.assertIn("只清掉显式隐藏位，不动其它项", clear["body"])
        self.assertIn("强制全部可见", force["body"])
        self.assertIn("含原本未设置属性的项", force["body"])
        for c in (clear, force):
            self.assertIn("写入前会逐条备份原值到本地", c["body"])
            self.assertIn("控制面板 → 电源选项", c["body"])

    def test_restore_guard(self):
        self.assertEqual(pvv.unlock_restore_guard(True), "")
        self.assertEqual(pvv.unlock_restore_guard(False), "没有解锁备份，无需还原。")


class TestLock(unittest.TestCase):
    def test_interval_clamped(self):
        self.assertEqual(pvv.lock_interval_seconds({}), 10)
        self.assertEqual(pvv.lock_interval_seconds({"interval_ms": 60000}), 60)
        self.assertEqual(pvv.lock_interval_seconds({"interval_ms": 1}), 5)
        self.assertEqual(pvv.lock_interval_seconds({"interval_ms": 15000}), 15)

    def test_restore_view_requires_all_three(self):
        full = {"enabled": True, "scheme_guid": "g", "snapshot": {"a": 1}}
        self.assertEqual(pvv.lock_restore_view(full),
                         {"start": True, "btn_text": "关闭防漂移锁", "state_text": "已开启"})
        for missing in ("enabled", "scheme_guid", "snapshot"):
            broken = dict(full)
            broken.pop(missing)
            self.assertEqual(pvv.lock_restore_view(broken),
                             {"start": False, "btn_text": "开启防漂移锁",
                              "state_text": "未开启"}, missing)

    def test_badge_only_moves_on_failure(self):
        self.assertEqual(pvv.lock_status_badge("纠正失败：AC 值被改回"), "已开启（纠正失败）")
        self.assertIsNone(pvv.lock_status_badge("复核正常"),
                          "普通状态文本不许把徽标刷成别的值")
        self.assertIsNone(pvv.lock_status_badge("电源防漂移锁已关闭"))


class TestPlanApply(unittest.TestCase):
    """方案应用族：结果文案与"走哪条路"的路由决策（第五刀）。"""

    def setUp(self):
        from chudong_toolbox.modules.power.usecases import plan_apply

        self.pa = plan_apply
        self.plans = [{"name": "SapphireOS 均衡电竞", "file": "sapphire.pow"},
                      {"name": "另一个方案", "file": "other.pow"}]

    def test_builtin_result_text_success_with_and_without_contrast(self):
        self.assertEqual(self.pa.builtin_result_text(True, "AC 3200 → 3800"),
                         "已应用\nAC 3200 → 3800")
        self.assertEqual(self.pa.builtin_result_text(True), "已应用")

    def test_builtin_result_text_failure_ignores_contrast(self):
        """失败时即使传了对照文本也必须忽略——写进去会让人以为改动生效了。"""
        self.assertEqual(self.pa.builtin_result_text(False, "AC 3200 → 3800"),
                         "电源模式应用失败")

    def test_route_pow_hit(self):
        seen: list[str] = []

        def find(fn):
            seen.append(fn)
            return r"D:\ref\sapphire.pow"

        route = self.pa.featured_route("SapphireOS 均衡电竞", pow_plans=self.plans,
                                      profiles={}, find_file=find)
        self.assertEqual(route["action"], "pow")
        self.assertEqual(route["path"], r"D:\ref\sapphire.pow")
        self.assertEqual(seen, ["sapphire.pow"], "查询用的必须是方案表里的文件名")

    def test_route_falls_back_to_builtin_when_no_file_but_profile_exists(self):
        route = self.pa.featured_route("SapphireOS 均衡电竞", pow_plans=self.plans,
                                       profiles={"SapphireOS 均衡电竞": {"desc": "x"}},
                                       find_file=lambda fn: "")
        self.assertEqual(route["action"], "builtin")

    def test_route_error_when_no_file_and_no_profile(self):
        route = self.pa.featured_route("SapphireOS 均衡电竞", pow_plans=self.plans,
                                       profiles={}, find_file=lambda fn: "")
        self.assertEqual(route["action"], "error")
        self.assertIn("sapphire.pow", route["text"])
        self.assertIn("参考目录", route["text"])

    def test_route_error_when_plan_name_unknown(self):
        route = self.pa.featured_route("不存在的方案", pow_plans=self.plans,
                                       profiles={"不存在的方案": {}},
                                       find_file=lambda fn: r"D:\x")
        self.assertEqual(route["action"], "error")
        self.assertEqual(route["text"], "未找到方案：不存在的方案")

    def test_smart_match_text(self):
        self.assertEqual(self.pa.smart_match_text("SapphireOS 均衡电竞"),
                         "已按智能匹配应用：SapphireOS 均衡电竞")

    def test_all_pow_plans_have_builtin_fallback(self):
        from chudong_toolbox.modules.power.profiles import POW_PLANS, PROFILES

        for plan in POW_PLANS:
            name = plan["name"]
            route = self.pa.featured_route(name, pow_plans=POW_PLANS,
                                           profiles=PROFILES, find_file=lambda _fn: "")
            self.assertEqual(route["action"], "builtin", f"{name} 缺少参数化兜底")


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "power")
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "panel_tuning.py", "panel_plans.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_six_sites_use_usecase_layer(self):
        for fn in ("_on_unlock_scanned", "_unlock_apply", "_unlock_restore",
                   "_freq_render", "_restore_lock_state", "_on_lock_status"):
            with self.subTest(fn=fn):
                self.assertIn("panel_view", self._segment(fn), f"{fn} 没走用例层")

    def test_plan_apply_sites_use_usecase_layer(self):
        for fn, mod in (("_apply_builtin", "plan_apply"),
                        ("_apply_featured", "plan_apply"),
                        ("_smart_match", "plan_apply")):
            with self.subTest(fn=fn):
                self.assertIn(mod, self._segment(fn), f"{fn} 没走用例层")

    def test_rendering_no_longer_inlined(self):
        self.assertNotIn("无法读取最高频率", self._segment("_freq_render"))
        self.assertNotIn("已备份", self._segment("_on_unlock_scanned"))
        self.assertNotIn("Attributes=", self._segment("_on_unlock_scanned"))
        self.assertNotIn("max(5, min(60", self._segment("_restore_lock_state"))
        self.assertNotIn("未找到方案：", self._segment("_apply_featured"))
        self.assertNotIn("已按智能匹配应用", self._segment("_smart_match"))


if __name__ == "__main__":
    unittest.main()
