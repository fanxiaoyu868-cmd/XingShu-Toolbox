"""NVIDIA DLSS / DRS configuration helpers (no NVAPI binding).

Only mechanisms that are actually honored by the NVIDIA driver are used here
(documentation + the well-known ``UpdateDLSS.ps1`` by emoose):

* **全局 DLSS 版本覆盖**：把用户提供的 ``nvngx_dlss*.dll`` 安装到
  ``C:\\ProgramData\\NVIDIA\\NGX\\models\\dlss_override\\versions\\<ver>\\files\\default\\``，
  写入 ``nvngx_package_config.txt``，并在 ``nvngx_config.txt`` 中登记
  ``[dlss] app_default = <ver>``。驱动会优先加载该全局 DLL（不修改游戏文件、不注入进程）。
* **DLSS 指示器**：注册表 ``HKLM\\...\\NGXCore\\ShowDlssIndicator``。
* DRS 数据库备份/恢复/硬锁与 P-State 统一由 ``modules/gpu/nvidia.py`` 提供，避免重复。

注意：``nvngx_config.txt`` 是 INI 格式（``[dlss] app_xxx = 版本``），
旧版本模块错误地写入 JSON 且使用了该文件并不支持的键（preset/render/scale），
导致配置完全无效；本模块已改为正确的 INI 覆盖机制。
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from ...core.log import get_logger

logger = get_logger()

_NGX_MODELS_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NVIDIA" / "NGX" / "models"
_DLSS_OVERRIDE_DIR = _NGX_MODELS_DIR / "dlss_override" / "versions"

#: 包类型 -> 驱动约定的 DLL 文件名（nvngx_config.txt / nvngx_package_config.txt 使用）
_PACKAGE_TYPES = {
    "nvngx_dlss.dll": "dlss",
    "nvngx_dlssd.dll": "dlssd",
    "nvngx_dlssg.dll": "dlssg",
}

# ---------------------------------------------------------------------------
# PE 版本读取
# ---------------------------------------------------------------------------
class _VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", ctypes.c_uint),
        ("dwStrucVersion", ctypes.c_uint),
        ("dwFileVersionMS", ctypes.c_uint),
        ("dwFileVersionLS", ctypes.c_uint),
        ("dwProductVersionMS", ctypes.c_uint),
        ("dwProductVersionLS", ctypes.c_uint),
        ("dwFileFlagsMask", ctypes.c_uint),
        ("dwFileFlags", ctypes.c_uint),
        ("dwFileOS", ctypes.c_uint),
        ("dwFileType", ctypes.c_uint),
        ("dwFileSubtype", ctypes.c_uint),
        ("dwFileDateMS", ctypes.c_uint),
        ("dwFileDateLS", ctypes.c_uint),
    ]


def _product_version(path: str) -> tuple[int, int, int, int] | None:
    """Read the DLL's product version via the standard VERSIONINFO API."""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        fixed = ctypes.POINTER(_VS_FIXEDFILEINFO)()
        fixed_len = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(fixed), ctypes.byref(fixed_len)):
            return None
        info = fixed.contents
        return (
            info.dwProductVersionMS >> 16,
            info.dwProductVersionMS & 0xFFFF,
            info.dwProductVersionLS >> 16,
            info.dwProductVersionLS & 0xFFFF,
        )
    except Exception:
        return None


def dlss_dll_version(dll_path: str) -> str | None:
    """Return the DLSS version string (trailing zeros trimmed), e.g. ``310.6.0``."""
    ver = _product_version(dll_path)
    if ver is None:
        return None
    parts = [str(p) for p in ver]
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


