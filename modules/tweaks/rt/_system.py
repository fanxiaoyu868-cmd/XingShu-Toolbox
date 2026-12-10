"""System-level registry / power / IO registry tweaks.

**v1.2.51+ 迁移到 F2 事务层**（ISS-041 存量 24 处）：这 24 处绝大多数是**单值**写入
（回滚收益低），但迁移同时修掉三件真事——
1. 两处原先**绕过 `write_value` 直写 winreg**（`_set_large_system_cache` 用
   `OpenKey`+`SetValueEx`；`_vbs_apply` 的第二个值用 `CreateKey`+`SetValueEx`），
   既不走统一写入入口、也不受备份守卫约束；
2. `_vbs_apply` 是**多值**站点，第二个值写失败时第一个值留在系统里不回滚；
3. `msg` 硬编码「已…」，与 `ok=False` 自相矛盾（面板会拼成「操作失败：已关闭 VBS…」）。
现统一走 `._common.run_txn_apply` / `run_txn_restore`（模板同 `_game.py`）：备份 →
写 → 读回比对 → 失败逆序回滚 + 保留备份 → 落一条审计，`msg` 由 `commit()` 依真实结果
生成。原文案里的后果信息（需重启生效 / 减少磁盘写放大 / 20s→2s / 400ms→100ms 等）
全部由 `success_msg` 保住。

函数名与签名全部保留（`_defs.py` 按名字引用），别名与 tweak id **一字未改**——用户
磁盘上已有的备份按 `(tweak_id, 别名)` 索引。走外部命令而非注册表写入的两项
（`_set_hibernate` / `_set_memory_compression`，powercfg / MMAgent）不在本次范围。
"""
from __future__ import annotations

import subprocess

from ....core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE
from ....core.subproc import CMD_ENCODING, CMD_ERRORS
from ....core.verify_probe import attach_verify, verify_reg_entries
from ..engine import run_elevated_if_needed
from ._common import (
    _clear_flag,
    _load_flag,
    _read_hibernate_enabled,
    _read_memory_compression_enabled,
    _save_flag,
    aliases_of,
    run_txn_apply,
    run_txn_restore,
)

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

_MAINTENANCE = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance"
_FILESYSTEM = r"SYSTEM\CurrentControlSet\Control\FileSystem"
_BOOT_POWER = r"SYSTEM\CurrentControlSet\Control\Session Manager\Power"
_DEVICE_GUARD = r"SYSTEM\CurrentControlSet\Control\DeviceGuard"
_HVCI = _DEVICE_GUARD + r"\Scenarios\HypervisorEnforcedCodeIntegrity"
_SYSPROFILE = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
_DELIVERY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\DeliveryOptimization\Config"
_USB_SVC = r"SYSTEM\CurrentControlSet\Services\USB"
_TCP_PARAMS = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"

#: (别名, hive, 子键, 值名, 目标值)：值类型按目标值推导（str→REG_SZ，其余→REG_DWORD），
#: 与原实现逐处手写的 winreg.REG_SZ / REG_DWORD 一致。
_MAINT = [("HKLM", HKLM, _MAINTENANCE, "MaintenanceDisabled", 1)]
_LASTACCESS = [("HKLM", HKLM, _FILESYSTEM, "NtfsDisableLastAccessUpdate", 1)]
_FASTBOOT = [("HKLM", HKLM, _BOOT_POWER, "HiberbootEnabled", 0)]
_VBS = [
    ("HKLM1", HKLM, _DEVICE_GUARD, "EnableVirtualizationBasedSecurity", 0),
    ("HKLM2", HKLM, _HVCI, "Enabled", 0),
]
_NO_LAZY = [("HKLM", HKLM, _SYSPROFILE, "NoLazyMode", 1)]
_DELIVERY_OPT = [("HKLM", HKLM, _DELIVERY, "DODownloadMode", 0)]
_USB = [("HKLM", HKLM, _USB_SVC, "DisableSelectiveSuspend", 1)]
_MAXUSERPORT = [("HKLM", HKLM, _TCP_PARAMS, "MaxUserPort", 65534)]
_TCP1323 = [("HKLM", HKLM, _TCP_PARAMS, "Tcp1323Opts", 3)]


def _hibernate_apply() -> dict:
    """关闭休眠：先记录原始开关状态，再执行关闭（可逆）。"""
    err = run_elevated_if_needed()
    if err:
        return err
    _save_flag("hibernate_off", "was_enabled", _read_hibernate_enabled())
    return _set_hibernate(False)


def _hibernate_restore() -> dict:
    """按首次应用前的状态还原休眠开关，而非强制开启。"""
    was = _load_flag("hibernate_off", "was_enabled")
    if was is None:
        return {"ok": True, "msg": "尚未应用过关闭休眠，无需恢复"}
    r = _set_hibernate(bool(was))
    if r.get("ok"):
        _clear_flag("hibernate_off", "was_enabled")
    return r


def _mem_compress_apply() -> dict:
    """关闭内存压缩：先记录原始状态，再执行关闭（可逆）。"""
    err = run_elevated_if_needed()
    if err:
        return err
    _save_flag("mem_compress_off", "was_enabled", _read_memory_compression_enabled())
    return _set_memory_compression(False)


def _mem_compress_restore() -> dict:
    """按首次应用前的状态还原内存压缩，而非强制启用。"""
    was = _load_flag("mem_compress_off", "was_enabled")
    if was is None:
        return {"ok": True, "msg": "尚未应用过关闭内存压缩，无需恢复"}
    r = _set_memory_compression(bool(was))
    if r.get("ok"):
        _clear_flag("mem_compress_off", "was_enabled")
    return r


def _set_hibernate(enabled: bool) -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    try:
        r = subprocess.run(["powercfg", "/hibernate", "on" if enabled else "off"],
                           capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=15)
        if r.returncode != 0:
            return {"ok": False, "msg": f"powercfg 返回错误码 {r.returncode}: {(r.stderr or r.stdout).strip()[:120]}"}
        return {"ok": True, "msg": f"已{'启用' if enabled else '关闭'}休眠"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def _hibernate_read() -> dict:
    en = _read_hibernate_enabled()
    off = not en
    return attach_verify(
        {"state": "已启用" if en else "已关闭"},
        status="verified_live" if off else "default",
        tone="ok" if off else "neutral",
        badge="已核验关闭" if off else "未应用(默认开启)",
        runtime_note="powercfg /a 实时探测结果",
        items=[{
            "path": "powercfg /a (休眠状态)",
            "expected": "不可用 / 已关闭",
            "actual": "可用" if en else "已关闭",
            "matched": off,
        }],
    )


def _set_memory_compression(enabled: bool) -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Enable-MMAgent -MemoryCompression" if enabled else
                            "Disable-MMAgent -MemoryCompression"],
                           capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=30)
        if r.returncode != 0:
            return {"ok": False, "msg": f"MMAgent 返回错误码 {r.returncode}: {(r.stderr or r.stdout).strip()[:120]}"}
        return {"ok": True, "msg": f"已{'启用' if enabled else '关闭'}内存压缩"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def _memory_compression_read() -> dict:
    en = _read_memory_compression_enabled()
    off = not en
    return attach_verify(
        {"state": "已启用" if en else "已关闭"},
        status="verified_live" if off else "default",
        tone="ok" if off else "neutral",
        badge="已核验关闭" if off else "未应用(默认开启)",
        runtime_note="Get-MMAgent MemoryCompression 实时查询",
        items=[{
            "path": "PowerShell MMAgent MemoryCompression",
            "expected": "False",
            "actual": "True" if en else "False",
            "matched": off,
        }],
    )


def _maintenance_read() -> dict:
    return verify_reg_entries(_MAINT)


def _maintenance_apply() -> dict:
    return run_txn_apply("rt_system", "maintenance", _MAINT, need_admin=True,
                         success_msg="已禁用自动维护")


def _maintenance_restore() -> dict:
    return run_txn_restore("rt_system", "maintenance", aliases_of(_MAINT),
                           success_msg="已恢复自动维护设置")


def _lastaccess_read() -> dict:
    return verify_reg_entries(_LASTACCESS)


def _lastaccess_apply() -> dict:
    # 原实现此处**没有**提权闸（与 _defs 的 check_admin=True 由面板把关），保持一致。
    return run_txn_apply("rt_system", "lastaccess", _LASTACCESS,
                         success_msg="已禁用 NTFS 最近访问时间戳更新，减少磁盘写放大")


def _lastaccess_restore() -> dict:
    return run_txn_restore("rt_system", "lastaccess", aliases_of(_LASTACCESS),
                           success_msg="已恢复 NTFS 最近访问时间戳更新")


def _fastboot_read() -> dict:
    return verify_reg_entries(_FASTBOOT, requires_reboot=True)


def _fastboot_apply() -> dict:
    return run_txn_apply("rt_system", "fastboot", _FASTBOOT, need_admin=True,
                         success_msg="已关闭快速启动（避免混合休眠带来的磁盘占用与启动异常）")


def _fastboot_restore() -> dict:
    return run_txn_restore("rt_system", "fastboot", aliases_of(_FASTBOOT),
                           success_msg="已恢复快速启动")


def _vbs_read() -> dict:
    return verify_reg_entries(_VBS, requires_reboot=True)


def _vbs_apply() -> dict:
    """两个值一起改：原先第二个值用 `CreateKey`+`SetValueEx` 直写，且第一个值写成功
    后第二个值失败不回滚。现两项都在同一事务里。"""
    return run_txn_apply("rt_system", "vbs", _VBS, need_admin=True,
                         success_msg="已关闭 VBS / 内存完整性，需重启生效")


def _vbs_restore() -> dict:
    return run_txn_restore("rt_system", "vbs", aliases_of(_VBS),
                           success_msg="已恢复 VBS 设置，需重启生效")


def _no_lazy_read() -> dict:
    return verify_reg_entries(_NO_LAZY)


def _no_lazy_apply() -> dict:
    return run_txn_apply("rt_system", "no_lazy", _NO_LAZY, need_admin=True,
                         success_msg="已启用多媒体 SystemProfile NoLazyMode")


def _no_lazy_restore() -> dict:
    return run_txn_restore("rt_system", "no_lazy", aliases_of(_NO_LAZY),
                           success_msg="已恢复 NoLazyMode 设置")


def _delivery_opt_read() -> dict:
    return verify_reg_entries(_DELIVERY_OPT)


def _delivery_opt_apply() -> dict:
    return run_txn_apply("rt_system", "delivery_opt", _DELIVERY_OPT, need_admin=True,
                         success_msg="已关闭 Windows Update 传递优化（P2P 下载）")


def _delivery_opt_restore() -> dict:
    return run_txn_restore("rt_system", "delivery_opt", aliases_of(_DELIVERY_OPT),
                           success_msg="已恢复传递优化设置")


def _usb_read() -> dict:
    return verify_reg_entries(_USB, requires_reboot=True)


def _usb_apply() -> dict:
    return run_txn_apply("rt_system", "usb", _USB, need_admin=True,
                         success_msg="已关闭 USB 选择性挂起（避免设备掉线）")


def _usb_restore() -> dict:
    return run_txn_restore("rt_system", "usb", aliases_of(_USB),
                           success_msg="已恢复 USB 选择性挂起设置")


# ---------------------------------------------------------------------------
# Network stack (TCP/IP) tweaks derived from the open-source NetworkOptimizer
# research: raise the ephemeral port ceiling and enable window scaling /
# timestamps so high-connection / high-throughput workloads are not starved.
# All keys live under the well-documented Tcpip\Parameters path.
# ---------------------------------------------------------------------------


def _maxuserport_read() -> dict:
    return verify_reg_entries(_MAXUSERPORT, requires_reboot=True)


def _maxuserport_apply() -> dict:
    return run_txn_apply("rt_system", "maxuserport", _MAXUSERPORT, need_admin=True,
                         success_msg="已将可用端口上限提升到 65534")


def _maxuserport_restore() -> dict:
    return run_txn_restore("rt_system", "maxuserport", aliases_of(_MAXUSERPORT),
                           success_msg="已恢复 MaxUserPort 默认值")


def _tcp1323_read() -> dict:
    return verify_reg_entries(_TCP1323, requires_reboot=True)


def _tcp1323_apply() -> dict:
    return run_txn_apply("rt_system", "tcp1323", _TCP1323, need_admin=True,
                         success_msg="已启用 TCP 窗口缩放与时间戳（RFC 1323）")


def _tcp1323_restore() -> dict:
    return run_txn_restore("rt_system", "tcp1323", aliases_of(_TCP1323),
                           success_msg="已恢复 Tcp1323Opts 默认值")


def _read_dynamic_tick_disabled() -> bool:
    """只读探测当前 BCD 启动项是否已配置 disabledynamictick=yes。"""
    import re

    try:
        r = subprocess.run(
            ["bcdedit", "/enum", "{current}"],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=10,
        )
        return bool(re.search(r"disabledynamictick\s+yes\b", r.stdout or "", re.IGNORECASE))
    except OSError:
        return False


def _dyn_tick_read() -> dict:
    dis = _read_dynamic_tick_disabled()
    return attach_verify(
        {"state": "已禁用动态滴答" if dis else "系统默认 / 开启"},
        status="reboot_pending" if dis else "default",
        tone="warn" if dis else "neutral",
        badge="已写入·待重启" if dis else "未应用(默认)",
        requires_reboot=True,
        runtime_note="bcdedit /enum {current} 实测",
        items=[{
            "path": "BCD {current} disabledynamictick",
            "expected": "yes",
            "actual": "yes" if dis else "<未设置>",
            "matched": dis,
        }],
    )


def _dyn_tick_apply() -> dict:
    """禁用动态时钟滴答（对标 GitHub 开源低延迟 BCD 方案，写前记原态可还原）。"""
    from ....core.result import Result

    err = run_elevated_if_needed()
    if err:
        return err
    _save_flag("dyn_tick_off", "was_disabled", _read_dynamic_tick_disabled())
    try:
        r = subprocess.run(
            ["bcdedit", "/set", "disabledynamictick", "yes"],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=15,
        )
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip()[:120]
            return Result(ok=False, msg=f"bcdedit 返回错误码 {r.returncode}: {detail}").as_dict()
        return Result(ok=True, msg="已禁用系统动态时钟滴答（disabledynamictick=yes），重启后生效").as_dict()
    except Exception as exc:  # noqa: BLE001
        return Result(ok=False, msg=str(exc)).as_dict()


def _dyn_tick_restore() -> dict:
    from ....core.result import Result

    err = run_elevated_if_needed()
    if err:
        return err
    was = _load_flag("dyn_tick_off", "was_disabled")
    if was is None:
        return Result(ok=True, noop=True, msg="尚未应用过动态时钟优化，无需恢复").as_dict()
    cmd = (
        ["bcdedit", "/set", "disabledynamictick", "yes"]
        if was else
        ["bcdedit", "/deletevalue", "disabledynamictick"]
    )
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=15,
        )
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip()[:120]
            return Result(ok=False, msg=f"bcdedit 还原失败（rc={r.returncode}）: {detail}").as_dict()
        _clear_flag("dyn_tick_off", "was_disabled")
        return Result(ok=True, msg="已还原动态时钟滴答设定（重启生效）").as_dict()
    except Exception as exc:  # noqa: BLE001
        return Result(ok=False, msg=str(exc)).as_dict()


_NVME_DEV = r"SYSTEM\CurrentControlSet\Services\nvme\Parameters\Device"
_WINHTTP_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Internet Settings\WinHttp"
_LANMAN_KEY = r"SYSTEM\CurrentControlSet\Services\LanmanWorkstation\Parameters"
_GRAPHICS_DRIVERS_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
_FILESYSTEM_KEY = r"SYSTEM\CurrentControlSet\Control\FileSystem"
_POWER_THROTTLING_KEY = r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling"

_NVME_APST = [("nvme_apst", HKEY_LOCAL_MACHINE, _NVME_DEV, "EnableAPST", 0)]
_WPAD = [("wpad", HKEY_LOCAL_MACHINE, _WINHTTP_KEY, "DisableWpad", 1)]
_LANMAN_THROTTLE = [("lanman_bw", HKEY_LOCAL_MACHINE, _LANMAN_KEY, "DisableBandwidthThrottling", 1)]
_GPU_TDR = [("tdr_delay", HKEY_LOCAL_MACHINE, _GRAPHICS_DRIVERS_KEY, "TdrDelay", 10)]
_NTFS_8DOT3 = [("ntfs_8dot3", HKEY_LOCAL_MACHINE, _FILESYSTEM_KEY, "NtfsDisable8dot3NameCreation", 1)]
_POWER_THROTTLE = [("pwr_throttle", HKEY_LOCAL_MACHINE, _POWER_THROTTLING_KEY, "PowerThrottlingOff", 1)]


def _nvme_apst_read() -> dict:
    return verify_reg_entries(_NVME_APST, requires_reboot=True)


def _nvme_apst_apply() -> dict:
    return run_txn_apply(
        "rt_system", "nvme_apst_off", _NVME_APST, need_admin=True,
        success_msg="已禁用 NVMe APST 自动电源切换（重启生效）",
    )


def _nvme_apst_restore() -> dict:
    return run_txn_restore(
        "rt_system", "nvme_apst_off", aliases_of(_NVME_APST),
        success_msg="已还原 NVMe APST 电源设定",
    )


def _wpad_read() -> dict:
    return verify_reg_entries(_WPAD)


def _wpad_apply() -> dict:
    return run_txn_apply(
        "rt_system", "wpad_off", _WPAD, need_admin=True,
        success_msg="已禁用 WinHTTP WPAD 自动代理发现",
    )


def _wpad_restore() -> dict:
    return run_txn_restore(
        "rt_system", "wpad_off", aliases_of(_WPAD),
        success_msg="已还原 WinHTTP WPAD 设定",
    )


def _lanman_throttle_read() -> dict:
    return verify_reg_entries(_LANMAN_THROTTLE, requires_reboot=True)


def _lanman_throttle_apply() -> dict:
    return run_txn_apply(
        "rt_system", "lanman_throttling_off", _LANMAN_THROTTLE, need_admin=True,
        success_msg="已关闭 Lanman SMB 带宽节流",
    )


def _lanman_throttle_restore() -> dict:
    return run_txn_restore(
        "rt_system", "lanman_throttling_off", aliases_of(_LANMAN_THROTTLE),
        success_msg="已还原 Lanman 带宽节流设定",
    )


def _gpu_tdr_read() -> dict:
    return verify_reg_entries(_GPU_TDR, requires_reboot=True)


def _gpu_tdr_apply() -> dict:
    return run_txn_apply(
        "rt_system", "gpu_tdr_delay", _GPU_TDR, need_admin=True,
        success_msg="已设置显卡 TDR 超时阈值为 10s（重启生效）",
    )


def _gpu_tdr_restore() -> dict:
    return run_txn_restore(
        "rt_system", "gpu_tdr_delay", aliases_of(_GPU_TDR),
        success_msg="已还原显卡 TDR 超时阈值",
    )


def _ntfs_8dot3_read() -> dict:
    return verify_reg_entries(_NTFS_8DOT3, requires_reboot=True)


def _ntfs_8dot3_apply() -> dict:
    return run_txn_apply(
        "rt_system", "ntfs_8dot3_off", _NTFS_8DOT3, need_admin=True,
        success_msg="已禁用 NTFS 8.3 短文件名生成（降低目录元数据开销）",
    )


def _ntfs_8dot3_restore() -> dict:
    return run_txn_restore(
        "rt_system", "ntfs_8dot3_off", aliases_of(_NTFS_8DOT3),
        success_msg="已还原 NTFS 8.3 短文件名生成设置",
    )


def _power_throttle_read() -> dict:
    return verify_reg_entries(_POWER_THROTTLE, requires_reboot=True)


def _power_throttle_apply() -> dict:
    return run_txn_apply(
        "rt_system", "power_throttling_off", _POWER_THROTTLE, need_admin=True,
        success_msg="已禁用 Windows 电源节流 (PowerThrottlingOff=1，重启生效)",
    )


def _power_throttle_restore() -> dict:
    return run_txn_restore(
        "rt_system", "power_throttling_off", aliases_of(_POWER_THROTTLE),
        success_msg="已还原 Windows 电源节流设置",
    )
