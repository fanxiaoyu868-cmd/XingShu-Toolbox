# -*- coding: utf-8 -*-
"""线程级「主线程定核」（S4）：把进程的第一个线程钉到指定逻辑处理器。

为什么这比进程级绑核严一档
------------------------
进程亲和性给的是**允许集合**，内核仍可在集合内搬线程；线程级定核才有「这一核
基本只归它」的效果 —— 也才有把 UI 线程搬错、做出可听见的爆音/掉帧的风险。
所以三条闸都不许放宽：

1. **主线程由一条时间信号认定，另加两道独立于它的闸**（本机 7 个进程实测，真值取自
   CPython 自己的 ``threading.main_thread().native_id``，命中 **7/7**）：
   认定 = **创建时间唯一最早**的那个线程；两道闸 = ①并列最早 ⇒ 拒（``main_thread_tie``），
   ②最早者离进程创建时间超过 :data:`MAX_MAIN_DELTA_100NS` ⇒ 拒
   （``main_thread_delta_too_large``）。
   ⚠ 计划原本要求「两个独立信号互证」（①最小 tid ②最早创建时间）。实测把第一条**否证**了：
   tid 是系统范围内循环复用的槽号，7 个进程里最小 tid 只命中 3 个。而备用的第二条
   （创建时间离进程创建时间最近）在"任何线程都不早于自己的进程"这个前提下**与第一条
   数学等价**，不构成独立证据 —— 留着它只会让"两信号一致"这句话显得比实际强。
   所以这里改成：一条信号 + 唯一性 + 偏差上限，并且把"最坏后果"交给使用方式兜
   （只做显式动作、不进任何无人看管的路径，见下面「与自动路径的关系」）。
   ``GetThreadDescription`` **整条不进产品**：本机实测 CPython 的调用返回非零 HRESULT 且
   字符串为空，网络游戏里大多也是空串 —— 一个在这两类目标上都拿不到内容的文案，
   不值得为它引入一个没实测过的 ``LocalFree(c_wchar_p)`` 调用形状。
2. **四元键** ``(pid, 进程创建时间, tid, 线程创建时间)``（唯一口径 :func:`state_key`）。
   tid 比 pid 更容易被复用，少任何一项都不写；恢复前重读线程创建时间，
   不等 ⇒ 置 ``recovery_required`` 而不写。
3. **无读回即无写**：读不回原值就拒绝改动（沿用 :func:`engine.affinity_writable` 的口径）。

本机实测（2026-10-14，全部量在**探针进程自己的线程**上，没碰任何用户进程）
------------------------------------------------------------------------
访问位矩阵 —— 每个掩码**各起一个新进程**量的。第一版在同一进程里连着试，后一行的
「基线」已被前一行的写入改过，于是把「命中」读成了假绿（这条不是风格问题：
``QUERY_INFORMATION`` 那一行原本会显示"命中"，而它其实是上一行写的）：

===========================  ==================  ====================  ========  ==========
掩码                          读 selected sets   写 selected sets      读 ideal   写 ideal
===========================  ==================  ====================  ========  ==========
``0x0800`` QUERY_LIMITED      OK                 **拒绝 err=5**        OK        拒绝 err=5
``0x0400`` SET_LIMITED        **拒绝**            OK                  **拒绝**   —
``0x0C00`` QUERY|SET_LIMITED  OK                 OK                  拒绝        —
``0x0020`` SET_INFORMATION    拒绝               OK                  **拒绝**    OK(读不回)
``0x0060`` SET|QUERY_INFO     OK                 拒绝                  OK         OK
``0x0C60`` 全部               OK                 OK                    OK         OK
===========================  ==================  ====================  ========  ==========

⇒ ``0x0400`` 那一行就是「能写不能读回」的形状：**只用 SET_LIMITED 的实现是盲写**。
所以写集合用 :data:`CPU_SETS_ACCESS`、写理想处理器用 :data:`IDEAL_ACCESS`，两者都自带读回位。

另外四条实测事实直接写进了下面的代码：

* ``SetThreadIdealProcessorEx(h, NULL, NULL)`` = **access violation**（本任务第四次把进程
  打死）。它不像 ``SetProcessDefaultCpuSets`` 那样把 NULL 当「清除」⇒ 这里没有传 None 的分支。
* ``SetThreadSelectedCpuSets(h, NULL, 0)`` 清除**可以**（读回 ``[]``）；但 ``(NULL, 非零 count)``
  在进程级那对 API 上是崩溃形状 ⇒ 清除统一走 (NULL, 0)，由判据钉住调用形状。
* 线程默认状态：selected CPU Sets 是 ``[]``（未选择），而 **ideal processor 不是「未设置」** ——
  本机每个线程都读得到真实编号（同一次开机里见过 (0,2) 与 (0,18)）⇒ 恢复必须存**原值**，
  不能存「清除」。
* ⚠ **``SetThreadIdealProcessorEx`` 在跨进程线程上不可用**：对子进程的主线程，
  访问位 ``0x0C60`` / ``0x0060`` / ``0x1FFFFF`` 三种掩码 × 写集合前后两种顺序，
  **六次全部 ``ok=False`` err=31**（ERROR_GEN_FAILURE），而同一个句柄上
  ``SetThreadSelectedCpuSets`` 每次都成功。本工具的目标进程永远是"别的进程"
  ⇒ 理想处理器这一步**默认关**（``set_ideal=False``），只作为"钉自己进程 / 将来
  Windows 给了出口"的可选步保留。不是"先写着、失败就算了"：它写不进去，
  却会在快照里留一条永远恢复不了的原值。
* API 返回成功时 ``GetLastError()`` 仍是上一次的残值（实测读到 122 / 5）⇒ 只在失败分支取错误码。
* ``THREADENTRY32`` 必须带 ``tpDeltaPri``（本机 ``sizeof=28``）。按 24 字节声明时
  ``Thread32First`` 照样返回成功、能枚举到 2376 条，但 ``th32OwnerProcessID`` 对不上号
  ⇒ 本进程筛出 0 条。**这是假空，不是真的没有线程**（ISS-059 那一族）。

与自动路径的关系
--------------
本模块**不进** ``enforce.tick``、不进 gamesession、不进场景档：无人看管的路径不做线程级。
唯一入口是界面/CLI 的显式动作（S6 接线，在那之前 ISS-172 保持 open）。
跨处理器组的机器整条关闭 —— 走 :func:`engine.affinity_writable` 那一份判定，不另写第二份。
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass

from ...core import paths
from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger
from ...core.result import Result
from . import engine

logger = get_logger()

_STATE_DIR = paths.app_data_dir()
_STATE_PATH = os.path.join(_STATE_DIR, "sched_thread_state.json")

#: 访问位（数值取自微软文档，**能不能用取自上面的实测矩阵**）
THREAD_QUERY_INFORMATION = 0x0040
THREAD_SET_INFORMATION = 0x0020
THREAD_QUERY_LIMITED_INFORMATION = 0x0800
THREAD_SET_LIMITED_INFORMATION = 0x0400

#: 只读：两项读都过（实测）
READ_ACCESS = THREAD_QUERY_LIMITED_INFORMATION
#: 写线程 CPU Set 集合，并保留读回位（实测唯一"写得进又读得回"的最小掩码）
CPU_SETS_ACCESS = THREAD_QUERY_LIMITED_INFORMATION | THREAD_SET_LIMITED_INFORMATION
#: 写理想处理器，并保留两项读回位（``THREAD_SET_INFORMATION`` 是必需的那一位）
IDEAL_ACCESS = (CPU_SETS_ACCESS | THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION)

_TH32CS_SNAPTHREAD = 0x00000004

#: 本模块要的 kernel32 导出。缺任何一个 ⇒ 整条功能拒绝，而不是"能写的那半先写着"。
THREAD_EXPORTS = (
    "OpenThread", "CloseHandle", "GetThreadTimes", "CreateToolhelp32Snapshot",
    "Thread32First", "Thread32Next", "GetThreadSelectedCpuSets",
    "SetThreadSelectedCpuSets", "GetThreadIdealProcessorEx",
    "SetThreadIdealProcessorEx",
)

#: 认定主线程时允许的最大偏差（100ns 单位）。本机 7 个进程的实测分布：
#: 命中线程离进程创建时间 **0–30**（不到 3 微秒），第二名 **2.0 毫秒**起
#: —— 差三个数量级，所以 1 毫秒这条线既宽松又能把"进程一启动就大量建线程/被注入"
#: 那种看不清的情况挑出来。**超过就拒绝**，而不是挑一个最像的。
MAX_MAIN_DELTA_100NS = 10000

CODE_EXPORTS_MISSING = "thread_exports_missing"
CODE_PROTECTED = "protected_process"
CODE_ENUMERATE_FAILED = "thread_enumerate_failed"
CODE_NO_THREADS = "no_threads"
CODE_START_UNREADABLE = "thread_start_unreadable"
CODE_TIE = "main_thread_tie"
CODE_DELTA_TOO_LARGE = "main_thread_delta_too_large"
CODE_CROSS_GROUP = "cross_group"
CODE_NO_CPU_SET_ID = "no_cpu_set_id"
CODE_NO_READ_BACK = "thread_read_back_unavailable"
CODE_SNAPSHOT_UNSAVED = "snapshot_unsaved"
CODE_ALREADY_PINNED = "already_pinned"


class _ProcessorNumber(ctypes.Structure):
    _fields_ = [("Group", ctypes.c_ushort),
                ("Number", ctypes.c_ubyte),
                ("Reserved", ctypes.c_ubyte)]


class _ThreadEntry32(ctypes.Structure):
    """``THREADENTRY32``。**必须带 tpDeltaPri**：漏了它 sizeof=24，枚举"成功"但
    读出来的 owner pid 全是错的 ⇒ 本进程一个线程都筛不到（实测踩过一次）。"""

    _fields_ = [("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD),
                ("tpBasePri", ctypes.c_long),
                ("tpDeltaPri", ctypes.c_long),
                ("dwFlags", wintypes.DWORD)]


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _declare_thread_api(k32) -> None:
    """线程级 API 的签名**集中声明在这一处**（与 ``engine._declare_cpusets`` 同一条纪律）。

    本任务四次解释器崩溃全部来自"猜签名"，所以判据钉两件事：这些名字的 ``argtypes`` /
    ``restype`` 只许出现在本函数里；任何调用这些 API 的函数都必须先经
    :func:`api_supported` 与 :func:`_open_thread`（或本函数）这条路。
    """
    k32.OpenThread.restype = wintypes.HANDLE
    k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.GetThreadTimes.restype = wintypes.BOOL
    k32.GetThreadTimes.argtypes = [wintypes.HANDLE] + [
        ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Thread32First.restype = wintypes.BOOL
    k32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    k32.Thread32Next.restype = wintypes.BOOL
    k32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    k32.GetThreadSelectedCpuSets.restype = wintypes.BOOL
    k32.GetThreadSelectedCpuSets.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG)]
    k32.SetThreadSelectedCpuSets.restype = wintypes.BOOL
    k32.SetThreadSelectedCpuSets.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
    k32.GetThreadIdealProcessorEx.restype = wintypes.BOOL
    k32.GetThreadIdealProcessorEx.argtypes = [wintypes.HANDLE,
                                              ctypes.POINTER(_ProcessorNumber)]
    k32.SetThreadIdealProcessorEx.restype = wintypes.BOOL
    k32.SetThreadIdealProcessorEx.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_ProcessorNumber),
        ctypes.POINTER(_ProcessorNumber)]


def api_supported() -> tuple[bool, str]:
    """这批导出在不在。**探测不到就一个字节都不试**（同 ``engine.cpusets_supported``）。"""
    k32 = _kernel32()
    missing = [n for n in THREAD_EXPORTS if getattr(k32, n, None) is None]
    if missing:
        return False, (f"本机 kernel32 缺少线程级调度所需导出：{missing}"
                       f"（线程级定核需要 Win10 1703+）；进程级绑核、优先级、I/O、"
                       f"内存四项不受影响")
    return True, ""


def _open_thread(tid: int, access: int = READ_ACCESS):
    """开线程句柄的**唯一入口**：先探导出、再集中声明签名，然后才调用。"""
    ok, why = api_supported()
    if not ok:
        raise ValueError(why)
    k32 = _kernel32()
    _declare_thread_api(k32)
    handle = k32.OpenThread(access, False, int(tid))
    if not handle:
        raise OSError(ctypes.get_last_error(),
                      f"无法打开线程 {tid}（访问位 0x{access:04X}；"
                      f"别人的/提权的线程需要管理员）")
    return k32, handle


def thread_created_time(tid: int) -> int | None:
    """线程创建时间（FILETIME 原值，100ns 刻度）。读不到给 **None**，不假报 0。"""
    try:
        k32, handle = _open_thread(tid)
    except (OSError, ValueError):
        return None
    try:
        creation = wintypes.FILETIME()
        others = [wintypes.FILETIME() for _ in range(3)]
        if not k32.GetThreadTimes(handle, ctypes.byref(creation), *[ctypes.byref(o) for o in others]):
            return None
        return (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
    finally:
        k32.CloseHandle(handle)


def list_threads(pid: int) -> list[dict] | None:
    """枚举该进程的线程：``[{"tid", "created"}]``。

    三态分清：``None`` = **枚举失败**（快照被拦、导出缺失），``[]`` = 这进程真的没有线程，
    单项 ``created=None`` = 那个线程的创建时间读不到。把 ``None`` 折成 ``[]`` 会让
    "读不到"演成"没有线程"（ISS-059 那一族，本模块的判据专门钉它）。
    """
    ok, _why = api_supported()
    if not ok:
        return None
    k32 = _kernel32()
    _declare_thread_api(k32)
    snapshot = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return None
    rows: list[dict] = []
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        got = k32.Thread32First(snapshot, ctypes.byref(entry))
        guard = 0
        while got and guard < 1_000_000:
            guard += 1
            if int(entry.th32OwnerProcessID) == int(pid):
                tid = int(entry.th32ThreadID)
                rows.append({"tid": tid, "created": thread_created_time(tid)})
            got = k32.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return rows


@dataclass(frozen=True)
class MainGuess:
    """主线程认定的结论。

    用 dataclass 而不是 `{"ok": ...}` 字面量：契约棘轮 R2/R2b 就在数手写的 ok 结果字典
    （本模块一次返回七个，会当场把两条基线顶高七个），而编译器那层的 `Compiled`
    也是同样的形状。
    """

    ok: bool
    code: str = ""
    tid: int = 0
    reasons: tuple[str, ...] = ()


def infer_main_thread(threads: list[dict], process_start: int | None) -> MainGuess:
    """认定主线程：**创建时间唯一最早**的那个线程，另加两道独立于排序的闸 ——
    **纯函数，不碰 Win32**（换机器都能测）。

    返回 :class:`MainGuess`。四种情况一律不认定，调用方据此**一个字节都不写**：
    根本没有线程（``no_threads``）、读不到创建时间（``thread_start_unreadable``）、
    并列最早（``main_thread_tie``）、最早者离进程创建时间超过
    :data:`MAX_MAIN_DELTA_100NS`（``main_thread_delta_too_large``）。

    偏差上限为什么算"独立的一道闸"：它检查的不是排序，而是**这个最早者离进程启动
    有多远**。本机实测主线程偏差 0–30（100ns）而第二名 2.0 毫秒起 —— 一旦快照漏看了
    线程、或进程启动即大量建线程，最早者仍然唯一，但偏差会跳出来，此时拒绝而不是猜。
    """
    if not threads:
        return MainGuess(ok=False, code=CODE_NO_THREADS,
                         reasons=("没有可判定的线程（注意：枚举失败与真的没有线程是两种答案，"
                                  "调用方给的是空表才走到这里）",))
    keyed: list[tuple[int, int]] = []
    missing: list[int] = []
    for item in threads:
        tid = int(item["tid"])
        created = item.get("created")
        if isinstance(created, bool) or not isinstance(created, int):
            missing.append(tid)
            continue
        keyed.append((created, tid))
    if missing or len(keyed) != len(threads):
        return MainGuess(
            ok=False, code=CODE_START_UNREADABLE,
            reasons=(f"{len(missing)} 个线程读不到创建时间：{sorted(missing)}；"
                     f"认定与四元键都缺这一项，拒绝",))
    if isinstance(process_start, bool) or not isinstance(process_start, int):
        return MainGuess(
            ok=False, code=CODE_START_UNREADABLE,
            reasons=("进程创建时间读不到：偏差上限这道闸与四元键都无从建立",))
    if len(threads) == 1:
        # 只有一个线程时没有可歧义的对象：主线程一定还活着（它退出=进程退出）
        return MainGuess(ok=True, tid=keyed[0][1],
                         reasons=(f"进程只有一个线程 {keyed[0][1]}，无需排序互证",))

    earliest = sorted(keyed)
    a_tid = earliest[0][1]
    if earliest[1][0] == earliest[0][0]:
        return MainGuess(ok=False, code=CODE_TIE,
                         reasons=("不止一个线程并列「创建时间最早」，挑谁都是猜",))
    delta = earliest[0][0] - process_start
    if abs(delta) > MAX_MAIN_DELTA_100NS:
        return MainGuess(
            ok=False, code=CODE_DELTA_TOO_LARGE,
            reasons=(f"最早的线程比进程创建时间还差 {delta / 10000.0:.3f} 毫秒，"
                     f"超出 {MAX_MAIN_DELTA_100NS / 10000.0:.1f} 毫秒上限："
                     f"本机实测主线程是 0–0.003 毫秒，第二名 2 毫秒起",))
    return MainGuess(ok=True, tid=a_tid,
                     reasons=(f"创建时间唯一最早的是 tid {a_tid}，"
                              f"且只比进程创建时间晚 {delta / 10000.0:.3f} 毫秒",))


def read_selected_cpu_sets(tid: int) -> list[int] | None:
    """线程已选 CPU Set 集合：``None`` 读不到、``[]`` 未选择、``[ids]`` 已钉。"""
    try:
        k32, handle = _open_thread(tid)
    except (OSError, ValueError):
        return None
    try:
        need = wintypes.ULONG(0)
        first = k32.GetThreadSelectedCpuSets(handle, None, 0, ctypes.byref(need))
        if need.value == 0:
            return [] if first else None
        count = int(need.value)
        buf = (wintypes.ULONG * count)()
        got = wintypes.ULONG(0)
        if not k32.GetThreadSelectedCpuSets(handle, buf, count, ctypes.byref(got)):
            return None
        return sorted(int(v) for v in buf[:got.value])
    finally:
        k32.CloseHandle(handle)


def read_ideal_processor(tid: int) -> list[int] | None:
    """线程的理想处理器 ``[group, number]``。读不到给 None。

    注意默认值**不是**"未设置"：本机每个线程都读得到真实编号 ⇒ 恢复要写回原值。
    """
    try:
        k32, handle = _open_thread(tid)
    except (OSError, ValueError):
        return None
    try:
        value = _ProcessorNumber()
        if not k32.GetThreadIdealProcessorEx(handle, ctypes.byref(value)):
            return None
        return [int(value.Group), int(value.Number)]
    finally:
        k32.CloseHandle(handle)


def read_thread(tid: int) -> dict | None:
    """一次读齐两项原值。任一项读不到 ⇒ 整个返回 None（**无读回即无写**）。"""
    selected = read_selected_cpu_sets(tid)
    ideal = read_ideal_processor(tid)
    if selected is None or ideal is None:
        return None
    return {"selected": selected, "ideal": ideal}


def write_selected_cpu_sets(tid: int, ids: list[int]) -> None:
    """写线程 CPU Set 集合。空集合 = 清除（走 (NULL, 0)，见模块 docstring）。"""
    values = sorted({int(i) for i in (ids or [])})
    k32, handle = _open_thread(tid, CPU_SETS_ACCESS)
    try:
        if not values:
            if not k32.SetThreadSelectedCpuSets(handle, None, 0):
                raise OSError(ctypes.get_last_error(), "清除线程 CPU Set 集合失败")
            return
        buf = (wintypes.ULONG * len(values))(*values)
        if not k32.SetThreadSelectedCpuSets(handle, buf, len(values)):
            raise OSError(ctypes.get_last_error(),
                          f"设置线程 CPU Set 集合失败（{len(values)} 个标识）")
    finally:
        k32.CloseHandle(handle)


def write_ideal_processor(tid: int, group: int, number: int) -> None:
    """写理想处理器。**没有 None 分支**：``SetThreadIdealProcessorEx(h, NULL, NULL)``
    在本机是 access violation（进程当场没了），而它需要的 ``THREAD_SET_INFORMATION``
    比 CPU Sets 那对 API 更宽 ⇒ 别人的/提权的线程可能开不到句柄，那是要如实拒绝的失败。
    """
    if not (isinstance(group, int) and isinstance(number, int)):
        raise ValueError(f"理想处理器必须是 (group, number) 两个整数，给的是 {group!r}/{number!r}")
    k32, handle = _open_thread(tid, IDEAL_ACCESS)
    try:
        want = _ProcessorNumber(Group=group, Number=number, Reserved=0)
        prev = _ProcessorNumber()
        if not k32.SetThreadIdealProcessorEx(handle, ctypes.byref(want), ctypes.byref(prev)):
            raise OSError(ctypes.get_last_error(),
                          f"设置线程理想处理器失败（group {group} / number {number}）")
    finally:
        k32.CloseHandle(handle)


# ---------------------------------------------------------------- 四元键与快照

def state_key(pid: int, process_start: int, tid: int, thread_start: int) -> str:
    """``(pid, 进程创建时间, tid, 线程创建时间)`` 的**唯一**拼法。

    任何一项缺失或类型不对 ⇒ 抛 ``ValueError``，不返回一个"看起来能用"的短键 ——
    短键就是 pid/tid 复用事故的门（ISS-090 在线程这一层更严重，因为 tid 复用更快）。
    """
    for label, value in (("pid", pid), ("进程创建时间", process_start),
                         ("tid", tid), ("线程创建时间", thread_start)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"四元键缺少 {label}（给的是 {value!r}）")
    return f"{pid}@{process_start:016x}@{tid}@{thread_start:016x}"


def _load() -> dict:
    data = load_json(_STATE_PATH, {})
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> bool:
    os.makedirs(_STATE_DIR, exist_ok=True)
    return save_json_safe(_STATE_PATH, data)


def tracked_threads() -> list[dict]:
    """所有被本工具钉过的主线程（条目可能已随进程退出失效，由面板核对）。"""
    out = []
    for key, entry in _load().items():
        if isinstance(entry, dict):
            item = dict(entry)
            item["key"] = key
            out.append(item)
    return sorted(out, key=lambda x: -int(x.get("ts") or 0))


def pending_recovery() -> list[dict]:
    """盘上还挂着"改动可能仍在生效"的条目 —— 启动期扫描用（S5.4 的先恢复再新写）。"""
    return [t for t in tracked_threads()
            if t.get("phase") in ("written", "restore_pending", "recovery_required")]


def prune_dead_threads(processes: list[dict] | None = None) -> dict:
    """删掉"进程已经不在了"的线程快照条目（调用者是核心调度台的「清理已退出」）。

    为什么必须有：线程钉随进程一起消失，进程死了以后那条记录**永远不会再有用**，
    却还占着清单、并在 pid 复用那天撞上一个无辜的进程。`restore_thread()` 只在有人
    点名某个 pid 时才顺手清它自己那几条，没人点名的就只增不减 —— 引擎那边同一个病
    记过 ISS-091，新存储不许再犯（ISS-175 随本函数与其调用者一起关闭）。

    三态口径**沿用** :data:`engine.MIN_PLAUSIBLE_PROCESS_COUNT`，不在这里另写一个数字：
    枚举条数低于下限说明枚举本身不可信，那时"进程不在列表里"不等于"进程不在了"。
    """
    if processes is None:
        try:
            processes = engine.list_processes(include_idle=True)
        except OSError as exc:
            return {"deleted": 0, "kept": len(tracked_threads()),
                    "reason": f"进程枚举失败，一条都不删：{exc}"}
    rows = processes or []
    if len(rows) < engine.MIN_PLAUSIBLE_PROCESS_COUNT:
        return {"deleted": 0, "kept": len(tracked_threads()),
                "reason": f"本次只枚举到 {len(rows)} 个进程，低于可信下限 "
                          f"{engine.MIN_PLAUSIBLE_PROCESS_COUNT}，不据此删除任何记录"}
    alive = {int(p.get("pid") or 0) for p in rows}
    data = _load()
    doomed = [k for k, v in data.items()
              if isinstance(v, dict) and int(v.get("pid") or 0) not in alive]
    if not doomed:
        return {"deleted": 0, "kept": len(data), "reason": ""}
    for key in doomed:
        data.pop(key, None)
    if not _save(data):
        return {"deleted": 0, "kept": len(tracked_threads()),
                "reason": "清理写盘失败，记录原样保留"}
    return {"deleted": len(doomed), "kept": len(data), "reason": ""}


def forget_thread(key: str) -> None:
    data = _load()
    if key in data:
        data.pop(key, None)
        _save(data)


def _entry_for(data: dict, key: str, entry: dict) -> dict:
    data[key] = entry
    return data


# ---------------------------------------------------------------- 主流程

def pin_main_thread(pid: int, logical: int, *, protected,
                    threads: list[dict] | None = None,
                    set_ideal: bool = False) -> Result:
    """把进程主线程钉到 ``logical`` 这个逻辑处理器。

    ``protected`` 是**必填**的受保护进程名单（调用方传 ``enforce.PROTECTED``）：
    钉 ``csrss.exe`` 这类线程会把机器做成可听见的卡顿，所以这里不给默认值 ——
    漏传是 TypeError，不是"顺便全都能钉"。

    ``set_ideal`` 默认 **False**，理由在模块 docstring 的实测段：跨进程线程上
    ``SetThreadIdealProcessorEx`` 六种组合全部 err=31，写不进去的一步不该开。
    """
    if int(pid) in (0, 4) or int(pid) == os.getpid():
        return Result(ok=False, msg=f"拒绝钉进程 {pid}（伪进程或本工具自己）",
                      extra={"code": CODE_PROTECTED})
    ok, why = api_supported()
    if not ok:
        return Result(ok=False, msg=why, extra={"code": CODE_EXPORTS_MISSING})

    name = str(engine._process_name(pid) or "")
    lowered = {str(x).lower() for x in protected}
    if name.lower() in lowered:
        return Result(ok=False,
                      msg=f"{name} 在受保护名单里：线程级定核会牵动桌面/输入链路，拒绝",
                      extra={"code": CODE_PROTECTED, "name": name})

    if threads is None:
        threads = engine.cpu_threads()
    can, why = engine.affinity_writable(threads)
    if not can:
        return Result(ok=False, msg=why, extra={"code": CODE_CROSS_GROUP})

    ids = engine.cpusets_of_selection(threads, [int(logical)])
    if not ids:
        return Result(ok=False,
                      msg=f"逻辑处理器 {logical} 在本机 CPU Set 表里查不到标识，拒绝",
                      extra={"code": CODE_NO_CPU_SET_ID})
    here = {t["logical"]: t for t in threads}
    group = int(here[int(logical)]["group"])

    live = list_threads(pid)
    if live is None:
        return Result(ok=False,
                      msg="线程枚举失败（快照被拦或导出缺失）——不是「这个进程没有线程」，"
                          "拒绝在看不清的状态上写",
                      extra={"code": CODE_ENUMERATE_FAILED})
    process_start = engine._process_start_time(pid)
    guess = infer_main_thread(live, process_start)
    reasons = list(guess.reasons)
    if not guess.ok:
        candidates = sorted({int(t["tid"]) for t in live})[:8]
        return Result(ok=False, msg="；".join(reasons),
                      extra={"code": guess.code, "reasons": reasons,
                             "candidate_tids": candidates})
    tid = int(guess.tid)
    thread_start = next((t.get("created") for t in live if int(t["tid"]) == tid), None)
    try:
        key = state_key(int(pid), process_start, tid, thread_start)
    except ValueError as exc:
        return Result(ok=False, msg=f"四元键不完整：{exc}",
                      extra={"code": CODE_START_UNREADABLE})

    data = _load()
    old = data.get(key)
    if isinstance(old, dict) and old.get("phase") in ("written", "verified",
                                                      "restore_pending",
                                                      "recovery_required"):
        return Result(ok=False, noop=True,
                      msg=f"这个线程实例（tid {tid}）已经被本工具钉到 "
                          f"{old.get('logical')}，不重复写；先用「恢复」撤销再改",
                      extra={"code": CODE_ALREADY_PINNED, "key": key})

    before = read_thread(tid)
    if before is None:
        return Result(ok=False,
                      msg=f"线程 {tid} 的原值读不回来（selected CPU Sets 或理想处理器"
                          f"任一项）——无读回即无写，拒绝改动",
                      extra={"code": CODE_NO_READ_BACK, "tid": tid})

    entry = {"pid": int(pid), "name": name, "start": int(process_start),
             "tid": tid, "thread_start": int(thread_start),
             "logical": int(logical), "group": group, "cpu_set_ids": list(ids),
             "before": {"selected": before["selected"], "ideal": before["ideal"]},
             "ideal_written": bool(set_ideal),
             "phase": "captured", "ts": int(time.time()), "reasons": reasons}
    if not _save(_entry_for(data, key, entry)):
        return Result(ok=False,
                      msg="改动前快照没能落盘：没有快照就没有恢复，拒绝写线程",
                      extra={"code": CODE_SNAPSHOT_UNSAVED, "key": key})

    problems: list[str] = []
    try:
        write_selected_cpu_sets(tid, ids)
    except OSError as exc:
        forget_thread(key)
        return Result(ok=False,
                      msg=f"线程 {tid} 写 CPU Set 集合失败：{exc}（原值未改动，快照已丢弃）",
                      extra={"code": "thread_write_selected_failed", "key": key})
    entry["phase"] = "written"
    _save(_entry_for(data, key, entry))

    if set_ideal:
        try:
            write_ideal_processor(tid, group, int(logical))
        except OSError as exc:
            # 这一位需要 THREAD_SET_INFORMATION，比 CPU Sets 宽 ⇒ 可能开不到句柄。
            # 只拒这一步，不把整批掀掉（集合那一步已经写成功并且可单独恢复）。
            problems.append(f"理想处理器未设置（{exc}）；线程 CPU Set 集合已写入并可单独恢复")
        except ValueError as exc:
            problems.append(f"理想处理器这一步跳过：{exc}")

    after_selected = read_selected_cpu_sets(tid)
    after_ideal = read_ideal_processor(tid) if set_ideal else None
    matched = after_selected == sorted(ids)
    if set_ideal and not problems:
        matched = matched and after_ideal == [group, int(logical)]

    if matched:
        entry["phase"] = "verified"
        entry["problems"] = problems
        _save(_entry_for(data, key, entry))
        extra = {"key": key, "tid": tid, "logical": int(logical),
                 "cpu_set_ids": list(ids), "ideal": after_ideal,
                 "reasons": reasons + problems}
        return Result(ok=True,
                      msg=f"主线程 {tid} 已钉到逻辑处理器 {logical}（CPU Set {ids[0]}），"
                          f"读回一致" + (f"；{len(problems)} 步降级" if problems else ""),
                      extra=extra)

    # 写后读回不符 ⇒ 逆序回到原值，回不去就留 recovery_required 大声报出来
    rollback_ok = True
    try:
        if set_ideal and isinstance(before["ideal"], list) and len(before["ideal"]) == 2:
            write_ideal_processor(tid, int(before["ideal"][0]), int(before["ideal"][1]))
        write_selected_cpu_sets(tid, before["selected"])
    except (OSError, ValueError) as exc:
        rollback_ok = False
        problems.append(f"回滚写入失败：{exc}")
    checked = read_thread(tid)
    restored = checked is not None and checked["selected"] == before["selected"] \
        and (not set_ideal or checked["ideal"] == before["ideal"])
    if rollback_ok and restored:
        forget_thread(key)
        return Result(ok=False,
                      msg=f"写后读回不符（期望 selected={sorted(ids)}，读到 {after_selected}）；"
                          f"已回滚到原值并复核一致，快照已丢弃",
                      extra={"code": "read_back_mismatch", "tid": tid,
                             "expected": sorted(ids), "actual": after_ideal,
                             "reasons": problems})
    entry["phase"] = "recovery_required"
    entry["problems"] = problems
    _save(_entry_for(data, key, entry))
    return Result(ok=False,
                  msg=f"写后读回不符且**没能确认回滚成功**：条目 {key} 留在盘上标为 "
                      f"recovery_required，请点「恢复」或在退出前核对（这不是"
                      f"「已经恢复」，两回事）",
                  extra={"code": "recovery_required", "key": key, "tid": tid,
                         "reasons": problems})


def restore_thread(pid: int) -> Result:
    """把该进程被本工具钉过的主线程恢复成**改动前原值**。

    恢复前重读四元键：进程创建时间或线程创建时间对不上 ⇒ 一个字节都不写，
    留 ``recovery_required``（tid 复用后写下去就是往别人的线程上写原值）。
    """
    data = _load()
    keys = [k for k, v in data.items()
            if isinstance(v, dict) and int(v.get("pid") or 0) == int(pid)]
    if not keys:
        return Result(ok=True, noop=True,
                      msg=f"进程 {pid} 没有线程级定核记录（未改动或已恢复）")

    process_start = engine._process_start_time(int(pid))
    if process_start is None:
        # 进程已经不在了：线程钉随进程消失，记录失去意义 —— 但要说清为什么可以丢
        for key in keys:
            forget_thread(key)
        return Result(ok=True,
                      msg=f"进程 {pid} 已退出，线程级定核随它一起消失，"
                          f"清掉 {len(keys)} 条记录（无需恢复）")

    done, kept, failed = 0, 0, []
    for key in keys:
        entry = data[key]
        tid = int(entry.get("tid") or 0)
        if int(entry.get("start") or -1) != int(process_start):
            entry["phase"] = "recovery_required"
            entry["problems"] = ["进程实例已更换（创建时间不符），原线程早已不存在，"
                                 "不往现在这个实例上写任何值"]
            _save(_entry_for(data, key, entry))
            kept += 1
            continue
        thread_start = thread_created_time(tid)
        if thread_start is None or int(thread_start) != int(entry.get("thread_start") or -1):
            entry["phase"] = "recovery_required"
            entry["problems"] = [f"线程 {tid} 的创建时间对不上（记录 "
                                 f"{entry.get('thread_start')}，现在 {thread_start}）"
                                 f"⇒ 这个 tid 已被复用，不写"]
            _save(_entry_for(data, key, entry))
            kept += 1
            continue
        before = entry.get("before")
        if not isinstance(before, dict) or not isinstance(before.get("selected"), list):
            failed.append(f"{key}: 快照里没有可写的原值")
            continue
        try:
            ideal = before.get("ideal")
            # 只有当初真写过理想处理器才恢复它：跨进程写不进去（err=31），
            # 拿一个从没生效过的"原值"去写只会平白动到别人的线程。
            if entry.get("ideal_written") and isinstance(ideal, list) and len(ideal) == 2:
                write_ideal_processor(tid, int(ideal[0]), int(ideal[1]))
            write_selected_cpu_sets(tid, before["selected"])
        except (OSError, ValueError) as exc:
            entry["phase"] = "restore_pending"
            entry["problems"] = [f"恢复写入失败：{exc}"]
            _save(_entry_for(data, key, entry))
            failed.append(f"{key}: {exc}")
            continue
        checked = read_thread(tid)
        same = checked is not None and checked["selected"] == list(before["selected"]) \
            and (not entry.get("ideal_written")
                 or checked["ideal"] == list(before.get("ideal") or []))
        if not same:
            entry["phase"] = "restore_pending"
            entry["problems"] = [f"恢复后读回不符：期望 {before}，读到 {checked}"]
            _save(_entry_for(data, key, entry))
            failed.append(f"{key}: 读回不符")
            continue
        done += 1
        forget_thread(key)

    if done and not kept and not failed:
        return Result(ok=True, msg=f"线程级定核已恢复并读回一致（{done} 个线程）",
                      extra={"restored": done})
    msg = (f"恢复：{done} 个已读回一致"
           f"；{kept} 条因四元键不符**没写**（留在盘上等人工核对）"
           f"；{len(failed)} 条失败")
    return Result(ok=not (kept or failed), msg=msg,
                  extra={"restored": done, "held": kept, "failed": failed})
