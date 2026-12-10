"""「系统安全」tab：挂载 ``SystemSecurityPanel(embedded=True)``。"""
from __future__ import annotations

from PySide6.QtWidgets import QWidget


def build_security_tab() -> QWidget:
    """构造系统安全面板（原独立一级页，v1.2.19 并入本页，保留原面板逻辑）。"""
    # 延迟导入：避免 modules.system ↔ modules.tweaks 的包级循环依赖风险
    from ...system.panel import SystemSecurityPanel

    return SystemSecurityPanel(embedded=True)
