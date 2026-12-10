# -*- coding: utf-8 -*-
"""会话级「待重启生效」队列与统一重启动作（rank=0 base 层）。

记录本次运行中写入注册表/系统配置且标记 ``requires_reboot=True`` 的优化项，
供主窗口顶部全局提醒横幅展示与一键重启闭环；默认不预置跨会话假数据，
仅忠实反映当前会话内用户的实际修改，撤销或恢复后自动移出队列。
"""
from __future__ import annotations

import subprocess
from collections.abc import Callable

from .log import get_logger
from .result import Result

logger = get_logger()

_PENDING: dict[str, dict[str, str]] = {}
_LISTENERS: list[Callable[[], None]] = []


def _emit() -> None:
    for cb in list(_LISTENERS):
        try:
            cb()
        except Exception as exc:  # noqa: BLE001 - UI 监听器销毁不阻断主状态
            logger.debug("reboot_queue listener ignored: %s", exc)


def subscribe(cb: Callable[[], None]) -> None:
    if cb not in _LISTENERS:
        _LISTENERS.append(cb)


def unsubscribe(cb: Callable[[], None]) -> None:
    if cb in _LISTENERS:
        _LISTENERS.remove(cb)


def record_pending(item_id: str, label: str, reason: str = "") -> None:
    """登记一项「已写入、待重启后完全生效」的系统修改。"""
    key = (item_id or "").strip()
    if not key:
        return
    _PENDING[key] = {
        "id": key,
        "label": (label or key).strip(),
        "reason": (reason or "需重启或重新登录后由 Windows 内核完全加载").strip(),
    }
    _emit()


def remove_pending(item_id: str) -> None:
    """撤销或还原某项优化时将其移出待重启队列。"""
    key = (item_id or "").strip()
    if key in _PENDING:
        _PENDING.pop(key, None)
        _emit()


def list_pending() -> list[dict[str, str]]:
    return list(_PENDING.values())


def pending_count() -> int:
    return len(_PENDING)


def clear_pending() -> None:
    if _PENDING:
        _PENDING.clear()
        _emit()


def trigger_system_reboot(delay_sec: int = 3) -> dict:
    """在用户显式确认后触发 Windows 平滑重启。"""
    secs = max(1, min(30, int(delay_sec)))
    try:
        proc = subprocess.run(
            ["shutdown", "/r", "/t", str(secs), "/c", "星枢工具箱：完成系统级调优后重启生效"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            return Result(True, f"系统将在 {secs} 秒后重启，请及时保存文档。").as_dict()
        err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()
        return Result(False, f"调用系统重启失败：{err}").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("trigger_system_reboot failed: %s", exc)
        return Result(False, f"触发重启异常：{exc}").as_dict()
