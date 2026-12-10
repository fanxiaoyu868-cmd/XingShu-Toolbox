# -*- coding: utf-8 -*-
"""`--op-dry-run` 命令的单元判据（四期 P1：F6 能力 CLI 化，只读 dry-run）。

钉的是命令的**边界与路由**：
* 与「受限写命令维持拒绝」兼容——命令走管线的 dry-run 分支，管线本身有
  专门判据钉住 dry-run 零写入（`tests/test_operation_runner.py`），这里核对
  CLI 入口确实以 ``dry_run=True`` 调管线、且**不需要确认入口**；
* 三条 id 路由：静态注册（win32sched，先触发模块导入）/ 构建期工厂（三族）/
  未知 id 如实拒绝；
* preview 渲染按索引对齐 ``OpStep.expect``（preview 条目只有 current——
  读不到形状假设写进测试，形状变了测试先红）。

打桩纪律：执行层只到"命令函数返回码"，管线用合成 op 桩住，不碰真实系统。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.core.framework import cli  # noqa: E402
from chudong_toolbox.core.framework.operation import (  # noqa: E402
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _synthetic_op() -> OperationDescriptor:
    return OperationDescriptor(
        id="test.synthetic", module="tests", title="合成操作",
        risk="safe", requires_admin=True, requires_confirm=True,
        supports_dry_run=True, category="test", success_msg="ok",
        steps=(OpStep(name="步骤A",
                      do_write=lambda: True,
                      restore=lambda: True,
                      read_back=lambda: 0,
                      read_before=lambda: "原值A",
                      expect=1),),
    )


class TestCommandRegistered(unittest.TestCase):
    def test_command_in_dispatch_and_help(self):
        self.assertIn("--op-dry-run", cli.CLI_COMMANDS)
        self.assertIn("--op-dry-run", cli._HELP,
                      "命令必须在帮助里——分层后 _HELP 与分派表是同一层真相")

    def test_missing_id_refused(self):
        code = cli._cmd_op_dry_run(["--op-dry-run"])
        self.assertEqual(code, 1)

    def test_unknown_id_refused(self):
        code = cli._cmd_op_dry_run(["--op-dry-run", "no.such.id"])
        self.assertEqual(code, 1)


class TestRouting(unittest.TestCase):
    def test_static_registry_first(self):
        op = _synthetic_op()
        with mock.patch("chudong_toolbox.core.framework.operation.get_operation", return_value=op):
            got = cli._op_descriptor_for_cli("test.synthetic")
        self.assertIs(got, op)

    def test_win32sched_prefix_triggers_module_load(self):
        """静态操作注册发生在模块导入时——路由必须先触发导入再查注册表。"""
        op = _synthetic_op()
        with mock.patch.object(cli.hooks, "provider") as prov, \
                mock.patch("chudong_toolbox.core.framework.operation.get_operation", return_value=op):
            got = cli._op_descriptor_for_cli("win32sched.apply:x")
        prov.assert_called_once_with("boot.tweaks.win32sched")
        self.assertIs(got, op)

    def test_factory_power_unlock(self):
        mod = mock.Mock()
        mod.build_unlock_operation.return_value = _synthetic_op()
        with mock.patch.object(cli.hooks, "provider", return_value=mod), \
                mock.patch("chudong_toolbox.core.framework.operation.get_operation", return_value=None):
            got = cli._op_descriptor_for_cli("power.unlock_hidden_settings")
        mod.build_unlock_operation.assert_called_once()
        self.assertIsNotNone(got)

    def test_factory_network(self):
        mod = mock.Mock()
        mod.build_network_registry_operation.return_value = _synthetic_op()
        with mock.patch.object(cli.hooks, "provider", return_value=mod), \
                mock.patch("chudong_toolbox.core.framework.operation.get_operation", return_value=None):
            cli._op_descriptor_for_cli("network.registry_tweaks")
        mod.build_network_registry_operation.assert_called_once_with(enable=True)

    def test_factory_services_splits_group_name(self):
        mod = mock.Mock()
        mod.build_group_operation.return_value = _synthetic_op()
        with mock.patch.object(cli.hooks, "provider", return_value=mod), \
                mock.patch("chudong_toolbox.core.framework.operation.get_operation", return_value=None):
            cli._op_descriptor_for_cli("services.apply:游戏常用")
        mod.build_group_operation.assert_called_once_with("游戏常用")


class TestExecutionBoundary(unittest.TestCase):
    def test_command_calls_pipeline_with_dry_run_true_and_no_confirm(self):
        """**边界钉子**：命令必须 dry_run=True、confirm=None——这两个实参是
        "不写系统"的全部保证，写成别的值就是把受限写命令开了。"""
        op = _synthetic_op()
        with mock.patch.object(cli, "_op_descriptor_for_cli", return_value=op), \
                mock.patch("chudong_toolbox.core.framework.operation.execute") as ex, \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            ex.return_value.as_dict.return_value = {"ok": True, "dry_run": True,
                                                    "preview": [{"name": "步骤A",
                                                                 "current": "原值A"}]}
            code = cli._cmd_op_dry_run(["--op-dry-run", "test.synthetic"])
        self.assertEqual(code, 0)
        kw = ex.call_args.kwargs
        self.assertTrue(kw["dry_run"])
        self.assertIsNone(kw["confirm"])
        self.assertIsNone(kw["audit"])


class TestPreviewRendering(unittest.TestCase):
    def test_render_uses_step_expect_not_preview_target(self):
        """preview 条目没有 target（read_before 只读原值）——渲染按索引对齐
        ``OpStep.expect``；形状变了本测试先红（第一版拿 item['target'] 炸在这）。"""
        op = _synthetic_op()
        captured: list[str] = []

        class _Res:
            ok = True

            def as_dict(self):
                return {"ok": True, "dry_run": True,
                        "preview": [{"name": "步骤A", "current": "原值A"}]}

        with mock.patch.object(cli, "_op_descriptor_for_cli", return_value=op), \
                mock.patch("chudong_toolbox.core.framework.operation.execute",
                           return_value=_Res()), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
                mock.patch.object(cli, "_emit_human", side_effect=captured.extend):
            cli._cmd_op_dry_run(["--op-dry-run", "test.synthetic"])
        self.assertTrue(any("原值A → 1" in ln for ln in captured),
                        f"渲染没带目标值：{captured}")


if __name__ == "__main__":
    unittest.main()
