# -*- coding: utf-8 -*-
"""dashboard 页用例层的单元判据（三期第三步第八刀，最后一页）。

两条铁律落到字面（docstring 是这么说的，测试就是这么钉的）：

* **绝不显示假 0**：``num_text(None)`` 是「—」，``num_text(0)`` 是 0——
  "读不到"与"测得 0"显示必须不同；
* **装饰不许连累数据**：网络瓦片的 spark 缺失只影响 sub 尾巴，数值照常。

其余：摘要四卡（GPU 子行四段拼接、无显卡分支）、监控三瓦片（mem/disk 的
None 分支）、GPU 监控卡两行、面板接线静态核对。
"""
from __future__ import annotations

import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.modules.dashboard.usecases import panel_view as pv  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_clean_process_import_pulls_no_qt(self):
        import subprocess

        code = ("import sys, importlib\n"
                "importlib.import_module('chudong_toolbox.modules.dashboard.usecases.panel_view')\n"
                "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
                "print('QT_LEAK=' + ','.join(bad))\n")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertEqual(line, ["QT_LEAK="], f"用例层把 Qt 拉进来了：{line}")


class TestNumText(unittest.TestCase):
    def test_none_is_dash_not_zero(self):
        """绝不显示假 0：None（读不到）→ —；0（真实测量）→ 0。"""
        self.assertEqual(pv.num_text(None), "—")
        self.assertEqual(pv.num_text(None, 0, "°C"), "—°C")
        self.assertEqual(pv.num_text(0), "0")

    def test_digits_and_suffix(self):
        # ⚠ 原实现就是 f-string 的银行家舍入（32.5 → 32）——测试钉的是**既有行为**，
        # 不是理想舍入；想换成四舍五入属于功能变更，得单独提。
        self.assertEqual(pv.num_text(32.5, 0, "%"), "32%")
        self.assertEqual(pv.num_text(32.6, 0, "%"), "33%")
        self.assertEqual(pv.num_text(32.5, 1, " GB"), "32.5 GB")


class TestSummaryCards(unittest.TestCase):
    def _data(self, **kw):
        base = {"cpu": {"name": "AMD Ryzen 9", "cores": 16, "threads": 32},
                "memory_gb": 15.36,
                "os": {"caption": "Windows 11", "version": "10.0.26200"},
                "gpus": [{"driver_desc": "NVIDIA RTX 4060", "vram_mb": 8188,
                          "driver_version": "566.36", "pci_id": "10DE:2882"}]}
        base.update(kw)
        return base

    def test_four_cards_with_gpu_sub_parts(self):
        c = pv.summary_cards(self._data())
        self.assertEqual(c["cpu"], ("AMD Ryzen 9", "16 核 / 32 线程"))
        self.assertEqual(c["mem"], ("15.4 GiB", ""))
        self.assertEqual(c["os"], ("Windows 11", "版本 10.0.26200"))
        self.assertEqual(c["gpu"][0], "NVIDIA RTX 4060")
        self.assertEqual(c["gpu"][1], "8 GB 显存 · 驱动 566.36 · PCI 10DE:2882")

    def test_multi_gpu_appends_count(self):
        data = self._data(gpus=[{"driver_desc": "A"}, {"driver_desc": "B"}])
        self.assertEqual(pv.summary_cards(data)["gpu"][1], "共 2 个适配器")

    def test_no_gpu_is_stated(self):
        c = pv.summary_cards(self._data(gpus=[]))
        self.assertEqual(c["gpu"], ("未检测到独立显卡", ""))

    def test_missing_keys_have_defaults(self):
        c = pv.summary_cards({})
        self.assertEqual(c["cpu"][0], "Unknown")
        self.assertEqual(c["mem"], ("0.0 GiB", ""))
        self.assertEqual(c["gpu"], ("未检测到独立显卡", ""))


class TestSummaryFailed(unittest.TestCase):
    def test_all_cards_state_unknown(self):
        c = pv.summary_cards_failed()
        self.assertEqual(c["cpu"], ("未知", ""))
        self.assertEqual(c["mem"], ("—", ""))
        self.assertEqual(c["os"], ("未知", ""))
        self.assertEqual(c["gpu"], ("未知", ""))


class TestMonitorTiles(unittest.TestCase):
    def test_normal_values(self):
        tiles = pv.monitor_tiles({"cpu": 23.4,
                                  "mem": {"used_percent": 61.2,
                                          "used_bytes": 8 * 1024 ** 3,
                                          "total_bytes": 16 * 1024 ** 3},
                                  "disk": {"percent": 71, "free_gb": 128.4}})
        self.assertEqual(tiles["cpu"], ("23%", "实时占用"))
        self.assertEqual(tiles["mem"], ("61%", "8.0 / 16.0 GB"))
        self.assertEqual(tiles["disk"], ("71%", "可用 128 GB"))

    def test_none_bytes_shows_dash(self):
        tiles = pv.monitor_tiles({"mem": {"used_percent": 50}, "disk": {"percent": 5}})
        self.assertEqual(tiles["mem"], ("50%", "—"))
        self.assertEqual(tiles["disk"], ("5%", "—"))


class TestGpuTile(unittest.TestCase):
    def test_live_available(self):
        value, sub = pv.gpu_tile_live({"available": True, "util_pct": 37,
                                       "temp_c": 61})
        self.assertEqual(value, "37%")
        self.assertEqual(sub, "61°C")

    def test_live_unavailable(self):
        value, sub = pv.gpu_tile_live({"available": False, "msg": "no nvml"})
        self.assertEqual((value, sub), ("—", "no nvml"))

    def test_card_texts_available(self):
        st = {"available": True, "util_pct": 37, "name": "RTX 4060",
              "temp_c": 61, "power_w": 45.5, "fan_pct": None,
              "sm_clock_mhz": 2610, "mem_clock_mhz": 8500,
              "mem_used_mb": 1024, "mem_total_mb": 8188}
        label, detail = pv.gpu_card_texts(st)
        self.assertEqual(label, "37% 负载 · RTX 4060")
        # fan_pct=None ⇒ 「—%」，绝不显示假 0
        self.assertIn("风扇 —%（无风扇则 —）", detail)
        self.assertIn("温度 61°C · 功耗 46W", detail)
        self.assertIn("显存占用 1024/8188 MB", detail)

    def test_card_texts_unavailable(self):
        label, detail = pv.gpu_card_texts({"available": False})
        self.assertEqual(label, "不可用")
        self.assertIn("未检测到 NVIDIA GPU", detail)


class TestNetTile(unittest.TestCase):
    def test_success_with_quality_and_spark(self):
        value, sub = pv.net_tile({"ok": True, "latency_ms": 12}, "www.baidu.com",
                                 quality="优秀", spark="▁▂▄")
        self.assertEqual(value, "12 ms")
        self.assertEqual(sub, "www.baidu.com · 优秀 · ▁▂▄")

    def test_success_without_spark(self):
        _, sub = pv.net_tile({"ok": True, "latency_ms": 12}, "h", quality="优秀")
        self.assertEqual(sub, "h · 优秀")

    def test_failure_reports_message(self):
        value, sub = pv.net_tile({"ok": False, "msg": "无响应"}, "h", quality="优秀")
        self.assertEqual((value, sub), ("—", "h · 无响应"))


    def test_net_sub_with_spark_appends_only_when_present(self):
        self.assertEqual(pv.net_sub_with_spark("h · 优秀", "▁▂▄"), "h · 优秀 · ▁▂▄")
        self.assertEqual(pv.net_sub_with_spark("h · 优秀", ""), "h · 优秀")


class TestPanelWiring(unittest.TestCase):
    def _segment(self, fn: str) -> str:
        root = os.path.join(BASE, "chudong_toolbox", "modules", "dashboard")
        src = "\n".join(
            open(os.path.join(root, f), encoding="utf-8").read()
            for f in ("panel.py", "sections_monitor.py", "sections_ab.py", "sections_gs_ui.py", "sections_gs_ops.py")
        )
        return src.split(f"def {fn}")[1].split("\n    def ")[0]

    def test_five_sites_use_usecase_layer(self):
        for fn in ("_on_summary", "_monitor_tick", "_gpu_tick", "_update_gpu_card",
                   "_net_tick"):
            with self.subTest(fn=fn):
                self.assertIn("panel_view", self._segment(fn), f"{fn} 没走用例层")

    def test_rendering_no_longer_inlined(self):
        self.assertNotIn("核 / ", self._segment("_on_summary"))
        self.assertNotIn("GB 显存", self._segment("_on_summary"))
        self.assertNotIn("1024 ** 3", self._segment("_monitor_tick"),
                         "GiB 换算还内联在面板里")
        self.assertNotIn("nvidia-smi 不可用", self._segment("_update_gpu_card"))
        self.assertNotIn("_num_text", self._segment("_gpu_tick"))


if __name__ == "__main__":
    unittest.main()
