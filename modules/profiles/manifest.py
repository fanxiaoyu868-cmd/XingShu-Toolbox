"""配置档 模块的自描述声明（三期 manifest 统一）。

每条字段都有机器判据（tests/verify_service_manifest.py），声明与代码不一致就红。
只准放声明数据：**禁止 import panel 或 PySide6**（启动期导入契约，同 PAGE）。
"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="profiles",
    writes_system=False,
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=False,
    backup_kind="none",
    orchestrates=('audio', 'desktop', 'peripheral', 'privacy', 'tasks', 'tweaks'),)
