"""原子 JSON 读写工具。

各模块备份/状态文件统一走本模块：先写临时文件再 ``os.replace``，
避免崩溃/断电把备份写成半截 JSON 后被静默当成「无备份」。

性能约定（feat/perf）：
* UI 频繁 list（audit / scheduler / profiles）用 :func:`load_json_cached`
  读盘，默认 TTL :data:`JSON_CACHE_TTL_S`（1.5s），避免每帧/每 tick 重读。
* **写路径仍是原子写**（临时文件 + ``os.replace``），写后立刻失效缓存。
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from typing import Any

_MISSING = object()

#: UI 频繁读盘的轻量 TTL（秒）。写路径会立刻失效对应缓存条目。
JSON_CACHE_TTL_S = 1.5

#: path -> {"ts": monotonic, "mtime": float|None, "data": Any}
_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()


def _cache_key(path: str) -> str:
    try:
        return os.path.abspath(path)
    except (OSError, ValueError):
        return str(path)


def clear_json_cache(path: str | None = None) -> None:
    """失效 TTL 缓存。``path=None`` 清空全部。"""
    if path is None:
        with _cache_lock:
            _cache.clear()
        return
    with _cache_lock:
        _cache.pop(_cache_key(path), None)


def load_json(path: str, default: Any = _MISSING) -> Any:
    """读 JSON；文件不存在或损坏时返回 ``default``。

    未传 ``default`` 时默认 ``{}``；显式传 ``default=None`` 返回 ``None``
    （调用方可据此区分「无文件」与「空对象」）。
    """
    if default is _MISSING:
        default = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def load_json_cached(
    path: str,
    default: Any = _MISSING,
    *,
    ttl_s: float = JSON_CACHE_TTL_S,
) -> Any:
    """带轻量 TTL 的 :func:`load_json`。

    * TTL 窗口内且文件 mtime 未变 → 直接返回缓存，不触盘。
    * mtime 变化（外部写入）或 TTL 过期 → 重新读盘。
    * 本模块 :func:`save_json` / :func:`save_json_safe` 写成功后立刻失效缓存。

    ⚠ **交出去的永远是副本，不是缓存里那个对象**：JSON 数据是纯 dict/list/标量，
    直接返回引用会让调用方的就地修改污染缓存 —— 于是"内存里已经改了"而盘上没改，
    TTL 窗口内所有后续读取者都拿到被改脏的数据（与 ISS-058/059 同族：说的比做的强）。
    副本用 JSON 往返而不是 :func:`copy.deepcopy`：JSON 值本来就只能由可序列化类型组成，
    往返后必然与原数据相等，又不会像 deepcopy 那样对未知容器类型抛意外异常。
    """
    if default is _MISSING:
        default = {}
    key = _cache_key(path)
    try:
        mtime: float | None = os.path.getmtime(path)
    except OSError:
        mtime = None
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None \
                and hit.get("mtime") == mtime and (now - hit.get("ts", 0.0)) < ttl_s:
            return _clone(hit.get("data"))
    data = load_json(path, default=default)
    with _cache_lock:
        _cache[key] = {"ts": now, "mtime": mtime, "data": _clone(data)}
    return data


def _clone(value: Any) -> Any:
    """JSON 值的独立副本（不可序列化或已是标量时原样返回）。"""
    if isinstance(value, (dict, list)):
        try:
            return json.loads(json.dumps(value, ensure_ascii=False))
        except (TypeError, ValueError):
            return value
    return value


def save_json(path: str, data: Any, *, indent: int | None = 2) -> None:
    """原子写 JSON：同目录临时文件 + ``os.replace``。写后失效 TTL 缓存。"""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=".tmp-", suffix=".json", dir=directory or "."
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        clear_json_cache(path)
    except Exception:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)
        raise


def save_json_safe(path: str, data: Any, *, indent: int | None = 2, logger=None) -> bool:
    """``save_json`` 包装：**任何失败都只返回 False，不向外抛**。

    原先只捕 ``OSError``，而 :func:`save_json` 实际上还会抛别的东西，实测两条：
    数据里有不可序列化对象 → ``TypeError``；值里有落单代理字符 → ``UnicodeEncodeError``。
    两者都从 ``except OSError`` 的缝隙里穿出去，而调用方（多个是 GUI 线程里的槽函数）
    按 docstring「失败记日志并返回 False，不抛」在写 —— 那就是**承诺比实现强**
    （ISS-052/099 同一族），症状是点一下按钮整个界面报错而备份其实没写成。

    这里刻意把异常类型写进日志而不是只说"失败"：序列化错误是调用方的数据 bug，
    和磁盘错误必须能区分开。严格版 :func:`save_json` 的行为**没有变** —— 它照旧抛，
    需要"未备份就拒写"的调用方（F2 那批）仍然拿得到异常。

    取默认日志器放在函数开头而不是 `except` 里面：R3 判据要求"宽捕获之后 5 行内有出口"，
    嵌在兜底分支里的 `logger.warning` 落在窗口外，等于写了一个门禁看不见的出口。
    """
    if logger is None:
        try:
            from .log import get_logger
            logger = get_logger()
        except Exception:  # noqa: BLE001 — 兜底：出口本身就是日志器，取不到它时无处可记
            logger = None
    try:
        save_json(path, data, indent=indent)
        return True
    except Exception as exc:  # noqa: BLE001 — 本函数的契约就是「不抛」，但必须留痕
        if logger is not None:
            logger.warning("save json failed (%s): %s: %s", path, type(exc).__name__, exc)
        return False
