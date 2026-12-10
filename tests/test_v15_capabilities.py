"""v1.5 能力闭环单测：通用 GPU 监控、GameSession × CoreX 联动、A/B 抖动/Timer 指标。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_PKG_ROOT = _TESTS_DIR.parents[1]
for _p in (str(_TESTS_DIR), str(_PKG_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _env_guard  # noqa: F401 - 必须在任何项目导入前重定向 LOCALAPPDATA/APPDATA

from chudong_toolbox.modules.dashboard import ab_score, effect_ab, net_latency  # noqa: E402
from chudong_toolbox.modules.dashboard.usecases import panel_view as pv  # noqa: E402
from chudong_toolbox.modules.gamesession import engine as gs_engine, watcher as gs_watcher  # noqa: E402
from chudong_toolbox.modules.gpu import gpu_monitor  # noqa: E402


class TestUniversalGpuMonitor(unittest.TestCase):
    """AMD / Intel Windows 性能计数器兜底与 UI 渲染兼容。"""

    def test_query_gpu_falls_back_to_windows_perf_for_non_nvidia(self):
        fake_ps = mock.Mock(returncode=0, stdout=json.dumps({"util": 42.6, "mem_used": 1024.5}))
        fake_gpus = [{"index": 0, "name": "AMD Radeon RX 7800 XT", "vendor": "amd", "available": False}]
        with mock.patch.object(gpu_monitor._nvidia_binding, "query", return_value=None), \
             mock.patch.object(gpu_monitor, "_query_via_nvidia_smi", return_value={"available": False}), \
             mock.patch.object(gpu_monitor, "list_gpus", return_value=fake_gpus), \
             mock.patch.object(gpu_monitor.subprocess, "run", return_value=fake_ps):
            res = gpu_monitor.query_gpu(0)

        self.assertTrue(res["available"])
        self.assertEqual(res["vendor"], "amd")
        self.assertEqual(res["source"], "win_perf")
        self.assertAlmostEqual(res["util_pct"], 42.6)
        self.assertAlmostEqual(res["mem_used_mb"], 1024.5)
        self.assertIsNone(res["temp_c"])
        self.assertIsNone(res["mem_total_mb"])

        label, detail = pv.gpu_card_texts(res)
        self.assertIn("43% 负载", label)
        self.assertIn("AMD Radeon RX 7800 XT", label)
        self.assertIn("1024/— MB", detail)

    def test_query_gpu_never_fakes_zero_when_perf_unavailable(self):
        fake_ps = mock.Mock(returncode=0, stdout=json.dumps({"util": None, "mem_used": None}))
        with mock.patch.object(gpu_monitor._nvidia_binding, "query", return_value=None), \
             mock.patch.object(gpu_monitor, "_query_via_nvidia_smi", return_value={"available": False}), \
             mock.patch.object(gpu_monitor.subprocess, "run", return_value=fake_ps):
            res = gpu_monitor.query_gpu(0)
        self.assertFalse(res["available"])


class TestGameSessionCoreXIntegration(unittest.TestCase):
    """GameSession × CoreX 调度预设联动与退出回切。"""

    def test_normalize_and_fill_only_preserve_sched_preset(self):
        prev = gs_engine._normalize({"exe": "cs2.exe", "sched_preset": "P核优先"})
        self.assertEqual(prev["sched_preset"], "P核优先")
        merged = gs_engine._merge_profile_fill_only(prev, {"exe": "cs2.exe", "name": "CS2"})
        self.assertEqual(merged["sched_preset"], "P核优先")

    def test_apply_and_restore_sched_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            sess_path = os.path.join(td, "session.json")
            with mock.patch.object(gs_engine, "_SESSION_PATH", sess_path), \
                 mock.patch.object(gs_engine, "is_admin", return_value=True), \
                 mock.patch("chudong_toolbox.modules.sched.engine.cpu_threads",
                            return_value=[{"logical": 0, "group": 0, "efficiency": 0}]), \
                 mock.patch("chudong_toolbox.modules.sched.presets.resolve",
                            return_value={"ok": True, "logicals": [0, 2], "priority": 128, "io": None, "memory": None}), \
                 mock.patch("chudong_toolbox.modules.sched.engine.list_processes",
                            return_value=[{"pid": 5678, "name": "cs2.exe"}]), \
                 mock.patch("chudong_toolbox.modules.sched.engine.apply",
                            return_value={"ok": True, "msg": "applied"}) as m_apply:
                r = gs_engine.apply_sched_for_exe("cs2.exe", "FPS预设")
                self.assertIn("cs2.exe", gs_engine.list_session_exes())

            self.assertTrue(r["ok"])
            m_apply.assert_called_once_with(5678, logicals=[0, 2], priority=128, io=None, memory=None)

            # 回切失败时保留记录
            with mock.patch.object(gs_engine, "_SESSION_PATH", sess_path), \
                 mock.patch.object(gs_engine, "is_admin", return_value=True), \
                 mock.patch("chudong_toolbox.modules.sched.engine.prune_dead"), \
                 mock.patch("chudong_toolbox.modules.sched.engine.saved", return_value=True), \
                 mock.patch("chudong_toolbox.modules.sched.engine.restore",
                            return_value={"ok": False, "msg": "busy"}):
                r_fail = gs_engine.restore_sched_to_before("cs2.exe")
            self.assertFalse(r_fail["ok"])
            with mock.patch.object(gs_engine, "_SESSION_PATH", sess_path):
                self.assertIn("cs2.exe", gs_engine.list_session_exes())

            # 回切成功则清理记录
            with mock.patch.object(gs_engine, "_SESSION_PATH", sess_path), \
                 mock.patch.object(gs_engine, "is_admin", return_value=True), \
                 mock.patch("chudong_toolbox.modules.sched.engine.prune_dead"), \
                 mock.patch("chudong_toolbox.modules.sched.engine.saved", return_value=True), \
                 mock.patch("chudong_toolbox.modules.sched.engine.restore",
                            return_value={"ok": True, "msg": "restored"}):
                r_ok = gs_engine.restore_sched_to_before("cs2.exe")
            self.assertTrue(r_ok["ok"])
            with mock.patch.object(gs_engine, "_SESSION_PATH", sess_path):
                self.assertNotIn("cs2.exe", gs_engine.list_session_exes())

    def test_protected_process_is_rejected(self):
        with mock.patch.object(gs_engine, "is_admin", return_value=True):
            r = gs_engine.apply_sched_for_exe("csrss.exe", "任意预设")
        self.assertFalse(r["ok"])
        self.assertIn("受保护", r["msg"])

    def test_watcher_exit_calls_restore_sched(self):
        w = gs_watcher.GameSessionWatcher(
            restore_power_on_exit=False,
            restore_network_on_exit=False,
            restore_adapter_on_exit=False,
        )
        w._active = {"cs2.exe"}
        with mock.patch.object(gs_watcher, "running_exes", return_value=set()), \
             mock.patch.object(gs_engine, "load_profiles", return_value=[]), \
             mock.patch.object(gs_engine, "restore_sched_to_before",
                               return_value={"ok": True, "noop": False, "msg": "已回切 CoreX"}) as m_rs:
            w._tick_inner()
        m_rs.assert_called_once_with("cs2.exe")
        self.assertTrue(w.last_exit["ok"])
        self.assertIn("已回切 CoreX", w.last_exit["msg"])


class TestABJitterAndTimerMetrics(unittest.TestCase):
    """A/B 效果验证：多包抖动/丢包率、Timer 精度与第四维评分。"""

    def test_ping_stats_computes_avg_jitter_and_loss(self):
        replies = [
            {"ok": True, "latency_ms": 20},
            {"ok": True, "latency_ms": 26},
            {"ok": False, "latency_ms": None},
            {"ok": True, "latency_ms": 22},
        ]
        with mock.patch.object(net_latency, "ping_latency", side_effect=replies):
            st = net_latency.ping_stats("223.5.5.5", count=4)
        self.assertTrue(st["ok"])
        self.assertAlmostEqual(st["avg_ms"], 22.7)
        self.assertAlmostEqual(st["jitter_ms"], 5.0)
        self.assertAlmostEqual(st["loss_pct"], 25.0)

    def test_effect_ab_format_and_score_with_jitter_and_timer(self):
        before = {"ping_ms": 30, "avail_mb": 4000, "gpu_util": 60, "jitter_ms": 8.0, "timer_ms": 15.62}
        after = {"ping_ms": 22, "avail_mb": 4200, "gpu_util": 45, "jitter_ms": 2.0, "timer_ms": 1.0}
        summary = effect_ab.format_summary(before, after)
        self.assertIn("抖动 8.0→2.0ms（-6.0）", summary)
        self.assertIn("Timer 15.62→1.00ms", summary)

        sc = ab_score.score_compare(before, after)
        self.assertEqual(sc["verdict"], ab_score.VERDICT_BETTER)
        self.assertEqual(sc["score"], 4)
        self.assertEqual(len(sc["details"]), 4)

    def test_ab_score_keeps_three_details_when_jitter_absent(self):
        sc = ab_score.score_compare(
            {"ping_ms": 30, "avail_mb": 4000, "gpu_util": 40},
            {"ping_ms": 20, "avail_mb": 4200, "gpu_util": 40},
        )
        self.assertEqual(len(sc["details"]), 3)
        self.assertEqual(sc["score"], 2)


if __name__ == "__main__":
    unittest.main()
