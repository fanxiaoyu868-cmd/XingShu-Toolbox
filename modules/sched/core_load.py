"""实时单核 CPU 负载采样引擎（对标 CPUSetSetter，纯只读、零外部依赖）。

通过 ``ntdll.NtQuerySystemInformation(SystemProcessorPerformanceInformation=8)``
读取每个逻辑处理器的累计 Idle/Kernel/User 时间，两次采样求差分即可得到每核
真实占用百分比；完全不依赖 PowerShell / psutil，单次读取耗时 < 0.2ms。
"""
from __future__ import annotations

import ctypes
import os
from typing import NamedTuple

from ...core.log import get_logger

logger = get_logger()

_SYSTEM_PROCESSOR_PERFORMANCE_INFO = 8
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


class CoreSample(NamedTuple):
    idle: int
    kernel: int  # Windows 口径：KernelTime 内含 IdleTime
    user: int


class _SysProcPerfInfo(ctypes.Structure):
    _fields_ = [
        ("IdleTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("DpcTime", ctypes.c_longlong),
        ("InterruptTime", ctypes.c_longlong),
        ("InterruptCount", ctypes.c_ulong),
    ]


if os.name == "nt":
    _NTDLL = ctypes.WinDLL("ntdll")
    _NTDLL.NtQuerySystemInformation.argtypes = [
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    _NTDLL.NtQuerySystemInformation.restype = ctypes.c_long
else:
    _NTDLL = None


def sample_core_times() -> list[CoreSample] | None:
    """读取全部逻辑处理器累计时间；非 Windows 或调用失败返回 ``None``。"""
    if _NTDLL is None:
        return None
    count = max(1, os.cpu_count() or 1)
    # 最多尝试扩容两次（防止热插拔/处理器组计数偏差）
    for _ in range(3):
        arr_type = _SysProcPerfInfo * count
        buf = arr_type()
        ret_len = ctypes.c_ulong(0)
        status = _NTDLL.NtQuerySystemInformation(
            _SYSTEM_PROCESSOR_PERFORMANCE_INFO,
            ctypes.byref(buf),
            ctypes.sizeof(buf),
            ctypes.byref(ret_len),
        )
        if status == 0:
            item_size = ctypes.sizeof(_SysProcPerfInfo)
            actual = max(1, ret_len.value // item_size) if ret_len.value else count
            actual = min(actual, count)
            return [
                CoreSample(
                    idle=int(buf[i].IdleTime),
                    kernel=int(buf[i].KernelTime),
                    user=int(buf[i].UserTime),
                )
                for i in range(actual)
            ]
        # 转无符号比较 STATUS_INFO_LENGTH_MISMATCH
        if (status & 0xFFFFFFFF) == _STATUS_INFO_LENGTH_MISMATCH and ret_len.value:
            item_size = ctypes.sizeof(_SysProcPerfInfo)
            needed = (ret_len.value + item_size - 1) // item_size
            if needed > count:
                count = needed
                continue
        logger.debug("NtQuerySystemInformation failed: status=0x%08x", status & 0xFFFFFFFF)
        return None
    return None


def compute_utilization(prev: list[CoreSample], curr: list[CoreSample]) -> list[float]:
    """根据两次累计时间采样计算每个逻辑核心的占用百分比 ``[0.0, 100.0]``。"""
    n = min(len(prev), len(curr))
    out: list[float] = []
    for i in range(n):
        d_idle = curr[i].idle - prev[i].idle
        d_kernel = curr[i].kernel - prev[i].kernel
        d_user = curr[i].user - prev[i].user
        total = d_kernel + d_user
        if total <= 0:
            out.append(0.0)
            continue
        busy = max(0, total - max(0, d_idle))
        pct = max(0.0, min(100.0, (busy * 100.0) / total))
        out.append(round(pct, 1))
    return out


def is_likely_parked(pct: float, threshold: float = 0.3) -> bool:
    """近似判定该逻辑核是否处于极低活跃/停泊（Parked/Idle）状态。"""
    return float(pct) <= threshold


class CoreLoadSampler:
    """有状态采样器：连续调用 ``poll()`` 返回每核实时占用率列表。"""

    def __init__(self) -> None:
        self._prev: list[CoreSample] | None = None

    def reset(self) -> None:
        self._prev = None

    def poll(self) -> list[float] | None:
        curr = sample_core_times()
        if curr is None:
            return None
        if self._prev is None or len(self._prev) != len(curr):
            self._prev = curr
            return None
        loads = compute_utilization(self._prev, curr)
        self._prev = curr
        return loads
