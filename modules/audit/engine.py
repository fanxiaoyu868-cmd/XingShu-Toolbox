"""变更审计时间线（T91）。

追加写入 ``%LOCALAPPDATA%\\烬工具箱\\change_audit.jsonl``（每行一条 JSON）。
**与备份 store 不混用**——审计只读追加，不参与系统还原；备份仍走
``core/backup_store`` / 各模块自身备份文件。

公开 API：
* :func:`log_change` — 原子 append 一条
* :func:`list_changes` — 最近 N 条（新→旧）
* :func:`export_changes` — 导出 txt / json
"""
from __future__ import annotations

from ...core import paths
import json
import time
from datetime import datetime
from pathlib import Path

from ...core.log import get_logger

logger = get_logger()

#: 项目数据目录约定（与 feedback / gamesession 等一致）
_DATA_DIR = paths.app_data_dir()
_AUDIT_FILE = "change_audit.jsonl"

#: list/export 读盘 TTL（秒）：设置页刷新审计时避免 UI 频繁整文件重读。
_AUDIT_TTL_S = 1.5
#: path -> (ts_monotonic, list[dict] 时间正序)
_read_cache: dict[str, tuple[float, list[dict]]] = {}


def audit_path() -> Path:
    """审计文件完整路径（JSONL）。"""
    return Path(_DATA_DIR) / _AUDIT_FILE


def _clear_read_cache(path: Path | None = None) -> None:
    key = str(path) if path is not None else str(audit_path())
    _read_cache.pop(key, None)


def log_change(
    category: str,
    action: str,
    detail: str = "",
    ok: bool = True,
) -> bool:
    """追加一条变更审计。失败记日志并返回 False，**不抛**。

    写入用「一次 append 一行」——JSONL 对并发/崩溃的容忍优于整文件重写；
    读取侧跳过损坏行，避免单条坏数据拖垮整条时间线。
    """
    entry = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "category": str(category or ""),
        "action": str(action or ""),
        "detail": str(detail or ""),
        "ok": bool(ok),
    }
    p = audit_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _clear_read_cache(p)
        return True
    except OSError as exc:
        logger.warning("audit log_change failed (%s): %s", p, exc)
        return False


def _read_all() -> list[dict]:
    """读全部审计条目，**时间正序**（旧→新）；损坏行跳过。

    轻量 TTL 缓存（1.5s）：设置页/审计 UI 连续 list 不必每次重读整文件；
    ``log_change`` 追加后立刻失效。
    """
    p = audit_path()
    key = str(p)
    now = time.monotonic()
    hit = _read_cache.get(key)
    if hit is not None and (now - hit[0]) < _AUDIT_TTL_S:
        return hit[1]
    if not p.exists():
        out: list[dict] = []
        _read_cache[key] = (now, out)
        return out
    out = []
    try:
        with open(p, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError as exc:
        logger.warning("audit read failed (%s): %s", p, exc)
        out = []
    _read_cache[key] = (time.monotonic(), out)
    return out


def list_changes(limit: int = 200) -> list[dict]:
    """返回最近 ``limit`` 条，**新→旧**。``limit<=0`` 表示全部。"""
    items = _read_all()
    if limit and limit > 0:
        items = items[-limit:]
    return list(reversed(items))


def export_changes(path: str, fmt: str | None = None) -> dict:
    """导出审计到 ``path``。

    ``fmt``：``"json"`` / ``"txt"``；省略时按扩展名推断（默认 txt）。
    返回 ``{ok, msg, count, path}``。
    """
    if not path or not str(path).strip():
        return {"ok": False, "msg": "导出路径为空", "count": 0, "path": ""}
    path = str(path).strip()
    items = _read_all()  # 导出用时间正序
    low = (fmt or "").strip().lower()
    if not low:
        low = "json" if path.lower().endswith(".json") else "txt"
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if low == "json":
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(items, fh, ensure_ascii=False, indent=2)
        else:
            with open(path, "w", encoding="utf-8") as fh:
                if not items:
                    fh.write("（暂无变更审计记录）\n")
                for it in items:
                    mark = "OK" if it.get("ok", True) else "FAIL"
                    fh.write(
                        f"{it.get('ts', '')} [{mark}] "
                        f"{it.get('category', '')}/{it.get('action', '')} — "
                        f"{it.get('detail', '')}\n"
                    )
        return {
            "ok": True,
            "msg": f"已导出 {len(items)} 条审计记录",
            "count": len(items),
            "path": path,
        }
    except OSError as exc:
        return {"ok": False, "msg": f"导出失败：{exc}", "count": 0, "path": path}


def format_line(item: dict) -> str:
    """单条审计的人类可读一行（设置页列表用）。"""
    mark = "✓" if item.get("ok", True) else "✗"
    return (
        f"{item.get('ts', '')} {mark} "
        f"{item.get('category', '')}/{item.get('action', '')} — "
        f"{item.get('detail', '')}"
    )
