"""network 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="网络加速",
    subtitle="DNS · TCP · 网卡 · QoS",
    icon="network",
    module="..modules.network.panel",
    cls="NetworkPanel",
    keywords=(
    'dns',
    'tcp',
    'hosts',
    'qos',
    '代理',
    'mtu',
    '网卡',
    '加速',
    '延迟',
    'hypomux',
    '聚合',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="network",
    writes_system=True,
    deletes_files=True,
    requires_admin=True,
    uses_external_commands=True,
    backup_kind="disk",
    notes="注册表开关族走 F6 构建期工厂（optimizer.build_network_registry_operation + "
          "run_network_registry_operation），**不常驻操作注册表**。")
