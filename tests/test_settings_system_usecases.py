# -*- coding: utf-8 -*-
"""系统体检/驱动盘点用例层的单元判据（三期第三步第三刀）。

钉三份渲染逐字一致 + 导出驱动包前置的三条规则：
* 健康行（``[✓]/[!]``、hint 括号、健康分行只在 score 非 None 时出现）；
* 自检文本（三态标记、``—— hint``、未知 state 用 ``?``、空结果不装沉默）；
* 驱动行（三段摘要用 ``｜``、七字段 tooltip、缺字段用破折号）与状态文案
  （失败前缀、msg 兜底——**读不到不许说成没有**）；
* 导出前置（没选中拒绝；目标盘剩余读不到时如实写进确认文案但**不拒绝**）。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.settings.usecases import system_views as sv  # noqa: E402
# 系统健康的行文案跟着它格式化的那个对象走了（ISS-137 第 ③ 步：卡片从设置页
# 并进首页诊断卡），所以判据也从 settings.usecases 搬到 modules.health.views。
from chudong_toolbox.modules.health import views as hv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.settings.usecases.system_views')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestHealthRows(unittest.TestCase):
    def test_rows_with_hint_and_score(self):
        res = {"items": [{"ok": True, "label": "磁盘", "value": "OK", "hint": "剩 40G"},
                         {"ok": False, "label": "还原点", "value": "关闭"}],
               "score": 82}
        self.assertEqual(hv.health_rows(res),
                         ["[✓] 磁盘：OK（剩 40G）", "[!] 还原点：关闭", "健康分：82/100"])

    def test_score_zero_still_printable(self):
        """score=0 必须打印（`is not None` 判据；写成 `if score` 会吞掉 0 分）。"""
        self.assertEqual(hv.health_rows({"items": [], "score": 0}), ["健康分：0/100"])

    def test_no_score_no_score_line(self):
        self.assertEqual(hv.health_rows({"items": []}), [])

    def test_missing_fields_do_not_crash(self):
        """缺字段不许崩 —— 但**也不许渲染成空值**。

        旧期望是 `"[!] ："`（值留空）。2026-10-09 ISS-140 把渲染层改成"任何形状都收成
        一句人话"之后，空值会变成"读不到"：这不是顺手迁就实现，而是刻意兑现本仓铁律 ——
        「读不到」和「没有值」在界面上必须是两件事，留空等于让用户自己猜（ISS-129 同族）。
        """
        self.assertEqual(hv.health_rows({"items": [{}]}), ["[!] ：读不到"])


class TestCompatText(unittest.TestCase):
    def test_three_states_and_hint(self):
        rows = [{"state": "ok", "label": "管理员", "value": "是"},
                {"state": "warn", "label": "还原点", "value": "关闭", "hint": "建议开"},
                {"state": "na", "label": "显卡", "value": "无"}]
        self.assertEqual(sv.compat_text(rows),
                         "✓ 管理员：是\n⚠ 还原点：关闭 —— 建议开\n— 显卡：无")

    def test_unknown_state_gets_question_mark(self):
        self.assertEqual(sv.compat_text([{"state": "weird", "label": "x", "value": "y"}]),
                         "? x：y")

    def test_empty_result_is_stated_not_silent(self):
        self.assertEqual(sv.compat_text([]), "自检未返回结果")
        self.assertEqual(sv.compat_text(None), "自检未返回结果")


class TestDriverRow(unittest.TestCase):
    _ITEM = {"published": "oem12.inf", "original": "nv_disp.inf", "class_name": "Display",
             "class_guid": "{4d36e968}", "provider": "NVIDIA",
             "driver_version": "31.0.15", "signer": "Microsoft"}

    def test_text_uses_three_segments(self):
        self.assertEqual(sv.driver_row(self._ITEM)["text"], "oem12.inf｜Display｜NVIDIA")

    def test_tooltip_has_seven_fields(self):
        tip = sv.driver_row(self._ITEM)["tooltip"]
        for token in ("发布名称 oem12.inf", "原始名称 nv_disp.inf",
                      "类别 Display {4d36e968}", "提供方 NVIDIA",
                      "版本 31.0.15", "签名 Microsoft"):
            self.assertIn(token, tip)
        self.assertEqual(len(tip.splitlines()), 6,
                         "工具提示 6 行（发布名称/原始名称/类别/提供方/版本/签名）")

    def test_missing_fields_render_as_dash(self):
        rendered = sv.driver_row({})
        self.assertEqual(rendered["text"], "—｜—｜—")
        self.assertIn("类别 — —", rendered["tooltip"])


class TestDriverStatus(unittest.TestCase):
    def test_failure_gets_prefix(self):
        self.assertEqual(sv.driver_status_text({"ok": False, "msg": "pnputil 失败"}),
                         "盘点失败：pnputil 失败")

    def test_success_plain_message(self):
        self.assertEqual(sv.driver_status_text({"ok": True, "msg": "共 3 个包"}), "共 3 个包")

    def test_missing_msg_has_fallback(self):
        self.assertEqual(sv.driver_status_text({"ok": True}), "未返回结果")
        self.assertEqual(sv.driver_status_text({}), "盘点失败：未返回结果")


class TestExportPrecheck(unittest.TestCase):
    _ITEM = {"published": "oem12.inf", "class_name": "Display", "provider": "NVIDIA"}

    def test_nothing_selected_is_refused(self):
        c = sv.export_precheck(None, "", None)
        self.assertFalse(c["allow"])
        self.assertEqual(c["warn_level"], "warn")
        self.assertIn("不提供「全部导出」", c["body"])

    def test_free_space_known_is_shown(self):
        c = sv.export_precheck(self._ITEM, r"D:\bak", 128.5)
        self.assertTrue(c["allow"])
        self.assertTrue(c["danger"])
        self.assertIn("目标盘剩余：128.5 GB", c["body"])
        self.assertIn("oem12.inf（Display / NVIDIA）", c["body"])
        self.assertIn("2.58 GiB", c["body"])

    def test_free_space_unknown_is_disclosed_but_not_a_refusal(self):
        """读不到剩余空间要如实写，但**不据此拒绝**（引擎会自己再查一次）。"""
        c = sv.export_precheck(self._ITEM, r"D:\bak", None)
        self.assertTrue(c["allow"], "读不到剩余空间不该堵死导出路径")
        self.assertIn("读不到（不据此放行，引擎会自己再查一次）", c["body"])

    def test_missing_optional_fields_use_dash(self):
        c = sv.export_precheck({"published": "x.inf"}, r"D:\bak", 1)
        self.assertIn("（— / —）", c["body"])


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "settings")
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "ui_extra.py", "ui_sections.py", "ui_actions.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_three_sites_use_usecase_layer(self):
        """设置页剩下的三处渲染都必须走用例层。

        原来这里数的是四处，含 `_refresh_health` —— 那张卡已并入首页诊断卡
        （ISS-137 第 ③ 步），方法随卡片一起没了；**首页那一侧的用例层接线由
        `test_health_moved_to_dashboard_and_uses_views` 负责**，不是删掉了事。
        """
        for fn in ("_refresh_compat", "_refresh_drivers", "_export_driver"):
            with self.subTest(fn=fn):
                self.assertIn("system_views", self._segment(fn), f"{fn} 没走用例层")

    def test_health_moved_to_dashboard_and_uses_views(self):
        """合并的两端都要有判据：设置页**不再自己渲染**，首页**走 health.views**。"""
        root = os.path.join(BASE, "chudong_toolbox", "modules", "settings")
        dash = os.path.join(BASE, "chudong_toolbox", "modules", "dashboard", "panel.py")
        s_src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "ui_extra.py", "ui_sections.py", "ui_actions.py")
        )
        with open(dash, encoding="utf-8") as fh:
            d_src = fh.read()
        self.assertNotIn("_health_list", s_src,
                         "设置页还留着健康列表 = 同一能力两处入口没合掉")
        self.assertIn("health_views.health_rows", d_src,
                      "首页没有走 health.views 渲染体检行 = 只搬了卡没接到共用文案层")
        self.assertIn("health.summarize()", d_src,
                      "首页没有真的探测体检项 = 卡片搬过去成了空壳")

    def test_panel_no_longer_inlines_rendering(self):
        # 「健康分」的内联检查随卡片搬到首页；这里改成量"设置页根本不碰健康渲染"
        self.assertNotIn("summarize()", self._segment("_build_health_pointer"))
        self.assertNotIn("mark = {", self._segment("_refresh_compat"))
        # tooltip 的**文本构造**不该留在面板（setToolTip 调用本身是控件 API，允许）
        self.assertNotIn("发布名称 ", self._segment("_refresh_drivers"))
        self.assertNotIn("2.58 GiB", self._segment("_export_driver"),
                         "规模声明文案还内联在面板里")

    def test_selection_check_happens_before_directory_dialog(self):
        """交互顺序钉子：没选中时**先**提示，不该先弹目录选择框。"""
        seg = self._segment("_export_driver")
        self.assertLess(seg.index("export_precheck"), seg.index("getExistingDirectory"))


if __name__ == "__main__":
    unittest.main()
