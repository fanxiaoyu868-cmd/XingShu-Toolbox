"""Windows 隐藏电源设置解锁（写 ``PowerSettings`` 的 ``Attributes`` 位）。

机制
----
Windows 把高级电源项藏起来的方式，是在每个设置键上写一个 ``Attributes`` DWORD::

    HKLM\\SYSTEM\\CurrentControlSet\\Control\\Power\\PowerSettings\\<SubGroup>\\<Setting>
        Attributes : REG_DWORD

    bit0 (0x1) = ATTRIB_HIDE     置位即隐藏
    2          = 显式可见

本机实测分布（171 个设置）：``2`` → 123 项，``1`` → 20 项，无该值 → 25 项，``0`` → 3 项。

因此提供两种口径：

* **清隐藏位**（默认）：只动 ``Attributes & 1`` 的项，把 bit0 清掉。改动面最小，
  与 ``powercfg -attributes <sub> <set> -ATTRIB_HIDE`` 的效果一致。
* **强制可见**：把所有 ``!= 2`` 的项（含无该值的 25 项）都写成 ``2``，覆盖最全。
  改动面更大，但同样逐项备份、可完整还原。

可逆性
------
写入前把每个设置的**原始值**（含"原本没有该值"这一事实）落盘到
``%LOCALAPPDATA%\\烬工具箱\\power_unlock_backup.json``；还原时：
原本有值 → 写回原值；原本没有值 → **删除该值**（而不是写 0，那会改变语义）。
写入走 F2 :class:`WriteTxn`（备份 → 写 → 回读校验 → 失败逆序回滚 → 审计）。

本模块的 :func:`scan` 是纯只读的，不需要管理员；:func:`unlock` / :func:`restore`
需要管理员（HKLM）。
"""
from __future__ import annotations

import contextlib
from ...core import paths
from ...core.log import get_logger

_logger = get_logger()
import os
import winreg
from dataclasses import dataclass

from ...core.jsonstore import load_json, save_json_safe

#: PowerSettings 根路径
POWER_SETTINGS_ROOT = r"SYSTEM\CurrentControlSet\Control\Power\PowerSettings"
#: 隐藏位
ATTRIB_HIDE = 0x1
#: 显式可见
ATTRIB_VISIBLE = 2

_BACKUP_DIR = paths.app_data_dir()
_BACKUP_PATH = os.path.join(_BACKUP_DIR, "power_unlock_backup.json")


@dataclass
class PowerSettingNode:
    subgroup_guid: str
    setting_guid: str
    subgroup_alias: str
    setting_name: str
    attributes: int | None

    @property
    def hidden(self) -> bool:
        """是否被显式隐藏（``Attributes`` 的 bit0 置位）。

        无 ``Attributes`` 值**不算**隐藏——它属于"未暴露"而不是"被藏"，由
        「强制可见」模式覆盖。把两者混为一谈会让默认口径的改动面失控。
        """
        return self.attributes is not None and bool(self.attributes & ATTRIB_HIDE)

    @property
    def visible(self) -> bool:
        return self.attributes == ATTRIB_VISIBLE

    @property
    def key_path(self) -> str:
        return f"{POWER_SETTINGS_ROOT}\\{self.subgroup_guid}\\{self.setting_guid}"

    def target(self, force_visible: bool) -> int | None:
        """算出该节点应写入的目标值；``None`` 表示无需改动。"""
        if force_visible:
            return None if self.attributes == ATTRIB_VISIBLE else ATTRIB_VISIBLE
        if self.hidden:
            return self.attributes & ~ATTRIB_HIDE
        return None


def _read_alias(key) -> str:
    for name in ("FriendlyName", "Description"):
        try:
            value, _ = winreg.QueryValueEx(key, name)
            text = str(value)
            if text:
                return text
        except OSError:
            continue
    return ""


def resolve_name(text: str) -> str:
    """把 ``@%SystemRoot%\\system32\\powrprof.dll,-301`` 这类间接字符串解析成可读文本。

    Windows 电源设置的名字几乎全是资源串，直接显示会是 ``@dll,-id``。
    解析失败就原样返回（**不编造**名称）。
    """
    if not text or not text.startswith("@"):
        return text
    try:
        import ctypes
        from ctypes import wintypes

        shlwapi = ctypes.WinDLL("shlwapi", use_last_error=True)
        shlwapi.SHLoadIndirectString.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR,
                                                 wintypes.UINT, ctypes.c_void_p]
        shlwapi.SHLoadIndirectString.restype = ctypes.c_long
        buf = ctypes.create_unicode_buffer(1024)
        if shlwapi.SHLoadIndirectString(text, buf, len(buf), None) == 0 and buf.value:
            return buf.value
    except Exception as exc:  # noqa: BLE001 - 解析失败不该影响只读扫描
        _logger.debug("resolve indirect string failed: %s", exc)
    return text


def _read_attributes(key) -> int | None:
    try:
        value, _ = winreg.QueryValueEx(key, "Attributes")
        return int(value)
    except OSError:
        return None


def iter_power_settings() -> list[PowerSettingNode]:
    """枚举 PowerSettings 下的全部叶子设置（**纯只读**）。"""
    nodes: list[PowerSettingNode] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POWER_SETTINGS_ROOT)
    except OSError:
        return nodes
    with root:
        gi = 0
        while True:
            try:
                subgroup_guid = winreg.EnumKey(root, gi)
                gi += 1
            except OSError:
                break
            try:
                subgroup_key = winreg.OpenKey(root, subgroup_guid)
            except OSError:
                continue
            with subgroup_key:
                subgroup_name = _read_alias(subgroup_key)
                si = 0
                while True:
                    try:
                        setting_guid = winreg.EnumKey(subgroup_key, si)
                        si += 1
                    except OSError:
                        break
                    try:
                        setting_key = winreg.OpenKey(subgroup_key, setting_guid)
                    except OSError:
                        continue
                    with setting_key:
                        nodes.append(PowerSettingNode(
                            subgroup_guid=subgroup_guid.lower(),
                            setting_guid=setting_guid.lower(),
                            subgroup_alias=subgroup_name,
                            setting_name=_read_alias(setting_key),
                            attributes=_read_attributes(setting_key),
                        ))
    return nodes


def scan() -> dict:
    """只读统计（供 UI 预览改动面，不写注册表、不需要管理员）。"""
    nodes = iter_power_settings()
    hidden = [n for n in nodes if n.hidden]
    visible = [n for n in nodes if n.visible]
    missing = [n for n in nodes if n.attributes is None]
    other = [n for n in nodes if n.attributes is not None and not n.hidden and not n.visible]
    return {
        "ok": True,
        "total": len(nodes),
        "hidden": len(hidden),
        "visible": len(visible),
        "missing": len(missing),
        "other": len(other),
        "clear_targets": len(hidden),
        "force_targets": len([n for n in nodes if n.attributes != ATTRIB_VISIBLE]),
        "nodes": nodes,
        "msg": (f"共 {len(nodes)} 项电源设置：显式隐藏 {len(hidden)} 项、已可见 {len(visible)} 项、"
                f"未设置属性 {len(missing)} 项、其它 {len(other)} 项。"),
    }


# ---------------------------------------------------------------- 备份

def _load_backup() -> dict:
    data = load_json(_BACKUP_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_backup(data: dict) -> bool:
    os.makedirs(_BACKUP_DIR, exist_ok=True)
    return save_json_safe(_BACKUP_PATH, data)


def backup_path() -> str:
    return _BACKUP_PATH


def backup_count() -> int:
    return len(_load_backup().get("items") or {})


def has_backup() -> bool:
    return backup_count() > 0


# ---------------------------------------------------------------- 读写

def _write_attributes(path: str, value: int) -> bool:
    key = winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE)
    try:
        winreg.SetValueEx(key, "Attributes", 0, winreg.REG_DWORD, int(value))
    finally:
        winreg.CloseKey(key)
    return True


def _delete_attributes(path: str) -> bool:
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE)
    except OSError:
        return False
    try:
        with contextlib.suppress(FileNotFoundError):
            winreg.DeleteValue(key, "Attributes")
    except OSError:
        return False
    finally:
        winreg.CloseKey(key)
    return True


def _read_attributes_at(path: str) -> int | None:
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except OSError:
        return None
    with key:
        return _read_attributes(key)


def unlock(*, force_visible: bool = False) -> dict:
    """解锁隐藏电源项。

    ``force_visible=True`` 时把所有非 ``2`` 的项都写成 ``2``（含未设置属性的项）；
    否则只清掉显式隐藏位。逐项备份 + 回读校验 + 失败回滚，返回 ``{"ok", "msg"}``。
    """
    from ...core.framework.write_txn import WriteTxn

    nodes = iter_power_settings()
    targets = [n for n in nodes if n.target(force_visible) is not None]
    if not targets:
        return {"ok": True, "msg": "没有需要解锁的电源项（当前已是目标状态）"}

    # 先落持久化备份：还原路径不能只活在这次事务的内存里。
    backup = _load_backup()
    items = backup.setdefault("items", {})
    for node in targets:
        key = f"{node.subgroup_guid}/{node.setting_guid}"
        if key not in items:
            items[key] = {
                "path": node.key_path,
                "attributes": node.attributes,
                "subgroup": node.subgroup_alias,
                "setting": node.setting_name,
            }
    if not _save_backup(backup):
        return {"ok": False, "msg": f"写入备份失败（{_BACKUP_PATH}），已拒绝改动电源设置"}

    txn = WriteTxn("power", "unlock_hidden_settings")
    for node in targets:
        want = node.target(force_visible)
        label = f"{node.subgroup_alias or node.subgroup_guid[:8]} / {node.setting_name or node.setting_guid[:8]}"
        guard = ("power_settings", node.key_path)
        txn.backup(guard, node.attributes)
        txn.write(
            label,
            lambda p=node.key_path, v=want: _write_attributes(p, v),
            target=guard,
            restore=lambda p=node.key_path, old=node.attributes: (
                _delete_attributes(p) if old is None else _write_attributes(p, old)
            ),
            read_back=lambda p=node.key_path: _read_attributes_at(p),
            expect=want,
        )
    res = txn.commit(
        success_msg=(f"已强制显示 {len(targets)} 项电源设置（含原本未设置属性的项）"
                     if force_visible else
                     f"已解锁 {len(targets)} 项隐藏电源设置")
    )
    out = res.as_dict()
    out["targets"] = len(targets)
    out["backup"] = _BACKUP_PATH
    return out


def restore() -> dict:
    """按备份还原所有被本工具改过的电源项（含"原本没有 Attributes"的删除语义）。"""
    from ...core.framework.write_txn import WriteTxn

    backup = _load_backup()
    items = backup.get("items") or {}
    if not items:
        return {"ok": False, "msg": "没有解锁备份，无法还原（本工具不会用猜测值硬写）"}

    txn = WriteTxn("power", "restore_hidden_settings")
    for key, info in items.items():
        path = info.get("path") or ""
        if not path:
            continue
        old = info.get("attributes")
        label = f"{info.get('subgroup') or key[:8]} / {info.get('setting') or ''}"
        guard = ("power_settings", path)
        txn.backup(guard, old)
        txn.write(
            label,
            lambda p=path, v=old: _delete_attributes(p) if v is None else _write_attributes(p, v),
            target=guard,
        )
    res = txn.commit(success_msg=f"已还原 {len(items)} 项电源设置的可见性")
    out = res.as_dict()
    if res.ok:
        # 还原成功才清备份；失败保留备份以便重试（与 ISS-026 教训一致）
        backup["items"] = {}
        _save_backup(backup)
    return out


# --- F6 操作契约接入（GPT 阶段 B：电源族并行入口，2026-10-07） ----------------
# 把"解锁隐藏电源项"表达为可声明的操作走 core.framework.operation 固定管线，
# 相比 :func:`unlock` 多出三样入口语义：管理员检测、确认门、dry-run 只读预览；
# 备份/写/读回/回滚仍委托同一套原语。**并行入口**：旧 :func:`unlock` 原样保留，
# 面板切换等到四项验收（缺备份拒写/读回失败回滚/审计落点/幂等重跑）在真实
# 流量里验证通过之后再做。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    execute as _execute_operation,
)
from ...core.result import Result


def _record_backup(node: PowerSettingNode) -> None:
    """单节点磁盘备份（同键**首写为准**）；落盘失败抛 OSError ⇒ 管线结构性拒绝该步。

    语义与 :func:`unlock` 的批量备份一致：同键已有备份就不覆盖，防幂等重跑把
    "已优化值"当成原值。差别只在粒度——按步落盘，磁盘坏时拒绝的也是步。
    """
    backup = _load_backup()
    items = backup.setdefault("items", {})
    key = f"{node.subgroup_guid}/{node.setting_guid}"
    if key in items:
        return
    items[key] = {
        "path": node.key_path,
        "attributes": node.attributes,
        "subgroup": node.subgroup_alias,
        "setting": node.setting_name,
    }
    if not _save_backup(backup):
        raise OSError(f"写入备份失败（{_BACKUP_PATH}）")


def build_unlock_operation(*, force_visible: bool = False) -> OperationDescriptor | None:
    """构建"解锁隐藏电源项"的操作描述符；没有待解锁项时返回 None。

    步骤在**构建期**由本机枚举决定（每个待解锁项一步）——这是操作契约对
    "动态步骤"资源的支持方式：描述符可以是执行前现构建的，注册表只收静态操作。
    """
    targets = [n for n in iter_power_settings() if n.target(force_visible) is not None]
    if not targets:
        return None
    steps = []
    for node in targets:
        want = node.target(force_visible)
        label = (f"{node.subgroup_alias or node.subgroup_guid[:8]}"
                 f" / {node.setting_name or node.setting_guid[:8]}")
        guard = ("power_settings", node.key_path)
        steps.append(OpStep(
            name=label,
            before=lambda n=node: _record_backup(n),
            # 原值 = 枚举期读到的 Attributes（含 None = 原本没有该值），
            # 与旧实现的 txn.backup 同源；dry-run 预览展示的也是它。
            read_before=lambda n=node: n.attributes,
            do_write=lambda p=node.key_path, v=want: _write_attributes(p, v),
            target=guard,
            restore=lambda p=node.key_path, old=node.attributes: (
                _delete_attributes(p) if old is None else _write_attributes(p, old)
            ),
            read_back=lambda p=node.key_path: _read_attributes_at(p),
            expect=want,
        ))
    return OperationDescriptor(
        id="power.unlock_hidden_settings",
        module="modules.power.unlock",
        title="解锁隐藏电源设置（强制可见）" if force_visible else "解锁隐藏电源设置",
        risk=RISK_MEDIUM,           # 批量 HKLM 写；可逐项还原但改动面大
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="power",
        success_msg=("已强制显示 %d 项电源设置（含原本未设置属性的项）" % len(steps)
                     if force_visible else "已解锁 %d 项隐藏电源设置" % len(steps)),
        steps=tuple(steps),
    )


def run_unlock_operation(
    *, force_visible: bool = False,
    admin_ok: bool | None = None,
    confirm=None,
    dry_run: bool = False,
    audit=None,
) -> dict:
    """并行入口：经 F6 管线执行解锁。返回形状与 :func:`unlock` 兼容（ok/msg + targets/backup）。"""
    op = build_unlock_operation(force_visible=force_visible)
    if op is None:
        return Result(True, "没有需要解锁的电源项（当前已是目标状态）").as_dict()
    r = _execute_operation(op, admin_ok=admin_ok, confirm=confirm,
                           dry_run=dry_run, audit=audit)
    out = r.as_dict()
    out["targets"] = len(op.steps)
    out["backup"] = _BACKUP_PATH
    return out


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# 上面两个 WriteTxn 构造点（unlock / restore）的步骤随本机枚举与备份内容在调用期
# 展开，故这里登记的是**模板声明**：用一份真实形状的 PowerSettingNode 固定住逐点
# 契约（写 Attributes=2 / 按备份还原 + 读回），现有函数体仍直连 WriteTxn，一行未动。
from ...core.framework.descriptor import RISK_MEDIUM, RISK_SAFE
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)

#: 模板实例用的 GUID（仅固定声明形状，不真的执行）；真实项由 iter_power_settings 枚举。
_DECL_NODE = PowerSettingNode(
    subgroup_guid="00000000-0000-0000-0000-000000000000",
    setting_guid="00000000-0000-0000-0000-000000000001",
    subgroup_alias="声明模板", setting_name="声明模板",
    attributes=ATTRIB_HIDE,
)


def _build_unlock_decl_operation() -> OperationDescriptor:
    node = _DECL_NODE
    want = node.target(False)
    path = node.key_path
    return OperationDescriptor(
        id="power.unlock_hidden_settings.decl",
        module="modules.power.unlock",
        title="解锁隐藏电源项（清隐藏位，声明模板）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="power",
        steps=(OpStep(
            name=f"{node.subgroup_alias} / {node.setting_name}",
            do_write=lambda: _write_attributes(path, want),
            restore=lambda: _delete_attributes(path),
            target=("power_settings", path),
            read_back=lambda: _read_attributes_at(path),
            expect=want,
            read_before=lambda: node.attributes,
            before=lambda: _record_backup(node),
        ),),
    )


def _build_restore_decl_operation() -> OperationDescriptor:
    node = _DECL_NODE
    path = node.key_path
    return OperationDescriptor(
        id="power.restore_hidden_settings.decl",
        module="modules.power.unlock",
        title="还原隐藏电源项可见性（按备份，声明模板）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="power",
        steps=(OpStep(
            name=f"{node.subgroup_alias} / {node.setting_name}",
            do_write=lambda p=path, old=ATTRIB_HIDE: (
                _delete_attributes(p) if old is None else _write_attributes(p, old)),
            target=("power_settings", path),
        ),),
    )


def _register_decl_operations() -> None:
    register_operation(_build_unlock_decl_operation())
    register_operation(_build_restore_decl_operation())


_register_decl_operations()
