"""新核心框架（F1-F6）。

导出面只覆盖 F1（描述符/注册表）与 F2（事务层）；F3-F6 按子模块取用
（`from .framework import capability / lifecycle / bootstrap / cli / operation`）。

与旧 `core/` 基础件并存：本包只**新增**结构与协议，不复制既有实现
（原子写仍用 `core/jsonstore`、子进程仍用 `core/subproc`、确认弹窗仍用 `core/ui`）。
"""
from .descriptor import (
    RISK_HIGH,
    RISK_LEVELS,
    RISK_MEDIUM,
    RISK_SAFE,
    NavGroup,
    PageDescriptor,
)
from .registry import (
    GROUPS,
    NAV_LAYOUT,
    descriptors,
    nav_groups,
    page_by_id,
    page_count,
    page_specs,
    search_extra,
)
from .write_txn import StepOutcome, TxnResult, WriteTxn

__all__ = [
    "RISK_SAFE", "RISK_MEDIUM", "RISK_HIGH", "RISK_LEVELS",
    "NavGroup", "PageDescriptor",
    "GROUPS", "NAV_LAYOUT",
    "descriptors", "nav_groups", "page_by_id", "page_count",
    "page_specs", "search_extra",
    "WriteTxn", "TxnResult", "StepOutcome",
]
