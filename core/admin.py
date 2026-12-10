"""Administrator / UAC helpers.

Many operations in the toolbox (editing GPU registry names, applying certain
power parameters, TCP tweaks) require elevated privileges. These helpers detect
the current elevation state and can re-launch the process "as administrator".
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys

from .log import get_logger

logger = get_logger()

from .. import __app_name__

# 统一的「需要管理员」提示文案（P1-4：统一各处措辞，避免「管理员身份/管理员权限」混用）。
NEED_ADMIN_MSG = f"需要以管理员身份运行{__app_name__}。"


def admin_msg(action: str = "") -> str:
    """返回统一的「需要管理员」提示；可附带具体操作名（如 admin_msg("清理")）。"""
    return f"「{action}」需要以管理员身份运行{__app_name__}。" if action else NEED_ADMIN_MSG


def is_admin() -> bool:
    """Return ``True`` when the current process holds administrator rights."""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:  # pragma: no cover - non-Windows / access error
        return False


def relaunch_as_admin() -> bool:
    """Re-launch the current program elevated via the UAC prompt.

    On success the caller should exit immediately (``sys.exit(0)``) so that only
    the elevated instance keeps running. Returns ``True`` when the elevated
    launch was initiated.
    """
    if is_admin():
        return True

    # ISS-218/F-004：逐参数转义，避免 argv 中含引号时被解释成额外参数（CWE-88）。
    # subprocess.list2cmdline 是 Windows 官方的 argv→命令行序列化，不是手写引号拼接。
    params = subprocess.list2cmdline(list(sys.argv[1:]))
    exe = sys.executable
    if not getattr(sys, "frozen", False):
        # 开发态：显式指定入口脚本作为待提权目标。
        params = f'"{os.path.abspath(sys.argv[0])}" ' + params

    logger.info("Requesting elevation via ShellExecuteW 'runas'")
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, None, 1
        )
    except Exception as exc:  # pragma: no cover
        logger.exception("ShellExecuteW failed: %s", exc)
        return False
    # ret > 32 means the operation was initiated successfully.
    return ret > 32
