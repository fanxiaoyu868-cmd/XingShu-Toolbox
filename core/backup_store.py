"""统一的 JSON 备份/状态文件薄包装。

各模块的 ``_load_backup`` / ``_save_backup`` 几乎同构：读损坏回 default、
写走 ``core.jsonstore`` 原子替换。本模块收敛样板，并可选「写失败硬失败」。

约定：改系统前先写备份的应用层，应使用 ``hard_fail=True``（默认），
写失败抛 ``OSError``，调用方不得在备份失败后继续改系统。
"""
from __future__ import annotations

from typing import Any

from .jsonstore import load_json, save_json_safe
from .log import get_logger

logger = get_logger()

_MISSING = object()


def load_backup(path: str, default: Any = _MISSING) -> Any:
    """读 JSON 备份；未传 ``default`` 时用 ``{}``；显式 ``None`` 返回 ``None``。"""
    if default is _MISSING:
        default = {}
    return load_json(path, default=default)


def save_backup(path: str, data: Any, *, hard_fail: bool = True, indent: int | None = 2) -> bool:
    """写 JSON 备份。

    ``hard_fail=True``（默认）：失败抛 ``OSError``。  
    ``hard_fail=False``：失败记日志并返回 ``False``。
    """
    ok = save_json_safe(path, data, indent=indent, logger=logger)
    if not ok and hard_fail:
        raise OSError(f"无法写入备份文件: {path}")
    return ok


