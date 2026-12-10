"""Background task helpers.

Long-running operations (scanning disks, applying power plans, enumerating the
registry) are pushed onto worker threads so the UI never blocks. ``TaskWorker``
is a thin ``QThread`` wrapper that runs a callable and reports its result or
exception through signals.
"""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from .log import get_logger, new_task_id, reset_task_id, set_task_id

logger = get_logger()

# Strong references to live workers. A QThread must not be garbage-collected
# while it is still running (doing so crashes the interpreter); keeping it here
# until ``finished``/``error`` fires prevents that without leaking memory.
_LIVE_WORKERS: set["TaskWorker"] = set()


class TaskWorker(QThread):
    """Run ``target(*args, **kwargs)`` on a background thread.

    Each run is assigned a short ``task_id`` (see :mod:`.log`) that is attached to
    every log record produced while the target executes, allowing a single
    invocation to be traced end-to-end in ``jin.log``.

    Signals
    -------
    finished: result object on success
    error:    formatted traceback string on failure
    """

    finished = Signal(object)
    error = Signal(str)

    def __init__(self, target: Callable[..., Any], *args, **kwargs):
        super().__init__()
        self._target = target
        self._args = args
        self._kwargs = kwargs
        _LIVE_WORKERS.add(self)
        self.finished.connect(lambda: _LIVE_WORKERS.discard(self))
        self.error.connect(lambda: _LIVE_WORKERS.discard(self))

    def run(self) -> None:
        # Bind a fresh task id so every log line emitted by the target -- and by
        # anything it calls -- can be grouped into this single invocation.
        token = set_task_id(new_task_id())
        try:
            result = self._target(*self._args, **self._kwargs)
            self.finished.emit(result)
        except Exception:  # pragma: no cover - surfaced to UI
            self.error.emit(traceback.format_exc())
            logger.exception("TaskWorker task failed")
        except BaseException as exc:  # noqa: BLE001
            # SystemExit / KeyboardInterrupt 等不属于 Exception，若漏掉则
            # finished 与 error 都不会发射，UI 会永远停在「执行中」。
            # 这里同样转成 error 信号，保证任何情况下 UI 都能收到结果。
            self.error.emit(traceback.format_exc())
            logger.exception("TaskWorker aborted by %s", type(exc).__name__)
        finally:
            reset_task_id(token)
