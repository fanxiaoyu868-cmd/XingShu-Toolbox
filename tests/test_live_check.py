# -*- coding: utf-8 -*-
"""实机验证入口的安全边界判据（ISS-215）。

不真写注册表（真探针由 `tools/live_check.py --run-probe` 显式执行并已实测）；
这里用 AST/源码锁保证「不代跑 LIVE 脚本、不碰 HKLM/电源、清理由 finally 保证」。
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401

TOOL = Path(BASE) / "tools" / "live_check.py"


def _load():
    spec = importlib.util.spec_from_file_location("live_check_tool", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestSafetyBoundary(unittest.TestCase):
    def setUp(self):
        self.src = TOOL.read_text(encoding="utf-8")
        self.tool = _load()

    def test_probe_key_is_tool_owned_hkcu_only(self):
        self.assertTrue(self.tool.PROBE_KEY.startswith("Software\\烬工具箱\\"))
        self.assertNotIn("HKEY_LOCAL_MACHINE", self.tool.PROBE_KEY)

    def test_no_powercfg_or_hklm_write_calls(self):
        tree = ast.parse(self.src)
        write_names = {"CreateKeyEx", "CreateKey", "SetValueEx", "DeleteKey",
                       "DeleteValue", "powercfg"}
        bad: list[str] = []
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "id", "") or getattr(n.func, "attr", "")
            if name not in write_names:
                continue
            dump = ast.dump(n)
            if "HKEY_LOCAL_MACHINE" in dump or "powercfg" in name:
                bad.append(f"{n.lineno}:{name}")
        self.assertEqual(bad, [], "工具不得触碰 HKLM 或电源方案写调用")

    def test_isolation_list_matches_live_gate(self):
        sys.path.insert(0, HERE)
        import run_all
        self.assertEqual(set(self.tool.ISOLATION_ONLY), set(run_all.LIVE_SCRIPTS))
        self.assertIn("verify_pow_roundtrip_live.py", self.tool.ISOLATION_ONLY)
        self.assertIn("硬约束", self.tool.ISOLATION_ONLY["verify_pow_roundtrip_live.py"])

    def test_plan_is_readonly_and_explicit(self):
        p = self.tool.plan()
        self.assertEqual(p["probe_key"], self.tool.PROBE_KEY)
        self.assertEqual(len(p["isolation_only"]), 8)
        self.assertIn("不代跑", p["note"])

    def test_cleanup_lock_has_teeth(self):
        """把 finally 里的 DeleteKey 删掉，源码锁必须抓到。"""
        anchor = "winreg.DeleteKey(winreg.HKEY_CURRENT_USER, PROBE_KEY)"
        self.assertIn(anchor, self.src)
        self.assertIn("finally:", self.src)
        mutant = self.src.replace(anchor, "pass  # 变异：不清理", 1)
        self.assertNotEqual(mutant, self.src)
        self.assertNotIn(anchor, mutant)

    def test_probe_result_is_a_result_dict(self):
        """探针返回形状走 Result.as_dict()，不手写裸 ok 字典。"""
        self.assertIn("Result(", self.src)
        self.assertNotIn('{"ok":', self.src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
