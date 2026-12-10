"""快照读写：应用前落盘设置旧值，供精确还原（原样搬移）。"""
from __future__ import annotations

from ....core import paths
import os
import re
from datetime import datetime


def snapshot_dir() -> str:
    """驱动设置快照的默认存放目录（用户级，写入安全）。"""
    return paths.app_data_path("drs_snapshots")


def _safe_name(text: str) -> str:
    """把任意名称转成可作目录/文件名的安全串。"""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", text or "").strip() or "unnamed"
    return cleaned[:64]


def _write_snapshot(payload: dict, directory: str) -> str:
    """把快照写入 ``directory/<profile>/<时间戳>.json``，返回路径。

    文件名唯一性参考 hosts_opt：datetime 微秒时间戳 + ``_001`` 序号兜底，
    避免秒级 ``time.strftime`` 在同一秒内多次写入时互相覆盖。
    写入走 ``core.jsonstore`` 原子替换，避免崩溃半截毁掉唯一还原点。
    """
    from ....core.jsonstore import save_json

    target = os.path.join(directory, _safe_name(payload.get("profile", "")))
    os.makedirs(target, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = os.path.join(target, f"snapshot_{stamp}.json")
    seq = 1
    while os.path.exists(path):
        path = os.path.join(target, f"snapshot_{stamp}_{seq:03d}.json")
        seq += 1
    save_json(path, payload)
    return path


def latest_snapshot(profile: str, directory: str | None = None) -> str:
    """返回指定 profile 的最新快照路径（无快照返回空串）。

    :param profile: profile 名称，用于定位子目录
    :param directory: 快照根目录，默认 :func:`snapshot_dir`
    """
    base = os.path.join(directory or snapshot_dir(), _safe_name(profile))
    if not os.path.isdir(base):
        return ""
    files = sorted(
        (f for f in os.listdir(base) if f.startswith("snapshot_") and f.endswith(".json")),
        reverse=True,
    )
    return os.path.join(base, files[0]) if files else ""
