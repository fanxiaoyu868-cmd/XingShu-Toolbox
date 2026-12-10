"""电源防漂移锁：应用级单例服务。

此前引擎挂在 PowerPanel.__init__ 上，而页面是懒加载的——重启后只要用户
没打开「电源方案」页，持久化的 enabled=True 锁完全不运行。本模块在
``main.py`` 启动时调用 :func:`ensure_started`，面板只绑定 UI。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from ...core.log import get_logger
from .lock import PowerLockEngine, load_lock_state

logger = get_logger()

_engine: PowerLockEngine | None = None


class _PowerLockHub(QObject):
    """把引擎的 status_changed 转发给任意数量的 UI 订阅者。"""

    status_changed = Signal(str)


_hub: _PowerLockHub | None = None
_subscribed_engine = False


def _ensure_hub() -> _PowerLockHub:
    global _hub
    if _hub is None:
        _hub = _PowerLockHub()
    return _hub


def get_lock_engine() -> PowerLockEngine:
    """返回进程内唯一的防漂移锁引擎（懒创建，不自动 start）。"""
    global _engine, _subscribed_engine
    if _engine is None:
        _engine = PowerLockEngine(None)
        if not _subscribed_engine:
            _engine.status_changed.connect(_ensure_hub().status_changed)
            _subscribed_engine = True
    return _engine


def ensure_started() -> None:
    """应用启动时根据持久化状态启动锁（无需打开电源页）。"""
    try:
        state = load_lock_state()
        if not state.get("enabled"):
            return
        if not state.get("scheme_guid") or not state.get("snapshot"):
            return
        eng = get_lock_engine()
        if eng.is_running:
            return
        eng.start(
            state["scheme_guid"],
            state["snapshot"],
            state.get("interval_ms", 10000),
        )
        logger.info(
            "power lock restored at startup (scheme=%s)",
            state.get("scheme_guid"),
        )
    except Exception:  # noqa: BLE001 - 启动路径不因锁失败而中断
        logger.exception("restore power lock at startup failed")
