"""全局命令面板（Ctrl+K）索引与模糊匹配引擎（纯逻辑，无 Qt）。

属于应用层（``core.framework``）：只依赖同层的 ``registry`` 与 ``capability``，
不直接 import 任何 ``modules.*``，不引入 PySide6（可在干净无头子进程中验证）。

把 11 个中心页面、F3 能力注册表（100+ 优化项 / 场景档 / 编排原子）与常用壳级快捷动作
收口为统一的 :class:`PaletteItem` 列表，支持多词过滤与分级排序。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..log import get_logger
from . import capability, registry

logger = get_logger()

KIND_PAGE = "page"
KIND_CAPABILITY = "capability"
KIND_ACTION = "action"

#: 能力 category / id 前缀 → 宿主页面 id（只引用 registry 中存在的页面 id）。
_CATEGORY_TO_PAGE_ID: dict[str, str] = {
    "power": "power",
    "sched": "power",
    "corex": "power",
    "msi": "power",
    "network": "network",
    "tweaks": "tweaks",
    "services": "tweaks",
    "privacy": "tweaks",
    "tasks": "tweaks",
    "backend": "tweaks",
    "audio": "tweaks",
    "desktop": "tweaks",
    "peripheral": "tweaks",
    "experience": "tweaks",
    "debloat": "tweaks",
    "startup": "tweaks",
    "scene": "dashboard",
    "scenes": "dashboard",
    "dashboard": "dashboard",
    "cleanup": "cleanup",
    "space": "cleanup",
    "color": "dlss",
    "dlss": "dlss",
    "gpu": "dlss",
    "settings": "settings",
    "feedback": "settings",
    "winget": "settings",
}

#: 风险常量 → 展示标签（仅用于命令面板副标题提示）。
_RISK_LABEL: dict[str, str] = {
    "safe": "低风险",
    "medium": "中风险",
    "high": "高风险",
}


@dataclass(frozen=True)
class PaletteItem:
    """命令面板中的一条可检索条目。"""

    id: str
    kind: str
    title: str
    subtitle: str
    group: str
    page_index: int | None = None
    keywords: tuple[str, ...] = ()
    risk: str = ""
    action_id: str = ""


def _resolve_page_index(
    cap_id: str,
    category: str,
    id_to_index: dict[str, int],
) -> int | None:
    """将 F3 能力的 category / id 前缀映射到页面索引；找不到返回 None。"""
    cat_key = (category or "").strip().lower()
    pid = _CATEGORY_TO_PAGE_ID.get(cat_key)
    if pid and pid in id_to_index:
        return id_to_index[pid]

    prefix = cap_id.split(".", 1)[0].split(":", 1)[0].strip().lower()
    pid = _CATEGORY_TO_PAGE_ID.get(prefix)
    if pid and pid in id_to_index:
        return id_to_index[pid]

    # 兜底：tweak:<id> 默认归系统优化页
    if cap_id.startswith("tweak:") and "tweaks" in id_to_index:
        return id_to_index["tweaks"]
    return None


def _builtin_actions(id_to_index: dict[str, int]) -> list[PaletteItem]:
    """壳级快捷动作（均只触发既有安全入口，不绕过管理员/确认门）。"""
    return [
        PaletteItem(
            id="action:rollback_center",
            kind=KIND_ACTION,
            title="我的改动：盘点与精准回滚",
            subtitle="查看本工具已生效的可恢复备份条目，并按项安全还原",
            group="快捷动作",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("rollback", "backup", "restore", "回滚", "备份", "撤销", "已改项", "恢复"),
            action_id="rollback_center",
        ),
        PaletteItem(
            id="action:run_diagnose",
            kind=KIND_ACTION,
            title="一键诊断与系统健康体检",
            subtitle="在首页运行只读瓶颈采样与 7 项系统健康探针",
            group="快捷动作",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("diagnose", "health", "诊断", "体检", "健康", "瓶颈"),
            action_id="run_diagnose",
        ),
        PaletteItem(
            id="action:full_verify",
            kind=KIND_ACTION,
            title="全站真伪核验报告",
            subtitle="逐项比对全站注册表多键值与实时内核/服务/定时器状态",
            group="快捷动作",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("verify", "audit", "验真", "真伪", "核验", "巡检"),
            action_id="full_verify",
        ),
        PaletteItem(
            id="action:toggle_simple_mode",
            kind=KIND_ACTION,
            title="切换精简 / 专家界面模式",
            subtitle="精简模式隐藏极客与专家标签，专家模式显示全部工具页",
            group="快捷动作",
            keywords=("simple", "expert", "mode", "精简", "专家", "模式"),
            action_id="toggle_simple_mode",
        ),
        PaletteItem(
            id="action:theme_cycle",
            kind=KIND_ACTION,
            title="切换界面主题模式",
            subtitle="在跟随系统 / 深色 / 浅色 / 定时之间轮换",
            group="快捷动作",
            keywords=("theme", "dark", "light", "主题", "深色", "浅色", "夜间"),
            action_id="theme_cycle",
        ),
        PaletteItem(
            id="action:scene:esports",
            kind=KIND_ACTION,
            title="切换场景：极致竞技档",
            subtitle="打开预演对比（高性能电源 + 前台调度 + 网络加速）并自动建快照",
            group="场景引擎",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("scene", "esports", "gaming", "竞技", "游戏模式", "场景"),
            action_id="scene:esports",
        ),
        PaletteItem(
            id="action:scene:unbox",
            kind=KIND_ACTION,
            title="切换场景：新机开箱推荐",
            subtitle="打开预演对比（电源 + 安全隐私推荐 + 体验基础优化）",
            group="场景引擎",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("scene", "unbox", "newpc", "开箱", "装机", "推荐"),
            action_id="scene:unbox",
        ),
        PaletteItem(
            id="action:scene:meeting",
            kind=KIND_ACTION,
            title="切换场景：创作办公档",
            subtitle="打开预演对比（均衡响应 + 保留 CPU 活跃 + 不动网卡）",
            group="场景引擎",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("scene", "meeting", "work", "办公", "会议", "创作"),
            action_id="scene:meeting",
        ),
        PaletteItem(
            id="action:scene:silent",
            kind=KIND_ACTION,
            title="切换场景：静音续航档",
            subtitle="打开预演对比（均衡功耗 + 可选内存整理 + 不关必要服务）",
            group="场景引擎",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("scene", "silent", "eco", "静音", "续航", "省电"),
            action_id="scene:silent",
        ),
        PaletteItem(
            id="action:scene:restore",
            kind=KIND_ACTION,
            title="场景回滚：一键还原上个场景",
            subtitle="按场景快照恢复切换前的电源、调度与网络/服务状态",
            group="场景引擎",
            page_index=id_to_index.get("dashboard", 0),
            keywords=("scene", "restore", "undo", "还原", "场景回滚"),
            action_id="scene:restore",
        ),
        PaletteItem(
            id="action:nav:debloat",
            kind=KIND_ACTION,
            title="直达：Win11 开箱去臃肿工作台 (Appx / Copilot)",
            subtitle="集中卸载预装 UWP 应用、关闭 Copilot/广告并精简系统臃肿项",
            group="快捷动作",
            page_index=id_to_index.get("tweaks", 0),
            keywords=("debloat", "appx", "copilot", "去臃肿", "卸载", "预装", "广告"),
            action_id="nav:tweaks:tab:debloat",
        ),
        PaletteItem(
            id="action:nav:startup",
            kind=KIND_ACTION,
            title="直达：深度启动项与右键菜单管理",
            subtitle="合并检查开机 Run/计划任务与资源管理器右键扩展",
            group="快捷动作",
            page_index=id_to_index.get("tweaks", 0),
            keywords=("startup", "autoruns", "右键", "开机", "启动项", "shell"),
            action_id="nav:tweaks:tab:startup",
        ),
        PaletteItem(
            id="action:nav:space",
            kind=KIND_ACTION,
            title="直达：C盘大文件空间透视 (WizTree 风格)",
            subtitle="快速定位大体积目录、Windows.old、驱动解包缓存并一键清理",
            group="快捷动作",
            page_index=id_to_index.get("cleanup", 0),
            keywords=("space", "disk", "c盘", "大文件", "wiztree", "空间"),
            action_id="nav:cleanup:tab:space",
        ),
        PaletteItem(
            id="action:nav:winget",
            kind=KIND_ACTION,
            title="直达：WinGet 装机运行库与工具一键部署",
            subtitle="检测并安装 VC++ / .NET / DirectX / 7-Zip / Everything 等装机底座",
            group="快捷动作",
            page_index=id_to_index.get("settings", 0),
            keywords=("winget", "装机", "运行库", "vc++", "directx", ".net", "7zip"),
            action_id="nav:settings:tab:winget",
        ),
        PaletteItem(
            id="action:nav:corex",
            kind=KIND_ACTION,
            title="直达：CoreX 智能调度向导与进程锁",
            subtitle="按游戏场景推荐选核方案、进程绑核与延迟对比",
            group="快捷动作",
            page_index=id_to_index.get("power", 0),
            keywords=("corex", "sched", "绑核", "调度", "msi", "大小核"),
            action_id="nav:power:tab:corex",
        ),
        PaletteItem(
            id="action:export_bundle",
            kind=KIND_ACTION,
            title="导出整机配置迁移包 (.xshub)",
            subtitle="打包调优偏好、自定义场景、游戏配置与 Hosts 规则以便重装迁移",
            group="快捷动作",
            page_index=id_to_index.get("settings", 0),
            keywords=("export", "bundle", "xshub", "迁移", "导出", "重装"),
            action_id="export_bundle",
        ),
        PaletteItem(
            id="action:toggle_fav",
            kind=KIND_ACTION,
            title="收藏 / 取消收藏当前页",
            subtitle="将当前页面加入或移出侧栏顶部快捷收藏",
            group="快捷动作",
            keywords=("favorite", "star", "收藏", "星标"),
            action_id="toggle_fav",
        ),
    ]


def build_palette_entries(*, include_capabilities: bool = True) -> list[PaletteItem]:
    """构建全局命令面板的完整条目清单。

    页面条目由 ``registry.GROUPS`` 直接派生，页号与 ``QStackedWidget`` 严格 1:1；
    能力条目由 F3 ``capability`` 懒加载派生，加载失败时降级仅返回页面与快捷动作。
    """
    entries: list[PaletteItem] = []
    id_to_index: dict[str, int] = {}

    idx = 0
    for grp_title, pids in registry.NAV_LAYOUT:
        for pid in pids:
            page = registry.page_by_id(pid)
            id_to_index[pid] = idx
            entries.append(
                PaletteItem(
                    id=f"page:{pid}",
                    kind=KIND_PAGE,
                    title=page.title,
                    subtitle=page.subtitle,
                    group=grp_title,
                    page_index=idx,
                    keywords=tuple(page.keywords) + (pid,),
                )
            )
            idx += 1

    entries.extend(_builtin_actions(id_to_index))

    if include_capabilities:
        try:
            cap_ids = capability.ids()
        except Exception as exc:  # noqa: BLE001 - 能力表加载失败不阻塞页面跳转
            logger.warning("命令面板加载能力表失败：%s: %s", type(exc).__name__, exc)
            cap_ids = []

        for cid in cap_ids:
            try:
                cap = capability.get(cid)
            except Exception as exc:  # noqa: BLE001 - 单条能力读取异常跳过该条
                logger.warning("命令面板读取能力 %s 失败：%s", cid, exc)
                continue
            p_idx = _resolve_page_index(cap.id, cap.category, id_to_index)
            risk_cn = _RISK_LABEL.get(cap.risk, "")
            sub_parts = [p for p in (cap.category, risk_cn, cap.id) if p]
            entries.append(
                PaletteItem(
                    id=f"cap:{cap.id}",
                    kind=KIND_CAPABILITY,
                    title=cap.label,
                    subtitle=" · ".join(sub_parts),
                    group="优化项与能力",
                    page_index=p_idx,
                    keywords=tuple(cap.tags) + (cap.id, cap.category, risk_cn),
                    risk=cap.risk,
                )
            )

    return entries


def _is_subsequence(needle: str, haystack: str) -> bool:
    """判断 ``needle`` 是否为 ``haystack`` 的有序子序列（用于缩写/拼音首字母模糊匹配）。"""
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _score_token(token: str, item: PaletteItem) -> int:
    """单个词元对条目的得分；0 表示不匹配。"""
    title_l = item.title.lower()
    if token == title_l:
        return 100
    if title_l.startswith(token):
        return 60
    if token in title_l:
        return 40
    id_l = item.id.lower()
    if token in id_l:
        return 26
    group_l = item.group.lower()
    if token in group_l:
        return 22
    for kw in item.keywords:
        if kw and token in kw.lower():
            return 20
    if token in item.subtitle.lower():
        return 15
    if len(token) >= 2 and (_is_subsequence(token, title_l) or _is_subsequence(token, id_l)):
        return 8
    return 0


def search_palette(
    entries: Sequence[PaletteItem],
    query: str,
    *,
    limit: int = 30,
) -> list[PaletteItem]:
    """按查询串过滤并排序命令面板条目。

    - 空查询：优先展示全部页面与快捷动作（打开面板即有清晰导览）；
    - 非空查询：按空白分词，要求每个词元均命中（AND 语义），按相关度降序返回。
    """
    if limit <= 0:
        return []

    tokens = [t for t in (query or "").strip().lower().split() if t]
    if not tokens:
        default_items = [e for e in entries if e.kind in (KIND_PAGE, KIND_ACTION)]
        return default_items[:limit]

    kind_bonus = {KIND_PAGE: 5, KIND_ACTION: 4, KIND_CAPABILITY: 0}
    scored: list[tuple[int, int, PaletteItem]] = []
    for pos, item in enumerate(entries):
        total = 0
        matched_all = True
        for tok in tokens:
            s = _score_token(tok, item)
            if s <= 0:
                matched_all = False
                break
            total += s
        if matched_all:
            scored.append((total + kind_bonus.get(item.kind, 0), -pos, item))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [row[2] for row in scored[:limit]]
