"""Windows 更新暂停 / 恢复（固定 11 项白名单，事务式）。

基于 MoBai WindowsUpdateManager (MIT) 的 PolicyConstants / UpdatePolicyService
概念 clean-room 实现。事务纪律（强制）：
* 写入范围严格限定 11 项白名单，绝不扩写其他键。
* 写前备份 / 逐项写后回读校验 / 失败回滚 / 漂移与冲突检测。
* 管理员校验；写后广播 WM_SETTINGCHANGE + UsoClient 刷新。
* 审计日志。暂停期间会错过安全修复 —— UI 必须明确警告。
"""
from __future__ import annotations

import contextlib
from ...core import paths
import ctypes
import json
import math
import os
import subprocess
import time
import winreg
from datetime import datetime, timedelta, timezone

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.log import get_logger
from ...core.registry import HKEY_LOCAL_MACHINE

logger = get_logger()

SCHEMA_VERSION = 2
LONG_PAUSE_YEARS = 10
UX_PATH = r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"
STATUS_PATH = r"SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\Settings"

# 固定 11 项白名单：(path, name, kind)
WRITABLE_VALUES = [
    (UX_PATH, "FlightSettingsMaxPauseDays", winreg.REG_DWORD),
    (UX_PATH, "PauseUpdatesStartTime", winreg.REG_SZ),
    (UX_PATH, "PauseUpdatesExpiryTime", winreg.REG_SZ),
    (UX_PATH, "PauseFeatureUpdatesStartTime", winreg.REG_SZ),
    (UX_PATH, "PauseFeatureUpdatesEndTime", winreg.REG_SZ),
    (UX_PATH, "PauseQualityUpdatesStartTime", winreg.REG_SZ),
    (UX_PATH, "PauseQualityUpdatesEndTime", winreg.REG_SZ),
    (STATUS_PATH, "PausedFeatureStatus", winreg.REG_DWORD),
    (STATUS_PATH, "PausedQualityStatus", winreg.REG_DWORD),
    (STATUS_PATH, "PausedFeatureDate", winreg.REG_SZ),
    (STATUS_PATH, "PausedQualityDate", winreg.REG_SZ),
]

_STATE_PATH = paths.app_data_path("windows_update_state.json")
_AUDIT_PATH = paths.app_data_path("windows_update_audit.log")


# ---------------------------------------------------------------------------
# 注册表读写（限定白名单）
# ---------------------------------------------------------------------------

def _read(path: str, name: str) -> dict:
    try:
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, path) as k:
            val, kind = winreg.QueryValueEx(k, name)
            return {"exists": True, "kind": kind, "value": val}
    except OSError:
        return {"exists": False, "kind": winreg.REG_DWORD, "value": None}


def _write(path: str, name: str, value, kind: int) -> None:
    with winreg.CreateKeyEx(HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def _delete(path: str, name: str) -> None:
    with contextlib.suppress(OSError):
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)


def _same(a: dict, b: dict) -> bool:
    if a["exists"] != b["exists"]:
        return False
    if not a["exists"]:
        return True
    if a["kind"] != b["kind"]:
        return False
    if a["kind"] == winreg.REG_DWORD:
        return int(a["value"]) == int(b["value"])
    return str(a["value"]) == str(b["value"])


# ---------------------------------------------------------------------------
# 状态文件 / 审计
# ---------------------------------------------------------------------------

def _load_state() -> dict | None:
    from ...core.jsonstore import load_json

    data = load_json(_STATE_PATH, default=None)
    return data if isinstance(data, dict) else None


def _save_state(state: dict | None) -> None:
    from ...core.jsonstore import save_json

    if state is None:
        try:
            if os.path.exists(_STATE_PATH):
                os.remove(_STATE_PATH)
        except OSError as exc:
            logger.debug("remove windows_update state failed: %s", exc)
        return
    save_json(_STATE_PATH, state)


def _backup_path(backup_id: str) -> str:
    return paths.app_data_path(f"windows_update_backup_{backup_id}.json")


def _append_audit(action: str, result: str, backup_id: str | None, detail: str = "") -> None:
    try:
        os.makedirs(os.path.dirname(_AUDIT_PATH), exist_ok=True)
        user = os.environ.get("USERNAME", "?")
        with open(_AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(
                f"{datetime.now(timezone.utc).isoformat()}\tComputer={os.environ.get('COMPUTERNAME', '?')}"
                f"\tUser={user}\tAction={action}\tResult={result}\tBackupId={backup_id or '-'}"
                f"\tDetail={detail.replace(chr(10), ' ').replace(chr(13), ' ')}\n"
            )
    except OSError as exc:
        logger.warning("append windows update audit failed: %s", exc)


# ---------------------------------------------------------------------------
# 值快照 / 期望值
# ---------------------------------------------------------------------------

def _capture() -> list[dict]:
    out = []
    for path, name, kind in WRITABLE_VALUES:
        data = _read(path, name)
        out.append({"path": path, "name": name, "kind": data["kind"], "exists": data["exists"], "value": data["value"]})
    return out


def _apply_snapshot(snap: dict) -> None:
    requested = {"exists": snap["exists"], "kind": snap["kind"], "value": snap["value"]}
    if snap["exists"]:
        _write(snap["path"], snap["name"], snap["value"], snap["kind"])
    else:
        _delete(snap["path"], snap["name"])
    actual = _read(snap["path"], snap["name"])
    if not _same(actual, requested):
        raise OSError(f"回读校验失败：HKLM\\{snap['path']}\\{snap['name']}")


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_desired(start: datetime, expiry: datetime) -> dict:
    start_iso = _format_utc(start)
    expiry_iso = _format_utc(expiry)
    status_date = start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    max_days = int(math.ceil((expiry - start).total_seconds() / 86400)) + 1
    desired = {}
    for path, name, kind in WRITABLE_VALUES:
        if name == "FlightSettingsMaxPauseDays":
            desired[(path, name)] = {"exists": True, "kind": kind, "value": max_days}
        elif name in ("PausedFeatureStatus", "PausedQualityStatus"):
            desired[(path, name)] = {"exists": True, "kind": kind, "value": 1}
        elif name in ("PausedFeatureDate", "PausedQualityDate"):
            desired[(path, name)] = {"exists": True, "kind": kind, "value": status_date}
        else:  # 各起止时间字符串
            if name in ("PauseUpdatesStartTime", "PauseFeatureUpdatesStartTime", "PauseQualityUpdatesStartTime"):
                desired[(path, name)] = {"exists": True, "kind": kind, "value": start_iso}
            else:
                desired[(path, name)] = {"exists": True, "kind": kind, "value": expiry_iso}
    return desired


# ---------------------------------------------------------------------------
# 状态检查
# ---------------------------------------------------------------------------

def inspect() -> dict:
    now = datetime.now(timezone.utc)
    actual = {_key(p, n): _read(p, n) for p, n, _ in WRITABLE_VALUES}

    def read_utc(path: str, name: str):
        data = actual.get(_key(path, name), {})
        if data.get("exists") and data.get("kind") == winreg.REG_SZ:
            try:
                return datetime.strptime(data["value"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        return None

    def read_dword(path: str, name: str):
        data = actual.get(_key(path, name), {})
        if data.get("exists") and data.get("kind") == winreg.REG_DWORD:
            return int(data["value"])
        return None

    overall_start = read_utc(UX_PATH, "PauseUpdatesStartTime")
    overall_expiry = read_utc(UX_PATH, "PauseUpdatesExpiryTime")
    feature_start = read_utc(UX_PATH, "PauseFeatureUpdatesStartTime")
    feature_expiry = read_utc(UX_PATH, "PauseFeatureUpdatesEndTime")
    quality_start = read_utc(UX_PATH, "PauseQualityUpdatesStartTime")
    quality_expiry = read_utc(UX_PATH, "PauseQualityUpdatesEndTime")
    feature_status = read_dword(STATUS_PATH, "PausedFeatureStatus")
    quality_status = read_dword(STATUS_PATH, "PausedQualityStatus")

    def active(start, expiry):
        return bool(start and expiry and start <= now < expiry)

    overall_active = active(overall_start, overall_expiry)
    feature_active = overall_active and active(feature_start, feature_expiry) and feature_status == 1
    quality_active = overall_active and active(quality_start, quality_expiry) and quality_status == 1

    state = _load_state()
    has_long_pause = any(d.get("exists") for d in actual.values())
    backup_available = bool(state and state.get("backup_id") and os.path.exists(_backup_path(state["backup_id"])))
    values_match = False
    managed = False
    drift = False
    if state and state.get("schema_version") == SCHEMA_VERSION and state.get("stage") == "applied":
        try:
            start = datetime.strptime(state["pause_start"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            expiry = datetime.strptime(state["pause_expiry"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (ValueError, KeyError):
            start = expiry = None
        if start and expiry:
            expected = _build_desired(start, expiry)
            values_match = all(_same(actual.get(_key(p, n), {}), expected.get((p, n), {})) for p, n, _ in WRITABLE_VALUES)
            managed = backup_available and values_match
    if state and (not backup_available or state.get("schema_version") != SCHEMA_VERSION or not values_match):
        drift = True

    return {
        "ok": True,
        "feature_active": feature_active,
        "quality_active": quality_active,
        "managed": managed,
        "conflict": has_long_pause and not managed,
        "backup_available": backup_available,
        "drift": drift,
        "overall_start": _format_utc(overall_start) if overall_start else None,
        "overall_expiry": _format_utc(overall_expiry) if overall_expiry else None,
        "details": [
            f"功能更新暂停：{'生效中' if feature_active else '未生效'} · 状态码 {feature_status if feature_status is not None else 'N/A'}",
            f"质量更新暂停：{'生效中' if quality_active else '未生效'} · 状态码 {quality_status if quality_status is not None else 'N/A'}",
            "当前由本工具管理" if managed else ("状态已漂移，需先恢复" if drift else "当前不由本工具管理"),
        ],
    }


def _key(path: str, name: str) -> tuple[str, str]:
    return (path, name)


# ---------------------------------------------------------------------------
# 暂停 / 恢复
# ---------------------------------------------------------------------------

def apply_long_pause(allow_override: bool = False) -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    before = inspect()
    if before["drift"]:
        return {"ok": False, "msg": "状态已漂移（注册表被其他程序改动）。请先「恢复原值」再重新暂停。"}
    if before["conflict"] and not allow_override:
        return {"ok": False, "msg": "检测到已有其他程序设置的暂停值，未被覆盖。请二次确认后再试。"}

    now = datetime.now(timezone.utc).replace(microsecond=0)
    expiry = now + timedelta(days=365 * LONG_PAUSE_YEARS)
    desired = _build_desired(now, expiry)
    transaction = _capture()

    previous = _load_state()
    if before["managed"] and previous and previous.get("backup_id"):
        backup_id = previous["backup_id"]
    else:
        backup_id = time.strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(4).hex()
        backup = {
            "schema_version": SCHEMA_VERSION,
            "backup_id": backup_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "computer_name": os.environ.get("COMPUTERNAME", ""),
            "values": transaction,
        }
        _save_backup(backup)

    _save_state({
        "schema_version": SCHEMA_VERSION,
        "backup_id": backup_id,
        "stage": "prepared",
        "pause_start": _format_utc(now),
        "pause_expiry": _format_utc(expiry),
    })
    try:
        for path, name, kind in WRITABLE_VALUES:
            req = desired[(path, name)]
            _write(path, name, req["value"], req["kind"])
            actual = _read(path, name)
            if not _same(actual, req):
                raise OSError(f"写入后回读校验失败：HKLM\\{path}\\{name}")
        _save_state({
            "schema_version": SCHEMA_VERSION,
            "backup_id": backup_id,
            "stage": "applied",
            "pause_start": _format_utc(now),
            "pause_expiry": _format_utc(expiry),
        })
        _broadcast_refresh()
        _append_audit("long-pause", "success", backup_id, f"pauseStart={_format_utc(now)} pauseExpiry={_format_utc(expiry)}")
        return {"ok": True, "msg": f"已暂停 Windows 更新至 {_format_utc(expiry)}（约 {LONG_PAUSE_YEARS} 年）。暂停期间将错过安全修复，请谨慎。"}
    except Exception as exc:
        rollback_errors = _rollback(transaction)
        _save_state(previous)
        _append_audit("long-pause", "failed", backup_id, f"{exc}；rollback={'ok' if not rollback_errors else rollback_errors}")
        return {"ok": False, "msg": f"暂停失败，已回滚。{exc}"}


def restore_original() -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    state = _load_state()
    if not state:
        return {"ok": False, "noop": True,
                "msg": "没有找到本工具创建的备份，未改动任何注册表值。"}
    path = _backup_path(state["backup_id"])
    try:
        with open(path, "r", encoding="utf-8") as f:
            backup = json.load(f)
    except (OSError, ValueError):
        return {"ok": False, "msg": "备份文件缺失或损坏，未改动任何注册表值。"}
    if backup.get("schema_version") != SCHEMA_VERSION:
        return {"ok": False, "msg": "备份版本不受支持，已停止恢复。"}
    if backup.get("computer_name") != os.environ.get("COMPUTERNAME", ""):
        return {"ok": False, "msg": "备份不属于当前电脑，已停止恢复。"}

    transaction = _capture()
    try:
        for snap in backup.get("values", []):
            _apply_snapshot(snap)
        _save_state(None)
        _broadcast_refresh()
        _append_audit("restore", "success", state["backup_id"])
        return {"ok": True, "msg": "已恢复暂停前的更新设置。"}
    except Exception as exc:
        rollback_errors = _rollback(transaction)
        _save_state(state)
        _append_audit("restore", "failed", state["backup_id"], f"{exc}；rollback={'ok' if not rollback_errors else rollback_errors}")
        return {"ok": False, "msg": f"恢复失败，已回滚。{exc}"}


def _rollback(snapshots: list[dict]) -> list[str]:
    errors = []
    for snap in reversed(snapshots):
        try:
            _apply_snapshot(snap)
        except Exception as exc:
            errors.append(f"{snap['name']}: {exc}")
    return errors


def _save_backup(backup: dict) -> None:
    from ...core.jsonstore import save_json

    save_json(_backup_path(backup["backup_id"]), backup)


def _broadcast_refresh() -> None:
    try:
        user32 = ctypes.windll.user32
        user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Policy", 0x0002, 5000, None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("WM_SETTINGCHANGE broadcast failed: %s", exc)
    try:
        subprocess.run(["UsoClient.exe", "RefreshSettings"], capture_output=True, check=False, timeout=30)
    except Exception as exc:  # noqa: BLE001
        logger.debug("UsoClient RefreshSettings failed: %s", exc)
