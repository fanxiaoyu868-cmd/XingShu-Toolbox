# -*- coding: utf-8 -*-
"""sched 页用例层的单元判据（三期第三步第七刀）。

钉三份渲染逐字一致：
* 拓扑文本：首行四字段、CCD 三态（有 / AMD 读取失败 / 非 AMD）、拓扑告警、
  能效等级两态、核心绑定不可用原因行；
* 追踪行：**四态标注**——「未核对」不能偷偷当成「已退出」（ISS-059 族：
  显示层的假状态）；
* 进程过滤：大小写不敏感包含匹配、空键全量。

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

from chudong_toolbox.modules.sched.usecases import panel_views as pv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.sched.usecases.panel_views')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestTopoText(unittest.TestCase):
    _TOPO = {"name": "AMD Ryzen 9 7945HX", "vendor": "AMD", "physical": 16,
             "logical": 32, "threads": [1] * 32}

    def test_first_line_four_fields(self):
        text = pv.topo_text(self._TOPO, {}, affinity_ok=True, why="")
        self.assertTrue(text.startswith(
            "AMD Ryzen 9 7945HX　厂商：AMD　物理核心：16　逻辑处理器：32"), text)

    def test_ccd_groups_when_present(self):
        text = pv.topo_text({**self._TOPO, "ccds": [[1] * 8, [1] * 8]}, {},
                            affinity_ok=True, why="")
        self.assertIn("CCD 分组：CCD0：8 线程　CCD1：8 线程", text)

    def test_amd_without_ccds_says_read_failed(self):
        text = pv.topo_text(self._TOPO, {}, affinity_ok=True, why="")
        self.assertIn("CCD 分组：读取失败（已按厂商门禁跳过）", text)

    def test_non_amd_says_not_applicable(self):
        topo = {"name": "Intel i9", "vendor": "Intel", "physical": 8, "logical": 16,
                "threads": [1] * 16}
        text = pv.topo_text(topo, {}, affinity_ok=True, why="")
        self.assertIn("CCD 分组：非 AMD 平台不适用", text)

    def test_topo_error_line(self):
        text = pv.topo_text({**self._TOPO, "error": "partial read"}, {},
                            affinity_ok=True, why="")
        self.assertIn("拓扑读取告警：partial read", text)

    def test_efficiency_classes_two_modes(self):
        multi = {1: [1, 2], 0: [3, 4, 5]}
        text = pv.topo_text(self._TOPO, multi, affinity_ok=True, why="")
        self.assertIn("能效等级（Windows EfficiencyClass，值越大性能越高）：", text)
        self.assertIn("等级 1：2 线程　等级 0：3 线程", text)
        single = pv.topo_text(self._TOPO, {0: [1] * 32}, affinity_ok=True, why="")
        self.assertIn("能效等级：单档（本机不区分性能核 / 能效核）", single)

    def test_affinity_unavailable_line(self):
        text = pv.topo_text(self._TOPO, {}, affinity_ok=False, why="多处理器组机器")
        self.assertIn("核心绑定不可用：多处理器组机器", text)


class TestFilteredProcesses(unittest.TestCase):
    _PROCS = [{"name": "chrome.exe", "pid": 1}, {"name": "cs2.exe", "pid": 2},
              {"name": "ChromeHelper.exe", "pid": 3}]

    def test_empty_key_returns_all(self):
        self.assertEqual(len(pv.filtered_processes(self._PROCS, "")), 3)
        self.assertEqual(len(pv.filtered_processes(self._PROCS, "  ")), 3)

    def test_case_insensitive_contains(self):
        names = [p["name"] for p in pv.filtered_processes(self._PROCS, "CHROME")]
        self.assertEqual(names, ["chrome.exe", "ChromeHelper.exe"])

    def test_none_procs_is_empty(self):
        self.assertEqual(pv.filtered_processes(None, ""), [])


class TestTrackedNotes(unittest.TestCase):
    _TRACKED = [{"name": "game.exe", "pid": 100}, {"name": "old.exe", "pid": 200},
                {"name": "reused.exe", "pid": 300}]

    def test_four_states(self):
        procs = [{"name": "game.exe", "pid": 100},          # 在运行
                 {"name": "other.exe", "pid": 300}]          # PID 300 现在属于别人
        rows = pv.tracked_notes(self._TRACKED, procs)
        self.assertIn("在运行", rows[0]["text"])
        self.assertIn("已退出（设置随进程消失，无需恢复）", rows[1]["text"])
        self.assertIn("PID 现在属于 other.exe", rows[2]["text"])

    def test_untracked_is_not_assumed_dead(self):
        """procs is None ⇒ 未核对——**不许当成已退出**（ISS-059 族：假状态）。"""
        rows = pv.tracked_notes(self._TRACKED, None)
        self.assertIn("未核对（还没读到进程表）", rows[0]["text"])
        self.assertNotIn("已退出", rows[0]["text"])

    def test_row_format_matches_old(self):
        rows = pv.tracked_notes([{"name": "game.exe", "pid": 100}], [])
        self.assertEqual(rows[0]["text"], "game.exe    (PID 100)    —  已退出（设置随进程消失，无需恢复）")

    def test_bad_pid_becomes_zero(self):
        rows = pv.tracked_notes([{"name": "x", "pid": "not-a-number"}], [])
        self.assertIn("(PID 0)", rows[0]["text"])

    def test_empty_tracked_is_empty(self):
        self.assertEqual(pv.tracked_notes([], []), [])


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        p = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "panel.py")
        with open(p, encoding="utf-8") as fh:
            src = fh.read()
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_three_sites_use_usecase_layer(self):
        for fn in ("_on_collected", "_render_processes", "_render_tracked"):
            with self.subTest(fn=fn):
                self.assertIn("panel_views", self._segment(fn), f"{fn} 没走用例层")

    def test_rendering_no_longer_inlined(self):
        self.assertNotIn("CCD 分组：", self._segment("_on_collected"))
        self.assertNotIn("未核对（", self._segment("_render_tracked"))
        self.assertNotIn(".lower()", self._segment("_render_processes"))


if __name__ == "__main__":
    unittest.main()
