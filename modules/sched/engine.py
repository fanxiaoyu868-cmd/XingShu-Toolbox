"""进程调度引擎：CPU 拓扑 / 亲和性 / 优先级 / IO 优先级 / 内存优先级。

只依赖 ``ctypes`` + 标准库，不需要第三方包。

进程级调度的可恢复性
--------------------
亲和性与优先级是**进程生命周期内**的状态（不落注册表），所以"恢复"就是**回写原值**。
本模块仍然把它交给 F2 :class:`WriteTxn` 走同一条流程：备份原值 → 写 → 回读比对 →
失败逆序回滚 → 落一条审计。这样做的收益不是"持久化"，而是：

* 回读校验：只看"接口没报错"会把"没生效"报成成功。跨处理器组时这条最要命——
  ``GetProcessAffinityMask`` 只能给出**当前组相对**的 64 位掩码，跨组集合读不回来，
  所以本模块对逻辑处理器跨组的机器**直接拒绝写亲和性**（见 :func:`affinity_writable`）；
* 多步一致性：一次同时改亲和性 + 优先级 + IO + 内存时，后一步失败不会留下
  前几步的半应用状态；
* 审计口径与全仓一致。

另外把"改前原值"记到 ``%LOCALAPPDATA%\\烬工具箱\\sched_state.json``，键是
:func:`proc_state_key` 拼的 ``pid@进程创建时间``；**读侧永远还认旧的纯 ``pid`` 键**
（ISS-172 的迁移纪律：盘上可能躺着 v1.2.89 时期写下的条目，读不到就是 ISS-089
那句"重启后仍能恢复"食言）。面板据此提供「恢复原始设置」——进程若已退出，
如实提示而不假装恢复成功。

AMD CCD
-------
CCD 是 AMD Zen 的专属概念（每颗 CCD 自带一块 L3）。Intel 也可能报告多个 L3 实例
（双 die、E 核集群），但那不是 CCD，所以 :func:`ccd_groups` 先做厂商门禁：
**非 AMD 一律返回空列表**。判定口径是「共享同一块 L3」，比按编号猜测可靠。
"""
from __future__ import annotations

from ...core import paths
import ctypes
import os
import time
import winreg
from ctypes import wintypes

from ...core.cpu_mask import logicals_to_mask, mask_to_logicals
from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

#: 进程优先级档位（SetPriorityClass 的 dwPriorityClass 值）
PRIORITY_CLASSES = {
    "实时": 256,
    "高": 128,
    "高于标准": 32768,
    "标准": 32,
    "低于标准": 16384,
    "低": 64,
}

#: I/O 优先级档位（NtSetInformationProcess / ProcessIoPriority，0-5）
IO_PRIORITY_LEVELS = {
    "高": 1,
    "标准": 2,
    "低": 3,
    "极低": 4,
}

#: 内存优先级档位（SetProcessInformation / ProcessMemoryPriority）。
#: **不能照文档全给**：实测 VERY_LOW(0) 返回 ERROR_INVALID_PARAMETER(87)，
#: 可用区间是 1(LOW) / 2(MEDIUM) / 3(BELOW_NORMAL) / 4 / 5(NORMAL)。
MEMORY_PRIORITY_LEVELS = {
    "标准": 5,
    "低于标准": 3,
    "中": 2,
    "低": 1,
}

#: 进程打开权限：设置 + 查询受限信息
_PROCESS_SET_INFORMATION = 0x0200
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ACCESS = _PROCESS_SET_INFORMATION | _PROCESS_QUERY_LIMITED_INFORMATION

_PROCESS_AFFINITY_MASK = 21
_PROCESS_IO_PRIORITY = 33
_PROCESS_MEMORY_PRIORITY = 0

_CPU0_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"

_STATE_DIR = paths.app_data_dir()
_STATE_PATH = os.path.join(_STATE_DIR, "sched_state.json")

#: CPU Set 结构体字段偏移（GetSystemCpuSetInformation，单位字节）
_CPUSET_HEADER = 8
_CPUSET_FIXED = 20

_topology_cache: dict | None = None

# 「掩码 ↔ 编号」的口径不在本文件：唯一一份实现在 `core/cpu_mask.py`（ISS-166 的扩面，
# 见那个模块的 docstring）。这里只把两个名字接进来用，判据
# `tests/test_sched_mask_single_source.py` 会钉住「本文件不许再手写位运算」。


# ---------------------------------------------------------------- CPU 拓扑

def cpu_name() -> str:
    """CPU 型号串（注册表直读，不起 PowerShell）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _CPU0_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        return str(value).strip()
    except OSError:
        return ""


def cpu_vendor() -> str:
    """从型号串判定厂商：``"Intel"`` / ``"AMD"`` / ``""``（未知）。"""
    name = cpu_name().lower()
    if "intel" in name:
        return "Intel"
    if any(k in name for k in ("amd", "ryzen", "threadripper", "epyc")):
        return "AMD"
    return ""


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetSystemCpuSetInformation.restype = wintypes.BOOL
    return k32


def cpu_threads() -> list[dict]:
    """读取 Windows CPU Set 拓扑：每个逻辑处理器 + 所属物理核心信息。

    返回项：``cpu_set_id`` / ``group`` / ``logical`` / ``core`` / ``efficiency`` /
    ``physical_index`` / ``thread_index`` / ``is_hyperthread``。

    注意 ``efficiency``：Windows 用它标记能效等级，AMD 全为 0；Intel 混合架构下
    同 ``efficiency`` 值的核心才是一类。**不要**据此给 AMD 编 P/E 核。
    """
    k32 = _kernel32()
    length = wintypes.ULONG(0)
    k32.GetSystemCpuSetInformation(None, 0, ctypes.byref(length), None, 0)
    if not length.value:
        raise OSError(ctypes.get_last_error(), "无法读取 CPU 拓扑")
    buf = (ctypes.c_ubyte * length.value)()
    if not k32.GetSystemCpuSetInformation(ctypes.byref(buf), length.value, ctypes.byref(length), None, 0):
        raise OSError(ctypes.get_last_error(), "无法读取 CPU 拓扑")

    raw = bytes(buf)
    threads: list[dict] = []
    offset = 0
    total = length.value
    while offset + _CPUSET_HEADER <= total:
        size = int.from_bytes(raw[offset:offset + 4], "little")
        info_type = int.from_bytes(raw[offset + 4:offset + 8], "little")
        if size < _CPUSET_FIXED or offset + size > total:
            break
        if info_type == 0:  # CpuSetInformation
            threads.append({
                "cpu_set_id": int.from_bytes(raw[offset + 8:offset + 12], "little"),
                "group": int.from_bytes(raw[offset + 12:offset + 14], "little"),
                "logical": raw[offset + 14],
                "core": raw[offset + 15],
                "efficiency": raw[offset + 18],
            })
        offset += size

    if not threads:
        raise RuntimeError("Windows 未返回可用的 CPU Set 信息")

    threads.sort(key=lambda t: (t["group"], t["core"], t["logical"]))
    by_core: dict[tuple[int, int], list[dict]] = {}
    for t in threads:
        by_core.setdefault((t["group"], t["core"]), []).append(t)
    for physical_index, core_key in enumerate(sorted(by_core)):
        for thread_index, t in enumerate(by_core[core_key]):
            t["physical_index"] = physical_index
            t["thread_index"] = thread_index
            t["is_hyperthread"] = thread_index > 0
    return threads


class _GROUP_AFFINITY(ctypes.Structure):
    _fields_ = [
        ("Mask", ctypes.c_size_t),
        ("Group", wintypes.WORD),
        ("Reserved", wintypes.WORD * 3),
    ]


class _CACHE_RELATIONSHIP(ctypes.Structure):
    #: 结构体是变长数组（GroupMask 长度由 GroupCount 决定），偏移一律用
    #: ctypes 字段偏移取，**不要手算字节位置**（极易把 GroupCount/GroupMask 读错位）。
    _fields_ = [
        ("Level", ctypes.c_ubyte),
        ("Associativity", ctypes.c_ubyte),
        ("LineSize", wintypes.WORD),
        ("CacheSize", wintypes.DWORD),
        ("Type", ctypes.c_ulong),
        ("Reserved", ctypes.c_ubyte * 18),
        ("GroupCount", wintypes.WORD),
        ("GroupMask", _GROUP_AFFINITY * 1),
    ]


def ccd_groups() -> list[list[int]]:
    """按 L3 缓存实例分组逻辑处理器。**仅 AMD 有效**，非 AMD 返回空列表。

    同一 CCD 内的核心共享同一块 L3，跨 CCD 要过 Infinity Fabric、延迟更高，
    所以「共享 L3」就是判定 CCD 的权威口径。
    """
    if cpu_vendor() != "AMD":
        return []

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetLogicalProcessorInformationEx.argtypes = [
        ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
    k32.GetLogicalProcessorInformationEx.restype = wintypes.BOOL

    relation_cache = 2
    cache_unified = 0
    length = wintypes.ULONG(0)
    k32.GetLogicalProcessorInformationEx(relation_cache, None, ctypes.byref(length))
    if not length.value:
        return []
    buf = (ctypes.c_ubyte * length.value)()
    if not k32.GetLogicalProcessorInformationEx(relation_cache, ctypes.byref(buf), ctypes.byref(length)):
        return []

    raw = bytes(buf)
    total = length.value
    struct_size = ctypes.sizeof(_CACHE_RELATIONSHIP)
    mask_off = _CACHE_RELATIONSHIP.GroupMask.offset
    aff_size = ctypes.sizeof(_GROUP_AFFINITY)
    header = 8

    groups: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()
    offset = 0
    while offset + header <= total:
        relationship = int.from_bytes(raw[offset:offset + 4], "little")
        size = int.from_bytes(raw[offset + 4:offset + 8], "little")
        if size < header or offset + size > total:
            break
        if relationship == relation_cache and offset + header + struct_size <= total:
            chunk = raw[offset + header:offset + header + struct_size]
            info = _CACHE_RELATIONSHIP.from_buffer_copy(chunk)
            if info.Level == 3 and info.Type == cache_unified:
                cpus: list[int] = []
                for index in range(info.GroupCount):
                    start = mask_off + index * aff_size
                    if start + aff_size > len(chunk):
                        break
                    aff = _GROUP_AFFINITY.from_buffer_copy(chunk[start:start + aff_size])
                    for bit in mask_to_logicals(aff.Mask):
                        cpus.append(aff.Group * 64 + bit)
                if cpus:
                    key = tuple(sorted(cpus))
                    if key not in seen:
                        seen.add(key)
                        groups.append(sorted(cpus))
        offset += size
    return groups


def topology(refresh: bool = False) -> dict:
    """CPU 拓扑摘要（带进程内缓存，供面板一次取全）。"""
    global _topology_cache
    if _topology_cache is not None and not refresh:
        return _topology_cache
    info: dict = {"name": cpu_name(), "vendor": cpu_vendor(), "physical": 0, "logical": 0,
                  "threads": [], "ccds": [], "error": ""}
    try:
        threads = cpu_threads()
        info["threads"] = threads
        info["logical"] = len(threads)
        info["physical"] = len({(t["group"], t["core"]) for t in threads})
        info["ccds"] = ccd_groups()
    except Exception as exc:  # noqa: BLE001 - 拓扑读不到不该让整页崩掉
        info["error"] = f"{type(exc).__name__}: {exc}"
    _topology_cache = info
    return info


# ---------------------------------------------------------------- 进程列表

def list_processes(include_idle: bool = False) -> list[dict]:
    """Toolhelp 快照枚举进程（不引入第三方依赖）。"""
    th32cs_snapprocess = 2

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = k32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "无法读取进程列表")

    self_pid = os.getpid()
    skip = {0, 4} if include_idle else {0, 4, self_pid}
    processes: list[dict] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            if pid not in skip:
                processes.append({"pid": pid, "name": entry.szExeFile})
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return sorted(processes, key=lambda item: (item["name"].lower(), item["pid"]))


# ---------------------------------------------------------------- 句柄 / 读写

def _open_process(pid: int):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(_ACCESS, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), "无法打开目标进程（可能需要管理员）")
    return k32, handle


def _process_start_time(pid: int) -> int | None:
    """进程创建时间（FILETIME 的 64 位原值，100ns 刻度）。读不到返回 **None**，不假报 0。

    为什么需要它：pid 会被 Windows 复用，而 `sched_state.json` 是**按 pid** 存
    「改动前原值」的。只看 pid 无法回答「这条快照说的是当前这个进程实例吗」，
    光比进程名也不行（同一个 game.exe 重启后可能拿到同一个 pid）⇒ 创建时间是这里
    唯一能区分实例的信号（ISS-090）。
    """
    try:
        k32, handle = _open_process(pid)
    except OSError:
        return None
    try:
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k32.GetProcessTimes.restype = wintypes.BOOL
        creation = wintypes.FILETIME()
        exit_ft = wintypes.FILETIME()
        kernel_ft = wintypes.FILETIME()
        user_ft = wintypes.FILETIME()
        if not k32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_ft),
                                   ctypes.byref(kernel_ft), ctypes.byref(user_ft)):
            return None
        return (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
    finally:
        k32.CloseHandle(handle)


def _nt_set(handle, info_class: int, value: ctypes._SimpleCData) -> int:
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    ntdll.NtSetInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, wintypes.ULONG]
    ntdll.NtSetInformationProcess.restype = ctypes.c_long
    return int(ntdll.NtSetInformationProcess(handle, info_class, ctypes.byref(value), ctypes.sizeof(value)))


def _nt_query(handle, info_class: int, value: ctypes._SimpleCData) -> int:
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    return int(ntdll.NtQueryInformationProcess(handle, info_class, ctypes.byref(value),
                                              ctypes.sizeof(value), None))


def read_state(pid: int) -> dict:
    """读取进程当前的调度状态。单项读不到记 ``None``（不假报 0）。"""
    state = {"priority": None, "io": None, "memory": None, "affinity": None,
             "cpusets": None, "error": ""}
    try:
        k32, handle = _open_process(pid)
    except OSError as exc:
        state["error"] = str(exc)
        return state
    try:
        try:
            k32.GetPriorityClass.restype = wintypes.DWORD
            value = k32.GetPriorityClass(handle)
            state["priority"] = int(value) if value else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("query process priority failed: %s", exc)
        try:
            value = ctypes.c_ulong()
            if _nt_query(handle, _PROCESS_IO_PRIORITY, value) == 0:
                state["io"] = int(value.value)
        except Exception as exc:  # noqa: BLE001
            logger.debug("query process io priority failed: %s", exc)
        try:
            class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
                _fields_ = [("MemoryPriority", wintypes.ULONG)]

            k32.GetProcessInformation.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            k32.GetProcessInformation.restype = wintypes.BOOL
            info = MEMORY_PRIORITY_INFORMATION(0)
            if k32.GetProcessInformation(handle, _PROCESS_MEMORY_PRIORITY,
                                         ctypes.byref(info), ctypes.sizeof(info)):
                state["memory"] = int(info.MemoryPriority)
        except Exception as exc:  # noqa: BLE001
            logger.debug("query process memory priority failed: %s", exc)
        try:
            mask = ctypes.c_size_t(0)
            process_mask = ctypes.c_size_t(0)
            if k32.GetProcessAffinityMask(handle, ctypes.byref(process_mask), ctypes.byref(mask)):
                state["affinity"] = int(process_mask.value)
        except Exception as exc:  # noqa: BLE001
            logger.debug("query process affinity failed: %s", exc)
    finally:
        k32.CloseHandle(handle)
    # CPU Sets 走自己的两次取量（`read_cpu_sets`），这里不复述那段逻辑：
    # 同一个口径写两份迟早对不上（ISS-150/156/166/168 那一族）。
    # 代价是多开一次句柄 —— 读回比省一次调用重要。
    state['cpusets'] = read_cpu_sets(pid)
    return state


def efficiency_classes(threads: list[dict]) -> dict[int, list[int]]:
    """按 Windows ``EfficiencyClass`` 把逻辑处理器分档（**值越大性能越高**）。

    AMD 全部为 0 ⇒ 只有一档，此时**不要**给 AMD 编 P/E 核（见 cpu_threads 的提醒）。
    Intel 混合架构（12 代及以后）通常两档：性能核值大、能效核值小。
    """
    out: dict[int, list[int]] = {}
    for t in threads:
        out.setdefault(t["efficiency"], []).append(t["logical"])
    return {k: sorted(v) for k, v in out.items()}


def preferred_group(threads: list[dict],
                    ccds: list[list[int]] | None = None) -> tuple[str, list[int]]:
    """「游戏该整体绑到哪一组」的默认答案，连同它的**真名**。

    做成纯函数（不碰 Qt、不碰进程）有两个理由：
    ① 本机是 AMD 单档能效，P/E 那条分支在这里**永远走不到**，只有合成拓扑能验它
       （同「逻辑要能脱离硬件被度量」那条教训）；② 界面只负责渲染，不再自己
       决定分组口径——分组口径写两份迟早和引擎对不上。

    优先级：AMD 先看 CCD（同 CCD 共享 L3，跨 CCD 要走 Infinity Fabric），
    Intel 混合架构看 EfficiencyClass。两条都不成立（单组同档）时返回全部核心，
    界面据此把这个按钮判为"无需筛选"并禁用。
    """
    if not threads:
        return "无拓扑信息", []
    if ccds is None:
        ccds = ccd_groups()
    if ccds:
        for index, group in enumerate(ccds):
            if group:
                return f"CCD {index}", sorted(group)
    classes = efficiency_classes(threads)
    if len(classes) > 1:
        top = max(classes)
        return f"性能核（等级 {top}）", classes[top]
    return "全部核心", sorted(t["logical"] for t in threads)


def affinity_writable(threads: list[dict]) -> tuple[bool, str]:
    """这台机器能否可靠地设 CPU 亲和性。跨处理器组时**答案是不能**。

    两条独立的理由，任一条都足以拒绝：

    1. ``logical``（``SYSTEM_CPU_SET_INFORMATION.Number``）是**组内**编号，
       组 0 和组 1 都有「CPU 3」。选择集合在组这个维度上是有歧义的：
       ``{t["logical"]: t}`` 这类映射会让后出现的组覆盖先出现的组，
       用户点到的卡片与真正被绑的核心不是同一个。
    2. 唯一的公开回读接口 ``GetProcessAffinityMask`` 返回的是**当前组相对**的
       64 位掩码，跨组集合根本读不回来。而全仓铁律是「写完必须回读比对、
       读不回原值就不写」——读不回来的东西不许改（同 ISS-045/047/069 那一族）。

    这不是「64 核以下不支持」：本机这类单组机器（含 24 线程的混合架构）走的是
    完全正常的路径。只有逻辑处理器跨组（>64 逻辑线程，如 Threadripper / EPYC /
    双路）才会被拒。
    """
    groups = {t["group"] for t in threads}
    if len(groups) > 1:
        return False, (f"本机逻辑处理器跨 {len(groups)} 个处理器组（组号 {sorted(groups)}），"
                       f"而核心编号是组内编号、回读接口只能给出当前组的 64 位掩码 ⇒ "
                       f"无法保证「绑的是你点的那几个核」，也无法回读校验。"
                       f"这类机器请用任务管理器/系统自带的按组亲和性设置；"
                       f"优先级/I/O/内存三项不受影响，仍可正常修改。")
    return True, ""


def _write_affinity(pid: int, logicals: list[int], threads: list[dict]) -> bool:
    """按选中逻辑处理器设置亲和性；跨处理器组时直接拒绝（见 affinity_writable）。"""
    if not logicals:
        raise ValueError("至少选择一个逻辑处理器")
    ok, why = affinity_writable(threads)
    if not ok:
        raise ValueError(why)
    known = {t["logical"] for t in threads}
    unknown = [n for n in logicals if n not in known]
    if unknown:
        # 原先是 `if n in by_logical` 静默跳过：用户点了 8 个核、实际绑了 7 个，
        # 而回读按"跳过后"的集合比对 ⇒ 一致，看不出丢了哪个（同族失效见 ISS-085）。
        raise ValueError(f"这些逻辑处理器不在本机拓扑里：{unknown}")

    mask = logicals_to_mask(logicals)
    k32, handle = _open_process(pid)
    try:
        # 只有单组这一种情况会走到这里（跨组已在上面拒掉），所以掩码一定能
        # 表示整个选择集，不再需要 SetProcessDefaultCpuSets 那条跨组分支。
        status = _nt_set(handle, _PROCESS_AFFINITY_MASK, ctypes.c_size_t(mask))
        if status != 0 and not k32.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)):
            raise OSError(ctypes.get_last_error(), "设置进程亲和性失败")
        return True
    finally:
        k32.CloseHandle(handle)


# ------------------------------------------------------- 进程级 CPU Sets（软绑，Win11+）
#
# 实测（2026-10-14，探针只动**它自己那个进程**，写完立即清除）：
#
# 1. **访问位与文档相反**。微软文档写 `SetProcessDefaultCpuSets` 需要
#    `PROCESS_SET_LIMITED_INFORMATION`(0x0400)；本机实测只给 0x0400、以及
#    0x0400|0x1000 都是 `ERROR_ACCESS_DENIED(5)`，而全仓一直在用的
#    `_ACCESS = 0x0200|0x1000` 写成功、读回逐等。⇒ **不补访问位**：补了就是引入一个
#    从没被验证过的分支去替另一条已验证的分支做主。判据 `test_sched_cpu_sets.py`
#    钉的是"写 CPU Sets 用的句柄必须带 0x0200"，钉的是实测结果，不是文档抄件。
# 2. **"没设置"不是失败**：未设置时 `GetProcessDefaultCpuSets` 返回 ok=True 且 required=0，
#    而 `GetLastError` 里还残留着上一次调用留下的 122（`ERROR_INSUFFICIENT_BUFFER`）。
#    ⇒ 成败只看 `ok` 与 `required`，拿 `GetLastError` 判成败会把"这台机器没设过"
#    演成"读不到"（ISS-059 那一族）。
# 3. **清除只能传 (NULL, 0)**：传 (NULL, 非零 count) 直接把这个进程打成 access violation
#    —— 不是抛异常，是进程当场没了（本轮第三次，前两次的成因是猜错参数个数）。
#    所以这里没有"count 由调用方给"的余地，判据钉死这条形状。
# 4. 不存在的 CPU Set 标识：ok=False、err=813 ⇒ 必须读回才算写成功。



def _declare_cpusets(k32) -> None:
    """两个 CPU Sets API 的签名**集中声明在这一处**。

    为什么单独一个函数：本任务的两次解释器崩溃都来自"猜签名"，而散在各调用点的
    `argtypes` 赋值没法被判据看见（`tests/test_sched_pinvoke_symbols.py` 钉住
    「这两个名字的 argtypes 只许在本函数里声明」）。声明只在探测到导出之后才做。
    """
    k32.GetProcessDefaultCpuSets.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG),
        wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    k32.GetProcessDefaultCpuSets.restype = wintypes.BOOL
    k32.SetProcessDefaultCpuSets.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
    k32.SetProcessDefaultCpuSets.restype = wintypes.BOOL


def cpusets_supported() -> tuple[bool, str]:
    """这对导出在不在。**探测不到就一个字节都不试**（旧 Windows 上没有这两个名字）。"""
    k32 = _kernel32()
    missing = [n for n in ("GetProcessDefaultCpuSets", "SetProcessDefaultCpuSets")
               if getattr(k32, n, None) is None]
    if missing:
        return False, (f"本机 kernel32 没有这些导出：{missing}（软绑需要 Win10 1703+）；"
                       f"CPU 亲和性、优先级、I/O、内存四项不受影响")
    return True, ""


def read_cpu_sets(pid: int) -> list[int] | None:
    """读回进程的 CPU Set 集合。三态分清：`None` 读不到、`[]` 系统没指定、`[ids]` 已设置。

    `[]` 是合法答案（默认就是"未设置，按亲和性与全局策略自由分配"），
    把它折进 `None` 会让"清除成功"看起来像"读取失败"。
    """
    ok, _why = cpusets_supported()
    if not ok:
        return None
    try:
        k32, handle = _open_process(pid)
    except OSError:
        return None
    try:
        _declare_cpusets(k32)
        required = wintypes.ULONG(0)
        first = k32.GetProcessDefaultCpuSets(handle, None, 0, ctypes.byref(required))
        if required.value == 0:
            return [] if first else None
        count = int(required.value)
        buf = (wintypes.ULONG * count)()
        got = wintypes.ULONG(0)
        if not k32.GetProcessDefaultCpuSets(handle, buf, count, ctypes.byref(got)):
            return None
        return sorted(int(x) for x in buf[:got.value])
    except Exception as exc:  # noqa: BLE001 - 读不到就如实 None，调用方据此不写
        # 必须留痕：本模块的 `read_state` 里已有五处静默 `pass`（R3 的存量债），
        # 新加的这一处如果也静默，"软绑读不到"就会被下游读成"这台机器没设置过"，
        # 那是两种不同的答案（ISS-059 口径）。
        logger.warning("sched 读进程 CPU Set 集合失败（pid %s）：%s: %s",
                       pid, type(exc).__name__, exc)
        return None
    finally:
        k32.CloseHandle(handle)


def _write_cpu_sets(pid: int, ids) -> bool:
    """把集合写进进程。`ids` 为 None / 空 ⇒ **清除**（只能传 (NULL, 0)，见上面第 3 条）。"""
    ok, why = cpusets_supported()
    if not ok:
        raise ValueError(why)
    ids = [] if ids is None else sorted({int(i) for i in ids})
    k32, handle = _open_process(pid)
    try:
        _declare_cpusets(k32)
        if not ids:
            if not k32.SetProcessDefaultCpuSets(handle, None, 0):
                raise OSError(ctypes.get_last_error(), "清除进程 CPU Set 集合失败")
            return True
        buf = (wintypes.ULONG * len(ids))(*ids)
        if not k32.SetProcessDefaultCpuSets(handle, buf, len(ids)):
            raise OSError(ctypes.get_last_error(),
                          f"设置进程 CPU Set 集合失败（{len(ids)} 个标识）")
        return True
    finally:
        k32.CloseHandle(handle)


def cpusets_of_selection(threads: list[dict], logicals) -> list[int] | None:
    """编号 → 本机 CPU Set 标识；缺任何一个都给 None（软绑要求逐一对得上）。

    存档里的标识是**那台机器**的编号映射（CPU Set 标识按机器/BIOS 变），
    所以换机重编译时必须用本机拓扑重新查一遍，而不是拿存档值去比对 ——
    拿旧标识比新机器会永远读回不符（ISS-085 的另一种表现）。
    """
    known = {t['logical']: t.get('cpu_set_id') for t in threads}
    out = []
    for n in logicals:
        value = known.get(n)
        if value is None:
            return None
        out.append(int(value))
    return sorted(set(out)) or None


def _write_priority(pid: int, priority_class: int) -> bool:
    k32, handle = _open_process(pid)
    try:
        if not k32.SetPriorityClass(handle, wintypes.DWORD(priority_class)):
            raise OSError(ctypes.get_last_error(), "设置进程优先级失败")
        return True
    finally:
        k32.CloseHandle(handle)


def _write_io(pid: int, level: int) -> bool:
    if level not in (0, 1, 2, 3, 4, 5):
        raise ValueError("I/O 优先级必须在 0-5 之间")
    k32, handle = _open_process(pid)
    try:
        status = _nt_set(handle, _PROCESS_IO_PRIORITY, ctypes.c_ulong(level))
        if status != 0:
            raise OSError(status, "设置进程 I/O 优先级失败（NtSetInformationProcess）")
        return True
    finally:
        k32.CloseHandle(handle)


def _write_memory(pid: int, level: int) -> bool:
    if level not in MEMORY_PRIORITY_LEVELS.values():
        raise ValueError(f"不支持的内存优先级：{level}")

    class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
        _fields_ = [("MemoryPriority", wintypes.ULONG)]

    k32, handle = _open_process(pid)
    try:
        k32.SetProcessInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.SetProcessInformation.restype = wintypes.BOOL
        info = MEMORY_PRIORITY_INFORMATION(level)
        if not k32.SetProcessInformation(handle, _PROCESS_MEMORY_PRIORITY,
                                         ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "设置进程内存优先级失败")
        return True
    finally:
        k32.CloseHandle(handle)


# ---------------------------------------------------------------- 状态快照

def _load_state() -> dict:
    data = load_json(_STATE_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_state(data: dict) -> bool:
    os.makedirs(_STATE_DIR, exist_ok=True)
    return save_json_safe(_STATE_PATH, data)


def snapshot_is_stale(entry: dict | None, name: str, start: int | None) -> bool:
    """这份「改动前快照」是否已经不属于当前这个进程实例 —— 纯函数，不碰 Win32。

    判据按强度排，**三处调用必须共用这一份口径**（`apply` 决定要不要覆盖、
    `restore` 决定敢不敢写、`enforce.exit_targets` 决定自动恢复放不放行）：
    ① 双方都有创建时间 ⇒ 只认创建时间（同名不同实例也能分辨）；
    ② 拿不到创建时间（老快照没这个字段、或进程刚退出读不到）⇒ 退回比进程名；
    ③ 两边都比不了 ⇒ **保守判「不陈旧」**：宁可不覆盖，也不把一份可能有效的原值丢掉。
    """
    if not isinstance(entry, dict) or not entry:
        return True
    entry_start = entry.get("start")
    if isinstance(entry_start, int) and isinstance(start, int):
        return entry_start != start
    entry_name = str(entry.get("name") or "").lower()
    now_name = str(name or "").lower()
    if entry_name and now_name:
        return entry_name != now_name
    return False


def proc_state_key(pid: int, start: int | None) -> str:
    """进程级改动前快照的**唯一**拼法：``pid@进程创建时间``（16 位十六进制，与
    :func:`modules.sched.threads.state_key` 的时间字段同形，避免同一个时间两种写法）。

    为什么值得改键（ISS-172 剩下的那半条）：``str(pid)`` 把"这条记录属于哪个进程
    **实例**"这件事交给了值里的 `start` 字段 + :func:`snapshot_is_stale`，于是
    **同一个 pid 的两个实例在盘上是同一个槽位** —— 旧实例的记录要么被新实例覆盖
    （原值丢失、恢复时报"没有快照"），要么占着键让新实例的快照写不进去。
    把创建时间放进键之后，两件事同时成立：槽位按实例分，`prune_dead` 才能按
    "这个实例还在不在"判断该不该删（ISS-091 的原始动机）。

    ⚠ **`start` 拿不到时退回 ``str(pid)``，不抛**。线程那侧的四元键是"缺一项就拒写"，
    这里刻意不一样：那个函数拒绝的是"钉错线程"这次动作，而这里返回的是**备份记录的主键** ——
    拿不到创建时间就拒绝记快照，等于让"只改了优先级"的那次应用连原值都不留，
    直接把 ISS-089 修好的承诺换成新缺陷。旧键形状因此同时承担两个身份：
    迁移前留下的历史条目，和这次确实无法定实例的记录 —— 两者都由
    :func:`snapshot_is_stale` 那**一份**口径去分辨，这里不另写第二份判据。
    """
    if isinstance(start, bool) or not isinstance(start, int) or start < 0:
        return str(int(pid))
    return f"{int(pid)}@{start:016x}"


def key_pid(key: object) -> int | None:
    """从两种键形状里取出 pid；**取不到返回 None**，不返回 0。

    返回 0 是这类函数最常见的假绿形状：`tracked()` 旧写法用 `isdigit()` 判，
    复合键会被解成 pid 0，于是"这条记录属于谁"在清单上静默变成一个不存在的进程。
    """
    head = str(key or "").split("@", 1)[0]
    try:
        return int(head)
    except (TypeError, ValueError):
        return None


def _entries_for_pid(data: dict, pid: int, name: str,
                     start: int | None) -> tuple[str | None, dict | None, bool]:
    """在**已载入的**表里找这个 pid 的快照：返回 (键, 条目, 是否属于当前实例)。

    查找顺序与 :func:`snapshot_is_stale` 的强度排布一致（先实例级键、再旧键），
    而"能不能拿去恢复"这一步**仍然只问 :func:`snapshot_is_stale`** —— 本函数不另写
    第二份判据（ISS-150/156/166 那一族：一份事实散成多份，迟早对不上）。
    第三个返回值单独存在，是因为面板需要"有记录但不属于当前实例"这句话
    （它比"没改过"准确），而写入侧需要的是"有没有可复用的原值"。
    """
    key = proc_state_key(pid, start)
    entry = data.get(key)
    if isinstance(entry, dict):
        return key, entry, not snapshot_is_stale(entry, name, start)
    legacy = str(int(pid))
    entry = data.get(legacy)
    if isinstance(entry, dict):
        return legacy, entry, not snapshot_is_stale(entry, name, start)
    return None, None, False


def _lookup(pid: int) -> tuple[str | None, dict | None]:
    """该进程**当前实例**的快照 (键, 条目)；没有或已陈旧 ⇒ (None, None)。"""
    start = _process_start_time(pid)
    key, entry, usable = _entries_for_pid(_load_state(), pid, _process_name(pid), start)
    return (key, entry) if usable else (None, None)


def saved(pid: int) -> dict | None:
    """取该进程**改动前**的原值快照（用于「恢复原始设置」）。

    ⚠ 这里**故意不过滤陈旧条目**：面板用它决定"要不要给用户说「有记录」"，
    而"记录在、但它属于上一个用这个 pid 的实例"是 `restore()` 那句拒绝的原料。
    在读取层就把它抹掉，界面会从"pid 被复用了，已拒绝恢复"退化成"这个进程没被改过"
    —— 后者是假话（ISS-093：不同原因不许折成一个说法）。
    """
    start = _process_start_time(pid)
    return _entries_for_pid(_load_state(), pid, _process_name(pid), start)[1]


def forget(pid: int) -> None:
    """删掉这个进程当前实例那份快照（恢复成功之后调用）。

    删的是 :func:`_lookup` 刚刚命中的**那一个键**，不是"这个 pid 的所有键"：
    同一 pid 的另一个（已退出）实例的记录不归这次操作管，留给 `prune_dead` 按存活判定处理。
    """
    key, _entry = _lookup(pid)
    if key is None:
        return
    data = _load_state()
    if key in data:
        data.pop(key, None)
        _save_state(data)


def tracked() -> list[dict]:
    """所有被本工具改过的进程（可能已退出，由面板自行核对）。

    键是 `pid@创建时间` 或旧的纯 `pid`，两种都要能报出**真实 pid**（ISS-172 改键时
    最容易漏的就是这里：`isdigit()` 一见复合键就把它算成 0）。
    `key_shape` 字段是给清单如实说的话：「这条记录能不能定到实例」与「它属于哪个 pid」
    是两件事，混成一件就会让人以为旧条目和新条目一样可信。
    """
    out = []
    for key, entry in _load_state().items():
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        pid = key_pid(key)
        item["pid"] = pid if pid is not None else 0
        item["key_shape"] = "pid@start" if "@" in str(key) else "pid"
        if pid is None:
            item["key_unreadable"] = True
        out.append(item)
    return sorted(out, key=lambda x: -int(x.get("ts") or 0))


#: 一次进程枚举至少要有这么多条才敢据此**删除**记录。Windows 正常开机后必有
#: 几十上百个进程；返回个位数说明枚举本身不可信（被拦、被截、系统刚起步），
#: 这时候「进程不在列表里」不能当成「进程不在了」（ISS-059 的三态口径）。
MIN_PLAUSIBLE_PROCESS_COUNT = 20


def prune_dead(processes: list[dict] | None = None,
               min_plausible: int = MIN_PLAUSIBLE_PROCESS_COUNT) -> dict:
    """删掉「已经不可能是本工具遗留改动」的改动前快照条目。

    为什么需要：`forget()` 只在**恢复成功**那一条路上被调用过。进程自己退出时，
    它带的亲和性/优先级随进程一起消失（那份快照从此没有任何用处），但记录留在盘上 ——
    用一次记一次，只增不减。三个后果：`tracked()` 的清单越来越长、
    面板里挂着几百个"已退出"的条目，而**pid 空间是有限的**（本机 32 线程、
    pid 按 4 递增到 ~6.5 万），死记录越多，ISS-090 那种「pid 撞上一个陌生实例」
    的概率就越高 —— 现在虽然会被陈旧判定拒掉，但拒掉的代价是用户点一次「恢复」
    什么也没发生，这不该靠概率去避免。

    只在能**可信地**列出进程时才动手：
    - 枚举抛错 ⇒ 一条不删，如实报失败；
    - 枚举结果少得可疑（< `min_plausible`）⇒ 一条不删，并报出这个数；
    - 写盘失败 ⇒ 内存与盘上都保持原样（先算再写）。
    """
    data = _load_state()
    if not data:
        return Result.skipped("没有待清理的改动前快照").as_dict()
    if processes is None:
        try:
            processes = list_processes(include_idle=True)
        except Exception as exc:  # noqa: BLE001 - 读不到进程表就不许猜「进程都不在了」
            return Result.failure(
                f"读不到进程表，本次一条都没清理：{type(exc).__name__}: {exc}").as_dict()
    alive = {int(p.get("pid") or 0) for p in processes}
    if len(alive) < min_plausible:
        return Result.failure(
            f"进程枚举只拿到 {len(alive)} 条，少到不可信，本次一条都没清理").as_dict()
    doomed = [k for k in data
              if key_pid(k) is None or key_pid(k) not in alive]
    if not doomed:
        return Result.skipped(f"{len(data)} 条快照对应的进程都还在，无需清理").as_dict()
    kept = {k: v for k, v in data.items() if k not in set(doomed)}
    if not _save_state(kept):
        return Result.failure(
            f"清理写入失败，{len(doomed)} 条死快照原样保留").as_dict()
    return Result(ok=True,
                  msg=f"清理掉 {len(doomed)} 条已退出进程的改动前快照（保留 {len(kept)} 条）",
                  extra={"pruned": len(doomed), "kept": len(kept)}).as_dict()


# ---------------------------------------------------------------- 应用 / 恢复

def apply(pid: int, *, logicals: list[int] | None = None, priority: int | None = None,
          io: int | None = None, memory: int | None = None,
          cpusets: list[int] | None = None) -> dict:
    """按需设置亲和性 / 优先级 / IO 优先级 / 内存优先级 / 进程 CPU Set 集合。

    `cpusets` 是**第五种改动**（软绑，S3）：给的是 `cpu_set_id` 列表而不是逻辑编号，
    与 `logicals` 的硬掩码互斥由调用方（:func:`apply_compiled` 按编译产物的 `soft`
    标志分派）负责，这里不替你判 —— 同一次调用里两个都给，语义本身就是矛盾的
    （一个说"只能在这些核上跑"，一个说"允许在这些 CPU Set 上跑"）。

    先记原值快照（落盘 + 事务内备份），再逐项写入并回读校验；任一项失败即回滚
    本次已写入的项。返回 ``{"ok", "msg", ...}``。
    """
    from ...core.framework.write_txn import WriteTxn

    if (logicals is None and priority is None and io is None and memory is None
            and cpusets is None):
        return {"ok": False, "msg": "没有选择任何要应用的设置"}
    if logicals is not None and cpusets is not None:
        # 不能"两个都写、后写的覆盖先写的"：那会让回读比对看着一致而实际语义被偷换
        return Result.failure('同一次应用不能既给硬掩码编号又给 CPU Set 标识；'
                              '请按编译产物的 soft 标志二选一').as_dict()

    before = read_state(pid)
    if before.get("error"):
        return {"ok": False, "msg": before["error"]}

    # 拓扑检查必须在**落快照之前**：跨组机器上这一笔一定会被拒，若先写了
    # sched_state.json，用户台账里就多了一条"本工具改过这个进程"的记录，
    # 而它什么都没改（restore 会去恢复一个从没被改过的进程）。
    threads: list[dict] = []
    if logicals is not None:
        try:
            threads = cpu_threads()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "msg": f"读取 CPU 拓扑失败：{type(exc).__name__}: {exc}"}
        ok, why = affinity_writable(threads)
        if not ok:
            # 走 Result 而不是手写 ok 字面量：R2/R2b 两条棘轮要求产品代码里的
            # ok 结果字面量数量**恰好等于基线**，新增一处就得改一次基线数字。
            return Result.failure(why).as_dict()

    # 改动前快照必须覆盖四种改动里的**任意一种**：`restore(pid)` 完全依赖这份落盘
    # 快照，而原先的条件是 `logicals is not None` ⇒ 用户不勾 CPU 亲和性、只把进程
    # 调成「高」优先级，改动确实生效了，点「恢复」却报「没有该进程的改动前快照」，
    # 本工具再也恢复不了它（只能等进程自己退出）。
    # 首写为准**只对同一个进程实例成立**：pid 会被 Windows 复用，旧实例留下的死快照
    # 既不能当作当前实例的原值（那等于把别人的原值写上去），也不该占着这个键不放。
    # 「这条快照还属于当前实例吗」的判定只有一份口径 —— `snapshot_is_stale()`（ISS-090）。
    name = _process_name(pid)
    start = _process_start_time(pid)
    want_key = proc_state_key(pid, start)
    legacy_key = str(int(pid))
    data = _load_state()
    found_key, base, usable = _entries_for_pid(data, pid, name, start)
    changed = False
    if base is None or not usable:
        # 没有记录，或记录属于**上一个**用过这个 pid 的实例 ⇒ 给当前实例另起一份
        data[want_key] = {
            "ts": int(time.time()),
            "name": name,
            "start": start,
            "affinity": before.get("affinity"),
            "priority": before.get("priority"),
            "io": before.get("io"),
            "memory": before.get("memory"),
            "cpusets": before.get("cpusets"),
        }
        changed = True
    elif found_key != want_key:
        # 命中的是旧键、而且就是当前实例 ⇒ 把条目**原样搬**到实例级键（一个字段都不改）。
        # 重采一遍会把"上一次应用改过的值"记成原始设置 —— 那是恢复语义的反面。
        data[want_key] = dict(base)
        changed = True
    # 第三种情况（复合键上已有本实例的记录）什么都不做：首写为准
    if changed and legacy_key in data and want_key != legacy_key:
        # 旧键腾掉：它要么刚被搬走，要么记的是一个已经不可能被恢复的上一实例
        # （`restore` 对它的回答永远是"对不上号，已拒绝"，留着只是让清单说谎）
        data.pop(legacy_key, None)
    if changed and not _save_state(data):
        return {"ok": False, "msg": "改动前快照写入失败，已拒绝修改进程调度设置"}

    txn = WriteTxn("sched", f"apply:{pid}")
    if logicals is not None:
        mask = logicals_to_mask(logicals)
        txn.backup(("sched", pid, "affinity"), before.get("affinity"))
        txn.write("CPU 亲和性",
                  lambda: _write_affinity(pid, list(logicals), threads),
                  target=("sched", pid, "affinity"),
                  restore=lambda m=before.get("affinity"): _restore_affinity(pid, m),
                  read_back=lambda: read_state(pid).get("affinity"),
                  expect=mask)
    if priority is not None:
        txn.backup(("sched", pid, "priority"), before.get("priority"))
        txn.write("进程优先级",
                  lambda: _write_priority(pid, priority),
                  target=("sched", pid, "priority"),
                  restore=lambda v=before.get("priority"): v is not None and _write_priority(pid, v),
                  read_back=lambda: read_state(pid).get("priority"),
                  expect=priority)
    if io is not None:
        txn.backup(("sched", pid, "io"), before.get("io"))
        txn.write("I/O 优先级",
                  lambda: _write_io(pid, io),
                  target=("sched", pid, "io"),
                  restore=lambda v=before.get("io"): v is not None and _write_io(pid, v),
                  read_back=lambda: read_state(pid).get("io"),
                  expect=io)
    if memory is not None:
        txn.backup(("sched", pid, "memory"), before.get("memory"))
        txn.write("内存优先级",
                  lambda: _write_memory(pid, memory),
                  target=("sched", pid, "memory"),
                  restore=lambda v=before.get("memory"): v is not None and _write_memory(pid, v),
                  read_back=lambda: read_state(pid).get("memory"),
                  expect=memory)

    if cpusets is not None:
        if before.get("cpusets") is None:
            # 「读不到原值就不动手」：全仓铁律（同 affinity_writable 的第二条理由）。
            # 老 Windows 没有这对导出、或这次读失败 —— 没有原值就意味着这笔写不可恢复。
            return Result.failure(
                "读不到进程当前的 CPU Set 集合（本机可能不支持软绑，或这次读取失败）；"
                "没有原值可恢复，已拒绝修改").as_dict()
        want = sorted({int(i) for i in cpusets})
        txn.backup(("sched", pid, "cpusets"), before.get("cpusets"))
        txn.write('CPU Set 集合',
                  lambda v=want: _write_cpu_sets(pid, v),
                  target=("sched", pid, "cpusets"),
                  restore=lambda v=before.get("cpusets"): _write_cpu_sets(pid, v),
                  read_back=lambda: read_cpu_sets(pid),
                  expect=want)

    res = txn.commit()
    out = res.as_dict()
    out["pid"] = pid
    return out


def apply_compiled(pid: int, compiled, *, priority: int | None = None,
                   io: int | None = None, memory: int | None = None) -> dict:
    """把编译产物落到进程上：`compiled.soft` 决定写软绑（CPU Sets）还是硬掩码。

    为什么这条分派放在执行侧而不是让面板 / 轮询各自判一次：
    「意图 → 集合 → 写法」是一条链，**编译说软绑、执行器写硬掩码**这种错配在两侧
    各写一遍时迟早出现（同 ISS-076/150/166 那一族：一个口径散成多份）。
    产物里带 `soft` 标志，就是让"怎么写"这件事只有一个出处。
    """
    if not compiled.ok:
        why = compiled.reasons[0] if compiled.reasons else "编译未通过"
        return Result.failure(f'这份编译产物不可用（{compiled.code}）：{why}').as_dict()
    if compiled.soft:
        if not compiled.cpu_set_ids:
            return Result.failure(
                '产物说走软绑却没给出任何 CPU Set 标识，已拒绝应用').as_dict()
        return apply(pid, cpusets=list(compiled.cpu_set_ids),
                     priority=priority, io=io, memory=memory)
    if not compiled.logicals:
        return Result.failure('产物是空集合，已拒绝应用（空掩码会让进程一个核都跑不上）').as_dict()
    return apply(pid, logicals=list(compiled.logicals),
                 priority=priority, io=io, memory=memory)


def _restore_affinity(pid: int, mask: int | None) -> bool:
    """按掩码恢复亲和性（不落盘、不递归走事务）。"""
    if mask is None:
        return False
    logicals = mask_to_logicals(mask)
    if not logicals:
        return False
    return _write_affinity(pid, logicals, cpu_threads())


#: 恢复时逐字段回写的顺序与中文名（与 :func:`apply` 的四步一一对应）
_RESTORE_FIELDS = (
    ("affinity", "CPU 亲和性"),
    ("priority", "进程优先级"),
    ("io", "I/O 优先级"),
    ("memory", "内存优先级"),
    ("cpusets", "CPU Set 集合"),
)


def restore(pid: int) -> dict:
    """把该进程恢复到本工具改动前的状态。

    快照里**存在的每一项原值**各自走一次 `backup(当前值) → 写回原值 → 读回比对`，
    整体交给 F2：中途有失败就逆序回滚本次已恢复的项；只要没全部成功就**保留快照**
    （下次还能重试），全成功才 `forget`。

    改之前这三件事都不成立（一次改动同时关掉两个洞）：它先调 :func:`apply`，而只改过
    亲和性的进程四项里只有 affinity 有值、其余三个都是 `None` ⇒ `apply` 直接早退
    「没有选择任何要应用的设置」，于是**恢复其实做完了却谎报失败**；而那条早退也让
    `forget` 不执行 ⇒ 快照永久残留。亲和性本身更是走了一条**事务之外**的
    `_restore_affinity()`：没有备份护栏、**没有写后复读**；它失败时 `apply` 已写下的
    那三项不回滚 ⇒ 半恢复。同族教训：ISS-026/044/046。
    """
    from ...core.framework.write_txn import WriteTxn

    entry = saved(pid)
    if not entry:
        return {"ok": False, "msg": "没有该进程的改动前快照（可能未用本工具改过）"}
    if snapshot_is_stale(entry, _process_name(pid), _process_start_time(pid)):
        # 走到这里说明这个 pid 现在是**另一个**进程实例（pid 被复用了）：
        # 那份原值从来不是它的，写上去等于凭空造一个状态 —— 而且用户以为自己在「恢复」。
        return Result.failure(
            f"改动前快照与当前进程对不上号（快照记的是 {entry.get('name') or '无名'}，"
            f"pid {pid} 可能已被复用），已拒绝恢复").as_dict()

    wanted = [(key, label) for key, label in _RESTORE_FIELDS if entry.get(key) is not None]
    if not wanted:
        # 一个原值都没记上 = 当时就读取失败，**不是**"这台机器没被本工具改过"。
        # 既不写也不清：让清单如实挂着它，等进程退出后由 prune_dead 回收（ISS-059 口径）。
        return Result.skipped(
            "改动前快照里没有记录任何原值（当时读取失败），未做任何恢复").as_dict()

    current = read_state(pid)
    if current.get("error"):
        return Result.failure(current["error"]).as_dict()

    def _write_field(key: str, value):
        """把一个原值写回去。`value is None` ⇒ 直接 False（回滚位不许凭空写一个空值）。"""
        if value is None:
            return False
        if key == "affinity":
            return _restore_affinity(pid, value)
        if key == "priority":
            return _write_priority(pid, value)
        if key == "io":
            return _write_io(pid, value)
        if key == "cpusets":
            # 空列表是"清掉软绑"这个**有内容**的动作，不能与 None（没有原值）混为一谈；
            # 上面 `value is None` 那一行已经把 None 挡住了，这里收到的必然是列表。
            return _write_cpu_sets(pid, value)
        return _write_memory(pid, value)

    txn = WriteTxn("sched", f"restore:{pid}")
    for key, label in wanted:
        target = ("sched", pid, "restore", key)
        txn.backup(target, current.get(key))
        txn.write(label,
                  lambda k=key, v=entry[key]: _write_field(k, v),
                  target=target,
                  restore=lambda k=key, v=current.get(key): _write_field(k, v),
                  read_back=lambda k=key: read_state(pid).get(k),
                  expect=entry[key])

    res = txn.commit()
    out = res.as_dict()
    out["pid"] = pid
    if res.ok:
        forget(pid)
        out["msg"] = f"已恢复进程 {entry.get('name') or pid} 的调度设置"
    else:
        out["msg"] = f"{out.get('msg') or '恢复未完成'}（快照已保留，可重试）"
    return out


def _process_name(pid: int) -> str:
    for item in list_processes(include_idle=True):
        if item["pid"] == pid:
            return item["name"]
    return ""


def label_of(mapping: dict[str, int], value: int | None, default: str = "—") -> str:
    """把数值档位翻回中文标签（面板显示用；找不到就显示原值）。"""
    if value is None:
        return default
    for name, number in mapping.items():
        if number == value:
            return name
    return str(value)


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# apply/restore 的 pid 与改动字段在调用期才确定，故登记**模板声明**：固定一份真实
# 形状的进程与五字段（亲和性/优先级/IO/内存/CPU Set），逐点契约与现有 txn.write
# 一致；真实步骤由 apply()/restore() 现展开，现有函数体一行未动。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)

#: 声明模板占位 pid（绝不执行）；真实 pid 来自调用方。
_DECL_PID = -1
#: 模板原值：与 apply()/restore() 的 before 快照同形状。
_DECL_BEFORE = {
    "affinity": 1,
    "priority": 0,
    "io": 0,
    "memory": 0,
    "cpusets": [0],
}


def _decl_write_field(key: str, value):
    """声明模板里"把某字段原值写回"的分派，与 restore() 内嵌的 _write_field 同构。"""
    if key == "affinity":
        return _restore_affinity(_DECL_PID, value)
    if key == "priority":
        return _write_priority(_DECL_PID, value)
    if key == "io":
        return _write_io(_DECL_PID, value)
    if key == "cpusets":
        return _write_cpu_sets(_DECL_PID, value)
    return _write_memory(_DECL_PID, value)


def _build_apply_operation() -> OperationDescriptor:
    pid = _DECL_PID
    # (target, label, do_write, restore, read_back, expect)；expect 取真实目标值。
    specs = (
        (("sched", pid, "affinity"), "CPU 亲和性",
         lambda: _write_affinity(pid, [0], None),
         lambda: _restore_affinity(pid, _DECL_BEFORE["affinity"]),
         lambda: read_state(pid).get("affinity"), 1),
        (("sched", pid, "priority"), "进程优先级",
         lambda: _write_priority(pid, _DECL_BEFORE["priority"]),
         lambda: _write_priority(pid, _DECL_BEFORE["priority"]),
         lambda: read_state(pid).get("priority"), _DECL_BEFORE["priority"]),
        (("sched", pid, "io"), "I/O 优先级",
         lambda: _write_io(pid, _DECL_BEFORE["io"]),
         lambda: _write_io(pid, _DECL_BEFORE["io"]),
         lambda: read_state(pid).get("io"), _DECL_BEFORE["io"]),
        (("sched", pid, "memory"), "内存优先级",
         lambda: _write_memory(pid, _DECL_BEFORE["memory"]),
         lambda: _write_memory(pid, _DECL_BEFORE["memory"]),
         lambda: read_state(pid).get("memory"), _DECL_BEFORE["memory"]),
        (("sched", pid, "cpusets"), "CPU Set 集合",
         lambda: _write_cpu_sets(pid, [0]),
         lambda: _write_cpu_sets(pid, _DECL_BEFORE["cpusets"]),
         lambda: read_cpu_sets(pid), [0]),
    )
    return OperationDescriptor(
        id="sched.process_apply.decl",
        module="modules.sched.engine",
        title="修改进程调度设置（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=tuple(
            OpStep(name=label, do_write=dw, restore=rs, target=target,
                   read_back=rb, expect=exp,
                   read_before=lambda k=k: read_state(pid).get(k))
            for k, (target, label, dw, rs, rb, exp) in zip(
                ("affinity", "priority", "io", "memory", "cpusets"), specs)
        ),
    )


def _build_restore_operation() -> OperationDescriptor:
    pid = _DECL_PID
    return OperationDescriptor(
        id="sched.process_restore.decl",
        module="modules.sched.engine",
        title="恢复进程调度设置（restore 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=tuple(
            OpStep(
                name=label,
                do_write=lambda k=key, v=_DECL_BEFORE[key]: _decl_write_field(k, v),
                target=("sched", pid, "restore", key),
                restore=lambda k=key, v=_DECL_BEFORE[key]: _decl_write_field(k, v),
                read_back=lambda k=key: read_state(pid).get(k),
                expect=_DECL_BEFORE[key],
                read_before=lambda k=key: read_state(pid).get(k),
            )
            for key, label in _RESTORE_FIELDS
        ),
    )


register_operation(_build_apply_operation())
register_operation(_build_restore_operation())
