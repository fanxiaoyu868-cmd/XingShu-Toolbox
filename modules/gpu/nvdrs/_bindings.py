"""nvapi 绑定层：结构体、常量、函数指针缓存与 DLL 加载。

从 ``modules/gpu/nvdrs.py`` 分层拆出（逻辑原样搬移，勿改偏移/位序/序号）。
"""
from __future__ import annotations

import ctypes
import threading

from ....core.log import get_logger

logger = get_logger()

# --------------------------------------------------------------------------
# nvapi 接口 ID（NVIDIA 公开接口表常量）
# --------------------------------------------------------------------------
_IID_INITIALIZE = 0x0150E828
_IID_UNLOAD = 0xD22BDD7E
_IID_DRS_CREATE_SESSION = 0x0694D52E
_IID_DRS_DESTROY_SESSION = 0xDAD9CFF8
_IID_DRS_LOAD_SETTINGS = 0x375DBD6B
_IID_DRS_SAVE_SETTINGS = 0xFCBC7E14
_IID_DRS_FIND_PROFILE_BY_NAME = 0x7E4A9A0B
_IID_DRS_CREATE_PROFILE = 0xCC176068
_IID_DRS_GET_PROFILE_INFO = 0x61CD6FD6
_IID_DRS_ENUM_PROFILES = 0xBC371EE0
_IID_DRS_SET_SETTING = 0x577DD202
_IID_DRS_GET_SETTING = 0x73BF8338
_IID_DRS_ENUM_SETTINGS = 0xAE3039DA
_IID_DRS_DELETE_PROFILE_SETTING = 0xE4A26362
_IID_DRS_CREATE_APPLICATION = 0x4347A9DE
_IID_DRS_GET_APPLICATION_INFO = 0xED1F8C69
_IID_DRS_ENUM_APPLICATIONS = 0x7FA2173A

_NVAPI_UNICODE_STRING_MAX = 2048
_NVAPI_BINARY_MAX = 4096
_NVAPI_ANSI_STRING_MAX = 4096
_NVAPI_GPU_SUPPORT_LEN = 32

#: NvAPI_Status 常见取值（依 NVIDIA nvapi_lite_common.h 与公开 DRS 段枚举实测校准）
_NVAPI_STATUS_TEXT = {
    0: "成功 (NVAPI_OK)",
    -1: "一般性错误 (NVAPI_ERROR)",
    -2: "库未找到 (NVAPI_LIBRARY_NOT_FOUND)",
    -3: "接口未实现 (NVAPI_NO_IMPLEMENTATION)",
    -4: "API 未初始化 (NVAPI_API_NOT_INITIALIZED)",
    -5: "参数无效 (NVAPI_INVALID_ARGUMENT)",
    -6: "未找到 NVIDIA 设备 (NVAPI_NVIDIA_DEVICE_NOT_FOUND)",
    -7: "枚举结束 (NVAPI_END_ENUMERATION)",
    -8: "句柄无效 (NVAPI_INVALID_HANDLE)",
    -9: "结构体版本不兼容 (NVAPI_INCOMPATIBLE_STRUCT_VERSION)",
    -10: "句柄已失效 (NVAPI_HANDLE_INVALIDATED)",
    -116: "参数超出最大长度 (NVAPI_ARGUMENT_EXCEED_MAX_SIZE)",
    -124: "需要重启 (NVAPI_REQUIRES_REBOOT)",
    -137: "当前用户不是管理员 (NVAPI_INVALID_USER_PRIVILEGE)",
    -156: "驱动未运行 (NVAPI_DRIVER_NOTRUNNING)",
    -157: "需要重载驱动 (NVAPI_ERROR_DRIVER_RELOAD_REQUIRED)",
    -158: "不允许的设置 (NVAPI_SET_NOT_ALLOWED)",
    -160: "设置不存在 (NVAPI_SETTING_NOT_FOUND)",
    -163: "Profile 不存在 (NVAPI_PROFILE_NOT_FOUND)",
    -164: "Profile 名重复 (NVAPI_PROFILE_NAME_IN_USE)",
    -165: "Profile 名为空 (NVAPI_PROFILE_NAME_EMPTY)",
    -166: "可执行文件未关联 (NVAPI_EXECUTABLE_NOT_FOUND)",
    -167: "可执行文件已关联其它 Profile (NVAPI_EXECUTABLE_ALREADY_IN_USE)",
    -168: "数据类型不匹配 (NVAPI_DATATYPE_MISMATCH)",
    -174: "缓冲区不足 (NVAPI_INSUFFICIENT_BUFFER)",
    -175: "拒绝访问 (NVAPI_ACCESS_DENIED)",
    -191: "操作超时 (NVAPI_TIMEOUT)",
}

#: NvAPI_UnicodeString / NvAPI_AnsiString 类型别名
_UNICODE_STR = ctypes.c_wchar * _NVAPI_UNICODE_STRING_MAX
_ANSI_STR = ctypes.c_char * _NVAPI_ANSI_STRING_MAX

#: 设置值类型
_DWORD, _BINARY, _STRING, _WSTRING = 0, 1, 2, 3
_TYPE_TO_NAME = {_DWORD: "dword", _BINARY: "binary", _STRING: "string", _WSTRING: "wstring"}
_NAME_TO_TYPE = {"dword": _DWORD, "binary": _BINARY, "string": _STRING, "wstring": _WSTRING}
_TYPE_TO_XML = {_DWORD: "Dword", _BINARY: "Binary", _STRING: "String", _WSTRING: "String"}
_XML_TO_TYPE = {"Dword": _DWORD, "Binary": _BINARY, "String": _STRING}


class _NvBinarySetting(ctypes.Structure):
    """``NVDRS_BINARY_SETTING``：二进制设置值。"""

    _fields_ = [
        ("length", ctypes.c_uint32),
        ("value", ctypes.c_ubyte * _NVAPI_BINARY_MAX),
    ]


class _NvProfile(ctypes.Structure):
    """``NVDRS_PROFILE_V1`` —— 布局经本机**实测标定**，勿凭头文件猜测。

    实测过程：以 ``GetProfileInfo`` 为探针，扫描 version 字中的 size 字段，
    唯一被驱动接受的值为 **4116**。据此反推布局如下（``_NVAPI_GPU_SUPPORT_LEN``
    实测只占 4 字节，而非文档常见的 32 字节）：

    ==========  ======  ========================
    字段        偏移    说明
    ==========  ======  ========================
    version     0       低16位=sizeof(4116)
    profileName 4       UTF-16，4096 字节
    gpuSupport  4100    实测 4 字节
    isPredefined 4104
    numOfApps   4108
    numOfSettings 4112
    ==========  ======  ========================
    """

    _fields_ = [
        ("version", ctypes.c_uint32),
        ("profileName", _UNICODE_STR),
        ("gpuSupport", ctypes.c_uint32),
        ("isPredefined", ctypes.c_uint32),
        ("numOfApps", ctypes.c_uint32),
        ("numOfSettings", ctypes.c_uint32),
    ]


class _NvApplication(ctypes.Structure):
    """``NVDRS_APPLICATION_V1``。"""

    _fields_ = [
        ("version", ctypes.c_uint32),
        ("isPredefined", ctypes.c_uint32),
        ("appName", _UNICODE_STR),
        ("userFriendlyName", _UNICODE_STR),
        ("launcher", _UNICODE_STR),
        ("fileInFolder", _UNICODE_STR),
    ]


class _NvSetting(ctypes.Structure):
    """``NVDRS_SETTING`` —— 布局经本机**实测标定**（模式值回读法），勿凭头文件猜测。

    实测结论（本机驱动，nvapi64.dll）：

    * 结构体被驱动接受的尺寸是 **12320**（通过 SetSetting 版本校验暴力扫描唯一命中，
      另有 77856 为宽松变体，弃用）；
    * ``settingId`` 位于 **offset 4100**（模式值回读确认）；
    * dword 的**当前值字段位于 offset 8220** —— 恰好是
      ``binaryPredefinedValue``（4120 起、4100 字节）之后。把模式值写到 8220，
      ``GetSetting`` 回读在 8220 命中；写到 4124/8224/8228 均被忽略；
    * ``EnumSettings`` 在本机驱动上对所有尺寸一律失败（预置 profile 不可枚举），
      因此读取一律走 ``GetSetting``（按 SettingID 逐条读取，实测可靠）。

    ==========  ======  =========================================
    字段        偏移    说明
    ==========  ======  =========================================
    version     0       低16位=sizeof(12320)
    settingName 4       UTF-16，4096 字节
    settingId   4100
    settingType 4104    0=dword 1=binary 2=string 3=wstring
    settingLocation 4108
    isCurrentPredefined 4112
    isPredefinedValid   4116
    binaryPredefinedValue 4120（4100 字节）
    u32CurrentValue     8220（实测，dword 当前值）
    binaryCurrentValue  8224（4100 字节，总长收口于 12320）
    ==========  ======  =========================================
    """

    _fields_ = [
        ("version", ctypes.c_uint32),
        ("settingName", _UNICODE_STR),
        ("settingId", ctypes.c_uint32),
        ("settingType", ctypes.c_uint32),
        ("settingLocation", ctypes.c_uint32),
        ("isCurrentPredefined", ctypes.c_uint32),
        ("isPredefinedValid", ctypes.c_uint32),
        ("binaryPredefinedValue", _NvBinarySetting),
        ("u32CurrentValue", ctypes.c_uint32),
        # 尾部 binary 值区实测比头部短 4 字节（总长收口 12320）
        ("binaryCurrentValueLength", ctypes.c_uint32),
        ("binaryCurrentValue", ctypes.c_ubyte * (_NVAPI_BINARY_MAX - 4)),
    ]


def _make_version(struct_cls: type) -> int:
    """返回 ``MAKE_NVAPI_VERSION(struct, 1)``。

    **注意位序**：官方宏是 ``sizeof(type) | ((ver) << 16)`` —— 结构体尺寸在
    **低 16 位**、版本号在**高 16 位**。写成 ``(size << 16) | ver`` 会让所有
    带结构体入参的 DRS 调用一律返回 -9（踩过这个坑，勿改回）。
    """
    return ctypes.sizeof(struct_cls) | (1 << 16)


#: SaveSettings 被驱动以 ACCESS_DENIED 拒绝时的用户指引（实测：58x 系驱动对
#: 非 NVIDIA 签名进程启用 DRS 写入限制，官方 Profile Inspector 同样受影响，
#: 见 github.com/Orbmu2k/nvidiaProfileInspector issue #504，截至 2026-09 无官方解法）
_SAVE_DENIED_HINT = (
    "驱动拒绝了第三方进程的 DRS 写入（NVAPI_ACCESS_DENIED / -175）：当前驱动对"
    "非 NVIDIA 签名进程启用了写入限制，官方 Profile Inspector 同样无法保存。"
    "已知现象：该限制是间歇性的——重启后、NVIDIA App 完全启动之前存在短暂可写窗口，"
    "可在此窗口内重试；即便写入成功，NVIDIA App 接管 DRS 后仍可能覆盖这些设置"
    "（2026-09-06 实测：写入后内容未被保留）。若需长期生效，需等 NVIDIA 放开限制。"
)

def _status_text(code: int) -> str:
    """把 NvAPI_Status 转成中文说明。"""
    return _NVAPI_STATUS_TEXT.get(code, f"未知状态 {code}")


# --------------------------------------------------------------------------
# nvapi 加载与函数指针缓存
# --------------------------------------------------------------------------
#: 注意：必须是**可重入锁**——:func:`_ensure_init` 在持锁状态下调用 :func:`_fn`，
#: 若用普通 Lock 会立即死锁（曾导致 available() 静默挂起）。
_lock = threading.RLock()
_query: ctypes._CFuncPtr | None = None
_fns: dict[int, ctypes._CFuncPtr] = {}
_init_err = ""
_ready = False


def _load_query() -> tuple[object, str]:
    """加载 nvapi64.dll 并取 ``NvAPI_QueryInterface``（**序号 2**）。

    :returns: ``(query_interface_callable, 错误说明)``，失败时第一项为 ``None``
    """
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return None, "仅支持 64 位进程加载 nvapi64.dll。"
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.LoadLibraryW.restype = ctypes.c_void_p
        k32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]
        k32.GetProcAddress.restype = ctypes.c_void_p
        k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        handle = k32.LoadLibraryW(r"C:\Windows\System32\nvapi64.dll")
        if not handle:
            handle = k32.LoadLibraryW("nvapi64.dll")
        if not handle:
            return None, "未能加载 nvapi64.dll（未检测到 NVIDIA 驱动）。"
        # 关键：nvapi 的 QueryInterface 只按序号导出，序号为 2
        addr = k32.GetProcAddress(
            handle, ctypes.cast(ctypes.c_void_p(2), ctypes.c_char_p)
        )
        if not addr:
            return None, "nvapi64.dll 中未找到 QueryInterface（序号 2）。"
        return (
            ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_uint32)(addr),
            "",
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"加载 nvapi 失败：{exc}"


def _fn(iid: int, restype, *argtypes):
    """按接口 ID 取函数指针并缓存（线程安全）。"""
    # 注：_ready 只在 _ensure_init 中赋值，无需在此声明 global
    global _query, _init_err
    with _lock:
        if iid in _fns:
            return _fns[iid]
        if _query is None:
            _query, err = _load_query()
            if _query is None:
                _init_err = err
                return None
        ptr = _query(iid)
        if not ptr:
            logger.debug("nvapi interface 0x%X unavailable", iid)
            return None
        proto = ctypes.WINFUNCTYPE(restype, *argtypes)
        _fns[iid] = proto(ptr)
        return _fns[iid]


def _ensure_init() -> tuple[bool, str]:
    """确保 NvAPI_Initialize 已调用（幂等，线程安全）。"""
    global _ready, _init_err
    if _ready:
        return True, ""
    with _lock:
        if _ready:
            return True, ""
        if _init_err:
            return False, _init_err
        init = _fn(_IID_INITIALIZE, ctypes.c_int32)
        if init is None:
            _init_err = "无法定位 NvAPI_Initialize，驱动接口不可用。"
            return False, _init_err
        st = int(init())
        if st != 0:
            _init_err = f"NvAPI_Initialize 失败：{_status_text(st)}"
            return False, _init_err
        _ready = True
        return True, ""


def available() -> tuple[bool, str]:
    """检测本机驱动配置接口是否可用。

    :returns: ``(是否可用, 中文原因)``；可用时原因为空串。无副作用、可重复调用。
    """
    ok, err = _ensure_init()
    if not ok:
        return False, err
    if _fn(_IID_DRS_CREATE_SESSION, ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p)) is None:
        return False, "当前驱动未提供 DRS 接口（NvAPI_DRS_CreateSession 不可用）。"
    return True, ""
