"""页面注册表（F1）：导航、懒加载、全局搜索的**唯一事实源**。

取代 `core/app.py` 里手工对齐的三处结构——`NAV_GROUPS`（分组与副标题/图标）、
`_page_specs`（模块路径与类名）、`_SEARCH_EXTRA`（搜索别名）。三处顺序必须 1:1
是仓库铁律 2，历史上靠人记 + `TestDocConsistency` 事后兜；这里改为**由一份声明
派生三个视图**，顺序不一致在结构上不再可能。

分组顺序留在本文件（"页面之间怎么排"属应用级决策），各页自身元数据留在
`modules/<包名>/manifest.py`（"这一页是什么"属模块级）。
"""
from __future__ import annotations

import importlib

from .descriptor import NavGroup, PageDescriptor

#: 导航顺序 = 页面索引顺序 = 收藏/搜索遍历顺序。页面标识即 `modules/<id>/manifest.py`
#: 的包名；改这一行的顺序会改变导航索引，需同步自检期望值 `built=N`。
#:
#: 2026-10-09 重排（ISS-136）。三条规则，都是旧布局实际让人找不到东西的地方：
#: ① 组名之间不重叠语义 —— 旧布局三个组都叫「…优化」，而组「系统优化」与页
#:    「系统优化」**逐字相同**，侧栏上会渲染成「系统优化 ▸ 系统优化」两行一样的字；
#: ② 每个组都要有标题 —— 旧尾组标题为空，设置/反馈两页在侧栏上没有任何归属；
#: ③ 同一话题的页相邻 —— 两张显卡页原先被「应用调度」隔开。
#: 页的身份（标题/副标题/图标/模块类名）不由这里决定：`tests/test_framework.py`
#: 拿 2026-10-04 的原始字面量做**身份守恒**比对，重排时顺手改页名会被抓。
#:
#: 2026-10-16 第二次切分（ISS-137 第 ② 步）。ISS-136 那三条治的是"名字乱"，
#: 治不了"组的对象和页的对象不是一件事"，本轮按**对象**切：
#: ① 组名所指的东西 = 组内每一页所改的东西。「游戏与显卡」里坐着「应用调度」
#:    与「核心调度台」——两页改的是 CPU，组名却写着显卡；「调度」这个词在界面里
#:    指 4 件不同的事，其中 3 件（进程亲和性、选核、电源方案）其实是同一个对象，
#:    原先散在两个组。现在这三页同组，组名直接叫「算力与调度」。
#: ② 一个组不许只装一页，也不许装到 5 页 —— 旧「工具箱」是单页组（等于没有分组），
#:    旧「系统」是 5 页杂物袋（注册表 / 服务 / 电源 / 磁盘清理 / 隐私，五种对象）。
#:    尾组「工具与偏好」把单页的逆向工具箱与设置/反馈并起来，组数仍是 6，
#:    侧栏高度不变（`verify_ui_geometry` 的侧栏不滚动判据只有 6px 余量）。
#: ③ 组名不与任何页标题逐字相同 —— 新六名对照 15 个页标题逐条复核过。
#: 这些规则每条都在 `tests/test_framework.py::test_nav_layout_invariants` 里有
#: 对应的断言（话题簇同组 / 无单页组 / 每组 ≤4 页），改坏了会红，不靠人记。
#: 副作用如实登记：折叠状态 `nav_collapsed` 按**组名**存，改名等于把该组重新展开一次。
#: 2026-12-10 v2.2 极简 3 组 7 页侧栏：收敛重叠子页，留足呼吸空间并避免导航拥挤。
NAV_LAYOUT: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("总览", ("dashboard",)),
    ("硬件加速", ("dlss", "power", "network")),
    ("系统维护", ("tweaks", "cleanup", "settings")),
)


def _load_page(page_id: str) -> PageDescriptor:
    # 点数是三个：本包是 chudong_toolbox.core.framework，`...` 才回到 chudong_toolbox
    module = importlib.import_module(f"...modules.{page_id}.manifest", __package__)
    page = module.PAGE
    if page.title != page.title.strip() or not page.cls:
        raise ValueError(f"{page_id}.manifest 声明不完整")
    return page


_BY_ID: dict[str, PageDescriptor] = {}
GROUPS: tuple[NavGroup, ...] = ()


def _build() -> None:
    global GROUPS
    groups: list[NavGroup] = []
    for group_title, ids in NAV_LAYOUT:
        pages: list[PageDescriptor] = []
        for pid in ids:
            if pid in _BY_ID:
                raise ValueError(f"页面 id 重复注册：{pid}")
            page = _load_page(pid)
            _BY_ID[pid] = page
            pages.append(page)
        groups.append(NavGroup(group_title, tuple(pages)))
    GROUPS = tuple(groups)


_build()


def page_by_id(page_id: str) -> PageDescriptor:
    return _BY_ID[page_id]


def page_index_by_id(page_id: str) -> int | None:
    """按页面 ID 查找其在 ``QStackedWidget`` 中的索引；未知 ID 返回 None。"""
    target = (page_id or "").strip()
    idx = 0
    for _grp, pids in NAV_LAYOUT:
        for pid in pids:
            if pid == target:
                return idx
            idx += 1
    return None


def descriptors() -> tuple[PageDescriptor, ...]:
    """按导航顺序展平（索引即 `QStackedWidget` 的页号）。"""
    return tuple(p for g in GROUPS for p in g.pages)


# --- 旧结构兼容视图：形状与 core/app.py 原有字面量逐项一致 -------------------


def nav_groups() -> tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...]:
    return tuple(
        (g.title, tuple((p.title, p.subtitle, p.icon) for p in g.pages))
        for g in GROUPS
    )


def page_specs() -> tuple[tuple[str, str], ...]:
    return tuple((p.module, p.cls) for p in descriptors())


def search_extra() -> dict[str, list[str]]:
    return {p.title: list(p.keywords) for p in descriptors()}


def page_count() -> int:
    return len(descriptors())
