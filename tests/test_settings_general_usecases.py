# -*- coding: utf-8 -*-
"""settings 常规设置用例层的判据（三期第三步收尾刀）。

钉 `usecases/general_view.py` 的规则与文案逐字一致，外加"不导入 Qt"的运行时判据
与面板接线静态核对。

## 为什么单独立一个 NoQt 判据

`general_view` 差一点就把 `core.theme` 拉进来了 —— 而 `core/theme.py:26-27` **顶层
import PySide6**。一旦引入，本模块的干净子进程判据必红，且会让"用例层可在无 Qt
环境测试"这条约定悄悄失效。所以这里既判"没拉进 Qt"，也判"模式常量没漂"。
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.settings.usecases import general_view as gv  # noqa: E402

_MOD = "chudong_toolbox.modules.settings.usecases.general_view"
_PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "settings", "panel.py")


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        code = ("import sys, importlib\n"
                f"importlib.import_module('{_MOD}')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")

    def test_no_qt_import_nodes(self):
        """按**导入节点**判（而不是扫字样）——docstring 里写"不 import PySide6"是合法的。"""
        path = os.path.join(BASE, "chudong_toolbox", "modules", "settings",
                            "usecases", "general_view.py")
        tree = ast.parse(open(path, encoding="utf-8").read())
        banned = {"PySide6", "shiboken6"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.assertNotIn(a.name.split(".")[0], banned, f"第 {node.lineno} 行")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], banned, f"第 {node.lineno} 行")
                self.assertNotEqual(node.module, "core.ui", f"第 {node.lineno} 行")


class TestThemeMapping(unittest.TestCase):
    def test_theme_index_matches_core_theme(self):
        """复制常量可以，漂移不行 —— 在**测试侧** import `core.theme`（它带 Qt，用例层不能碰）。"""
        from chudong_toolbox.core.theme import (MODE_DARK, MODE_LIGHT, MODE_SCHEDULE,
                                                MODE_SYSTEM)

        self.assertEqual(gv.THEME_INDEX,
                         {MODE_SYSTEM: 0, MODE_DARK: 1, MODE_LIGHT: 2, MODE_SCHEDULE: 3})
        # 反查：下拉文本映射出来的模式，必须都是 THEME_INDEX 认得的键
        for mode in gv.THEME_MODES.values():
            self.assertIn(mode, gv.THEME_INDEX)

    def test_theme_index_falls_back_to_system(self):
        self.assertEqual(gv.theme_index("不存在的模式"), 0)
        self.assertEqual(gv.theme_index("dark"), 1)

    def test_theme_mode_falls_back_to_system(self):
        self.assertEqual(gv.theme_mode("深色"), "dark")
        self.assertEqual(gv.theme_mode("不存在的文本"), "system")


class TestGpuIndex(unittest.TestCase):
    def test_available_keeps_index(self):
        self.assertEqual(gv.gpu_index_choice(1, [0, 1, 2]),
                         {"index": 1, "correct": False, "correct_to": None})

    def test_missing_falls_back_and_corrects(self):
        """对应卡被拔出 ⇒ 回退第一张**并纠正配置**（否则下次启动再走一遍回退）。"""
        self.assertEqual(gv.gpu_index_choice(5, [0, 1]),
                         {"index": 0, "correct": True, "correct_to": 0})

    def test_empty_available_does_not_touch(self):
        self.assertEqual(gv.gpu_index_choice(0, []),
                         {"index": None, "correct": False, "correct_to": None})

    def test_bad_value_tolerated(self):
        self.assertEqual(gv.gpu_index_choice(None, [0])["index"], 0)
        self.assertEqual(gv.gpu_index_choice("x", [0])["index"], 0)


class TestGsAuto(unittest.TestCase):
    def test_admin_keeps_value(self):
        self.assertEqual(gv.gs_auto_decision(True, True),
                         {"value": True, "alert": None})

    def test_non_admin_downgrades_with_alert(self):
        d = gv.gs_auto_decision(True, False)
        self.assertIs(d["value"], False)
        self.assertIn("该项未保存。", d["alert"]["body"])
        self.assertEqual(d["alert"]["level"], "warn")

    def test_unchecked_never_alerts(self):
        self.assertEqual(gv.gs_auto_decision(False, False),
                         {"value": False, "alert": None})

    def test_toggle_guard_reverts_only_for_non_admin(self):
        self.assertTrue(gv.gs_auto_toggle_guard(True, False)["revert"])
        self.assertFalse(gv.gs_auto_toggle_guard(True, True)["revert"])
        self.assertFalse(gv.gs_auto_toggle_guard(False, False)["revert"])


class TestAlerts(unittest.TestCase):
    def test_unsaved_alert_none_when_all_saved(self):
        self.assertIsNone(gv.unsaved_alert([]))

    def test_unsaved_alert_lists_keys_and_explains(self):
        a = gv.unsaved_alert(["minimize_to_tray", "log_level"])
        self.assertEqual(a["title"], "设置未完全保存")
        self.assertIn("minimize_to_tray、log_level", a["body"])
        self.assertIn("重启后会回到原样", a["body"])
        self.assertIn("%APPDATA%", a["body"])

    def test_saved_alert_wording(self):
        self.assertEqual(gv.saved_alert()["title"], "设置已保存")

    def test_schedule_invalid_alert_wording(self):
        self.assertEqual(gv.SCHEDULE_INVALID_ALERT["body"], "时间格式无效，未保存。")

    def test_backup_dir_display(self):
        self.assertEqual(gv.backup_dir_display("D:/x", "C:/app"), "D:/x")
        self.assertEqual(gv.backup_dir_display("", "C:/app"), "C:/app")


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.dirname(_PANEL)
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "ui_extra.py", "ui_sections.py", "ui_actions.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_sites_use_usecase_layer(self):
        for fn in ("_load_values", "_save_general", "_on_gs_auto_toggled",
                   "_on_theme_changed", "_save_schedule", "_build_general"):
            with self.subTest(fn=fn):
                self.assertIn("general_view", self._segment(fn), f"{fn} 没走用例层")

    def test_inline_wording_gone(self):
        """原内联**调用**必须消失 —— 否则同一句话有两处真相。

        注意断言要盯 `alert(...)` 的实参，不能只扫裸文案：`_save_general` 里有一段
        **注释**在解释"原先无条件弹「设置已保存」"这个历史缺陷，那属于该留的文档。
        """
        seg_sched = self._segment("_save_schedule")
        self.assertNotIn('alert(self, "定时切换"', seg_sched)
        self.assertNotIn("时间格式无效，未保存。", seg_sched)

        seg_save = self._segment("_save_general")
        self.assertNotIn('"设置未完全保存"', seg_save)
        self.assertNotIn('alert(self, "设置已保存"', seg_save)
        self.assertNotIn("该项未保存。", seg_save)

        self.assertNotIn("该项未保存。", self._segment("_on_gs_auto_toggled"))

    def test_theme_index_map_no_longer_inlined(self):
        """`{MODE_SYSTEM: 0, …}` 这串字面量在两处都该消失（都收敛到 `theme_index`）。"""
        for fn in ("_load_values", "_build_general"):
            with self.subTest(fn=fn):
                self.assertNotIn("MODE_SYSTEM: 0", self._segment(fn))

    def test_gs_auto_toggle_keeps_blocksignals(self):
        """取消勾选必须 blockSignals，否则 setChecked 会再触发 toggled 形成回环。"""
        seg = self._segment("_on_gs_auto_toggled")
        self.assertIn("blockSignals(True)", seg)
        self.assertIn("blockSignals(False)", seg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
