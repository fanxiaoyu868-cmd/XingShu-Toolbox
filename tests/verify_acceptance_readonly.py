r"""验收清单里**可自动化**的三节：§9 SMART / §10 revkit 声明 / §11A 桥校验。

背景：`docs/ACCEPTANCE_v1.2.50.md` 底部的「交付勾选」表从 v1.2.49 写到现在一次没人签过字。
但"没签字"里混着两种完全不同的事：一种**确实要人眼/要别的硬件**（§1–§8、§11B），
另一种早就有引擎级判据、只是没人把它变成可复跑的检查。本脚本收掉后一种，
让勾选表里那三行变成"有命令可复跑"的 PASS，而不是凭印象打勾。

零系统写入：只跑只读探测（`Get-PhysicalDisk`）、只读色彩引擎的 `status()`，
以及一次**强制失败**的桩（证降级分支，不碰真实磁盘/存储栈）。

    "$PY" tests/verify_acceptance_readonly.py      # 单独跑
    "$PY" tests/run_all.py --quick                 # 已入 SAFE 组
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401


class TestSection9DiskSmart(unittest.TestCase):
    """§9 系统健康：七项齐全 + 降级不崩 + 探测只读（pagefile / uac 属未发布批次，随 v1.2.72 交付）。"""

    def test_summarize_has_all_five_probes(self):  # 名字沿用，语义已是七项
        from chudong_toolbox.modules.health import engine as H

        s = H.summarize()
        keys = [i.get("key") for i in s["items"]]
        self.assertEqual(
            keys, ["gpu_driver", "restore_points", "windows_update", "vbs",
                   "disk_smart", "pagefile", "uac", "gaming_readiness"],
            f"八项探测不齐：{keys}")
        smart = [i for i in s["items"] if i["key"] == "disk_smart"][0]
        self.assertEqual(smart["label"], "磁盘健康 (SMART)", "列表里那一行的文字是验收判据")
        self.assertTrue(smart["value"], "value 不得为空串")
        # 真实契约（本机有没有 Storage 模块都成立）：读不到 ⇒ unavailable 且 ok=False；
        # 读到 ⇒ 不得是 unavailable。刻意不断言"一定读得到"，那会在别的机器上假红。
        if smart["value"] == "unavailable":
            self.assertFalse(smart["ok"], "读不到健康数据不能报 ok=True")
        else:
            self.assertTrue(smart["ok"])
        self.assertIsInstance(s["score"], (int, float))

    def test_ps_failure_degrades_to_unavailable(self):
        """验收步骤 ④：PS 被拒 / Storage 模块缺失时必须 `unavailable` 且**不抛**。"""
        from unittest import mock

        from chudong_toolbox.modules.health import engine as H

        with mock.patch.object(H, "_run_ps", return_value=(False, "")):
            item = H._probe_disk_smart()
        self.assertEqual(item["value"], "unavailable")
        self.assertFalse(item["ok"], "读不到健康数据不能报 ok=True")
        self.assertIn("无法读取", item["hint"])

    def test_unparseable_output_degrades(self):
        from unittest import mock

        from chudong_toolbox.modules.health import engine as H

        with mock.patch.object(H, "_run_ps", return_value=(True, "{不是 JSON")):
            item = H._probe_disk_smart()
        self.assertEqual(item["value"], "unavailable", "输出不可解析也必须降级而不是抛")

    def test_probe_is_read_only(self):
        """「只读」是这一节的硬约束，得有个能复跑的形态。"""
        import inspect

        from chudong_toolbox.modules.health import engine as H

        src = inspect.getsource(H._probe_disk_smart)
        for verb in ("Set-", "Optimize-", "Clear-", "Repair-", "Format-", "Initialize-"):
            self.assertNotIn(verb, src, f"SMART 探测里出现了写操作 cmdlet：{verb}")
        self.assertIn("Get-PhysicalDisk", src)


class TestSection10RevkitRemoved(unittest.TestCase):
    """§10 逆向工具箱已移除：验证模块不在运行时注册表中，且旧开关保持清理态。"""

    def test_revkit_removed_and_no_config_switch(self):
        """ISS-050/051 延伸：revkit 与 revkit_enabled 不再复辟。"""
        from chudong_toolbox.core.config import _REMOVED_KEYS, _default_config
        from chudong_toolbox.core.framework import registry

        self.assertNotIn("revkit", [d.icon for d in registry.descriptors()])
        self.assertNotIn("revkit_enabled", _default_config())
        self.assertIn("revkit_enabled", _REMOVED_KEYS)


class TestSection11ABridgeCheck(unittest.TestCase):
    """§11A 桥校验：**任何机器都能签**的那一段。"""

    def _shell32(self):
        if sys.platform != "win32":
            self.skipTest("只在 Windows 上有意义")
        p = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "shell32.dll")
        if not os.path.isfile(p):
            self.skipTest(f"夹具缺失：{p}")
        return p

    def test_wrong_file_must_be_refused(self):
        """验收步骤 ③④：指错文件必须被拒，且要说清缺哪些符号。"""
        from unittest import mock

        from chudong_toolbox.modules.color import engine as C
        from chudong_toolbox.modules.color.panel import adl_state_text

        with mock.patch.dict(os.environ, {"JIN_COLOR_BRIDGE": self._shell32()}):
            st = C.status()
            t = adl_state_text(st)
        self.assertFalse(st["bridge_check"]["ok"])
        self.assertIn("不是本工具期望的桥", t)
        self.assertIn("缺少导出符号：AdlColor_", t)
        self.assertNotIn("桥已就绪", t)
        self.assertIn("AMD 显示适配器", t, "适配器那一行不能因为桥的结论而消失（ISS-055）")

    def test_missing_file_wording(self):
        from unittest import mock

        from chudong_toolbox.modules.color import engine as C
        from chudong_toolbox.modules.color.panel import adl_state_text

        with mock.patch.dict(os.environ, {"JIN_COLOR_BRIDGE": ""}):
            st = C.status()
            t = adl_state_text(st)
        self.assertIn("桥不可用（未找到文件）", t)
        self.assertTrue(os.path.isabs(st["bridge_path"]),
                        f"默认桥路径必须是绝对路径：{st['bridge_path']!r}（ISS-056）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
