# -*- coding: utf-8 -*-
"""开机自启必须是**纯用户手势**的门禁（2026-10-06 用户拍板：「不要在我的电脑上开机自启，功能可以添加」）。

这台机器的现状是**实测**而非推断：HKCU `...\\CurrentVersion\\Run` 零条目、
用户「启动」文件夹只有 `desktop.ini` ⇒ 本工具当前不自启，也不需要去撤销什么。
于是这条决定的可执行形式不是"删掉功能"，而是：

① 默认必须是关的 —— 量的是执行面 `is_startup_launch_enabled()`：Run 键下没有本工具的值名就判未启用（v1.2.99 起配置里不再存第二份 `startup_launch`，那枚键从写入那天起就没有任何读取点）；
② 全仓**只有一个地方**能写那个键，而且它在设置页的「保存」槽里；
③ 那个复选框不许接 `toggled` —— 否则"打开设置页并回填"这种**加载副作用**
   就能把自启写上注册表，用户一次鼠标都没点（这是本文件最想要防的形状）；
④ 离屏真建设置面板、真调 `_load_values()`，断言写入函数**一次都没被调用**；
⑤ 旁路工具 `tools/apply_drs_now.py` 的启动文件夹安装只许挂在
   `--install-autostart` 旗标下（不点旗标就装不上）。

④ 是行为判据，②③⑤ 是结构判据：结构判据便宜且能在 CI 里守住"谁接了线"，
行为判据守住"实际跑起来会不会写"。两条都要 —— 只有结构判据时，
一次重构把写操作挪进别的函数就漏了；只有行为判据时，没人知道漏了多少处。
"""
import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WRITER = "set_startup_launch"


def _tree(rel: str) -> ast.Module:
    return ast.parse((REPO / rel).read_text(encoding="utf-8"))


def _callers(rel: str, name: str):
    """该文件里所有调用了 ``name`` 的 (宿主函数名, Call 节点)。"""
    tree = _tree(rel)
    out = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        for c in ast.walk(fn):
            if isinstance(c, ast.Call):
                f = c.func
                if (isinstance(f, ast.Name) and f.id == name) or (
                        isinstance(f, ast.Attribute) and f.attr == name):
                    out.append((fn.name, c))
    return out


def _product_files():
    """产品代码 = core/ modules/ tray/（不含 tools/ 与 tests/）。"""
    for base in ("core", "modules", "tray"):
        for p in sorted((REPO / base).rglob("*.py")):
            if "__pycache__" not in str(p):
                yield p.relative_to(REPO).as_posix()


class DefaultCase(unittest.TestCase):
    def test_注册表没有条目时默认就是不自启(self):
        """① 默认必须是关的 —— 但"默认"的真值是**注册表里有没有那个值名**。

        原来这条断言的是 `config._default_config()["startup_launch"] is False`，
        而那枚键**从来没有读取点**（2026-10-16 死代码清点量到的）：配置里存一份、
        注册表存一份，界面读的是注册表 ⇒ 配置那份是第二来源，只会误导手改配置的人。
        现在改成直接量执行面：`QueryValueEx` 抛 FileNotFoundError ⇒ 未启用。
        """
        import winreg

        from chudong_toolbox.core import config

        with mock.patch.object(winreg, "OpenKey") as ok, \
                mock.patch.object(winreg, "QueryValueEx",
                                  side_effect=FileNotFoundError):
            ok.__enter__ = mock.Mock(return_value=object())
            self.assertIs(config.is_startup_launch_enabled(), False,
                          "Run 键下没有本工具的值名时必须判为未启用")

    def test_配置里不再存第二份自启状态(self):
        """反向锁：`startup_launch` 不许回到默认表里，且必须留在剪除清单中。

        只断言"没有这个键"不够 —— 老用户 config.json 里那枚僵尸键要靠
        `_REMOVED_KEYS` 的剪除机制才会真被清掉（ISS-050 第一版就停在"只删默认值"）。
        """
        from chudong_toolbox.core import config

        default = config._default_config()
        self.assertNotIn("startup_launch", default,
                         "配置里又存了一份自启状态：注册表才是唯一真相源")
        self.assertIn("startup_launch", config._REMOVED_KEYS,
                      "删了默认值却没进剪除清单 ⇒ 老用户文件里的僵尸键会躺一辈子")
        src = (REPO / "core" / "config.py").read_text(encoding="utf-8")
        self.assertNotIn('set_config("startup_launch"', src,
                         "写入点又回来了：那会重新制造第二来源")

    def test_writer_exists_and_is_honest_about_failure(self):
        """写失败必须报 ok=False（吞异常返回 ok=True 就是 ISS-058 那一族）。"""
        rel = "core/config.py"
        fn = next(n for n in ast.walk(_tree(rel))
                  if isinstance(n, ast.FunctionDef) and n.name == WRITER)
        src = ast.unparse(fn)
        consts = {c.value for c in ast.walk(fn)
                  if isinstance(c, ast.Constant) and isinstance(c.value, str)}
        self.assertIn("SetValueEx", src, f"{WRITER} 必须真的是写 Run 键的地方")
        self.assertIn(RUN_KEY, consts,
                      f"写的必须恰是 HKCU 的 CurrentVersion\\Run，实际常量集 {sorted(consts)}")
        self.assertIn("HKEY_CURRENT_USER", src,
                      "自启只许写当前用户，不许写 HKLM（那要管理员且影响全体用户）")
        # 结构判据而不是子串判据：ast.unparse 把字典键渲染成**单引号**，
        # 拿 '"ok": False' 去搜会永远搜不到（本仓已登记过同类：子串猜语义）。
        failed = [h for h in ast.walk(fn) if isinstance(h, ast.ExceptHandler)]
        self.assertTrue(failed, "整个函数没有 except ⇒ 异常会直接掀翻调用方")
        honest = any(
            ("return" in ast.unparse(h) and "'ok': False" in ast.unparse(h))
            for h in failed
        )
        self.assertTrue(honest,
                        "异常路径必须返回 ok=False（装作写好了就是 ISS-058 那一族）")


class SingleGateCase(unittest.TestCase):
    def test_only_one_call_site_and_it_is_the_save_handler(self):
        """全产品代码里只许有一个调用点，而且它在 `_save_general` 里（点了「保存」才走）。"""
        hits = []
        for rel in _product_files():
            for host, _node in _callers(rel, WRITER):
                hits.append((rel, host))
        self.assertEqual(len(hits), 1, f"调用点应恰好 1 个，实际 {hits}")
        rel, host = hits[0]
        self.assertEqual(rel, "modules/settings/panel.py",
                         f"唯一调用点应在设置页，实际在 {rel}")
        self.assertEqual(host, "_save_general",
                         f"唯一调用点应在「保存」槽里，实际在 {host}")

    def test_startup_checkbox_is_not_wired_to_toggled(self):
        """回填/勾选都不许立即写注册表：`_startup_chk` 不能接 toggled / stateChanged。

        反面形状很实际 —— 一旦接上，`_load_values()` 里那句 `setChecked()`
        就是"打开设置页 = 写 HKCU Run"，用户一次鼠标都没点。
        """
        src = (REPO / "modules/settings/panel.py").read_text(encoding="utf-8")
        bad = [line.strip() for line in src.splitlines()
               if "_startup_chk" in line
               and any(sig in line for sig in ("toggled.connect", "stateChanged.connect",
                                               "clicked.connect"))]
        self.assertEqual(bad, [], f"_startup_chk 被接到了即时信号上：{bad}")

    def test_no_other_code_writes_our_own_run_entry(self):
        """产品代码里把 **本工具自己** 写进 Run 的函数只许有 `set_startup_launch`。

        `modules/tweaks/startup.py` 也碰 Run 键，但它管的是**别人的**启动项
        （禁用/启用第三方项），不写本工具的 exe ⇒ 用 value 名 `_APP_NAME` 区分。
        """
        writers = []
        for rel in _product_files():
            text = (REPO / rel).read_text(encoding="utf-8")
            if RUN_KEY not in text and "CurrentVersion" not in text:
                continue
            for fn in ast.walk(_tree(rel)):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                body = ast.unparse(fn)
                if "SetValueEx" in body and ("_APP_NAME" in body or "__app_name__" in body):
                    writers.append(f"{rel}::{fn.name}")
        self.assertEqual(writers, [f"core/config.py::{WRITER}"],
                         f"出现了第二个把本工具写进 Run 的函数：{writers}")


class NoLoadSideEffectCase(unittest.TestCase):
    """行为判据：真建设置面板、真跑回填，断言写入函数一次都没被调用。

    ⚠ **必须先有 QApplication**：没有它就构造 QWidget 是硬崩
    （进程直接消失、RC=127、后面的测试连报错都来不及打）—— 这条本仓
    `tests/test_sched_panel_tracked.py` 的注释里已经写过，我还是踩了一次。

    ⚠ **必须把 `alert` 一起打桩**：否则一旦有人把 `_startup_chk` 接到 `_save_general`
    上（正是本门禁要防的形状），`_save_general` 末尾那句"设置已保存"就是**模态对话框**，
    离屏下没有事件循环能关它 ⇒ 测试进程挂死。反证批次第一次跑就是这么停住的，
    症状是"超时"而不是"红"——挂死的判据与没写判据一样，都会让人误读。
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _build(self):
        """把两个"会让测试挂死或跑飞"的外部依赖接掉：模态弹窗与配置落盘。

        写入函数不在这里打桩 —— 每个用例自己要拿 `mock.patch.object` 计它被调用几次，
        两层同属性打桩虽然也能工作，但读起来像"谁在桩谁"没交代。
        """
        from chudong_toolbox.modules.settings import panel as pn

        for m in (
                mock.patch.object(pn, "is_startup_launch_enabled", return_value=False),
                mock.patch.object(pn, "alert"),
                mock.patch.object(pn, "set_config",
                                  return_value={"ok": True, "msg": "", "noop": False}),
        ):
            m.start()
        self.addCleanup(mock.patch.stopall)
        return pn

    def test_opening_the_settings_page_does_not_write_the_key(self):
        pn = self._build()
        with mock.patch.object(pn, WRITER) as writer:
            p = pn.SettingsPanel()
            self.addCleanup(p.deleteLater)
            p._load_values()
            p.show()           # 触发一遍真实布局/事件，别只调函数
            p.close()
        self.assertEqual(writer.call_count, 0,
                         "打开设置页就写了 HKCU Run —— 那是加载副作用，不是用户操作")

    def test_checking_the_box_alone_still_writes_nothing(self):
        """勾上但不点「保存」也不许写 —— 与下一条合起来才叫"纯手势"。"""
        pn = self._build()
        with mock.patch.object(pn, WRITER) as writer:
            p = pn.SettingsPanel()
            self.addCleanup(p.deleteLater)
            p._startup_chk.setChecked(True)
        self.assertEqual(writer.call_count, 0)

    def test_saving_does_call_the_writer_once_positive_control(self):
        """**阳性对照**：真点「保存常规设置」那个按钮，必须走到写入函数一次。

        没有这条，上面所有 ``call_count == 0`` 都可能绿在"根本没人会写"上 ——
        那是把"没测"当成"防住了"（记忆第 22 条：拒做型的闸要看见它拒过）。

        判据必须打在**按钮**上而不是 `_save_general()` 上：反证 A7 把
        `save_general.clicked.connect(self._save_general)` 断掉时，直接调私有方法的
        用例照样绿 —— 那说明我原来测的是方法存在，不是"用户手势能触发它"这件事。
        """
        from PySide6.QtWidgets import QPushButton

        pn = self._build()
        with mock.patch.object(pn, WRITER,
                               return_value={"ok": True, "msg": "", "noop": False}) as writer, \
                mock.patch.object(pn, "alert") as alerted:
            p = pn.SettingsPanel()
            self.addCleanup(p.deleteLater)
            p._startup_chk.setChecked(True)
            btns = [b for b in p.findChildren(QPushButton)
                    if b.text() == "保存常规设置"]
            self.assertEqual(len(btns), 1, f"「保存常规设置」按钮命中 {len(btns)} 个")
            btns[0].click()      # 真实手势：走信号槽，而不是绕过接线
        self.assertEqual(writer.call_count, 1, f"实际调用 {writer.call_args_list}")
        self.assertEqual(writer.call_args.args, (True,), "点保存要把界面上的意图原样传下去")
        # 「保存成功」本来就会弹一条"常规设置已保存"通知，所以这里只能判**失败通道**：
        # 写成功时不许出现 level="warn" 的那一类。（我第一版断言"一次 alert 都不许调"，
        # 红下来是我把成功通知当成了警告。）
        warns = [c for c in alerted.call_args_list
                 if "warn" in (repr(c.kwargs) + repr(c.args))]
        self.assertEqual(warns, [], f"写成功却弹了警告：{warns}")


class ConfigSaveHonestyCase(unittest.TestCase):
    """C4：配置**没写进去时，设置页不许说「设置已保存」**。

    这条来自 2026-09-16 那份《烬工具箱差距评估与修复报告》§4 的第 2 优先项，
    一直没做：`core/config.set_config` 写失败只 `logger.warning`、返回 `None`，
    而 `_save_general` 里 12 个 `set_config` 的返回值**全部丢弃**，
    末尾无条件 `alert("设置已保存")`。
    ⇒ `%APPDATA%` 不可写（同步盘接管 / 权限 / 磁盘满）时，用户看到"已保存"、
      重启后设置回滚，且界面上没有任何一处说过原因。这就是本仓反复登记的
      "界面说的比实现强"那一族（ISS-058/026），只是落在最不起眼的地方：配置本身。

    ⚠ 同上一条用例一样的两个坑（本文件已写过一次，我又踩了一次，所以再写一遍）：
      没有 `QApplication` 就构造 QWidget 是**硬崩**（RC=127、零输出，后面的用例连报错都来不及打）；
      `alert` 必须打桩，否则"已保存"是模态框，离屏下没有事件循环能关它 ⇒ 挂死。
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_set_config必须报告落盘结果(self) -> None:
        from chudong_toolbox.core import config as cfg

        for behaviour, want in (("false", False), ("raise", False), ("true", True)):
            with self.subTest(behaviour=behaviour):
                if behaviour == "raise":
                    with mock.patch.object(cfg, "_write_config",
                                           side_effect=OSError("磁盘已满")):
                        self.assertIs(want, cfg.set_config("minimize_to_tray", True))
                else:
                    with mock.patch.object(cfg, "_write_config",
                                           return_value=(behaviour == "true")):
                        self.assertIs(want, cfg.set_config("minimize_to_tray", True))

    def test_写失败时弹的是未保存并点名键(self) -> None:
        from PySide6.QtWidgets import QPushButton

        import chudong_toolbox.modules.settings.panel as pn

        with mock.patch.object(pn, "set_startup_launch",
                               return_value={"ok": True, "msg": "", "noop": False}), \
                mock.patch.object(pn, "alert") as alerted, \
                mock.patch.object(pn, "set_config",
                                  side_effect=lambda k, v: k != "log_level") as sc:
            p = pn.SettingsPanel()
            self.addCleanup(p.deleteLater)
            btn = [b for b in p.findChildren(QPushButton) if b.text() == "保存常规设置"]
            self.assertEqual(1, len(btn), "按钮没找到 ⇒ 判据没射程")
            btn[0].click()

        self.assertTrue(sc.call_args_list, "一个配置项都没写，这条用例就空了")
        titles = [c.args[1] if len(c.args) > 1 else "" for c in alerted.call_args_list]
        self.assertIn("设置未完全保存", titles,
                      f"有一项写失败却还是报「已保存」：{titles}")
        body = " ".join(str(c) for c in alerted.call_args_list)
        self.assertIn("log_level", body, "必须点名是哪个键没落盘，否则用户无从自查")

    def test_全部写成功时才许说已保存(self) -> None:
        """反向对照：把失败通道关掉，成功文案必须还在（防止我改成"永远报错"）。"""
        from PySide6.QtWidgets import QPushButton

        import chudong_toolbox.modules.settings.panel as pn

        with mock.patch.object(pn, "set_startup_launch",
                               return_value={"ok": True, "msg": "", "noop": False}), \
                mock.patch.object(pn, "alert") as alerted, \
                mock.patch.object(pn, "set_config", return_value=True):
            p = pn.SettingsPanel()
            self.addCleanup(p.deleteLater)
            btn = [b for b in p.findChildren(QPushButton) if b.text() == "保存常规设置"]
            btn[0].click()

        titles = [c.args[1] if len(c.args) > 1 else "" for c in alerted.call_args_list]
        self.assertIn("设置已保存", titles, f"全成功却不说已保存：{titles}")
        self.assertNotIn("设置未完全保存", titles)


class SideToolCase(unittest.TestCase):
    def test_drs_helper_autostart_requires_the_flag(self):
        """`tools/apply_drs_now.py` 往「启动」文件夹放东西，只许挂在旗标下。"""
        rel = Path("tools") / "apply_drs_now.py"
        path = REPO / rel
        self.assertTrue(path.is_file(), "工具脚本改名了，本判据射程要跟着改")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        guarded, bare = [], []
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.If):
                continue
            cond = ast.unparse(fn.test)
            if "install_autostart" in cond:
                guarded += [c for c in ast.walk(fn) if isinstance(c, ast.Call)
                            and getattr(c.func, "id", "") == "_install_autostart"]
        for c in ast.walk(tree):
            if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "_install_autostart":
                bare.append(c)
        self.assertTrue(guarded, "找不到 `if args.install_autostart:` 这道闸")
        self.assertEqual(len(bare), len(guarded),
                         f"_install_autostart 有 {len(bare) - len(guarded)} 处不在旗标分支内")


if __name__ == "__main__":
    unittest.main(verbosity=2)
