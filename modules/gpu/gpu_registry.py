"""GPU hardware read-only enumeration from the Windows Display Class registry."""
from __future__ import annotations

import contextlib
import struct
import winreg

from ...core.registry import HKEY_LOCAL_MACHINE, list_subkeys, read_value

DISPLAY_CLASS = (
    r"SYSTEM\CurrentControlSet\Control\Class"
    r"\{4d36e968-e325-11ce-bfc1-08002be10318}"
)


def enumerate_gpus() -> list[dict]:
    """Return the list of display adapters with their current names and details.

    字段：``index / class_key / driver_desc / instance / description /
    driver_version / pci_id (VEN:DEV) / vram_mb``。全部来自本地注册表，
    无 WMI 子进程（参考 MoBai GPU 枚举的 PCI 注册表思路）。
    """
    gpus: list[dict] = []
    for idx in list_subkeys(HKEY_LOCAL_MACHINE, DISPLAY_CLASS):
        sub = f"{DISPLAY_CLASS}\\{idx}"
        driver_desc = read_value(HKEY_LOCAL_MACHINE, sub, "DriverDesc", "") or ""
        instance = read_value(HKEY_LOCAL_MACHINE, sub, "DeviceInstanceId", "") or ""
        if not driver_desc:
            continue
        matching = read_value(HKEY_LOCAL_MACHINE, sub, "MatchingDeviceId", "") or ""
        gpus.append(
            {
                "index": idx,
                "class_key": sub,
                "driver_desc": driver_desc,
                "instance": instance,
                "description": read_value(HKEY_LOCAL_MACHINE, sub, "DeviceDescription", "") or driver_desc,
                "driver_version": read_value(HKEY_LOCAL_MACHINE, sub, "DriverVersion", "") or "",
                "pci_id": _pci_id(instance, matching),
                "vram_mb": _read_vram_mb(sub),
            }
        )
    return gpus


def _pci_id(instance: str, matching: str = "") -> str:
    """从设备 ID 提取 ``VEN:DEV``。"""
    for text in (instance, matching):
        if text and text.lower().startswith("pci\\"):
            vendor = device = ""
            for seg in text.split("\\", 1)[1].split("&"):
                up = seg.upper()
                if up.startswith("VEN_"):
                    vendor = seg[4:]
                elif up.startswith("DEV_"):
                    device = seg[4:]
            if vendor or device:
                return f"{vendor}:{device}"
    return ""


def _read_vram_mb(sub: str) -> int:
    """读取显存大小（MB）。"""
    with contextlib.suppress(OSError):
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, sub) as key:
            raw, kind = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")
        if kind == winreg.REG_BINARY and isinstance(raw, (bytes, bytearray)) and len(raw) >= 8:
            return int(struct.unpack("<Q", raw[:8])[0]) // (1024 * 1024)
        if kind in (winreg.REG_QWORD, winreg.REG_DWORD):
            return int(raw) // (1024 * 1024)
    with contextlib.suppress(OSError):
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, sub) as key:
            raw, kind = winreg.QueryValueEx(key, "HardwareInformation.MemorySize")
        if kind == winreg.REG_DWORD:
            return int(raw)
    return 0
