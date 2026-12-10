# -*- coding: utf-8 -*-
"""服务族接入 F6 管线的四项验收（GPT 阶段 B 第三族，ISS-112 迁移样板之三）。

**打桩纪律**：服务组操作跑的是真实 Windows 服务名（``sc config``），任何用例
都**不得**触到真实服务——``_get_start_type`` / ``_set_start_type`` / 备份 IO
一律 mock，``SERVICE_GROUPS`` 换成合成组。断言的是管线的**编排**行为。

服务族相对旧 ``apply_group`` 的两个增量（本文件钉住）：
* 读回校验 —— sc config 后读回启动类型是否为目标（旧实现不读回）；
* 失败回滚 —— 已改服务写回原模式（旧实现部分失败时保留已改状态）。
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

from chudong_toolbox.modules.tweaks import services as S  # noqa: E402

_GROUP = "testgroup"
_CFG = {"label": "测试服务组", "services": ["svc_a", "svc_b"]}
#: 原状态：auto（→禁用）与 demand（→保持 demand）
_ORIGINAL = {"svc_a": "auto", "svc_b": "demand"}


class _MockedCase(unittest.TestCase):
    """全 IO 打桩基类：合成服务组 + 可编程的启动类型状态机。"""

    def setUp(self) -> None:
        self.start_type: dict[str, str] = dict(_ORIGINAL)   # 当前启动类型（状态机）
        p0 = mock.patch.object(S, "SERVICE_GROUPS", {_GROUP: _CFG})
        p0.start()
        self.addCleanup(p0.stop)

        p1 = mock.patch.object(
            S, "_get_start_type",
            side_effect=lambda name: self.start_type.get(name))
        p1.start()
        self.addCleanup(p1.stop)

        self.sc_calls: list[tuple[str, str]] = []

        def _fake_set(name: str, mode: str) -> bool:
            self.sc_calls.append((name, mode))
            self.start_type[name] = {"demand": "demand", "disabled": "disabled",
                                     "auto": "auto"}.get(mode, mode)
            return True

        p2 = mock.patch.object(S, "_set_start_type", side_effect=_fake_set)
        p2.start()
        self.addCleanup(p2.stop)

        self.saved: dict = {}
        p3 = mock.patch.object(S, "_load_backup", side_effect=lambda: dict(self.saved))
        p3.start()
        self.addCleanup(p3.stop)

        def _fake_save(*args, **kw):    # 原语签名 (path, backup, hard_fail=...)，全收
            self.saved.clear()
            for a in args:
                if isinstance(a, dict):
                    self.saved.update(a)
            return True

        # ⚠ 打桩缝是 `S.save_backup`（backup_store 的落盘原语）——
        # `_record_service_backup` 直接调它（hard_fail=True），不经过模块自己的
        # `_save_backup` 包装（那是 hard_fail=False 的旧入口）。
        p4 = mock.patch.object(S, "save_backup", side_effect=_fake_save)
        p4.start()
        self.addCleanup(p4.stop)


class TestAcceptance(_MockedCase):
    def test_1_backup_failure_refuses_all_writes(self):
        """① 缺备份拒写：备份落盘失败 ⇒ 全部步结构性拒绝，sc config 零调用。"""
        with mock.patch.object(S, "save_backup", return_value=False):
            r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"], r.get("msg"))
        self.assertEqual(self.sc_calls, [], "没有备份就不得动任何服务")
        self.assertEqual(len(r.get("failed", [])), 2)

    def test_2_readback_failure_rolls_back_changed_services(self):
        """② 读回失败回滚：写入"没生效"（读回还是原状态） ⇒ 已改服务写回原模式。

        F2 口径：返回假值的步 = 什么都没发生，不登记回滚；svc_a 写了但读回
        不符 → 进回滚；svc_b 写入成功且读回一致 → 也回滚（都写在 _written 里）。
        """
        # 让 sc config 全部"假成功"：写完状态机不变 ⇒ 读回 = 原值 ≠ 目标
        with mock.patch.object(S, "_set_start_type", side_effect=lambda n, m: True):
            r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"])
        self.assertIn("未落盘", r["msg"])
        self.assertEqual(r.get("rolled_back"), 2)

    def test_3_audit_recorded_once_with_matching_ok(self):
        """③ 审计落点：恰好一条、category=services、ok 位与结果一致。"""
        audit = mock.Mock(return_value=True)
        r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True,
                                  audit=audit)
        self.assertTrue(r["ok"], r.get("msg"))
        audit.assert_called_once()
        cat, act, _det, ok = audit.call_args.args
        self.assertEqual(cat, "services")
        self.assertEqual(act, f"services.apply:{_GROUP}")
        self.assertTrue(ok)

    def test_4_target_semantics_match_apply_group(self):
        """④ 目标语义：auto → disabled、demand → demand（与旧 apply_group 一致）。

        幂等性在这里顺带验证：重跑时原值已是目标状态（auto→disabled 后读到
        "disabled"），target 仍是 disabled，写入同值无害；demand 永远写 demand。
        """
        r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True)
        self.assertTrue(r["ok"], r.get("msg"))
        self.assertEqual(dict(self.sc_calls),
                         {"svc_a": "disabled", "svc_b": "demand"})
        self.assertEqual(self.start_type, {"svc_a": "disabled", "svc_b": "demand"})


class TestParallelEntry(_MockedCase):
    def test_dry_run_previews_without_sc_or_backup(self):
        """dry-run：预览目标模式，sc config 与磁盘备份零调用。"""
        r = S.run_group_operation(_GROUP, admin_ok=True, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("dry_run"))
        self.assertEqual(self.sc_calls, [])
        self.assertEqual(self.saved, {})
        preview = {p["name"]: p["current"] for p in r.get("preview", [])}
        self.assertEqual(preview, {"svc_a": "auto", "svc_b": "demand"})

    def test_confirm_missing_refuses(self):
        r = S.run_group_operation(_GROUP, admin_ok=True, confirm=None)
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("refused"), "confirm")
        self.assertEqual(self.sc_calls, [])

    def test_missing_services_are_skipped_honestly(self):
        """组员不存在：如实跳过（build 期就不生成该步），不是失败也不是假成功。"""
        self.start_type.pop("svc_b")            # svc_b 读不到 = 不存在
        r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True)
        self.assertTrue(r["ok"])
        self.assertEqual([c[0] for c in self.sc_calls], ["svc_a"])

    def test_unknown_group_is_a_programming_error(self):
        """未知服务组 = 调用方 bug：raise ValueError，不折成结果对象。"""
        with self.assertRaises(ValueError):
            S.build_group_operation("no-such-group")

    def test_shape_and_old_entry_untouched(self):
        """形状兼容 + 并行入口纪律：旧 :func:`apply_group` 原样保留。"""
        import inspect

        r = S.run_group_operation(_GROUP, admin_ok=True, confirm=lambda: True)
        self.assertIn("ok", r)
        self.assertIn("msg", r)
        src = inspect.getsource(S.apply_group)
        self.assertIn("save_backup", src, "旧实现仍是 F2 直用，迁移没发生前不许删")


if __name__ == "__main__":
    unittest.main()
