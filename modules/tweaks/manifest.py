"""tweaks 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="系统与去臃肿",
    subtitle="开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 服务安全",
    icon="tweaks",
    module="..modules.tweaks.panel",
    cls="TweaksPanel",
    keywords=(
    '注册表',
    '去臃肿',
    'debloat',
    'copilot',
    'recall',
    '内存',
    '启动项',
    '右键菜单',
    'autoruns',
    '服务',
    '遥测',
    '隐私',
    '外设',
    '键鼠',
    '桌面',
    'defender',
    'appx',
    'edge',
    'win32',
    '清理缓存',
    'vbs',
    '更新',
    '暂停更新',
    'windows update',
    '内存完整性',
    '凭据防护',
    '安全',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="tweaks",
    writes_system=True,
    deletes_files=True,
    requires_admin=True,
    uses_external_commands=True,
    backup_kind="disk",
    operations=('win32sched.apply:', 'win32sched.restore'),
    notes="本包含两处写面：注册表优化（win32sched 等）与服务启动类型"
          "（services.py 经 sc config，命令式写）。win32sched 的预设应用与恢复操作"
          "在导入期登记进 F6 注册表；服务组与网络/电源族是构建期工厂，不常驻。")
