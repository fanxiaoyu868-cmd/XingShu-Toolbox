"""System information gathering without third-party dependencies.

纯本地、无子进程的实现：CPU / 内存 / 系统版本均通过 Windows API 与注册表
读取，避免调用已弃用的 wmic（慢且在新系统上可能缺失），并复用
``core.cpu_topology`` 的核/线程统计结果，确保「物理核 / 逻辑线程」准确。
"""
from __future__ import annotations

import ctypes
import sys
import winreg
from ctypes import wintypes

from ...core.cpu_topology import get_cpu_topology
from ...core.log import get_logger

logger = get_logger()


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _reg_str(path: str, name: str, default: str = "") -> str:
    """Read a string registry value, returning ``default`` on any failure."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val).strip()
    except OSError:
        return default


def get_memory_gb() -> float:
    """Total physical memory in GiB (GlobalMemoryStatusEx, no subprocess)."""
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullTotalPhys / (1024**3), 1)
    except Exception as exc:  # noqa: BLE001
        logger.debug("GlobalMemoryStatusEx failed: %s", exc)
    return 0.0


def get_cpu_info() -> dict:
    """CPU 名称 + 物理核数/逻辑线程数。

    核/线程来自 ``get_cpu_topology``（基于 GetLogicalProcessorInformationEx，
    缓存且准确）；名称从注册表读取，全程无子进程、无 wmic。
    """
    name = _reg_str(
        r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        "ProcessorNameString",
        "Unknown",
    )
    topo = get_cpu_topology()
    return {
        "name": name or "Unknown",
        "cores": topo.get("physical_cores", 0),
        "threads": topo.get("logical_threads", 0),
    }


def get_os_info() -> dict:
    """Windows 版本信息（ProductName / DisplayVersion / CurrentBuildNumber）。

    注意：Windows 11 的注册表 ``ProductName`` 仍为「Windows 10 ...」（微软未改），
    需按 build 号（>= 22000 即 Win11）校正显示名，避免误报为 Win 10。
    """
    nt = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    caption = _reg_str(nt, "ProductName", "Windows")
    display = _reg_str(nt, "DisplayVersion", "")  # 如 "23H2" / "24H2"
    build = _reg_str(nt, "CurrentBuildNumber", "")
    try:
        version = sys.getwindowsversion()
        if not build:
            build = str(version.build)
    except Exception:  # noqa: BLE001
        version = None
    build_num = int(build) if build.isdigit() else (version.build if version else 0)
    # 校正：build >= 22000 且注册表名仍为 Windows 10 → 实为 Windows 11
    if build_num >= 22000 and "windows 10" in caption.lower():
        caption = caption.replace("Windows 10", "Windows 11", 1)
    ver_str = f"{display} (build {build})" if display else f"build {build}"
    return {
        "caption": caption,
        "version": ver_str,
        "build": build_num,
    }


def get_gpus() -> list[dict]:
    """显卡列表（含驱动版本 / PCI ID / 显存），来自注册表，无子进程。"""
    try:
        from ..gpu.gpu_registry import enumerate_gpus
        return enumerate_gpus()
    except Exception as exc:  # noqa: BLE001
        logger.debug("enumerate_gpus failed: %s", exc)
        return []


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def _filetime_to_int(ft: "_FILETIME") -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


_CPU_PREV: tuple[int, int] | None = None


def get_cpu_usage() -> float:
    """当前 CPU 使用率（%），基于 GetSystemTimes 两次采样差值。"""
    global _CPU_PREV
    idle = _FILETIME()
    kernel = _FILETIME()
    user = _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return 0.0
    cur = (_filetime_to_int(idle), _filetime_to_int(kernel))
    if _CPU_PREV is None:
        _CPU_PREV = cur
        return 0.0
    idle_delta = cur[0] - _CPU_PREV[0]
    total_delta = cur[1] - _CPU_PREV[1]  # kernel 时间含 idle，总耗时以 kernel 为准
    _CPU_PREV = cur
    if total_delta <= 0:
        return 0.0
    pct = 100.0 * (1.0 - idle_delta / total_delta)
    return max(0.0, min(100.0, pct))


def get_disk_usage(path: str = "C:\\") -> dict:
    """系统盘已用百分比与总/可用容量（GB）；读取失败时 percent 为 None。"""
    free = ctypes.c_ulonglong()
    total = ctypes.c_ulonglong()
    if ctypes.windll.kernel32.GetDiskFreeSpaceExW(
        path, None, ctypes.byref(total), ctypes.byref(free)
    ) and total.value > 0:
        return {
            "percent": int(round(100 * (1 - free.value / total.value))),
            "total_gb": round(total.value / (1024 ** 3), 1),
            "free_gb": round(free.value / (1024 ** 3), 1),
        }
    return {"percent": None, "total_gb": None, "free_gb": None}


def format_contrast(before: dict | None, after: dict | None, items) -> str:
    """通用「前后对照」渲染（v1.2.72）——把"改了什么、变成什么"直接摆出来。

    ``items`` 为 ``[(键, 中文标签[, 格式化函数]), ...]``。三条规则：

    1. 只输出**真正变化**的项（没变的项不占用户注意力）；
    2. 任一侧缺键或值为 ``None`` ⇒ **跳过该键** —— 宁可不说，也不说半截
       （与「未落盘不得报成功」同一口径）；
    3. 返回可直接拼到状态栏的多行文本；**无变化时返回空串**（调用方据此决定
       要不要加换行）。

    配套的取样请各自模块提供"读回真实值"的函数（电源用 ``read_max_frequency``，
    服务用启动类型读回，清理用 :func:`get_disk_usage`）——本函数只管把两份
    快照对成人话。
    """
    lines: list[str] = []
    for spec in items or ():
        key = spec[0]
        label = spec[1]
        fmt = spec[2] if len(spec) > 2 else (lambda v: str(v))
        va = (before or {}).get(key)
        vb = (after or {}).get(key)
        if va is None or vb is None or va == vb:
            continue
        lines.append(f"{label}：{fmt(va)} → {fmt(vb)}")
    return "\n".join(lines)


def disk_usage_delta(before: dict | None, after: dict | None) -> dict | None:
    """把两次 :func:`get_disk_usage` 快照对成「前后对照」。

    v1.2.72 新增：**效果要看得见**。只报「释放 4.2 GB」时用户仍不确定系统盘
    到底松了多少，所以把操作前后的可用空间/占用率一起摆出来。

    返回 ``{free_before, free_after, free_delta_gb, percent_before,
    percent_after, percent_delta}``；任一侧缺数据（``None``）时返回 ``None``
    —— **宁可没有对照，也不给用户看假数字**。
    """
    if not before or not after:
        return None
    fb, fa = before.get("free_gb"), after.get("free_gb")
    if fb is None or fa is None:
        return None
    pb, pa = before.get("percent"), after.get("percent")
    return {
        "free_before": fb,
        "free_after": fa,
        "free_delta_gb": round(fa - fb, 1),
        "percent_before": pb,
        "percent_after": pa,
        "percent_delta": (pa - pb) if (pb is not None and pa is not None) else None,
    }


def collect_summary() -> dict:
    cpu = get_cpu_info()
    return {
        "cpu": cpu,
        "memory_gb": get_memory_gb(),
        "os": get_os_info(),
        "gpus": get_gpus(),
    }
