"""feedback 的功能声明（**不再是导航页**）。

v1.7 架构重构：原独立页面「反馈与报告」并入「设置」(settings) 页签，
使反馈、排障包导出与系统设置位于同一控制中心。保留 SERVICE 声明描述契约。
"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="feedback",
    writes_system=False,
    deletes_files=True,
    requires_admin=False,
    uses_external_commands=False,
    backup_kind="none",)
