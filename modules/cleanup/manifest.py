"""cleanup 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="清理与大文件",
    subtitle="安全清理缓存 · C盘大文件透视 · ACE 清理",
    icon="cleanup",
    module="..modules.cleanup.panel",
    cls="CleanupPanel",
    keywords=(
    '清理',
    '临时',
    'winsxs',
    '回收站',
    '垃圾',
    '大文件',
    'c盘',
    '磁盘占用',
    'wiztree',
    'windows.old',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="cleanup",
    writes_system=False,
    deletes_files=True,
    requires_admin=True,
    uses_external_commands=True,
    backup_kind="none",)
