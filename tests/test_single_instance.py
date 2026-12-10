# -*- coding: utf-8 -*-
"""单实例互斥的判据（文档 §2.9 全局所有权；ISS-198）。

钉的点：
* 同名二次获取 ⇒ 第二次 ``got=False``（同进程内 CreateMutexW 也报 ALREADY_EXISTS）；
* ``JIN_ALLOW_MULTI`` 放行（诊断/对比测量要有路可走，且文案里告诉了用户）；
* 释放后可再获取（release 真的释放了，不是只清列表）；
* **失败一律放行**——启动路径宁松不紧：非 Windows 或 API 抛异常都必须 got=True；
* CLI 与 GUI 的边界：只读命令的 dispatch 在 acquire **之前**（静态核对 bootstrap 源码），
  否则窗口开着时脚本会被莫名拒绝。

注意：本文件不 import Qt（单实例是 core 层，纯 ctypes）。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.core.framework import single_instance as si  # noqa: E402


class TestAcquire(unittest.TestCase):
    def tearDown(self):
        si.release()
        os.environ.pop("JIN_ALLOW_MULTI", None)

    def test_second_acquire_refused(self):
        got1, _ = si.acquire("Local\\Test.SingleInstance.A")
        self.assertTrue(got1, "第一次获取应成功")
        got2, reason = si.acquire("Local\\Test.SingleInstance.A")
        self.assertFalse(got2, "同名二次获取必须被拒")
        self.assertIn("已经有一个", reason)

    def test_release_allows_reacquire(self):
        name = "Local\\Test.SingleInstance.B"
        self.assertTrue(si.acquire(name)[0])
        si.release()
        self.assertFalse(si.is_held())
        self.assertTrue(si.acquire(name)[0], "释放后应能再获取")

    def test_allow_multi_env_bypasses(self):
        name = "Local\\Test.SingleInstance.C"
        self.assertTrue(si.acquire(name)[0])
        os.environ["JIN_ALLOW_MULTI"] = "1"
        got, reason = si.acquire(name)
        self.assertTrue(got, "JIN_ALLOW_MULTI 必须放行")
        self.assertIn("JIN_ALLOW_MULTI", reason)

    def test_non_windows_always_passes(self):
        with mock.patch.object(sys, "platform", "linux"):
            got, reason = si.acquire()
        self.assertTrue(got)
        self.assertIn("非 Windows", reason)

    def test_api_failure_passes(self):
        """启动路径宁松不紧：API 抛异常也必须放行。"""
        with mock.patch.object(si, "_kernel32", side_effect=OSError("boom")):
            got, reason = si.acquire()
        self.assertTrue(got)
        self.assertIn("按放行处理", reason)


class TestWiring(unittest.TestCase):
    def test_cli_dispatch_precedes_acquire(self):
        """静态核对：只读命令不能被单实例挡住（dispatch 必须在 acquire 之前）。"""
        with open(os.path.join(BASE, "chudong_toolbox", "core", "framework",
                               "bootstrap.py"), encoding="utf-8") as fh:
            src = fh.read()
        seg = src.split("def run(")[1]
        i_dispatch = seg.find("cli.dispatch(argv)")
        i_acquire = seg.find("_acquire_single()")
        self.assertGreater(i_dispatch, -1, "bootstrap.run 里找不到 CLI 分派")
        self.assertGreater(i_acquire, -1, "bootstrap.run 里找不到单实例获取")
        self.assertLess(i_dispatch, i_acquire,
                        "CLI 分派必须在单实例互斥之前——否则窗口开着时 CLI 会被拒")

    def test_notify_really_calls_message_box_with_timeout(self):
        """行为断言：必须真的调用 user32 弹框且带 8 秒超时。

        旧版只在源码里搜 "MessageBoxW" 这个字符串 —— 注释里写一句也能绿。
        现在把弹框调用删掉、或去掉超时参数，这条都会红。
        """
        u32 = mock.MagicMock()
        timeout_fn = mock.MagicMock(return_value=1)
        u32.MessageBoxTimeoutW = timeout_fn
        with mock.patch.object(si.ctypes, "windll") as windll:
            windll.user32 = u32
            si.notify_already_running("已经有一个星枢工具箱在运行")
        timeout_fn.assert_called_once()
        args = timeout_fn.call_args.args
        self.assertEqual(args[2], "星枢工具箱")
        self.assertEqual(args[3], 0x40)
        self.assertEqual(args[5], 8000, "无人值守下模态框会挂死，超时是硬要求")
        self.assertIn("JIN_ALLOW_MULTI", args[1], "文案要告诉用户有放行开关")

    def test_notify_falls_back_to_message_box_w(self):
        """user32 没有 MessageBoxTimeoutW 时必须退回 MessageBoxW，而不是静默什么都不弹。"""
        u32 = mock.MagicMock()
        u32.MessageBoxTimeoutW = None
        with mock.patch.object(si.ctypes, "windll") as windll:
            windll.user32 = u32
            si.notify_already_running("已经有一个星枢工具箱在运行")
        u32.MessageBoxW.assert_called_once()


if __name__ == "__main__":
    unittest.main()
