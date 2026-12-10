# -*- coding: utf-8 -*-
"""交付闸的「诚实性」判据（ISS-201）：不许把没验过说成验过，也不许把安全设计当 bug 修掉。

两处背景：

1. ``tests/run_all.py`` 的 ``--all`` 排除 LIVE/状态变更脚本是**有意的安全设计**
   （``run_all.py:149``、`_all_verifies():174-180` 白名单理由）。把 8 个 LIVE 塞进
   ``--all`` 会真的重应用系统优化、写 HKLM、启停代理。所以这里不是「放开 --all」，
   而是加一道**反向锁**：白名单永远不许收这些脚本，且必须保留分类缺失检查。
2. ``tests/verify_frozen_bundle.py`` 无产物时 SKIP 且 exit 0 也是有意的
   （docstring 明写「SKIP 必须可见，不许静默装作验过」），但旧版 SUMMARY 记
   ``pass=1`` 等于把「没验」算成一次通过。现在 SKIP 记 ``pass=0 ... skipped=1``。

判据都带变异反证：把源码改回坏形状，判据必须红。
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

RUN_ALL_PY = Path(HERE) / "run_all.py"


def _value(node: ast.AST, consts: dict) -> set[str]:
    """取赋值右端的字符串集合：字面量 / list(Name) / 二者相加。"""
    try:
        return set(ast.literal_eval(node))
    except (ValueError, TypeError, SyntaxError):
        pass
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id == "list" and node.args and isinstance(node.args[0], ast.Name):
        return set(consts.get(node.args[0].id, ()) or ())
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _value(node.left, consts) | _value(node.right, consts)
    raise ValueError("解析不出集合字面量")


def audit_all_policy(src: str) -> tuple[bool, str]:
    """``--all`` 白名单安全策略：不能空转、不能收会改系统/需人工编排的脚本。"""
    tree = ast.parse(src)
    consts: dict = {}
    assigns: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            assigns[name] = node.value
            try:
                consts[name] = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError):
                pass
    try:
        all_set = _value(assigns["ALL_VERIFIES"], consts)
    except (KeyError, ValueError) as exc:
        return False, f"解析不出 ALL_VERIFIES：{exc}"
    if not all_set:
        return False, "ALL_VERIFIES 为空 ⇒ 与黑名单恒不相交，判据会空转"
    forbidden = (set(consts.get("LIVE_SCRIPTS", ()) or ())
                 | set(consts.get("STATE_CHANGING_SCRIPTS", ()) or ())
                 | set(consts.get("MANUAL_VERIFIES", ()) or ()))
    if not forbidden:
        return False, "黑名单为空 ⇒ 这条判据恒真，等于没装"
    hit = sorted(all_set & forbidden)
    if hit:
        return False, f"--all 收了会真实改系统/需人工编排的脚本：{hit}"
    if "stray = unclassified_verifies()" not in src:
        return False, "--all 少了分类缺失检查，白名单的安全网就没了"
    return True, f"{len(all_set)} 项白名单与 {len(forbidden)} 项黑名单零交集"


def load_verify(name: str):
    path = Path(HERE) / name
    spec = importlib.util.spec_from_file_location("jin_honesty_" + name[:-3], str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestRunAllPolicy(unittest.TestCase):
    def setUp(self):
        self.src = RUN_ALL_PY.read_text(encoding="utf-8")

    def test_real_policy_is_safe(self):
        ok, why = audit_all_policy(self.src)
        self.assertTrue(ok, why)

    def test_rejects_live_script_in_all(self):
        mutant = self.src.replace(
            "ALL_VERIFIES = list(SAFE_VERIFIES)",
            'ALL_VERIFIES = list(SAFE_VERIFIES) + ["verify_nvdrs.py"]')
        self.assertNotEqual(mutant, self.src, "变异没生效，下面会假绿")
        ok, why = audit_all_policy(mutant)
        self.assertFalse(ok)
        self.assertIn("verify_nvdrs.py", why)

    def test_rejects_empty_all(self):
        mutant = self.src.replace("ALL_VERIFIES = list(SAFE_VERIFIES)", "ALL_VERIFIES = []")
        self.assertNotEqual(mutant, self.src)
        ok, _why = audit_all_policy(mutant)
        self.assertFalse(ok)

    def test_rejects_missing_classification_check(self):
        mutant = self.src.replace("stray = unclassified_verifies()", "stray = []")
        self.assertNotEqual(mutant, self.src)
        ok, why = audit_all_policy(mutant)
        self.assertFalse(ok)
        self.assertIn("分类缺失", why)


class TestFrozenBundleSkipHonesty(unittest.TestCase):
    def test_skip_is_not_counted_as_pass(self):
        mod = load_verify("verify_frozen_bundle.py")
        with mock.patch.object(mod, "ONEDIR_EXE", Path(__file__).with_name("__no_onedir__.exe")), \
             mock.patch.object(mod, "ONEFILE_EXE", Path(__file__).with_name("__no_onefile__.exe")), \
             mock.patch.object(mod, "bundle_names", return_value=["pkg.mod"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mod.main()
        out = buf.getvalue()
        self.assertEqual(rc, 0, "无产物按设计不阻断，但也不许报绿")
        self.assertIn("skipped=1", out)
        self.assertIn("pass=0", out)
        self.assertNotIn("pass=1", out)

    def test_real_bundle_verification_counts_as_pass(self):
        """反证：上一条若恒红就是空转 —— 有产物且全命中时必须 pass=1。"""
        mod = load_verify("verify_frozen_bundle.py")
        names = ["pkg.mod", "pkg.other"]
        with mock.patch.object(mod, "ONEDIR_EXE", Path(__file__)), \
             mock.patch.object(mod, "bundle_names", return_value=names), \
             mock.patch.object(mod, "pyz_names", return_value=set(names)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mod.main()
        self.assertEqual(rc, 0)
        self.assertIn("SUMMARY pass=1 fail=0", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
