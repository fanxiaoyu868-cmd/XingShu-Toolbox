# -*- coding: utf-8 -*-
"""F6 OperationRunner 的四结果与契约判据（GPT 任务卡的验收项）。

完成定义（卡片原文）对应关系：
* 操作 ID / 风险 / 管理员与确认要求 / dry-run / 备份与验证策略可声明
  → ``TestDeclaration``；
* 正常执行 / 拒绝执行 / 读回失败回滚 / 审计失败旁路 四种结果
  → ``TestFourOutcomes``；
* 样板操作（win32sched 预设）登记且惰性
  → ``TestSampleRegistration``——**只验声明，绝不执行真实步骤**：
  样板写的是 ``Win32PrioritySeparation``（用户锁定值 42），任何执行都是事故；
  真实步骤的行为等价性由"与 apply_preset 逐点同构"的构造保证 + 合成步骤测试覆盖管线。

打桩纪律：全部用合成 ``OpStep``（lambda 与 Mock），不碰真实注册表、不落生产审计
（``_env_guard`` 已沙箱化数据目录，审计走注入桩）。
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

from chudong_toolbox.core.framework.descriptor import RISK_HIGH  # noqa: E402
from chudong_toolbox.core.framework.operation import (  # noqa: E402
    OperationDescriptor,
    OpStep,
    execute,
    get_operation,
    register_operation,
    registered_operations,
    _UNSET,
)


def _mk_step(**kw):
    """一步能成功的合成步骤；kw 可覆盖任意字段。"""
    defaults = dict(
        name="probe",
        do_write=lambda: True,
        read_before=lambda: "old",
        restore=lambda: True,
        read_back=lambda: "new",
        expect="new",
    )
    defaults.update(kw)
    return OpStep(**defaults)


def _mk_op(steps, **kw):
    defaults = dict(
        id="test.op", module="modules.test", title="测试操作",
        steps=tuple(steps),
    )
    defaults.update(kw)
    return OperationDescriptor(**defaults)


class TestFourOutcomes(unittest.TestCase):
    """卡片要求的四种结果，每种都要有自动化测试。"""

    def test_1_normal_execution(self):
        """正常执行：写入发生、审计恰好一条且 ok=True、结果带管线明细。"""
        writes = []
        audit = mock.Mock(return_value=True)
        op = _mk_op([_mk_step(do_write=lambda: writes.append(1) or True)])
        r = execute(op, admin_ok=True, audit=audit)
        self.assertTrue(r.ok, r.msg)
        self.assertEqual(writes, [1])
        self.assertEqual(r.extra.get("applied"), 1)
        self.assertFalse(r.extra.get("audit_ok") is False)
        audit.assert_called_once()
        self.assertEqual(audit.call_args.args[3], True, "审计的 ok 位必须反映操作结果")

    def test_2_refused_admin(self):
        """拒绝执行（管理员）：不注入 admin_ok 时现场检测；检测不到 = 拒绝。"""
        writes = []
        op = _mk_op([_mk_step(do_write=lambda: writes.append(1))],
                    requires_admin=True)
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = execute(op)
        self.assertFalse(r.ok)
        self.assertEqual(r.extra.get("refused"), "admin")
        self.assertEqual(writes, [], "拒绝执行不得碰写函数")
        # 注入版：非管理员同样拒绝
        r2 = execute(op, admin_ok=False)
        self.assertEqual(r2.extra.get("refused"), "admin")

    def test_2_refused_confirm(self):
        """拒绝执行（确认）：入口缺失与用户取消都要拒绝，且写函数一次都不跑。"""
        writes = []
        op = _mk_op([_mk_step(do_write=lambda: writes.append(1) or True)],
                    requires_confirm=True)
        r = execute(op, admin_ok=True, confirm=None)
        self.assertEqual(r.extra.get("refused"), "confirm")
        self.assertFalse(r.extra.get("confirm_provided"))
        r2 = execute(op, admin_ok=True, confirm=lambda: False)
        self.assertEqual(r2.extra.get("refused"), "confirm")
        self.assertTrue(r2.extra.get("confirm_provided"))
        r3 = execute(op, admin_ok=True, confirm=lambda: True)
        self.assertTrue(r3.ok, "确认通过必须放行")
        self.assertEqual(writes, [1])

    def test_3_readback_failure_rolls_back(self):
        """读回失败回滚：写进去但读回不符 ⇒ 失败 + restore 被调 + 结果如实。"""
        events = []
        op = _mk_op([_mk_step(
            do_write=lambda: events.append("write") or True,
            restore=lambda: events.append("restore") or True,
            read_back=lambda: "stale",     # 与 expect="new" 不符
            expect="new",
        )])
        r = execute(op, admin_ok=True)
        self.assertFalse(r.ok)
        self.assertEqual(events, ["write", "restore"], "必须先写后回滚，顺序不可调换")
        self.assertEqual(r.extra.get("rolled_back"), 1)
        self.assertIn("未落盘", r.msg)

    def test_3_backup_failure_refuses_the_step(self):
        """备份前置失败 ⇒ 结构性拒绝该步（写函数根本不跑），没有恢复路径就不写。"""
        writes = []

        def _boom():
            raise OSError("disk full")

        op = _mk_op([_mk_step(before=_boom, do_write=lambda: writes.append(1) or True,
                              read_before=lambda: "old", restore=lambda: True,
                              read_back=lambda: "new", expect="new")])
        r = execute(op, admin_ok=True)
        self.assertFalse(r.ok)
        self.assertEqual(writes, [], "没有备份就拒绝写入")
        self.assertIn("备份失败", r.msg)

    def test_4_audit_failure_is_bypassed_but_visible(self):
        """审计失败旁路：操作照常成功，audit_ok=False 且 msg 点名——不许静默。"""
        def _boom(*a):
            raise OSError("audit sink blocked")

        op = _mk_op([_mk_step()])
        r = execute(op, admin_ok=True, audit=_boom)
        self.assertTrue(r.ok, "审计失败不得影响操作结果")
        self.assertFalse(r.extra.get("audit_ok"))
        self.assertIn("审计未落盘", r.msg)

    def test_4_audit_returning_false_counts_as_failure(self):
        op = _mk_op([_mk_step()])
        r = execute(op, admin_ok=True, audit=lambda *a: False)
        self.assertTrue(r.ok)
        self.assertFalse(r.extra.get("audit_ok"))


class TestDryRun(unittest.TestCase):
    def test_dry_run_previews_without_writing(self):
        writes = []
        op = _mk_op([_mk_step(do_write=lambda: writes.append(1) or True)],
                    supports_dry_run=True)
        r = execute(op, admin_ok=True, dry_run=True)
        self.assertTrue(r.ok)
        self.assertTrue(r.extra.get("dry_run"))
        self.assertEqual(writes, [], "预览不得写入")
        self.assertEqual(r.extra.get("preview"), [{"name": "probe", "current": "old"}])

    def test_dry_run_precedes_confirm_gate(self):
        """顺序钉子：预览排在确认门**之前**——预览不写系统，不该要求先有确认入口。

        本会话现场踩到：管线初版把确认放在 dry-run 之前，"支持预览的操作"在
        没有确认入口的调用方手里永远看不到预览（先红后绿才敢说顺序是对的）。
        """
        op = _mk_op([_mk_step()], requires_confirm=True, supports_dry_run=True)
        r = execute(op, admin_ok=True, confirm=None, dry_run=True)
        self.assertTrue(r.ok, f"预览不该被确认门拦截：{r.msg}")
        self.assertTrue(r.extra.get("dry_run"))

    def test_unsupported_dry_run_is_refused_honestly(self):
        op = _mk_op([_mk_step()], supports_dry_run=False)
        r = execute(op, admin_ok=True, dry_run=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.extra.get("refused"), "dry_run_unsupported")

    def test_preview_read_failure_is_reported_not_faked(self):
        """预览里读不到原值：如实写"读不到"，不拿默认值冒充当前状态（ISS-059 同族）。"""
        def _boom():
            raise PermissionError("denied")

        op = _mk_op([_mk_step(read_before=_boom)], supports_dry_run=True)
        r = execute(op, admin_ok=True, dry_run=True)
        cur = r.extra.get("preview")[0]["current"]
        self.assertIn("读不到", cur)
        self.assertIn("PermissionError", cur)


class TestDeclaration(unittest.TestCase):
    def test_risk_must_be_known(self):
        with self.assertRaises(ValueError):
            _mk_op([], risk="severe")

    def test_readback_requires_expect_pair(self):
        with self.assertRaises(ValueError):
            _mk_step(read_back=lambda: "x", expect=_UNSET)
        with self.assertRaises(ValueError):
            _mk_step(read_back=None, expect="x")

    def test_empty_steps_refused(self):
        r = execute(_mk_op([]), admin_ok=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.extra.get("refused"), "no_steps")

    def test_registry_duplicate_id_raises(self):
        op = _mk_op([], id="dup.op")
        register_operation(op)
        self.addCleanup(registered_operations)  # 冒烟：注册表可读
        with self.assertRaises(ValueError):
            register_operation(_mk_op([], id="dup.op"))
        self.assertIs(get_operation("dup.op"), op)


class TestSampleRegistration(unittest.TestCase):
    """样板操作（win32sched）：只验声明与惰性，**绝不执行**——它写的是用户锁定值。"""

    OP_ID = "win32sched.apply:前台程序优先（推荐）"

    def test_sample_is_registered_with_declared_guards(self):
        from chudong_toolbox.modules.tweaks import win32sched  # 触发登记（惰性数据）

        op = get_operation(self.OP_ID)
        self.assertIsNotNone(op, f"样板未登记，已登记：{registered_operations()}")
        self.assertEqual(op.module, "modules.tweaks.win32sched")
        self.assertTrue(op.requires_admin)
        self.assertTrue(op.requires_confirm)
        self.assertTrue(op.supports_dry_run)
        self.assertEqual(op.risk, "medium")
        self.assertEqual(len(op.steps), 1)
        self.assertEqual(op.steps[0].read_back, win32sched.get_current_value)

    def test_sample_executed_only_through_pipeline_with_refusals(self):
        """给样板的执行面判据：无管理员 ⇒ 拒绝且写函数不跑（合成管线的真实对象）。"""
        from chudong_toolbox.modules.tweaks import win32sched

        op = get_operation(self.OP_ID)
        with mock.patch.object(win32sched, "backup_value") as bv, \
             mock.patch.object(win32sched, "write_value") as wv, \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = execute(op)
        self.assertFalse(r.ok)
        self.assertEqual(r.extra.get("refused"), "admin")
        bv.assert_not_called()
        wv.assert_not_called()


if __name__ == "__main__":
    unittest.main()
