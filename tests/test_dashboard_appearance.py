# -*- coding: utf-8 -*-
r"""首页两处观感缺陷的回归（2026-10-07 真字体截图核对后修）。

① **空状态画成黑色横条**：`QLabel#SubTitle` 命中 QSS 规则后 Qt 会给它打开
   `WA_StyledBackground`，而规则里没写 `background` —— 于是**文字为空时它照样填一块底色**。
   首页有 5 个这种占位标签（游戏模式说明下方、效果对比/Reflex 下方、场景档底部、
   硬件卡第三行），在页面上表现为几条没有内容的黑框，看起来像"渲染坏了"。
   修法：规则里显式 `background: transparent`。
   ⇒ 这条测试钉的是**两套主题各有一条**：只改深色那半，浅色主题下照样露馅。

② **迷你曲线画成方块（tofu）**：网络瓦片的延迟曲线用 U+2581..U+2588 块字符，
   而 `net_latency.history_sparkline()` 的注释自称"ASCII 迷你曲线"——**注释比实现强**。
   修法：先问字体认不认识，不认识就不画（`panel._sparkline_renderable`）。
   ⇒ 这条测试钉的是**调用点真的被那个判断守着**（AST，不看子串）。

   ⚠ **②里"本机首页字体没有这些字形"这半句是我自己推翻的**（2026-10-07 晚，两次推翻）：
   第一次：那个方块是在 `QT_QPA_PLATFORM=offscreen` 下看到的，而本机离屏平台的
   **字体库是空的**（`QFontDatabase().families() == 0`），所有字形都是替身。
   第二次：换到 `windows` 平台**真绘一遍并看图**（`ui_audit/spark_glyph_real.png`）——
   真主题、真字体（`Microsoft YaHei UI`，168 个字体家族）下 `▁▂▄▆█` 画出来是一段
   **正确的上升阶梯**，`inFontUcs4(0x2581)/(0x2588)` 均为 True、advance 8/9 px。
   ⇒ 本机从来没有"把曲线画成方块"这回事；守卫作为**跨机器**的兜底保留
   （别的字体没有块字形时，把乱码当指标读这个代价是真的），
   但**不能再声称本机画不出来**，也不能拿它当"修掉了一个用户可见缺陷"记账。

③ **这条守卫自己把瓦片弄挂了**（同一笔回头跑套件时撞出来的 traceback）：
   原实现写的是 `from PySide6.QtCore import QChar` + `fm.inFontQChar(...)`，
   而 PySide6 6.11 **既不导出 `QChar`、`QFontMetrics` 上也没有 `inFontQChar`**
   ⇒ 每次网络刷新都在 `set_value()` **之前**抛 `ImportError`，被后台回调吞掉，
   界面上延迟永远是"—"。**v1.2.77 的产物里就是这一个形状**，915 项单测与 walk_pages 全绿
   是因为那条分支没人调用过。⇒ 下面 `TestSparklineProbeRuns` 是真调用，
   另有一条跨模块的符号判据在 `tests/test_qt_import_symbols.py`。
"""
import ast
import os
import re
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

REPO = os.path.join(BASE, "chudong_toolbox")
SUBTITLE_RE = re.compile(r"QLabel#SubTitle\s*\{([^}]*)\}")


class TestEmptySubtitleDoesNotPaint(unittest.TestCase):
    def _rules(self):
        with open(os.path.join(REPO, "core", "theme.py"), encoding="utf-8") as fh:
            return SUBTITLE_RE.findall(fh.read())

    def test_两套主题都声明了透明背景(self) -> None:
        rules = self._rules()
        self.assertEqual(2, len(rules), f"只找到 {len(rules)} 条 SubTitle 规则，应深/浅各一条")
        for i, body in enumerate(rules):
            with self.subTest(theme=i):
                self.assertIn("background", body,
                              "空文本的 SubTitle 会填一块底色出来（黑色横条）")
                self.assertIn("transparent", body.split("background")[-1][:40])

    def test_阳性对照_去掉transparent就必须红(self) -> None:
        """没有这条，上面的断言可能只是正则没匹配到东西。"""
        broken = "QLabel#SubTitle { color: #8b91a0; font-size: 13px; }"
        body = SUBTITLE_RE.findall(broken)
        self.assertEqual(1, len(body))
        self.assertNotIn("transparent", body[0], "对照组必须是不含 transparent 的形状")


class TestSparklineOnlyWhenRenderable(unittest.TestCase):
    def test_曲线字符确实是块字形而不是ASCII(self) -> None:
        from chudong_toolbox.modules.dashboard.net_latency import (
            SPARK_CHARS, history_append, history_sparkline)

        self.assertTrue(SPARK_CHARS)
        self.assertTrue(all("▁" <= c <= "█" for c in SPARK_CHARS),
                        "SPARK_CHARS 必须是 U+2581..U+2588 —— 注释别再写成 ASCII")
        history_append(12)
        history_append(48)
        self.assertTrue(set(history_sparkline()) <= set(SPARK_CHARS))

    def test_调用点被渲染性判断守着(self) -> None:
        """`history_sparkline()` 在面板里必须出现在 `_sparkline_renderable` 的守卫之下。

        判据走 AST：子串搜 `if _sparkline_renderable` 会被注释与 docstring 骗，
        而"曲线照旧无条件拼进文案"这种回退正是本条要拦的。
        """
        path = os.path.join(REPO, "modules", "dashboard", "panel.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)

        holder = None
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name)
                         and n.func.id == "history_sparkline"]
                if calls:
                    holder = node
                    break
        self.assertIsNotNone(holder, "面板里找不到 history_sparkline() 调用点：判据没射程")
        guarded = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id == "_sparkline_renderable"
                      for n in ast.walk(holder))
        self.assertTrue(guarded,
                        f"{holder.name}() 无条件画曲线 ⇒ 字体没有块字形时会露方块")


class TestSparklineProbeRuns(unittest.TestCase):
    """③：探测函数必须**真跑一次**，并且装饰不许排在数据前面。

    ⚠ 需要 `QApplication`：没有它构造 QWidget 是硬崩（RC=127、零输出）。
    ⚠ `_SPARK_FITS` 是模块级缓存，用例之间必须还原，否则第一条把值钉死后
      后面的用例测的是缓存而不是探测本身。
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from chudong_toolbox.modules.dashboard import panel

        self.panel = panel
        self._saved = panel._SPARK_FITS
        panel._SPARK_FITS = None

    def tearDown(self):
        self.panel._SPARK_FITS = self._saved

    def test_真调一次探测必须返回布尔(self) -> None:
        from PySide6.QtWidgets import QLabel

        got = self.panel._sparkline_renderable(QLabel("x"))
        self.assertIsInstance(got, bool, f"探测返回了 {type(got).__name__}，调用点会当假值用")

    def test_真探测不许走异常分支(self) -> None:
        """返回值是 True 还是 False 都算活着，**走 except 就是死**。

        这条比上一条更值钱：本机离屏平台字体库为空，`inFontUcs4` 对块字符返回什么是
        环境决定的，所以"必须为 True"这种断言在这台机器上不可移植。但
        "拿一个真控件去问字体，不该抛异常"在哪都一样 —— v1.2.77 那版
        （`from PySide6.QtCore import QChar`）正是从这里露出来的：
        探测被 try/except 兜成了 False，界面上只是少了根装饰线，
        而异常分支被走了一次这件事本身就是缺陷。
        """
        from PySide6.QtWidgets import QLabel

        with mock.patch.object(self.panel, "logger") as log:
            got = self.panel._sparkline_renderable(QLabel("x"))
        self.assertIsInstance(got, bool)
        self.assertEqual(
            log.exception.call_args_list, [],
            f"字形探测抛异常被兜住了（装饰静默消失）：{log.exception.call_args_list}",
        )

    def test_探测自身出错时按不可渲染处理且不外抛(self) -> None:
        """拿不准就宁可不画 —— 但**绝不能**把异常漏到数据刷新路径上。"""
        boom = mock.Mock()
        boom.font.side_effect = RuntimeError("字体都拿不到")
        # logger 名是 `core/log.py` 里那个单一的 "jin"（不是模块名），别按包名猜
        with self.assertLogs("jin", level="WARNING"):
            got = self.panel._sparkline_renderable(boom)
        self.assertIs(got, False, "探测失败却返回了别的值：调用点会照旧画曲线")

    def test_延迟数值必须先于装饰落进瓦片(self) -> None:
        """`set_value()` 必须排在 `_sparkline_renderable()` **前面**。

        v1.2.77 挂掉的直接原因不是那个 ImportError 本身，而是它发生的位置：
        装饰算在数据之前 ⇒ 装饰出错 = 数据也看不见。这条钉的是顺序，
        以后谁把这两行换回去，套件当场就红。
        """
        path = os.path.join(REPO, "modules", "dashboard", "panel.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)

        # 取**最内层**那个函数：外层方法里 `else` 分支也有 set_value，
        # 按 ast.walk 的层次顺序会先读到外层的那个，行号比较就成了假的。
        holders = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                    and c.func.id == "_sparkline_renderable" for c in ast.walk(node))
        ]
        self.assertTrue(holders, "面板里再也找不到 _sparkline_renderable 调用点：判据没射程")
        holder = max(holders, key=lambda n: n.lineno)

        def line_of(name: str) -> int:
            for c in ast.walk(holder):
                if not isinstance(c, ast.Call):
                    continue
                f = c.func
                if (isinstance(f, ast.Attribute) and f.attr == name) or (
                        isinstance(f, ast.Name) and f.id == name):
                    return c.lineno
            self.fail(f"{holder.name}() 里没有 {name} 调用了 —— 形状变了就去改判据")

        data, deco = line_of("set_value"), line_of("_sparkline_renderable")
        self.assertLess(data, deco,
                        f"数据 set_value 在第 {data} 行、装饰在第 {deco} 行 ⇒ "
                        "装饰抛异常时这一轮读数一起消失")


if __name__ == "__main__":
    unittest.main(verbosity=2)
