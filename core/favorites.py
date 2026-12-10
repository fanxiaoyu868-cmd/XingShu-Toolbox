# -*- coding: utf-8 -*-
r"""收藏标题的迁移与有效性过滤（页面合并/改名后不丢用户收藏）。

`descriptor.py:25-26` 早就写明「改 title 等于改用户已存的收藏键，需一并考虑迁移」，
但 ISS-196 把「后台与遥测」并入「系统优化」时只搬了搜索词，没搬收藏：
`core/app.py` 以前用 ``if t in valid_titles`` 静默丢弃旧标题 ⇒ 升级后用户收藏
凭空少一项，还得自己重新收藏一次。

本模块是**无 Qt 纯函数**：规则可独立测试，面板/窗口只负责接线与写回。
"""
from __future__ import annotations

__all__ = ["LEGACY_TITLE_MAP", "migrate_favorites"]

#: 历史页标题 → 现在承载该能力的页标题。
#: 与 ``tests/test_framework.py::REMOVED_PAGES_AFTER_20261004`` 一一对应；
#: ``tests/test_favorites.py`` 会读那份清单做反向锁 —— 将来再删页却忘登记迁移会红。
LEGACY_TITLE_MAP: dict[str, str] = {
    "显卡色彩": "显卡与游戏",
    "显卡与游戏优化": "显卡与游戏",
    "应用调度": "电源与调度",
    "核心调度台": "电源与调度",
    "电源方案": "电源与调度",
    "体验微调": "系统与去臃肿",
    "系统优化": "系统与去臃肿",
    "系统服务": "系统与去臃肿",
    "后台与遥测": "系统与去臃肿",
    "系统清理": "清理与大文件",
    "反馈与报告": "设置与装机",
    "逆向工具箱": "设置与装机",
    "设置": "设置与装机",
}


def migrate_favorites(titles: list[str],
                      valid_titles: set[str] | list[str] | tuple[str, ...]
                      ) -> tuple[list[str], list[str]]:
    """把旧收藏标题迁移到现存页，返回 ``(迁移后的列表, 迁移说明)``。

    规则（按序）：

    1. 命中 ``LEGACY_TITLE_MAP`` 的旧标题换成新标题，并记一条说明；
    2. 目标必须仍在 ``valid_titles`` 里 —— 映射绝不制造死按钮；
    3. 无映射且已失效的标题沿用旧行为丢弃（防点了无反应）；
    4. 去重保序：映射可能与用户已有的新标题撞车，不能出现两个同名快捷入口。
    """
    valid = set(valid_titles)
    out: list[str] = []
    notes: list[str] = []
    for title in titles:
        target = LEGACY_TITLE_MAP.get(title, title)
        if target not in valid:
            continue
        if target != title:
            note = f"{title} → {target}"
            if note not in notes:
                notes.append(note)
        if target not in out:
            out.append(target)
    return out, notes
