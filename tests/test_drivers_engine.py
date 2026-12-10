"""第三方驱动盘点/导出的单元测试（P4 / B3 只读先行）。

零真实 pnputil 调用：`_run` 全部打桩。`export_driver` 的成功判据是"目标子树里
真的出现非空 .inf"，所以成功用例**会**在临时目录里真写出一个 .inf ——
写的是 `tempfile.mkdtemp()`，不碰用户数据目录（`tests/_env_guard` 已重定向）。
"""
import os
import sys
import tempfile
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.drivers import engine as E  # noqa: E402

#: 本机 `pnputil /enum-drivers` 的真实形状（字段名与顺序照抄实测输出，
#: 记录之间空行分隔；第三条带"扩展 ID"，与本机 44 条里 3 条有该字段的形状一致）
ZH_SAMPLE = """Microsoft PnP 工具

发布名称:     oem5.inf
原始名称:      acpivpc.inf
提供程序名称:      Lenovo
类名:         System
类 GUID:         {4d36e97d-e325-11ce-bfc1-08002be10318}
驱动程序版本:     05/30/2024 15.11.30.6
签名者姓名:        Microsoft Windows Hardware Compatibility Publisher

发布名称:     oem1.inf
原始名称:      nvlti.inf
提供程序名称:      NVIDIA
类名:         Display
类 GUID:         {4d36e968-e325-11ce-bfc1-08002be10318}
驱动程序版本:     04/23/2026 32.0.15.9636
签名者姓名:        NVCleanstall Driver Modding Authority

发布名称:     oem10.inf
原始名称:      amdacpbusext.inf
提供程序名称:      AMD
类名:         Extension
类 GUID:         {e2f84ce7-8efa-411c-aa69-97454ca4cb57}
扩展 ID:       {491bc072-cc32-40b2-a29e-c1c06491da4a}
驱动程序版本:     05/15/2024 6.0.2.77
签名者姓名:        Microsoft Windows Hardware Compatibility Publisher
"""

#: 非中英语言系统的形状：标签全是陌生词，**但值形态仍然可解析**。
#: 用它锁住一条规则——认不出标签时不许把陌生文本硬分配成 provider/class/signer。
UNKNOWN_LOCALE_SAMPLE = """Microsoft PnP-verktøy

Utgitt navn:     oem7.inf
Opprinnelig navn:      xyz.inf
Leverandørnavn:      Acme
 klasse:         System
Klasse-GUID:         {4d36e97d-e325-11ce-bfc1-08002be10318}
Driver versjon:     01/02/2023 1.2.3
Signaturnavn:        Contoso
"""


class _FakeProc:
    def __init__(self, rc=0, stdout="", stderr=""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


class TestParseEnum(unittest.TestCase):
    def test_zh_sample_yields_every_field(self):
        got = E.parse_enum(ZH_SAMPLE)
        self.assertTrue(got["labels_recognized"])
        self.assertEqual(got["unknown_labels"], [])
        self.assertEqual(len(got["items"]), 3)
        first = got["items"][0]
        self.assertEqual(
            {first["published"], first["original"], first["provider"], first["class_name"],
             first["class_guid"], first["driver_version"]},
            {"oem5.inf", "acpivpc.inf", "Lenovo", "System",
             "{4d36e97d-e325-11ce-bfc1-08002be10318}", "05/30/2024 15.11.30.6"})
        self.assertFalse(first["unassigned"], "认得标签就不该有残余文本")

    def test_extended_id_is_not_mistaken_for_class_guid(self):
        rec = E.parse_enum(ZH_SAMPLE)["items"][2]
        self.assertEqual(rec["class_guid"], "{e2f84ce7-8efa-411c-aa69-97454ca4cb57}")
        self.assertEqual(rec["extended_id"], "{491bc072-cc32-40b2-a29e-c1c06491da4a}")

    def test_header_line_is_not_a_record(self):
        """`Microsoft PnP 工具` 那行既无冒号也不是记录，不许变成一条"驱动"。"""
        for rec in E.parse_enum(ZH_SAMPLE)["items"]:
            self.assertNotIn("PnP", str(rec.values()))

    def test_unknown_locale_falls_back_to_value_shape_only(self):
        got = E.parse_enum(UNKNOWN_LOCALE_SAMPLE)
        self.assertFalse(got["labels_recognized"], "陌生标签不得算识别成功")
        self.assertEqual(len(got["items"]), 1)
        rec = got["items"][0]
        self.assertEqual(rec["published"], "oem7.inf")
        self.assertEqual(rec["class_guid"], "{4d36e97d-e325-11ce-bfc1-08002be10318}")
        self.assertEqual(rec["driver_version"], "01/02/2023 1.2.3")
        self.assertNotIn("provider", rec, "把陌生词当成供应商名 = 编字段含义")
        self.assertTrue(rec["unassigned"], "认不出的行必须原样带出，不许悄悄丢")


class TestListDrivers(unittest.TestCase):
    def _patch(self, mocker, proc):
        return mocker.patch.object(E, "_run", return_value=proc)

    def test_ok_carries_count_and_items(self):
        from unittest import mock

        with mock.patch.object(E, "_run", return_value=_FakeProc(stdout=ZH_SAMPLE)):
            r = E.list_drivers()
        self.assertTrue(r["ok"])
        self.assertEqual(r["count"], 3)
        self.assertEqual(len(r["items"]), 3)
        self.assertTrue(r["labels_recognized"])

    def test_empty_parse_is_not_reported_as_no_drivers(self):
        """rc=0 但一条没解析出来 ⇒ ok=False，且不替用户下"这台机器没有驱动包"的结论。"""
        from unittest import mock

        with mock.patch.object(E, "_run", return_value=_FakeProc(stdout="Microsoft PnP 工具\n")):
            r = E.list_drivers()
        self.assertFalse(r["ok"])
        self.assertEqual(r["count"], 0)
        self.assertNotIn("没有第三方驱动", r["msg"])

    def test_missing_pnputil_says_windows_only(self):
        from unittest import mock

        with mock.patch.object(E, "_run", side_effect=FileNotFoundError()):
            r = E.list_drivers()
        self.assertFalse(r["ok"])
        self.assertIn("Windows", r["msg"])

    def test_nonzero_rc_is_failure(self):
        from unittest import mock

        with mock.patch.object(E, "_run", return_value=_FakeProc(rc=1, stdout="", stderr="x")):
            r = E.list_drivers()
        self.assertFalse(r["ok"])

    def test_result_shape_carries_ok_and_noop(self):
        """契约：返回值必须过 core.result 的形状（调用方靠 ok 判成败，不靠文案）。"""
        from unittest import mock

        from chudong_toolbox.core.result import coerce_result

        with mock.patch.object(E, "_run", side_effect=FileNotFoundError()):
            coerce_result(E.list_drivers(), "list_drivers")
        with mock.patch.object(E, "_run", return_value=_FakeProc(stdout=ZH_SAMPLE)):
            coerce_result(E.list_drivers(), "list_drivers")


class TestExportDriver(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-drivertest-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_wildcard_and_original_names_refuse_without_running(self):
        from unittest import mock

        for bad in ("*", "nvlti.inf", "", "oemX.inf"):
            with mock.patch.object(E, "_run") as run:
                r = E.export_driver(bad, self.dir)
            self.assertFalse(r["ok"], bad)
            self.assertTrue(r["noop"], f"{bad} 属于没动系统的拒绝，不是失败")
            run.assert_not_called()

    def test_rc_zero_without_landing_is_not_success(self):
        """核心反例：pnputil 说成功（rc=0 + 中文成功文案）但盘上什么都没有 ⇒ 必须判失败。"""
        from unittest import mock

        proc = _FakeProc(rc=0, stdout="驱动程序包已成功导出。\n")
        with mock.patch.object(E, "_run", return_value=proc):
            r = E.export_driver("oem1.inf", self.dir)
        self.assertFalse(r["ok"])
        self.assertEqual(r["files"], 0)
        self.assertIn("未", r["msg"])

    def test_success_requires_a_nonempty_inf_in_the_tree(self):
        from unittest import mock

        target = os.path.join(self.dir, "oem1.inf")

        def fake_run(args, timeout=None):
            os.makedirs(target, exist_ok=True)
            with open(os.path.join(target, "nvlti.inf"), "w", encoding="utf-8") as fh:
                fh.write("[Version]\n")
            return _FakeProc(rc=0, stdout="驱动程序包已成功导出。\n")

        with mock.patch.object(E, "_run", side_effect=fake_run):
            r = E.export_driver("oem1.inf", self.dir)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(r["files"], 1)
        self.assertGreater(r["bytes"], 0)
        self.assertTrue(os.path.isabs(r["path"]))

    def test_zero_byte_inf_does_not_count(self):
        from unittest import mock

        def fake_run(args, timeout=None):
            os.makedirs(os.path.join(self.dir, "oem2.inf"), exist_ok=True)
            open(os.path.join(self.dir, "oem2.inf", "empty.inf"), "w").close()
            return _FakeProc(rc=0, stdout="ok")

        with mock.patch.object(E, "_run", side_effect=fake_run):
            r = E.export_driver("oem2.inf", self.dir)
        self.assertFalse(r["ok"])

    def test_space_guard_runs_before_any_write(self):
        """空间不足 ⇒ 既不跑 pnputil 也不建目录：写一半把用户盘塞满是最差的失败形状。"""
        from unittest import mock

        with mock.patch.object(E, "_free_bytes", return_value=10 * 1024 * 1024), \
                mock.patch.object(E, "_run") as run:
            r = E.export_driver("oem1.inf", self.dir)
        self.assertFalse(r["ok"])
        self.assertIn("不足", r["msg"])
        run.assert_not_called()
        self.assertEqual(os.listdir(self.dir), [])

    def test_unknown_free_space_does_not_block(self):
        """读不到可用空间（None）不许当成"0 因此拒写"，也不当成"充足"——照常尝试，
        由落盘判据决定成败。"""
        from unittest import mock

        with mock.patch.object(E, "_free_bytes", return_value=None), \
                mock.patch.object(E, "_run", return_value=_FakeProc(rc=0, stdout="x")) as run:
            r = E.export_driver("oem3.inf", self.dir)
        run.assert_called_once()
        self.assertFalse(r["ok"])   # 没落文件 ⇒ 仍判失败
        self.assertIn("未", r["msg"])


class TestNoSystemSideEffects(unittest.TestCase):
    def test_list_drivers_passes_only_enum_argument(self):
        """盘点路径只允许 `/enum-drivers`——任何写动作出现在这里都是越界。"""
        from unittest import mock

        with mock.patch.object(E, "_run", return_value=_FakeProc(stdout=ZH_SAMPLE)) as run:
            E.list_drivers()
        self.assertEqual(run.call_args.args[0], ["/enum-drivers"])


if __name__ == "__main__":
    unittest.main()
