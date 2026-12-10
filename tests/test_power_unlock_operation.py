# -*- coding: utf-8 -*-
"""电源族接入 F6 管线的四项验收（GPT 阶段 B 迁移判据，ISS-112 的迁移样板）。

**打桩纪律（本文件最重要的约定）**：被测对象写的是电源方案的 ``Attributes`` 位，
用户已锁定电源计划 —— 全部 IO（枚举 / 备份读写 / 属性写删 / 读回）一律 mock，
任何用例都**不得**触到真实注册表。断言的四种性质是管线的**编排**行为，
真实 IO 的行为已由 F2 自己的回归钉住。

四项验收（GPT 阶段 B 口径）：
① 缺备份拒写 —— ``_save_backup`` 失败 ⇒ 每步被结构性拒绝，写函数零调用；
② 读回失败回滚 —— 读回与期望不符 ⇒ 整批回滚，restore 逐个被调；
③ 审计落点 —— 恰好一条审计且 ok 位与结果一致；
④ 幂等重跑 —— 已是目标状态时构建返回 None，入口报 noop 而不是再写一遍。

夹具口径说明（写错过一次的地方）：默认口径（``force_visible=False``）只清
**显式隐藏位**，"原本没有 Attributes 值"的节点不算目标（那是「强制可见」口径
的事）。所以夹具用两个带隐藏位的节点（0x3 → 0x2、0x1 → 0x0），两步都成立。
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

from chudong_toolbox.modules.power import unlock as U  # noqa: E402


def _node(sub: str, setting: str, attributes):
    return U.PowerSettingNode(
        subgroup_guid=sub + "-guid", setting_guid=setting + "-guid",
        subgroup_alias=sub + "组", setting_name=setting + "名",
        attributes=attributes,
    )


class _IOTestCase(unittest.TestCase):
    """全部 IO 打桩的基类：两个带隐藏位的节点（默认口径各是一步）。"""

    def setUp(self) -> None:
        self.nodes = [_node("sub1", "set1", 0x3),   # 0x3 & ~0x1 = 0x2
                      _node("sub2", "set2", 0x1)]   # 0x1 & ~0x1 = 0x0
        p = mock.patch.object(U, "iter_power_settings", return_value=list(self.nodes))
        p.start()
        self.addCleanup(p.stop)
        self.saved: dict = {}
        p2 = mock.patch.object(U, "_load_backup", side_effect=lambda: dict(self.saved))
        p2.start()
        self.addCleanup(p2.stop)

        def _fake_save(backup):
            self.saved.clear()
            self.saved.update(backup)
            return True

        p3 = mock.patch.object(U, "_save_backup", side_effect=_fake_save)
        p3.start()
        self.addCleanup(p3.stop)
        #: 写入即"持久化成功"：读回读的是 written（写后读回一致 ⇒ 正常路径）
        self.written: dict[str, int] = {}
        p4 = mock.patch.object(
            U, "_write_attributes",
            side_effect=lambda path, v: self.written.__setitem__(path, v) or True)
        p4.start()
        self.addCleanup(p4.stop)
        self.deleted: list[str] = []
        p5 = mock.patch.object(
            U, "_delete_attributes",
            side_effect=lambda path: (self.written.pop(path, None),
                                      self.deleted.append(path)) and True)
        p5.start()
        self.addCleanup(p5.stop)
        p6 = mock.patch.object(U, "_read_attributes_at",
                               side_effect=lambda path: self.written.get(path))
        p6.start()
        self.addCleanup(p6.stop)

    def _expected_paths(self) -> list[str]:
        return [n.key_path for n in self.nodes]


class TestAcceptance(_IOTestCase):
    def test_1_backup_failure_refuses_all_writes(self):
        """① 缺备份拒写：备份落盘失败 ⇒ 每步结构性拒绝，_write_attributes 零调用。"""
        with mock.patch.object(U, "_save_backup", return_value=False):
            r = U.run_unlock_operation(admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"], r.get("msg"))
        self.assertEqual(self.written, {}, "没有备份就不得写任何属性")
        self.assertEqual(r.get("targets"), 2)

    def test_2_readback_failure_rolls_everything_back(self):
        """② 读回失败回滚：写入"没有持久化"（读回永远是旧值） ⇒ 每步 restore。

        断言按**调用形状**而不是总数：两步的 do_write 各写一次；回滚后两个路径
        各被写回一次原值（restore 走 `_write_attributes`，因为两步的旧值都不是
        None），`_delete_attributes` 一次都不该出现。写成总计数会把写入阶段和
        回滚阶段混在一起（本用例第一次就红在这里）。
        """
        stale = {n.key_path: n.attributes for n in self.nodes
                 if n.attributes is not None}
        calls: list[tuple[str, str]] = []

        with mock.patch.object(
                U, "_write_attributes",
                side_effect=lambda p, v: calls.append(("w", p)) or True), \
             mock.patch.object(U, "_read_attributes_at", side_effect=lambda p: stale.get(p)), \
             mock.patch.object(
                 U, "_delete_attributes",
                 side_effect=lambda p: calls.append(("d", p)) or True):
            r = U.run_unlock_operation(admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("rolled_back"), 2)
        for path in self._expected_paths():
            self.assertEqual(calls.count(("w", path)), 2,
                             f"{path}：一次 do_write + 一次 restore 写回")
            self.assertEqual(calls.count(("d", path)), 0,
                             "两步的旧值都不是 None，回滚必须写回而不是删除")
        self.assertIn("未落盘", r["msg"])

    def test_3_audit_recorded_once_with_matching_ok(self):
        """③ 审计落点：恰好一条、category=power、ok 位与操作结果一致。"""
        audit = mock.Mock(return_value=True)
        r = U.run_unlock_operation(admin_ok=True, confirm=lambda: True, audit=audit)
        self.assertTrue(r["ok"], r.get("msg"))
        audit.assert_called_once()
        cat, act, _det, ok = audit.call_args.args
        self.assertEqual(cat, "power")
        self.assertEqual(act, "power.unlock_hidden_settings")
        self.assertTrue(ok)
        self.assertTrue(r.get("audit_ok"))

    def test_4_idempotent_rerun_is_noop(self):
        """④ 幂等重跑：全部已是目标状态 ⇒ 构建返回 None ⇒ noop，不写一个字节。"""
        r1 = U.run_unlock_operation(admin_ok=True, confirm=lambda: True)
        self.assertTrue(r1["ok"])
        first_writes = dict(self.written)
        self.assertEqual(len(first_writes), 2)
        # 重跑：节点已处于目标状态（0x2 / 0x0） ⇒ target() 返回 None ⇒ 构建返回 None
        with mock.patch.object(U, "iter_power_settings", return_value=[
                _node("sub1", "set1", 0x2), _node("sub2", "set2", 0x0)]):
            r2 = U.run_unlock_operation(admin_ok=True, confirm=lambda: True)
        self.assertTrue(r2["ok"])
        self.assertIn("没有需要解锁", r2["msg"])
        self.assertEqual(self.written, first_writes, "重跑不得再写")


class TestParallelEntry(_IOTestCase):
    def test_dry_run_previews_without_touching_backup_or_registry(self):
        """dry-run：只有预览，磁盘备份与属性写入零调用。"""
        r = U.run_unlock_operation(admin_ok=True, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("dry_run"))
        self.assertEqual(self.saved, {}, "预览不得落备份")
        self.assertEqual(self.written, {}, "预览不得写属性")
        self.assertEqual(len(r.get("preview", [])), 2)

    def test_confirm_missing_refuses(self):
        r = U.run_unlock_operation(admin_ok=True, confirm=None)
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("refused"), "confirm")
        self.assertEqual(self.written, {})

    def test_force_visible_covers_unset_nodes(self):
        """强制可见口径：原本没有 Attributes 的节点也是目标（写 2）。"""
        with mock.patch.object(U, "iter_power_settings", return_value=[
                _node("sub9", "set9", None)]):
            r = U.run_unlock_operation(force_visible=True, admin_ok=True,
                                       confirm=lambda: True)
        self.assertTrue(r["ok"])
        self.assertEqual(r.get("targets"), 1)
        self.assertEqual(list(self.written.values()), [U.ATTRIB_VISIBLE])

    def test_output_shape_stays_compatible_with_old_unlock(self):
        """形状兼容：ok/msg/targets/backup 四键齐全（面板消费的旧形状）。"""
        r = U.run_unlock_operation(admin_ok=True, confirm=lambda: True)
        for key in ("ok", "msg", "targets", "backup"):
            self.assertIn(key, r)
        self.assertEqual(r["backup"], U._BACKUP_PATH)

    def test_old_unlock_untouched_in_source(self):
        """并行入口纪律：旧 :func:`unlock` 必须原样保留（切面板是验证通过之后的事）。"""
        import inspect

        src = inspect.getsource(U.unlock)
        self.assertIn("WriteTxn", src, "旧实现仍是 F2 直用，迁移没发生前不许删")


if __name__ == "__main__":
    unittest.main()
