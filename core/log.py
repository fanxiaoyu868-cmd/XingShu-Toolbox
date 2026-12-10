"""Centralized, low-overhead logging.

Logs are written to ``%LOCALAPPDATA%/烬工具箱/logs/jin.log``.
A single module-level logger is reused everywhere to avoid duplicated handlers.

Task correlation
----------------
Every background task started by :class:`~.worker.TaskWorker` is assigned a
short ``task_id`` via a :class:`contextvars.ContextVar`. The id is attached to
each log record emitted while the task runs, so a single user action can be
followed end-to-end in the log even when several workers run concurrently.
Outside a tracked task (e.g. the UI thread) the id is ``-``.
"""
from __future__ import annotations

import contextvars
import logging
import re
import sys
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import local_appdata

_LOG_DIR = Path(local_appdata()) / "烬工具箱" / "logs"
_LOG_FILE = _LOG_DIR / "jin.log"
_MAX_BYTES = 2 * 1024 * 1024
_BACKUP_COUNT = 3

_logger: logging.Logger | None = None

# Task correlation id. Default "-" means "not inside a tracked task".
_task_id: contextvars.ContextVar[str] = contextvars.ContextVar("jin_task_id", default="-")


def new_task_id() -> str:
    """Return a short, unique task id."""
    return uuid.uuid4().hex[:8]


def set_task_id(value: str) -> contextvars.Token:
    """Bind ``value`` to the current context and return the reset token."""
    return _task_id.set(value)


def reset_task_id(token: contextvars.Token) -> None:
    """Restore the task id that was active before :func:`set_task_id`."""
    _task_id.reset(token)


def current_task_id() -> str:
    """Return the task id bound to the current context (``-`` if none)."""
    return _task_id.get()


class _TaskIdFilter(logging.Filter):
    """Attach the active ``task_id`` to every record passing through a handler.

    Runs at log time (not format time) so the id always reflects the context in
    which the call was made.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.task_id = _task_id.get()  # type: ignore[attr-defined]
        return True


class _ContextFormatter(logging.Formatter):
    """Formatter tolerating records emitted before/outside a tracked task."""

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "task_id"):
            record.task_id = "-"  # type: ignore[attr-defined]
        return super().format(record)


def get_logger() -> logging.Logger:
    """Return the shared logger, creating it once with a rotating file handler.

    落不了盘时**绝不外抛**（ISS-161）：降级到可用流，两条流都没有就用 NullHandler。
    这条函数被 72 个产品文件在模块级调用，抛出去等于导入期崩。
    """
    global _logger
    if _logger is not None:
        return _logger

    logger = logging.getLogger("jin")
    # 先占位缓存：get_config() 会触发 config.py 模块级 get_logger() 递归调用，
    # 若占位晚于该 import，会为同一 logger 重复创建 handler（每个日志写两份）。
    _logger = logger
    # 尊重设置页的 log_level 配置（DEBUG/INFO/WARNING），缺省 INFO；
    # 修复"设置项是死配置"——此前硬编码 DEBUG 使设置页的级别选择永不生效。
    try:
        from .config import get_config

        level = get_config().get("log_level", "INFO") or "INFO"
    except Exception:  # 配置读取失败时回退 INFO，不让日志初始化阻塞启动
        level = "INFO"
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.propagate = False

    fmt = _ContextFormatter(
        "%(asctime)s [%(levelname)s] %(name)s [%(threadName)s] task=%(task_id)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    task_filter = _TaskIdFilter()
    try:
        # ⚠ mkdir 必须在同一个 try 里（ISS-161）：`RotatingFileHandler(delay=True)`
        # 构造期根本不碰磁盘，所以原先那句写在 try 之外的 mkdir **才是唯一会失败的一步**，
        # 而它没被兜住 —— 全仓 72 个产品文件在模块级 `logger = get_logger()`，
        # AppData 不可写 / 磁盘满 / 权限被改时那就是导入期崩，不是"退化成 stderr"。
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            _LOG_FILE,
            maxBytes=_MAX_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
            delay=True,
        )
        reason = ""
    except OSError as exc:
        handler, reason = _fallback_handler(exc)
    handler.setFormatter(fmt)
    handler.addFilter(task_filter)
    logger.addHandler(handler)
    if reason:
        # 兜底本身也算一次"读不到"，要留痕（同 ISS-059 口径：不许静默降级）
        logger.warning("日志文件不可用，已降级为 %s：%s", type(handler).__name__, reason)
    return logger


def _fallback_handler(exc: OSError) -> tuple[logging.Handler, str]:
    """日志文件建不出来时的退路。

    两级：有可用流就记到流上；windowed 打包下 `sys.stderr` / `sys.stdout` 都可能是
    `None`（ISS-143 实测），此时用 `NullHandler` —— **宁可不记，也不许把启动弄崩**，
    更不许让每次 emit 都抛一次。降级这件事本身由调用方留一条 warning。
    """
    why = f"{type(exc).__name__}: {exc}"
    stream = sys.stderr if sys.stderr is not None else sys.stdout
    if stream is None:
        return logging.NullHandler(), why
    return logging.StreamHandler(stream), why


# --- 日志可见性（C1：设置页原来只有"级别"下拉，用户看不到日志在哪、更看不到内容）------
#
# 为什么这条现在变重要：近几轮的修复全靠"往日志里留一句话"来兑现诚实性
# （ISS-106 的非管理员跳过、ISS-107 的逐项 skipped、ISS-058 那一族的写失败原因）。
# 而应用里**没有任何入口**能读到那些话 ⇒ "记了日志"在用户侧等于没记。
# 所以下面这几个函数是那些承诺的执行面，不是锦上添花。


def log_dir() -> Path:
    """日志目录（公开取值口，别让调用方去摸 `_LOG_DIR` 私有名）。"""
    return _LOG_DIR


def log_file() -> Path:
    """当前日志文件路径。"""
    return _LOG_FILE


#: 一次最多回读多少字节。日志是 2MB×(1+3) 轮转，全量读进 UI 既慢又没必要。
TAIL_READ_BYTES = 256 * 1024

_LEVEL_RE = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_LEVEL_ORDER = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def tail_lines(data: bytes, max_lines: int) -> list[str]:
    """纯函数：从字节里取**最后** ``max_lines`` 行。

    单独抽出来只为一件事：这条逻辑（末尾没有换行符时别多吐一个空行、
    ``max_lines`` 边界、解码不许因坏字节整批失败）用真字节就能钉死，
    不需要造文件、也不需要 Qt。
    """
    if not data or max_lines <= 0:
        return []
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()          # 正常的行尾换行不算一行
    keep = lines[-max_lines:]
    return [ln.decode("utf-8", errors="replace") for ln in keep]


def at_least(lines: list[str], level: str) -> list[str]:
    """纯函数：只留级别 >= ``level`` 的行；行里认不出级别的**保留**（多半是续行）。"""
    want = _LEVEL_ORDER.index(level) if level in _LEVEL_ORDER else 0
    out = []
    for ln in lines:
        m = _LEVEL_RE.search(ln)
        if not m:
            out.append(ln)
            continue
        if _LEVEL_ORDER.index(m.group(1)) >= want:
            out.append(ln)
    return out


def read_tail(max_lines: int = 400, level: str | None = None) -> tuple[list[str], dict]:
    """回读日志尾部（可选按级别过滤），并如实报告**读到了什么、丢了什么**。

    返回的统计里 ``exists`` / ``read_bytes`` / ``truncated`` 三项是判据的一部分：
    界面要说"这是最后 N 行"，就得知道文件到底存不存在、是不是只读到了尾部一段。
    读不到时不抛异常 —— 返回空列表 + 原因，由界面如实显示。
    """
    stats = {"exists": False, "read_bytes": 0, "total": 0,
             "shown": 0, "dropped_by_level": 0, "truncated": False, "error": ""}
    try:
        if not _LOG_FILE.is_file():
            stats["error"] = "日志文件还不存在（本工具还没写过日志）"
            return [], stats
        size = _LOG_FILE.stat().st_size
        with open(_LOG_FILE, "rb") as fh:
            if size > TAIL_READ_BYTES:
                fh.seek(size - TAIL_READ_BYTES)
                fh.readline()          # 丢掉可能被切开的半行
                stats["truncated"] = True
            data = fh.read()
    except OSError as exc:
        stats["error"] = f"读不了日志文件：{type(exc).__name__}: {exc}"
        return [], stats

    stats["exists"] = True
    stats["read_bytes"] = len(data)
    lines = tail_lines(data, max_lines)
    stats["total"] = len(lines)
    if level:
        kept = at_least(lines, level)
        stats["dropped_by_level"] = len(lines) - len(kept)
        lines = kept
    stats["shown"] = len(lines)
    return lines, stats
