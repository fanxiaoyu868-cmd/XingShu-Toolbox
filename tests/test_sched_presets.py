# -*- coding: utf-8 -*-
"""应用调度页的「按拓扑分组 + 一键方案」回归（离屏，零真实进程改动）。

为什么这些形状值得单独钉：

1. **界面不许自己算分组口径**。分组的唯一口径在 `engine.preferred_group`，
   界面只渲染。第二份口径迟早和引擎对不上（全仓铁律）。
2. **一键方案的文字必须来自真实拓扑**：按钮写着「只选性能核」而实际上本机
   只有一档能效等级，就是一句骗人的话——所以"无需筛选"时它必须**禁用**。
3. **选中状态只记一处**：预设靠 `setChecked(True)` 让 `toggled` 信号去同步
   `_selected`，不另写一份集合（两份账本迟早错位，见 ISS-076 同族）。
4. **跨处理器组时网格不画**：`logical` 是组内编号，组 0 与组 1 都有「CPU 3」，
   按编号建键的网格会互相覆盖——画出来是一张骗人的图，所以直接显示拒绝理由。

本机是 AMD 7945HX（单组、能效等级全 0、两个 CCD），所以第 1、4 条里的
「P/E 两档」与「跨组」两种形状只有**合成拓扑**能验；合成夹具刻意不复用
引擎的枚举代码，免得测试在测自己生成的数据。
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402
from chudong_toolbox.modules.sched import presets as sched_presets  # noqa: E402


def _sync_run_task(target, on_ok, *args, on_err=None, **kwargs):
    """把面板里的后台执行改成同步：测的是接线与回调，不是线程。"""
    try:
        res = target(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 模拟 TaskWorker 的失败通道
        if on_err is not None:
            on_err(f"{type(exc).__name__}: {exc}")
        return None
    on_ok(res)
    return None


def make_threads(count: int, group: int = 0, eff: int = 0, start: int = 0) -> list[dict]:
    """手写一份 `cpu_threads()` 形状的数据（不调用被测代码生成）。"""
    return [{"cpu_set_id": 256 * (group + 1) + start + i, "group": group,
             "logical": start + i, "core": (start + i) // 2, "efficiency": eff,
             "physical_index": (start + i) // 2, "thread_index": (start + i) % 2,
             "is_hyperthread": (start + i) % 2 == 1} for i in range(count)]


def make_topo(threads: list[dict], vendor: str, ccds: list[list[int]]) -> dict:
    return {"name": f"Fake {vendor}", "vendor": vendor,
            "physical": len({(t["group"], t["core"]) for t in threads}),
            "logical": len(threads), "threads": threads, "ccds": ccds, "error": ""}


class SchedPanelCase(unittest.TestCase):
    """构造面板 = 走一遍真实的 `_collect → _on_collected → 建网格 → 刷预设`。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        # 没有 QApplication 就构造 QWidget 是**硬崩**（进程直接没了，连不上
        # 报错信息），不是抛异常——别省这一步。
        cls.app = QApplication.instance() or QApplication([])

    def _build(self, topo: dict):
        from chudong_toolbox.modules.sched import panel as sp

        self.sp = sp
        patches = [
            mock.patch.object(sp, "run_task", side_effect=_sync_run_task),
            mock.patch.object(sp, "confirm", return_value=False),
            mock.patch.object(sched_engine, "topology", return_value=topo),
            mock.patch.object(sched_engine, "list_processes",
                              return_value=[{"pid": 4321, "name": "game.exe"}]),
            mock.patch.object(sched_engine, "tracked", return_value=[]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return sp.SchedPanel()


class TestGroupingAndPresets(SchedPanelCase):
    def test_hybrid_intel_groups_by_efficiency_and_preset_picks_p_cores(self):
        threads = make_threads(4, eff=255) + make_threads(8, eff=166, start=4)
        panel = self._build(make_topo(threads, "GenuineIntel", []))

        self.assertIn("能效等级", panel._topo.text())
        # 网格里有两组标题，且 12 张卡片一张不少
        captions = [panel._core_layout.itemAt(i).widget().text()
                    for i in range(panel._core_layout.count())
                    if isinstance(panel._core_layout.itemAt(i).widget(),
                                  self.sp.QLabel)]
        self.assertTrue(any("性能核（等级 255）" in c for c in captions), captions)
        self.assertTrue(any("能效核（等级 166）" in c for c in captions), captions)
        self.assertEqual(len(panel._core_buttons), 12)

        self.assertEqual(panel._pre_group_btn.text(), "只选性能核（等级 255）")
        self.assertTrue(panel._pre_group_btn.isEnabled())
        panel._pre_group_btn.click()
        self.assertEqual(panel._selected, {0, 1, 2, 3})

        panel._pre_free0_btn.click()
        self.assertEqual(panel._selected, {1, 2, 3}, "「腾出 CPU 0」没有排除 0 号核")

    def test_amd_ccd_platform_labels_the_group_it_selected(self):
        threads = make_threads(32)
        ccds = [list(range(16)), list(range(16, 32))]
        panel = self._build(make_topo(threads, "AuthenticAMD", ccds))

        self.assertIn("CCD 分组：CCD0：16 线程", panel._topo.text())
        self.assertEqual(panel._pre_group_btn.text(), "只选CCD 0")
        panel._pre_group_btn.click()
        self.assertEqual(panel._selected, set(range(16)))

    def test_single_class_cpu_disables_the_preset_instead_of_lying(self):
        """本机若只有一档、也没有 CCD 分组，「只选性能组」就没有对应事实 ⇒ 必须禁用。"""
        threads = make_threads(8)
        panel = self._build(make_topo(threads, "SomeOtherVendor", []))

        self.assertEqual(panel._pre_group_btn.text(), "只选全部核心")
        self.assertFalse(panel._pre_group_btn.isEnabled())
        self.assertFalse(panel._pre_free0_btn.isEnabled())


class TestCrossGroupRefusal(SchedPanelCase):
    def test_grid_is_not_drawn_when_core_numbers_are_ambiguous(self):
        threads = make_threads(64, group=0) + make_threads(64, group=1)
        panel = self._build(make_topo(threads, "AuthenticAMD", []))

        self.assertFalse(panel._affinity_ok)
        self.assertEqual(panel._core_buttons, {}, "跨组时还画网格 = 两份编号互相覆盖")
        self.assertIn("核心绑定不可用", panel._topo.text())
        self.assertIn("处理器组", panel._topo.text())
        self.assertFalse(panel._pre_group_btn.isEnabled())
        self.assertFalse(panel._pre_free0_btn.isEnabled())

    def test_priority_controls_stay_usable(self):
        """被关掉的只有核心绑定：优先级 / I/O / 内存是**进程级**接口，与组无关。"""
        threads = make_threads(64, group=0) + make_threads(64, group=1)
        panel = self._build(make_topo(threads, "AuthenticAMD", []))

        for combo in (panel._prio, panel._io, panel._mem):
            self.assertTrue(combo.isEnabled())


class TestPresetStore(unittest.TestCase):
    """预设存储层：文件指到临时目录，绝不碰真实 `%LOCALAPPDATA%\\烬工具箱\\`。

    钉的是**拒绝的形状**而不是"能存能读"：换机照套旧编号 = ISS-085 那个绑错核的形状，
    所以"指纹不符必须拒"、"没指纹必须拒"、"编号不在本机必须拒"三条各占一项。
    """

    def setUp(self):
        import tempfile
        from pathlib import Path as _P

        self.dir = str(_P(tempfile.mkdtemp(prefix="jin_preset_test_")))
        self.keep = (sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH)
        sched_presets._PRESETS_DIR = self.dir
        sched_presets._PRESETS_PATH = self.dir + "/sched_presets.json"
        self.threads = make_threads(8)

    def tearDown(self):
        import os

        sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH = self.keep
        try:
            os.unlink(sched_presets._PRESETS_PATH)
            os.rmdir(self.dir)
        except OSError:
            pass

    def _path(self):
        from pathlib import Path as _P
        return _P(sched_presets._PRESETS_PATH)

    def test_save_then_list_roundtrip_keeps_every_knob(self):
        out = sched_presets.save_preset("大核·腾0", logicals=[1, 2, 3], priority=128,
                                        io=1, memory=None, threads=self.threads)
        self.assertTrue(out["ok"], out["msg"])
        items = sched_presets.list_presets()
        self.assertEqual(len(items), 1)
        got = items[0]
        self.assertEqual(got["name"], "大核·腾0")
        self.assertEqual(got["logicals"], [1, 2, 3])
        self.assertEqual((got["priority"], got["io"], got["memory"]), (128, 1, None))
        self.assertEqual(got["fp"]["logical"], 8)

    def test_refusals_that_would_otherwise_store_junk(self):
        for kw, needle in (
                ({"name": "  ", "logicals": [0]}, "不能为空"),
                ({"name": "长" * 41, "logicals": [0]}, "太长"),
                ({"name": "空的一档", "logicals": []}, "至少要选"),
                ({"name": "越界", "logicals": [0, 99]}, "不在本机拓扑")):
            with self.subTest(**{"kw": kw["name"]}):
                out = sched_presets.save_preset(kw["name"], logicals=kw["logicals"],
                                                threads=self.threads)
                self.assertFalse(out["ok"])
                self.assertIn(needle, out["msg"])
        self.assertEqual(sched_presets.list_presets(), [], "被拒的写入不该留下任何东西")

    def test_duplicate_needs_an_explicit_overwrite(self):
        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        again = sched_presets.save_preset("A", logicals=[2, 3], threads=self.threads)
        self.assertFalse(again["ok"])
        self.assertIn("同名", again["msg"])
        over = sched_presets.save_preset("A", logicals=[2, 3], threads=self.threads,
                                         overwrite=True)
        self.assertTrue(over["ok"], over["msg"])
        self.assertEqual(sched_presets.list_presets()[0]["logicals"], [2, 3])

    def test_save_failure_is_reported_not_swallowed(self):
        from unittest import mock

        with mock.patch.object(sched_presets, "_save", return_value=False):
            out = sched_presets.save_preset("A", logicals=[0], threads=self.threads)
        self.assertFalse(out["ok"])
        self.assertIn("落盘", out["msg"])

    def test_resolve_refuses_when_the_machine_changed(self):
        sched_presets.save_preset("A", logicals=[0, 1, 2, 3], threads=self.threads)
        out = sched_presets.resolve("A", make_threads(12))
        self.assertFalse(out["ok"])
        self.assertIn("逻辑线程数 8→12", out["msg"], "拒绝的理由要点名差异，不能只说「不匹配」")

    def test_resolve_refuses_a_preset_without_a_fingerprint(self):
        """老数据 / 手工编辑过的文件：没有指纹就是无从判断，**不许当成"匹配"**。"""
        import json

        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        data = json.loads(self._path().read_text(encoding="utf-8"))
        data["presets"]["A"]["fp"] = {}
        self._path().write_text(json.dumps(data), encoding="utf-8")
        out = sched_presets.resolve("A", self.threads)
        self.assertFalse(out["ok"])
        self.assertIn("没有拓扑指纹", out["msg"])

    def test_resolve_refuses_a_stored_number_that_is_not_on_this_machine(self):
        """指纹对得上但编号越界（手工改过文件）——两道闸各自独立，缺一不可。"""
        import json

        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        data = json.loads(self._path().read_text(encoding="utf-8"))
        data["presets"]["A"]["logicals"] = [0, 99]
        self._path().write_text(json.dumps(data), encoding="utf-8")
        out = sched_presets.resolve("A", self.threads)
        self.assertFalse(out["ok"])
        self.assertIn("99", out["msg"])

    def test_corrupt_file_degrades_to_empty_not_crash(self):
        self._path().write_text("{ this is not json", encoding="utf-8")
        self.assertEqual(sched_presets.list_presets(), [])

    def test_delete_reports_what_it_could_not_do(self):
        self.assertFalse(sched_presets.delete_preset("没有这条")["ok"])
        sched_presets.save_preset("A", logicals=[0], threads=self.threads)
        self.assertTrue(sched_presets.delete_preset("A")["ok"])
        self.assertEqual(sched_presets.list_presets(), [])


class TestRuleStore(unittest.TestCase):
    """规则（进程名 → 方案）：钉的是"规则会不会静默什么都不做"这一族。

    最难的失效不是报错，而是**看起来设好了、实际永不命中**：
    进程名没补 `.exe`、绑了一个不存在的方案、写成了路径 —— 三条各占一项。
    """

    def setUp(self):
        import tempfile
        from pathlib import Path as _P

        self.dir = str(_P(tempfile.mkdtemp(prefix="jin_rules_test_")))
        self.keep = (sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH)
        sched_presets._PRESETS_DIR = self.dir
        sched_presets._PRESETS_PATH = self.dir + "/sched_presets.json"
        self.threads = make_threads(8)

    def tearDown(self):
        import os

        sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH = self.keep
        try:
            os.unlink(sched_presets._PRESETS_PATH)
            os.rmdir(self.dir)
        except OSError:
            pass

    def test_exe_name_is_normalized_so_rules_actually_match(self):
        self.assertEqual(sched_presets.norm_exe("delta"), "delta.exe")
        self.assertEqual(sched_presets.norm_exe(" Game.EXE "), "game.exe")
        self.assertEqual(sched_presets.norm_exe("   "), "")

    def test_rule_must_bind_an_existing_preset(self):
        out = sched_presets.set_rule("game.exe", "不存在的方案")
        self.assertFalse(out["ok"])
        self.assertIn("没有名为", out["msg"])
        self.assertEqual(sched_presets.list_rules(), [], "被拒的规则不该留下条目")

    def test_rule_rejects_a_path_and_an_empty_name(self):
        for bad in (r"D:\games\game.exe", "/tmp/game.exe", ""):
            with self.subTest(bad=bad):
                self.assertFalse(sched_presets.set_rule(bad, "A")["ok"])

    def test_rule_lifecycle(self):
        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        self.assertTrue(sched_presets.set_rule("game.exe", "A")["ok"])
        rules = sched_presets.list_rules()
        self.assertEqual([(r["exe"], r["preset"], r["enabled"]) for r in rules],
                         [("game.exe", "A", True)])
        self.assertTrue(sched_presets.set_rule_enabled("game.exe", False)["ok"])
        self.assertFalse(sched_presets.list_rules()[0]["enabled"])
        self.assertTrue(sched_presets.delete_rule("GAME.exe")["ok"])
        self.assertEqual(sched_presets.list_rules(), [])
        self.assertFalse(sched_presets.delete_rule("game.exe")["ok"])

    def test_re_enabling_clears_the_stored_error(self):
        """停用再启用 = 允许再试一次；不清 last_error 的话界面会一直挂着旧错。"""
        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        sched_presets.set_rule("game.exe", "A")
        self.assertTrue(sched_presets.mark_rule_error("game.exe", "绑不上"))
        self.assertEqual(sched_presets.list_rules()[0]["last_error"], "绑不上")
        self.assertFalse(sched_presets.mark_rule_error("game.exe", "绑不上"),
                         "内容没变就不该再写一次盘")
        sched_presets.set_rule_enabled("game.exe", True)
        self.assertEqual(sched_presets.list_rules()[0]["last_error"], "")

    def test_deleting_a_preset_reports_the_rules_left_dangling(self):
        sched_presets.save_preset("A", logicals=[0, 1], threads=self.threads)
        sched_presets.set_rule("game.exe", "A")
        out = sched_presets.delete_preset("A")
        self.assertTrue(out["ok"])
        self.assertIn("仍有 1 条规则引用", out["msg"])
        self.assertIn("game.exe", out["msg"])

    def test_a_preset_named_rules_does_not_eat_the_rules_section(self):
        """顶层分成 presets / rules 两段就是为了这个：方案叫「rules」也不能串台。"""
        sched_presets.save_preset("rules", logicals=[0], threads=self.threads)
        self.assertTrue(sched_presets.set_rule("game.exe", "rules")["ok"])
        self.assertEqual([p["name"] for p in sched_presets.list_presets()], ["rules"])
        self.assertEqual([r["exe"] for r in sched_presets.list_rules()], ["game.exe"])

    def test_unknown_file_shape_degrades_to_empty(self):
        """旧扁平格式 / 列表 / 垃圾一律当空的，不崩也不误读成"有方案"。"""
        from pathlib import Path as _P
        import json

        for junk in (json.dumps({"A": {"logicals": [0]}}), "[1, 2, 3]", '{"presets": 7}'):
            with self.subTest(junk=junk[:18]):
                _P(sched_presets._PRESETS_PATH).write_text(junk, encoding="utf-8")
                self.assertEqual(sched_presets.list_presets(), [])
                self.assertEqual(sched_presets.list_rules(), [])


class TestPanelPresetWiring(SchedPanelCase):
    """界面接线：载入只填界面，**不写系统**；被拒时一个核心都不许留下。"""

    def setUp(self):
        import tempfile
        from pathlib import Path as _P

        self.dir = str(_P(tempfile.mkdtemp(prefix="jin_preset_ui_")))
        self.keep = (sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH)
        sched_presets._PRESETS_DIR = self.dir
        sched_presets._PRESETS_PATH = self.dir + "/sched_presets.json"
        self.addCleanup(self._restore)

    def _restore(self):
        import os

        sched_presets._PRESETS_DIR, sched_presets._PRESETS_PATH = self.keep
        try:
            os.unlink(sched_presets._PRESETS_PATH)
            os.rmdir(self.dir)
        except OSError:
            pass

    def test_load_fills_the_ui_and_writes_nothing(self):
        threads = make_threads(8)
        sched_presets.save_preset("A", logicals=[1, 2], priority=128, io=3,
                                  threads=threads)
        panel = self._build(make_topo(threads, "AuthenticAMD", []))
        self.assertEqual(panel._preset_pick.itemText(0), "A")

        with mock.patch.object(sched_engine, "apply",
                               side_effect=AssertionError("载入不该改任何进程")):
            panel._load_preset()
        self.assertEqual(panel._selected, {1, 2})
        self.assertEqual(panel._prio.currentData(), 128)
        self.assertEqual(panel._io.currentData(), 3)
        self.assertEqual(panel._mem.currentData(), None, "方案没记内存档 ⇒ 保持「不修改」")
        self.assertIn("还没改任何进程", panel._status.text())

    def test_load_refusing_a_foreign_preset_leaves_nothing_selected(self):
        sched_presets.save_preset("A", logicals=[1, 2], threads=make_threads(8))
        panel = self._build(make_topo(make_threads(12), "AuthenticAMD", []))

        self.assertIn("（不适用）", panel._preset_pick.itemText(0))
        panel._load_preset()
        self.assertEqual(panel._selected, set(), "被拒的方案仍改动了界面选择")
        self.assertIn("拒绝载入", panel._status.text())

    def test_save_captures_current_selection_and_knobs(self):
        threads = make_threads(8)
        panel = self._build(make_topo(threads, "AuthenticAMD", []))
        panel._preset_name.setText("我的方案")
        panel._prio.setCurrentIndex(panel._prio.findData(128))
        for n in (0, 3, 4):
            panel._core_buttons[n].setChecked(True)

        panel._save_preset()
        stored = sched_presets.list_presets()
        self.assertEqual(len(stored), 1, stored)
        self.assertEqual(stored[0]["logicals"], [0, 3, 4])
        self.assertEqual(stored[0]["priority"], 128)
        self.assertEqual(panel._preset_name.text(), "", "存完应清空名字框，避免下次误覆盖")


    def test_bind_rule_creates_it_and_starts_the_poller_immediately(self):
        """建规则当场就要开始生效——轮询线程只在启动时判断过一次，不补就等下次开机。"""
        from chudong_toolbox.modules.sched import enforce as sched_enforce

        threads = make_threads(8)
        sched_presets.save_preset("A", logicals=[1, 2], threads=threads)
        panel = self._build(make_topo(threads, "AuthenticAMD", []))
        panel._proc_list.setCurrentRow(0)
        with mock.patch.object(sched_enforce, "start_poller", return_value=True) as starter:
            panel._bind_rule()
        self.assertEqual([r["exe"] for r in sched_presets.list_rules()], ["game.exe"])
        self.assertEqual(starter.call_count, 1)
        self.assertIn("game.exe", panel._rule_list.item(0).text())

    def test_bind_rule_refuses_a_preset_this_machine_cannot_apply(self):
        """绑一个换机后失效的方案 = 造一条每 5 秒失败一次的僵尸规则，当场就拒。"""
        from chudong_toolbox.modules.sched import enforce as sched_enforce

        sched_presets.save_preset("A", logicals=[1, 2], threads=make_threads(8))
        panel = self._build(make_topo(make_threads(12), "AuthenticAMD", []))
        panel._proc_list.setCurrentRow(0)
        with mock.patch.object(sched_enforce, "start_poller") as starter:
            panel._bind_rule()
        self.assertEqual(sched_presets.list_rules(), [], "规则不该被创建")
        self.assertEqual(starter.call_count, 0)
        self.assertIn("规则没有创建", panel._status.text())

    def test_delete_rule_needs_a_confirm_and_shows_stored_errors(self):
        from chudong_toolbox.modules.sched import panel as sp

        threads = make_threads(8)
        sched_presets.save_preset("A", logicals=[1], threads=threads)
        sched_presets.set_rule("game.exe", "A")
        sched_presets.mark_rule_error("game.exe", "无法打开目标进程（需要管理员）")
        sched_presets.set_rule_enabled("game.exe", False)   # 真实路径里是 tick() 停用的
        panel = self._build(make_topo(threads, "AuthenticAMD", []))
        self.assertIn("需要管理员", panel._rule_list.item(0).text())
        self.assertIn("已停用", panel._rule_list.item(0).text())

        panel._rule_list.setCurrentRow(0)
        panel._delete_rule()                    # 夹具里 confirm 默认返回 False
        self.assertEqual(len(sched_presets.list_rules()), 1, "没确认就把规则删了")
        with mock.patch.object(sp, "confirm", return_value=True):
            panel._delete_rule()
        self.assertEqual(sched_presets.list_rules(), [])


if __name__ == "__main__":
    unittest.main()
