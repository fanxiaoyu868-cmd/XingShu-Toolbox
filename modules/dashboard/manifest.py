"""dashboard 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="首页总览",
    subtitle="硬件信息 · 环境摘要",
    icon="dashboard",
    module="..modules.dashboard.panel",
    cls="DashboardPanel",
    keywords=(
    'gpu',
    '显卡',
    '温度',
    '监控',
    '导出',
    '报告',
    '刷新',
    '硬件',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="dashboard",
    writes_system=False,
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=True,
    backup_kind="none",)
