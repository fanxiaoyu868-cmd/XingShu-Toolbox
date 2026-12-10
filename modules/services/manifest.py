"""services 功能声明（v2.2 并入「系统与去臃肿」中心页签，不再单列导航页）。"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="services",
    writes_system=False,        # 自身不写：写操作统一委托 tweaks.services 后端
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=False,
    backup_kind="none",
    orchestrates=("tweaks",),
    notes="服务优化引擎在 modules/tweaks/services.py（sc config 写面与其备份凭据"
          "登记在 tweaks 模块的声明里）；本模块是独立服务管理面板。")
