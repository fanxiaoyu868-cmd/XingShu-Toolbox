"""深度开机启动项与右键菜单扩展管理（Autoruns / ShellExView 思路）：查看 / 禁用 / 启用。

数据源：
* 注册表 ``Run`` 键（HKCU / HKLM / HKLM-WOW64）；
* 启动文件夹（当前用户 + 所有用户，.lnk 等）；
* Windows 计划任务开机触发项（非微软核心系统路径）；
* 资源管理器右键菜单扩展（ContextMenuHandlers）。

可逆机制：
* 注册表 / 右键扩展项：禁用时将原始键/值持久化至 ``startup_disabled.json`` 后移除，启用时原样写回；
* 启动文件夹项：原地重命名追加 ``.disabled`` 后缀，启用时去掉；
* 计划任务：调用 PowerShell ``Disable-ScheduledTask`` / ``Enable-ScheduledTask``。
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import winreg
from pathlib import Path

from ...core import paths
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

_DATA_DIR = paths.app_data_dir()
_DISABLED_FILE = os.path.join(_DATA_DIR, "startup_disabled.json")

_RUN_PATHS: dict[str, tuple[int, str]] = {
    "HKCU\\Run": (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"),
    "HKLM\\Run": (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run"),
    "HKLM\\Run(WOW64)": (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
}

_SHELLEX_PATHS: dict[str, tuple[int, str]] = {
    "右键\\文件(*)": (winreg.HKEY_CLASSES_ROOT, r"*\shellex\ContextMenuHandlers"),
    "右键\\文件夹": (winreg.HKEY_CLASSES_ROOT, r"Directory\shellex\ContextMenuHandlers"),
    "右键\\目录空白处": (winreg.HKEY_CLASSES_ROOT, r"Directory\Background\shellex\ContextMenuHandlers"),
}

_STARTUP_FOLDERS = [
    Path(paths.env_dir("APPDATA")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup",
    Path(paths.env_dir("ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup",
]


def _load_disabled() -> dict:
    data = load_backup(_DISABLED_FILE)
    return data if isinstance(data, dict) else {}


def _save_disabled(data: dict) -> bool:
    return save_backup(_DISABLED_FILE, data, hard_fail=False)


def _check_command_health(command: str) -> str:
    """快速判断启动命令指向的目标文件是否仍存在于磁盘上（定位孤立残余）。"""
    raw = (command or "").strip()
    if not raw or raw.startswith("{"):
        return "CLSID / 系统托管"
    exe = ""
    if raw.startswith('"'):
        end = raw.find('"', 1)
        if end > 1:
            exe = raw[1:end]
    if not exe:
        try:
            parts = shlex.split(raw, posix=False)
            exe = parts[0].strip('"') if parts else ""
        except ValueError:
            exe = raw.split(" ", 1)[0].strip('"')
    expanded = os.path.expandvars(exe)
    if os.path.isabs(expanded):
        return "正常存在" if os.path.exists(expanded) else "文件已缺失"
    return "系统命令 / 路径解析"


def _resolve_clsid_server(clsid: str) -> str:
    """尽量把右键扩展的 CLSID 反查为对应的 DLL/命令路径与说明。"""
    cid = (clsid or "").strip()
    if not cid.startswith("{"):
        return cid
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{cid}\InprocServer32") as k:
            val, _ = winreg.QueryValueEx(k, "")
            return str(val or cid)
    except OSError:
        return cid


def _enum_scheduled_logon_tasks() -> list[dict]:
    """读取用户侧非微软内置的开机/登录计划任务（失败时静默降级返回空）。"""
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$out = @(Get-ScheduledTask | Where-Object { "
        "$_.TaskPath -notlike '\\Microsoft\\*' -and "
        "($_.Triggers | Where-Object { $_.CimClass.CimClassName -match 'Logon|Boot' }) } | "
        "ForEach-Object { [PSCustomObject]@{ "
        "Name=$_.TaskName; Path=$_.TaskPath; State=$_.State.ToString(); "
        "Cmd=($_.Actions | Select-Object -First 1).Execute } });"
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
        out: list[dict] = []
        for row in parsed:
            if not isinstance(row, dict):
                continue
            tpath = str(row.get("Path") or "\\")
            tname = str(row.get("Name") or "")
            if not tname:
                continue
            cmd = str(row.get("Cmd") or "(无命令行)")
            state = str(row.get("State") or "Ready")
            enabled = state.lower() != "disabled"
            key = f"schtask|{tpath}|{tname}"
            out.append({
                "key": key,
                "name": tname,
                "command": cmd,
                "source": "计划任务",
                "type": "schtask",
                "enabled": enabled,
                "health": _check_command_health(cmd),
            })
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("enumerate scheduled logon tasks failed: %s", exc)
        return []


def _enum_shellex_items() -> list[dict]:
    """枚举资源管理器右键菜单 ContextMenuHandlers。"""
    out: list[dict] = []
    for src, (hive, sub) in _SHELLEX_PATHS.items():
        try:
            with winreg.OpenKey(hive, sub) as parent:
                count = winreg.QueryInfoKey(parent)[0]
                for i in range(count):
                    name = winreg.EnumKey(parent, i)
                    try:
                        with winreg.OpenKey(parent, name) as child:
                            val, _ = winreg.QueryValueEx(child, "")
                    except OSError:
                        val = ""
                    cmd = _resolve_clsid_server(str(val))
                    key = f"shellex|{src}|{name}"
                    out.append({
                        "key": key,
                        "name": name,
                        "command": f"{cmd} ({val})" if val and cmd != val else (cmd or name),
                        "source": src,
                        "type": "shellex",
                        "enabled": True,
                        "clsid": str(val),
                        "health": _check_command_health(cmd),
                    })
        except OSError as exc:
            logger.debug("enumerate shellex %s failed: %s", src, exc)
    return out


def list_startup(*, include_extended: bool = True) -> dict:
    """枚举全部启动项（Run / 启动文件夹 / 可选计划任务与右键扩展），返回 ``{ok, items}``。"""
    items: dict[str, dict] = {}

    def add(key: str, item: dict) -> None:
        items[key] = item

    # 注册表 Run
    for src, (hive, path) in _RUN_PATHS.items():
        try:
            with winreg.OpenKey(hive, path) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, value, _kind = winreg.EnumValue(k, i)
                    key = f"registry|{src}|{name}"
                    cmd_str = str(value)
                    add(key, {
                        "key": key,
                        "name": name,
                        "command": cmd_str,
                        "source": src,
                        "type": "registry",
                        "enabled": True,
                        "health": _check_command_health(cmd_str),
                    })
        except OSError as exc:
            logger.debug("enumerate startup key %s failed: %s", src, exc)

    # 启动文件夹
    for folder in _STARTUP_FOLDERS:
        if not folder.is_dir():
            continue
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            disabled = entry.name.lower().endswith(".disabled")
            display = entry.name[:-len(".disabled")] if disabled else entry.name
            add(f"file|{entry}", {
                "key": f"file|{entry}",
                "name": display,
                "command": str(entry),
                "source": "启动文件夹",
                "type": "file",
                "enabled": not disabled,
                "health": "正常存在",
            })

    if include_extended:
        for row in _enum_scheduled_logon_tasks():
            add(row["key"], row)
        for row in _enum_shellex_items():
            add(row["key"], row)

    # 已禁用的注册表与右键项（从备份回显，便于重新启用）
    for key, rec in _load_disabled().items():
        rtype = rec.get("type")
        if rtype in ("registry", "shellex") and key not in items:
            cmd_str = rec.get("command", "")
            items[key] = {
                "key": key,
                "name": rec.get("name", key),
                "command": cmd_str,
                "source": rec.get("source", "HKCU\\Run"),
                "type": rtype,
                "enabled": False,
                "health": _check_command_health(cmd_str),
            }

    ordered = sorted(items.values(), key=lambda x: (not x["enabled"], x["source"], x["name"].lower()))
    return {"ok": True, "items": ordered}


def set_enabled(key: str, enabled: bool) -> dict:
    """启用 / 禁用指定启动项、计划任务或右键菜单扩展。"""
    if key.startswith("registry|"):
        return _set_registry(key, enabled)
    if key.startswith("file|"):
        return _set_file(key, enabled)
    if key.startswith("schtask|"):
        return _set_schtask(key, enabled)
    if key.startswith("shellex|"):
        return _set_shellex(key, enabled)
    return Result(False, "未知的启动项类型").as_dict()


def _set_registry(key: str, enabled: bool) -> dict:
    _, src, name = key.split("|", 2)
    hive, path = _RUN_PATHS[src]
    if enabled:
        disabled = _load_disabled()
        rec = disabled.pop(key, None)
        if rec is None:
            return Result(False, f"未找到 {name} 的禁用记录").as_dict()
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, name, 0, rec.get("kind", winreg.REG_SZ), rec["command"])
        except OSError as exc:
            return Result(False, f"启用 {name} 失败（可能需管理员权限）：{exc}").as_dict()
        _save_disabled(disabled)
        return Result(True, f"已启用 {name}").as_dict()
    try:
        with winreg.OpenKey(hive, path) as k:
            value, kind = winreg.QueryValueEx(k, name)
    except OSError:
        return Result(False, f"读取 {name} 失败").as_dict()
    disabled = _load_disabled()
    disabled[key] = {"type": "registry", "name": name, "command": str(value),
                     "kind": kind, "source": src}
    if not _save_disabled(disabled):
        return Result(False, f"禁用 {name} 失败：无法写入禁用记录").as_dict()
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError as exc:
        return Result(False, f"禁用 {name} 失败（可能需管理员权限）：{exc}").as_dict()
    return Result(True, f"已禁用 {name}").as_dict()


def _set_file(key: str, enabled: bool) -> dict:
    path = Path(key.split("|", 1)[1])
    if not path.exists():
        return Result(False, "启动项文件已不存在").as_dict()
    try:
        if enabled:
            if path.name.lower().endswith(".disabled"):
                path.rename(path.with_name(path.name[:-len(".disabled")]))
            return Result(True, f"已启用 {path.stem}").as_dict()
        if path.name.lower().endswith(".disabled"):
            return Result(True, f"{path.stem} 已处于禁用状态", noop=True).as_dict()
        path.rename(path.with_name(path.name + ".disabled"))
        return Result(True, f"已禁用 {path.stem}").as_dict()
    except OSError as exc:
        return Result(False, f"操作失败：{exc}").as_dict()


def _set_schtask(key: str, enabled: bool) -> dict:
    _, tpath, tname = key.split("|", 2)
    verb = "Enable-ScheduledTask" if enabled else "Disable-ScheduledTask"
    safe_path = tpath.replace("'", "''")
    safe_name = tname.replace("'", "''")
    cmd = f"{verb} -TaskPath '{safe_path}' -TaskName '{safe_name}' -ErrorAction Stop | Out-Null"
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            return Result(True, f"已{'启用' if enabled else '禁用'}计划任务 {tname}").as_dict()
        err = (proc.stderr or proc.stdout or "").strip()
        return Result(False, f"操作计划任务失败（需管理员权限）：{err}").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduled task %s failed: %s", tname, exc)
        return Result(False, f"操作计划任务异常：{exc}").as_dict()


def _set_shellex(key: str, enabled: bool) -> dict:
    _, src, name = key.split("|", 2)
    if src not in _SHELLEX_PATHS:
        return Result(False, f"未知右键位置：{src}").as_dict()
    hive, base_sub = _SHELLEX_PATHS[src]
    full_sub = f"{base_sub}\\{name}"
    if enabled:
        disabled = _load_disabled()
        rec = disabled.pop(key, None)
        if rec is None:
            return Result(False, f"未找到右键扩展 {name} 的备份记录").as_dict()
        try:
            with winreg.CreateKey(hive, full_sub) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(rec.get("clsid") or rec.get("command") or ""))
        except OSError as exc:
            return Result(False, f"恢复右键扩展 {name} 失败（需管理员权限）：{exc}").as_dict()
        _save_disabled(disabled)
        return Result(True, f"已恢复右键扩展 {name}").as_dict()
    try:
        with winreg.OpenKey(hive, full_sub) as k:
            val, _ = winreg.QueryValueEx(k, "")
    except OSError:
        val = ""
    disabled = _load_disabled()
    disabled[key] = {
        "type": "shellex",
        "name": name,
        "command": _resolve_clsid_server(str(val)),
        "clsid": str(val),
        "source": src,
    }
    if not _save_disabled(disabled):
        return Result(False, f"禁用右键扩展 {name} 失败：无法写入备份").as_dict()
    try:
        winreg.DeleteKey(hive, full_sub)
    except OSError as exc:
        return Result(False, f"禁用右键扩展 {name} 失败（需管理员权限）：{exc}").as_dict()
    return Result(True, f"已禁用右键扩展 {name}").as_dict()
