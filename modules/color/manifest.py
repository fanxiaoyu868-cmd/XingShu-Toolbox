"""color 的功能声明（**不再是导航页**）。

v1.7 架构重构：原独立页面「显卡色彩」并入「显卡与游戏优化」(dlss) 作为第 4 个标签页，
消除显卡/显示条目的侧栏分散。保留 SERVICE 声明以完整描述模块契约。
"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="color",
    writes_system=False,
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=False,
    backup_kind="none",)
