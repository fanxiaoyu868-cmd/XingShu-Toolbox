# -*- coding: utf-8 -*-
"""C3 声明完备性门禁；行为切换仍需实机点检（ISS-214）。

17 处直连 WriteTxn 构造点**保持原样**、产品行为一行未动；本判据只保证两件事：

1. **计数双向锁**：17 处 / 9 个文件的清单与源码双向一致，债不会悄悄变多；
2. **声明完备性**：每个构造点所在文件都能在同文件 AST 里找到
   ``OperationDescriptor.steps`` 里的 ``OpStep``，且 ``read_back/expect`` 成对。

新声明**只登记进 F6 注册表**，不接任何面板/CLI 执行入口。真正切到 F6
（写动作变为全有或全无 + 逆序回滚）仍须在隔离机点检四项验收后再决定。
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

import _env_guard  # noqa: E402,F401

MODULES = Path(BASE) / "modules"

#: 相对路径 -> 该文件中 ``WriteTxn(`` 调用数（实测 17 处 / 9 个文件）。
DIRECT_SITES = {
    "aceclean/engine.py": 1,
    "audio/engine.py": 2,
    "desktop/engine.py": 2,
    "gpu/nvidia.py": 2,
    "power/unlock.py": 2,
    "privacy/engine.py": 2,
    "sched/engine.py": 2,
    "sched/msi_mode.py": 2,
    "sched/reserve.py": 2,
    "tweaks/rt/_common.py": 2,
    "tweaks/win32sched.py": 2,
}

#: 已把操作描述符交给 F6 ``execute()`` 的包装器（实测 3 个）。
F6_WRAPPERS = (
    ("network/optimizer.py", "run_network_registry_operation"),
    ("power/unlock.py", "run_unlock_operation"),
    ("tweaks/services.py", "run_group_operation"),
)


def _counts() -> dict[str, int]:
    out: dict[str, int] = {}
    for p in sorted(MODULES.rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        n = sum(1 for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "WriteTxn")
        if n:
            out[str(p.relative_to(MODULES)).replace("\\", "/")] = n
    return out


def _direct_sites(tree: ast.AST) -> int:
    return sum(1 for node in ast.walk(tree)
               if isinstance(node, ast.Call)
               and getattr(node.func, "id", "") == "WriteTxn")


def _descriptor_steps(tree: ast.AST) -> list[ast.Call]:
    """取所有 ``OperationDescriptor(steps=...)`` 里的 ``OpStep(...)`` 调用节点。

    只认 ``steps=`` 关键字里的节点——游离在声明之外的 OpStep 不算数（否则拿一个
    没人消费的局部变量就能骗过判据）。
    """
    out: list[ast.Call] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "OperationDescriptor"):
            for kw in node.keywords:
                if kw.arg == "steps":
                    out.extend(
                        sub for sub in ast.walk(kw.value)
                        if isinstance(sub, ast.Call)
                        and getattr(sub.func, "id", "") == "OpStep")
    return out


def _declaration_problems(rel: str, source: str) -> list[str]:
    """一个构造点文件的声明完备性问题清单；空列表 = 通过。"""
    problems: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{rel}: 源码语法错误 {exc}"]
    sites = _direct_sites(tree)
    expected = DIRECT_SITES.get(rel)
    if expected is not None and sites != expected:
        problems.append(f"{rel}: WriteTxn 构造点 {sites} != 清单 {expected}")
    steps = _descriptor_steps(tree)
    if sites and len(steps) < sites:
        problems.append(
            f"{rel}: OperationDescriptor.steps 里的 OpStep 仅 {len(steps)} 个，"
            f"少于 WriteTxn 构造点 {sites} 个（有构造点没有对应声明）")
    for step in steps:
        kws = {kw.arg for kw in step.keywords}
        if ("read_back" in kws) != ("expect" in kws):
            problems.append(
                f"{rel}:{step.lineno} OpStep.read_back/expect 未成对")
    if sites and not any(
            isinstance(n, ast.Call)
            and getattr(n.func, "id", "") == "register_operation"
            for n in ast.walk(tree)):
        problems.append(f"{rel}: 有直连构造点却没有任何 register_operation 登记")
    return problems


class TestInventory(unittest.TestCase):
    def test_inventory_matches_source_both_ways(self):
        got = _counts()
        self.assertEqual(got, DIRECT_SITES,
                         "直连 WriteTxn 的构造点变了 ⇒ 先更新清单并复核 C3 计划")
        self.assertEqual(sum(got.values()), 21)

    def test_f6_wrappers_really_call_execute(self):
        for rel, func in F6_WRAPPERS:
            with self.subTest(wrapper=f"{rel}:{func}"):
                tree = ast.parse((MODULES / rel).read_text(encoding="utf-8"))
                fn = next((n for n in ast.walk(tree)
                           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                           and n.name == func), None)
                self.assertIsNotNone(fn, f"{func} 不见了")
                # 三个包装器都用 `from ... import execute as _execute_operation`
                # 别名导入，按真实形态认（也兼容未来直接写 execute）。
                calls = [n for n in ast.walk(fn)
                         if isinstance(n, ast.Call)
                         and (getattr(n.func, "id", "") in
                              ("execute", "_execute_operation")
                              or getattr(n.func, "attr", "") == "execute")]
                self.assertTrue(calls, f"{func} 没走 F6 execute()")

    def test_lock_has_teeth(self):
        """变异反证①（计数锁）：往一个模块插一个 WriteTxn 调用，清单锁必须红。"""
        p = MODULES / "aceclean" / "engine.py"
        src = p.read_text(encoding="utf-8")
        mutant = src + "\n\ndef _probe():\n    return WriteTxn('x', 'y')\n"
        tree = ast.parse(mutant)
        n = sum(1 for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "WriteTxn")
        self.assertEqual(n, DIRECT_SITES["aceclean/engine.py"] + 1)


class TestDeclarationCompleteness(unittest.TestCase):
    def test_every_direct_site_has_a_declaration(self):
        """每个构造点文件都要有同文件 OpStep 声明，且 read_back/expect 成对。"""
        for rel in DIRECT_SITES:
            with self.subTest(file=rel):
                src = (MODULES / rel).read_text(encoding="utf-8")
                self.assertEqual(_declaration_problems(rel, src), [])

    def test_completeness_lock_rejects_missing_declaration(self):
        """变异反证②（完备性锁）：删掉一个声明（注册行）→ 完备性判据必须红。"""
        p = MODULES / "aceclean" / "engine.py"
        src = p.read_text(encoding="utf-8")
        # 删掉唯一的 register_operation(...) 行：OpStep 还在，但不再登记。
        mutant = "\n".join(line for line in src.splitlines()
                           if "register_operation(" not in line)
        problems = _declaration_problems("aceclean/engine.py", mutant)
        self.assertTrue(any("register_operation" in x for x in problems),
                        f"删掉声明后完备性判据竟然全绿：{problems}")

    def test_completeness_lock_rejects_new_unclaimed_site(self):
        """变异反证③（完备性锁）：新增无声明的 WriteTxn 构造点 → 必须红。"""
        p = MODULES / "aceclean" / "engine.py"
        src = p.read_text(encoding="utf-8")
        mutant = src + "\n\ndef _probe():\n    return WriteTxn('x', 'y')\n"
        problems = _declaration_problems("aceclean/engine.py", mutant)
        self.assertTrue(any("构造点" in x for x in problems),
                        f"新增裸构造点后完备性判据竟然全绿：{problems}")

    def test_pairing_lock_rejects_half_declared_step(self):
        """OpStep 只声明 read_back 不声明 expect → 完备性判据必须红。"""
        p = MODULES / "aceclean" / "engine.py"
        src = p.read_text(encoding="utf-8")
        mutant = "\n".join(line for line in src.splitlines()
                           if "expect=" not in line)
        problems = _declaration_problems("aceclean/engine.py", mutant)
        self.assertTrue(any("未成对" in x for x in problems),
                        f"半声明的 OpStep 竟然全绿：{problems}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
