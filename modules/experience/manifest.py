"""experience 功能声明（v2.2 并入「系统与去臃肿」中心页签，不再单列导航页）。"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="experience",
    writes_system=False,
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=False,
    backup_kind="none",)
