# -*- coding: utf-8 -*-
r"""进程级 CPU Sets（软绑）的判据（S3a）。

本文件**不碰真的 Win32 写入**：所有 `k32` 都是假对象，`_open_process` 被打桩。
为什么这样分：写别的进程是 LIVE 面的事（`tests/_live_gate.py` 默认拒绝），
而这一层最危险的三件事**都不需要真写进程**就能验：

1. **三态读回**（ISS-059 那一族的正面做法）：`None`（读不到）/ `[]`（系统未指定）/
   `[ids]`（已设置）必须可区分。把 `[]` 折进 `None` 会让"清除成功"看起来像"读取失败"，
   而把 `None` 折进 `[]` 会让"读不到"被当成"没设置过"然后照样写下去。
2. **`(NULL, 非零 count)` 会把进程打死**：本任务里我已经造成过三次解释器级
   access violation，两次是猜错参数个数、这次是 `SetProcessDefaultCpuSets(handle, None, 3)`。
   它**不是异常**，是进程当场没了、日志里没有后半句。所以清除路径必须钉死成
   `(NULL, 0)`，而这条判据用"假对象记录调用形状"来验，不靠真 API 来教。
3. **探测不到导出就一个字节都不试**：`cpusets_supported()` 是唯一的前置闸；
   它给 False 时读要返回 None、写要抛 `ValueError`（**不许**静默返回 False 让上层
   以为"试过了不成功"）。

另有一条**实测推翻文档**的结论也要钉住：微软文档说 `SetProcessDefaultCpuSets` 需要
`PROCESS_SET_LIMITED_INFORMATION`(0x0400)，本机实测 0x0400 与 0x0400|0x1000 都是
`ERROR_ACCESS_DENIED(5)`，而全仓在用的 `_ACCESS = 0x0200|0x1000` 写成功。
⇒ 判据钉"句柄必须带 0x0200"，也就是钉实测结果而不是文档抄件。
"""
import ctypes
import os
import sys
import unittest
from ctypes import wintypes
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import engine as se  # noqa: E402

PID = 4321
ENGINE_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "engine.py")


def _text(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _set_required(ptr, value):
    """往 `ctypes.byref(ULONG)` 里写数。

    必须 `cast` 之后写：`byref` 返回的是 CArgObject，对它赋 `.value` 是**静默无效**的
    （本仓已经这样写过一次，桩改了个数而断言仍绿）。
    """
    ctypes.cast(ptr, ctypes.POINTER(wintypes.ULONG))[0] = value


class _Fn:
    """可贴 `argtypes` / `restype` 的假 API 函数。

    为什么不能直接把方法当假 API：`_declare_cpusets` 会对它做
    `k32.GetProcessDefaultCpuSets.argtypes = [...]`，而**绑定方法对象不接受赋属性**
    （`AttributeError: 'method' object has no attribute 'argtypes'`）。
    真 `WinDLL` 的函数桩是允许这么贴的，所以这里必须用一个有 `__dict__` 的可调用对象，
    否则测试会退化成"把被测代码里的 except 当成正确答案"。
    """

    def __init__(self, call):
        self._call = call
        self.argtypes = None
        self.restype = None

    def __call__(self, *args, **kwargs):
        return self._call(*args, **kwargs)


class FakeK32:
    """一个只记录调用形状的假 kernel32。

    `sets` 里每项是 `(是否传了缓冲, count)`；`reads` 同理。
    """

    def __init__(self, required=0, first_ok=True, ids=(), set_ok=True,
                 read_ok=True, read_ids=None):
        self.required = required
        self.first_ok = first_ok
        self.ids = list(ids)
        self.set_ok = set_ok
        self.read_ok = read_ok
        self.read_ids = list(read_ids) if read_ids is not None else list(ids)
        self.sets = []
        self.reads = []
        self.close_count = 0
        self.GetProcessDefaultCpuSets = _Fn(self._get)
        self.SetProcessDefaultCpuSets = _Fn(self._set)
        self.CloseHandle = _Fn(self._close)

    def _get(self, handle, buf, count, req_ptr):
        self.reads.append((buf is not None, int(count)))
        if buf is None:
            _set_required(req_ptr, self.required)
            return self.first_ok
        if not self.read_ok:
            return False
        n = len(self.read_ids)
        for i in range(min(n, int(count))):
            buf[i] = self.read_ids[i]
        _set_required(req_ptr, n)
        return True

    def _set(self, handle, buf, count):
        self.sets.append((buf is not None, int(count)))
        return self.set_ok

    def _close(self, handle):
        self.close_count += 1
        return True


def _run(fake, func, *args):
    """把 `_open_process` 接到假对象上；返回 (结果, fake)。"""
    with mock.patch.object(se, "_open_process", return_value=(fake, 1234)), \
            mock.patch.object(se, "cpusets_supported", return_value=(True, "")):
        return func(*args), fake


class TestReadThreeStates(unittest.TestCase):
    def test_未设置是空表而不是读失败(self):
        fake = FakeK32(required=0, first_ok=True)
        got, _ = _run(fake, se.read_cpu_sets, PID)
        self.assertEqual(got, [], "ok=True + required=0 就是「系统没指定」，不是失败")

    def test_读失败是None不是空表(self):
        fake = FakeK32(required=0, first_ok=False)
        got, _ = _run(fake, se.read_cpu_sets, PID)
        self.assertIsNone(got)

    def test_已设置要二次取量(self):
        fake = FakeK32(required=2, first_ok=False, read_ids=[258, 256])
        got, used = _run(fake, se.read_cpu_sets, PID)
        self.assertEqual(got, [256, 258], "读回来要排序（与本机口径一致）")
        self.assertEqual(used.reads, [(False, 0), (True, 2)],
                         "第一次必须传 (NULL, 0) 取量，第二次才按 required 给缓冲")

    def test_第二次读失败时也返回None(self):
        fake = FakeK32(required=3, first_ok=False, read_ok=False)
        got, _ = _run(fake, se.read_cpu_sets, PID)
        self.assertIsNone(got)

    def test_探测不到导出时不调用任何API(self):
        fake = FakeK32(required=1)
        with mock.patch.object(se, "cpusets_supported",
                               return_value=(False, "本机没有这对导出")):
            got = se.read_cpu_sets(PID)
        self.assertIsNone(got)
        self.assertEqual(fake.reads, [], "探测失败还去调用就是第二次犯同一个错")

    def test_打不开进程句柄时是None不是异常(self):
        with mock.patch.object(se, "cpusets_supported", return_value=(True, "")), \
                mock.patch.object(se, "_open_process", side_effect=OSError("没权限")):
            self.assertIsNone(se.read_cpu_sets(PID))

    def test_句柄一定被关掉(self):
        fake = FakeK32(required=1, read_ids=[256])
        _run(fake, se.read_cpu_sets, PID)
        self.assertEqual(fake.close_count, 1)


class TestWriteShapes(unittest.TestCase):
    def test_写集合传的是缓冲与个数(self):
        fake = FakeK32(set_ok=True)
        got, used = _run(fake, se._write_cpu_sets, PID, [258, 256, 256])
        self.assertTrue(got)
        self.assertEqual(used.sets, [(True, 2)], "重复标识要去重")

    def test_清除只能传_NULL_与_0(self):
        """**(NULL, 非零 count) 会直接把进程打成 access violation**（实测第三次）。

        这条断言读起来像废话，但它是本文件存在的头号理由：任何"把 ids 换成 None
        而 count 仍按 len(ids) 传"的重构都会当场杀掉测试进程，连一句报错都留不下。
        """
        for empty in (None, [], ()):
            fake = FakeK32(set_ok=True)
            got, used = _run(fake, se._write_cpu_sets, PID, empty)
            self.assertTrue(got)
            self.assertEqual(used.sets, [(False, 0)], f"{empty!r} 必须走 (NULL, 0)")
            self.assertNotIn((False, 1), used.sets)

    def test_写失败抛而不是返回False(self):
        """返回 False 会被上层当成"用户操作失败"，而这是 API 层的事实错误。"""
        fake = FakeK32(set_ok=False)
        with self.assertRaises(OSError):
            _run(fake, se._write_cpu_sets, PID, [256])

    def test_探测不到导出时写要抛ValueError而不是静默False(self):
        with mock.patch.object(se, "cpusets_supported",
                               return_value=(False, "本机 kernel32 没有这些导出")):
            with self.assertRaises(ValueError):
                se._write_cpu_sets(PID, [256])

    def test_写句柄必须带实测有效的那个访问位(self):
        """文档要 0x0400，实测 0x0400 系一律 `ERROR_ACCESS_DENIED`，而 0x0200 成功。

        这条钉的是"别把文档抄件当依据"：以后有人为了 CPU Sets 去改访问位，
        必须先有一台能验证的机器，而不是照文档加一位。
        """
        self.assertEqual(se._ACCESS & se._PROCESS_SET_INFORMATION,
                         se._PROCESS_SET_INFORMATION)
        src = _text(ENGINE_PY)
        self.assertNotIn("_ACCESS = _PROCESS_SET_LIMITED_INFORMATION", src,
                         "访问位不许被改成「为 CPU Sets 单独一套」——两套句柄意味着"
                         "读回与写入可能不是同一个权限面")


class TestCpusetsOfSelection(unittest.TestCase):
    THREADS = [{"logical": 0, "cpu_set_id": 256}, {"logical": 1, "cpu_set_id": 257},
               {"logical": 2}]          # 第三个没有标识

    def test_逐一对得上才给列表(self):
        self.assertEqual(se.cpusets_of_selection(self.THREADS, [1, 0]), [256, 257])

    def test_缺任何一个标识就整体给None(self):
        """软绑要求 id 集合完整：交一个"少一位的集合"出去就是绑错核。"""
        self.assertIsNone(se.cpusets_of_selection(self.THREADS, [0, 2]))
        self.assertIsNone(se.cpusets_of_selection(self.THREADS, []))


class TestSymbolDiscipline(unittest.TestCase):
    """这两个 API 的签名不许散在各调用点声明（判据的另一半在 test_sched_pinvoke_symbols）。"""

    def test_argtypes只在集中声明处出现(self):
        src = _text(ENGINE_PY)
        for name in ("GetProcessDefaultCpuSets", "SetProcessDefaultCpuSets"):
            hits = [i for i, line in enumerate(src.splitlines())
                    if f"{name}.argtypes" in line or f"{name}.restype" in line]
            self.assertEqual(len(hits), 2, f"{name} 的签名声明应当集中在 2 行，实际 {hits}")
        self.assertIn("def _declare_cpusets(", src)

    def test_两个读写函数都先声明再用(self):
        import ast
        tree = ast.parse(_text(ENGINE_PY))
        for fname in ("read_cpu_sets", "_write_cpu_sets"):
            fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fname]
            self.assertEqual(len(fn), 1, fname)
            calls = [n.func.id for n in ast.walk(fn[0])
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
            self.assertIn("_declare_cpusets", calls, f"{fname} 没有先声明签名")
            self.assertIn("cpusets_supported", calls, f"{fname} 没走探测闸")


if __name__ == "__main__":
    unittest.main(verbosity=2)
