"""dlss 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="显卡与游戏",
    subtitle="DLSS · 驱动预设 · 游戏专项 · 色彩",
    icon="dlss",
    module="..modules.dlss.panel",
    cls="DlssPanel",
    keywords=(
    'dlss',
    '驱动',
    'nvidia',
    '预设',
    'dll',
    '恢复',
    '游戏',
    'pso',
    '缓存',
    '着色器',
    '三角洲',
    '伪装',
    '显卡型号',
    'K模型',
    'nip',
    '色彩',
    '颜色',
    'gamma',
    '伽马',
    '亮度',
    '对比度',
    '饱和度',
    '数字振动',
    'vibrance',
    'adl',
    'amd',
    '显示器',
    '色温',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="dlss",
    writes_system=False,
    deletes_files=True,
    requires_admin=True,
    uses_external_commands=False,
    backup_kind="none",)
