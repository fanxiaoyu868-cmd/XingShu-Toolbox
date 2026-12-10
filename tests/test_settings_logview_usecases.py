# -*- coding: utf-8 -*-
"""设置页「日志查看」卡片用例层的单元判据（C1 面板接线，四期后续）。

钉的规则：
* ``level_param``：「全部」→ None（不过滤）；其余级别原样传；
* ``status_text`` 三态：读不到（原因如实显示）/ **截断必须说明只看得到尾部**
  （不写清就是冒充全量）/ 级别滤掉的行数要可见（"没看到"与"被滤掉"是两种事实）；
* ``path_text``：文件 + 目录两段；
* 面板接线静态核对（卡片存在、刷新走用例层、构建期信号防御在位）。

外加"不导入 Qt"的运行时判据。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.settings.usecases import log_view as lv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.settings.usecases.log_view')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestLevelParam(unittest.TestCase):
    def test_all_means_no_filter(self):
        self.assertIsNone(lv.level_param("全部"))
        self.assertIsNone(lv.level_param(""))

    def test_real_levels_pass_through(self):
        for x in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            self.assertEqual(lv.level_param(x), x)

    def test_options_constant_shared(self):
        """下拉文案与行数选项是常量——面板与测试引用同一份，改一处不漂移。"""
        self.assertIn("全部", lv.LEVEL_OPTIONS)
        self.assertIn(400, lv.LINES_OPTIONS)


class TestStatusText(unittest.TestCase):
    def test_missing_file_shows_reason(self):
        stats = {"exists": False, "error": "日志文件还不存在（本工具还没写过日志）"}
        self.assertIn("还不存在", lv.status_text(stats))

    def test_truncation_is_stated_not_hidden(self):
        """截断**必须**说明——只看得到尾部一段不写清，用户会当成全量日志。"""
        stats = {"exists": True, "shown": 400, "total": 800,
                 "truncated": True, "dropped_by_level": 0, "error": ""}
        text = lv.status_text(stats)
        self.assertIn("显示 400 行", text)
        self.assertIn("尾部", text)
        self.assertIn("800", text)

    def test_level_drops_are_visible(self):
        """被级别滤掉的行数要可见——"没看到错误"与"错误被滤掉了"是两种事实。"""
        stats = {"exists": True, "shown": 12, "total": 100,
                 "truncated": False, "dropped_by_level": 88, "error": ""}
        text = lv.status_text(stats)
        self.assertIn("显示 12 行", text)
        self.assertIn("滤掉 88 行", text)

    def test_normal_plain_line(self):
        stats = {"exists": True, "shown": 7, "total": 7,
                 "truncated": False, "dropped_by_level": 0, "error": ""}
        self.assertEqual(lv.status_text(stats), "显示 7 行。")


class TestPathText(unittest.TestCase):
    def test_two_lines(self):
        text = lv.path_text(r"C:\logs\chudong.log", r"C:\logs")
        self.assertIn(r"当前文件：C:\logs\chudong.log", text)
        self.assertIn(r"日志目录：C:\logs", text)


class TestPanelWiring(unittest.TestCase):
    def _panel_src(self) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "settings")
        parts = []
        for fn in ("panel.py", "ui_extra.py"):
            with open(os.path.join(root, fn), encoding="utf-8") as fh:
                parts.append(fh.read())
        return "\n".join(parts)

    def test_card_exists_and_mounted(self):
        src = self._panel_src()
        self.assertIn("def _build_logview", src, "日志查看卡片不存在")
        #: 这里原来钉的是字面量 `root.addWidget(self._build_logview())` ——
        #: 它把「挂进界面了」和「挂在某一个具体容器上」混为一谈，
        #: 设置页 2026-10-09 改成 4 个标签页（ISS-137）就把它撞红了。
        #: 意图是"这张卡片确实进了界面"，那就按意图量：它必须在 _init_ui 里被调用过。
        #: （结构层面的真覆盖在 verify_ui_geometry：它现在会逐个切标签页量控件。）
        body = src.split("def _init_ui")[1].split("def _scroll_tab")[0]
        self.assertIn("self._build_logview()", body, "卡片没在 _init_ui 里挂进界面")

    def test_refresh_goes_through_usecase_layer(self):
        src = self._panel_src().split("def _refresh_log_view")[1].split("\n    def ")[0]
        self.assertIn("log_view", src, "刷新没走用例层")
        self.assertIn("read_tail", src, "执行面（read_tail）不在")

    def test_build_time_signal_guard_present(self):
        """combo 的 addItems/setCurrentText 会触发 currentIndexChanged——
        构建期刷新时文本区还没建，防御必须存在（与 _freq_render 同款）。"""
        src = self._panel_src().split("def _refresh_log_view")[1].split("\n    def ")[0]
        self.assertIn('hasattr(self, "_logview_text")', src)


if __name__ == "__main__":
    unittest.main()
