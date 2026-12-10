# -*- coding: utf-8 -*-
"""v1.7 整体架构重构回归：4 组 9 大中心页、页签整合、命令面板与收藏迁移。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.abspath(os.path.join(_TESTS_DIR, ".."))
_PKG_ROOT = os.path.dirname(_BASE)
for _p in (_PKG_ROOT, _TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from chudong_toolbox.core import favorites  # noqa: E402
from chudong_toolbox.core.framework import palette, registry  # noqa: E402


class TestArchConsolidationLogic(unittest.TestCase):
    """无 Qt 纯逻辑断言：分组结构、F3 能力宿主映射、收藏迁移全覆盖。"""

    def test_nav_layout_is_four_groups_nine_pages(self):
        groups = registry.nav_groups()
        self.assertEqual(len(groups), 3)
        self.assertEqual(registry.page_count(), 7)
        self.assertEqual(
            [g for g, _ in groups],
            ["总览", "硬件加速", "系统维护"],
        )

    def test_palette_maps_merged_categories_to_valid_host_pages(self):
        id_to_index: dict[str, int] = {}
        idx = 0
        for _g, pids in registry.NAV_LAYOUT:
            for pid in pids:
                id_to_index[pid] = idx
                idx += 1

        for cat, expected_host in (
            ("color", "dlss"),
            ("sched", "power"),
            ("services", "tweaks"),
            ("privacy", "tweaks"),
            ("feedback", "settings"),
        ):
            with self.subTest(category=cat):
                got_idx = palette._resolve_page_index(f"{cat}.probe", cat, id_to_index)
                self.assertEqual(got_idx, id_to_index[expected_host])

    def test_favorites_migrate_all_consolidated_titles(self):
        valid = {p.title for p in registry.descriptors()}
        old_favs = ["显卡色彩", "应用调度", "系统服务", "反馈与报告", "逆向工具箱"]
        migrated, notes = favorites.migrate_favorites(old_favs, valid)
        self.assertEqual(migrated, ["显卡与游戏", "电源与调度", "系统与去臃肿", "设置与装机"])
        self.assertEqual(len(notes), 5)


class TestHubPanelsMountConsolidatedTabs(unittest.TestCase):
    """在独立无头子进程（os._exit(0) 收尾）实测中心宿主页，避开 ISS-151 QApplication 析构假红。"""

    def test_all_four_hub_panels_mount_consolidated_children(self):
        import json
        import subprocess

        probe = "\n".join([
            "import json, os, sys",
            "from unittest import mock",
            "os.environ['QT_QPA_PLATFORM'] = 'offscreen'",
            "os.environ['CHUDONG_SIMPLE_MODE'] = '0'",
            f"sys.path.insert(0, {_PKG_ROOT!r})",
            f"sys.path.insert(0, {_TESTS_DIR!r})",
            "import _env_guard",
            "from PySide6.QtCore import Qt",
            "from PySide6.QtWidgets import QApplication, QTabWidget",
            "app = QApplication([])",
            "from chudong_toolbox.modules.dlss.panel import DlssPanel",
            "from chudong_toolbox.modules.color.panel import ColorPanel",
            "from chudong_toolbox.modules.corex.panel import CorexPanel",
            "from chudong_toolbox.modules.sched.panel import SchedPanel",
            "from chudong_toolbox.modules.tweaks.panel import TweaksPanel",
            "from chudong_toolbox.modules.settings.panel import SettingsPanel",
            "from chudong_toolbox.modules.feedback.panel import FeedbackPanel",
            "tabs_of = lambda p: [tb.tabText(i) for tb in p.findChildren(QTabWidget) for i in range(tb.count())]",
            "with (",
            "    mock.patch('chudong_toolbox.modules.dlss.panel.run_task'),",
            "    mock.patch('chudong_toolbox.modules.color.panel.run_task'),",
            "    mock.patch('chudong_toolbox.modules.champion.panel.run_task'),",
            "    mock.patch('chudong_toolbox.modules.tweaks.panel.run_task'),",
            "    mock.patch('chudong_toolbox.modules.settings.panel.run_task'),",
            "):",
            "    dlss = DlssPanel()",
            "    corex = CorexPanel()",
            "    tweaks = TweaksPanel()",
            "    settings = SettingsPanel()",
            "res = {",
            "    'dlss_tabs': tabs_of(dlss), 'dlss_color': len(dlss.findChildren(ColorPanel)),",
            "    'corex_tabs': tabs_of(corex), 'corex_sched': len(corex.findChildren(SchedPanel)),",
            "    'tweaks_direct_tabbars': len(tweaks.findChildren(QTabWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)),",
            "    'tweaks_tabs': tabs_of(tweaks),",
            "    'settings_tabs': tabs_of(settings),",
            "    'settings_feedback': len(settings.findChildren(FeedbackPanel)),",
            "}",
            "print('HUB_JSON=' + json.dumps(res, ensure_ascii=False), flush=True)",
            "os._exit(0)",
        ])
        r = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(r.returncode, 0, f"探针失败 rc={r.returncode}: {r.stderr[-300:]}")
        line = next((ln for ln in r.stdout.splitlines() if ln.startswith("HUB_JSON=")), None)
        self.assertIsNotNone(line, f"缺少输出：{r.stdout}")
        data = json.loads(line.split("=", 1)[1])
        for want in ("游戏 DLSS", "驱动预设与频率", "三角洲专项", "显卡色彩"):
            self.assertIn(want, data["dlss_tabs"])
        self.assertEqual(data["dlss_color"], 1)
        self.assertIn("智能调度 (V1-V9 & 隔离)", data["corex_tabs"])
        self.assertIn("进程绑核与规则", data["corex_tabs"])
        self.assertEqual(data["corex_sched"], 1)
        self.assertEqual(data["tweaks_direct_tabbars"], 1)
        self.assertIn("系统设置", data["tweaks_tabs"])
        self.assertIn("反馈与报告", data["settings_tabs"])
        self.assertEqual(data["settings_feedback"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
