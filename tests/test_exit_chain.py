# -*- coding: utf-8 -*-
"""退出链路的真测：托盘菜单 → MainWindow 的一次性旗 → 统一回切入口，以及 closeEvent 三条分支。

为什么要新加这一份（v1.2.74）：`docs/DELIVERY_v1.2.73.md` §6 自己写着「**GUI 真的走
closeEvent 时 `restore_runtime_state()` 被调到的那一段**，目前只有静态断言 + 单元级打桩」。
静态断言只能证明**字**在，证明不了**线**通 —— 而这次新加的托盘项把全部差别压在
「一个布尔有没有递下去」这一根线上：`test_highrisk` 的 AST 断言能防住写死，
防不住 aboutToQuit 整段其实没被触发。所以本文件的正路径跑**真事件循环**。

三条判据形状：
① 托盘两条退出项只差一个布尔，必须分别断言**载荷**（`restore_sched` 收到的值）；
   只看「都调用了 quit_from_tray」等于没测；
② `restore=None` 听配置、`restore=True` 绕过配置：两条要用同一份配置（关）跑，
   否则「托盘绕过配置」这个卖点根本没被测到；
③ 「关窗口 = 藏进托盘」与「确认框选了否」这两条**必须不触发**回切 —— 只断言正路径是
   空心的：任何让 closeEvent 无条件退出的改动都能让正路径变绿。

**harness 形状必须写清楚（本文件现场量出来的，不是抄的）**：
`QWidget::close()` 或 `sendEvent(QCloseEvent)` 只要被 `ignore()`，**本进程的 Qt 事件循环
就不再投递定时器**（`QT_QPA_PLATFORM=offscreen` 与 `windows` 两个平台都复现：120 ms 的
周期定时器在忽略发生后彻底停摆，连 `QTimer.singleShot(1500, app.quit)` 都不回来；把那个
窗口 hide + 析构 + gc 之后循环立刻恢复）。⇒ 结论：
 - **正分支**（事件被 accept）用真 `close()` + 真 `exec()`，链路端到端；
 - **负分支**（事件被 ignore）只能同步断 `sendEvent` 的结果，**绝不能**再进 `exec()`，
   否则测的是这个 Qt 怪癖而不是产品行为。tearDown 负责 hide + 析构 + gc，把循环还给下一个用例。

不碰真系统：统一回切入口整体打桩（其内部行为由 `test_sched_enforce` 与 LIVE 脚本覆盖）；
页面级 `cleanup_on_exit` 目前没有实现者，仍把 `_page_widgets` 清空，免得将来某页挂上
真实系统还原时被这里顺带跑一遍。跑循环的用例都带兜底 quit，且**正向**断言兜底没被触发
（触发即链路没通）、**反向**（若将来加）断言兜底被触发。
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

_EXIT_BAIL_MS = 3000


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class TrayMenuWiring(unittest.TestCase):
    """托盘菜单的形状，与两条退出项各自递出的载荷（不需要 MainWindow）。"""

    @classmethod
    def setUpClass(cls):
        _app()
        from chudong_toolbox.tray.tray_manager import TrayManager

        cls.TrayManager = TrayManager

    def setUp(self):
        from PySide6.QtWidgets import QWidget

        class Recorder(QWidget):
            def __init__(self):
                super().__init__()
                self.calls = []

            def quit_from_tray(self, restore_sched=False):
                self.calls.append(restore_sched)

        self.host = Recorder()
        self.tray = self.TrayManager(self.host)

    def actions(self):
        menu = self.tray.contextMenu()
        return {a.text(): a for a in menu.actions() if a.text()}

    def test_menu_has_all_three_items(self):
        got = set(self.actions())
        self.assertTrue({"打开主界面", "快速切换场景", "退出程序", "退出并恢复调度状态"}.issubset(got))
        sub = self.actions()["快速切换场景"].menu()
        self.assertIsNotNone(sub)
        sub_texts = {a.text() for a in sub.actions() if a.text()}
        self.assertIn("极致竞技档", sub_texts)
        self.assertIn("一键还原上个场景", sub_texts)

    def test_plain_quit_sends_no_flag(self):
        self.actions()["退出程序"].trigger()
        self.assertEqual(self.host.calls, [False],
                         "「退出程序」必须递 False（听配置）；写成 True 它就变成了「退出并恢复」")

    def test_restore_quit_sends_true(self):
        self.actions()["退出并恢复调度状态"].trigger()
        self.assertEqual(self.host.calls, [True])

    def test_two_exit_items_are_wired_to_different_slots(self):
        # 反空心：两条菜单项若被接成同一个槽，上面两条会同时绿。
        from chudong_toolbox.tray import tray_manager as tm

        self.assertNotEqual(tm.TrayManager._quit, tm.TrayManager._quit_restore)
        self.assertNotEqual(self.actions()["退出程序"],
                            self.actions()["退出并恢复调度状态"])

    def test_default_quit_stays_above_the_side_effecting_one(self):
        texts = [a.text() for a in self.tray.contextMenu().actions() if a.text()]
        self.assertLess(texts.index("退出程序"), texts.index("退出并恢复调度状态"),
                        "带副作用的那条放最下：误点的方向应该是安全的那一侧")


class LifecycleTriState(unittest.TestCase):
    """`restore_sched_rules(restore=…)` 的三态，含「True 绕过配置」这条卖点。"""

    @classmethod
    def setUpClass(cls):
        _app()

    def setUp(self):
        from chudong_toolbox.core.framework import lifecycle
        from chudong_toolbox.modules.sched import enforce

        self.lifecycle = lifecycle
        self.calls = []
        for name, tag in (("report_live", "report"), ("restore_live", "restore")):
            p = mock.patch.object(enforce, name,
                                  side_effect=lambda _t=tag: self.calls.append(_t) or _t)
            p.start()
            self.addCleanup(p.stop)

    def call(self, cfg_value, restore):
        from chudong_toolbox.core import config as cfg

        # 惰性导入读的是模块属性，所以 patch config.get 本身，而不是 lifecycle 里的局部名。
        with mock.patch.object(cfg, "get", return_value=cfg_value):
            return self.lifecycle.restore_sched_rules(restore)

    def test_none_follows_config_when_off(self):
        self.assertEqual(self.call(False, None), "report")
        self.assertEqual(self.calls, ["report"])

    def test_none_follows_config_when_on(self):
        self.assertEqual(self.call(True, None), "restore")
        self.assertEqual(self.calls, ["restore"])

    def test_true_bypasses_config(self):
        self.assertEqual(self.call(False, True), "restore")
        self.assertEqual(self.calls, ["restore"])

    def test_false_bypasses_config_the_other_way(self):
        self.assertEqual(self.call(True, False), "report")
        self.assertEqual(self.calls, ["report"])

    def test_never_both(self):
        for cfg_value in (True, False):
            for arg in (None, True, False):
                self.calls.clear()
                self.call(cfg_value, arg)
                self.assertEqual(len(self.calls), 1,
                                 "配置 %s / restore=%s 走到了两条都执行" % (cfg_value, arg))

    def test_entry_passes_the_flag_through(self):
        from chudong_toolbox.core import config as cfg

        with mock.patch.object(cfg, "get", return_value=False), \
                mock.patch.object(self.lifecycle, "restore_hypomux_proxy", return_value=""), \
                mock.patch.object(self.lifecycle, "restore_game_sessions", return_value=""):
            out = self.lifecycle.restore_runtime_state(restore_sched=True)
        self.assertEqual(self.calls, ["restore"])
        self.assertEqual(out, ["restore"], "返回行必须是引擎给的那行，不是拼出来的")


class RealExitChain(unittest.TestCase):
    """真 MainWindow：正分支走真事件循环，负分支同步断 sendEvent（原因见模块 docstring）。"""

    @classmethod
    def setUpClass(cls):
        from chudong_toolbox.core.theme import apply

        cls.app = _app()
        apply(cls.app)

    def setUp(self):
        from chudong_toolbox.core.app import MainWindow
        from chudong_toolbox.core.framework import lifecycle

        self.window = MainWindow()
        self.window.show()
        for _ in range(3):
            self.app.processEvents()
        # 页面级 cleanup 现在没有实现者；清空以免将来某页挂上真实系统还原时被这里顺带跑。
        # 本用例测的是 app→lifecycle 这根线，不是各页自己。
        self.window._page_widgets = []
        # 幂等守卫的口径是「一次退出的多条路径」，不是「一个进程一辈子只清一次」；
        # 同一进程跑多个退出场景时必须能复位，否则第二个用例只是在看第一个的余温。
        self.window._exit_cleaned = False
        self.seen = []
        self.bailed = []

        def _record(restore_sched=None):
            self.seen.append(restore_sched)
            return []

        p = mock.patch.object(lifecycle, "restore_runtime_state", side_effect=_record)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        # _exit_cleaned 复位成 True：上一扇窗的 aboutToQuit 连接若还挂在总线上，
        # 这个值能挡住它在补丁已撤、桩已停之后再真去动注册表。
        self.window._exit_cleaned = True
        self.window.hide()
        # ⚠ 下一行那句"必须先死掉"是**说错了的**（2026-10-18 实测，见 ISS-192）：
        # Qt 把无父对象的顶层窗口交给 QApplication 持有，`del` + `gc.collect()`
        # 不会让它从 `topLevelWidgets()` 里消失（同进程建几个就存几个，本类 8 个
        # 用例 ⇒ 8 扇窗并存），`deleteLater()` 也要真的处理 DeferredDelete 才生效。
        # 真正起作用的是上面的 `hide()`；"析构"这一步从未发生。
        del self.window
        gc.collect()

    def run_loop(self, kick, bail_ms=_EXIT_BAIL_MS):
        from PySide6.QtCore import QTimer

        bail = QTimer(self.window)
        bail.setSingleShot(True)
        bail.timeout.connect(self._on_bail)
        bail.start(bail_ms)
        starter = QTimer(self.window)
        starter.setSingleShot(True)
        starter.timeout.connect(kick)
        starter.start(0)
        try:
            self.app.exec()
        finally:
            bail.stop()
            starter.stop()

    def _on_bail(self):
        self.bailed.append(1)
        self.app.quit()

    def send_close(self):
        """真投递一次 QCloseEvent，返回**产品代码**对它的处置。只用于负分支。"""
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QCloseEvent

        ev = QCloseEvent()
        QCoreApplication.sendEvent(self.window, ev)
        return ev.isAccepted()

    def cfg(self, minimize=True, has_tray=False, confirm_on_exit=False):
        values = {"minimize_to_tray": minimize, "confirm_on_exit": confirm_on_exit}
        return mock.patch("chudong_toolbox.core.app.get_config", return_value=values)

    # --- 正分支：真 close() + 真 exec()，端到端 ---

    def test_x_without_tray_reaches_unified_restore(self):
        """× → closeEvent 接收 → 最后一个窗口关闭 → aboutToQuit → 统一回切入口。"""
        self.window._has_tray = False
        with self.cfg(minimize=True, has_tray=False):
            self.run_loop(self.window.close)
        self.assertEqual(self.bailed, [],
                         "循环是靠兜底结束的 ⇒ 关闭窗口并没有退出程序，正链路根本没通")
        self.assertEqual(self.seen, [None],
                         "常规退出必须传 None（听配置）；在这里钉死它，不许顺手写成 True")

    def test_x_with_tray_but_minimize_off_reaches_unified_restore(self):
        """第三条分支：有托盘但关了「最小化到托盘」，× 仍然是退出。"""
        self.window._has_tray = True
        with self.cfg(minimize=False, has_tray=True):
            self.run_loop(self.window.close)
        self.assertEqual(self.bailed, [])
        self.assertEqual(self.seen, [None])

    def test_confirm_accepted_exits_and_restores(self):
        self.window._has_tray = False
        with self.cfg(minimize=True, has_tray=False, confirm_on_exit=True), \
                mock.patch("chudong_toolbox.core.app.confirm", return_value=True) as cf:
            self.run_loop(self.window.close)
        cf.assert_called_once()
        self.assertEqual(self.bailed, [])
        self.assertEqual(self.seen, [None])

    def test_tray_quit_plain_sends_none(self):
        self.run_loop(lambda: self.window.quit_from_tray())
        self.assertEqual(self.bailed, [])
        self.assertEqual(self.seen, [None])

    def test_tray_quit_restore_sends_true_end_to_end(self):
        """托盘那条菜单项的真效果：配置关着（默认）也要走到恢复分支。"""
        from chudong_toolbox.core import config as cfg

        with mock.patch.object(cfg, "get", return_value=False):
            self.run_loop(lambda: self.window.quit_from_tray(restore_sched=True))
        self.assertEqual(self.bailed, [])
        self.assertEqual(self.seen, [True])

    def test_exit_hook_runs_exactly_once_per_exit(self):
        """幂等：两条路径（close 与托盘 quit）同时发生也只回切一次。"""
        self.window._has_tray = False
        with self.cfg(minimize=True, has_tray=False):
            self.run_loop(lambda: (self.window.close(),
                                   self.window.quit_from_tray()))
        self.assertEqual(self.seen, [None], "退出清理被执行了 %d 次" % len(self.seen))

    # --- 负分支：同步断言，绝不进 exec()（见模块 docstring 的 harness 说明）---

    def test_x_with_tray_hides_and_does_not_restore(self):
        self.window._has_tray = True
        with self.cfg(minimize=True, has_tray=True):
            accepted = self.send_close()
        self.assertFalse(accepted, "「关窗口=藏进托盘」这条分支必须 ignore 关闭事件")
        self.assertTrue(self.window.isHidden())
        self.assertEqual(self.seen, [],
                         "藏进托盘不是退出：这里若调了统一回切，就会在游戏还开着时抽走亲和性")

    def test_confirm_declined_neither_exits_nor_restores(self):
        self.window._has_tray = False
        with self.cfg(minimize=True, has_tray=False, confirm_on_exit=True), \
                mock.patch("chudong_toolbox.core.app.confirm", return_value=False) as cf:
            accepted = self.send_close()
        cf.assert_called_once()
        self.assertFalse(accepted)
        self.assertFalse(self.window.isHidden())
        self.assertEqual(self.seen, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
