"""回滚库存报告（P5-③）的单测：口径、覆盖面塌陷的可见性、以及"绝不写盘"。

真实备份文件一律不进测试：每个存储的路径都打桩到 `tempfile` 里的假文件。
"""
import json
import os
import sys
import tempfile
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.tweaks import rollback_report as RR  # noqa: E402


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    return path


class TestBuildReport(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-rr-")
        # 只把 tweaks 与 services 两个存储指到假文件，其余保持真实路径（只读，不写）
        self.tweaks_path = os.path.join(self.dir, "tweaks.json")
        self.services_path = os.path.join(self.dir, "services.json")
        self._p1 = _write_json(self.tweaks_path, {
            "t1": {"HKLM": {"value": 1, "subkey": "S", "value_name": "N"}},
            "t2": {"HKCU": {"value": None, "subkey": "S", "value_name": "M"}},
        })
        self._p2 = _write_json(self.services_path, {"svc_a": {"HKLM": {}}})

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_counts_entries_and_marks_restore_by_delete(self):
        from unittest import mock

        with mock.patch.object(RR, "_STORES", (
                ("tweaks", "tweaks.engine", "_BACKUP_PATH", "注册表优化项"),)), \
                mock.patch("chudong_toolbox.modules.tweaks.engine._BACKUP_PATH",
                           self.tweaks_path):
            r = RR.build_report()
        self.assertTrue(r["ok"], r["msg"])
        s = r["stores"][0]
        self.assertEqual(s["status"], "present")
        self.assertEqual(s["entries"], 2)
        # t2 的原值是 None ⇒ "回滚=删除"，必须被数出来（不是"能恢复成某个值"）
        self.assertIn("2 个值位", s["note"])
        self.assertIn("1 个的原始状态是「不存在」", s["note"])

    def test_empty_file_is_not_reported_as_having_backup(self):
        """本机实测形状：`memory_backup.json` 是 2 字节的 `{}` ⇒ 文件在但 0 条。"""
        from unittest import mock

        empty = _write_json(os.path.join(self.dir, "empty.json"), {})
        with mock.patch.object(RR, "_STORES", (
                ("memory", "tweaks.memory", "_BACKUP_FILE", "内存档位"),)), \
                mock.patch("chudong_toolbox.modules.tweaks.memory._BACKUP_FILE", empty):
            r = RR.build_report()
        s = r["stores"][0]
        self.assertEqual(s["status"], "present")
        self.assertEqual(s["entries"], 0)
        self.assertIn("不算有备份", s["note"])
        self.assertEqual(r["summary"]["stores_with_backup"], 0)

    def test_absent_file_is_ok_not_a_failure(self):
        """从未用过某功能 ⇒ status=absent，报告整体仍可信（ok=True）。"""
        from unittest import mock

        with mock.patch.object(RR, "_STORES", (
                ("vbs", "system.vbs", "_BACKUP_PATH", "VBS / 内存完整性"),)):
            r = RR.build_report()
        self.assertTrue(r["ok"])
        self.assertEqual(r["stores"][0]["status"], "absent")
        self.assertEqual(r["summary"]["stores_with_backup"], 0)

    def test_corrupt_json_breaks_the_report_not_silently_zero(self):
        from unittest import mock

        bad = os.path.join(self.dir, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with mock.patch.object(RR, "_STORES", (
                ("tweaks", "tweaks.engine", "_BACKUP_PATH", "注册表优化项"),)), \
                mock.patch("chudong_toolbox.modules.tweaks.engine._BACKUP_PATH", bad):
            r = RR.build_report()
        self.assertFalse(r["ok"], "报告自己读不动时不许冒充全面")
        self.assertEqual(r["stores"][0]["status"], "corrupt")
        self.assertEqual(r["summary"]["stores_broken"], 1)

    def test_renamed_attribute_is_reported_as_coverage_drift(self):
        """宿主把常量改名 ⇒ 这是**报告**与代码脱钩，必须点名，不能报"没备份"。"""
        from unittest import mock

        with mock.patch.object(RR, "_STORES", (
                ("tweaks", "tweaks.engine", "_BACKUP_PATH_TYPO", "注册表优化项"),)):
            r = RR.build_report()
        self.assertFalse(r["ok"])
        s = r["stores"][0]
        self.assertEqual(s["status"], "unavailable")
        self.assertIn("脱钩", s["note"])
        self.assertIn("_BACKUP_PATH_TYPO", s["note"])

    def test_missing_module_is_visible(self):
        from unittest import mock

        with mock.patch.object(RR, "_STORES", (
                ("ghost", "no.such.module", "_X", "幽灵"),)):
            r = RR.build_report()
        self.assertFalse(r["ok"])
        self.assertIn("模块导入失败", r["stores"][0]["note"])

    def test_summary_math_and_msg_agree(self):
        from unittest import mock

        with mock.patch.object(RR, "_STORES", (
                ("tweaks", "tweaks.engine", "_BACKUP_PATH", "注册表优化项"),
                ("services", "tweaks.services", "_BACKUP_PATH", "服务开关"),
                ("vbs", "system.vbs", "_BACKUP_PATH", "VBS / 内存完整性"),)), \
                mock.patch("chudong_toolbox.modules.tweaks.engine._BACKUP_PATH",
                           self.tweaks_path), \
                mock.patch("chudong_toolbox.modules.tweaks.services._BACKUP_PATH",
                           self.services_path):
            r = RR.build_report()
        summary = r["summary"]
        self.assertEqual(summary["stores_total"], 3)
        self.assertEqual(summary["stores_readable"], 3)
        self.assertEqual(summary["entries_total"],
                         sum(int(s["entries"] or 0) for s in r["stores"]))
        self.assertEqual(summary["entries_total"], 3, "夹具是 2 + 1 条")
        self.assertIn("3/3", r["msg"])
        self.assertIn("注册表优化项", r["msg"])
        self.assertNotIn("VBS", r["msg"].split("；")[1], "absent 的存储不该出现在'有备份'里")


class TestOwnershipReporting(unittest.TestCase):
    """无主键提示（ISS-076）：三态，且**只问 tweaks 那一份**。

    `tweaks_backup.json` 的顶层键是 tweak_id/别名，与 `TweakDef.id` 不是一一对应；
    其余存储的键是服务名、适配器名、任务名——拿 tweak 的归属表去问它们，
    得到的会是**一批假孤儿**（ISS-076 里我犯的错的镜像版本），所以必须钉住不判。
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-rr-own-")
        self._stores = (
            ("tweaks", "tweaks.engine", "_BACKUP_PATH", "注册表优化项"),
            ("services", "tweaks.services", "_BACKUP_PATH", "服务开关"),
        )

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _report(self, tweaks_payload, services_payload=None):
        from unittest import mock

        tp = _write_json(os.path.join(self.dir, "t.json"), tweaks_payload)
        sp = _write_json(os.path.join(self.dir, "s.json"),
                         services_payload or {"svc_a": {"HKLM": {}}})
        with mock.patch.object(RR, "_STORES", self._stores), \
                mock.patch("chudong_toolbox.modules.tweaks.engine._BACKUP_PATH", tp), \
                mock.patch("chudong_toolbox.modules.tweaks.services._BACKUP_PATH", sp):
            return RR.build_report()

    def test_all_owned_keys_are_said_so(self):
        r = self._report({"audio_duck": {"HKLM": {}}, "timer": {"HKLM": {}}})
        self.assertTrue(r["ok"], r["msg"])
        self.assertIn("全部有代码认领", r["msg"])
        self.assertTrue(r["summary"]["ownership_checked"])
        self.assertIsNone(r["summary"]["unowned_keys"])

    def test_orphan_is_reported_but_does_not_break_the_report(self):
        """"有孤儿"是**关于用户系统的事实**：报告照样可信（ok 不动），但必须写进 msg。"""
        r = self._report({"audio_duck": {"HKLM": {}}, "zz_orphan": {"HKLM": {}}})
        self.assertTrue(r["ok"], "报告读到了事实，不该因为事实难看而自称不可信")
        self.assertIn("无主备份键 1 个", r["msg"])
        self.assertIn("tweaks:zz_orphan", r["msg"])
        self.assertEqual(r["summary"]["unowned_keys"], ["tweaks:zz_orphan"])

    def test_unavailable_ownership_makes_the_report_untrustworthy(self):
        """"判不了"是**报告自己的覆盖面缺口** ⇒ ok=False，且不许暗示"全是孤儿"。"""
        from unittest import mock

        with mock.patch("chudong_toolbox.modules.backup_ownership.unowned_or_unknown",
                        return_value=(None, "无法判定：造一个断")):
            r = self._report({"audio_duck": {"HKLM": {}}})
        self.assertFalse(r["ok"])
        self.assertIn("归属判定不可用", r["msg"])
        self.assertIn("无法判定", r["msg"])
        self.assertFalse(r["summary"]["ownership_checked"])
        self.assertIsNone(r["summary"]["unowned_keys"])
        self.assertIsNone(r["stores"][0]["ownership"]["unowned"],
                          "None = 不知道；[] = 知道没有。两者不许混")

    def test_missing_table_function_is_read_as_unavailable(self):
        """冻结产物里表模块可能在（ISS-077 那族），但函数改名 ⇒ 走"读不到"分支。"""
        import contextlib

        from chudong_toolbox.modules import backup_ownership as BO

        saved = BO.unowned_or_unknown
        with contextlib.ExitStack() as stack:
            del BO.unowned_or_unknown
            stack.callback(setattr, BO, "unowned_or_unknown", saved)
            r = self._report({"audio_duck": {"HKLM": {}}})
        self.assertFalse(r["ok"])
        self.assertIn("归属表读不到", r["msg"])
        self.assertFalse(r["summary"]["ownership_checked"])

    def test_other_stores_are_never_judged(self):
        """服务名不在 tweak 归属体系里：`svc_a` 必须**不进**归属判定。"""
        r = self._report({"audio_duck": {"HKLM": {}}, "zz_orphan": {"HKLM": {}}},
                         {"svc_a": {"HKLM": {}}, "svc_b": {"HKLM": {}}})
        svc = [s for s in r["stores"] if s["key"] == "services"][0]
        self.assertIsNone(svc["ownership"], "不该拿 tweak 的表去问服务名")
        self.assertIn("无主备份键 1 个", r["msg"])
        self.assertNotIn("svc_a", r["msg"])

    def test_empty_tweaks_store_skips_ownership(self):
        """0 条键没有可问的东西：不设 ownership，也不报"全部有代码认领"。"""
        r = self._report({})
        self.assertTrue(r["ok"])
        self.assertIsNone(r["stores"][0]["ownership"])
        self.assertNotIn("有代码认领", r["msg"])


class TestReadOnlyInvariant(unittest.TestCase):
    def test_build_report_creates_no_files(self):
        """报告只读：跑一遍不得在数据目录里新增/改动任何文件。"""
        import glob

        snap = sorted(glob.glob(os.path.join(_env_guard.SANDBOX, "**"), recursive=True))
        RR.build_report()
        after = sorted(glob.glob(os.path.join(_env_guard.SANDBOX, "**"), recursive=True))
        self.assertEqual(snap, after, "回滚报告不得写盘")

    def test_result_contract_shape(self):
        from chudong_toolbox.core.result import coerce_result

        coerce_result(RR.build_report(), "rollback_report.build_report")


if __name__ == "__main__":
    unittest.main()
