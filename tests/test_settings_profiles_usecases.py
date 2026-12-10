# -*- coding: utf-8 -*-
"""配置档用例层的单元判据（三期第三步第二刀）。

钉的是"抽取前后逐字一致"的渲染与三条前置规则：
* 导出行（msg + unsure + unknown_asked）；
* 对照行（桶顺序、名字列表的 12 项省略、高风险行、来源机器行、失败单行）；
* 应用前置校验三条规则（**含提示级别差异**：第一条 warn、第二条默认）；
* 确认文案的计数与"不回滚已应用项"声明；
* 应用结果行（三个桶只在非空时出现）。

外加"不导入 Qt"的运行时判据（干净子进程）。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.settings.usecases import profiles_view as pv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_import_nodes_point_away_from_qt(self):
        import ast

        banned = ("PySide6", "core.ui", "shiboken")
        with open(pv.__file__, encoding="utf-8") as fh:
            src = fh.read()
        for node in ast.walk(ast.parse(src)):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            for m in mods:
                self.assertFalse(any(m == b or m.endswith("." + b) or m.startswith(b + ".")
                                     for b in banned), f"用例层导入了 Qt：{m}")

    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.settings.usecases.profiles_view')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestExportRows(unittest.TestCase):
    def test_minimal_success(self):
        self.assertEqual(pv.export_rows({"ok": True, "msg": "已导出 90 项"}),
                         ["已导出 90 项"])

    def test_missing_msg_falls_back(self):
        self.assertEqual(pv.export_rows({}), ["导出未返回结果"])

    def test_unsure_and_unknown_asked_lines(self):
        rows = pv.export_rows({"ok": True, "msg": "m", "unsure": [1, 2],
                               "unknown_asked": ["a"]})
        self.assertEqual(rows, ["m", "其中 2 项本机读不出状态（照实记录）",
                                "点名的 1 个 id 本机没有对应卡片"])


class TestPlanRows(unittest.TestCase):
    def _res(self, **kw):
        base = {"ok": True, "msg": "对照完成", "buckets": {}, "high_risk_change": [],
                "meta": {}}
        base.update(kw)
        return base

    def test_failure_single_line(self):
        self.assertEqual(pv.plan_rows({"ok": False, "msg": "文件损坏"}),
                         ["对照失败：文件损坏"])
        self.assertEqual(pv.plan_rows({"ok": False}), ["对照失败：未返回结果"])

    def test_bucket_order_and_labels(self):
        res = self._res(buckets={"same": [{"id": "s1", "name": "同项"}],
                                 "change": [{"id": "c1", "name": "改项"}]})
        self.assertEqual(pv.plan_rows(res), ["对照完成", "会改动 1 项：改项", "已相同 1 项：同项"])
        # 空桶不出现
        self.assertEqual(pv.plan_rows(self._res(buckets={})), ["对照完成"])

    def test_unknown_bucket_label(self):
        res = self._res(buckets={"unknown": [{"id": "u1"}]})   # 无 name 用 id
        self.assertEqual(pv.plan_rows(res)[1], "本机没有这张卡 1 项：u1")

    def test_twelve_name_limit_with_ellipsis(self):
        rows = [{"id": f"i{i}", "name": f"n{i}"} for i in range(13)]
        line = pv.plan_rows(self._res(buckets={"change": rows}))[1]
        self.assertIn("会改动 13 项：", line)
        self.assertTrue(line.endswith("…"), line)
        self.assertEqual(line.count("、"), 11, "12 个名字 = 11 个顿号")

    def test_high_risk_and_meta_lines(self):
        res = self._res(high_risk_change=[{"id": "h1", "name": "高危"}],
                        meta={"hostname": "PC-A", "app_version": "1.2.78"})
        rows = pv.plan_rows(res)
        self.assertIn("⚠ 高风险且会改动：高危", rows)
        self.assertIn("来源机器：PC-A / 版本 1.2.78", rows)

    def test_meta_missing_fields_use_dash(self):
        rows = pv.plan_rows(self._res(meta={"hostname": "PC-A"}))
        self.assertIn("来源机器：PC-A / 版本 —", rows)


class TestApplyPrecheck(unittest.TestCase):
    def test_no_plan_is_refused_with_warn_level(self):
        c = pv.apply_precheck("", None)
        self.assertFalse(c["allow"])
        self.assertEqual(c["warn_level"], "warn")
        self.assertIn("没看过差异就批量写系统", c["body"])

    def test_no_change_bucket_is_refused_without_warn_level(self):
        c = pv.apply_precheck("/tmp/x.json", {"buckets": {"same": [1]}})
        self.assertFalse(c["allow"])
        self.assertEqual(c["warn_level"], "", "抽取前这条是默认级别，别升成 warn")
        self.assertIn("无需应用", c["body"])

    def test_allow_carries_counts_and_no_rollback_note(self):
        plan = {"buckets": {"change": [1, 2, 3], "same": [1], "unknown": [1, 2],
                            "need_admin": [], "unsure": [1]},
                "high_risk_change": [1]}
        c = pv.apply_precheck("/tmp/x.json", plan)
        self.assertTrue(c["allow"])
        self.assertTrue(c["danger"])
        self.assertIn("将按配置档改动 3 项系统设置（其中高风险 1 项）。", c["body"])
        self.assertIn("已相同 1", c["body"])
        self.assertIn("本机没有 2", c["body"])
        self.assertIn("需管理员 0", c["body"])
        self.assertIn("读不出依据 1", c["body"])
        self.assertIn("不会回滚已应用项", c["body"])


class TestApplyRows(unittest.TestCase):
    def test_rows_only_for_non_empty_buckets(self):
        res = {"msg": "已应用 2 项", "applied": [1, 2], "failed": [], "skipped": [1]}
        self.assertEqual(pv.apply_rows(res), ["已应用 2 项", "已应用 2 项", "未动 1 项"])

    def test_missing_msg_falls_back(self):
        self.assertEqual(pv.apply_rows({}), ["应用未返回结果"])


class TestPanelWiring(unittest.TestCase):
    """面板侧静态核对：四个方法都走用例层，且渲染逻辑不再内联。"""

    def _segment(self, fn: str) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "settings")
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "ui_extra.py", "ui_sections.py", "ui_actions.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_panel_uses_usecase_layer(self):
        for fn in ("_export_profile", "_plan_profile", "_apply_profile"):
            with self.subTest(fn=fn):
                seg = self._segment(fn)
                self.assertIn("profiles_view", seg, f"{fn} 没走用例层")

    def test_panel_no_longer_inlines_bucket_rendering(self):
        seg = self._segment("_plan_profile")
        self.assertNotIn("会改动", seg, "桶渲染还内联在面板里")
        self.assertNotIn("高风险且会改动", seg)


if __name__ == "__main__":
    unittest.main()
