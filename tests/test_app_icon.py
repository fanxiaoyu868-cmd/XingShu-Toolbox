# -*- coding: utf-8 -*-
r"""应用图标的回归：`.ico` 帧清单、可读性地板、以及"两份图标不许再各画各的"。

背景（2026-10-07）：图标此前是**两份手维护的图** —— `assets/icons/app.svg`（Qt 运行时：
窗口/任务栏/托盘）与 `assets/app.ico`（Explorer/快捷方式）。没有任何判据看得见它们
是否还是同一个设计；而现标 `.ico` 的 16px 最强局部边只有 8.59（同图 256px 是 21.0），
小尺寸下就是一团糊的橙色 —— 用户说"不够高级"，量的就是这个。

⚠ 一条被实测推翻的因果，别在注释里复活它：
"16px 糊是因为帧是缩放出来的"只有一半对。把**新**设计 W2 的 256 帧缩到 16px，
最强边是 **16.86**，比原生渲染的 14.81 还高 ⇒ 低对比主要来自**图形**
（奶油色火焰贴中亮度橙红底，白/红最多 3.7:1），不是主要来自缩放。
所以本文件把两件事分开钉：**帧清单**（结构判据）与**可读性地板**（设计判据），
不拿后者去证明前者。
"""
import importlib.util
import os
import struct
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

REPO = os.path.join(BASE, "chudong_toolbox")


def _load_maker():
    spec = importlib.util.spec_from_file_location(
        "make_icon", os.path.join(REPO, "tools", "make_icon.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["make_icon"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestAppIcon(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mi = _load_maker()
        with open(os.path.join(REPO, "assets", "app.ico"), "rb") as fh:
            cls.frames = cls.mi.read_ico_frames(fh.read())

    def test_九个尺寸都要有自己的帧(self) -> None:
        self.assertEqual(sorted(self.mi.SIZES), sorted(self.frames),
                         "缺帧时 Windows 会退回它自己的缩放，小尺寸就不可控")

    def test_每帧的像素尺寸必须与声明一致(self) -> None:
        """结构判据：帧不能是"同一张 256 复制九份"。"""
        for px, blob in sorted(self.frames.items()):
            with self.subTest(px=px):
                w, h = struct.unpack(">II", blob[16:24]) if blob[:4] == b"\x89PNG" \
                    else (0, 0)
                self.assertEqual((w, h), (px, px),
                                 f"声明 {px}px 的帧实际是 {w}x{h}（PNG 头没解析出来=不是 PNG 帧）")

    def test_可读性地板(self) -> None:
        for px in (16, 24, 48):
            edge, taskbar = self.mi.measure_png(self.frames[px])
            with self.subTest(px=px):
                self.assertGreaterEqual(edge, self.mi.MIN_EDGE_16,
                                        f"{px}px 最强局部边只有 {edge:.2f}，图案会糊")
                self.assertGreaterEqual(taskbar, self.mi.MIN_TASKBAR,
                                        f"{px}px 对深色任务栏只有 {taskbar:.2f}，会看不见")

    def test_app_svg必须与生成器同源(self) -> None:
        """两份图标只要开始各改各的，任务栏和桌面就不是同一个图。"""
        with open(os.path.join(REPO, "assets", "icons", "app.svg"), encoding="utf-8") as fh:
            self.assertEqual(self.mi.APP_SVG.strip(), fh.read().strip(),
                             "app.svg 与 tools/make_icon.py 里的 SVG 不一致 ⇒ 请跑 make_icon")

    def test_地板真的会拦下低对比设计(self) -> None:
        """阳性对照：造一张"奶油贴橙红"式的低对比图，地板必须判它不合格。

        没有这条，`assertGreaterEqual(edge, 10)` 可能只是恰好被任何东西满足。
        """
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor, QImage

        img = QImage(16, 16, QImage.Format_ARGB32)
        img.fill(QColor(255, 233, 199))
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.ReadWrite)
        img.save(buf, "PNG")
        edge, _tb = self.mi.measure_png(bytes(buf.data()))
        self.assertLess(edge, self.mi.MIN_EDGE_16,
                        f"纯色低对比图的最强边竟有 {edge:.2f} ⇒ 判据没牙")


if __name__ == "__main__":
    unittest.main(verbosity=2)
