"""Hardware / device-type detection for smart profile matching."""
from __future__ import annotations

import ctypes

from ...core.log import get_logger

logger = get_logger()

_kernel32 = ctypes.windll.kernel32


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("Reserved1", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_int),
        ("BatteryFullLifeTime", ctypes.c_int),
    ]


def detect_device_type() -> str:
    """Return ``'desktop'`` / ``'laptop'`` / ``'unknown'`` from battery presence."""
    sps = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return "unknown"
    # BatteryFlag & 0x80 means "no system battery" -> a desktop / server.
    if sps.BatteryFlag & 0x80:
        return "desktop"
    return "laptop"


def detect_cpu_class(has_e_cores: bool) -> str:
    """Return ``'hybrid'`` (P+E) or ``'uniform'`` based on E-core presence."""
    return "hybrid" if has_e_cores else "uniform"
