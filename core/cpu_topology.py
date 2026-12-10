"""CPU topology discovery via ``GetLogicalProcessorInformationEx``.

Builds a compact model of the machine: physical cores, logical threads, and
(where the OS exposes it) the performance / efficiency (P-core / E-core)
split. Falls back to the legacy ``GetLogicalProcessorInformation`` when the Ex
variant is unavailable (older Windows).
"""
from __future__ import annotations

import ctypes
import winreg
from ctypes import wintypes

from .cpu_mask import mask_to_logicals
from .log import get_logger

logger = get_logger()

_kernel32 = ctypes.windll.kernel32

# 规范 Win32 签名：GetLogicalProcessorInformation(Ex) 的返回值为 BOOL，
# 输出缓冲以 void* 传入（ctypes 会自动适配 create_string_buffer）。
_kernel32.GetLogicalProcessorInformationEx.restype = wintypes.BOOL
_kernel32.GetLogicalProcessorInformationEx.argtypes = [
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.GetLogicalProcessorInformation.restype = wintypes.BOOL
_kernel32.GetLogicalProcessorInformation.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
]

# LOGICAL_PROCESSOR_RELATIONSHIP
RelationProcessorCore = 0

# PROCESSOR_RELATIONSHIP flags
LFR_SMT = 0x01  # more than one logical processor per core (Hyper-Threading)


class _GROUP_AFFINITY(ctypes.Structure):
    _fields_ = [
        ("Mask", ctypes.c_uint64),
        ("Group", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort * 3),
    ]


class _PROCESSOR_RELATIONSHIP(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_byte),
        ("EfficiencyClass", ctypes.c_byte),
        ("Reserved", ctypes.c_byte * 20),
        ("GroupCount", ctypes.c_ushort),
        ("GroupMask", _GROUP_AFFINITY),
    ]


class _SYS_LPI_EX(ctypes.Structure):
    _fields_ = [
        ("Relationship", ctypes.c_int),
        ("Size", ctypes.c_ulong),
        ("Processor", _PROCESSOR_RELATIONSHIP),
    ]


_cache: dict | None = None


def get_cpu_vendor() -> str:
    """Return ``'Intel'`` / ``'AMD'`` / ``'ARM'`` / ``'Unknown'`` from the real CPU.

    Reads the CPU brand string from the registry (present on all Windows
    installs), which is a reliable vendor signal independent of the OS-reported
    efficiency class.
    """
    brand = ""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        )
        try:
            val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            brand = str(val)
        finally:
            winreg.CloseKey(key)
    except OSError as exc:
        logger.debug("read cpu brand failed: %s", exc)
    low = brand.lower()
    if "intel" in low:
        return "Intel"
    if "amd" in low:
        return "AMD"
    if "arm" in low or "qualcomm" in low or "apple" in low:
        return "ARM"
    return "Unknown"


def classify_cores(cores: list[dict], vendor: str) -> list[dict]:
    """原地给每个核打 ``is_e_core`` 并返回同一列表（纯函数，便于喂合成拓扑测方向）。

    判据方向**照微软文档**，不是猜的：
    ``SYSTEM_CPU_SET_INFORMATION.CpuSet.EfficiencyClass`` 的原话是
    “CPU Sets with **higher numerical values** of this field have home processors that
    are **faster but less power-efficient** than ones with lower values”，
    即**数值大 = 性能核、数值小 = 能效核**。

    改前形态把方向写反了（``is_e_core = efficiency > min``）⇒ Intel 12 代及以后的
    混合架构机器上，电源页显示的 ``(P n / E m)`` 两个数是**对调**的（ISS-087）。
    两档以上时非最高档一律算能效核：本工具只做粗分类，不替 Windows 命名第三档。
    AMD / ARM 一律不区分（本机 AMD 全部 EfficiencyClass = 0，按大小分类会把
    CPPC 首选核误标成 E 核）。
    """
    if vendor in ("Intel", "Unknown") and cores:
        top = max(c["efficiency"] for c in cores)
        for c in cores:
            c["is_e_core"] = c["efficiency"] < top
    else:
        for c in cores:
            c["is_e_core"] = False
    return cores


def summarize_topology(cores: list[dict], vendor: str) -> dict:
    """把核列表汇成对外的结果字典（**纯函数**：`groups` / `partial_group_view` 的推导都在这）。

    单独抽出来的理由：这两个字段是 ISS-087 的一半，而真机（单组）永远测不出
    「groups 是不是从 GroupCount 推出来的」——写死 1 在本机照样绿。放进纯函数
    就能用合成拓扑钉住（同 `modules/sched/engine.preferred_group` 的处理）。
    """
    classify_cores(cores, vendor)
    groups = max((c.get("group_count", 1) or 1 for c in cores), default=1)
    return {
        "vendor": vendor,
        "physical_cores": len(cores),
        "logical_threads": sum(len(c["logical"]) for c in cores),
        "groups": groups,
        "partial_group_view": groups > 1,
        "cores": cores,
    }


def get_cpu_topology(force: bool = False) -> dict:
    """Return a dict describing cores / threads / efficiency classes.

    Result shape::

        {
            "physical_cores": int,
            "logical_threads": int,
            "groups": int,
            "partial_group_view": bool | None,
            "cores": [{"index", "mask", "logical": [...], "efficiency", "smt",
                       "group_count", "is_e_core"}],
        }

    The result is cached at module level so repeated callers (multiple panels,
    the power panel, etc.) don't re-query the kernel every time.
    Pass ``force=True`` to re-read after a hot-add / configuration change.

    ``partial_group_view`` 三态：True = 本机跨处理器组，而本模块的 ``mask`` /
    ``logical`` 只读到每组的第一份掩码 ⇒ **核数不完整**；False = 单组，数是全的；
    None = 走的是不支持组的旧 API，无从判断。
    """
    global _cache
    if not force and _cache is not None:
        return _cache
    buf = ctypes.create_string_buffer(0)
    length = wintypes.DWORD(0)
    # First call: query required buffer size.
    _kernel32.GetLogicalProcessorInformationEx(
        RelationProcessorCore, buf, ctypes.byref(length)
    )
    if length.value == 0:
        logger.warning("GetLogicalProcessorInformationEx returned no size")
        return _legacy_topology()

    buf = ctypes.create_string_buffer(length.value)
    ok = _kernel32.GetLogicalProcessorInformationEx(
        RelationProcessorCore, buf, ctypes.byref(length)
    )
    if not ok:
        logger.warning("GetLogicalProcessorInformationEx failed, falling back")
        return _legacy_topology()

    cores: list[dict] = []
    offset = 0
    while offset + ctypes.sizeof(_SYS_LPI_EX) <= length.value:
        entry = _SYS_LPI_EX.from_buffer_copy(buf, offset)
        size = entry.Size
        proc = entry.Processor
        mask = proc.GroupMask.Mask
        logical = mask_to_logicals(mask)
        cores.append(
            {
                "index": len(cores),
                "mask": mask,
                "logical": logical,
                "efficiency": proc.EfficiencyClass,
                "smt": bool(proc.Flags & LFR_SMT),
                # `GroupMask` 在结构体里是**变长数组**（长度 = GroupCount），而本模块
                # 只声明了一份；所以 mask/logical 只覆盖第一个组。GroupCount 如实带出去，
                # 让下面的 partial_group_view 去说"这个数不完整"，而不是假装它是全的。
                "group_count": proc.GroupCount,
            }
        )
        offset += size

    result = summarize_topology(cores, get_cpu_vendor())
    _cache = result
    return result


def _legacy_topology() -> dict:
    """Fallback using the non-Ex API (no efficiency info).

    这条分支在 2026-10-14 之前**一次都没成功执行过**（见 ISS-160）：它引用的
    `ctypes.c_dword` 不存在，进函数即 ``AttributeError``。修好名字之后还要对上条目
    布局——布局是**本机反推**的，不是照抄某个版本的头文件：拿 Ex 路径的地面真值
    （同一台机器的核数、线程数、每核掩码）去试所有能整除总长的步长，唯一逐条对上的
    组合是「`ProcessorMask` 在 +0、`Relationship` 在 +8、条目 32 字节」。
    """
    length = wintypes.DWORD(0)
    _kernel32.GetLogicalProcessorInformation(None, ctypes.byref(length))
    vendor = get_cpu_vendor()
    if length.value == 0:
        return _legacy_empty(vendor, "GetLogicalProcessorInformation 没给出缓冲区大小")

    buf = ctypes.create_string_buffer(length.value)
    if not _kernel32.GetLogicalProcessorInformation(buf, ctypes.byref(length)):
        return _legacy_empty(vendor, "GetLogicalProcessorInformation 调用失败")

    records = _parse_legacy_records(buf, length.value)
    if records is None:
        # 布局不合就不猜：宁可报"读不出"，也不要拿半对的核数去显示（ISS-059 同族）。
        return _legacy_empty(vendor, f"缓冲区 {length.value} 字节按条目 "
                                     f"{_LEGACY_ENTRY_BYTES} 字节切不出整数条")

    cores: list[dict] = []
    for mask, rel in records:
        if rel != RelationProcessorCore:
            continue
        logical = mask_to_logicals(mask)
        cores.append(
            {
                "index": len(cores),
                "mask": mask,
                "logical": logical,
                "efficiency": 0,          # 旧 API 没有能效信息
                "smt": len(logical) > 1,
                # 旧 API 没有组的概念，但键必须与 Ex 路径同形：消费方按同一套字段读
                # （缺键不会 KeyError——它们都用 .get，但"两条路径形状一致"这件事本身
                # 得有个判据守着，否则下一次加字段又会只补一条路径）。
                "group_count": 1,
                "is_e_core": False,
            }
        )
    if not cores:
        return _legacy_empty(vendor, "旧 API 的返回里没有一条 ProcessorCore 记录")
    return {
        "vendor": vendor,
        "physical_cores": len(cores),
        "logical_threads": sum(len(c["logical"]) for c in cores),
        "groups": 1,
        "partial_group_view": None,       # 旧 API 无从判断数是否完整（不是 False）
        "cores": cores,
    }


def _legacy_empty(vendor: str, why: str) -> dict:
    """读不出拓扑时的返回值：0 核 + 一条告警，不假装这是一台 0 核机器。"""
    logger.warning("CPU 拓扑读不出（legacy 路径）：%s", why)
    return {
        "vendor": vendor,
        "physical_cores": 0,
        "logical_threads": 0,
        "groups": 1,
        "partial_group_view": None,
        "cores": [],
    }


#: legacy `LOGICAL_PROCESSOR_INFORMATION` 的条目布局（本机实测反推，见上）
_LEGACY_ENTRY_BYTES = 32
_LEGACY_RELATION_OFFSET = 8


def _parse_legacy_records(buf: ctypes.Array, total: int) -> list[tuple[int, int]] | None:
    """纯函数：把 legacy 缓冲区切成 ``[(ProcessorMask, Relationship)]``。

    切不出整数条（总长不匹配条目大小）返回 ``None``；`Relationship` 大到明显不是枚举
    （> 0xFF）同样返回 ``None``。**注意这条自检的射程**：本机实测"步长写成 64"这种
    错法**不会**被 0xFF 那道拦下（它给出 {0:9, 2:25}，关系值全都合法，只有核数是错的），
    所以真正钉住布局的是 `tests/test_cpu_topology.py` 里"legacy 必须与 Ex 地面真值逐条
    相等"那条断言，不是这里的守卫。
    """
    if total <= 0 or total % _LEGACY_ENTRY_BYTES:
        return None
    out: list[tuple[int, int]] = []
    for off in range(0, total, _LEGACY_ENTRY_BYTES):
        mask = ctypes.cast(ctypes.byref(buf, off),
                           ctypes.POINTER(ctypes.c_ulonglong)).contents.value
        rel = ctypes.cast(ctypes.byref(buf, off + _LEGACY_RELATION_OFFSET),
                          ctypes.POINTER(ctypes.c_ulong)).contents.value
        if rel > 0xFF:
            return None
        out.append((mask, rel))
    return out
