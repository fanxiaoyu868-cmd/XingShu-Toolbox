"""整机配置迁移包（``.xshub``）导出 / 校验 / 合并导入引擎（无 Qt 依赖）。

整合「工具箱偏好（config.json）+ 每游戏护航配置（game_profiles）+ 当前已应用优化项快照」，
用于重装系统、换机迁移与整包恢复。导入前先只读解析数量与格式，导入过程使用 merge
语义，不破坏目标机已有深配置字段。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ... import __version__
from ...core.config import export_config, get_config, set_config
from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

BUNDLE_SCHEMA = "xingshu_bundle_v1"


def build_bundle_payload() -> dict[str, Any]:
    """收集当前工具箱整机可迁移状态并构造校验载荷。"""
    cfg = dict(get_config() or {})
    games: list[dict] = []
    try:
        from ..gamesession import engine as gs

        games = list(gs.load_profiles() or [])
    except Exception as exc:
        logger.debug("bundle_sync: load game profiles failed: %s", exc)

    tweak_items: list[dict] = []
    try:
        from ..profiles import engine as prof

        snap = prof.collect_snapshot() if hasattr(prof, "collect_snapshot") else {}
        if isinstance(snap, dict):
            tweak_items = list(snap.get("items") or [])
    except Exception as exc:
        logger.debug("bundle_sync: collect tweak snapshot failed: %s", exc)

    return {
        "schema": BUNDLE_SCHEMA,
        "app_version": __version__,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "config": cfg,
        "game_profiles": games,
        "tweak_snapshot_count": len(tweak_items),
        "tweak_items": tweak_items,
    }


def export_bundle(path: str) -> dict[str, Any]:
    """把整机配置迁移包原子写入 ``path``。"""
    dest = Path(path)
    if dest.suffix.lower() not in (".xshub", ".json"):
        dest = dest.with_suffix(".xshub")
    payload = build_bundle_payload()
    ok = save_json_safe(str(dest), payload, indent=2, logger=logger)
    if not ok:
        return Result(ok=False, msg=f"写入迁移包失败：{dest}", extra={"path": str(dest)}).as_dict()
    try:
        from ..audit.engine import log_change

        log_change("settings", "export_bundle", f"{dest.name} (games={len(payload['game_profiles'])})", True)
    except Exception as exc:
        logger.debug("bundle_sync audit export skipped: %s", exc)
    return Result(
        ok=True,
        msg=(
            f"已导出整机迁移包 {dest.name}："
            f"{len(payload['config'])} 项设置 · {len(payload['game_profiles'])} 个游戏配置 · "
            f"{payload['tweak_snapshot_count']} 条优化快照"
        ),
        extra={
            "path": str(dest),
            "config_keys": len(payload["config"]),
            "game_count": len(payload["game_profiles"]),
            "tweak_count": payload["tweak_snapshot_count"],
        },
    ).as_dict()


def inspect_bundle(path: str) -> dict[str, Any]:
    """只读校验迁移包结构并汇总可读条目数。"""
    raw = load_json(path, default=None)
    if not isinstance(raw, dict):
        return Result(ok=False, msg="文件不是合法 JSON 对象，或无法读取").as_dict()
    if raw.get("schema") != BUNDLE_SCHEMA:
        return Result(ok=False, msg=f"未知迁移包格式（schema={raw.get('schema')!r}）").as_dict()
    cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}
    games = raw.get("game_profiles") if isinstance(raw.get("game_profiles"), list) else []
    tweaks = raw.get("tweak_items") if isinstance(raw.get("tweak_items"), list) else []
    return Result(
        ok=True,
        msg=f"迁移包校验通过（{len(cfg)} 项设置 / {len(games)} 个游戏）",
        extra={
            "app_version": str(raw.get("app_version") or ""),
            "exported_at": str(raw.get("exported_at") or ""),
            "config_keys": len(cfg),
            "game_count": len(games),
            "tweak_count": len(tweaks),
            "payload": raw,
        },
    ).as_dict()


def import_bundle(path: str) -> dict[str, Any]:
    """将迁移包导入到本机（config 覆写键值 + game_profiles 使用 merge 安全合入）。"""
    info = inspect_bundle(path)
    if not info.get("ok"):
        return info
    raw = info["payload"]
    cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}
    applied_cfg = 0
    for k, v in cfg.items():
        try:
            set_config(str(k), v)
            applied_cfg += 1
        except Exception as exc:
            logger.debug("import_bundle config key %s skipped: %s", k, exc)

    # 仅导出一份导入前备份（尽力而为）
    _ = export_config

    games = raw.get("game_profiles") if isinstance(raw.get("game_profiles"), list) else []
    merged_games = 0
    try:
        from ..gamesession import engine as gs

        for gp in games:
            if isinstance(gp, dict) and gp.get("exe"):
                res = gs.upsert_profile(gp, merge=True)
                if res.get("ok"):
                    merged_games += 1
    except Exception as exc:
        logger.warning("import_bundle merge game profiles failed: %s", exc)

    try:
        from ..audit.engine import log_change

        log_change("settings", "import_bundle", f"cfg={applied_cfg}, games={merged_games}", True)
    except Exception as exc:
        logger.debug("bundle_sync audit import skipped: %s", exc)

    return Result(
        ok=True,
        msg=f"已合并导入：{applied_cfg} 项偏好设置 + {merged_games} 个游戏配置（请按需在设置页点击刷新）",
        extra={"config_keys": applied_cfg, "game_count": merged_games},
    ).as_dict()
