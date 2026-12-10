# -*- coding: utf-8 -*-
"""系统健康的**用户文案**判据（2026-10-09 真跑产物时抓到的两处）。

钉两件事：
1. `Get-HotFix` 经 ConvertTo-Json 后 `InstalledOn` 是 CIM 包装对象，
   旧代码 `str(...)[:10]` 会把 `{'value': ` 打进界面 —— 这条必须有回归用例，
   因为它只在真机上跑得到，PowerShell 不在 CI 里。
2. 渲染层不许把机器码 `unavailable` 原样端给用户。
"""
from __future__ import annotations

import os
import sys
import time
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.health.engine import _hotfix_text  # noqa: E402
from chudong_toolbox.modules.settings.usecases import system_views as sv  # noqa: E402
from chudong_toolbox.modules.health import views as hv  # noqa: E402

#: 任何一行用户文案里都不该出现的内部形状/机器码
LEAKS = ("{'", "'}", "CimType", "unavailable", "None", "True", "{u'")


class TestHotfixText(unittest.TestCase):
    #: 2026-10-09 在本机真跑 `Get-HotFix | ConvertTo-Json -Compress` 抄回来的形状。
    #: 我第一版解析是按**假想的 ISO 形状**写的，测试也照着假想写 —— 于是全绿，
    #: 而真机上仍然读不出日期（显示"日期未知"）。这条常量就是防这件事。
    REAL_SHAPE = {"HotFixID": "KB5062552",
                  "InstalledOn": {"value": "/Date(1751904000000)/",
                                  "DateTime": "2025年7月8日 0:00:00"}}

    def test_real_machine_shape_yields_a_date(self):
        got = _hotfix_text(self.REAL_SHAPE)
        # 换算独立算一遍：MS 日期是 epoch 毫秒，按本地时区取日期
        expect = time.strftime("%Y-%m-%d", time.localtime(1751904000000 / 1000))
        self.assertEqual(got, f"KB5062552（{expect}）")
        for junk in ("/Date(", "{'", "CimType", "日期未知"):
            self.assertNotIn(junk, got)

    def test_cim_wrapped_iso_date(self):
        """另一台机器/另一版本可能给 ISO 串，也要认。"""
        got = _hotfix_text({"HotFixID": "KB5062552",
                            "InstalledOn": {"value": "2026-10-05T00:00:00",
                                            "CimType": 3}})
        self.assertEqual(got, "KB5062552（2026-10-05）")

    def test_plain_string_date(self):
        self.assertEqual(_hotfix_text({"HotFixID": "KB1",
                                       "InstalledOn": "2026-01-02T03:04:05"}),
                         "KB1（2026-01-02）")

    def test_single_item_json_may_be_list(self):
        self.assertEqual(_hotfix_text([{"HotFixID": "KB7",
                                        "InstalledOn": "2025-12-31T00:00:00"}]),
                         "KB7（2025-12-31）")

    def test_ms_date_with_tz_offset_and_negative(self):
        self.assertEqual(_hotfix_text({"HotFixID": "KB8",
                                       "InstalledOn": {"value":
                                           "/Date(1751904000000+0800)/"}}),
                         _hotfix_text({"HotFixID": "KB8",
                                       "InstalledOn": {"value":
                                           "/Date(1751904000000)/"}}))

    def test_missing_or_bad_date_says_so(self):
        self.assertEqual(_hotfix_text({"HotFixID": "KB9"}), "KB9（日期未知）")
        self.assertEqual(_hotfix_text({"HotFixID": "KB9", "InstalledOn": ""}),
                         "KB9（日期未知）")
        # 不是日期形状就不猜：宁可"日期未知"，也不能把原始结构端出去
        self.assertEqual(_hotfix_text({"HotFixID": "KB9",
                                       "InstalledOn": {"value": "n/a"}}),
                         "KB9（日期未知）")
        self.assertEqual(_hotfix_text({"HotFixID": "KB9",
                                       "InstalledOn": {"value": "/Date(abc)/"}}),
                         "KB9（日期未知）")

    def test_garbage_input_gives_dash(self):
        for bad in (None, "null", 5, [], {}, {"InstalledOn": "2026-01-01"}):
            with self.subTest(bad=bad):
                self.assertEqual(_hotfix_text(bad), "—")

    def test_never_leaks_container_repr(self):
        """回归钉：旧实现会产出 `KB5062552（{'value': ）`。"""
        shapes = [self.REAL_SHAPE,
                  {"HotFixID": "KB1", "InstalledOn": {"value": None}},
                  {"HotFixID": "KB2", "InstalledOn": [1, 2, 3]},
                  {"HotFixID": "KB3", "InstalledOn": {"CimType": 3}}]
        for s in shapes:
            with self.subTest(shape=s):
                text = _hotfix_text(s)
                for leak in LEAKS:
                    self.assertNotIn(leak, text, f"{text!r} 漏了 {leak!r}")


class TestHealthRows(unittest.TestCase):
    def _res(self, items, score=None):
        return {"items": items, "score": score}

    def test_unavailable_is_translated_for_humans(self):
        rows = hv.health_rows(self._res([
            {"key": "restore_points", "label": "系统还原点",
             "value": "unavailable", "ok": False,
             "hint": "无法枚举还原点（系统保护未开启或命令不可用）"}]))
        self.assertEqual(len(rows), 1)
        self.assertIn("读不到", rows[0])
        self.assertNotIn("unavailable", rows[0])
        self.assertIn("无法枚举还原点", rows[0])

    def test_normal_value_passes_through(self):
        rows = hv.health_rows(self._res([
            {"key": "gpu_driver", "label": "显卡驱动", "value": "596.36",
             "ok": True, "hint": ""}]))
        self.assertEqual(rows, ["[✓] 显卡驱动：596.36"])

    def test_score_row_appended(self):
        rows = hv.health_rows(self._res([], score=72.5))
        self.assertEqual(rows, ["健康分：72.5/100"])

    def test_no_internal_token_in_any_row(self):
        """全称判据：把每个探测值的形状都过一遍，任何一行不许漏内部词。"""
        items = [
            {"key": "a", "label": "甲", "value": "unavailable", "ok": False,
             "hint": "命令不可用"},
            {"key": "b", "label": "乙", "value": {"value": "x", "CimType": 3},
             "ok": False, "hint": ""},
            {"key": "c", "label": "丙", "value": None, "ok": False, "hint": ""},
            {"key": "d", "label": "丁", "value": "正常值", "ok": True, "hint": "说明"},
        ]
        rows = hv.health_rows(self._res(items, score=50))
        self.assertEqual(len(rows), 5)
        for line in rows:
            for leak in LEAKS:
                self.assertNotIn(leak, line, f"{line!r} 漏了 {leak!r}")


if __name__ == "__main__":
    unittest.main()
