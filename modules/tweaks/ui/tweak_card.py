"""系统优化页注册表卡片 —— 兼容再导出（v1.2.31 去重）。

历史上本模块有一份与 ``core.tweak_panel.TweakCard`` **近乎逐字重复**的平行实现，
唯一差异只有两处：

* ``update_state`` 入参：本页传整表 ``dict``（按 ``tweak.id`` 取 state），core 版传 ``str``；
* 错误回调名：本页为 ``_on_worker_error``，core 版为 ``_on_error``。

v1.2.31 已把这两点收敛进 core 基类（``update_state`` 同时接受 str/dict，
错误回调自动在两种命名间选择），因此本模块只保留**再导出**，不再持有实现。

> 注意：请勿在此重新复制卡片实现——所有交互（风险徽标、in-flight 互斥、
> 管理员校验、error 接线）都以 ``core/tweak_panel.TweakCard`` 为唯一来源。
"""
from __future__ import annotations

from ....core.tweak_panel import TweakCard  # noqa: F401 - 兼容再导出

__all__ = ["TweakCard"]
