"""Registry helpers wrapping stdlib :mod:`winreg`."""
from __future__ import annotations

import ctypes
import winreg
from ctypes import wintypes

from .log import get_logger

logger = get_logger()

HKEY_LOCAL_MACHINE = winreg.HKEY_LOCAL_MACHINE
HKEY_CURRENT_USER = winreg.HKEY_CURRENT_USER

# --- thin wrappers around winreg (normal, non-protected keys) ----------------


def read_value(key, subkey, value_name, default=None):
    try:
        with winreg.OpenKey(key, subkey) as hk:
            return winreg.QueryValueEx(hk, value_name)[0]
    except OSError:
        return default


#: `ERROR_FILE_NOT_FOUND` / `ERROR_PATH_NOT_FOUND` —— 键或值确实不存在。
_MISSING_WINERRORS = frozenset({2, 3})


def probe_value(key, subkey, value_name):
    """读一个注册表值，并**区分"不存在"与"读不到"**（ISS-059）。

    为什么不复用 :func:`read_value`：它把所有 `OSError` 一律折成 ``default``，
    31 处调用者依赖这个语义、不能动；但"HKLM 权限不足"和"这个值本来就没有"
    是两件必须分开告诉用户的事——混在一起，一整页优化卡会在提权失败时
    齐刷刷显示"系统默认（你还没优化）"，用户以为是自己没点，而不是需要提权。

    返回 ``(status, value)``，``status`` ∈ ``{"ok", "missing", "error"}``。
    拿不到 ``winerror`` 时保守判 ``error``：宁可说"读不到"，也不把权限问题
    谎报成"系统本来就这样"。
    """
    try:
        with winreg.OpenKey(key, subkey) as hk:
            return "ok", winreg.QueryValueEx(hk, value_name)[0]
    except OSError as exc:
        if getattr(exc, "winerror", None) in _MISSING_WINERRORS:
            return "missing", None
        return "error", None


def write_value(key, subkey, value_name, value, value_type=winreg.REG_SZ):
    """Write ``value_name`` under ``subkey``; create the key chain if missing.

    Many optimisation targets live under ``SOFTWARE\\Policies\\...`` or
    ``...\\Multimedia\\SystemProfile\\Tasks\\<name>`` keys that do not exist on
    a stock install.  ``OpenKey`` would fail there, silently losing the write;
    falling back to ``CreateKeyEx`` makes the helper idempotent for every
    caller while keeping the same API.
    """
    try:
        with winreg.OpenKey(key, subkey, 0, winreg.KEY_SET_VALUE) as hk:
            winreg.SetValueEx(hk, value_name, 0, value_type, value)
        return True
    except OSError as exc:
        # Key chain missing (or access denied).  CreateKeyEx creates the whole
        # path; if it is an access problem it raises and we report False.
        try:
            with winreg.CreateKeyEx(key, subkey, 0, winreg.KEY_SET_VALUE) as hk:
                winreg.SetValueEx(hk, value_name, 0, value_type, value)
            return True
        except OSError as exc2:
            logger.warning(
                "write_value failed %s\\%s (open=%r, create=%r)",
                subkey, value_name, exc, exc2,
            )
            return False


def enumerate_subkeys(key, subkey):
    """枚举子键名，并**区分"确实没有子键"与"没读到"**（ISS-153）。

    ISS-059 给单个值立的三态口径（:func:`probe_value`）只管到了"值"这一半；
    "子键"这一半一直由 :func:`list_subkeys` 承担，而它把三种完全不同的事实
    折成同一个 `[]`。本机实测（2026-10-12，只读）：

        SYSTEM\\...\\Tcpip\\Parameters\\Interfaces  -> 87 条        # 真的有
        SYSTEM\\...\\JinToolboxNoSuchKey2026        -> []，winerror=2   # 键不存在
        SECURITY                                    -> []，winerror=5   # 拒绝访问

    后果不是难看：`tcp_tweak()` 之类"`ok = True` + 遍历枚举结果 + 逐项 `&=`"的写法，
    在枚举失败时循环体一次都不执行 ⇒ 函数返回 True ⇒ 界面与 `restore_all`
    齐刷刷报"已应用/已恢复"，而系统一个字节都没被碰过。

    返回 ``(status, names)``，``status`` ∈ ``{"ok", "missing", "error"}``：
    * ``ok`` —— 键打开了且枚举正常走完（``names`` 可能为空，那是**真的没有子键**）；
    * ``missing`` —— 键/路径不存在（winerror 2/3）；
    * ``error`` —— 打开或枚举失败（权限、 hive 损坏…），此时 ``names`` 一律为空：
      读到一半失败时，半截清单比没有清单更危险——调用方会把它当成全体。
    拿不到 ``winerror`` 时保守判 ``error``，与 :func:`probe_value` 同一个取向。
    """
    try:
        with winreg.OpenKey(key, subkey) as hk:
            names = []
            i = 0
            while True:
                try:
                    names.append(winreg.EnumKey(hk, i))
                except OSError as exc:
                    # 259 = ERROR_NO_MORE_ITEMS：正常收尾
                    if getattr(exc, "winerror", None) == 259:
                        return "ok", names
                    return "error", []
                i += 1
    except OSError as exc:
        if getattr(exc, "winerror", None) in _MISSING_WINERRORS:
            return "missing", []
        return "error", []


def list_subkeys(key, subkey):
    """枚举子键名，失败与空目录都返回 `[]`（**历史语义，调用方无法分辨原因**）。

    新代码请用 :func:`enumerate_subkeys`；需要"读不到就必须拒写/必须说清"的站点
    留了基线判据（`tests/test_subkeys_tristate.py`）防止这个瞎口再长回来。
    本函数刻意保持签名与语义不变：现有调用方依赖"异常也给我一个列表"的宽松形状。
    """
    return enumerate_subkeys(key, subkey)[1]


_advapi32 = ctypes.windll.advapi32
_kernel32 = ctypes.windll.kernel32


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [
        ("PrivilegeCount", wintypes.DWORD),
        ("Privileges", _LUID_AND_ATTRIBUTES * 1),
    ]


def _enable_privileges(names):
    """为当前进程令牌开启指定特权（如 `SeBackupPrivilege`/`SeRestorePrivilege`）。"""
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(
        _kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)
    ):
        return False
    try:
        for name in names:
            luid = _LUID()
            if not _advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                continue
            tp = _TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = 0x00000002
            _advapi32.AdjustTokenPrivileges(
                token, False, ctypes.byref(tp), 0, None, None
            )
        return True
    finally:
        _kernel32.CloseHandle(token)
