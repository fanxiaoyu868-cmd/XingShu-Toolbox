# -*- coding: utf-8 -*-
"""网络族接入 F6 管线的四项验收（GPT 阶段 B 第二族，ISS-112 迁移样板之二）。

**打桩纪律与打桩缝（本文件最重要的约定）**：六族开关写的是 HKLM 注册表
（TCP/AFD/NDIS 参数），任何用例都**不得**触到真实注册表。

打桩缝是 ``O._NETWORK_OP_STEPS`` 本身，而不是模块属性——`build_network_registry_operation`
在构建期用 ``fn=sf`` **把表里的函数对象捕获进步骤闭包**，事后再 patch 模块属性
打不进去（本文件第一版就红在这里）。把整张表换成合成 Mock 表，管线编排行为
就能被完整观察；真实写系统的行为由各 tweak 自己的回归与 F2 钉住。

与电源族的一个刻意差异（不要"统一"掉）：网络族的步骤**没有 ``before``/
``read_before``** ——原值事实落在模块自己的磁盘备份（``_backup_registry_value``
首写为准），restore = 同函数反向开关。管线用标记备份满足"先备份后写"护栏，
真正的恢复凭据在磁盘上，进程死了也能还原。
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

from chudong_toolbox.modules.network import optimizer as O  # noqa: E402

_N_FAMILIES = 5


class _SyntheticTableCase(unittest.TestCase):
    """把步骤表换成合成 Mock 表的基类（五族；fastopen 刻意不在内）。

    ``self.switches[i]`` = 第 i 族开关（do_write/restore 共用，按实参区分方向）；
    ``self.statuses[i]`` = 第 i 族只读状态（read_back，expect 的对照）。
    """

    def setUp(self) -> None:
        #: 真实表先存住，供"声明与 STATUS_FNS 同源"判据使用
        self.real_table = O._NETWORK_OP_STEPS
        self.switches = [mock.Mock(return_value=True) for _ in range(_N_FAMILIES)]
        self.statuses = [mock.Mock(return_value=True) for _ in range(_N_FAMILIES)]
        self.table = tuple(
            (f"族{i}", self.switches[i], self.statuses[i])
            for i in range(_N_FAMILIES)
        )
        p = mock.patch.object(O, "_NETWORK_OP_STEPS", self.table)
        p.start()
        self.addCleanup(p.stop)


class TestAcceptance(_SyntheticTableCase):
    def test_1_one_family_failing_rolls_back_all(self):
        """① 一族写失败（内部备份失败返回假值）⇒ 该步失败 + 全部族逆序回滚。

        与旧 master_optimize 的语义差异是**有意的**：全有或全无，不留半残状态。
        """
        self.switches[0].side_effect = lambda e: False   # 模拟内部备份失败返回假值
        r = O.run_network_registry_operation(admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"])
        self.assertEqual(len(r.get("failed", [])), 1)
        # 回滚语义 = F2 的口径：**只有"已写入"的步才回滚**。返回假值的步被认定
        # 为"什么都没发生"，不登记回滚——家族内部若真发生了部分写入，恢复凭据
        # 在模块自己的磁盘备份里（restore/下次 disable 可达），这是本粒度下
        # 如实声明的边界，不是管线缺陷。
        for i, sw in enumerate(self.switches):
            called_args = [c.args[0] for c in sw.call_args_list]
            if i == 0:
                self.assertNotIn(False, called_args, "失败族没有可回滚的已写入步")
            else:
                self.assertIn(False, called_args, "成功族必须被回滚（以 False 调用）")

    def test_2_readback_mismatch_rolls_back(self):
        """② 读回失败回滚：状态函数与期望（enable=True）不符 ⇒ 全部步失败 + 回滚。"""
        for st in self.statuses:
            st.return_value = False
        r = O.run_network_registry_operation(admin_ok=True, confirm=lambda: True)
        self.assertFalse(r["ok"])
        self.assertIn("未落盘", r["msg"])
        for sw in self.switches:
            self.assertIn(False, [c.args[0] for c in sw.call_args_list])

    def test_3_audit_recorded_once_with_matching_ok(self):
        """③ 审计落点：恰好一条、category=network、ok 位与结果一致。"""
        audit = mock.Mock(return_value=True)
        r = O.run_network_registry_operation(admin_ok=True, confirm=lambda: True,
                                             audit=audit)
        self.assertTrue(r["ok"], r.get("msg"))
        audit.assert_called_once()
        cat, act, _det, ok = audit.call_args.args
        self.assertEqual(cat, "network")
        self.assertEqual(act, "network.registry_tweaks")
        self.assertTrue(ok)

    def test_4_idempotent_rerun_writes_same_values(self):
        """④ 幂等重跑：状态与期望一致时重跑 = 再写一遍相同值，结果仍成功。

        诚实边界：管线没有"已达成就跳过"语义（WriteTxn 无 condition 概念），
        重跑写同值无害但确实发生——与模块磁盘备份"首写为准"的护栏配合是安全的。
        """
        r1 = O.run_network_registry_operation(admin_ok=True, confirm=lambda: True)
        self.assertTrue(r1["ok"])
        calls_after_first = [sw.call_count for sw in self.switches]
        r2 = O.run_network_registry_operation(admin_ok=True, confirm=lambda: True)
        self.assertTrue(r2["ok"])
        for sw, n1 in zip(self.switches, calls_after_first):
            self.assertEqual(sw.call_count, n1 * 2, "重跑会以相同实参再执行一遍")


class TestParallelEntry(_SyntheticTableCase):
    def test_dry_run_lists_six_families_without_calling_switches(self):
        """dry-run：预览六族且零调用（六族未声明 read_before，预览如实标注）。"""
        r = O.run_network_registry_operation(admin_ok=True, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("dry_run"))
        self.assertEqual([sw.call_count for sw in self.switches], [0] * _N_FAMILIES,
                         "预览不得调用任何开关")
        self.assertEqual(len(r.get("preview", [])), _N_FAMILIES)
        for item in r["preview"]:
            self.assertIn("未声明原值读取", item["current"])

    def test_confirm_missing_refuses(self):
        r = O.run_network_registry_operation(admin_ok=True, confirm=None)
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("refused"), "confirm")
        self.assertEqual([sw.call_count for sw in self.switches], [0] * _N_FAMILIES)

    def test_disable_variant_flips_restore_direction(self):
        """enable=False 的镜像操作：do_write 关、restore 开（回滚方向随之翻转）。"""
        # disable 操作的期望状态是 False：让状态函数返回 False（读回一致）
        for st in self.statuses:
            st.return_value = False
        # 第一族 do_write 失败（写 False 没成功）⇒ 触发回滚：restore 以 True 调用
        self.switches[0].side_effect = lambda e: e is True
        r = O.run_network_registry_operation(enable=False, admin_ok=True,
                                             confirm=lambda: True)
        self.assertFalse(r["ok"])
        self.assertNotIn(True, [c.args[0] for c in self.switches[0].call_args_list],
                         "失败族不进回滚（F2 口径）")
        for sw in self.switches[1:]:
            self.assertIn(True, [c.args[0] for c in sw.call_args_list],
                          "成功族的回滚必须调用反向（enable=True）")

    def test_shape_and_static_declaration(self):
        """形状与声明：真实步骤表与 STATUS_FNS **按函数**同源，只加一边就是漂移。"""
        real_status = {sf.__name__ for _l, _f, sf in self.real_table}
        declared_status = {sf.__name__ for sf in O.STATUS_FNS.values()}
        self.assertEqual(real_status, declared_status,
                         "操作步骤与 STATUS_FNS 必须同源，只加一边就是漂移")
        op = O.build_network_registry_operation()
        self.assertEqual(op.id, "network.registry_tweaks")
        self.assertEqual(op.module, "modules.network.optimizer")
        self.assertEqual(len(op.steps), len(self.real_table))


if __name__ == "__main__":
    unittest.main()
