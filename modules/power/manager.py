"""Power scheme management: create/activate schemes and apply parameters."""
from __future__ import annotations

from .powercfg import (
    BOOST_MODE,
    DISK_IDLE,
    HETERO_POLICY,
    HIBERNATE_IDLE,
    PCIE_ASPM,
    PROC_MAX,
    PROC_MIN,
    SHORT_THREAD_HETERO_POLICY,
    STANDBY_IDLE,
    SUB_DISK,
    SUB_PCIE,
    SUB_PROCESSOR,
    SUB_SLEEP,
    SUB_USB,
    USB_SUSPEND,
    duplicate_scheme,
    get_active_guid,
    import_scheme,
    list_schemes,
    set_active,
    set_attribute,
    set_value_index,
)
from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

# Core-parking min/max cores (percent of cores that may be parked).
CORE_PARKING_MIN = "0cc5b647-c1df-4637-891a-dec35c318583"
CORE_PARKING_MAX = "ea062031-0e34-4ff1-9b6d-eb1059334028"


def _changename(guid: str, name: str, desc: str) -> bool:
    import subprocess

    r = subprocess.run(
        ["powercfg", "/CHANGENAME", guid, name, desc],
        capture_output=True,
        text=True,
        encoding=CMD_ENCODING,
        errors=CMD_ERRORS,
        timeout=15,
    )
    return r.returncode == 0


def ensure_scheme(display_name: str, desc: str) -> str | None:
    """Return the GUID of a scheme named ``display_name``, creating it if needed."""
    for s in list_schemes():
        if s["name"] == display_name:
            return s["guid"]
    base = get_active_guid() or (list_schemes()[0]["guid"] if list_schemes() else None)
    if not base:
        return None
    guid = duplicate_scheme(base)
    if guid:
        _changename(guid, display_name, desc)
    return guid


def apply_params(guid: str, params: dict) -> bool:
    """Apply a parameter dict to a scheme for both AC (plugged) and DC (battery)."""
    if not guid:
        return False
    # 取消隐藏只需执行一次（无需在 AC/DC 循环中重复拉起 powercfg）。
    set_attribute(SUB_PROCESSOR, BOOST_MODE, True)
    set_attribute(SUB_USB, USB_SUSPEND, True)
    hetero = params.get("hetero_policy")
    if hetero is not None:
        set_attribute(SUB_PROCESSOR, HETERO_POLICY, True)
        set_attribute(SUB_PROCESSOR, SHORT_THREAD_HETERO_POLICY, True)
    ok = True
    disk_sec = int(params.get("disk_idle", 0)) * 60
    standby_sec = int(params.get("standby_idle", 0)) * 60
    hibernate_sec = int(params.get("hibernate_idle", 0)) * 60
    cp = int(params.get("core_parking", 1))
    cp_min = 100 if cp == 0 else 10
    for acdc in ("AC", "DC"):
        ok &= set_value_index(guid, SUB_PROCESSOR, PROC_MIN, acdc, int(params["proc_min"]))
        ok &= set_value_index(guid, SUB_PROCESSOR, PROC_MAX, acdc, int(params["proc_max"]))
        ok &= set_value_index(guid, SUB_DISK, DISK_IDLE, acdc, disk_sec)
        ok &= set_value_index(guid, SUB_SLEEP, STANDBY_IDLE, acdc, standby_sec)
        ok &= set_value_index(guid, SUB_SLEEP, HIBERNATE_IDLE, acdc, hibernate_sec)
        ok &= set_value_index(guid, SUB_PCIE, PCIE_ASPM, acdc, int(params["pcie_aspm"]))
        ok &= set_value_index(guid, SUB_PROCESSOR, CORE_PARKING_MIN, acdc, cp_min)
        ok &= set_value_index(guid, SUB_PROCESSOR, CORE_PARKING_MAX, acdc, 100)
        ok &= set_value_index(guid, SUB_PROCESSOR, BOOST_MODE, acdc, int(params.get("boost_mode", 1)))
        ok &= set_value_index(guid, SUB_USB, USB_SUSPEND, acdc, int(params.get("usb_suspend", 1)))
        if hetero is not None:
            set_value_index(guid, SUB_PROCESSOR, HETERO_POLICY, acdc, int(hetero))
            set_value_index(guid, SUB_PROCESSOR, SHORT_THREAD_HETERO_POLICY, acdc, int(hetero))
    return ok


def activate_profile(display_name: str, desc: str, params: dict) -> str | None:
    """Create-or-reuse a scheme, apply params, and make it active.

    ``apply_params`` / ``set_active`` 任一失败则返回 ``None``（不把「已创建计划」
    误报成「已应用」）。
    """
    guid = ensure_scheme(display_name, desc)
    if not guid:
        return None
    if not apply_params(guid, params):
        logger.warning("activate_profile: apply_params failed for %s", guid)
        return None
    if not set_active(guid):
        logger.warning("activate_profile: set_active failed for %s", guid)
        return None
    return guid


def activate_pow(path: str, prefix: str = "烬-") -> str | None:
    """Import a .pow power-plan file and activate it.

    Reuses an already-imported scheme (named ``prefix + file stem``) so repeated
    clicks do not pile up duplicate GUIDs; falls back to a fresh import otherwise.
    """
    import os

    stem = os.path.splitext(os.path.basename(path))[0]
    name = prefix + stem
    for s in list_schemes():
        if s["name"] == name:
            set_active(s["guid"])
            return s["guid"]
    guid = import_scheme(path)
    if not guid:
        return None
    _changename(guid, name, "")
    set_active(guid)
    return guid
