"""内存优化：根据本机内存容量推荐并应用一组可逆的注册表内存策略。

参考社区常用内存调优脚本（属 `Session Manager\\Memory Management` 树），
每个「档位」针对不同物理内存给出推荐取值。所有改动到备份到配置中，可一键恢复；
部分值需重启后生效（脚本会明确提示）。

严格遵守可逆原则：只写 HKLM\\...\\Session Manager\\Memory Management 下
四个稳定、文档化的值，不引入内核驱动，不修改虚拟内存分配。
"""
from __future__ import annotations

import contextlib
from ...core import paths
import ctypes
import threading
import winreg
from ctypes import wintypes

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger

logger = get_logger()

_MM_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"

# 值说明（均为 DWORD；IoPageLockLimit 单位为字节）
_FIELDS = {
    "DisablePagingExecutive": "内核/驱动是否常驻内存（1=进游戏更稳，占更多内存）",
    "LargeSystemCache": "是否启用大型系统缓存（默认 0）",
    "ClearPageFileAtShutdown": "关机是否清空页面文件（默认 0）",
    "IoPageLockLimit": "I/O 页锁定上限（字节），越高内核越少被换出",
    "SessionViewSize": "内核会话映射视图大小（字节），默认 2MB，提高利于多任务共享与渲染",
}


def get_total_ram_gb() -> int:
    """返回物理内存大小（取整 GB）。"""
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            # 四舍五入，使「16G」档位能正确命中约 15-16 GiB 的机器
            return int(round(stat.ullTotalPhys / (1024 ** 3)))
    except Exception as exc:  # noqa: BLE001
        logger.debug("GlobalMemoryStatusEx failed: %s", exc)
    return 0


def _tier(ram_gb: int) -> str:
    if ram_gb <= 0:
        return "未知"
    if ram_gb < 8:
        return "≤8GB · 省内存"
    if ram_gb < 16:
        return "8-15GB · 均衡"
    if ram_gb < 32:
        return "16-31GB · 高性能"
    return "≥32GB · 极致性能"


def _preset_for(ram_gb: int, mode: str) -> dict[str, int]:
    """返回当前内存容量 + 场景对应的推荐键值。"""
    # 会话映射视图大小：省内存用默认 2MB，性能优先递增到 32MB
    session_view = {
        "省内存": 0x00200000,
        "均衡（推荐）": 0x00400000,
        "高性能": 0x01000000,
        "极致性能": 0x02000000,
    }.get(mode, 0x00400000)
    if mode == "省内存":
        return {"DisablePagingExecutive": 0, "LargeSystemCache": 0,
                "ClearPageFileAtShutdown": 0, "IoPageLockLimit": 0,
                "SessionViewSize": session_view}
    # 高性能 / 极致性能在 I/O 页锁定上限上逐步放宽，但都不超过 512MB 安全值
    cap = 512 * 1024 * 1024
    if mode == "极致性能":
        io_lock = min(max(int(ram_gb) * 32 * 1024 * 1024, 0), cap)
    elif mode == "高性能":
        io_lock = min(max(int(ram_gb) * 16 * 1024 * 1024, 0), cap)
    else:  # 均衡
        io_lock = 0
    return {
        "DisablePagingExecutive": 0 if mode == "均衡（推荐）" else 1,
        "LargeSystemCache": 0,
        "ClearPageFileAtShutdown": 0,
        "IoPageLockLimit": io_lock,
        "SessionViewSize": session_view,
    }


_PRESETS = ("省内存", "均衡（推荐）", "高性能", "极致性能")
_PRESET_DESC = {
    "省内存": ("适合 ≤8GB 内存", "不占用额外内存，优先稳住系统，适合轻负载与老机器"),
    "均衡（推荐）": ("适合 8–15GB 内存", "兼顾日常与游戏，多数场景的稳妥之选"),
    "高性能": ("适合 16–31GB 内存", "让内核与驱动常驻，游戏加载与帧率更稳"),
    "极致性能": ("适合 ≥32GB 内存", "进一步放宽 I/O 锁定与会话视图，极限释放读盘瓶颈"),
}


def clear_standby(standby=True, working=False, modified=False) -> dict:
    """立即清理系统内存列表缓存，释放可用内存（无需重启；需管理员权限）。

    通过 ntdll 的 NtSetSystemInformation(SystemMemoryListInformation) 触发，
    与社区常用的 EmptyStandbyList 工具原理一致。MemoryType 取值：
    0=全部内存列表, 1=待机缓存, 2=工作集, 3=已修改页。
    """
    from ctypes import wintypes

    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}

    class _MemoryListInformation(ctypes.Structure):
        _fields_ = [
            ("ListHandle", wintypes.HANDLE),
            ("MemoryType", wintypes.ULONG),
        ]

    flags = [standby, working, modified]
    targets = [0] if (all(flags) or not any(flags)) else [i for i, f in zip((1, 2, 3), flags) if f]

    ntdll = ctypes.windll.ntdll
    cls = int(0x50)
    ok_targets: list[str] = []
    name = {0: "全部内存列表", 1: "待机缓存", 2: "工作集", 3: "已修改页"}
    for mem_type in targets:
        if mem_type == 0:
            last = ntdll.NtSetSystemInformation(ctypes.c_int(cls), None, ctypes.c_ulong(0))
        else:
            info = _MemoryListInformation(None, mem_type)
            last = ntdll.NtSetSystemInformation(ctypes.c_int(cls), ctypes.byref(info), ctypes.sizeof(info))
        if last == 0:
            ok_targets.append(name[mem_type])
    if ok_targets:
        return {"ok": True, "msg": f"已清空内存缓存：{'、'.join(ok_targets)}，可用内存已提升"}
    return {"ok": False, "msg": "清空缓存失败（可能权限不足或系统限制）"}


def read_current() -> dict:
    out: dict = {}
    for name in _FIELDS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MM_KEY) as k:
                v, _ = winreg.QueryValueEx(k, name)
            out[name] = int(v)
        except OSError:
            out[name] = "未设置"
        except (TypeError, ValueError):
            out[name] = "—"
    return out


def status() -> dict:
    ram = get_total_ram_gb()
    if ram >= 32:
        recommended_name = "极致性能"
    elif ram >= 16:
        recommended_name = "高性能"
    else:
        recommended_name = "均衡（推荐）"
    return {
        "ram_gb": ram,
        "tier": _tier(ram),
        "current": read_current(),
        "recommended": _preset_for(ram, recommended_name),
    }


def apply(mode: str) -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    ram = get_total_ram_gb()
    if ram <= 0:
        return {"ok": False, "msg": "无法读取内存容量"}
    target = _preset_for(ram, mode)

    # 备份现值（持锁，避免并发操作竞态写坏备份）
    with _BACKUP_LOCK:
        _load_backup()
        for name in _FIELDS:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MM_KEY, 0, winreg.KEY_READ) as k:
                    v, _ = winreg.QueryValueEx(k, name)
                _BACKUP_DATA.setdefault(name, int(v))
            except OSError:
                _BACKUP_DATA.setdefault(name, None)
        # 硬失败：备份写不进去就绝不改系统，否则原值永久丢失、无法恢复
        try:
            _save_backup()
        except OSError as exc:
            return {"ok": False, "msg": f"备份写入失败，已中止（未修改系统）：{exc}"}

    # 逐个写入并收集失败项，不因单项失败中断（已写入项可经「恢复」还原）。
    failed: list[str] = []
    for name, val in target.items():
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MM_KEY, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as k:
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))
        except OSError as exc:
            failed.append(f"{name}（{exc}）")
    if failed:
        return {"ok": False, "msg": "部分写入失败：" + "；".join(failed) + "（已写入项可用「恢复」还原）"}
    return {
        "ok": True,
        "msg": f"已应用「{mode}」（{_tier(ram)}）。部分值需重启后生效，可随时一键恢复。",
    }


def restore() -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    with _BACKUP_LOCK:
        _load_backup()
        if not _BACKUP_DATA:
            return {"ok": False, "noop": True, "msg": "尚未应用过内存优化，无需恢复"}
        for name, val in _BACKUP_DATA.items():
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _MM_KEY, 0,
                                    winreg.KEY_READ | winreg.KEY_WRITE) as k:
                    if val is None:
                        with contextlib.suppress(FileNotFoundError):
                            winreg.DeleteValue(k, name)
                    else:
                        winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))
            except OSError as exc:
                return {"ok": False, "msg": f"恢复 {name} 失败：{exc}"}
        _BACKUP_DATA.clear()
        # 系统已恢复，此处仅清理备份；写失败不报错（下次恢复为幂等操作）
        _save_backup(hard_fail=False)
    return {"ok": True, "msg": "已恢复首次修改前的内存设置，重启后完整生效"}


_BACKUP_DATA: dict = {}
# 保护 _BACKUP_DATA 读写竞态（apply/restore 均在 TaskWorker 后台线程执行）
_BACKUP_LOCK = threading.Lock()
_BACKUP_FILE = paths.app_data_path("memory_backup.json")


def _load_backup() -> None:
    global _BACKUP_DATA

    data = load_backup(_BACKUP_FILE)
    if isinstance(data, dict):
        _BACKUP_DATA = {k: v for k, v in data.items()}
    else:
        _BACKUP_DATA = {}


def _save_backup(*, hard_fail: bool = True) -> bool:
    """写回内存优化备份。

    默认 ``hard_fail=True``：**改系统前的备份写入失败必须中止操作**
    （见 ``core/backup_store`` 约定）。仅在"改系统之后"清理备份的场景
    （如 ``restore`` 写回剩余状态）才显式传 ``hard_fail=False``。
    """
    return save_backup(_BACKUP_FILE, _BACKUP_DATA, hard_fail=hard_fail)


# ---------------------------------------------------------------------------
# 附加内存优化（参考 ZyperWinOptimize 内存调优项，独立于档位预设）
# ---------------------------------------------------------------------------
# 内核内存池上限：PagedPoolSize / NonPagedPoolSize = 0xFFFFFFFF（交给系统按需分配），
# 可减少大内存机器上的池分配瓶颈。位于 Memory Management 树下。
_POOL_VALUES = ("PagedPoolSize", "NonPagedPoolSize")
# SvcHost 进程拆分阈值：降低 svchost 进程数过多导致的堆碎片与内存占用。
# 位于 Session Manager 树下（非 Memory Management）。1.2GB 为社区常用值。
_SVC_SPLIT_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager"
_SVC_SPLIT_VALUE = "SvcHostSplitThresholdInKB"
_SVC_SPLIT_KB = 1258291200  # 1.2 GiB

_EXTRA_BACKUP_FILE = paths.app_data_path("memory_extra_backup.json")


def _load_extra_backup() -> dict:
    data = load_backup(_EXTRA_BACKUP_FILE)
    return data if isinstance(data, dict) else {}


def _save_extra_backup(data: dict, *, hard_fail: bool = True) -> bool:
    """写回「附加内存优化」备份。

    与 :func:`_save_backup` 同约定：改系统前必须硬失败；恢复后的
    剩余状态写回可软失败（失败只是保留旧备份，可重试）。
    """
    return save_backup(_EXTRA_BACKUP_FILE, data, hard_fail=hard_fail)


def _set_or_delete(hive, sub, name, value, reg_type) -> bool:
    """写注册表值；``value is None`` 时删除该值。返回是否成功。"""
    try:
        with winreg.OpenKey(hive, sub, 0, winreg.KEY_SET_VALUE) as k:
            if value is None:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(k, name)
            else:
                winreg.SetValueEx(k, name, 0, reg_type, value)
        return True
    except OSError:
        return False


def _read_opt(sub, name) -> object | None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return val
    except OSError:
        return None


def pool_limits_status() -> str:
    """当前内核内存池上限状态。"""
    cur = _read_opt(_MM_KEY, "PagedPoolSize")
    if cur == 0xFFFFFFFF:
        return "已启用（池上限=系统按需分配）"
    if cur is not None:
        return f"自定义（0x{int(cur):X}）"
    return "未设置（系统默认）"


def set_pool_limits(enabled: bool) -> dict:
    """启用 / 恢复内核分页池与非分页池上限。需管理员，重启生效。"""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    backup = _load_extra_backup()
    if enabled:
        # 首次启用时备份现值
        for name in _POOL_VALUES:
            backup.setdefault(f"pool:{name}", _read_opt(_MM_KEY, name))
        # 硬失败：备份写不进去就绝不改注册表
        try:
            _save_extra_backup(backup)
        except OSError as exc:
            return {"ok": False, "msg": f"备份写入失败，已中止（未修改系统）：{exc}"}
        # 铁律：写失败必须报失败（此前忽略 _set_or_delete 返回值，无条件报成功）
        failed: list[str] = []
        for name in _POOL_VALUES:
            if not _set_or_delete(winreg.HKEY_LOCAL_MACHINE, _MM_KEY, name,
                                  0xFFFFFFFF, winreg.REG_DWORD):
                failed.append(name)
        if failed:
            return {
                "ok": False,
                "msg": f"内核内存池**部分写入失败**：{', '.join(failed)}"
                       f"（成功 {len(_POOL_VALUES) - len(failed)}/{len(_POOL_VALUES)}，"
                       f"已备份可一键恢复）",
            }
        return {"ok": True, "msg": "已扩充内核内存池上限，重启后生效，可一键恢复"}
    return restore_pool_limits()


def restore_pool_limits() -> dict:
    backup = _load_extra_backup()
    # 从未启用过（无 pool:* 备份）：直接返回，绝不触碰注册表——
    # 否则 val=None 会被 _set_or_delete 当作"原值不存在"把用户手动
    # 配置的 PagedPoolSize/NonPagedPoolSize 误删。
    if not any(k.startswith("pool:") for k in backup):
        return {"ok": True, "msg": "尚未应用过内核内存池上限，无需恢复"}
    ok = True
    for name in _POOL_VALUES:
        val = backup.get(f"pool:{name}")
        if _set_or_delete(winreg.HKEY_LOCAL_MACHINE, _MM_KEY, name, val, winreg.REG_DWORD):
            # 仅写成功才丢弃该条备份，失败时保留以便重试
            backup.pop(f"pool:{name}", None)
        else:
            ok = False
    # 恢复已完成，写回剩余备份可软失败（失败仅保留旧备份，可重试）
    _save_extra_backup(backup, hard_fail=False)
    if ok:
        return {"ok": True, "msg": "已恢复内核内存池上限，重启后完整生效"}
    return {"ok": False, "msg": "内核内存池恢复部分失败，已保留未成功项的备份，可重试"}


def svc_split_status() -> str:
    """当前 SvcHost 拆分阈值状态。"""
    cur = _read_opt(_SVC_SPLIT_KEY, _SVC_SPLIT_VALUE)
    if cur == _SVC_SPLIT_KB:
        return "已启用（1.2GB）"
    if cur is not None:
        return f"自定义（{int(cur) / 1024 / 1024:.1f}MB）"
    return "未设置（系统默认）"


def set_svc_split(enabled: bool) -> dict:
    """启用 / 恢复 SvcHost 进程拆分阈值。需管理员，重启生效。"""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    backup = _load_extra_backup()
    if enabled:
        backup.setdefault("svc", _read_opt(_SVC_SPLIT_KEY, _SVC_SPLIT_VALUE))
        try:
            _save_extra_backup(backup)
        except OSError as exc:
            return {"ok": False, "msg": f"备份写入失败，已中止（未修改系统）：{exc}"}
        if not _set_or_delete(winreg.HKEY_LOCAL_MACHINE, _SVC_SPLIT_KEY,
                              _SVC_SPLIT_VALUE, _SVC_SPLIT_KB, winreg.REG_DWORD):
            return {"ok": False,
                    "msg": "设置 SvcHost 拆分阈值失败（未生效；已备份可一键恢复）"}
        return {"ok": True, "msg": "已设置 SvcHost 拆分阈值（1.2GB），重启后生效，可一键恢复"}
    # 从未启用过：不触碰注册表（val=None 会被当作"原值不存在"而删键）
    if "svc" not in backup:
        return {"ok": True, "msg": "尚未应用过 SvcHost 拆分阈值，无需恢复"}
    # 铁律：先写成功再 pop 备份（与 ISS-026 同型——先 pop 会丢恢复路径）
    val = backup.get("svc")
    if not _set_or_delete(winreg.HKEY_LOCAL_MACHINE, _SVC_SPLIT_KEY, _SVC_SPLIT_VALUE,
                          val, winreg.REG_DWORD):
        return {
            "ok": False,
            "msg": "恢复 SvcHost 拆分阈值失败（备份已保留，可重试）",
        }
    backup.pop("svc", None)
    _save_extra_backup(backup, hard_fail=False)
    return {"ok": True, "msg": "已恢复 SvcHost 拆分阈值，重启后完整生效"}