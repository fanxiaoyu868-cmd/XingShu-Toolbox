"""后台任务启动封装：强制接线 error，避免 UI 卡在「正在…」。

``TaskWorker`` 本身只保证异常转 error 信号；若面板只连 ``finished``，
目标抛异常后状态栏/按钮会永久停在进行中。本 helper 作为全仓统一入口。
"""
from __future__ import annotations

from typing import Any, Callable

from .log import get_logger
from .ui import error_tail
from .worker import TaskWorker

logger = get_logger()


def run_task(
    target: Callable[..., Any],
    on_ok: Callable[..., None],
    *args: Any,
    on_err: Callable[[str], None] | None = None,
    **kwargs: Any,
) -> TaskWorker:
    """在后台线程执行 ``target``，成功回调 ``on_ok(result)``，失败回调 ``on_err(tb)``。

    ``on_err`` 为关键字参数：缺省时把 ``error_tail`` 写进 ``on_ok.__self__`` 的 ``_status``
    （若存在），否则静默记日志（TaskWorker 内部已 log）。
    """
    w = TaskWorker(target, *args, **kwargs)
    w.finished.connect(on_ok)
    if on_err is not None:
        w.error.connect(on_err)
    else:
        holder = getattr(on_ok, "__self__", None)
        status = getattr(holder, "_status", None)

        def _default_err(tb: str) -> None:
            if status is not None:
                try:
                    status.setText(f"操作失败：{error_tail(tb)}")
                except Exception as exc:
                    logger.warning("taskrun _default_err 更新状态栏失败: %s", exc)

        w.error.connect(_default_err)
    w.start()
    return w
