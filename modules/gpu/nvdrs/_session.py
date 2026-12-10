"""DRS 会话、profile/application 查找与设置读写（原样搬移自 nvdrs.py）。"""
from __future__ import annotations

import base64
import contextlib
import ctypes

from ....core.subproc import NATIVE_ANSI
from ._bindings import (
    _BINARY,
    _DWORD,
    _IID_DRS_CREATE_APPLICATION,
    _IID_DRS_CREATE_PROFILE,
    _IID_DRS_CREATE_SESSION,
    _IID_DRS_DELETE_PROFILE_SETTING,
    _IID_DRS_DESTROY_SESSION,
    _IID_DRS_ENUM_APPLICATIONS,
    _IID_DRS_ENUM_PROFILES,
    _IID_DRS_ENUM_SETTINGS,
    _IID_DRS_FIND_PROFILE_BY_NAME,
    _IID_DRS_GET_PROFILE_INFO,
    _IID_DRS_GET_SETTING,
    _IID_DRS_LOAD_SETTINGS,
    _IID_DRS_SAVE_SETTINGS,
    _IID_DRS_SET_SETTING,
    _NVAPI_BINARY_MAX,
    _NVAPI_UNICODE_STRING_MAX,
    _NvApplication,
    _NvProfile,
    _NvSetting,
    _STRING,
    _TYPE_TO_NAME,
    _UNICODE_STR,
    _WSTRING,
    _fn,
    _make_version,
    _status_text,
)


# --------------------------------------------------------------------------
# 会话封装
# --------------------------------------------------------------------------
class _Session:
    """DRS 会话上下文：进入时 CreateSession + LoadSettings，退出时销毁。"""

    def __init__(self) -> None:
        self.h = ctypes.c_void_p()
        self._ok = False
        self.err = ""

    def __enter__(self) -> _Session:
        create = _fn(
            _IID_DRS_CREATE_SESSION, ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p)
        )
        if create is None:
            self.err = "DRS 接口不可用。"
            return self
        st = int(create(ctypes.byref(self.h)))
        if st != 0:
            self.err = f"创建 DRS 会话失败：{_status_text(st)}"
            return self
        load = _fn(_IID_DRS_LOAD_SETTINGS, ctypes.c_int32, ctypes.c_void_p)
        if load is not None:
            st = int(load(self.h))
            if st != 0:
                self.err = f"加载驱动设置失败：{_status_text(st)}"
                return self
        self._ok = True
        return self

    def save(self) -> int:
        """把改动写回驱动数据库，返回状态码。"""
        save = _fn(_IID_DRS_SAVE_SETTINGS, ctypes.c_int32, ctypes.c_void_p)
        if save is None:
            return -3
        return int(save(self.h))

    def __exit__(self, *_exc) -> None:
        if self.h:
            destroy = _fn(_IID_DRS_DESTROY_SESSION, ctypes.c_int32, ctypes.c_void_p)
            if destroy is not None:
                with contextlib.suppress(Exception):  # noqa: BLE001
                    destroy(self.h)
            self.h = ctypes.c_void_p()


# --------------------------------------------------------------------------
# profile / application 查找
# --------------------------------------------------------------------------
def _find_profile(sess: _Session, name: str):
    """按名称查找 profile，返回句柄（找不到返回 ``None``）。"""
    f = _fn(
        _IID_DRS_FIND_PROFILE_BY_NAME,
        ctypes.c_int32,
        ctypes.c_void_p,
        _UNICODE_STR,
        ctypes.POINTER(ctypes.c_void_p),
    )
    if f is None:
        return None
    buf = _UNICODE_STR()
    buf.value = name[: _NVAPI_UNICODE_STRING_MAX - 1]
    h = ctypes.c_void_p()
    st = int(f(sess.h, buf, ctypes.byref(h)))
    return h if st == 0 else None


def _profile_info(sess: _Session, h) -> dict:
    """读取 profile 基本信息。"""
    f = _fn(
        _IID_DRS_GET_PROFILE_INFO,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_NvProfile),
    )
    if f is None:
        return {}
    info = _NvProfile()
    info.version = _make_version(_NvProfile)
    if int(f(sess.h, h, ctypes.byref(info))) != 0:
        return {}
    # 注意：c_wchar*N 结构体字段访问直接返回 str（无 .value 属性）
    name = info.profileName if isinstance(info.profileName, str) else str(info.profileName)
    return {
        "name": (name or "\x00").split("\x00")[0],
        "numOfApps": int(info.numOfApps),
        "numOfSettings": int(info.numOfSettings),
    }


def _create_profile(sess: _Session, name: str):
    """创建 profile 并返回句柄（失败返回 ``None``）。"""
    f = _fn(
        _IID_DRS_CREATE_PROFILE,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.POINTER(_NvProfile),
        ctypes.POINTER(ctypes.c_void_p),
    )
    if f is None:
        return None
    info = _NvProfile()
    info.version = _make_version(_NvProfile)
    info.profileName = name[: _NVAPI_UNICODE_STRING_MAX - 1]
    h = ctypes.c_void_p()
    st = int(f(sess.h, ctypes.byref(info), ctypes.byref(h)))
    return h if st == 0 else None


def _profile_has_app(sess: _Session, h_profile, app_exe: str) -> bool:
    """判断 profile 是否已关联某个可执行文件。"""
    f = _fn(
        _IID_DRS_ENUM_APPLICATIONS,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(_NvApplication),
    )
    if f is None:
        return False
    # 优先按 _profile_info 的 numOfApps 分配缓冲；失败/为 0 时用动态扩大重试，
    # 避免固定 8 槽在关联应用较多的 profile 上漏检。
    info = _profile_info(sess, h_profile)
    capacity = max(int(info.get("numOfApps") or 0), 8)
    target = app_exe.lower()
    for _attempt in range(4):
        count = ctypes.c_uint32(capacity)
        arr = (_NvApplication * capacity)()
        st = int(f(sess.h, h_profile, 0, ctypes.byref(count), arr))
        if st == 0:
            for i in range(min(int(count.value), capacity)):
                raw = arr[i].appName
                # c_wchar*N 结构体字段访问直接返回 str（无 .value 属性）
                name = raw if isinstance(raw, str) else (raw.value or "")
                if (name or "").split("\x00")[0].lower() == target:
                    return True
            return False
        # 缓冲不足等失败：按返回的 count / 翻倍扩容后重试
        need = int(count.value)
        capacity = max(capacity * 2, need, capacity + 1)
    return False


def _create_application(sess: _Session, h_profile, app_exe: str) -> bool:
    """把可执行文件加入 profile。"""
    f = _fn(
        _IID_DRS_CREATE_APPLICATION,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_NvApplication),
    )
    if f is None:
        return False
    app = _NvApplication()
    app.version = _make_version(_NvApplication)
    app.appName = app_exe[: _NVAPI_UNICODE_STRING_MAX - 1]
    app.userFriendlyName = app_exe[: _NVAPI_UNICODE_STRING_MAX - 1]
    return int(f(sess.h, h_profile, ctypes.byref(app))) == 0


def find_profile_by_exe(sess: _Session, app_exe: str):
    """按可执行文件反查所属 profile 句柄（找不到返回 ``None``）。

    遍历全部 profile，逐个枚举其关联程序。降级策略：任何一步接口不可用
    或调用失败都返回 ``None``，由调用方按 profile 名兜底。
    """
    f = _fn(
        _IID_DRS_ENUM_PROFILES,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    )
    if f is None:
        return None
    target = app_exe.lower()
    for idx in range(4096):
        h = ctypes.c_void_p()
        if int(f(sess.h, idx, ctypes.byref(h))) != 0 or not h:
            break
        try:
            if _profile_has_app(sess, h, app_exe=target):
                return h
        except Exception:  # noqa: BLE001
            continue
    return None


# --------------------------------------------------------------------------
# 设置读写
# --------------------------------------------------------------------------
def _setting_to_dict(s: _NvSetting) -> dict:
    """把 nvapi 设置结构体转成可序列化字典。"""
    sid = int(s.settingId)
    stype = int(s.settingType)
    # c_wchar*N 结构体字段访问直接返回 str（无 .value 属性）
    raw_name = s.settingName if isinstance(s.settingName, str) else (s.settingName.value or "")
    name = (raw_name or "").split("\x00")[0].strip()
    if stype == _DWORD:
        value: object = int(s.u32CurrentValue)
    elif stype == _BINARY:
        length = min(int(s.binaryCurrentValueLength), _NVAPI_BINARY_MAX - 4)
        value = bytes(bytearray(s.binaryCurrentValue[:length]))
    elif stype in (_WSTRING, _STRING):
        # 本机驱动上字符串值落在 binaryCurrentValue 的原始字节区（实测布局限制），
        # 按**系统 ANSI** 解码；解码失败保留原始字节，绝不抛异常。
        # 口径走 core.subproc.NATIVE_ANSI（全仓唯一的一份 ANSI），不写死 GBK：
        # 本机 ACP=936 时与 gbk 逐字节相同，但换 ACP 的机器上写死会解错（ISS-150）。
        length = min(int(s.binaryCurrentValueLength), _NVAPI_BINARY_MAX - 4)
        raw = bytes(bytearray(s.binaryCurrentValue[:length]))
        try:
            value = raw.rstrip(b"\x00").decode(NATIVE_ANSI)
        except UnicodeDecodeError:
            value = raw
        stype = _STRING
    else:
        value = int(s.u32CurrentValue)
        stype = _DWORD
    return {"id": sid, "name": name, "type": _TYPE_TO_NAME.get(stype, "dword"), "value": value}


def _read_settings(sess: _Session, h_profile) -> list[dict]:
    """枚举 profile 下全部设置。"""
    f = _fn(
        _IID_DRS_ENUM_SETTINGS,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_NvSetting),
    )
    if f is None:
        return []
    out: list[dict] = []
    for idx in range(4096):
        s = _NvSetting()
        s.version = _make_version(_NvSetting)
        st = int(f(sess.h, h_profile, idx, ctypes.byref(s)))
        if st != 0:
            break
        out.append(_setting_to_dict(s))
    return out


def _get_setting(sess: _Session, h_profile, setting_id: int):
    """读取单条设置；不存在返回 ``None``。"""
    f = _fn(
        _IID_DRS_GET_SETTING,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_NvSetting),
    )
    if f is None:
        return None
    s = _NvSetting()
    s.version = _make_version(_NvSetting)
    if int(f(sess.h, h_profile, ctypes.c_uint32(setting_id), ctypes.byref(s))) != 0:
        return None
    return s


def _make_setting(setting: dict) -> _NvSetting:
    """按待写入的设置字典构造 ``NVDRS_SETTING``（实测布局）。"""
    s = _NvSetting()
    s.version = _make_version(_NvSetting)
    s.settingId = int(setting["id"])
    s.settingName = str(setting.get("name", ""))[: _NVAPI_UNICODE_STRING_MAX - 1]
    stype = int(setting.get("type", _DWORD))
    s.settingType = stype
    s.settingLocation = 0  # NVDRS_CURRENT_PROFILE_LOCATION
    s.isCurrentPredefined = 0
    s.isPredefinedValid = 0
    value = setting.get("value")
    if stype == _DWORD:
        s.u32CurrentValue = ctypes.c_uint32(int(value)).value
    elif stype == _BINARY:
        data = value if isinstance(value, (bytes, bytearray)) else base64.b64decode(str(value))
        data = bytes(data)[:_NVAPI_BINARY_MAX]
        s.binaryCurrentValueLength = len(data)
        ctypes.memmove(s.binaryCurrentValue, data, len(data))
    elif stype in (_WSTRING, _STRING):
        # 与读侧同一个口径（NATIVE_ANSI），否则快照-还原在非 GBK ACP 机器上会把
        # 自己解出来的文本再按另一种编码写回驱动数据库（ISS-150）。
        raw = str(value).encode(NATIVE_ANSI, errors="replace")[: _NVAPI_BINARY_MAX - 1]
        s.settingType = _STRING
        s.binaryCurrentValueLength = len(raw)
        ctypes.memmove(s.binaryCurrentValue, raw, len(raw))
    else:
        s.u32CurrentValue = ctypes.c_uint32(int(value)).value
    return s


def _write_setting(sess: _Session, h_profile, setting: dict) -> int:
    """写入一条设置，返回状态码。"""
    f = _fn(
        _IID_DRS_SET_SETTING,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_NvSetting),
    )
    if f is None:
        return -3
    s = _make_setting(setting)
    return int(f(sess.h, h_profile, ctypes.byref(s)))


def _delete_setting(sess: _Session, h_profile, setting_id: int) -> int:
    """删除一条设置（即回到驱动默认），返回状态码。"""
    f = _fn(
        _IID_DRS_DELETE_PROFILE_SETTING,
        ctypes.c_int32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
    )
    if f is None:
        return -3
    return int(f(sess.h, h_profile, ctypes.c_uint32(setting_id)))
