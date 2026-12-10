"""Shared helpers for the registry-tweak package (flags, services, reads).

**v1.2.51+ 迁移到 F2 事务层**（ISS-041 存量）：本文件 2 个写入站点
（`_svc_apply` / `_svc_restore`）改走同文件的 `run_txn_apply` / `run_txn_restore`。
`_svc_apply` 的 `sc stop` 副作用**保留**，但由「写入后无条件执行」收窄为「仅在该次
事务全成功时执行」——理由见函数 docstring。备份键 `svc_<服务名>` 与别名 `HKLM`
一字未改，用户磁盘上已有的备份仍可还原。`_save_flag` / `_load_flag` / `_svc_read`
等只读或非注册表路径不在本次范围。
"""
from __future__ import annotations

import subprocess
import winreg

from ....core.log import get_logger
from ....core.registry import HKEY_LOCAL_MACHINE, read_value, write_value
from ....core.subproc import CMD_ENCODING, CMD_ERRORS
from ....core.verify_probe import verify_reg_entries
from ..engine import (
    backup_value,
    restore_value,
    run_elevated_if_needed,
)

_logger = get_logger()


def run_txn_apply(category: str, tweak_id: str, entries: list[tuple], *,
                  need_admin: bool = False, success_msg: str | None = None,
                  backup_keys: list[str] | None = None) -> dict:
    """F2 事务写入的 rt 通用形态：`entries` 为 (别名, hive, 子键, 值名, 目标值)。

    值类型按目标值推导（str→REG_SZ，其余→REG_DWORD），与 rt 各文件原先逐处手写
    `winreg.REG_SZ` / `REG_DWORD` 的结果一致。别名必须保持与历史一致——用户磁盘上
    已有的备份按 (tweak_id, 别名) 索引，改名等于让恢复路径失效。

    `backup_keys`：可选的**逐项**备份键覆盖（默认每项都用 `tweak_id`）。**只**用于
    一次 apply 里出现**两个不同的历史备份键**的站点（`rt/_privacy` 的 websearch 就是
    `backup["websearch1"]["HKCU"]` + `backup["websearch2"]["HKCU"]`——把两个键合并成
    一个会让用户磁盘上已有的备份失效）。其余场景不要用它，保持单一 `tweak_id`。
    """
    if need_admin:
        err = run_elevated_if_needed()
        if err:
            return err
    from ....core.framework.write_txn import WriteTxn

    keys = list(backup_keys) if backup_keys is not None else [tweak_id] * len(entries)
    if len(keys) != len(entries):
        raise ValueError("backup_keys 必须与 entries 等长")
    txn = WriteTxn(category, f"apply:{tweak_id}")
    for key, (alias, hive, subkey, name, want) in zip(keys, entries):
        vt = _vtype(want)
        guard = _guard(key, alias)
        # 备份失败不得让异常逃出循环（否则 commit 不会跑、已写项不回滚）。
        try:
            backup_value(key, alias, hive, subkey, name, vt)
            txn.backup(guard, key)
        except Exception as exc:  # noqa: BLE001
            txn.reject(name, f"备份失败，已拒绝写入：{type(exc).__name__}: {exc}")
            continue
        txn.write(
            name,
            lambda h=hive, s=subkey, n=name, v=want, t=vt: write_value(h, s, n, v, t),
            target=guard,
            restore=lambda k=key, a=alias: restore_value(k, a),
            read_back=lambda h=hive, s=subkey, n=name: read_value(h, s, n, None),
            expect=want,
        )
    res = txn.commit(success_msg=success_msg)
    return {"ok": res.ok, "msg": res.msg}


def run_txn_restore(category: str, tweak_id: str, aliases: list[str], *,
                    success_msg: str | None = None,
                    backup_keys: list[str] | None = None) -> dict:
    """按备份逐项还原。任一项失败即如实上报；已还原项**不会**被二次回滚
    （还原的回滚需要另存"修改后值"，当前设计只保留修改前备份），
    无法自动收口的项计入 `rollback_failed`，备份仍在、可重试。

    `backup_keys` 同 `run_txn_apply`：逐项备份键覆盖，默认全用 `tweak_id`。
    """
    from ....core.framework.write_txn import WriteTxn

    keys = list(backup_keys) if backup_keys is not None else [tweak_id] * len(aliases)
    if len(keys) != len(aliases):
        raise ValueError("backup_keys 必须与 aliases 等长")
    txn = WriteTxn(category, f"restore:{tweak_id}")
    for key, alias in zip(keys, aliases):
        guard = _guard(key, alias)
        txn.backup(guard, key)
        txn.write(alias,
                  lambda k=key, a=alias: restore_value(k, a),
                  target=guard)
    res = txn.commit(success_msg=success_msg)
    return {"ok": res.ok, "msg": res.msg}


def _vtype(value) -> int:
    return winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD


def _guard(key: str, alias: str) -> tuple[str, str]:
    """F2 护栏记账键 = (备份键, 别名)。

    ISS-043：`WriteTxn` 只认 `target` 这一个不透明标识。若传裸 `alias`，一次 txn 里
    出现「同别名、不同备份键」的两项时（`rt/_privacy` 的 websearch 正是
    `websearch1/HKCU` + `websearch2/HKCU`），第二项的"有没有备份"会被第一项的记录
    顶过——护栏漏判。用二元组即可结构性堵住，不必给 WriteTxn 加参数。
    """
    return (key, alias)


def aliases_of(entries: list[tuple]) -> list[str]:
    return [e[0] for e in entries]


def _save_flag(tweak_id: str, key: str, value) -> None:
    """把非注册表状态（如休眠开关）写入 tweaks 备份，随一键恢复统一管理。"""
    from ..engine import _load_backup, _save_backup

    backup = _load_backup()
    backup.setdefault(tweak_id, {})[key] = value
    _save_backup(backup)


def _load_flag(tweak_id: str, key: str, default=None):
    from ..engine import _load_backup

    return _load_backup().get(tweak_id, {}).get(key, default)


def _clear_flag(tweak_id: str, key: str) -> None:
    from ..engine import _load_backup, _save_backup

    backup = _load_backup()
    tb = backup.get(tweak_id)
    if tb and key in tb:
        tb.pop(key)
        _save_backup(backup)


def _read_hibernate_enabled() -> bool:
    """当前休眠是否可用（True=启用）。解析失败时保守假定启用。"""
    try:
        r = subprocess.run(["powercfg", "/a"], capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=15)
        out = (r.stdout or "") + (r.stderr or "")
        return "休眠" in out and "尚未" not in out
    except Exception:
        return True


def _read_memory_compression_enabled() -> bool:
    """当前内存压缩是否启用。解析失败时保守假定启用。"""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-MMAgent | Select-Object MemoryCompression | Format-Table -HideTableHeaders"],
                           capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=30)
        return "True" in (r.stdout or "")
    except Exception:
        return True


def _query_sc_state(service: str) -> str:
    """只读查询 Windows 服务当前运行态：``RUNNING`` / ``STOPPED`` / ``UNKNOWN``。"""
    try:
        r = subprocess.run(
            ["sc", "query", service],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=8,
        )
        txt = (r.stdout or "").upper()
        if "RUNNING" in txt:
            return "RUNNING"
        if "STOPPED" in txt:
            return "STOPPED"
    except OSError as exc:
        _logger.debug("sc query %s failed: %s", service, exc)
    return "UNKNOWN"


def _svc_read(service: str) -> dict:
    def _probe():
        st = _query_sc_state(service)
        if st == "UNKNOWN":
            return None, f"{service} 服务实时状态未知"
        return (st == "STOPPED"), f"{service} 实时服务状态：{st}"

    res = verify_reg_entries(_svc_entries(service), runtime_probe=_probe)
    # 兼容历史文案关键词（默认/运行中 vs 已禁用）
    if res["verify"]["status"] == "default":
        res["state"] = "系统默认 / 运行中"
    elif res["verify"]["status"] in ("verified_live", "partial"):
        res["state"] = "已禁用" if res["verify"]["status"] == "verified_live" else "已禁用（待停止）"
    return res


def _svc_apply(service: str) -> dict:
    """禁用服务：写 `Start=4` + `sc stop`（**副作用保留**）。

    原实现把 `sc stop` 放在写入之后**无条件**执行：写失败（`Start` 没改成 4）时服务
    照样被停掉，用户看到「操作失败」却已经没了服务——一个看不见的半应用状态。现改为
    **仅在该次事务全成功时**执行；失败时事务层已把 `Start` 回滚，服务保持原样。
    """
    out = run_txn_apply("rt_common", "svc_" + service, _svc_entries(service),
                        need_admin=True,
                        success_msg=f"已禁用 {service} 服务，重启后完整生效")
    if out["ok"]:
        _sc("stop", service)
    return out


def _svc_restore(service: str) -> dict:
    # 提权闸必须在还原之前：原实现这里就有一道 `run_elevated_if_needed()`，
    # 而非管理员调用应当得到明确的「需要管理员」而不是一路写到 OSError 才失败
    # （`run_txn_restore` 本身不带 need_admin，故此处显式保留）。
    err = run_elevated_if_needed()
    if err:
        return err
    out = run_txn_restore("rt_common", "svc_" + service, ["HKLM"],
                          success_msg=f"已恢复 {service} 服务为原始启动方式")
    if out["ok"]:
        _sc("start", service)
    return out


def _svc_entries(service: str) -> list[tuple]:
    """(别名, hive, 子键, 值名, 目标值)。别名 `HKLM` 与备份键 `svc_<服务名>` 沿用历史。"""
    return [("HKLM", HKEY_LOCAL_MACHINE,
             rf"SYSTEM\CurrentControlSet\Services\{service}", "Start", 4)]


def _sc(action: str, service: str) -> None:
    """服务启停副作用；与迁移前一致：失败只忽略，不影响注册表写入的判定。"""
    try:
        subprocess.run(["sc", action, service], capture_output=True, text=True,
                       encoding=CMD_ENCODING, errors=CMD_ERRORS,
                       check=False, timeout=15)
    except OSError as exc:
        _logger.debug("sc %s %s failed: %s", action, service, exc)


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# 本文件两个 WriteTxn 构造点都是**共享 helper**：被 rt/_game、_privacy、_system、
# _defs 等多个 tweak 模块以不同 (category, tweak_id, entries) 调用，不是独立操作。
# 因此声明粒度取「模板声明」：固定一份与服务族同形状的实例，逐点契约（写/还原/
# 读回/前置备份）与 run_txn_apply / run_txn_restore 的 txn.write 完全一致；各调用方
# 的真实步骤仍在调用期按各自参数展开。现有函数体一行未动。
from ....core.framework.descriptor import RISK_MEDIUM, RISK_SAFE
from ....core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)

#: 声明模板用的服务名，仅为固定住实例形状；不是要真的去启停这个服务。
_DECL_SVC = "JinToolboxDeclTemplate"


def _build_rt_apply_operation() -> OperationDescriptor:
    alias, hive, subkey, name, want = _svc_entries(_DECL_SVC)[0]
    key = "svc_" + _DECL_SVC
    guard = _guard(key, alias)
    vt = _vtype(want)
    return OperationDescriptor(
        id="rt_common.apply.decl",
        module="modules.tweaks.rt._common",
        title="rt 通用注册表写入（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="rt_common",
        steps=(OpStep(
            name=name,
            do_write=lambda: write_value(hive, subkey, name, want, vt),
            restore=lambda: restore_value(key, alias),
            target=guard,
            read_back=lambda: read_value(hive, subkey, name, None),
            expect=want,
            read_before=lambda: read_value(hive, subkey, name, None),
            before=lambda: backup_value(key, alias, hive, subkey, name, vt),
        ),),
    )


def _build_rt_restore_operation() -> OperationDescriptor:
    alias = "HKLM"
    key = "svc_" + _DECL_SVC
    return OperationDescriptor(
        id="rt_common.restore.decl",
        module="modules.tweaks.rt._common",
        title="rt 通用注册表写入（restore 模板声明）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="rt_common",
        steps=(OpStep(
            name=alias,
            do_write=lambda: restore_value(key, alias),
            target=_guard(key, alias),
        ),),
    )


register_operation(_build_rt_apply_operation())
register_operation(_build_rt_restore_operation())
