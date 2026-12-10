"""Privacy oriented registry tweaks (telemetry, web search).

**v1.2.51+ 迁移到 F2 事务层**（ISS-041 存量）：4 个写入站点
（`_web_search_apply` / `_web_search_restore` / `_telemetry_apply` /
`_telemetry_restore`）改走 `._common.run_txn_apply` / `run_txn_restore`，与
`_game.py` 同模板：备份 → 写 → 读回比对 → 失败逆序回滚 + 保留备份 → 落一条审计。
原实现逐项手写 `ok &= write_value(...)` 且硬编码「已关闭/已恢复」，多项写入中途失败
时不回滚已写项，界面却报「操作失败」。别名与 tweak id **一字未改**（websearch 用的
`websearch1`/`websearch2` 两个历史备份键原样保留——合并成一个会让用户已有备份失效，
故 helper 走 `backup_keys` 逐项指定），用户磁盘上已有的备份仍可还原。

`sc stop/start DiagTrack` 这条副作用保留：原先在写入之后**无条件**执行，现在改为
**仅在该次事务全成功时**执行——写失败（且已回滚）还把服务停掉，等于制造一个用户
看不见的半应用状态；原文案里的后果信息由 `success_msg` 保住。
"""
from __future__ import annotations

from ....core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE
from ....core.verify_probe import verify_reg_entries
from ._common import _query_sc_state, _sc, aliases_of, run_txn_apply, run_txn_restore

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

_SEARCH = r"Software\Microsoft\Windows\CurrentVersion\Search"
_DATACOLLECT = r"SOFTWARE\Policies\Microsoft\Windows\DataCollection"
_DIAGTRACK = r"SYSTEM\CurrentControlSet\Services\DiagTrack"

#: websearch 一次 apply 用**两个**历史备份键（别名同为 HKCU），见模块 docstring。
_WEB_SEARCH: list[tuple] = [
    ("HKCU", HKCU, _SEARCH, "BingSearchEnabled", 0),
    ("HKCU", HKCU, _SEARCH, "CortanaConsent", 0),
]
_WEB_SEARCH_KEYS = ["websearch1", "websearch2"]

_TELEMETRY: list[tuple] = [
    ("HKLM1", HKLM, _DATACOLLECT, "AllowTelemetry", 0),
    ("HKLM2", HKLM, _DIAGTRACK, "Start", 4),
]


def _web_search_read() -> dict:
    return verify_reg_entries(_WEB_SEARCH)


def _web_search_apply() -> dict:
    return run_txn_apply("rt_privacy", "websearch1", _WEB_SEARCH,
                         backup_keys=_WEB_SEARCH_KEYS,
                         success_msg="已关闭开始菜单与任务栏的联网网页搜索（本地搜索仍可用）")


def _web_search_restore() -> dict:
    return run_txn_restore("rt_privacy", "websearch1", aliases_of(_WEB_SEARCH),
                           backup_keys=_WEB_SEARCH_KEYS,
                           success_msg="已恢复开始菜单网页搜索设置")


def _telemetry_read() -> dict:
    def _probe():
        st = _query_sc_state("DiagTrack")
        if st == "UNKNOWN":
            return None, "DiagTrack 实时状态未知"
        return (st == "STOPPED"), f"DiagTrack 实时服务状态：{st}"

    return verify_reg_entries(_TELEMETRY, runtime_probe=_probe)


def _telemetry_apply() -> dict:
    out = run_txn_apply("rt_privacy", "telemetry", _TELEMETRY, need_admin=True,
                        success_msg="已关闭 Windows 遥测与诊断跟踪")
    if out["ok"]:
        _sc("stop", "DiagTrack")
    return out


def _telemetry_restore() -> dict:
    out = run_txn_restore("rt_privacy", "telemetry", aliases_of(_TELEMETRY),
                          success_msg="已恢复遥测与诊断跟踪")
    if out["ok"]:
        _sc("start", "DiagTrack")
    return out
