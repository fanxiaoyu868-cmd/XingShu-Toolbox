"""配置档引擎（P5-①）的单测：不推断、不静默丢、不未确认就写。

所有卡片都是假对象（`_FakeDef`），`all_defs` 整体替换 ⇒ 测试不碰真注册表、
不调任何真卡片的 `apply()`。落盘只在 `tempfile` 里。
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

from chudong_toolbox.modules.profiles import engine as PE  # noqa: E402


class _FakeDef:
    """只带配置档要用的那几个字段，行为可注入。"""

    def __init__(self, tid, *, name=None, category="test", risk="低风险",
                 admin=False, state="已优化", apply_result=None, apply_exc=None):
        self.id = tid
        self.name = name or f"卡{tid}"
        self.category = category
        self.risk = risk
        self.check_admin = admin
        self._state = state
        self._apply_result = apply_result if apply_result is not None else {"ok": True, "msg": "已应用"}
        self._apply_exc = apply_exc
        self.apply_calls = 0
        self.read_calls = 0

    def read(self):
        self.read_calls += 1
        if self._state == "抛异常":
            raise RuntimeError("探针读不下去")
        if self._state == "无state":
            return {"ok": True, "msg": "这张卡只回 ok"}
        return {"state": self._state}

    def apply(self):
        self.apply_calls += 1
        if self._apply_exc:
            raise self._apply_exc
        return self._apply_result


class TestExport(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-prof-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_no_inference_every_card_is_recorded(self):
        """核心反证：状态词表是杂的，**只挑「已优化」会静默丢掉确实做了的卡**。"""
        from unittest import mock

        defs = [_FakeDef("a", state="已优化"), _FakeDef("vbs", state="已关闭"),
                _FakeDef("lc", state="已启用"), _FakeDef("ws", state="已禁用"),
                _FakeDef("md", state="系统默认"), _FakeDef("t1", state="未安装")]
        dest = os.path.join(self.dir, "p.json")
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch.object(PE, "_machine_meta", return_value={}):
            r = PE.export_profile(dest)
        self.assertTrue(r["ok"], r["msg"])
        with open(dest, encoding="utf-8") as fh:
            ids = [i["id"] for i in json.load(fh)["items"]]
        self.assertEqual(ids, ["a", "vbs", "lc", "ws", "md", "t1"],
                         "六张卡都得在档里，不许按状态词挑")

    def test_missing_state_is_recorded_as_such_not_guessed(self):
        from unittest import mock

        defs = [_FakeDef("x", state="抛异常"), _FakeDef("y", state="无state")]
        dest = os.path.join(self.dir, "p2.json")
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch.object(PE, "_machine_meta", return_value={}):
            r = PE.export_profile(dest)
        with open(dest, encoding="utf-8") as fh:
            items = {i["id"]: i["state"] for i in json.load(fh)["items"]}
        self.assertEqual(items["x"], PE.STATE_UNREADABLE)
        self.assertEqual(items["y"], PE.STATE_NO_FIELD)
        self.assertEqual(sorted(r["unsure"]), ["x", "y"], "读不出的必须单列出来")

    def test_named_ids_subset_and_unknown_are_not_dropped_quietly(self):
        from unittest import mock

        defs = [_FakeDef("a"), _FakeDef("b")]
        dest = os.path.join(self.dir, "p3.json")
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch.object(PE, "_machine_meta", return_value={}):
            r = PE.export_profile(dest, ids=["a", "ghost"])
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["unknown_asked"], ["ghost"], "点名的幽灵 id 必须报出来")

    def test_write_into_non_directory_fails(self):
        from unittest import mock

        defs = [_FakeDef("a")]
        bad = os.path.join(self.dir, "afile.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("占位")
        # 把目标当成目录来写 ⇒ 必然 OSError，验证"失败不假装成功"
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch.object(PE, "_machine_meta", return_value={}):
            r = PE.export_profile(bad + "\\sub")
        self.assertFalse(r["ok"])
        self.assertIn("失败", r["msg"])

    def test_export_path_is_absolute_in_result(self):
        from unittest import mock

        defs = [_FakeDef("a")]
        dest = os.path.join(self.dir, "p4.json")
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch.object(PE, "_machine_meta", return_value={}):
            r = PE.export_profile(dest)
        self.assertTrue(os.path.isabs(r["path"]))

    def test_empty_dest_is_noop(self):
        r = PE.export_profile("")
        self.assertFalse(r["ok"])
        self.assertTrue(r["noop"])


class TestValidateAndRead(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-prof-r-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, payload, name="p.json"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        return path

    @staticmethod
    def _good():
        return {"schema": 1, "items": [
            {"id": "a", "name": "卡A", "risk": "低风险", "state": "已优化"}]}

    def test_good_profile_passes(self):
        self.assertEqual(PE.validate(self._good()), [])

    def test_unknown_schema_is_refused(self):
        bad = self._good()
        bad["schema"] = 99
        problems = PE.validate(bad)
        self.assertTrue(any("schema" in x for x in problems), problems)

    def test_duplicate_id_and_missing_fields(self):
        bad = {"schema": 1, "items": [
            {"id": "a", "name": "A", "risk": "低风险", "state": "已优化"},
            {"id": "a", "name": "", "risk": ""}]}
        problems = PE.validate(bad)
        joined = "；".join(problems)
        self.assertIn("id 重复", joined)
        self.assertIn("缺 name", joined)
        self.assertIn("缺 state", joined)

    def test_items_not_a_list_stops_early(self):
        self.assertIn("缺 items", PE.validate({"schema": 1, "items": {}})[0])

    def test_read_profile_missing_file_and_corrupt(self):
        r = PE.read_profile(os.path.join(self.dir, "nope.json"))
        self.assertFalse(r["ok"])
        self.assertIn("不存在", r["msg"])
        path = os.path.join(self.dir, "bad.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{oops")
        r2 = PE.read_profile(path)
        self.assertFalse(r2["ok"])
        self.assertIn("JSON", r2["msg"])


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-prof-plan-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _profile(self, rows):
        path = os.path.join(self.dir, "p.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "items": rows}, fh, ensure_ascii=False)
        return path

    def test_five_buckets_are_exhaustive_and_disjoint(self):
        from unittest import mock

        defs = [_FakeDef("same", state="已优化"),
                _FakeDef("chg", state="系统默认"),
                _FakeDef("adm", state="系统默认", admin=True),
                _FakeDef("uns", state="抛异常")]
        path = self._profile([
            {"id": "same", "name": "A", "risk": "低风险", "state": "已优化"},
            {"id": "chg", "name": "B", "risk": "中风险", "state": "已关闭"},
            {"id": "adm", "name": "C", "risk": "低风险", "state": "已禁用"},
            {"id": "uns", "name": "D", "risk": "低风险", "state": "已优化"},
            {"id": "ghost", "name": "E", "risk": "低风险", "state": "已优化"},
        ])
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = PE.plan_profile(path)
        b = r["buckets"]
        self.assertEqual([x["id"] for x in b["same"]], ["same"])
        self.assertEqual([x["id"] for x in b["change"]], ["chg"])
        self.assertEqual([x["id"] for x in b["need_admin"]], ["adm"])
        self.assertEqual([x["id"] for x in b["unknown"]], ["ghost"])
        self.assertEqual([x["id"] for x in b["unsure"]], ["uns"])
        total = sum(len(v) for v in b.values())
        self.assertEqual(total, 5, "五个桶必须穷尽且不重叠")

    def test_high_risk_change_is_named(self):
        from unittest import mock

        defs = [_FakeDef("hg", state="系统默认", risk="高风险")]
        path = self._profile([{"id": "hg", "name": "H", "risk": "高风险", "state": "已优化"}])
        with mock.patch.object(PE, "all_defs", return_value=defs), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = PE.plan_profile(path)
        self.assertEqual([x["id"] for x in r["high_risk_change"]], ["hg"])
        self.assertIn("高风险", r["msg"])

    def test_plan_never_calls_apply(self):
        """对照是只读的：任何 `apply()` 被调用都算越界。"""
        from unittest import mock

        d = _FakeDef("a", state="系统默认")
        path = self._profile([{"id": "a", "name": "A", "risk": "低风险", "state": "已优化"}])
        with mock.patch.object(PE, "all_defs", return_value=[d]):
            PE.plan_profile(path)
        self.assertEqual(d.apply_calls, 0)


class TestApply(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="jin-prof-apply-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _profile(self, rows):
        path = os.path.join(self.dir, "p.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"schema": 1, "items": rows}, fh, ensure_ascii=False)
        return path

    def test_refuses_without_confirm_and_touches_nothing(self):
        from unittest import mock

        d = _FakeDef("a", state="系统默认")
        path = self._profile([{"id": "a", "name": "A", "risk": "低风险", "state": "已优化"}])
        with mock.patch.object(PE, "all_defs", return_value=[d]):
            r = PE.apply_profile(path)
        self.assertFalse(r["ok"])
        self.assertTrue(r["noop"])
        self.assertEqual(d.apply_calls, 0)
        self.assertIn("confirm", r["msg"])

    def test_applies_only_changed_and_reports_partial(self):
        from unittest import mock

        ok_def = _FakeDef("a", state="系统默认")
        fail_def = _FakeDef("b", state="系统默认",
                            apply_result={"ok": False, "msg": "备份写不进，已拒绝写入"})
        same_def = _FakeDef("c", state="已优化")
        path = self._profile([
            {"id": "a", "name": "A", "risk": "低风险", "state": "已优化"},
            {"id": "b", "name": "B", "risk": "低风险", "state": "已优化"},
            {"id": "c", "name": "C", "risk": "低风险", "state": "已优化"},
        ])
        with mock.patch.object(PE, "all_defs", return_value=[ok_def, fail_def, same_def]), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = PE.apply_profile(path, confirm=True)
        self.assertEqual(r["applied"], ["a"])
        self.assertEqual([f["id"] for f in r["failed"]], ["b"])
        self.assertIn("备份写不进", r["failed"][0]["msg"])
        self.assertTrue(r["partial"], "改了一半必须明说")
        self.assertIn("不会被自动撤销", r["msg"])
        self.assertEqual(same_def.apply_calls, 0, "默认不重跑已相同的项")
        self.assertFalse(r["ok"], "有失败项的整体结论就是失败")

    def test_force_reapplies_identical_items(self):
        from unittest import mock

        d = _FakeDef("a", state="已优化")
        path = self._profile([{"id": "a", "name": "A", "risk": "低风险", "state": "已优化"}])
        with mock.patch.object(PE, "all_defs", return_value=[d]), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = PE.apply_profile(path, confirm=True, force=True)
        self.assertEqual(d.apply_calls, 1)
        self.assertEqual(r["applied"], ["a"])

    def test_exception_in_one_item_does_not_abort_the_rest(self):
        from unittest import mock

        boom = _FakeDef("a", state="系统默认", apply_exc=RuntimeError("炸了"))
        good = _FakeDef("b", state="系统默认")
        path = self._profile([
            {"id": "a", "name": "A", "risk": "低风险", "state": "已优化"},
            {"id": "b", "name": "B", "risk": "低风险", "state": "已优化"},
        ])
        with mock.patch.object(PE, "all_defs", return_value=[boom, good]), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = PE.apply_profile(path, confirm=True)
        self.assertEqual(r["applied"], ["b"], "一项异常不该吞掉后面的项")
        self.assertIn("RuntimeError", r["failed"][0]["msg"])

    def test_card_disappearing_between_plan_and_apply_is_reported(self):
        """计划说有、执行时卡片没了（两趟 `all_defs` 之间被摘掉）⇒ 如实计失败。

        第一版我把这条写成"卡片一开始就不存在"，那是 `unknown` 桶的活，
        永远走不到这个分支——**断言错了不是代码错了**，这里改成真的制造竞态形状。
        """
        from unittest import mock

        path = self._profile([{"id": "gone", "name": "G", "risk": "低风险", "state": "已优化"}])
        plan_defs = [_FakeDef("gone", state="系统默认")]
        apply_defs: list = []
        with mock.patch.object(PE, "all_defs", side_effect=[plan_defs, apply_defs]), \
                mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = PE.apply_profile(path, confirm=True)
        self.assertEqual(r["applied"], [])
        self.assertEqual([f["msg"] for f in r["failed"]], ["计划里有、执行时找不到了"])
        self.assertFalse(r["ok"])


class TestContract(unittest.TestCase):
    def test_all_public_functions_return_contract_dicts(self):
        from chudong_toolbox.core.result import coerce_result

        for fn, args in ((PE.export_profile, ("",)), (PE.read_profile, ("",)),
                         (PE.plan_profile, ("/nonexistent/x.json",)),
                         (PE.apply_profile, ("/nonexistent/x.json",))):
            coerce_result(fn(*args), fn.__name__)


if __name__ == "__main__":
    unittest.main()
