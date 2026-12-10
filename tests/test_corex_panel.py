# -*- coding: utf-8 -*-
"""核心调度台（第 15 页）的接线与闸门回归 —— **写侧的第一调用者**。

这一页存在的意义就是"编译产物终于有人调了"（ISS-172 收窄、ISS-175 收口），所以这里
钉的不是"页面能不能构造"（那是 `verify_feature_smoke` / `CHUDONG_SELFTEST` 的活），
而是五件构造看不出来的事：

① **预览与实际写入必须是同一份产物**。面板自己再算一遍"这次绑几个核"就是第二份
   口径（ISS-150/156/166/168 那一族），而这里的后果具体得很：界面上写 7 个核、真下发
   另一份掩码。测法是让 `planner.compiled` 返回一个**可识别的替身对象**，再断言
   `engine.apply_compiled` 收到的就是它本人（`assertIs`，不是字段相等）。
② **四道闸门逐条要能被看见拒绝**：没编译过、没管理员、二次确认被取消、没有快照 ——
   每一条都必须"一个写调用都不发"，而不是"发了但失败"。
③ **`protected` 必须显式传**：`threads.pin_main_thread` 的 `protected` 参数没有默认值，
   漏传是 TypeError，界面按钮就会变成"点了报错"。这里断言传的是 `enforce.PROTECTED` 本人。
④ **异常要留痕**：三个宽 `except` 只把异常写成一行状态文字、日志里什么都没有的话，
   用户看不见的东西就永远无法复查（R3 的口径，本批真的被棘轮红过一次）。
⑤ **重算与预览对不上号时的分岔**（本批自查时抓出来的真缺陷，ISS-182）：应用是**第二次**
   编译，两次之间拓扑若变了、或那条来源根本重算不出来（预设带的软绑，`compiled()` 只认
   内置与临时开关），只有"硬掩码 + 预览那份编号"允许退回（下发的仍是用户确认过的那批核），
   **软绑一律拒绝** —— 把确认框里写着"软绑"的一次写成硬掩码，是本页面唯一不许犯的错。

零真实写、零真实进程枚举：四个 sched 模块在**面板命名空间里**被换成替身
（`mock.patch.object(cp, "engine", …)`），所以真引擎就算被误调也调不到。
"""
import ast
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

PANEL_PY = os.path.join(BASE, "chudong_toolbox", "modules", "corex", "panel.py")

#: 本页面板上应有的按钮全集（判据的分母要**点名**，不写"≥N"）
BUTTONS = ("竞技 FPS 低延迟向导", "3A 单机稳帧向导", "直播 / 多开隔离向导",
           "实测调度唤醒抖动",
           "预览编译", "刷新方案", "刷新进程", "应用意图", "钉住主线程",
           "恢复主线程", "恢复进程设置", "刷新快照", "清理已退出",
           "预览保留域", "施加保留域", "解除保留域")


class _FakeEngine:
    """只记录调用，不做任何系统访问。"""

    def __init__(self, tracked=(), procs=(), saved=True):
        self._tracked = list(tracked)
        self._procs = list(procs)
        self._saved = saved
        self.calls = []

    def list_processes(self, **kw):
        return self._procs

    def tracked(self):
        return self._tracked

    def saved(self, pid):
        return self._saved

    def apply(self, pid, logicals=()):
        self.calls.append(("apply", pid, tuple(logicals)))
        return {"ok": True, "msg": "已写硬掩码"}

    def apply_compiled(self, pid, compiled):
        self.calls.append(("apply_compiled", pid, compiled))
        return {"ok": True, "msg": "已按编译产物写入"}

    def restore(self, pid):
        self.calls.append(("restore", pid))
        return {"ok": True, "msg": "已恢复"}


class _FakeThreads:
    def __init__(self, tracked=()):
        self._tracked = list(tracked)
        self.calls = []

    def tracked_threads(self):
        return self._tracked

    def pin_main_thread(self, pid, logical, **kw):
        self.calls.append(("pin", pid, logical, kw))
        return {"ok": True, "msg": "已钉住主线程"}

    def restore_thread(self, pid):
        self.calls.append(("restore_thread", pid))
        return {"ok": True, "msg": "已恢复线程"}

    def prune_dead_threads(self):
        self.calls.append(("prune",))
        return {"deleted": 2, "kept": 1, "reason": ""}


class _FakePlanner:
    def __init__(self, rows=(), plan_result=None, compiled=None):
        self._rows = list(rows)
        self._plan = plan_result
        self._compiled = compiled
        self.calls = []

    def available(self):
        return self._rows

    def plan(self, name=""):
        self.calls.append(("plan", name))
        return self._plan

    def compiled(self, name="", flags_text="", max_cores=0, threads=None):
        self.calls.append(("compiled", name, flags_text))
        return self._compiled


class _Compiled:
    """`compiler.Compiled` 的替身：面板只读 logicals / soft / mask 三个字段。"""

    def __init__(self, logicals=(0, 2, 4, 6), soft=False, mask=0x55):
        self.logicals = tuple(logicals)
        self.soft = soft
        self.mask = mask


class _FakeReserve:
    """保留域替身：记调用参数，不碰进程也不碰磁盘。"""

    def __init__(self, reserved=(0, 2, 4, 6), planned=None, tracked=(),
                 prune=None):
        self._reserved = list(reserved)
        self._planned = planned if planned is not None else [
            {"pid": 4242, "name": "game.exe", "code": "planned",
             "before": [0, 1, 2, 3, 4, 5, 6, 7], "after": [0, 1, 3, 5, 7], "msg": ""},
        ]
        self._tracked = list(tracked)
        self._prune = prune if prune is not None else {"deleted": 1, "kept": 0, "reason": ""}
        self.calls: list[tuple] = []

    def preview(self, reserved, *, protected, processes=None, threads=None):
        self.calls.append(("preview", tuple(reserved), protected))
        return {"ok": True, "msg": f"保留 {list(reserved)}：将改写 {len(self._planned)} 个进程",
                "reserved": list(reserved), "planned": list(self._planned),
                "refused": [], "skipped_protected": [{"pid": 4, "name": "system"}]}

    def apply_reserved(self, reserved, *, protected, dry_run=True, **kw):
        self.calls.append(("apply", tuple(reserved), protected, dry_run))
        return {"ok": True, "msg": "保留域已施加", "touched": len(self._planned)}

    def restore_reserved(self, pid=None):
        self.calls.append(("restore",))
        return {"ok": True, "msg": "已解除", "restored": len(self._tracked)}

    def tracked_reserved(self):
        return list(self._tracked)

    def prune_dead_reserved(self):
        self.calls.append(("prune",))
        return dict(self._prune)


def _sync_run_task(target, on_ok, *args, on_err=None, **kwargs):
    """把后台执行改成同步：测的是接线与回调，不是线程。"""
    try:
        res = target(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 模拟 TaskWorker 的失败通道
        if on_err is not None:
            on_err(f"{type(exc).__name__}: {exc}")
        return None
    on_ok(res)
    return None


#: 一份"预览已就绪"的编译产物平铺字典（字段口径与 planner._flat + _describe 一致）
_PLAN_MASK = 0x55
_PLAN_LOGICALS = [0, 2, 4, 6]


def _plan(soft=False, source="内置", name="game_low_latency", flags=("drop_smt_sibling",)):
    return {"ok": True, "msg": "编出 4 个核", "source": source, "name": name,
            "flags": list(flags or ()), "logicals": list(_PLAN_LOGICALS),
            "mask": _PLAN_MASK, "mask_hex": f"0x{_PLAN_MASK:X}",
            "cpu_set_ids": [256, 258, 260, 262], "soft": soft,
            "cpuset_lookup_ok": True, "main_thread": False,
            "reasons": ["每物理核只留一个线程"]}


class PanelCase(unittest.TestCase):
    def _make(self, *, admin=True, confirm=True, plan=None, soft=False,
              source="内置", saved=True, rows=(("内置", "game_low_latency"),),
              plan_result="AUTO", compiled="AUTO", reserve_tracked=()):
        from chudong_toolbox.modules.corex import panel as cp
        from chudong_toolbox.modules.sched import msi_panel as mp
        from chudong_toolbox.modules.sched import panel as sp

        self.cp = cp
        plan_rows = [{"source": s, "name": n} for s, n in rows]
        self.engine = _FakeEngine(saved=saved)
        self.threads = _FakeThreads()
        self.reserve = _FakeReserve(tracked=reserve_tracked)
        if compiled == "AUTO":
            # 默认给一份**与预览一致**的产物（编号 / 软绑 / 掩码三项都对得上）
            compiled = _Compiled(soft=soft)
        self.compiled = compiled
        self.planner = _FakePlanner(rows=plan_rows, compiled=compiled,
                                    plan_result=(_plan(soft=soft, source=source)
                                                 if plan_result == "AUTO"
                                                 else plan_result))
        self.confirmed = []
        self.app = None
        patchers = [
            mock.patch.object(cp, "engine", self.engine),
            mock.patch.object(cp, "threads", self.threads),
            mock.patch.object(cp, "planner", self.planner),
            mock.patch.object(cp, "reserve", self.reserve),
            mock.patch.object(cp, "is_admin", lambda: admin),
            mock.patch.object(cp, "confirm",
                              side_effect=lambda parent, title, text, danger=False:
                              self.confirmed.append((title, text, danger)) or confirm),
            mock.patch.object(cp, "run_task", side_effect=_sync_run_task),
            mock.patch.object(sp, "run_task", side_effect=_sync_run_task),
            mock.patch.object(mp, "run_task", side_effect=_sync_run_task),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self.panel = cp.CorexPanel()
        self.addCleanup(self._cleanup_panel)
        if plan is not None:
            self.panel._plan = plan
        return self.panel

    def _cleanup_panel(self):
        if getattr(self, "panel", None) is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
        if getattr(self, "app", None) is not None:
            self.app.processEvents()

    # ------------------------------------------------------------ 辅助
    def _select_proc(self, pid=4242, name="game.exe"):
        self.panel._procs = [{"pid": pid, "name": name}]
        self.panel._proc.clear()
        self.panel._proc.addItem(f"{name}（PID {pid}）", pid)

    def _status(self):
        return self.panel._status.text()

    def _write_calls(self):
        return list(self.engine.calls) + list(self.threads.calls)


class TestMountAndWiring(PanelCase):
    def test_every_button_is_wired(self):
        """"点了没反应"是走查最容易漏的死路（walk_pages 同款判据，这里本地钉一份）。"""
        from PySide6.QtWidgets import QPushButton

        self._make()
        sched_p = getattr(self.panel, "_sched_panel", None)
        msi_p = getattr(self.panel, "_msi_panel", None)
        own_btns = {}
        all_btns = self.panel.findChildren(QPushButton)
        for b in all_btns:
            if (sched_p is not None and sched_p.isAncestorOf(b)) or (
                msi_p is not None and msi_p.isAncestorOf(b)
            ):
                continue
            own_btns[b.text()] = b
        self.assertEqual(sorted(own_btns), sorted(BUTTONS),
                         f"按钮集合变了：多/少 {set(own_btns) ^ set(BUTTONS)}")
        _CLICKED = "2clicked()"
        _TOGGLED = "2toggled(bool)"
        for btn in all_btns:
            self.assertGreater(
                btn.receivers(_CLICKED) + btn.receivers(_TOGGLED),
                0,
                f"死键：{btn.text()}",
            )

    def test_preview_asks_the_same_facade_as_the_cli(self):
        """预览不许自己算：它调的是 `planner.plan`，参数是当前选中的方案名。"""
        self._make()
        self.panel._target.setCurrentIndex(0)
        self.panel._on_preview()
        self.assertEqual(self.planner.calls,
                         [("plan", "game_low_latency")],
                         "预览没有走 planner.plan（或走了却没带当前方案名）")

    def test_preview_text_names_the_compiled_artifact(self):
        """预览里必须打的是产物本人：核数、掩码、软绑还是硬掩码。"""
        self._make()
        self.panel._on_preview()
        text = self.panel._preview.toPlainText()
        for frag in ("0x55", "4 个", "硬掩码", "CPU Set 标识"):
            self.assertIn(frag, text, text)
        self.assertIn("方式：", text)

    def test_preview_shows_soft_when_the_artifact_is_soft(self):
        self._make(soft=True)
        self.panel._on_preview()
        self.assertIn("软绑（CPU Set，可被系统再平衡）",
                      self.panel._preview.toPlainText())

    def test_refused_compile_is_said_as_refusal(self):
        """拒绝时不许渲染成"预览就绪"（ISS-059 那一族：把读不到说成没有）。"""
        from chudong_toolbox.core.result import Result

        self._make(plan_result=Result.failure("这条意图要 8 个核但本机只有 4 个").as_dict())
        self.panel._on_preview()
        self.assertTrue(self._status().startswith("拒绝编译："), self._status())
        self.assertNotIn("CPU Set 标识", self.panel._preview.toPlainText())


class TestWriteGates(PanelCase):
    def test_no_write_before_preview(self):
        self._make(plan={})
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self._write_calls(), [], "没编译过就写了系统")
        self.assertIn("预览编译", self._status())

    def test_no_write_without_admin(self):
        self._make(admin=False, plan=_plan())
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self._write_calls(), [])
        self.assertEqual(self.confirmed, [], "非管理员却弹了二次确认")

    def test_no_write_when_confirm_cancelled(self):
        self._make(confirm=False, plan=_plan())
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self._write_calls(), [])
        self.assertEqual(len(self.confirmed), 1)
        self.assertTrue(self.confirmed[0][2], "危险确认必须带 danger=True")

    def test_confirm_text_carries_the_artifact_not_a_restatement(self):
        """确认框里写的核数/掩码来自编译产物，而不是界面标签的复述。"""
        self._make(confirm=False, plan=_plan(soft=True))
        self._select_proc()
        self.panel._on_apply()
        text = self.confirmed[0][1]
        self.assertIn("软绑（进程 CPU Set 集合）", text)
        self.assertIn("0x55", text)
        self.assertIn("4 个", text)
        self.assertIn("game.exe（PID 4242）", text)

    def test_apply_sends_the_same_compiled_object_the_preview_used(self):
        """正向落点：`planner.compiled` 的返回值**本人**被交给引擎（不是重算、不是复制）。"""
        self._make(plan=_plan())
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual([c[0] for c in self.engine.calls], ["apply_compiled"],
                         self.engine.calls)
        self.assertIs(self.engine.calls[0][2], self.compiled,
                      "引擎收到的不是与预览对上号的那份产物本人")
        self.assertIn("已按编译产物写入", self._status())

    def test_mismatched_recompile_falls_back_only_when_hard_mask(self):
        """重算与预览编号不一致 ⇒ 硬掩码这条可以退回**文案里列出的那份编号**
        （下发的仍是用户确认过的那批核），但不许用那份对不上号的产物。"""
        self._make(plan=_plan(), compiled=_Compiled(logicals=(1, 3, 5, 7)))
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self.engine.calls, [("apply", 4242, (0, 2, 4, 6))],
                         "没有退回预览那份编号，或干脆用了重算出来的另一批核")

    def test_soft_preset_refuses_instead_of_writing_hard_mask(self):
        """预设 + 软绑：`compiled()` 只认内置与临时开关，重算不出预设 ⇒ **拒绝写入**。
        把确认框里写着"软绑"的那一次悄悄写成硬掩码，是本页面唯一不许犯的错。"""
        self._make(plan=_plan(soft=True, source="预设"), compiled=None)
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self._write_calls(), [], "拒绝不了就等于替用户改了写法")
        self.assertIn("拒绝写入", self._status())

    def test_soft_artifact_mismatch_refuses(self):
        """软绑预览、重算出来是硬掩码（`soft` 对不上）⇒ 同样必须拒绝。"""
        self._make(plan=_plan(soft=True), compiled=_Compiled(soft=False))
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self._write_calls(), [])
        self.assertIn("拒绝写入", self._status())

    def test_hard_mask_path_still_uses_engine_apply(self):
        """预设（非内置/临时）且非软绑 ⇒ 走原有 `engine.apply` 编号路径，不误升级。"""
        self._make(plan=_plan(source="预设"), plan_result=_plan(source="预设"))
        self._select_proc()
        self.panel._on_apply()
        self.assertEqual(self.engine.calls, [("apply", 4242, (0, 2, 4, 6))])

    def test_pin_passes_protected_and_the_anchor(self):
        from chudong_toolbox.modules.sched import enforce

        self._make(plan=_plan())
        self._select_proc()
        self.panel._on_pin()
        self.assertEqual(len(self.threads.calls), 1, self.threads.calls)
        name, pid, logical, kwargs = self.threads.calls[0]
        self.assertEqual((name, pid, logical), ("pin", 4242, 0),
                         "锚点应是集合里的第一个核")
        self.assertIs(kwargs.get("protected"), enforce.PROTECTED,
                      "protected 必须显式传 enforce.PROTECTED 本人（该参数没有默认值）")
        self.assertNotIn("set_ideal", kwargs,
                         "理想处理器默认关（ISS-174），页面不许替用户打开")

    def test_pin_refuses_without_a_plan(self):
        self._make(plan={})
        self._select_proc()
        self.panel._on_pin()
        self.assertEqual(self.threads.calls, [])

    def test_restore_proc_without_snapshot_writes_nothing(self):
        self._make(plan=_plan(), saved=False)
        self._select_proc()
        self.panel._on_restore_proc()
        self.assertEqual(self.engine.calls, [])
        self.assertIn("没有本工具留下的改动前快照", self._status())

    def test_restore_thread_and_prune_are_wired(self):
        self._make(plan=_plan())
        self._select_proc()
        self.panel._on_restore_thread()
        self.panel._on_prune()
        self.assertEqual(self.threads.calls[0], ("restore_thread", 4242))
        self.assertEqual(self.threads.calls[1], ("prune",))
        self.assertIn("清掉 3 条", self._status())
        self.assertIn("线程 2 条", self._status())
        self.assertIn("保留域 1 条", self._status())


class TestReadFailures(PanelCase):
    def _boom(self):
        def raiser():
            raise OSError("拓扑读不到")
        return raiser

    def test_available_failure_is_logged(self):
        self._make(rows=())
        with mock.patch.object(self.planner, "available", side_effect=OSError("拓扑读不到")), \
                mock.patch.object(self.cp.logger, "warning") as warn:
            self.panel._reload_targets()
        self.assertTrue(warn.called, "读方案失败只写了状态文字，日志里没有")

    def test_process_snapshot_failure_is_logged(self):
        self._make()
        with mock.patch.object(self.engine, "tracked", side_effect=OSError("盘读不到")), \
                mock.patch.object(self.cp.logger, "warning") as warn:
            self.panel._refresh_snapshots()
        self.assertTrue(warn.called)
        self.assertIn("进程快照读不到", self.panel._snap.toPlainText())

    def test_thread_snapshot_failure_is_logged(self):
        self._make()
        with mock.patch.object(self.threads, "tracked_threads",
                               side_effect=OSError("盘读不到")), \
                mock.patch.object(self.cp.logger, "warning") as warn:
            self.panel._refresh_snapshots()
        self.assertTrue(warn.called)
        self.assertIn("线程快照读不到", self.panel._snap.toPlainText())


class TestReservedDomain(PanelCase):
    """保留域（S5 路线②）的接线：全机动作，必须先预览、必须管理员、必须走同一份计划。"""

    def _previewed(self, **kw):
        panel = self._make(**kw)
        panel._plan = _plan()
        panel._on_reserve_preview()
        return panel

    def test_没编译过时预览与施加都不动(self):
        panel = self._make(plan={})
        panel._on_reserve_preview()
        panel._on_reserve_apply()
        self.assertEqual(self.reserve.calls, [], "没编译过就动了保留域")
        self.assertIn("预览编译", self._status())

    def test_预览传的是PROTECTED本人和编译产物那批核(self):
        from chudong_toolbox.modules.sched import enforce

        panel = self._make(plan=_plan())
        panel._on_reserve_preview()
        self.assertEqual(self.reserve.calls,
                         [("preview", (0, 2, 4, 6), enforce.PROTECTED)],
                         self.reserve.calls)

    def test_施加必须先预览(self):
        panel = self._make(plan=_plan())
        panel._on_reserve_apply()
        self.assertEqual(self.reserve.calls, [], "没预览过就写")
        self.assertIn("预览保留域", self._status())

    def test_计划与当前产物不是同一批核时拒写(self):
        """ISS-182 的同源要求搬到保留域：先预览、换了方案之后，旧计划必须作废。"""
        panel = self._previewed()
        self.reserve.calls.clear()
        panel._plan = _plan()
        panel._reserve_plan = {"ok": True, "reserved": [1, 3, 5], "planned": [
            {"pid": 1, "name": "x", "before": [0, 1], "after": [0]}]}
        panel._on_reserve_apply()
        self.assertEqual([c[0] for c in self.reserve.calls], [],
                         "确认框会按旧计划说话，写的却是另一批核")
        self.assertIn("同一批核", self._status())

    def test_非管理员一个进程都不写(self):
        panel = self._make(plan=_plan())
        panel._plan = _plan()
        panel._on_reserve_preview()
        # 换成非管理员身份再点（替身里 is_admin 是建面板时定的，这里直接重开一个）
        panel2 = self._make(admin=False, plan=_plan())
        panel2._plan = _plan()
        panel2._reserve_plan = dict(panel._reserve_plan)
        panel2._on_reserve_apply()
        self.assertNotIn("apply", [c[0] for c in self.reserve.calls])
        self.assertEqual(self.confirmed, [], "非管理员却弹了二次确认")

    def test_确认后才写且dry_run必须是False(self):
        from chudong_toolbox.modules.sched import enforce

        panel = self._previewed()
        self.reserve.calls.clear()
        panel._on_reserve_apply()
        self.assertEqual(self.reserve.calls,
                         [("apply", (0, 2, 4, 6), enforce.PROTECTED, False)],
                         self.reserve.calls)
        self.assertTrue(self.confirmed[-1][2], "危险确认必须带 danger=True")

    def test_确认文案打的是那份计划而非界面的复述(self):
        self._previewed(confirm=False)
        panel = self.panel
        panel._plan = _plan()
        panel._on_reserve_apply()
        text = self.confirmed[-1][1]
        self.assertIn("[0, 2, 4, 6]", text)      # 保留哪几个核
        self.assertIn("1 个进程", text)            # 会改写多少个
        self.assertIn("PROTECTED 硬闸挡掉 1 个", text)
        self.assertIn("继承不到", text)            # 最容易被误解的那件事必须写在确认框里
        self.assertIn("逆序回滚", text)

    def test_计划里没有可改写的进程就不施加(self):
        panel = self._previewed()
        panel._reserve_plan["planned"] = []
        self.reserve.calls.clear()
        panel._on_reserve_apply()
        self.assertEqual(self.reserve.calls, [])
        self.assertIn("不施加", self._status())

    def test_解除也要管理员与确认(self):
        panel = self._make(plan=_plan(),
                           reserve_tracked=[{"pid": 4242, "name": "game.exe",
                                             "phase": "written", "reserved": [6, 7]}])
        panel._on_reserve_release()
        self.assertIn("restore", [c[0] for c in self.reserve.calls])

    def test_没有记录时说无需而不是报错(self):
        panel = self._make(plan=_plan())
        panel._on_reserve_release()
        self.assertNotIn("restore", [c[0] for c in self.reserve.calls])
        self.assertIn("无需解除", self._status())

    def test_快照清单里看得见保留域(self):
        panel = self._make(plan=_plan(),
                           reserve_tracked=[{"pid": 4242, "name": "game.exe",
                                             "phase": "written", "reserved": [6, 7]}])
        panel._refresh_snapshots()
        text = panel._snap.toPlainText()
        self.assertIn("保留域 pid=4242", text)
        self.assertIn("摘掉=[6, 7]", text)

    def test_清理已退出一次清两个存储(self):
        panel = self._make(plan=_plan())
        self.threads.calls.clear()
        self.reserve.calls.clear()
        panel._on_prune()
        self.assertEqual([c[0] for c in self.threads.calls], ["prune"])
        self.assertEqual([c[0] for c in self.reserve.calls], ["prune"])
        self.assertIn("线程 2 条", self._status())     # 替身线程存储报 2
        self.assertIn("保留域 1 条", self._status())

    def test_保留域计划要显示在预览框里(self):
        panel = self._previewed()
        text = panel._preview.toPlainText()
        self.assertIn("保留域计划", text)
        self.assertIn("会改写 1 个进程", text)


class TestPanelStaysThin(unittest.TestCase):
    """页面只做接线：算与写都不许在这一层出现（第二份口径 / 第二条写路径）。"""

    _BAD_ATTRS = {"compile_intent", "SetProcessAffinityMask", "SetProcessDefaultCpuSets",
                  "SetThreadSelectedCpuSets", "OpenProcess", "WriteProcessMemory"}

    def _tree(self):
        with open(PANEL_PY, "r", encoding="utf-8") as fh:
            return ast.parse(fh.read(), filename=PANEL_PY)

    #: 页面这一层不许出现的模块名（算与写都归 engine / threads / planner）
    _BAD_MODULES = {"ctypes", "compiler"}

    def _bad(self, tree):
        hits = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in self._BAD_ATTRS:
                hits.add(node.attr)
            if isinstance(node, ast.Name) and node.id in self._BAD_MODULES:
                hits.add(node.id)
            if isinstance(node, ast.Import):
                hits |= {a.name.split(".")[0] for a in node.names
                         if a.name.split(".")[0] in self._BAD_MODULES}
            elif isinstance(node, ast.ImportFrom):
                head = (node.module or "").split(".")[-1]
                if head in self._BAD_MODULES:
                    hits.add(head)
                hits |= {a.name for a in node.names if a.name in self._BAD_MODULES}
        return hits

    def test_panel_does_not_compute_or_write_directly(self):
        self.assertEqual(self._bad(self._tree()), set(),
                         "核心调度台里出现了直接计算/直接写系统的调用")

    def test_criterion_has_teeth(self):
        """反向对照：把坏写法塞进同一段源码，判据必须看见。"""
        bad = ast.parse("import ctypes\nfrom x import compiler\n"
                        "compiler.compile_intent(1)\nctypes.windll\n")
        self.assertEqual(self._bad(bad), {"ctypes", "compiler", "compile_intent"})

    def _pin_call(self, tree):
        """找把 `threads.pin_main_thread` 交给 `run_task` 的那个调用点。

        函数是**作为参数**传出去的（后台执行），不是 `threads.pin_main_thread(...)`
        直接调用 —— 按"Call 的 func 是这个属性"去扫会一个都找不到（第一版就是这样，
        它红在"找不到调用"上而不是悄悄绿过去，这点记在这里）。
        """
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for arg in node.args:
                    if (isinstance(arg, ast.Attribute)
                            and arg.attr == "pin_main_thread"):
                        return node
        return None

    def test_pin_call_passes_protected_in_source(self):
        """`protected` 没有默认值 ⇒ 漏传在真引擎上是 TypeError，但**打桩测试不会**。
        所以这一条必须在源码上看：那个调用点必须带 `protected=` 这个实参。"""
        call = self._pin_call(self._tree())
        self.assertIsNotNone(call, "面板里找不到 threads.pin_main_thread 的调用点")
        self.assertIn("protected", [kw.arg for kw in call.keywords],
                      "钉主线程没传 protected —— 打桩测试照样绿，真按按钮才炸")

    def test_pin_call_criterion_has_teeth(self):
        """同一条判据的反向对照：调用点找得到，而少了这个实参必须被看见。"""
        bare = ast.parse("run_task(threads.pin_main_thread, cb, pid, anchor)\n")
        call = self._pin_call(bare)
        self.assertIsNotNone(call)
        self.assertNotIn("protected", [kw.arg for kw in call.keywords])


class TestSameArtifact(unittest.TestCase):
    """`_same_artifact` 是"确认文案 == 实际下发"这条线的最后一道比对，逐项钉死。"""

    def setUp(self):
        from chudong_toolbox.modules.corex.panel import _same_artifact

        self.same = _same_artifact

    def test_all_three_fields_must_match(self):
        plan = _plan()
        self.assertTrue(self.same(_Compiled(), plan))
        # 编号不同
        self.assertFalse(self.same(_Compiled(logicals=(1, 3, 5, 7)), plan))
        # 软绑与否不同（编号与掩码都对得上也不行：它决定执行器走哪条写路径）
        self.assertFalse(self.same(_Compiled(soft=True), plan))
        # **只差掩码**也要判不一致（硬掩码那条真正下发的就是这个值）
        self.assertFalse(self.same(_Compiled(mask=0xAA), plan))

    def test_missing_fields_count_as_mismatch(self):
        plan = _plan()
        for bogus in (object(), _Compiled(mask=None), None):
            self.assertFalse(self.same(bogus, plan), f"{bogus!r} 不该被当成同一份产物")

    def test_empty_selection_is_never_a_match(self):
        """"一个核都不绑"永远不算与预览一致 —— 它不是一次应用。"""
        self.assertFalse(self.same(_Compiled(logicals=(), mask=0), _plan()))
        self.assertFalse(self.same(_Compiled(logicals=(), mask=0),
                                   {**_plan(), "logicals": [], "mask": 0}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
