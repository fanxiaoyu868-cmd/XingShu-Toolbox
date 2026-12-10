"""显卡 模块的自描述声明（三期 manifest 统一）。

每条字段都有机器判据（tests/verify_service_manifest.py），声明与代码不一致就红。
只准放声明数据：**禁止 import panel 或 PySide6**（启动期导入契约，同 PAGE）。
"""
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="gpu",
    writes_system=True,
    deletes_files=False,
    requires_admin=True,
    uses_external_commands=True,
    backup_kind="module",
    notes="驱动级设置的恢复凭据是自建快照（nvdrs._snapshot 的 snapshot_dir），"
          "不是标准备份原语——所以是 module 档而不是 disk 档。")
