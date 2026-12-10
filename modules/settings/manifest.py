"""settings 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="设置与装机",
    subtitle="WinGet 装机运行库 · 外观与行为 · 备份与整机迁移",
    icon="settings",
    module="..modules.settings.panel",
    cls="SettingsPanel",
    keywords=(
    '装机',
    'winget',
    '运行库',
    'vc++',
    'directx',
    '.net',
    '主题',
    '日志',
    '备份',
    '还原点',
    '自启动',
    '托盘',
    '重置',
    '反馈',
    '报告',
    '错误',
    '异常',
    '错位',
    'bug',
    '导出',
    '提交',
    'feedback',
    '崩溃',
    'xshub',
    '迁移',
    'pyinstaller',
    'onefile',
    '解包',
    '反编译',
    '重打包',
    'carchive',
    'pyz',
    'pyc',
    'mei',
    'exe',
    '逆向',
    '字节码',
    '拆包',
    '改包',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="settings",
    writes_system=False,
    deletes_files=False,
    requires_admin=False,
    uses_external_commands=True,
    backup_kind="none",)
