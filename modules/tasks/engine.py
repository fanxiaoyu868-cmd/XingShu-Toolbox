"""计划任务优化：批量裁剪 Windows 后台计划任务。

参考 YuqiEngine（宇奇引擎）功能矩阵「任务调度」模块实现思路，clean-room
按烬工具箱的 TweakDef 模式重写。操作对象为标准 Windows 计划任务，仅做
启用/禁用切换，全部可逆：

* 修改经 PowerShell ``Disable/Enable-ScheduledTask`` 完成，需管理员权限；
* 首次禁用前将任务原始状态（Ready/Running/Disabled 等）持久化到
  ``tasks_backup.json``，恢复时按原始状态回写；
* 状态读取采用**单次批量查询 + 3 秒 TTL 缓存**：一次 PowerShell 调用
  读取全部任务状态，避免逐卡拉起进程（16 次冷启动过慢）。
"""
from __future__ import annotations

from ...core import paths
import subprocess
import time

from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.tweaks_kit import TweakDef, run_elevated_if_needed

logger = get_logger()

_BACKUP_PATH = paths.app_data_path("tasks_backup.json")

# (tweak_id, 任务名, 任务路径, 烬风险等级)
# 路径来自 BuiltInOptimizationOperationProvider.BuildTasksModule；
# 路径必须以反斜杠结尾（Get-ScheduledTask -TaskPath 要求）。
_TASKS: list[tuple[str, str, str, str]] = [
    ("tasks_app_experience", "Microsoft Compatibility Appraiser",
     "\\Microsoft\\Windows\\Application Experience\\", "低风险"),
    ("tasks_auto_proxy", "Proxy",
     "\\Microsoft\\Windows\\Autochk\\", "低风险"),
    ("tasks_ceip", "Consolidator",
     "\\Microsoft\\Windows\\Customer Experience Improvement Program\\", "低风险"),
    ("tasks_cleanup", "StartComponentCleanup",
     "\\Microsoft\\Windows\\Servicing\\", "低风险"),
    ("tasks_defrag", "ScheduledDefrag",
     "\\Microsoft\\Windows\\Defrag\\", "低风险"),
    ("tasks_disk_diag", "Microsoft-Windows-DiskDiagnosticDataCollector",
     "\\Microsoft\\Windows\\DiskDiagnostic\\", "低风险"),
    ("tasks_store_update", "Automatic App Update",
     "\\Microsoft\\Windows\\WindowsUpdate\\", "低风险"),
    ("tasks_sync_center", "SyncCenterScheduledSync",
     "\\Microsoft\\Windows\\SyncCenter\\", "低风险"),
    ("tasks_backup_notify", "ConfigNotification",
     "\\Microsoft\\Windows\\WindowsBackup\\", "低风险"),
    ("tasks_policy_update", "Scheduled Start",
     "\\Microsoft\\Windows\\WindowsUpdate\\", "低风险"),
    ("tasks_remote_assist", "RemoteAssistanceTask",
     "\\Microsoft\\Windows\\RemoteAssistance\\", "低风险"),
    ("tasks_store_features", "CreateObjectTask",
     "\\Microsoft\\Windows\\CloudExperienceHost\\", "低风险"),
    ("tasks_sync_features", "BackgroundUploadTask",
     "\\Microsoft\\Windows\\SettingSync\\", "低风险"),
    ("tasks_windows_update", "Schedule Scan",
     "\\Microsoft\\Windows\\UpdateOrchestrator\\", "中风险"),
    ("tasks_xbox_save", "XblGameSaveTask",
     "\\Microsoft\\XblGameSave\\", "低风险"),
    ("tasks_xbox_logon", "XblGameSaveTaskLogon",
     "\\Microsoft\\XblGameSave\\", "低风险"),
]

_IDS = [t[0] for t in _TASKS]

_STATE_TEXT = {
    "Disabled": "已优化",
    "Ready": "未禁用",
    "Running": "运行中",
    "NOT_FOUND": "未安装",
    "ERROR": "读取失败",
}


def _ps(script: str) -> tuple[int, str, str]:
    """执行一段 PowerShell，返回 (returncode, stdout, stderr)。"""
    full = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "Import-Module ScheduledTasks;"
        + script
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", full],
            capture_output=True, text=True, encoding="utf-8",
            errors="ignore", check=False, timeout=20,
        )
    except subprocess.TimeoutExpired:
        logger.warning("powershell command timed out: %.120s", script)
        return 1, "", "命令执行超时（20s）"
    return r.returncode, r.stdout, r.stderr


# --- 批量状态读取（单次 PowerShell + TTL 缓存） -----------------------------

_batch_cache: dict = {"ts": 0.0, "data": {}}
# TTL=5s：3s 太短，切页后反复刷新会频繁触发 PowerShell 冷启动（2-5s）。
_TTL = 5.0


def _batch_states() -> dict[str, str]:
    """一次查询全部任务状态，返回 {tweak_id: state}；带 TTL 缓存。"""
    now = time.monotonic()
    if now - _batch_cache["ts"] < _TTL and _batch_cache["data"]:
        return _batch_cache["data"]
    pairs = ", ".join(
        f"@('{t[2]}','{t[1]}')" for t in _TASKS
    )
    script = (
        "$items=@(" + pairs + ");"
        "foreach($i in $items){"
        "try{$task=Get-ScheduledTask -TaskPath $i[0] -TaskName $i[1] -ErrorAction Stop;"
        "Write-Output ('###'+$i[1]+'='+$task.State.ToString())}"
        "catch{if($_.Exception.Message -match 'cannot find|找不到|not found|不存在'){"
        "Write-Output ('###'+$i[1]+'=NOT_FOUND')}"
        "else{Write-Output ('###'+$i[1]+'=ERROR')}}}"
    )
    code, out, _err = _ps(script)
    data: dict[str, str] = {}
    if code == 0:
        by_name = {t[1]: t[0] for t in _TASKS}
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("###"):
                continue
            body = line[3:]
            name, _, state = body.partition("=")
            tid = by_name.get(name)
            if tid is not None:
                data[tid] = state or "UNKNOWN"
    # 未出现在输出中的任务按「读取失败」处理（脚本异常退出等）
    for tid in _IDS:
        data.setdefault(tid, "ERROR")
    # 注意：必须在查询完成后再取时间戳——若用函数入口的 now，
    # PowerShell 冷启动 5s+ 会让缓存写入瞬间即「过期」，TTL 形同虚设。
    _batch_cache.update({"ts": time.monotonic(), "data": data})
    return data


def _task_read(tweak_id: str) -> dict:
    state = _batch_states().get(tweak_id, "ERROR")
    return {"state": _STATE_TEXT.get(state, state)}


# --- 启用/禁用 ------------------------------------------------------------

def _task_change(tweak_id: str, enable: bool) -> dict:
    entry = next(t for t in _TASKS if t[0] == tweak_id)
    _name, path = entry[1], entry[2]
    script = (
        f"$p='{path}';$n='{_name}';"
        "$t=Get-ScheduledTask -TaskPath $p -TaskName $n -ErrorAction Stop;"
        + ("Enable-ScheduledTask -InputObject $t -ErrorAction Stop" if enable
           else "Disable-ScheduledTask -InputObject $t -ErrorAction Stop")
        + " | Out-Null;"
        "(Get-ScheduledTask -TaskPath $p -TaskName $n).State.ToString()"
    )
    code, out, err = _ps(script)
    state = out.strip().splitlines()[-1].strip() if out.strip() else "?"
    if code != 0:
        tail = err.strip().splitlines()[-1][:80] if err.strip() else "未知错误"
        return {"ok": False, "msg": f"操作失败：{tail}"}
    if enable:
        return {"ok": True, "msg": f"已启用（当前 {state}）"}
    return {"ok": state == "Disabled", "msg": "已禁用" if state == "Disabled"
            else f"禁用后回读状态异常（{state}）"}


def _task_apply(tweak_id: str) -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    state = _batch_states().get(tweak_id, "ERROR")
    if state == "Disabled":
        return {"ok": True, "msg": "任务已处于禁用状态"}
    if state in ("NOT_FOUND", "ERROR"):
        return {"ok": False, "msg": "任务不存在或不可读，未执行操作"}

    # 1) 先落盘备份（硬失败：写不了备份绝不改系统）。
    #    备份记录禁用前的原始状态，供「恢复」使用。
    backup = _load_backup()
    newly_added = tweak_id not in backup
    if newly_added:
        entry = next(t for t in _TASKS if t[0] == tweak_id)
        backup[tweak_id] = {"task": entry[1], "path": entry[2], "state": state}
        try:
            _save_backup(backup, hard_fail=True)
        except OSError as exc:
            return {"ok": False, "msg": f"备份写入失败，已中止（未修改系统）：{exc}"}

    # 2) 再禁用任务
    r = _task_change(tweak_id, enable=False)
    if not r.get("ok"):
        # 3) 禁用失败 → 回滚刚写入的备份条目，避免"恢复"时
        #    Enable 一个从未被本工具禁用的任务。
        if newly_added:
            backup.pop(tweak_id, None)
            try:
                _save_backup(backup, hard_fail=True)
            except OSError:  # noqa: BLE001 - 回滚失败仅记日志，不掩盖原始错误
                logger.warning("回滚计划任务备份失败：%s", tweak_id)
        return r

    _batch_cache["ts"] = 0.0  # 强制下次刷新
    return r


def _task_restore(tweak_id: str) -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    backup = _load_backup()
    original = backup.pop(tweak_id, None)
    if original is None:
        return {"ok": True, "msg": "无备份记录，无需恢复"}
    r = _task_change(tweak_id, enable=True)
    if r.get("ok"):
        _save_backup(backup)
        _batch_cache["ts"] = 0.0
    return r


# --- 备份文件 -------------------------------------------------------------

def _load_backup() -> dict:
    return load_backup(_BACKUP_PATH, default={})


def _save_backup(data: dict, *, hard_fail: bool = False) -> bool:
    """写回计划任务备份。

    默认软失败（用于恢复后清理备份）；**改系统前的备份写入必须传
    ``hard_fail=True``**，失败即中止，见 ``core/backup_store`` 约定。
    """
    return save_backup(_BACKUP_PATH, data, hard_fail=hard_fail)


# --- TweakDef 列表 ---------------------------------------------------------

_DESC = {
    "tasks_app_experience": ("关闭 Microsoft Compatibility Appraiser，阻止兼容性评估在游戏时段占用资源。", "禁用 Application Experience"),
    "tasks_auto_proxy": ("关闭 Autochk\\Proxy 计划任务，避免多余网络探测。", "禁用自动代理检测"),
    "tasks_ceip": ("停止 Customer Experience Improvement Program\\Consolidator 客户体验计划上报。", "禁用 CEIP 计划任务"),
    "tasks_cleanup": ("关闭 Servicing\\StartComponentCleanup，避免组件维护任务在游戏时段占用磁盘。", "禁用组件维护任务"),
    "tasks_defrag": ("阻止 ScheduledDefrag 在游戏高峰期运行磁盘碎片整理。", "禁用磁盘碎片整理"),
    "tasks_disk_diag": ("关闭 DiskDiagnosticDataCollector，降低磁盘扫描干扰。", "禁用磁盘诊断"),
    "tasks_store_update": ("关闭 WindowsUpdate\\Automatic App Update，阻止商店应用自动更新。", "禁用商店自动更新"),
    "tasks_sync_center": ("停用 SyncCenterScheduledSync，避免同步中心后台同步。", "禁用 Sync Center"),
    "tasks_backup_notify": ("关闭 WindowsBackup\\ConfigNotification，消除备份提醒弹窗。", "禁用备份通知"),
    "tasks_policy_update": ("关闭 WindowsUpdate\\Scheduled Start，避免更新策略刷新在游戏时段抢占资源。", "禁用更新策略任务"),
    "tasks_remote_assist": ("关闭 RemoteAssistanceTask，防止远程协助后台驻留。", "禁用远程协助计划"),
    "tasks_store_features": ("阻断 CloudExperienceHost\\CreateObjectTask 商店功能安装入口。", "禁用 Store Feature Installers"),
    "tasks_sync_features": ("关闭 SettingSync\\BackgroundUploadTask，避免设置同步占用带宽。", "禁用 SettingSync"),
    "tasks_windows_update": ("关闭 UpdateOrchestrator\\Schedule Scan，避免更新扫描在游戏时段占用资源；安全更新可发现性需手动重检。", "禁用 Windows Update 扫描"),
    "tasks_xbox_save": ("停止 XblGameSaveTask，减少 Xbox 云存档同步触发。", "禁用 Xbox 功能任务"),
    "tasks_xbox_logon": ("关闭 XblGameSaveTaskLogon，防止 Xbox 登录任务开机自启。", "禁用 Xbox 登录任务"),
}

TWEAKS: list[TweakDef] = [
    TweakDef(tid, "计划任务", _DESC[tid][1], _DESC[tid][0], risk, True,
             lambda tid=tid: _task_read(tid),
             lambda tid=tid: _task_apply(tid),
             lambda tid=tid: _task_restore(tid))
    for tid, _name, _path, risk in _TASKS
]
