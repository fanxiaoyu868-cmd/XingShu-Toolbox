"""sched 的功能声明（**不再是导航页**）。

v1.7 架构重构：原独立页面「应用调度」并入「核心调度台」(corex) 作为「进程绑核与规则」标签页，
将 V1-V9 智能调度、保留域与进程精细绑核统一至同一页。保留 SERVICE 声明描述写面与备份契约。
"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="sched",
    writes_system=True,
    deletes_files=False,
    requires_admin=True,
    uses_external_commands=False,
    backup_kind="disk",)
