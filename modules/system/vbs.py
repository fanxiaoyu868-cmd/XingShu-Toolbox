"""VBS（基于虚拟化的安全）关闭 / 恢复。

设计参考 MoBai Tool v1.9.54 (GPL-3.0) 的 MainController.System.cs 原理，clean-room 重写。
安全铁律（本模块强制）：
* 所有写操作需管理员权限。
* 尊重组策略与 UEFI 锁：检测到策略 / 锁定时直接拒绝，绝不碰 Secure Boot / 固件。
* 关闭前先备份原配置（SchemaVersion=1 + 计算机名 + 时间戳），恢复时校验计算机名。
* 每次操作写审计日志。
* 修改需重启才生效，由 UI 提示并引导重启。
"""
from __future__ import annotations

import contextlib
from ...core import paths
import json
import os
import re
import subprocess
import time
import winreg
from datetime import datetime

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.registry import HKEY_LOCAL_MACHINE
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

_SCHEMA_VERSION = 1
_BACKUP_PATH = paths.app_data_path("vbs_backup.json")
_AUDIT_PATH = paths.app_data_path("vbs_audit.log")

# (subkey, value_name) —— 关闭 VBS 时全部置 0。
VBS_TARGETS = [
    (r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "EnableVirtualizationBasedSecurity"),
    (r"SYSTEM\CurrentControlSet\Control\Lsa", "LsaCfgFlags"),
    (r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity", "Enabled"),
    (r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\CredentialGuard", "Enabled"),
]

_SERVICE_NAMES = {
    1: "Credential Guard",
    2: "内存完整性 (HVCI)",
    3: "系统防护安全启动",
    4: "SMM 固件测量",
    5: "内核模式硬件强制堆栈保护",
    6: "内核模式硬件强制堆栈保护（审核）",
    7: "Hypervisor-Enforced Paging Translation",
}


# ---------------------------------------------------------------------------
# 低层读写
# ---------------------------------------------------------------------------

def _read_reg(path: str, name: str) -> dict:
    """读注册表值，返回 {exists, value}。"""
    try:
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, path) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return {"exists": True, "value": val}
    except OSError:
        return {"exists": False, "value": None}


def _write_reg_dword(path: str, name: str, value: int) -> None:
    with winreg.CreateKeyEx(HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(value))


def _read_hypervisor_launch() -> tuple[bool, str | None]:
    """读取 {current} 的 hypervisorlaunchtype。返回 (是否存在, 值)。"""
    try:
        r = subprocess.run(
            ["bcdedit", "/enum", "{current}"],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=30, check=False,
        )
        if r.returncode != 0:
            raise OSError(r.stderr.strip() or "bcdedit 退出码非 0")
        m = re.search(r"(?im)^\s*hypervisorlaunchtype\s+(\S+)\s*$", r.stdout)
        return (True, m.group(1)) if m else (False, None)
    except Exception as exc:
        logger.warning("read hypervisorlaunch failed: %s", exc)
        return (False, None)


def _set_hypervisor_launch(value: str) -> None:
    r = subprocess.run(
        ["bcdedit", "/set", "{current}", "hypervisorlaunchtype", value],
        capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
        timeout=30, check=False,
    )
    if r.returncode != 0:
        raise OSError(r.stderr.strip() or "bcdedit 修改失败")


def _delete_hypervisor_launch() -> None:
    r = subprocess.run(
        ["bcdedit", "/deletevalue", "{current}", "hypervisorlaunchtype"],
        capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
        timeout=30, check=False,
    )
    if r.returncode != 0:
        raise OSError(r.stderr.strip() or "bcdedit 删除失败")


# ---------------------------------------------------------------------------
# 管理限制检测（组策略 / UEFI 锁）
# ---------------------------------------------------------------------------

def _get_management_block() -> str:
    """返回空串表示可操作；否则返回阻止原因。"""
    policy_vbs = _read_reg(r"SOFTWARE\Policies\Microsoft\Windows\DeviceGuard", "EnableVirtualizationBasedSecurity")
    policy_cg = _read_reg(r"SOFTWARE\Policies\Microsoft\Windows\DeviceGuard", "LsaCfgFlags")
    if (policy_vbs["exists"] and int(policy_vbs["value"] or 0) > 0) or \
            (policy_cg["exists"] and int(policy_cg["value"] or 0) > 0):
        return "检测到策略正在启用 VBS 或 Credential Guard。请通过授权组策略 / Intune / MDM 渠道更改；本工具不会覆盖该策略。"
    vbs_lock = _read_reg(r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "Locked")
    hvci_lock = _read_reg(r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity", "Locked")
    lsa = _read_reg(r"SYSTEM\CurrentControlSet\Control\Lsa", "LsaCfgFlags")
    if (vbs_lock["exists"] and int(vbs_lock["value"] or 0) == 1) or \
            (hvci_lock["exists"] and int(hvci_lock["value"] or 0) == 1) or \
            (lsa["exists"] and int(lsa["value"] or 0) == 1):
        return "检测到 UEFI 锁定的 VBS / 内存完整性 / Credential Guard 配置。本工具不会修改 Secure Boot 或 UEFI 固件。"
    return ""


# ---------------------------------------------------------------------------
# 备份 / 审计
# ---------------------------------------------------------------------------

def _load_backup() -> dict | None:
    # 无文件→None；损坏→空 dict，同样视为无备份。
    if not os.path.exists(_BACKUP_PATH):
        return None
    data = load_backup(_BACKUP_PATH, default={})
    return data if isinstance(data, dict) and data else None


def _save_backup(data: dict) -> None:
    # 关闭前备份失败必须硬失败：不得在无备份时继续改系统。
    save_backup(_BACKUP_PATH, data)


def _append_audit(operation: str, result: str, detail: str) -> None:
    try:
        os.makedirs(os.path.dirname(_AUDIT_PATH), exist_ok=True)
        user = os.environ.get("USERNAME", "?")
        with open(_AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(
                f"{datetime.now().isoformat()}\tComputer={os.environ.get('COMPUTERNAME', '?')}"
                f"\tUser={user}\tOperation={operation}\tResult={result}"
                f"\tDetail={detail.replace(chr(10), ' ').replace(chr(13), ' ')}\n"
            )
    except OSError as exc:
        logger.warning("append vbs audit failed: %s", exc)


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------

def _read_wmi_status() -> dict:
    """读取 Win32_DeviceGuard 实际状态，返回 {code, services}。"""
    ps = (
        "$d=Get-CimInstance -Namespace root\\Microsoft\\Windows\\DeviceGuard "
        "-ClassName Win32_DeviceGuard -ErrorAction SilentlyContinue; "
        "if($d){[PSCustomObject]@{VBS=$d.VirtualizationBasedSecurityStatus;"
        "Services=($d.SecurityServicesRunning -join ',')}|ConvertTo-Json -Compress}"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=30, check=False,
        )
        out = r.stdout.strip()
        if not out:
            return {"code": None, "services": []}
        data = json.loads(out)
        code = data.get("VBS")
        svc = [int(x) for x in str(data.get("Services", "")).split(",")
               if str(x).strip().isdigit() and int(x) != 0]
        return {"code": code, "services": svc}
    except Exception:
        return {"code": None, "services": []}


def status() -> dict:
    """汇总 VBS 状态，供 UI 展示。"""
    wmi = _read_wmi_status()
    code = wmi.get("code")
    if code == 0:
        status_text = "未启用"
    elif code == 1:
        status_text = "已启用但未运行"
    elif code == 2:
        status_text = "正在运行"
    else:
        status_text = "无法读取"
    services = [_SERVICE_NAMES.get(s, f"服务代码 {s}") for s in wmi.get("services", [])]
    launch_exists, launch_val = _read_hypervisor_launch()
    # 键用完整路径避免 HVCI 与 Credential Guard 同名 "Enabled" 冲突
    def _v(path: str, name: str):
        val = _read_reg(path, name)["value"]
        return "未设置" if val is None else str(val)
    config_line = (
        f"VBS={_v(r'SYSTEM\\CurrentControlSet\\Control\\DeviceGuard', 'EnableVirtualizationBasedSecurity')}"
        f"，内存完整性={_v(r'SYSTEM\\CurrentControlSet\\Control\\DeviceGuard\\Scenarios\\HypervisorEnforcedCodeIntegrity', 'Enabled')}"
        f"，Credential Guard={_v(r'SYSTEM\\CurrentControlSet\\Control\\Lsa', 'LsaCfgFlags')}"
    )
    backup = _load_backup()
    return {
        "ok": True,
        "status_code": code,
        "status_text": status_text,
        "services": services,
        "hypervisor_launch": launch_val if launch_exists else "默认值",
        "config_line": config_line,
        "management_block": _get_management_block(),
        "backup_available": backup is not None,
    }


# ---------------------------------------------------------------------------
# 关闭 / 恢复
# ---------------------------------------------------------------------------

def disable() -> dict:
    """关闭 VBS：先备份，再写入 4 个注册表值 + 引导配置 hypervisorlaunchtype off。"""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    blocked = _get_management_block()
    if blocked:
        _append_audit("DisableVBS", "Blocked", blocked)
        return {"ok": False, "msg": blocked}

    created = _save_backup_if_absent()
    # 记录写前的注册表值：bcdedit 失败时回滚，避免留下「注册表已关、引导未关」的半应用状态。
    prev_values = [_read_reg(path, name) | {"path": path, "name": name} for path, name in VBS_TARGETS]
    try:
        for path, name in VBS_TARGETS:
            _write_reg_dword(path, name, 0)
        _set_hypervisor_launch("off")
        detail = ("已备份原配置并写入关闭设置" if created else "沿用现有备份并重新写入关闭设置") + "；等待重启生效。"
        _append_audit("DisableVBS", "Success", detail)
        return {"ok": True, "msg": detail, "needs_restart": True}
    except Exception as exc:
        # 尽力回滚注册表（bcdedit 是最后一步，失败说明引导配置未改动）。
        try:
            for entry in prev_values:
                _restore_reg_entry(entry)
        except Exception as exc:
            logger.debug("rollback vbs entry failed: %s", exc)
        _append_audit("DisableVBS", "Failed", str(exc))
        return {"ok": False, "msg": f"关闭 VBS 失败（已回滚注册表改动）：{exc}"}


def restore() -> dict:
    """恢复 VBS：优先按备份原样还原；无备份则启用 VBS 与内存完整性（不启用 UEFI 锁 / Credential Guard）。"""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    try:
        backup = _load_backup()
        if backup is not None:
            if backup.get("SchemaVersion") != _SCHEMA_VERSION or \
                    backup.get("ComputerName") != os.environ.get("COMPUTERNAME", ""):
                raise ValueError("VBS 配置备份版本无效或不属于当前电脑，已停止恢复。")
            for entry in backup.get("Registry", []):
                _restore_reg_entry(entry)
            boot = backup.get("Boot") or {}
            if boot.get("Exists"):
                # 按备份原样写回 launchtype（大小写归一），勿把 Enable 等写成 auto
                raw = (boot.get("Value") or "").strip().lower() or "auto"
                _set_hypervisor_launch(raw)
            else:
                _delete_hypervisor_launch()
            _archive_backup()
            detail = "已恢复关闭前配置并留档；等待重启生效。"
            _append_audit("RestoreVBS", "Success", detail)
            return {"ok": True, "msg": detail, "needs_restart": True}
        # 无备份：启用 VBS + 内存完整性（默认保守，不启用 UEFI 锁 / Credential Guard）
        _write_reg_dword(r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "EnableVirtualizationBasedSecurity", 1)
        _write_reg_dword(r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "RequirePlatformSecurityFeatures", 1)
        _write_reg_dword(r"SYSTEM\CurrentControlSet\Control\DeviceGuard", "Locked", 0)
        hvci = r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity"
        _write_reg_dword(hvci, "Enabled", 1)
        _write_reg_dword(hvci, "Locked", 0)
        _set_hypervisor_launch("auto")
        detail = "没有历史备份；已启用 VBS 与内存完整性（未启用 UEFI 锁或 Credential Guard）；等待重启生效。"
        _append_audit("EnableVBS", "Success", detail)
        return {"ok": True, "msg": detail, "needs_restart": True}
    except Exception as exc:
        _append_audit("RestoreOrEnableVBS", "Failed", str(exc))
        return {"ok": False, "msg": f"恢复 VBS 失败：{exc}"}


def _save_backup_if_absent() -> bool:
    if os.path.exists(_BACKUP_PATH):
        return False
    launch_exists, launch_val = _read_hypervisor_launch()
    backup = {
        "SchemaVersion": _SCHEMA_VERSION,
        "CreatedAt": datetime.now().isoformat(),
        "ComputerName": os.environ.get("COMPUTERNAME", ""),
        "Registry": [_read_reg(path, name) | {"path": path, "name": name}
                     for path, name in VBS_TARGETS],
        "Boot": {"Exists": launch_exists, "Value": launch_val},
    }
    _save_backup(backup)
    return True


def _restore_reg_entry(entry: dict) -> None:
    path, name = entry["path"], entry["name"]
    with winreg.CreateKeyEx(HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as k:
        if entry["exists"]:
            # 备份中存储的 DWORD 值经 JSON 序列化仍为 int，直接写入。
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(entry.get("value", 0)))
        else:
            with contextlib.suppress(OSError):
                winreg.DeleteValue(k, name)


def _archive_backup() -> None:
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        archive = os.path.join(os.path.dirname(_BACKUP_PATH), f"vbs-configuration-restored-{stamp}.json")
        os.replace(_BACKUP_PATH, archive)
    except OSError as exc:
        logger.warning("archive vbs backup failed: %s", exc)
