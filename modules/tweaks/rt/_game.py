"""Game / display / input oriented registry tweaks.

**v1.2.51+ 迁移到 F2 事务层**：写入/还原统一走 `_common.run_txn_apply` /
`run_txn_restore`（模板同 `modules/privacy/engine.py`）。本文件 10 个 apply 里有 4 个
是"一次写多值"（全屏优化 4 个、多媒体游戏任务 5 个、鼠标加速 4 个、Xbox Game Bar 2 个），
旧实现 `ok &= write_value(...)` 中途失败时**已写的值留在系统里不回滚**，而界面显示
"操作失败"。现由事务层逆序回滚 + 读回校验 + 落审计。

函数名与签名全部保留（`_defs.py` 按名字引用），只换实现；别名一字未改，
用户磁盘上已有的备份仍可还原。原文案里的生效时机信息通过 `success_msg` 保住。
"""
from __future__ import annotations

from ....core.log import get_logger
from ....core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE
from ....core.verify_probe import verify_reg_entries
from ._common import aliases_of, run_txn_apply, run_txn_restore

_logger = get_logger()

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

_GCS = r"System\GameConfigStore"
_POLICY_GAMEDVR = r"SOFTWARE\Policies\Microsoft\Windows\GameDVR"
_MMSYSTEM = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
_GAMES_TASK = _MMSYSTEM + r"\Tasks\Games"
_GFXDRV = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
_GAMEBAR = r"Software\Microsoft\GameBar"
_CV_GAMEDVR = r"Software\Microsoft\Windows\CurrentVersion\GameDVR"
_DWM = r"SOFTWARE\Microsoft\Windows\Dwm"
_KERNEL = r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel"
_PSCHED = r"SOFTWARE\Policies\Microsoft\Windows\Psched"

_FSE = [
    ("HKCU1", HKCU, _GCS, "GameDVR_FSEBehaviorMode", 2),
    ("HKCU2", HKCU, _GCS, "GameDVR_HonorUserFSEBehaviorMode", 1),
    ("HKCU3", HKCU, _GCS, "GameDVR_FSEBehavior", 2),
    ("HKLM1", HKLM, _POLICY_GAMEDVR, "AllowGameDVR", 0),
]
_NETWORK = [
    ("HKLM1", HKLM, _MMSYSTEM, "NetworkThrottlingIndex", 0xFFFFFFFF),
    ("HKLM2", HKLM, _MMSYSTEM, "SystemResponsiveness", 0),
]
_GAME_TASK = [
    ("GPU", HKLM, _GAMES_TASK, "GPU Priority", 8),
    ("Priority", HKLM, _GAMES_TASK, "Priority", 6),
    ("Sched", HKLM, _GAMES_TASK, "Scheduling Category", "High"),
    ("SFIO", HKLM, _GAMES_TASK, "SFIO Priority", "High"),
    ("BG", HKLM, _GAMES_TASK, "Background Only", "False"),
]
_HAGS = [("HKLM", HKLM, _GFXDRV, "HwSchMode", 2)]
_GAME_MODE = [
    ("HKCU1", HKCU, _GAMEBAR, "AllowAutoGameMode", 1),
    ("HKCU2", HKCU, _GAMEBAR, "AutoGameModeEnabled", 1),
]
_GAMEBAR_OFF = [
    ("HKCU1", HKCU, _CV_GAMEDVR, "AppCaptureEnabled", 0),
    ("HKCU2", HKCU, _CV_GAMEDVR, "GameDVR_Enabled", 0),
]
_MPO = [("HKLM", HKLM, _DWM, "OverlayTestMode", 5)]
_MPO_WIN11 = [("HKLM", HKLM, _GFXDRV, "DisableOverlays", 1)]
_TIMER = [("HKLM", HKLM, _KERNEL, "GlobalTimerResolutionRequests", 1)]
_QOS = [("HKLM", HKLM, _PSCHED, "NonBestEffortLimit", 0)]


def _fse_read() -> dict:
    return verify_reg_entries(_FSE)


def _fse_apply() -> dict:
    return run_txn_apply("rt_game", "fse", _FSE, need_admin=True,
                         success_msg="已禁用全屏优化")


def _fse_restore() -> dict:
    return run_txn_restore("rt_game", "fse", aliases_of(_FSE),
                           success_msg="已恢复全屏优化设置")


def _network_read() -> dict:
    return verify_reg_entries(_NETWORK)


def _network_apply() -> dict:
    return run_txn_apply("rt_game", "network", _NETWORK, need_admin=True,
                         success_msg="已移除网络节流")


def _network_restore() -> dict:
    return run_txn_restore("rt_game", "network", aliases_of(_NETWORK),
                           success_msg="已恢复网络节流设置")


def _game_task_read() -> dict:
    return verify_reg_entries(_GAME_TASK)


def _game_task_apply() -> dict:
    return run_txn_apply("rt_game", "game_task", _GAME_TASK, need_admin=True,
                         success_msg="已优化多媒体游戏任务优先级")


def _game_task_restore() -> dict:
    return run_txn_restore("rt_game", "game_task", aliases_of(_GAME_TASK),
                           success_msg="已恢复多媒体游戏任务设置")


def _hags_read() -> dict:
    return verify_reg_entries(_HAGS, requires_reboot=True)


def _hags_apply() -> dict:
    return run_txn_apply("rt_game", "hags", _HAGS, need_admin=True,
                         success_msg="已启用硬件加速 GPU 调度，需重启生效")


def _hags_restore() -> dict:
    return run_txn_restore("rt_game", "hags", aliases_of(_HAGS),
                           success_msg="已恢复 HAGS 设置，需重启生效")


def _game_mode_read() -> dict:
    return verify_reg_entries(_GAME_MODE)


def _game_mode_apply() -> dict:
    return run_txn_apply("rt_game", "game_mode", _GAME_MODE,
                         success_msg="已启用游戏模式")


def _game_mode_restore() -> dict:
    return run_txn_restore("rt_game", "game_mode", aliases_of(_GAME_MODE),
                           success_msg="已恢复游戏模式设置")


def _gamebar_read() -> dict:
    return verify_reg_entries(_GAMEBAR_OFF)


def _gamebar_apply() -> dict:
    return run_txn_apply("rt_game", "gamebar", _GAMEBAR_OFF,
                         success_msg="已关闭 Xbox Game Bar 录制")


def _gamebar_restore() -> dict:
    return run_txn_restore("rt_game", "gamebar", aliases_of(_GAMEBAR_OFF),
                           success_msg="已恢复 Xbox Game Bar 设置")


def _mpo_read() -> dict:
    return verify_reg_entries(_MPO, requires_reboot=True)


def _mpo_apply() -> dict:
    return run_txn_apply("rt_game", "mpo", _MPO, need_admin=True,
                         success_msg="已禁用 MPO 多平面叠加，需注销/重启生效")


def _mpo_restore() -> dict:
    return run_txn_restore("rt_game", "mpo", aliases_of(_MPO),
                           success_msg="已恢复 MPO 设置，需注销/重启生效")


def _mpo_win11_read() -> dict:
    return verify_reg_entries(_MPO_WIN11, requires_reboot=True)


def _mpo_win11_apply() -> dict:
    return run_txn_apply("rt_game", "mpo_win11", _MPO_WIN11, need_admin=True,
                         success_msg="已禁用 Win11 驱动层硬件叠加 (DisableOverlays=1)，重启生效")


def _mpo_win11_restore() -> dict:
    return run_txn_restore("rt_game", "mpo_win11", aliases_of(_MPO_WIN11),
                           success_msg="已恢复 Win11 驱动层叠加设置")


def _timer_live_probe() -> tuple[bool | None, str]:
    try:
        from .timer_engine import read_current

        info = read_current() or {}
        cur = info.get("current_ms")
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            return (cur <= 0.6), f"NtQueryTimerResolution 实测：{cur:.3f} ms"
    except Exception as exc:  # noqa: BLE001
        _logger.debug("read timer resolution failed: %s", exc)
    return None, "未能读取实时计时器分辨率"


def _timer_read() -> dict:
    return verify_reg_entries(_TIMER, requires_reboot=True, runtime_probe=_timer_live_probe)


def _timer_apply() -> dict:
    return run_txn_apply("rt_game", "timer", _TIMER, need_admin=True,
                         success_msg="已提升系统定时器分辨率（约 0.5ms），需重启生效")


def _timer_restore() -> dict:
    return run_txn_restore("rt_game", "timer", aliases_of(_TIMER),
                           success_msg="已恢复定时器分辨率设置")


def _qos_read() -> dict:
    return verify_reg_entries(_QOS)


def _qos_apply() -> dict:
    return run_txn_apply("rt_game", "qos", _QOS, need_admin=True,
                         success_msg="已移除 QoS 20% 带宽保留，应用可获得全部带宽")


def _qos_restore() -> dict:
    return run_txn_restore("rt_game", "qos", aliases_of(_QOS),
                           success_msg="已恢复 QoS 带宽保留设置")
