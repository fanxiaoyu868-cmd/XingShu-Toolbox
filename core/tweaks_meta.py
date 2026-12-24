# -*- coding: utf-8 -*-
"""声明式优化项补充元数据加载器（base 层，零向上依赖）。

数据文件 ``core/tweaks_meta.json`` 收录高关注/高风险/AI/定时器等优化项的
兼容性影响（Xbox / Store / 反作弊 / HDR / 续航）、保守建议（含 UEFI/HPET）
与精确回滚路径，供 UI「Dry-Run 预览」弹窗展示。
"""
from __future__ import annotations

import json
import os
from functools import lru_cache

_META_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tweaks_meta.json")


@lru_cache(maxsize=1)
def load_all_meta() -> dict[str, dict]:
    """只读加载 ``tweaks_meta.json``；文件缺失或解析异常时返回空字典。"""
    try:
        with open(_META_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict)}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return {}


def get_tweak_meta(tweak_id: str) -> dict:
    """按 ``TweakDef.id`` 取声明式补充元数据（未登记则返回空 dict）。"""
    if not tweak_id:
        return {}
    return dict(load_all_meta().get(tweak_id, {}))
