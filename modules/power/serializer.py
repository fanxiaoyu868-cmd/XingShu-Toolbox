"""Persistence for user-defined power plans (JSON import / export)."""
from __future__ import annotations

from ...core import paths
import json

from ...core.log import get_logger
from .profiles import KEYS

logger = get_logger()

_PLAN_PATH = paths.app_data_path("power_plans.json")


def _normalise(raw: dict) -> dict:
    # 防御：外部 JSON 可能含 null / 非对象项（手工编辑或旧版本残留），
    # 直接返回空结构，避免上层 p["name"] 下标崩溃。
    if not isinstance(raw, dict):
        return {"name": "自定义模式", "desc": "", "params": {k: 0 for k in KEYS}}
    params = {k: raw.get(k, 0 if k in ("pcie_aspm", "core_parking") else 0) for k in KEYS}
    return {
        "name": str(raw.get("name", "自定义模式")),
        "desc": str(raw.get("desc", "")),
        "params": params,
    }


def load_plans() -> dict[str, dict]:
    """读用户自定义电源方案。走 jsonstore TTL 缓存（1.5s）。

    电源页刷新/方案列表 UI 会频繁读；写路径 ``save_plans`` 仍原子写并失效。
    文件不存在/损坏回退空表（与旧行为一致，不崩 UI）。
    """
    from ...core.jsonstore import load_json_cached

    data = load_json_cached(_PLAN_PATH, default=None)
    if data is None:
        logger.debug("power plans file not found (first run): %s", _PLAN_PATH)
        return {}
    if not isinstance(data, dict):
        logger.warning("load_plans failed: unexpected type %s", type(data).__name__)
        return {}
    items = data.get("plans", [])
    if not isinstance(items, list):
        return {}
    out: dict[str, dict] = {}
    for x in items:
        p = _normalise(x)
        out[p["name"]] = p
    return out


def save_plans(plans: dict[str, dict]) -> bool:
    from ...core.jsonstore import save_json_safe

    return save_json_safe(_PLAN_PATH, {"plans": list(plans.values())}, logger=logger)


def export_plan(plan: dict, path: str) -> bool:
    from ...core.jsonstore import save_json

    try:
        save_json(path, plan)
        return True
    except OSError:
        return False


def import_plan(path: str) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return _normalise(json.load(f))
    except (OSError, ValueError):
        return None
