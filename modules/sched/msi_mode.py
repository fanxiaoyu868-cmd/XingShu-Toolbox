# -*- coding: utf-8 -*-
"""PCI 设备 MSI（Message Signaled Interrupts）中断模式管理。

对标本地 `MSI_util_v3.exe` / GitHub 开源 MSI Mode 方案：直接通过 `winreg`
只读枚举 `HKLM\\SYSTEM\\CurrentControlSet\\Enum\\PCI\\...` 下的关键性能设备
（显卡 / 网卡 / USB 控制器 / 磁盘控制器 / 音频），读写
`Device Parameters\\Interrupt Management\\MessageSignaledInterruptProperties\\MSISupported`
与 `Affinity Policy\\DevicePriority`。

设计约束
--------
* 所有写入强绑定 ``is_admin()`` + 调用方 ``confirm(danger=True)`` + ``WriteTxn``
  （写前用 ``backup_value`` 保存原值或“原本不存在”删除语义 + 读回校验 + 审计）；
* 不使用外部可执行文件或内核驱动，纯注册表机制且逐设备可独立还原；
* 仅列举具备 `Interrupt Management` 子键的主流性能设备，不触碰主板桥片等无关节点。
"""
from __future__ import annotations

import re
import winreg

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.framework.write_txn import WriteTxn
from ...core.log import get_logger
from ...core.registry import (
    HKEY_LOCAL_MACHINE,
    _enable_privileges,
    enumerate_subkeys,
    read_value,
    write_value,
)
from ...core.result import Result
from ...core.tweaks_kit import backup_value, restore_value

logger = get_logger()

HKLM = HKEY_LOCAL_MACHINE
_PCI_ROOT = r"SYSTEM\CurrentControlSet\Enum\PCI"

#: 重点面向性能/延迟优化的 PCI 设备类别
TARGET_CLASSES: frozenset[str] = frozenset({
    "Display",
    "Net",
    "USB",
    "SCSIAdapter",
    "HDC",
    "MEDIA",
})

CLASS_LABELS: dict[str, str] = {
    "Display": "显卡",
    "Net": "网卡",
    "USB": "USB 控制器",
    "SCSIAdapter": "NVMe / 存储控制器",
    "HDC": "SATA / AHCI 控制器",
    "MEDIA": "音频控制器",
}

PRIORITY_LABELS: dict[int | None, str] = {
    None: "默认",
    0: "未指定 (0)",
    1: "低 (1)",
    2: "普通 (2)",
    3: "高 (3)",
}

_PNP_RE = re.compile(r"^PCI\\[A-Za-z0-9_&\-.]+\\[A-Za-z0-9_&\-.]+$")

_VIRTUAL_OR_BRIDGE_HINTS: tuple[str, ...] = (
    "virtual",
    "hyper-v",
    "wan miniport",
    "loopback",
    "pci-to-pci",
    "pci standard",
    "root complex",
    "root port",
    "microsoft basic display",
    "基本显示适配器",
)


def is_virtual_or_bridge(name: str) -> bool:
    """过滤虚拟设备与未知主板桥片，避免在 MSI 列表误导用户修改。"""
    low = (name or "").lower()
    return any(h in low for h in _VIRTUAL_OR_BRIDGE_HINTS)


def recommend_msi(device_class: str, msi_supported: int | None) -> str:
    """按 PCI 设备类别给出 MSI 中断与优先级推荐提示。"""
    if device_class == "Display":
        return "建议开启 · 可设高" if msi_supported != 1 else "已开启（GPU）"
    if device_class in ("Net", "SCSIAdapter"):
        return "建议开启 MSI" if msi_supported != 1 else "已开启（核心）"
    return "保持默认 / 可选开启" if msi_supported != 1 else "已开启"


def clean_device_desc(raw: str | None) -> str:
    """去掉 ``@inf,...;Device Name`` 形式的资源前缀，提取可读设备名。"""
    text = str(raw or "").strip()
    if ";" in text and text.startswith("@"):
        return text.split(";", 1)[1].strip() or text
    return text


def validate_pnp_id(pnp_id: str) -> str:
    """校验并规范化 PCI PnP 设备 ID（防止路径穿越或非法键路径）。"""
    cleaned = (pnp_id or "").strip().strip("\\")
    if ".." in cleaned or not _PNP_RE.match(cleaned):
        raise ValueError(f"非法 PCI 设备标识：{pnp_id!r}")
    return cleaned


def _interrupt_paths(pnp_id: str) -> tuple[str, str, str]:
    clean_id = validate_pnp_id(pnp_id)
    base = rf"SYSTEM\CurrentControlSet\Enum\{clean_id}\Device Parameters\Interrupt Management"
    return (
        base,
        rf"{base}\MessageSignaledInterruptProperties",
        rf"{base}\Affinity Policy",
    )


def _aliases_for(pnp_id: str) -> tuple[str, str]:
    key = validate_pnp_id(pnp_id).replace("\\", "_")
    return f"{key}:MSISupported", f"{key}:DevicePriority"


def _int_or_none(val: object) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    try:
        return int(val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def list_pci_msi_devices() -> list[dict]:
    """只读扫描本机关键 PCI 设备的 MSI 中断与优先级现状。"""
    st_devs, devs = enumerate_subkeys(HKLM, _PCI_ROOT)
    if st_devs != "ok":
        logger.warning("读取 PCI 设备枚举失败：status=%s", st_devs)
        return []

    class_order = {c: i for i, c in enumerate(("Display", "Net", "USB", "SCSIAdapter", "HDC", "MEDIA"))}
    rows: list[dict] = []
    for dev_key in devs:
        st_inst, insts = enumerate_subkeys(HKLM, rf"{_PCI_ROOT}\{dev_key}")
        if st_inst != "ok":
            continue
        for inst_key in insts:
            pnp_id = rf"PCI\{dev_key}\{inst_key}"
            dev_subkey = rf"SYSTEM\CurrentControlSet\Enum\{pnp_id}"
            cls = str(read_value(HKLM, dev_subkey, "Class", "") or "").strip()
            if cls not in TARGET_CLASSES:
                continue
            mgmt_sub, msi_sub, aff_sub = _interrupt_paths(pnp_id)
            st_mgmt, _ = enumerate_subkeys(HKLM, mgmt_sub)
            if st_mgmt == "missing":
                continue

            friendly = clean_device_desc(read_value(HKLM, dev_subkey, "FriendlyName", ""))
            desc = clean_device_desc(read_value(HKLM, dev_subkey, "DeviceDesc", ""))
            name = friendly or desc or dev_key
            if is_virtual_or_bridge(name):
                continue
            msi_val = _int_or_none(read_value(HKLM, msi_sub, "MSISupported", None))
            limit_val = _int_or_none(read_value(HKLM, msi_sub, "MessageNumberLimit", None))
            prio_val = _int_or_none(read_value(HKLM, aff_sub, "DevicePriority", None))

            rows.append({
                "pnp_id": pnp_id,
                "name": name,
                "device_class": cls,
                "class_label": CLASS_LABELS.get(cls, cls),
                "msi_supported": msi_val,
                "message_limit": limit_val,
                "priority": prio_val,
                "priority_label": PRIORITY_LABELS.get(prio_val, f"自定义 ({prio_val})"),
                "recommend": recommend_msi(cls, msi_val),
            })

    rows.sort(key=lambda r: (class_order.get(r["device_class"], 99), r["name"].lower()))
    return rows


def apply_msi_mode(pnp_id: str, *, enable: bool = True, priority: int | None = None) -> dict:
    """写入指定 PCI 设备的 MSI 模式及可选中断优先级（带快照与回滚）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    try:
        clean_id = validate_pnp_id(pnp_id)
    except ValueError as exc:
        return Result(ok=False, msg=str(exc)).as_dict()
    if priority is not None and priority not in (0, 1, 2, 3):
        return Result(ok=False, msg=f"非法中断优先级：{priority}").as_dict()

    _enable_privileges(("SeBackupPrivilege", "SeRestorePrivilege"))
    _, msi_sub, aff_sub = _interrupt_paths(clean_id)
    alias_msi, alias_prio = _aliases_for(clean_id)
    target_msi = 1 if enable else 0

    txn = WriteTxn("sched", f"msi:{'on' if enable else 'off'}:{clean_id}")
    try:
        backup_value("sched_msi_mode", alias_msi, HKLM, msi_sub, "MSISupported", winreg.REG_DWORD)
        txn.backup(alias_msi, "sched_msi_mode")
    except Exception as exc:  # noqa: BLE001
        logger.warning("MSI 备份失败 %s: %s", clean_id, exc)
        txn.reject("MSISupported", f"备份失败，已拒绝写入：{type(exc).__name__}: {exc}")
        return txn.commit().as_dict()

    txn.write(
        "MSISupported",
        lambda: write_value(HKLM, msi_sub, "MSISupported", target_msi, winreg.REG_DWORD),
        target=alias_msi,
        restore=lambda: restore_value("sched_msi_mode", alias_msi),
        read_back=lambda: _int_or_none(read_value(HKLM, msi_sub, "MSISupported", None)),
        expect=target_msi,
    )

    if priority is not None:
        try:
            backup_value("sched_msi_mode", alias_prio, HKLM, aff_sub, "DevicePriority", winreg.REG_DWORD)
            txn.backup(alias_prio, "sched_msi_mode")
        except Exception as exc:  # noqa: BLE001
            logger.warning("MSI 优先级备份失败 %s: %s", clean_id, exc)
            txn.reject("DevicePriority", f"备份优先级失败：{type(exc).__name__}: {exc}")
        else:
            txn.write(
                "DevicePriority",
                lambda p=priority: write_value(HKLM, aff_sub, "DevicePriority", p, winreg.REG_DWORD),
                target=alias_prio,
                restore=lambda: restore_value("sched_msi_mode", alias_prio),
                read_back=lambda: _int_or_none(read_value(HKLM, aff_sub, "DevicePriority", None)),
                expect=priority,
            )

    res = txn.commit(
        success_msg=f"已{'启用' if enable else '禁用'} {clean_id} 的 MSI 模式（重启系统后生效）"
    )
    return res.as_dict()


def restore_msi_mode(pnp_id: str) -> dict:
    """按改前快照还原指定 PCI 设备的 MSI 模式与中断优先级。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    try:
        clean_id = validate_pnp_id(pnp_id)
    except ValueError as exc:
        return Result(ok=False, msg=str(exc)).as_dict()

    _enable_privileges(("SeBackupPrivilege", "SeRestorePrivilege"))
    alias_msi, alias_prio = _aliases_for(clean_id)
    txn = WriteTxn("sched", f"msi:restore:{clean_id}")
    for alias in (alias_msi, alias_prio):
        txn.backup(alias, "sched_msi_mode")
        txn.write(alias, lambda a=alias: restore_value("sched_msi_mode", a), target=alias)
    res = txn.commit(success_msg=f"已还原 {clean_id} 的 MSI 中断设置（重启系统后生效）")
    return res.as_dict()


def restore_msi_backups(msi_bak: dict | None) -> dict:
    """按已落盘的 ``sched_msi_mode`` 备份字典批量还原 PCI 设备 MSI 设置。"""
    if not isinstance(msi_bak, dict) or not msi_bak:
        return Result(ok=True, noop=True, msg="MSI 中断无需恢复（无本工具备份）").as_dict()
    _enable_privileges(("SeBackupPrivilege", "SeRestorePrivilege"))
    failed: list[str] = []
    restored = 0
    for alias in list(msi_bak.keys()):
        if restore_value("sched_msi_mode", alias):
            restored += 1
        else:
            failed.append(alias)
    if failed:
        return Result(
            ok=False,
            msg=f"MSI 中断恢复 {restored} 项，失败 {len(failed)} 项（{', '.join(failed[:3])}）",
        ).as_dict()
    return Result(ok=True, msg=f"已还原 {restored} 项 MSI 中断备份（重启后生效）").as_dict()


# --- F6 声明化（模板声明，注册到操作注册表，真实写入仍由 apply/restore 执行） ---
from ...core.framework.descriptor import RISK_HIGH, RISK_SAFE
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_msi_apply_decl() -> OperationDescriptor:
    sample_id = r"PCI\SAMPLE\0"
    _, msi_sub, _ = _interrupt_paths(sample_id)
    alias_msi, _ = _aliases_for(sample_id)
    return OperationDescriptor(
        id="sched.msi_apply.decl",
        module="modules.sched.msi_mode",
        title="PCI 设备 MSI 中断启用（模板声明）",
        risk=RISK_HIGH,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=(OpStep(
            name="MSISupported",
            do_write=lambda: write_value(HKLM, msi_sub, "MSISupported", 1, winreg.REG_DWORD),
            restore=lambda: restore_value("sched_msi_mode", alias_msi),
            target=alias_msi,
            read_back=lambda: _int_or_none(read_value(HKLM, msi_sub, "MSISupported", None)),
            expect=1,
            read_before=lambda: _int_or_none(read_value(HKLM, msi_sub, "MSISupported", None)),
            before=lambda: backup_value("sched_msi_mode", alias_msi, HKLM, msi_sub, "MSISupported", winreg.REG_DWORD),
        ),),
    )


def _build_msi_restore_decl() -> OperationDescriptor:
    sample_id = r"PCI\SAMPLE\0"
    alias_msi, alias_prio = _aliases_for(sample_id)
    return OperationDescriptor(
        id="sched.msi_restore.decl",
        module="modules.sched.msi_mode",
        title="PCI 设备 MSI 中断还原（模板声明）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=tuple(
            OpStep(
                name=a,
                do_write=lambda al=a: restore_value("sched_msi_mode", al),
                target=a,
            )
            for a in (alias_msi, alias_prio)
        ),
    )


register_operation(_build_msi_apply_decl())
register_operation(_build_msi_restore_decl())
