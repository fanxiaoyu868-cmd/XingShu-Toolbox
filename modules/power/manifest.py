"""power 页面声明（F1 注册表的数据源）。

由 core/app.py 原有字面量经 AST 再生成（不手抄）；tests/test_framework.py 用 AST
比对锁定等价。只准放声明数据：**禁止 import panel 或 PySide6** —— registry 在启动期
导入本文件，真面板要留到首次切页才导入（见 framework/descriptor.py 懒加载契约）。
"""
from ...core.framework.descriptor import PageDescriptor

PAGE = PageDescriptor(
    title="电源与调度",
    subtitle="电源方案 · CoreX 智能调度 · MSI 中断与进程锁",
    icon="power",
    module="..modules.power.panel",
    cls="PowerPanel",
    keywords=(
    '电源',
    'pow',
    '频率',
    '计划',
    '锁',
    '防漂移',
    '电池',
    'corex',
    '调度',
    '绑核',
    '大小核',
    'msi',
    '中断',),
)


# --- 服务型声明（三期 manifest 统一，与上方的 PAGE 并存）---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="power",
    writes_system=True,
    deletes_files=False,
    requires_admin=True,
    uses_external_commands=True,
    backup_kind="disk",
    operations=("power.unlock_hidden_settings.decl", "power.restore_hidden_settings.decl"),
    notes="隐藏电源项解锁的执行入口走 F6 构建期工厂（unlock.build_unlock_operation + "
          "run_unlock_operation），真实步骤随本机枚举项变化、**不进注册表**；"
          "C3 另登记两份模板声明（*.decl）供机器点检，未接任何执行入口。")
