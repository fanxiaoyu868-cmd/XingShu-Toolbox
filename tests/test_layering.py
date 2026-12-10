# -*- coding: utf-8 -*-
"""一期分层的单元判据（2026-10-07）：hooks 注册表的键完整性与解析可用性。

背景：一期把 lifecycle/cli 对 modules 的 20 处惰性导入收口成
`core.framework.hooks` 注册表 + `modules/runtime_bindings` 登记。键是**字符串**，
没有判据它就是第二份真相——源码里引用的键少登记一个，表现不是红而是
「动作降级 + 日志一条」，退出回切这类静默降级正是本仓最忌讳的失效形状
（ISS-089/092 同族）。所以这里钉三件事：

1. **键闭合**：lifecycle.py / cli.py 源码里 `hooks.provider("...")` 引用的键
   与 BINDINGS 的键集**完全相等**（多键=登记了没人用的；少键=引用了没登记的）；
2. **解析可用**：每个绑定工厂真的能 import 出一个模块对象（惰性工厂本身
   只在取用时 import，这里就是那道取用时的闸）；
3. **注册表语义**：未登记键的报错必须可诊断（列出已登记键）；重复登记不同
   工厂必须当场抛，而不是静默覆盖。
"""
from __future__ import annotations

import ast
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）


class TestProviderKeysClosed(unittest.TestCase):
    """键闭合：引用集 == 登记集。两边都不许有孤儿。"""

    def test_referenced_equals_registered(self):
        from chudong_toolbox.core.framework import hooks
        from chudong_toolbox.modules import runtime_bindings

        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        users = ("core/framework/lifecycle.py", "core/framework/cli.py")
        referenced: set[str] = set()
        for rel in users:
            src = open(os.path.join(repo, rel), encoding="utf-8").read()
            for node in ast.walk(ast.parse(src)):
                if (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "provider"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "hooks"
                        and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    referenced.add(node.args[0].value)
        self.assertTrue(referenced, "源码里一个 provider 引用都没扫到——判据空转，先修判据")
        self.assertEqual(
            referenced, set(runtime_bindings.BINDINGS),
            "引用键与登记键不一致：少键=运行时动作会静默降级；多键=登记了没人用。"
            f"只在引用里：{sorted(referenced - set(runtime_bindings.BINDINGS))}；"
            f"只在登记里：{sorted(set(runtime_bindings.BINDINGS) - referenced)}",
        )
        self.assertTrue(hooks.registered_keys(), "测试进程的注册表是空的——_env_guard 接线没生效")


class TestProviderResolution(unittest.TestCase):
    """解析可用：每个登记的惰性工厂取用时真能拿到模块对象。"""

    def test_every_binding_resolves_to_a_module(self):
        from chudong_toolbox.core.framework import hooks
        from chudong_toolbox.modules import runtime_bindings

        for key in sorted(runtime_bindings.BINDINGS):
            with self.subTest(key=key):
                mod = hooks.provider(key)
                self.assertTrue(hasattr(mod, "__name__"),
                                f"{key} 的工厂返回的不是模块对象：{type(mod)}")

    def test_unregistered_key_error_is_diagnosable(self):
        """未登记键的 KeyError 必须说出"已登记了什么"——否则'忘接线'没法诊断。"""
        from chudong_toolbox.core.framework import hooks

        with self.assertRaises(KeyError) as cm:
            hooks.provider("no.such.key")
        msg = str(cm.exception)
        self.assertIn("no.such.key", msg)
        self.assertIn("已登记", msg)
        self.assertIn("runtime_bindings", msg, "报错里要给出接线方法")

    def test_duplicate_registration_with_different_factory_raises(self):
        """同键不同工厂 = 两处接线在打架，必须当场暴露而不是静默覆盖。"""
        from chudong_toolbox.core.framework import hooks
        from chudong_toolbox.modules import runtime_bindings

        def _restore():
            hooks.reset_providers()
            runtime_bindings.register()

        hooks.reset_providers()
        self.addCleanup(_restore)
        runtime_bindings.register()
        first = hooks.registered_keys()
        with self.assertRaises(ValueError):
            hooks.register_providers({"boot.sched.enforce": lambda: object()})
        # 失败路径不得污染注册表
        self.assertEqual(hooks.registered_keys(), first)


if __name__ == "__main__":
    unittest.main()
