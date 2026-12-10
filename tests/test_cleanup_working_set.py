# -*- coding: utf-8 -*-
r"""工作集读取的回归（ISS-171：`trim_working_sets` 从来没有真正收缩过任何一个进程）。

形状
----
`modules/tweaks/cleanup.py` 里 `GetProcessMemoryInfo` 的 `argtypes` / `restype`
一直声明在 **`_psapi`** 上（第 44-47 行），而调用写成 **`_kernel32`.GetProcessMemoryInfo**。
`GetProcessMemoryInfo` 是 `psapi.dll` 的导出，kernel32 那边只有
`K32GetProcessMemoryInfo`（`psapi.h` 里它是个宏）——
所以每次取函数都是 `AttributeError: function 'GetProcessMemoryInfo' not found`，
而调用点在 `for` 循环里包着 `except Exception: skipped += 1`，
于是：**每个进程都被"跳过"，函数返回一个看起来完全正常的 `(0, N)`**，
消费方（能力 `working_set`、游戏会话、面板的一键清理）拿到 `ok=True` +
"已收缩 0 个进程工作集"。面板上那个按钮按了三年都没有生效过，而且没人报错。

同族：ISS-021（硬编码 msg 假成功）、ISS-050（死配置）、ISS-058/059（未落盘也报成功）。
**这一条的特别之处是吞异常的位置**：`except Exception` 在**每个进程**那一层，
所以 API 层的拼写错误被伪装成"这台机器上这些进程读不到"。

判据三层
--------
① 真取一次自己进程的工作集（只读 API，不动任何系统状态）——这条**会直接抛**，
   如果句柄再写错；② 静态钉住"声明与调用在同一个句柄上"（这才是根因的形状）；
③ `ctypes.windll.kernel32` 上确实没有这个导出 —— 把"为什么必须走 _psapi"钉成事实，
   防止以后有人"顺手改回 kernel32"。
"""
import ast
import ctypes
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.tweaks import cleanup as cl  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CLEANUP_PY = os.path.join(REPO, "modules", "tweaks", "cleanup.py")


def _tree():
    with open(CLEANUP_PY, encoding="utf-8") as fh:
        return ast.parse(fh.read(), filename=CLEANUP_PY)


class TestWorkingSetWorks(unittest.TestCase):
    def test_真读一次自己进程的工作集(self):
        """只读 API、只动自己的句柄 —— 这条如果句柄写错会直接 AttributeError。"""
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, os.getpid())
        self.assertTrue(handle, "OpenProcess 自己都应该成功，这条测试的环境不对")
        try:
            got = cl._working_set(os.getpid(), handle)
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
        self.assertIsInstance(got, int)
        self.assertGreater(got, 0, "工作集读出 0/None ⇒ API 调用没成功，功能仍然是死的")

    def test_API说读不到时返回None而不是0(self):
        """`ok=False` 与"工作集真的是 0"不能共用一个答案（ISS-059 口径）。"""
        with mock.patch.object(cl._psapi, "GetProcessMemoryInfo", return_value=0):
            self.assertIsNone(cl._working_set(os.getpid(), 1234))


class TestDeclarationAndCallAgree(unittest.TestCase):
    """根因的形状：**签名声明在一个句柄上，调用写在另一个句柄上**。"""

    def _pairs(self):
        tree = _tree()
        declared, called = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Attribute):
                tgt = node.targets[0]
                if isinstance(tgt.value, ast.Attribute) \
                        and tgt.value.attr.endswith("MemoryInfo") \
                        and tgt.attr in ("argtypes", "restype"):
                    declared.add((tgt.value.value.id, tgt.value.attr))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr.endswith("MemoryInfo"):
                # 接收者可能是 Name（ISS-171 修完之后就是 `_psapi.GetProcessMemoryInfo(…)`），
                # 也可能是链。第一版只认链，于是 called 恒为空集 ——
                # 下面那句 `assertTrue(called)` 就是抓这种"永远空转的自检"的。
                recv = node.func.value
                if isinstance(recv, ast.Name):
                    called.add((recv.id, node.func.attr))
                elif isinstance(recv, ast.Attribute) and isinstance(recv.value, ast.Name):
                    called.add((recv.value.id, node.func.attr))
        return declared, called

    def test_声明与调用在同一个句柄上(self):
        declared, called = self._pairs()
        self.assertTrue(called, "调用点找不到了，这条判据在空转")
        self.assertEqual(declared, called,
                         f"GetProcessMemoryInfo 声明在 {sorted(declared)} 却调用于 "
                         f"{sorted(called)} —— 这正是 ISS-171 的形状")

    def test_kernel32上确实没有这个导出(self):
        """把"为什么必须走 psapi"钉成机器事实，防止有人顺手改回去。"""
        self.assertFalse(hasattr(ctypes.windll.kernel32, "GetProcessMemoryInfo"))
        self.assertTrue(hasattr(ctypes.windll.psapi, "GetProcessMemoryInfo"))
        self.assertTrue(hasattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo"),
                        "kernel32 侧的真名是 K32 前缀那个")


if __name__ == "__main__":
    unittest.main(verbosity=2)
