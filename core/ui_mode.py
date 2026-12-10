# -*- coding: utf-8 -*-
"""界面密度模式：精简模式下**只隐藏专家标签**，不删任何能力。

为什么单独一层而不塞进 `core/config.py`：本仓的「死开关」门禁
（`tests/test_game_optimize_boot.py`）要求设置页写的每个键都有**配置层之外**的消费方 ——
把读取逻辑放在这里，它就是那个消费方；顺带也让 config 不必知道 UI 的事。

`CHUDONG_SIMPLE_MODE=0/1` 强制覆盖：几何门禁与 walk_pages 要按**全量界面**测量，
否则被藏起来的标签会从覆盖面里静默消失（"门禁绿" ≠ "门禁量了"）。
"""
from __future__ import annotations

import os

from .config import get


def simple_mode() -> bool:
    forced = os.environ.get("CHUDONG_SIMPLE_MODE")
    if forced is not None:
        return forced.strip() not in ("0", "false", "False", "")
    return bool(get("simple_mode", True))
