# -*- coding: utf-8 -*-
"""系统与去臃肿页的标签清单：哪个标签算「专家」、精简模式下留哪些。

**纯函数，不 import Qt** —— 可被单测直接锁定。
"""
from __future__ import annotations

#: 显示顺序 = 这个顺序（精简模式只筛掉专家项，不改相对次序）。
#: v2.2 极简侧栏收纳：原「体验微调」「系统服务」「后台与遥测」聚合入本页，
#: 并前置「开箱去臃肿」与升级版「启动与右键」。
TAB_ORDER: tuple[str, ...] = (
    "开箱去臃肿",
    "系统设置",
    "外设与桌面",
    "启动与右键",
    "内存优化",
    "系统安全",
    "服务与遥测",
    "前台窗口调度",
    "应用与防护",
)

#: 专家标签：精简模式下隐藏。
EXPERT_TABS: tuple[str, ...] = ("服务与遥测", "前台窗口调度", "应用与防护")


#: 分组索引（与 ``TAB_ORDER`` 对齐）。
TAB_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("常用优化", ("开箱去臃肿", "系统设置", "外设与桌面", "启动与右键", "内存优化")),
    ("进阶安全", ("系统安全",)),
    ("专家工具", ("服务与遥测", "前台窗口调度", "应用与防护")),
)

#: 精简模式下整组隐藏的组名。
EXPERT_GROUPS: tuple[str, ...] = ("专家工具",)


def visible_tab_labels(simple: bool) -> tuple[str, ...]:
    """按模式给出要显示的标签（顺序稳定，便于断言）。"""
    if not simple:
        return TAB_ORDER
    return tuple(t for t in TAB_ORDER if t not in EXPERT_TABS)


def visible_tab_groups(simple: bool) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """返回 ``(组名, 该组当前可见的原标签)``；空组不返回。"""
    visible = set(visible_tab_labels(simple))
    return tuple((name, tuple(t for t in labels if t in visible))
                 for name, labels in TAB_GROUPS
                 if any(t in visible for t in labels))
