# -*- coding: utf-8 -*-
"""设置页新挂载的「驱动存储盘点」与「配置档」两块面板的行为回归。

离屏跑，**零真实 pnputil、零真实写盘**：引擎与文件对话框、`confirm` 全部打桩。

为什么不只测"页面能构造出来"：`walk_pages.py` 与 `CHUDONG_SELFTEST` 已经证明构造不抛。
这里要钉的是四条**判据形状**：
① 导出用的是**挂在这一行**上的引擎载荷（`item.data(Qt.UserRole)`），
   既不是从列表文字里回读，也不是靠另一份按下标对齐的列表（那会错位）；
② 读不到时说"读不到"，不许显示成"这台机器没有第三方驱动"（ISS-059 那一族）；
③ 没点过「对照」就没有「应用」（批量写系统必须建立在可见的差异之上）；
④ 成败与规模一律取引擎返回的 `msg` / `files` / `bytes`，不采信 pnputil 的文案。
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


_DRV_ITEMS = [
    {"published": "oem5.inf", "original": "acpivpc.inf", "provider": "Lenovo",
     "class_name": "System", "class_guid": "{4d36e97d}", "driver_version": "1.2.3"},
    {"published": "oem9.inf", "original": "nvdispl.inf", "provider": "NVIDIA",
     "class_name": "Display", "class_guid": "{4d36e968}", "driver_version": "31.0.15.3128"},
]


class PanelCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import Qt

        from chudong_toolbox.modules.settings import panel as sp

        self.Qt = Qt
        self.sp = sp
        self.panel = sp.SettingsPanel()
        self.patcher = mock.patch.object(sp, "run_task", side_effect=_sync_run_task)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.alerts = []
        self.alert_patch = mock.patch.object(
            sp, "alert",
            side_effect=lambda parent, title, msg, level="info": self.alerts.append((title, msg, level)))
        self.alert_patch.start()
        self.addCleanup(self.alert_patch.stop)
        # confirm **默认打桩成"取消"**：面板一旦走到真 QMessageBox，
        # 离屏模式下它会等一个永远不会来的点击 —— 套件不是变红，是不返回。
        # （10-04 反证 U4 时实测挂住 15 分钟，只能外部杀掉。）
        self.confirm_patch = mock.patch.object(sp, "confirm", return_value=False)
        self.confirm_patch.start()
        self.addCleanup(self.confirm_patch.stop)

    def groups(self):
        from PySide6.QtWidgets import QGroupBox
        from chudong_toolbox.core.widgets import SectionCard

        out = {g.title(): g for g in self.panel.findChildren(QGroupBox)}
        for sc in self.panel.findChildren(SectionCard):
            lbl = getattr(sc, "_title_lbl", None)
            if lbl is not None:
                out[lbl.text()] = sc
        return out

    def buttons_of(self, box):
        from PySide6.QtWidgets import QPushButton

        return {b.text(): b for b in box.findChildren(QPushButton)}


class TestMountShape(PanelCase):
    """挂载在既有页面上：不新增导航页，按钮都接了线。"""

    def test_two_new_groups_exist_on_settings_page(self):
        g = self.groups()
        self.assertIn("驱动存储盘点（只读）", g)
        self.assertIn("配置档（跨机分享这套优化组合）", g)

    #: 这两件事的"专属页"特征串。写进任何一页的标题/副标题/搜索别名都算它变成了页。
    #: 不用裸「驱动」：`dlss` 的副标题本来就是「DLSS · 驱动预设 · PSO」。
    _PAGE_MARKS = ("驱动存储", "配置档")

    def _marks_in_pages(self, pages):
        hits = []
        for d in pages:
            text = (d.title, d.subtitle) + tuple(d.keywords)
            hits += [m for m in self._PAGE_MARKS if any(m in t for t in text)]
        return sorted(set(hits))

    def test_two_features_never_became_a_page(self):
        """这两件事仍然挂在设置页里，没有自己的导航页。

        原名 `test_no_new_nav_page`，写的是"全站导航页 == 14"——**把全站页数抄进了一个
        与页数无关的功能测试**。2026-10-15 第 15 页（核心调度台，计划批准的新功能）上线，
        它红在"导航页仍是 14 个：不开第 15 页"：一条与驱动盘点毫无关系的门禁，用一句
        已被产品决策推翻的政策拦路，而全站页数另有两处权威判据（`test_framework.py` 的
        身份守恒 golden、`verify_feature_smoke.py` 的 `built==15`）。这里改成只问本文件
        该问的问题——**这两件事有没有变成一页**。ISS-180。
        """
        from chudong_toolbox.core.framework.registry import descriptors

        self.assertEqual(self._marks_in_pages(list(descriptors())), [],
                         "「驱动存储盘点 / 配置档」被做成了独立导航页，不再是设置页里的卡片")

    def test_page_mark_criterion_has_teeth(self):
        """双向判别力：只测"今天没命中"等于没有判据，必须看见它抓得住越界。"""
        from chudong_toolbox.core.framework.descriptor import PageDescriptor

        bad = PageDescriptor(
            title="配置档", subtitle="跨机分享这套优化组合", icon="x",
            module="..modules.profiles.panel", cls="ProfilesPanel",
            keywords=("驱动存储盘点",))
        self.assertEqual(self._marks_in_pages([bad]), ["配置档", "驱动存储"])
        # 反向对照：既有页里的裸「驱动预设」（dlss）不许被算成命中
        self.assertEqual(self._marks_in_pages([self._dlss()]), [])

    def _dlss(self):
        from chudong_toolbox.core.framework.registry import descriptors

        return next(d for d in descriptors() if "驱动" in d.subtitle)

    def test_every_new_button_is_wired(self):
        """"点了没反应"是走查最容易漏的死路（walk_pages 同款判据，这里本地钉一份）。"""
        _CLICKED = "2clicked()"
        g = self.groups()
        checked = 0
        for title in ("驱动存储盘点（只读）", "配置档（跨机分享这套优化组合）"):
            for text, btn in self.buttons_of(g[title]).items():
                checked += 1
                self.assertGreater(btn.receivers(_CLICKED), 0, f"死键：{title}/{text}")
        # 2026-10-06：驱动区块新增第 3 个按钮「检测 DRS 接口兼容性」（跨机可用性：把"本机驱动不兼容"与"没有可优化项"分开）
        self.assertEqual(checked, 6, f"新按钮应是 3（驱动）+3（配置档）=6，实际 {checked}")

    def test_apply_button_starts_disabled(self):
        """没对照过就不许应用——启用状态本身就是这条纪律的落点。"""
        self.assertFalse(self.panel._prof_apply_btn.isEnabled())


class TestDriversGroup(PanelCase):
    def _refresh_two(self):
        """走真实流程填列表（引擎 → on_done → 行载荷），别手工往面板里塞数据。"""
        with mock.patch("chudong_toolbox.modules.drivers.engine.list_drivers",
                        return_value={"ok": True, "msg": "第三方驱动包 2 个",
                                      "count": 2, "items": _DRV_ITEMS}):
            self.panel._refresh_drivers()
        self.assertEqual(self.panel._drv_list.count(), 2)

    def test_refresh_fills_rows_from_engine(self):
        self._refresh_two()
        first = self.panel._drv_list.item(0).data(self.Qt.UserRole)
        self.assertEqual(first["published"], "oem5.inf")
        self.assertIn("oem5.inf", self.panel._drv_list.item(0).text())
        # 行内缩短是为了不撑出横向滚动条；被省掉的字段必须还在（进 tooltip），
        # 否则"排版优化"就变成了"信息丢失"。
        tip = self.panel._drv_list.item(0).toolTip()
        for frag in ("acpivpc.inf", "Lenovo", "1.2.3", "{4d36e97d}"):
            self.assertIn(frag, tip, tip)
        self.assertLess(len(self.panel._drv_list.item(0).text()), 40,
                        "行文本又变长了：" + self.panel._drv_list.item(0).text())
        self.assertNotIn("盘点失败", self.panel._drv_status.text())

    def test_payload_travels_with_the_row_not_with_the_index(self):
        """行数据挂在**这一行**上：换行选中就不会导出隔壁那个包。

        这条是冲着一个具体事故形状写的：先前我用一份按下标对齐的 `_drv_items`，
        列表与载荷一处刷新另一处不清 ⇒ 显示 A 行、写入 B 包。
        """
        self._refresh_two()
        res = {"ok": True, "msg": "已导出 oem9.inf：3 个文件 / 64 字节", "noop": False,
               "path": "D:/x/oem9.inf", "files": 3, "bytes": 64}
        self.panel._drv_list.setCurrentRow(1)
        with mock.patch.object(self.sp.QFileDialog, "getExistingDirectory", return_value="D:/x"), \
                mock.patch.object(self.sp, "confirm", return_value=True), \
                mock.patch("chudong_toolbox.modules.drivers.engine.export_driver",
                           return_value=res) as ex:
            self.panel._export_driver()
        ex.assert_called_once_with("oem9.inf", "D:/x")

    def test_failed_refresh_leaves_no_selectable_payload(self):
        self._refresh_two()
        with mock.patch("chudong_toolbox.modules.drivers.engine.list_drivers",
                        return_value={"ok": False, "msg": "pnputil 超时", "items": []}):
            self.panel._refresh_drivers()
        self.assertEqual(self.panel._drv_list.count(), 0)
        with mock.patch("chudong_toolbox.modules.drivers.engine.export_driver") as ex, \
                mock.patch.object(self.sp.QFileDialog, "getExistingDirectory") as dlg:
            self.panel._export_driver()
        ex.assert_not_called()
        dlg.assert_not_called()

    def test_raising_engine_clears_stale_rows(self):
        """引擎**抛异常**（而不是返回 ok=False）也要走同一条收口：旧行不许留在盘面上可选。

        反证 U2 就是打在这里：只在 `on_done` 里清空列表的实现，异常通道会留下
        上一次盘点的行 —— 用户看到的还是那些包，但载荷与状态已经不再是这次的结果。
        """
        self._refresh_two()
        with mock.patch("chudong_toolbox.modules.drivers.engine.list_drivers",
                        side_effect=OSError("pnputil 起不来")):
            self.panel._refresh_drivers()
        self.assertEqual(self.panel._drv_list.count(), 0, "异常通道留下了可选的旧行")
        self.assertIn("盘点异常", self.panel._drv_status.text())
        self.assertTrue(any("起不来" in m or "盘点失败" in m for _t, m, _l in self.alerts),
                        self.alerts)

    def test_unreadable_is_said_not_hidden(self):
        """引擎报不出来 ⇒ 状态栏必须写"盘点失败：…"，不能留一个空列表冒充"没有驱动"。"""
        with mock.patch("chudong_toolbox.modules.drivers.engine.list_drivers",
                        return_value={"ok": False, "msg": "pnputil 返回码 1", "items": []}):
            self.panel._refresh_drivers()
        self.assertEqual(self.panel._drv_list.count(), 0)
        self.assertTrue(self.panel._drv_status.text().startswith("盘点失败："),
                        self.panel._drv_status.text())
        self.assertIn("pnputil 返回码 1", self.panel._drv_status.text())

    def test_export_requires_a_selection(self):
        with mock.patch("chudong_toolbox.modules.drivers.engine.export_driver") as ex, \
                mock.patch.object(self.sp.QFileDialog, "getExistingDirectory") as dlg:
            self.panel._export_driver()
        ex.assert_not_called()
        dlg.assert_not_called()
        self.assertTrue(any("选中" in m for _t, m, _l in self.alerts), self.alerts)

    def test_cancelled_confirmation_writes_nothing(self):
        self._refresh_two()
        self.panel._drv_list.setCurrentRow(1)
        with mock.patch.object(self.sp.QFileDialog, "getExistingDirectory",
                               return_value="D:/nowhere"), \
                mock.patch.object(self.sp, "confirm", return_value=False), \
                mock.patch("chudong_toolbox.modules.drivers.engine.export_driver") as ex:
            self.panel._export_driver()
        ex.assert_not_called()

    def test_export_uses_row_data_and_engine_payload(self):
        """"逐条点名"的证据：引擎收到的正是选中那行的 published，不是第一行。"""
        self._refresh_two()
        self.panel._drv_list.setCurrentRow(1)
        res = {"ok": True, "msg": "已导出 oem9.inf：210 个文件 / 2,768,240,640 字节 → D:/x/oem9.inf",
               "noop": False, "path": "D:/x/oem9.inf", "files": 210,
               "bytes": 2768240640}
        with mock.patch.object(self.sp.QFileDialog, "getExistingDirectory",
                               return_value="D:/x"), \
                mock.patch.object(self.sp, "confirm", return_value=True) as cf, \
                mock.patch("chudong_toolbox.modules.drivers.engine.default_backup_dir",
                           return_value="D:/default"), \
                mock.patch("chudong_toolbox.modules.drivers.engine.export_driver",
                           return_value=res) as ex:
            self.panel._export_driver()
        ex.assert_called_once_with("oem9.inf", "D:/x")
        self.assertTrue(cf.call_args.kwargs.get("danger"), "导出必须走 danger 确认")
        self.assertEqual(self.panel._drv_status.text(), res["msg"])
        self.assertEqual(self.alerts, [], "成功不该弹窗")

    def test_export_failure_surfaces_engine_message(self):
        self._refresh_two()
        self.panel._drv_list.setCurrentRow(0)
        with mock.patch.object(self.sp.QFileDialog, "getExistingDirectory",
                               return_value="D:/x"), \
                mock.patch.object(self.sp, "confirm", return_value=True), \
                mock.patch("chudong_toolbox.modules.drivers.engine.export_driver",
                           return_value={"ok": False, "msg": "空间不足：需至少 1024 MB",
                                         "noop": False}):
            self.panel._export_driver()
        self.assertIn("空间不足", self.panel._drv_status.text())
        self.assertTrue(any("空间不足" in m for _t, m, _l in self.alerts), self.alerts)


class TestProfilesGroup(PanelCase):
    def test_export_profile_shows_engine_message(self):
        res = {"ok": True, "msg": "已导出 90 项；其中 3 项本机读不出状态（按读不出记录，未冒充任何结论）",
               "noop": False, "unsure": ["a", "b", "c"], "unknown_asked": []}
        with mock.patch.object(self.sp.QFileDialog, "getSaveFileName",
                               return_value=("D:/p.json", "")), \
                mock.patch("chudong_toolbox.modules.profiles.engine.export_profile",
                           return_value=res) as ex:
            self.panel._export_profile()
        ex.assert_called_once_with("D:/p.json")
        self.assertIn("已导出 90 项", self.panel._prof_view.item(0).text())
        self.assertTrue(any("读不出状态" in self.panel._prof_view.item(i).text()
                            for i in range(self.panel._prof_view.count())))

    def _stub_plan(self, change, high=None):
        return {"ok": True, "msg": f"会改动 {len(change)} 项 / 已相同 1 项 / 本机没有 0 项 / "
                                   f"需管理员 0 项 / 读不出依据 0 项",
                "buckets": {"change": change, "same": [{"id": "s", "name": "已相同项"}],
                            "unknown": [], "need_admin": [], "unsure": []},
                "high_risk_change": high or [], "meta": {"hostname": "PLAY-01",
                                                          "app_version": "1.2.71"},
                "app": {}}

    def test_export_failure_alerts_not_just_a_list_line(self):
        """导出失败不能只写进那个 150px 高的小列表——与驱动导出同一口径。"""
        res = {"ok": False, "msg": "配置档写后读回不一致（写入 90 条，读回 88 条）",
               "noop": False, "path": "D:/p.json"}
        with mock.patch.object(self.sp.QFileDialog, "getSaveFileName",
                               return_value=("D:/p.json", "")), \
                mock.patch("chudong_toolbox.modules.profiles.engine.export_profile",
                           return_value=res):
            self.panel._export_profile()
        self.assertTrue(any("读回不一致" in m for _t, m, level in self.alerts
                            if level == "warn"), self.alerts)

    def test_plan_enables_apply_and_names_high_risk(self):
        change = [{"id": f"t{i}", "name": f"项{i}", "risk": "高风险" if i == 0 else "低风险"}
                  for i in range(3)]
        plan = self._stub_plan(change, high=[change[0]])
        with mock.patch.object(self.sp.QFileDialog, "getOpenFileName",
                               return_value=("D:/p.json", "")), \
                mock.patch("chudong_toolbox.modules.profiles.engine.plan_profile",
                           return_value=plan):
            self.panel._plan_profile()
        self.assertEqual(self.panel._prof_path, "D:/p.json")
        self.assertTrue(self.panel._prof_apply_btn.isEnabled())
        text = "\n".join(self.panel._prof_view.item(i).text()
                         for i in range(self.panel._prof_view.count()))
        self.assertIn("会改动 3 项", text)
        self.assertIn("高风险且会改动：项0", text)
        self.assertIn("PLAY-01", text)

    def test_failed_plan_disables_apply(self):
        with mock.patch.object(self.sp.QFileDialog, "getOpenFileName",
                               return_value=("D:/bad.json", "")), \
                mock.patch("chudong_toolbox.modules.profiles.engine.plan_profile",
                           return_value={"ok": False, "msg": "档位不对/校验失败：schema 2",
                                         "buckets": {}}):
            self.panel._plan_profile()
        self.assertFalse(self.panel._prof_apply_btn.isEnabled())
        self.assertEqual(self.panel._prof_path, "")

    def test_apply_without_plan_is_refused_before_any_write(self):
        with mock.patch("chudong_toolbox.modules.profiles.engine.apply_profile") as ap:
            self.panel._apply_profile()
        ap.assert_not_called()
        self.assertTrue(any("先" in m for _t, m, _l in self.alerts), self.alerts)

    def test_apply_refused_when_path_set_but_plan_lost(self):
        """只记着文件路径、对照结果不在 ⇒ 仍然不许写。

        反证 U4 打在这里：实现若只看 `_prof_path`（"我选过文件了"），
        批量写系统就建立在一份**没被看过差异**的档上。
        """
        self.panel._prof_path = "D:/p.json"
        self.panel._prof_plan = None
        with mock.patch("chudong_toolbox.modules.profiles.engine.apply_profile") as ap:
            self.panel._apply_profile()
        ap.assert_not_called()
        self.assertTrue(any("对照" in m for _t, m, _l in self.alerts), self.alerts)

    def test_apply_with_nothing_to_change_does_not_write(self):
        plan = self._stub_plan([])
        self.panel._prof_path = "D:/p.json"
        self.panel._prof_plan = plan
        with mock.patch("chudong_toolbox.modules.profiles.engine.apply_profile") as ap:
            self.panel._apply_profile()
        ap.assert_not_called()
        self.assertTrue(any("无需应用" in m for _t, m, _l in self.alerts), self.alerts)

    def test_apply_cancelled_does_not_write(self):
        plan = self._stub_plan([{"id": "t1", "name": "项1", "risk": "低风险"}])
        self.panel._prof_path = "D:/p.json"
        self.panel._prof_plan = plan
        with mock.patch.object(self.sp, "confirm", return_value=False), \
                mock.patch("chudong_toolbox.modules.profiles.engine.apply_profile") as ap:
            self.panel._apply_profile()
        ap.assert_not_called()

    def test_apply_confirmed_passes_confirm_true_and_reports_counts(self):
        plan = self._stub_plan([{"id": f"t{i}", "name": f"项{i}", "risk": "低风险"}
                                for i in range(4)], high=[])
        self.panel._prof_path = "D:/p.json"
        self.panel._prof_plan = plan
        res = {"ok": False, "msg": "已应用 3 项 / 失败 1 项 / 未动 1 项；**已生效的项不会被自动撤销**",
               "noop": False, "applied": ["t0", "t1", "t2"],
               "failed": [{"id": "t3", "msg": "需要管理员"}], "skipped": [{"id": "s"}]}
        with mock.patch.object(self.sp, "confirm", return_value=True) as cf, \
                mock.patch("chudong_toolbox.modules.profiles.engine.apply_profile",
                           return_value=res) as ap:
            self.panel._apply_profile()
        ap.assert_called_once_with("D:/p.json", confirm=True)
        self.assertTrue(cf.call_args.kwargs.get("danger"), "批量写系统必须 danger 确认")
        self.assertIn("改动 4 项", cf.call_args.args[2])
        text = "\n".join(self.panel._prof_view.item(i).text()
                         for i in range(self.panel._prof_view.count()))
        self.assertIn("已应用 3 项", text)
        self.assertIn("失败 1 项", text)



class TestCapabilitySelfCheck(PanelCase):
    """环境能力自检：**必须实跑**，不能只做结构断言。

    本会话实测教训：注入渲染代码时误用了生成脚本的局部变量（nl），
    `py_compile` 通过、结构断言也通过，但**一点按钮就 NameError**。
    只有真的点一下才抓得住 —— 这类"编译通过、运行才炸"的错在 UI 里代价最大，
    因为用户看到的是"点了没反应"（或直接崩）。
    """

    def test_self_check_actually_renders(self):
        self.panel._compat_btn.click()          # PanelCase 已把 run_task 打成同步
        text = self.panel._compat_status.text()
        self.assertNotIn("尚未检测", text, "点了按钮后状态行必须被填上")
        self.assertNotIn("自检异常", text, f"自检不应抛异常：{text}")
        # 三项能力都要出现在结果里
        for label in ("管理员权限", "显卡", "驱动级设置（DRS）"):
            self.assertIn(label, text, f"自检结果缺「{label}」")

    def test_button_restored_after_run(self):
        """跑完按钮要恢复可用，否则用户只能重启界面。"""
        self.panel._compat_btn.click()
        self.assertTrue(self.panel._compat_btn.isEnabled())
        self.assertEqual(self.panel._compat_btn.text(), "环境能力自检")

if __name__ == "__main__":
    unittest.main()