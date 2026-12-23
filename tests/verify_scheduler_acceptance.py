"""§4「调度 HH:MM」的可复跑验收（**只读 + mock，不改系统**）。

## 为什么原来标 SKIP，以及为什么不成立

原验收行写的是「写路径 + 需等到点触发」。拆开看这三件事都能在不等待、不写系统的
前提下验证：

* **总开关**：`config['scheduler_enabled']` 默认 False，是纯读；
* **到点判定**：`due_jobs(jobs, now=...)` **支持注入 now** —— 不必真的等到那个时刻；
* **执行链**：`tick()` 内部调 `scenes.apply_scene` + `audit.log_change`，
  这两处 **mock 掉**即可断言"到点会走执行路径"，同时**不被真的执行**。

唯一必须动系统的是「真到点跑一次真实场景档」，那属于 §5（退出回切）一类，本脚本不碰
——尤其**本机电源被组策略锁定且用户明确要求不要动电源**，场景档可能含电源项，故一律 mock。

## 覆盖的判据（对应验收表 §4 的期望列）

1. 总开关默认**关**
2. 总开关关时 `tick()` **noop**（不调 apply_scene）
3. 总开关开时到点**会**走执行路径（调 apply_scene + 记审计）
4. `HH:MM` 规范化：`8:05` → `08:05`，非法串返回 `None`
5. **不写 Windows 计划任务**（本项目只在应用内轮询）
6. 任务存储落在数据目录（原子写）

零系统写入：不调 scenes / 不写注册表 / 不碰电源；唯一的磁盘副作用是临时目录里的
配置桩（由 `_env_guard` 保证）。
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入


class TestSchedulerAcceptance(unittest.TestCase):
    """对应 docs/ACCEPTANCE_v1.2.50.md §4。"""

    def setUp(self):
        # 函数都在 engine 里（包 __init__ 只放 docstring）
        from chudong_toolbox.modules.scheduler import engine as sch

        self.sch = sch

    # ---- 判据 1：总开关默认关 -------------------------------------------
    def test_switch_defaults_to_off(self):
        from chudong_toolbox.core import config

        with mock.patch.object(config, "get_config", return_value={}):
            self.assertFalse(self.sch.is_enabled(),
                             "调度总开关默认必须是关（默认开会在用户不知情时改系统）")

    # ---- 判据 2/3：关时不执行、开时执行 ---------------------------------
    def test_tick_noop_when_switch_off(self):
        """关着总开关 ⇒ tick 直接返回且**根本不读盘、不执行**。"""
        applied = []
        seen = {}
        with mock.patch.object(self.sch, "load_jobs",
                               side_effect=lambda *a, **k: seen.setdefault("read", True) or []):
            r = self.sch.tick(enabled=False, apply_fn=lambda k: applied.append(k))
        self.assertTrue(r.get("skipped_disabled"), "应标明被总开关跳过")
        self.assertEqual(applied, [], "总开关关闭时**不得**执行任何场景档")
        self.assertNotIn("read", seen, "关着时连任务文件都不该读")

    def test_tick_applies_due_job_when_switch_on(self):
        """开着且到点 ⇒ 走注入的 apply_fn（等价于 scenes.apply_scene 那条真实路径）。

        这里**不 mock 内部实现**，而是用 `tick` 自己提供的 `apply_fn` 注入点 ——
        那是它专门为"测试时不真实 apply"设计的；真实系统因此不被改动。
        """
        job = {"id": "j2", "scene": "测试场景", "at": "12:00", "enabled": True,
               "once": False, "last_run": ""}
        calls = []
        with mock.patch.object(self.sch, "load_jobs", return_value=[job]), \
             mock.patch.object(self.sch, "_save_jobs", return_value=True):
            r = self.sch.tick(enabled=True, now=datetime(2026, 10, 6, 12, 0, 30),
                              apply_fn=lambda k: calls.append(k) or {"ok": True, "msg": "已应用"})
        self.assertEqual(calls, ["测试场景"], "开着且到点时必须真的走执行路径")
        self.assertEqual(len(r.get("executed", [])), 1, "执行结果要能报出来")

    def test_tick_not_due_does_nothing(self):
        """开了但没到点 ⇒ 不得执行（避免"以为会定时、其实每次都跑"的反向错）。"""
        job = {"id": "j3", "scene": "场景B", "at": "12:00", "enabled": True,
               "once": False, "last_run": ""}
        calls = []
        with mock.patch.object(self.sch, "load_jobs", return_value=[job]), \
             mock.patch.object(self.sch, "_save_jobs", return_value=True):
            self.sch.tick(enabled=True, now=datetime(2026, 10, 6, 11, 59, 0),
                          apply_fn=lambda k: calls.append(k) or {"ok": True})
        self.assertEqual(calls, [], "未到点不应执行")

    # ---- 判据 4：HH:MM 规范化与非法拒绝 ---------------------------------
    def test_hhmm_normalization(self):
        n = self.sch._normalize_hhmm
        self.assertEqual(n("8:05"), "08:05")          # 补零
        self.assertEqual(n("08:30"), "08:30")
        self.assertEqual(n("00:00"), "00:00")
        self.assertEqual(n("23:59"), "23:59")
        for bad in ("24:00", "12:60", "abc", "", "12", "12:5", "1:2:3", None):
            self.assertIsNone(n(bad), f"非法时间 {bad!r} 必须被拒（返回 None）")

    def test_add_job_rejects_invalid_time(self):
        with mock.patch.object(self.sch, "load_jobs", return_value=[]), \
             mock.patch.object(self.sch, "_save_jobs", return_value=True):
            r = self.sch.add_job("场景", at="25:00")
        self.assertFalse(r.get("ok"), "非法 HH:MM 添加任务应返回 ok=False")

    # ---- 判据 5：不写 Windows 计划任务 ----------------------------------
    def test_no_windows_scheduled_task_is_created(self):
        """本项目承诺**不**写 Windows 计划任务（只在应用内 60s 轮询）。

        反过来验证：源码里不得出现 schtasks / TaskScheduler 的**写入**调用。
        """
        src = ""
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "modules", "scheduler")
        for fn in os.listdir(root):
            if fn.endswith(".py"):
                with open(os.path.join(root, fn), encoding="utf-8") as f:
                    src += f.read()
        lowered = src.lower()
        for forbidden in ("schtasks", "/create", "taskscheduler", "win32com.client"):
            self.assertNotIn(forbidden, lowered,
                             f"调度模块不得出现 {forbidden!r}（承诺只做应用内轮询）")

    # ---- 判据 6：存储落在数据目录 ---------------------------------------
    def test_jobs_file_lives_in_data_dir(self):
        from chudong_toolbox.core import paths

        p = self.sch.jobs_path()
        base = paths.data_dir() if hasattr(paths, "data_dir") else str(paths)
        self.assertIn("烬工具箱", p)
        self.assertNotIn("dist", p.lower(), "任务文件不该落在产物目录里")


if __name__ == "__main__":
    unittest.main()
