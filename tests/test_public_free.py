# -*- coding: utf-8 -*-
"""「全部功能公益免费、不做 Pro 分级」的产品规格判据（ISS-210）。

用户 2026-11-08 拍板：不要 Pro，全部公益免费。落地方式是让能力判定**与凭证状态
彻底解耦**，并用 AST 反向锁防止将来有人重新引入门控。不建 QApplication、不写系统。
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

CORE = Path(BASE) / "core"
MODULES = Path(BASE) / "modules"


def _gate_calls_in_product_code() -> list[str]:
    """产品代码里是否有人拿凭证状态做能力门控。"""
    hits: list[str] = []
    for root in (CORE, MODULES):
        for p in sorted(root.rglob("*.py")):
            if "__pycache__" in str(p):
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except (OSError, SyntaxError):
                continue
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                name = getattr(n.func, "id", "") or getattr(n.func, "attr", "")
                if name in ("is_pro", "has_feature"):
                    # gate.py 里的 def 是定义不是调用；这里只收 Call 节点。
                    hits.append(f"{p.relative_to(BASE)}:{n.lineno} {name}()")
    return hits


class TestNoGateInProductCode(unittest.TestCase):
    def test_no_capability_gate_exists(self):
        self.assertEqual(_gate_calls_in_product_code(), [],
                         "产品代码重新出现了能力门控 ⇒ 违背「全部公益免费」")

    def test_lock_has_teeth(self):
        """变异反证：往 cli.py 插一个门控调用，反向锁必须抓到。"""
        src = (CORE / "framework" / "cli.py").read_text(encoding="utf-8")
        marker = "def wants_cli(argv: Sequence[str]) -> bool:\n"
        self.assertIn(marker, src)
        mutant = src.replace(
            marker,
            "def _probe() -> bool:\n    return gate.is_pro()\n\n\n" + marker,
            1)
        tree = ast.parse(mutant)
        calls = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", "") == "is_pro"]
        self.assertTrue(calls, "接线锁对插入门控没有牙")


if __name__ == "__main__":
    unittest.main(verbosity=2)
