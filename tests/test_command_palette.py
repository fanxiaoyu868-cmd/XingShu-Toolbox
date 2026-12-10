"""全局命令面板（Ctrl+K）纯逻辑 + Qt 接线单测。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_PKG_ROOT = _TESTS_DIR.parents[1]
for _p in (str(_TESTS_DIR), str(_PKG_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: F401 - 必须在任何项目导入前重定向 LOCALAPPDATA/APPDATA

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from chudong_toolbox.core.framework import palette, registry  # noqa: E402


class TestPaletteNoQt(unittest.TestCase):
    """命令面板索引与匹配层必须零 Qt 依赖。"""

    def test_clean_subprocess_imports_no_pyside6(self):
        code = (
            "import sys; "
            f"sys.path.insert(0, {str(_PKG_ROOT)!r}); "
            "import chudong_toolbox.core.framework.palette as p; "
            "qt = [m for m in sys.modules if m.startswith('PySide6')]; "
            "print('QT=' + str(len(qt)))"
        )
        r = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, check=True,
        )
        self.assertIn("QT=0", r.stdout)


class TestPaletteIndexAndSearch(unittest.TestCase):
    """build_palette_entries 与 search_palette 的核心行为。"""

    def test_entries_cover_all_pages_actions_and_capabilities(self):
        entries = palette.build_palette_entries(include_capabilities=True)
        pages = [e for e in entries if e.kind == palette.KIND_PAGE]
        actions = [e for e in entries if e.kind == palette.KIND_ACTION]
        caps = [e for e in entries if e.kind == palette.KIND_CAPABILITY]

        self.assertEqual(len(pages), registry.page_count())
        self.assertEqual([p.page_index for p in pages], list(range(registry.page_count())))
        self.assertGreaterEqual(len(actions), 3)
        self.assertGreater(len(caps), 20)

    def test_empty_query_returns_pages_and_actions_only(self):
        entries = palette.build_palette_entries(include_capabilities=True)
        hits = palette.search_palette(entries, "")
        self.assertTrue(hits)
        self.assertTrue(all(h.kind in (palette.KIND_PAGE, palette.KIND_ACTION) for h in hits))

    def test_multi_token_and_ranking(self):
        entries = [
            palette.PaletteItem(
                id="cap:net.dns", kind=palette.KIND_CAPABILITY,
                title="DNS 延迟优化", subtitle="network · 低风险",
                group="优化项与能力", page_index=5, keywords=("dns", "network"),
            ),
            palette.PaletteItem(
                id="page:network", kind=palette.KIND_PAGE,
                title="网络加速", subtitle="DNS / TCP / 网卡优化",
                group="网络与外设", page_index=5, keywords=("dns", "tcp"),
            ),
            palette.PaletteItem(
                id="action:rollback_center", kind=palette.KIND_ACTION,
                title="我的改动：盘点与精准回滚", subtitle="查看并还原",
                group="快捷动作", page_index=0, keywords=("rollback", "回滚"),
                action_id="rollback_center",
            ),
        ]
        # 精确/前缀命中排第一
        hits = palette.search_palette(entries, "网络加速")
        self.assertEqual(hits[0].id, "page:network")

        # 多词 AND 过滤
        hits2 = palette.search_palette(entries, "dns 延迟")
        self.assertEqual([h.id for h in hits2], ["cap:net.dns"])

        # 快捷动作按英文关键词命中
        hits3 = palette.search_palette(entries, "rollback")
        self.assertEqual([h.id for h in hits3], ["action:rollback_center"])

        # limit <= 0 返回空
        self.assertEqual(palette.search_palette(entries, "dns", limit=0), [])


class TestCommandPaletteDialogUI(unittest.TestCase):
    """Qt 命令面板对话框的过滤与选中返回。"""

    def test_dialog_filters_and_accepts_first_hit(self):
        from PySide6.QtWidgets import QApplication
        from chudong_toolbox.core.app import _CommandPaletteDialog

        app = QApplication.instance() or QApplication([])
        entries = palette.build_palette_entries(include_capabilities=False)
        dlg = _CommandPaletteDialog(entries)
        try:
            dlg._input.setText("rollback")
            app.processEvents()
            self.assertGreaterEqual(dlg._list.count(), 1)
            dlg._accept_item(dlg._list.currentItem())
            self.assertIsNotNone(dlg.selected_item)
            self.assertEqual(dlg.selected_item.action_id, "rollback_center")
        finally:
            dlg.close()
            dlg.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
