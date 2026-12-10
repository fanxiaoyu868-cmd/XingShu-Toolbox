"""NVIDIA 驱动配置（DRS）原生读写引擎。

背景与动机
----------
本工具箱原先施加 NVIDIA 驱动级设置时，必须依赖用户本机安装的
**NVIDIA Profile Inspector（NIP）**：把 XML 预设落盘成 ``.nip``，再
``subprocess.Popen`` 拉起 NIP 窗口，由用户手动点「Apply changes」。
这带来三个问题：

1. 换一台机器就得重新装 NIP，否则功能完全不可用；
2. 还原不可靠——K 模型的「原模型(恢复)」是一份 ``<Settings />`` 为空的 nip，
   NIP 导入空配置**并不会删除**已写入的设置，因此「还原」形同虚设；
3. 无法自动化（依赖 GUI 手动点击）。

本模块用 ``ctypes`` 直接调用 NVIDIA 官方 ``nvapi64.dll`` 的
**NvAPI_DRS_\\*** 系列接口，绕开 NIP 完成同一件事：读、写、删除驱动数据库中的
profile 设置，并在此基础上提供**可靠的快照式还原**。

技术要点（踩过的坑，勿改）
--------------------------
* ``NvAPI_QueryInterface`` 在 nvapi64.dll 中**不按名导出**，只能通过
  ``GetProcAddress`` 的**序号 2** 取得（序号 1 是另一个内部导出，按名查找会返回空，
  进而导致所有函数指针为 0）。这是本模块能跑起来的前提。
* 其余函数一律通过 ``NvAPI_QueryInterface(interfaceId)`` 取指针，
  interfaceId 见 :data:`_IID_*` 常量（值为 NVIDIA 公开的接口表常量）。
* 结构体的 ``version`` 字段必须填 ``(sizeof(struct) << 16) | 1``。
* nvapi 为 ``__cdecl``；x64 下用 ``WINFUNCTYPE``/``CFUNCTYPE`` 等价。

安全策略
--------
* **所有写操作先快照后写入**——记录每个 SettingID 修改前的值（不存在记为 absent），
  快照以 JSON 落盘到用户目录，:func:`restore` 据此精确回退。
* 只操作调用方指定的 profile 与 SettingID，绝不枚举删除、绝不触碰无关设置。
* 任何失败路径都返回 ``{"ok": False, ...}`` 而不抛异常，便于后台线程与 UI 复用。

本模块**不依赖 Qt**，可安全地在 ``QThread`` 工作线程中调用。

分层结构（v1.2.x 重构，公开 API 不变）
--------------------------------------
* :mod:`_bindings` —— 结构体、常量、MAKE_NVAPI_VERSION、QueryInterface 序号 2、DLL 绑定
* :mod:`_session` —— session/open/find/create profile、write/get setting、enum apps
* :mod:`_snapshot` —— snapshot_dir / _write_snapshot / latest_snapshot
* :mod:`_api` —— apply_settings / restore / export / read_profile 等业务

旧 ``modules/gpu/nvdrs.py`` 单文件已拆为本包；测试与外部引用仍用
``from chudong_toolbox.modules.gpu import nvdrs``，符号经本文件 re-export。
"""
from __future__ import annotations

# ---- 绑定层：结构体 / 常量 / 状态文本 / 可用性 ----
from ._bindings import (
    _ANSI_STR,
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
    _IID_DRS_GET_APPLICATION_INFO,
    _IID_DRS_GET_PROFILE_INFO,
    _IID_DRS_GET_SETTING,
    _IID_DRS_LOAD_SETTINGS,
    _IID_DRS_SAVE_SETTINGS,
    _IID_DRS_SET_SETTING,
    _IID_INITIALIZE,
    _IID_UNLOAD,
    _NAME_TO_TYPE,
    _NVAPI_ANSI_STRING_MAX,
    _NVAPI_BINARY_MAX,
    _NVAPI_GPU_SUPPORT_LEN,
    _NVAPI_STATUS_TEXT,
    _NVAPI_UNICODE_STRING_MAX,
    _NvApplication,
    _NvBinarySetting,
    _NvProfile,
    _NvSetting,
    _SAVE_DENIED_HINT,
    _STRING,
    _TYPE_TO_NAME,
    _TYPE_TO_XML,
    _UNICODE_STR,
    _WSTRING,
    _XML_TO_TYPE,
    available,
    logger,
    _ensure_init,
    _fn,
    _load_query,
    _make_version,
    _status_text,
)

# ---- 会话 / profile / 设置读写 ----
from ._session import (
    find_profile_by_exe,
    _Session,
    _create_application,
    _create_profile,
    _delete_setting,
    _find_profile,
    _get_setting,
    _make_setting,
    _profile_has_app,
    _profile_info,
    _read_settings,
    _setting_to_dict,
    _write_setting,
)

# ---- 快照 ----
from ._snapshot import (
    latest_snapshot,
    snapshot_dir,
    _safe_name,
    _write_snapshot,
)

# ---- 业务 API ----
from ._api import (
    probe_compat,
    apply_settings,
    delete_settings,
    export_nip,
    is_persisted,
    parse_settings_from_nip,
    read_profile,
    read_settings_by_ids,
    restore,
    _xml_escape,
    _xml_value,
)

__all__ = [
    # 公开 API
    "available",
    "probe_compat",
    "apply_settings",
    "restore",
    "delete_settings",
    "is_persisted",
    "read_profile",
    "read_settings_by_ids",
    "export_nip",
    "parse_settings_from_nip",
    "snapshot_dir",
    "latest_snapshot",
    "find_profile_by_exe",
    # 测试与内部依赖（须继续可用）
    "_NvSetting",
    "_make_version",
    "_setting_to_dict",
    "_status_text",
    "_DWORD",
    "_BINARY",
    "_STRING",
    "_WSTRING",
    "_NAME_TO_TYPE",
    "_TYPE_TO_NAME",
    "_TYPE_TO_XML",
    "_XML_TO_TYPE",
    "_NvProfile",
    "_NvApplication",
    "_NvBinarySetting",
    "_write_snapshot",
    "_safe_name",
    "_SAVE_DENIED_HINT",
    "_ensure_init",
    "_Session",
    "_xml_escape",
    "_xml_value",
    "_make_setting",
    "_get_setting",
    "_write_setting",
    "_delete_setting",
    "_read_settings",
    "_find_profile",
    "_profile_info",
    "_create_profile",
    "_profile_has_app",
    "_create_application",
    "logger",
]
