# -*- coding: utf-8 -*-
r"""线程级主线程定核（S4）的判据。

本文件**不碰真 Win32 写入**：所有 `k32` 是假对象，真机取证另在一次性探针进程里做
（写别的进程属于 LIVE 面）。但每一条判据背后都有真机数字，四条最贵的：

1. **「最小 tid 就是主线程」是错的** —— 本机 7 个进程实测只命中 3 个（tid 是系统级
   循环复用的槽号）。认定主线程改用两条时间信号（最早创建 / 离进程创建时间最近），
   各命中 7/7。所以这里既验"两信号一致才认定"，也把"最小 tid 恰好是后创建的线程"
   做成一条数据形状，防止有人将来把它当兜底。
2. **`THREADENTRY32` 少一个字段就是假空** —— 按 24 字节声明时 `Thread32First` 照样成功、
   能枚举 2376 条，但 owner pid 全对不上 ⇒ 本进程筛出 0 条。判据钉 sizeof=28。
3. **跨进程 `SetThreadIdealProcessorEx` 六次全 err=31**（三种访问掩码 × 写集合前后两种
   顺序），而 `SetThreadSelectedCpuSets` 在同一句柄上每次都成 ⇒ 理想处理器默认关。
   判据钉"默认值是 False"与"没写过就不许恢复写"。
4. **四元键不匹配时必须一个字节都不写** —— tid 复用比 pid 复用快得多，恢复时拿旧原值
   写到一个新线程上，就是把别人的线程改坏。

另有一条纪律是给判据自己定的：**所有状态断言都在临时快照目录里做**（`_temp_state`），
测试结束前不离开这个作用域 —— 之前有过一次「门禁往生产文件里写测试垃圾」的事故
（ISS-088），本文件的每个 `tracked_threads()` 都必须在 `with _scope(...)` 里面调用。
"""
import ast
import contextlib
import ctypes
import inspect
import os
import sys
import tempfile
import unittest
from ctypes import wintypes
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import engine as se  # noqa: E402
from chudong_toolbox.modules.sched import threads as th  # noqa: E402

PID = 4321
TID = 16372
PSTART = 134364490649047000
TSTART = 134364490649047198     # 比进程晚 0.003 毫秒（本机实测主线程就是这个量级）
THREADS_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "threads.py")
ENGINE_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "engine.py")
ENFORCE_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "enforce.py")

TOPO = [{"logical": 3, "group": 0, "core": 1, "cpu_set_id": 259, "efficiency": 0},
        {"logical": 4, "group": 0, "core": 2, "cpu_set_id": 260, "efficiency": 0}]
LIVE = [{"tid": TID, "created": TSTART},
        {"tid": 20000, "created": TSTART + 23000}]
PROTECTED = frozenset({"csrss.exe"})


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _poke(ptr, factory, **values):
    """往 `ctypes.byref(x)` 指向的真内存里写数。

    必须经 `cast(...).contents`：对 `CArgObject` 赋 `.value` 是**静默无效**的
    （本仓这样写过一次，桩改了个数而断言仍然绿）。
    """
    target = ctypes.cast(ptr, ctypes.POINTER(factory)).contents
    for key, value in values.items():
        setattr(target, key, value)


class _Fn:
    """可贴 `argtypes` / `restype` 的假 API 函数（绑定方法不接受赋属性）。"""

    def __init__(self, call):
        self._call = call
        self.argtypes = None
        self.restype = None

    def __call__(self, *args, **kwargs):
        return self._call(*args, **kwargs)


class FakeK32:
    """记录调用形状的假 kernel32，够真实的 `_declare_thread_api` 原样跑过。"""

    def __init__(self, *, sets=(), required=None, first_ok=True, read_ok=True,
                 set_ok=True, ideal=(0, 18), ideal_read_ok=True, ideal_write_ok=True,
                 open_ok=True, created=TSTART, times_ok=True):
        self.current = list(sets)
        self.required = len(self.current) if required is None else required
        self.first_ok = first_ok
        self.read_ok = read_ok
        self.set_ok = set_ok
        self.ideal = list(ideal)
        self.ideal_read_ok = ideal_read_ok
        self.ideal_write_ok = ideal_write_ok
        self.open_ok = open_ok
        self.created = created
        self.times_ok = times_ok
        self.writes = []            # (有缓冲吗, count)
        self.reads = []             # (有缓冲吗, count)
        self.ideal_writes = []      # (有 want 指针吗, 有 prev 指针吗, number)
        self.opens = []             # 每次开句柄要的访问位
        self.closes = 0
        self.OpenThread = _Fn(self._open)
        self.CloseHandle = _Fn(self._close)
        self.GetThreadTimes = _Fn(self._times)
        self.GetThreadSelectedCpuSets = _Fn(self._get_sets)
        self.SetThreadSelectedCpuSets = _Fn(self._set_sets)
        self.GetThreadIdealProcessorEx = _Fn(self._get_ideal)
        self.SetThreadIdealProcessorEx = _Fn(self._set_ideal)
        for name in ("CreateToolhelp32Snapshot", "Thread32First", "Thread32Next",
                     "GetThreadDescription", "LocalFree"):
            setattr(self, name, _Fn(lambda *_a, **_kw: 0))

    def _open(self, access, inherit, tid):
        self.opens.append(int(access))
        return 1234 if self.open_ok else 0

    def _close(self, handle):
        self.closes += 1
        return True

    def _times(self, handle, creation, exit_t, kernel, user):
        if not self.times_ok:
            return False
        _poke(creation, wintypes.FILETIME,
              dwHighDateTime=(self.created >> 32) & 0xFFFFFFFF,
              dwLowDateTime=self.created & 0xFFFFFFFF)
        return True

    def _get_sets(self, handle, buf, count, req_ptr):
        self.reads.append((buf is not None, int(count)))
        if buf is None:
            _poke(req_ptr, wintypes.ULONG, value=self.required)
            return self.first_ok
        if not self.read_ok:
            return False
        n = len(self.current)
        for i in range(min(n, int(count))):
            buf[i] = self.current[i]
        _poke(req_ptr, wintypes.ULONG, value=n)
        return True

    def _set_sets(self, handle, buf, count):
        self.writes.append((buf is not None, int(count)))
        if not self.set_ok:
            return False
        cnt = int(count)
        if buf is None or cnt == 0:
            self.current = []
        else:
            self.current = [int(buf[i]) for i in range(cnt)]
        self.required = len(self.current)
        return True

    def _get_ideal(self, handle, ptr):
        if not self.ideal_read_ok:
            return False
        _poke(ptr, th._ProcessorNumber, Group=self.ideal[0], Number=self.ideal[1],
              Reserved=0)
        return True

    def _set_ideal(self, handle, want_ptr, prev_ptr):
        number = None
        if want_ptr is not None:
            view = ctypes.cast(want_ptr, ctypes.POINTER(th._ProcessorNumber)).contents
            number = int(view.Number)
        self.ideal_writes.append((want_ptr is not None, prev_ptr is not None, number))
        if not self.ideal_write_ok:
            return False
        if number is not None:
            self.ideal = [0, number]
        return True


@contextlib.contextmanager
def _fake(fake, supported=(True, "")):
    with mock.patch.object(th, "_kernel32", return_value=fake), \
            mock.patch.object(th, "api_supported", return_value=supported):
        yield fake


@contextlib.contextmanager
def _temp_state():
    td = tempfile.mkdtemp(prefix="jin_s4_test_")
    with mock.patch.object(th, "_STATE_DIR", td), \
            mock.patch.object(th, "_STATE_PATH", os.path.join(td, "state.json")):
        yield td


_UNSET = object()


@contextlib.contextmanager
def _scope(fake, *, live=_UNSET, name="game.exe", writable=(True, ""), ids=_UNSET,
           supported=(True, ""), save_ok=True):
    """pin/restore 的全部前置 + 临时快照目录。

    刻意做成上下文而不是"跑一次返回结果"：结果之后还要读 `tracked_threads()`，
    那时候仍然必须待在临时目录的作用域里。

    `live` / `ids` 用哨兵区分"没传"与"桩就返回 None" —— 早先用 `None` 当默认值时，
    两条**本该拒绝**的路径（枚举失败、编号查不到标识）被静默替换成了"正常返回"，
    于是那两条判据是空的（判据没牙比没有判据更坏）。
    """
    with contextlib.ExitStack() as stack:
        stack.enter_context(_fake(fake, supported))
        stack.enter_context(mock.patch.object(se, "_process_name", return_value=name))
        stack.enter_context(mock.patch.object(se, "affinity_writable", return_value=writable))
        stack.enter_context(mock.patch.object(se, "cpusets_of_selection",
                                              return_value=[259] if ids is _UNSET else ids))
        stack.enter_context(mock.patch.object(se, "_process_start_time", return_value=PSTART))
        stack.enter_context(mock.patch.object(th, "list_threads",
                                              return_value=LIVE if live is _UNSET else live))
        stack.enter_context(_temp_state())
        if not save_ok:
            stack.enter_context(mock.patch.object(th, "_save", return_value=False))
        yield fake


def _pin(target=3, *, protected=PROTECTED, set_ideal=False, threads=None):
    return th.pin_main_thread(PID, target, protected=protected,
                              threads=TOPO if threads is None else threads,
                              set_ideal=set_ideal)


class TestStructLayout(unittest.TestCase):
    """少一个字段就是「假空」：枚举成功但一条都不属于本进程。"""

    def test_THREADENTRY32_是本机真实的二十八字节(self):
        self.assertEqual(ctypes.sizeof(th._ThreadEntry32), 28)
        names = [f[0] for f in th._ThreadEntry32._fields_]
        self.assertIn("tpDeltaPri", names,
                      "漏了 tpDeltaPri 时 sizeof=24，Thread32First 照样返回成功，"
                      "但 th32OwnerProcessID 全错 ⇒ 本进程筛出 0 条（实测踩过）")

    def test_反向对照_去掉那个字段确实是另一个尺寸(self):
        class Short(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ThreadID", wintypes.DWORD),
                        ("th32OwnerProcessID", wintypes.DWORD),
                        ("tpBasePri", ctypes.c_long), ("dwFlags", wintypes.DWORD)]

        self.assertEqual(ctypes.sizeof(Short), 24)
        self.assertNotEqual(ctypes.sizeof(Short), ctypes.sizeof(th._ThreadEntry32))


class TestStateKey(unittest.TestCase):
    def test_四项齐全才拼得出键(self):
        self.assertEqual(th.state_key(PID, PSTART, TID, TSTART),
                         f"{PID}@{PSTART:016x}@{TID}@{TSTART:016x}")

    def test_任一字段不同就是不同的键(self):
        base = th.state_key(PID, PSTART, TID, TSTART)
        for other in (th.state_key(PID + 1, PSTART, TID, TSTART),
                      th.state_key(PID, PSTART + 1, TID, TSTART),
                      th.state_key(PID, PSTART, TID + 1, TSTART),
                      th.state_key(PID, PSTART, TID, TSTART + 1)):
            self.assertNotEqual(base, other)

    def test_缺任一项必须抛而不是给个短键(self):
        for args in ((PID, None, TID, TSTART), (PID, PSTART, None, TSTART),
                     (PID, PSTART, TID, None), (PID, -1, TID, TSTART),
                     (PID, True, TID, TSTART)):
            with self.assertRaises(ValueError, msg=f"{args} 不该被接受"):
                th.state_key(*args)

    def test_键的唯一口径只有一处(self):
        tree = ast.parse(_read(THREADS_PY))
        builders = []
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            # 按"哪个函数在建键"数，不按 JoinedStr 数：3.12 的 AST 把 f-string 的
            # 格式说明符 `016x` 本身也解析成 JoinedStr，数节点会把一个键数成三个
            for node in ast.walk(fn):
                if isinstance(node, ast.JoinedStr):
                    text = ast.unparse(node)
                    if "016x" in text and "@" in text:
                        builders.append(fn.name)
                        break
        self.assertEqual(builders, ["state_key"],
                         f"四元键的拼法散成了 {builders}：迟早一份认复用、一份不认")


class TestInferMainThread(unittest.TestCase):
    """认定主线程的纯函数：两信号一致才给答案，其余一律拒绝。"""

    def test_两个信号一致_给出tid(self):
        got = th.infer_main_thread(LIVE, PSTART)
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.tid, TID)

    def test_反向对照_最小tid是后创建的线程时不许被选中(self):
        rows = [{"tid": 2424, "created": PSTART + 26000},
                {"tid": TID, "created": PSTART + 12},
                {"tid": 30000, "created": PSTART + 30000}]
        got = th.infer_main_thread(rows, PSTART)
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.tid, TID, "选最小 tid 会挑中 2424 —— 那条前提已被实测否证")

    def test_最早者比进程创建还早_不可信_拒绝认定(self):
        # 线程不可能早于自己的进程；真出现这种读数说明时间源不可信 ⇒ 偏差闸要拦住，
        # 而不是"反正它最早就选它"
        rows = [{"tid": 100, "created": PSTART - 50000},
                {"tid": 900, "created": PSTART + 1}]
        got = th.infer_main_thread(rows, PSTART)
        self.assertFalse(got.ok)
        self.assertEqual(got.code, th.CODE_DELTA_TOO_LARGE)
        self.assertEqual(got.tid, 0)

    def test_并列最早_拒绝认定(self):
        rows = [{"tid": 100, "created": PSTART + 10}, {"tid": 200, "created": PSTART + 10}]
        self.assertEqual(th.infer_main_thread(rows, PSTART).code, th.CODE_TIE)

    def test_与进程创建时间有微小逆序_照样认定(self):
        # 第二条信号（|Δ| 最近）已经从实现里删掉：它与「最早创建」在"线程不早于自己的
        # 进程"下数学等价，不构成独立互证。于是"两个线程同样接近进程创建时间"这种
        # 并列不再存在 —— 唯一剩下的并列是 created 逐位相同，由 test_并列最早 覆盖。
        # 这条用例钉的是**偏差闸按绝对值**：FILETIME 读数偶有 0.1 微秒级的先后倒挂，
        # 那是时钟粒度，不该被当成"看不清"而把正常进程全部拒掉。
        rows = [{"tid": 100, "created": PSTART + 1000}, {"tid": 200, "created": PSTART - 1000}]
        got = th.infer_main_thread(rows, PSTART)
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.tid, 200, "最早的那个（含微小逆序）才是主线程")

    def test_读不到线程创建时间_拒绝认定(self):
        rows = [{"tid": 100, "created": None}, {"tid": 200, "created": PSTART + 100}]
        self.assertEqual(th.infer_main_thread(rows, PSTART).code,
                         th.CODE_START_UNREADABLE)

    def test_读不到进程创建时间_也拒绝认定(self):
        got = th.infer_main_thread([{"tid": 100, "created": PSTART + 100}], None)
        self.assertEqual(got.code, th.CODE_START_UNREADABLE)

    def test_空表_不等于枚举失败(self):
        self.assertEqual(th.infer_main_thread([], PSTART).code, th.CODE_NO_THREADS)

    def test_命中但离进程创建太远_拒绝(self):
        rows = [{"tid": 100, "created": PSTART + 50000},
                {"tid": 200, "created": PSTART + 60000}]
        self.assertEqual(th.infer_main_thread(rows, PSTART).code,
                         th.CODE_DELTA_TOO_LARGE)

    def test_单线程进程_无需互证(self):
        got = th.infer_main_thread([{"tid": 77, "created": PSTART + 5}], PSTART)
        self.assertTrue(got.ok)
        self.assertEqual(got.tid, 77)

    def test_上限落在两个真实分布之间(self):
        # 本机实测：主线程偏差 0–30（100ns），第二名 2.0 毫秒起（=20000）
        self.assertLess(th.MAX_MAIN_DELTA_100NS, 20000,
                        "上限高过第二名就分不开主线程与次线程，这条线就成了装饰")
        self.assertGreater(th.MAX_MAIN_DELTA_100NS, 30,
                           "上限低于实测偏差会把正常进程全部拒掉")


class TestAccessMasksAndDefaults(unittest.TestCase):
    """掩码与默认值钉**实测结论**，不钉文档抄件。"""

    def test_读写掩码等于实测可用值(self):
        self.assertEqual(th.READ_ACCESS, 0x0800)
        self.assertEqual(th.CPU_SETS_ACCESS, 0x0C00)
        self.assertEqual(th.IDEAL_ACCESS, 0x0C60)

    def test_写掩码自带读回位(self):
        self.assertTrue(th.CPU_SETS_ACCESS & th.THREAD_QUERY_LIMITED_INFORMATION,
                        "只用 0x0400 是「能写不能读回」的盲写形状（本机实测）")

    def test_理想处理器默认关(self):
        sig = inspect.signature(th.pin_main_thread)
        self.assertIs(sig.parameters["set_ideal"].default, False,
                      "跨进程 SetThreadIdealProcessorEx 六次全 err=31 ⇒ 默认不许开")

    def test_受保护名单是必填参数(self):
        sig = inspect.signature(th.pin_main_thread)
        self.assertIs(sig.parameters["protected"].default, inspect._empty,
                      "给了默认值等于允许调用方漏掉这道硬闸")

    def test_真值来源不在产品代码里(self):
        """探针用 CPython 的 `threading.main_thread().native_id` 当真值，产品代码不许用它。

        扫全文会被 docstring 里对探针的说明误伤（那正是要留在文件里的事实），
        所以判据走 AST：既没有 `threading` 导入，也没有 `native_id` 属性访问。
        """
        tree = ast.parse(_read(THREADS_PY))
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        self.assertNotIn("threading", imports, "产品代码引 threading 就有可能拿自己当被测目标")
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertNotIn("native_id", attrs, "真值锚只属于探针与测试")


class TestReadThreeStates(unittest.TestCase):
    def test_未选择是空表不是读失败(self):
        fake = FakeK32(sets=(), required=0, first_ok=True)
        with _fake(fake):
            self.assertEqual(th.read_selected_cpu_sets(TID), [])

    def test_读不到是None不是空表(self):
        fake = FakeK32(sets=(), required=0, first_ok=False)
        with _fake(fake):
            self.assertIsNone(th.read_selected_cpu_sets(TID))

    def test_已设置要二次取量(self):
        fake = FakeK32(sets=[259, 256])
        with _fake(fake):
            self.assertEqual(th.read_selected_cpu_sets(TID), [256, 259])
            self.assertEqual(fake.reads, [(False, 0), (True, 2)])

    def test_句柄开不到就返回None(self):
        fake = FakeK32(open_ok=False)
        with _fake(fake):
            self.assertIsNone(th.read_selected_cpu_sets(TID))

    def test_理想处理器默认值不是未设置(self):
        fake = FakeK32(ideal=(0, 18))
        with _fake(fake):
            self.assertEqual(th.read_ideal_processor(TID), [0, 18],
                             "本机每个线程都读得到真实编号 ⇒ 恢复存原值，不是存清除")

    def test_任一项读不到整体为None(self):
        fake = FakeK32(ideal_read_ok=False)
        with _fake(fake):
            self.assertIsNone(th.read_thread(TID))

    def test_探测失败时一个字节都不试(self):
        fake = FakeK32()
        with _fake(fake, supported=(False, "本机没有这些导出")):
            self.assertIsNone(th.read_selected_cpu_sets(TID))
            self.assertIsNone(th.read_ideal_processor(TID))
            with self.assertRaises(ValueError):
                th.write_selected_cpu_sets(TID, [259])
            self.assertEqual(fake.writes, [])
            self.assertEqual(fake.reads, [])

    def test_线程创建时间三态(self):
        fake = FakeK32(created=TSTART)
        with _fake(fake):
            self.assertEqual(th.thread_created_time(TID), TSTART)
        broken = FakeK32(times_ok=False)
        with _fake(broken):
            self.assertIsNone(th.thread_created_time(TID))


class TestWriteShapes(unittest.TestCase):
    def test_清除只能传NULL零(self):
        fake = FakeK32(sets=[259])
        with _fake(fake):
            th.write_selected_cpu_sets(TID, [])
            self.assertEqual(fake.writes, [(False, 0)])

    def test_空集合与None同形(self):
        fake = FakeK32(sets=[259])
        with _fake(fake):
            th.write_selected_cpu_sets(TID, None)
            self.assertEqual(fake.writes, [(False, 0)])

    def test_非空时count必须等于缓冲长度(self):
        fake = FakeK32()
        with _fake(fake):
            th.write_selected_cpu_sets(TID, [260, 259, 259])
            self.assertEqual(fake.writes, [(True, 2)], "去重后 2 个标识 ⇒ count=2")
            self.assertEqual(fake.current, [259, 260])

    def test_理想处理器没有NULL分支(self):
        fake = FakeK32()
        with _fake(fake):
            th.write_ideal_processor(TID, 0, 3)
            self.assertEqual(fake.ideal_writes, [(True, True, 3)])
            for group, number in ((None, 3), (0, None), (0, "3")):
                with self.assertRaises(ValueError,
                                       msg=f"({group}, {number}) 不该被接受"):
                    th.write_ideal_processor(TID, group, number)
            self.assertEqual([w for w in fake.ideal_writes if not w[0]], [],
                             "SetThreadIdealProcessorEx(h, NULL, NULL) 是 access violation")

    def test_写失败抛OSError不是静默False(self):
        fake = FakeK32(set_ok=False)
        with _fake(fake):
            with self.assertRaises(OSError):
                th.write_selected_cpu_sets(TID, [259])

    def test_每次调用开自己的句柄并关掉(self):
        fake = FakeK32()
        with _fake(fake):
            th.write_selected_cpu_sets(TID, [259])
            self.assertEqual(fake.opens, [th.CPU_SETS_ACCESS])
            self.assertEqual(fake.closes, 1)


class TestPinRefusals(unittest.TestCase):
    """所有"不写"的路径：一条一个字节都不许漏出去。"""

    def _assert_no_write(self, fake):
        self.assertEqual(fake.writes, [])
        self.assertEqual(fake.ideal_writes, [])

    def test_读不回原值就不写(self):
        fake = FakeK32(ideal_read_ok=False)
        with _scope(fake):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_NO_READ_BACK)
            self.assertFalse(res.ok)
            self._assert_no_write(fake)
            self.assertEqual(th.tracked_threads(), [], "没写就不该留下任何记录")

    def test_受保护进程拒绝(self):
        fake = FakeK32()
        with _scope(fake, name="csrss.exe"):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_PROTECTED)
            self._assert_no_write(fake)

    def test_伪进程与自身在任何Win32之前拒绝(self):
        for pid in (0, 4, os.getpid()):
            res = th.pin_main_thread(pid, 3, protected=frozenset())
            self.assertFalse(res.ok, f"pid {pid} 不该被接受")
            self.assertEqual(res.extra.get("code"), th.CODE_PROTECTED)

    def test_跨处理器组整条关闭(self):
        fake = FakeK32()
        with _scope(fake, writable=(False, "跨 2 个处理器组")):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_CROSS_GROUP)
            self._assert_no_write(fake)

    def test_编号查不到标识就拒绝(self):
        fake = FakeK32()
        with _scope(fake, ids=None):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_NO_CPU_SET_ID)
            self._assert_no_write(fake)

    def test_枚举失败不等于没有线程(self):
        fake = FakeK32()
        with _scope(fake, live=None):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_ENUMERATE_FAILED)

    def test_认定不了时拒绝(self):
        fake = FakeK32()
        with _scope(fake, live=[{"tid": 100, "created": PSTART + 50000},
                                {"tid": 900, "created": PSTART + 200000}]):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_DELTA_TOO_LARGE)
            self._assert_no_write(fake)

    def test_快照落不了盘就不写(self):
        fake = FakeK32()
        with _scope(fake, save_ok=False):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_SNAPSHOT_UNSAVED)
            self._assert_no_write(fake)
            self.assertEqual(th.tracked_threads(), [])

    def test_导出缺失时连句柄都不开(self):
        fake = FakeK32()
        with _scope(fake, supported=(False, "没有导出")):
            res = _pin()
            self.assertEqual(res.extra.get("code"), th.CODE_EXPORTS_MISSING)
            self._assert_no_write(fake)
            self.assertEqual(fake.opens, [])

    def test_写入失败时丢弃快照并说明原值未动(self):
        fake = FakeK32(set_ok=False)
        with _scope(fake):
            res = _pin()
            self.assertEqual(res.extra.get("code"), "thread_write_selected_failed")
            self.assertEqual(th.tracked_threads(), [],
                             "一步都没写进去 ⇒ 记录失去意义，留着只会让下次撞上假原值")


class TestPinHappyPath(unittest.TestCase):
    def test_写完必须读回一致才算成功(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            res = _pin(target=3)
            self.assertTrue(res.ok, res.msg)
            self.assertEqual(fake.current, [259])
            self.assertEqual(fake.writes, [(True, 1)])
            self.assertEqual(fake.ideal_writes, [], "默认关：一步都不写")
            tracked = th.tracked_threads()
            self.assertEqual(len(tracked), 1)
            self.assertEqual(tracked[0]["phase"], "verified")
            self.assertIs(tracked[0]["ideal_written"], False)
            self.assertEqual(tracked[0]["key"], th.state_key(PID, PSTART, TID, TSTART))

    def test_重复钉同一线程实例拒绝且不覆盖原值(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin(target=3).ok)
            before = th.tracked_threads()[0]["before"]["selected"]
            again = _pin(target=4)
            self.assertFalse(again.ok)
            self.assertTrue(again.noop)
            self.assertEqual(again.extra.get("code"), th.CODE_ALREADY_PINNED)
            self.assertEqual(fake.writes, [(True, 1)], "第二次必须一个字节都不写")
            self.assertEqual(th.tracked_threads()[0]["before"]["selected"], before,
                             "原值被第二次覆盖后，恢复就回到「本工具改过的值」而不是真原值")

    def test_读回不符但回滚确认成功时不留记录(self):
        fake = FakeK32(sets=[])
        with _scope(fake), mock.patch.object(th, "read_selected_cpu_sets", return_value=[]):
            res = _pin(target=3)
            self.assertFalse(res.ok, "读不回期望值绝不能报成功")
            self.assertEqual(res.extra.get("code"), "read_back_mismatch")
            self.assertIn((False, 0), fake.writes, "回滚要把原值（空集合）写回去")
            self.assertEqual(th.tracked_threads(), [], "回滚已确认 ⇒ 不留记录")

    def test_回滚也确认不了时留recovery_required(self):
        fake = FakeK32(sets=[])
        reads = [{"selected": [], "ideal": [0, 18]}, None]   # 原值，然后回滚后读不到
        with _scope(fake), \
                mock.patch.object(th, "read_selected_cpu_sets", return_value=[]), \
                mock.patch.object(th, "read_thread", side_effect=reads):
            res = _pin(target=3)
            self.assertFalse(res.ok)
            self.assertEqual(res.extra.get("code"), "recovery_required")
            left = th.tracked_threads()
            self.assertEqual(len(left), 1, "确认不了的残留必须留在盘上，不许默默 forget")
            self.assertEqual(left[0]["phase"], "recovery_required")

    def test_显式开理想处理器时多一步写(self):
        fake = FakeK32(sets=[], ideal=(0, 18))
        with _scope(fake):
            res = _pin(target=3, set_ideal=True)
            self.assertTrue(res.ok, res.msg)
            self.assertEqual([w[2] for w in fake.ideal_writes], [3])
            self.assertIs(th.tracked_threads()[0]["ideal_written"], True)


class TestRestore(unittest.TestCase):
    def test_恢复写回原值并读回一致(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            back = th.restore_thread(PID)
            self.assertTrue(back.ok, back.msg)
            self.assertEqual(fake.writes[-1], (False, 0), "原值是空集合 ⇒ 清除（NULL,0）")
            self.assertEqual(th.tracked_threads(), [])

    def test_线程创建时间不符_一个字节都不写(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            writes_before = len(fake.writes)
            with mock.patch.object(th, "thread_created_time", return_value=TSTART + 999):
                back = th.restore_thread(PID)
            self.assertFalse(back.ok)
            self.assertEqual(back.extra.get("held"), 1)
            self.assertEqual(len(fake.writes), writes_before,
                             "tid 被复用后把旧原值写到新线程上 = 改坏别人的线程")
            self.assertEqual(th.tracked_threads()[0]["phase"], "recovery_required")

    def test_线程创建时间读不到也算不符(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            writes_before = len(fake.writes)
            with mock.patch.object(th, "thread_created_time", return_value=None):
                back = th.restore_thread(PID)
            self.assertEqual(len(fake.writes), writes_before)
            self.assertFalse(back.ok)

    def test_进程实例换了也不写(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            writes_before = len(fake.writes)
            with mock.patch.object(se, "_process_start_time", return_value=PSTART + 7):
                back = th.restore_thread(PID)
            self.assertEqual(len(fake.writes), writes_before)
            self.assertEqual(back.extra.get("held"), 1)

    def test_进程已退出时丢弃记录并说明理由(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            with mock.patch.object(se, "_process_start_time", return_value=None):
                back = th.restore_thread(PID)
            self.assertTrue(back.ok)
            self.assertIn("已退出", back.msg)
            self.assertEqual(th.tracked_threads(), [],
                             "线程钉随进程消失，留着只会等 pid 复用撞上它")

    def test_没写过理想处理器就不恢复它(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            th.restore_thread(PID)
            self.assertEqual(fake.ideal_writes, [],
                             "跨进程写不进去的一步（err=31），恢复时也不许拿原值去动线程")

    def test_开过理想处理器才恢复它(self):
        fake = FakeK32(sets=[], ideal=(0, 18))
        with _scope(fake):
            self.assertTrue(_pin(set_ideal=True).ok)
            th.restore_thread(PID)
            self.assertEqual(fake.ideal_writes[-1][2], 18, "开过就要写回原值 18")

    def test_恢复后读回不符时留restore_pending(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            with mock.patch.object(th, "read_thread", return_value=None):
                back = th.restore_thread(PID)
            self.assertFalse(back.ok)
            self.assertEqual(len(back.extra.get("failed")), 1)
            self.assertEqual(th.tracked_threads()[0]["phase"], "restore_pending")

    def test_恢复写入失败时留restore_pending(self):
        fake = FakeK32(sets=[])
        with _scope(fake):
            self.assertTrue(_pin().ok)
            fake.set_ok = False
            with mock.patch.object(th, "read_thread",
                                   return_value={"selected": [259], "ideal": [0, 18]}):
                back = th.restore_thread(PID)
            self.assertFalse(back.ok)
            self.assertEqual(th.tracked_threads()[0]["phase"], "restore_pending")

    def test_没有记录时是无操作而不是失败(self):
        fake = FakeK32()
        with _scope(fake):
            back = th.restore_thread(PID)
            self.assertTrue(back.ok)
            self.assertTrue(back.noop)
            self.assertEqual(fake.writes, [])


class TestPendingRecovery(unittest.TestCase):
    def test_三个未干净相都算待处理(self):
        key = th.state_key(PID, PSTART, TID, TSTART)
        with _temp_state():
            for phase in ("written", "restore_pending", "recovery_required"):
                th._save({key: {"pid": PID, "phase": phase, "ts": 1}})
                self.assertEqual(len(th.pending_recovery()), 1, phase)
            for phase in ("captured", "verified", "restored"):
                th._save({key: {"pid": PID, "phase": phase, "ts": 1}})
                self.assertEqual(th.pending_recovery(), [], phase)
            th._save({})
            self.assertEqual(th.pending_recovery(), [])


class TestDeclarationCentralized(unittest.TestCase):
    """签名只许在集中声明处出现；调用者一律先过探测闸。"""

    NAMES = ("OpenThread", "CloseHandle", "GetThreadTimes", "CreateToolhelp32Snapshot",
             "Thread32First", "Thread32Next", "GetThreadSelectedCpuSets",
             "SetThreadSelectedCpuSets", "GetThreadIdealProcessorEx",
             "SetThreadIdealProcessorEx")

    def _tree(self):
        return ast.parse(_read(THREADS_PY))

    def _declared_here(self, fn):
        out = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and node.targets \
                    and isinstance(node.targets[0], ast.Attribute):
                tgt = node.targets[0]
                if isinstance(tgt.value, ast.Attribute) and tgt.value.attr in self.NAMES \
                        and tgt.attr in ("argtypes", "restype"):
                    out.add(tgt.value.attr)
        return out

    def test_签名声明只在_declare_thread_api里(self):
        hits = {}
        for fn in ast.walk(self._tree()):
            if not isinstance(fn, ast.FunctionDef):
                continue
            names = self._declared_here(fn)
            if names:
                hits[fn.name] = names
        self.assertEqual(list(hits), ["_declare_thread_api"], f"声明散到别处：{hits}")
        # 断"覆盖"而不是断"行数"：CloseHandle 只贴 argtypes 不贴 restype，
        # 拿 2×名字数 当期望值会把一个正确的实现判成红
        missing = sorted(set(th.THREAD_EXPORTS) - hits["_declare_thread_api"])
        self.assertEqual(missing, [], f"这些导出没有集中声明，调用形状无人保证：{missing}")

    def test_调用线程API的函数都在探测声明这条路上(self):
        seen = []
        for fn in ast.walk(self._tree()):
            if not isinstance(fn, ast.FunctionDef):
                continue
            called = {n.func.attr for n in ast.walk(fn)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            used = called & set(self.NAMES)
            if not used:
                continue
            seen.append(fn.name)
            if fn.name == "_declare_thread_api":
                continue
            names = {n.func.id for n in ast.walk(fn)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            # 同一条纪律的两种合法走法：经唯一的句柄入口，或自己先把探测与声明走全
            via_open = "_open_thread" in names
            via_own = "api_supported" in names and "_declare_thread_api" in names
            self.assertTrue(via_open or via_own,
                            f"{fn.name} 直接碰 {sorted(used)}，既没走 _open_thread，"
                            f"也没自己走探测 + 集中声明")
        expected = sorted(["_open_thread", "thread_created_time", "list_threads",
                           "read_selected_cpu_sets", "read_ideal_processor",
                           "write_selected_cpu_sets", "write_ideal_processor"])
        # 分母按**函数名点名**而不是"至少 N 个"：本轮删掉 thread_label 之后，"至少 8 个"
        # 这种写法会因为数字变小而红，但换成"至少 7 个"就又永远绿了 —— 名字对上才抓得住
        # 覆盖面的任何变化（变大要人确认，变小一定红）
        self.assertEqual(sorted(seen), expected,
                         f"直接调用线程 API 的函数集合变了：{sorted(seen)} ≠ {expected}")

    def test_探测函数自己不碰任何写API(self):
        src = _read(THREADS_PY)
        head = src.split("def api_supported", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("SetThread", head, "探测就是探测，不许顺手写")


class TestAutoPathsStayClean(unittest.TestCase):
    """无人看管的路径永远不做线程级 —— 这条是硬约束，不是待办。"""

    def test_enforce不调用线程级(self):
        src = _read(ENFORCE_PY)
        for token in ("pin_main_thread", "threads.", "import threads"):
            self.assertNotIn(token, src,
                             f"自动轮询里出现了 {token}：线程级只许显式动作")

    def test_引擎不依赖线程模块(self):
        self.assertNotIn("from .threads import", _read(ENGINE_PY),
                         "engine 依赖 threads 会绕成环：线程级是独立执行面")

    def test_线程模块不依赖enforce(self):
        tree = ast.parse(_read(THREADS_PY))
        spots = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        spots |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse(any("enforce" in x for x in spots),
                         "名单由调用方显式传入，否则 protected 有了默认值就等于没闸")


if __name__ == "__main__":
    unittest.main(verbosity=2)
