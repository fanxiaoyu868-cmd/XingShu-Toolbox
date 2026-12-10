"""Win32 foreground/background scheduler tweak.

Controls ``Win32PrioritySeparation`` under
``HKLM\\SYSTEM\\CurrentControlSet\\Control\\PriorityControl``.
"""
from __future__ import annotations

import winreg

from ...core.framework.write_txn import WriteTxn
from ...core.registry import HKEY_LOCAL_MACHINE, read_value, write_value
from .engine import backup_value, restore_value, run_elevated_if_needed

_KEY = r"SYSTEM\CurrentControlSet\Control\PriorityControl"
_VALUE = "Win32PrioritySeparation"

#: F2 护栏记账键：(磁盘备份键, 别名)。单键事务里等价于别名，但用复合键与
#: `rt/_common` 保持一致，省得日后一处变成多键时又踩 ISS-043。
_GUARD = ("win32sched", "HKLM")

#: 推荐前台调度预设的键名。UI 与开机自动优化均应引用本常量，
#: 不要手写字符串字面量 —— 此前 main.py 曾因半角/全角括号不一致
#: （"前台程序优先(推荐)" vs "前台程序优先（推荐）"）导致预设静默未命中。
PRESET_FOREGROUND = "前台程序优先（推荐）"

PRESETS = {
    PRESET_FOREGROUND: (0x26, "短量子 + 前台 3x 时间，适合日常与游戏。"),
    "FPS 低延迟": (0x2A, "长量子 + 前台 3x 时间，侧重帧时间稳定性。"),
    "纯延迟优化": (0x24, "短量子 + 前后台均衡，适合追求最低输入延迟。"),
    "均衡": (0x1A, "前台适度倾斜，后台仍有合理时间片。"),
    "默认": (0x02, "Windows 默认调度行为。"),
}


def get_current_value() -> int | None:
    try:
        return int(read_value(HKEY_LOCAL_MACHINE, _KEY, _VALUE, 0x02))
    except Exception:
        return None


def get_current_preset() -> str:
    val = get_current_value()
    if val is None:
        return "未读取"
    for name, (v, _) in PRESETS.items():
        if v == val:
            return name
    return f"自定义 (0x{val:02X})"


def _apply_value_with_label(name: str, value: int) -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    txn = WriteTxn("win32sched", f"apply:{name}")
    # 备份键与别名与迁移前一致（win32sched / HKLM），用户已有备份仍可还原。
    # 备份失败不得抛出：抛出去 commit() 就不跑了（ISS-044 同族）。
    try:
        backup_value("win32sched", "HKLM", HKEY_LOCAL_MACHINE, _KEY, _VALUE, winreg.REG_DWORD)
        txn.backup(_GUARD, "HKLM")
    except Exception as exc:  # noqa: BLE001
        txn.reject(_VALUE, f"备份失败，已拒绝写入：{type(exc).__name__}: {exc}")
    else:
        txn.write(
            _VALUE,
            lambda: write_value(HKEY_LOCAL_MACHINE, _KEY, _VALUE, value, winreg.REG_DWORD),
            target=_GUARD,
            restore=lambda: restore_value("win32sched", "HKLM"),
            read_back=get_current_value,
            expect=value,
        )
    res = txn.commit(success_msg=f"已应用 {name} (0x{value:02X})")
    return {"ok": res.ok, "msg": res.msg}


def apply_preset(name: str) -> dict:
    if name not in PRESETS:
        return {"ok": False, "msg": f"未知预设：{name}"}
    return _apply_value_with_label(name, PRESETS[name][0])


def apply_value(value: int, name: str = "") -> dict:
    """应用自定义 Win32PrioritySeparation 数值（0-63），带备份与读回校验。"""
    from ...core.result import Result

    try:
        v = int(value)
    except (TypeError, ValueError):
        return Result.failure(f"无效数值：{value!r}").as_dict()
    if not (0 <= v <= 63):
        return Result.failure(f"数值超出有效范围（0-63）：{v}").as_dict()
    matched = next((k for k, (pv, _) in PRESETS.items() if pv == v), None)
    label = name or matched or "自定义"
    return _apply_value_with_label(label, v)


def restore() -> dict:
    txn = WriteTxn("win32sched", "restore")
    txn.backup(_GUARD, "HKLM")
    txn.write(_VALUE, lambda: restore_value("win32sched", "HKLM"), target=_GUARD)
    res = txn.commit(success_msg="已恢复 Win32PrioritySeparation")
    return {"ok": res.ok, "msg": res.msg}




# --- F6 操作契约样板（GPT 任务卡，经合并路线图三期第一步接入） ----------------
# 把"应用调度预设"表达为**可声明的操作**（id / 风险 / 提权与确认要求 / dry-run /
# 备份与读回策略），执行走 core.framework.operation 的固定管线。与 :func:`apply_preset`
# 逐点同构：先落 tweaks_backup.json（用户已有备份仍可还原），再写、读回校验、
# 失败回滚。**只登记，不接任何执行入口**——UI / CLI / 调度都不消费它；
# 管线四结果由 tests/test_operation_runner.py 钉住。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _disk_backup_and_mark() -> str:
    """落磁盘备份并返回事务护栏标记（与 apply_preset 的备份语义一致）。"""
    backup_value("win32sched", "HKLM", HKEY_LOCAL_MACHINE, _KEY, _VALUE, winreg.REG_DWORD)
    return "HKLM"


def _build_apply_operation(name: str) -> OperationDescriptor:
    value = PRESETS[name][0]
    return OperationDescriptor(
        id=f"win32sched.apply:{name}",
        module="modules.tweaks.win32sched",
        title=f"应用 前台窗口调度预设：{name}",
        risk=RISK_MEDIUM,           # HKLM 写 + 用户可感知的调度行为变化
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="win32sched",
        success_msg=f"已应用 {name} (0x{value:02X})",
        steps=(OpStep(
            name=_VALUE,
            before=_disk_backup_and_mark,
            read_before=lambda: "HKLM",
            do_write=lambda v=value: write_value(
                HKEY_LOCAL_MACHINE, _KEY, _VALUE, v, winreg.REG_DWORD),
            restore=lambda: restore_value("win32sched", "HKLM"),
            target=_GUARD,
            read_back=get_current_value,
            expect=value,
        ),),
    )


register_operation(_build_apply_operation(PRESET_FOREGROUND))


def _build_restore_operation() -> OperationDescriptor:
    """:func:`restore` 的 F6 声明：按既有磁盘备份还原 Win32PrioritySeparation。

    现有 restore() 的 txn.write 没有读回比对（只有备份 + 写回），故本步骤如实不声明
    read_back/expect——不为凑成对而造假校验。函数体仍直连 WriteTxn，一行未动。
    """
    return OperationDescriptor(
        id="win32sched.restore",
        module="modules.tweaks.win32sched",
        title="恢复 Win32PrioritySeparation",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="win32sched",
        success_msg="已恢复 Win32PrioritySeparation",
        steps=(OpStep(
            name=_VALUE,
            do_write=lambda: restore_value("win32sched", "HKLM"),
            target=_GUARD,
            read_before=lambda: "HKLM",
        ),),
    )


register_operation(_build_restore_operation())
