"""外部知名开源电源方案（参考 X OS / Fox / SapphireOS / Bitsum 等）。

这些方案以「高性能 + 低延迟」为取向，通过 powercfg 调整处理器性能提升模式
（Processor performance boost mode）、核心停放、PCIe ASPM、USB 选择性挂起等
高级设置实现。参数化建模自公开电源计划，并非导入第三方 .pow 文件，便于审计与撤销。
所有方案均可一键恢复为系统原方案；实际生效依赖本机电源管理（需插电以获得最佳效果）。
"""

# 处理器性能提升模式（Processor performance boost mode）索引
# 0=已禁用 1=已启用 2=激进(Aggressive) 3=高效已启用 4=高效激进
BOOST_MODE = {
    "disabled": 0,
    "enabled": 1,
    "aggressive": 2,
    "efficient_enabled": 3,
    "efficient_aggressive": 4,
}

# 提升模式索引 → 中文标签（用于编辑器与提示）
BOOST_MODE_LABELS = {
    0: "已禁用",
    1: "已启用",
    2: "激进 (Aggressive)",
    3: "高效已启用",
    4: "高效激进",
}

KEYS = (
    "proc_min",
    "proc_max",
    "disk_idle",
    "standby_idle",
    "hibernate_idle",
    "pcie_aspm",
    "core_parking",
    "boost_mode",
    "usb_suspend",
)

PROFILES: dict[str, dict] = {
    "XOS 性能方案": {
        "desc": "CPU 锁定满频、关闭核心停放与 PCIe 节能，追求稳定高帧。",
        "src": "参考 X OS（GitHub 开源游戏电源方案）",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0,
    },
    "Fox 竞技方案": {
        "desc": "参考 Fox / SwiftFox 优化思路：全面关闭节能与选择性挂起，最低帧时间。",
        "src": "参考 Fox（SwiftFox 类优化器）公开方案",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0,
    },
    "SapphireOS 均衡电竞": {
        "desc": "参考 SapphireOS 电竞方案：保留一定弹性，适合笔记本在性能与续航间折中。",
        "src": "参考 SapphireOS 电竞电源方案",
        "proc_min": 50, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 1,
    },
    "Bitsum 最高性能": {
        "desc": "参考 Bitsum Highest Performance：处理器最小/最大均 100%，关闭节流与节能。",
        "src": "参考 Bitsum Highest Performance 电源计划",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 1, "usb_suspend": 0,
    },
    "hybred 混合核心": {
        "desc": "Intel P/E 混合架构方案参数化：兼顾异构调度效率与续航（大小核笔记本）。",
        "src": "参数化兜底（无外置 .pow 时启用）",
        "proc_min": 5, "proc_max": 100, "disk_idle": 20, "standby_idle": 30,
        "hibernate_idle": 0, "pcie_aspm": 1, "core_parking": 1,
        "boost_mode": 3, "usb_suspend": 1, "hetero_policy": 3,
    },
    "catAMD 锐龙电竞": {
        "desc": "AMD 锐龙桌面电竞参数化：全核心响应、关闭停靠与 ASPM，减少 CCD 唤醒延迟。",
        "src": "参数化兜底（无外置 .pow 时启用）",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0,
    },
    "Gutbyte 9800X3D": {
        "desc": "Ryzen X3D 电竞参数化：关闭核心停靠与外设休眠，兼顾温控上限与最低帧稳态。",
        "src": "参数化兜底（无外置 .pow 时启用）",
        "proc_min": 95, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0,
    },
    "RISintel2 英特尔": {
        "desc": "Intel 桌面大小核调校参数化：短线程优先大核、关闭核心停靠与节能。",
        "src": "参数化兜底（无外置 .pow 时启用）",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0, "hetero_policy": 2,
    },
    "Atlas 极致性能": {
        "desc": "AtlasOS 极致低延迟取向参数化：禁用节能/核心停靠，始终激进加速。",
        "src": "参考 AtlasOS 开源电源配置（参数化兜底）",
        "proc_min": 100, "proc_max": 100, "disk_idle": 0, "standby_idle": 0,
        "hibernate_idle": 0, "pcie_aspm": 0, "core_parking": 0,
        "boost_mode": 2, "usb_suspend": 0,
    },
}

# 按设备类型推荐的方案。
RECOMMEND = {
    "desktop": "XOS 性能方案",
    "laptop": "SapphireOS 均衡电竞",
    "hybrid": "XOS 性能方案",
    "unknown": "SapphireOS 均衡电竞",
}

# 应用启动时默认套用的方案（替代旧的高性能计划自动应用）。
DEFAULT_PLAN = "XOS 性能方案"

# ---------------------------------------------------------------------------
# 精选电源方案（来自 D:\1\电源计划 的公开 .pow 文件，可导入系统并一键启用）
# 已精简：仅保留社区公认且常用的方案（覆盖四种硬件平台 + 通用电竞），
# 其余小众/重复方案不再列出（仍可在「本地电源计划」中扫描导入）。
# tag: 硬件平台标注，统一为四种类型：
#      「AMD 台式机」「AMD 笔记本」「Intel 台式机」「Intel 笔记本」
#      无法从文件名确认平台时标注「通用 · 台式」（不臆造硬件归属）。
# ---------------------------------------------------------------------------
POW_PLANS: list[dict] = [
    # --- Intel 笔记本 ---
    {
        "file": "hybred.pow", "name": "hybred 混合核心",
        "tag": "Intel 笔记本", "kw": ("Intel", "笔记本"),
        "desc": "Intel P/E 混合架构方案：兼顾调度效率与续航，适合大小核笔记本。",
    },
    # --- AMD 台式机 ---
    {
        "file": "catAMD.pow", "name": "catAMD 锐龙电竞",
        "tag": "AMD 台式机", "kw": ("AMD", "台式"),
        "desc": "针对 AMD 锐龙调校的电竞方案（含 CCD 调度取向），AM4/AM5 通用。",
    },
    {
        "file": "Gutbyte-9800X3D.pow", "name": "Gutbyte 9800X3D",
        "tag": "AMD 台式机", "kw": ("AMD", "台式"),
        "desc": "为 Ryzen 7 9800X3D 特调的方案（其他 X3D 也可参考）。",
    },
    # --- Intel 台式机 ---
    {
        "file": "RISintel2.pow", "name": "RISintel2 英特尔",
        "tag": "Intel 台式机", "kw": ("Intel", "台式"),
        "desc": "针对 Intel 平台（含大小核）调校的方案。",
    },
    # --- 通用（社区知名方案，不强制归入某一硬件平台） ---
    {
        "file": "xos.pow", "name": "XOS 性能方案",
        "tag": "通用 · 台式", "kw": ("台式", "通用"),
        "desc": "社区 XOS 电竞方案：CPU 满频、低延迟，Intel/AMD 台式均可。",
    },
    {
        "file": "sapphire.pow", "name": "SapphireOS 均衡电竞",
        "tag": "通用 · 笔记本", "kw": ("笔记本", "通用"),
        "desc": "SapphireOS 电竞方案：性能与续航折中，适合笔记本与日常游戏。",
    },
    {
        "file": "bitsum.pow", "name": "Bitsum 最高性能",
        "tag": "通用 · 台式", "kw": ("台式", "通用"),
        "desc": "Bitsum Highest Performance：处理器满载，关闭节流与节能。",
    },
    {
        "file": "atlas.pow", "name": "Atlas 极致性能",
        "tag": "通用 · 台式", "kw": ("台式", "通用"),
        "desc": "Atlas 社区方案：激进低延迟取向，适合专注游戏的台式机。",
    },
]


def pow_tag(filename: str) -> str:
    """按文件名启发式标注硬件平台，用于本地 .pow 列表。

    返回四种类型之一：「AMD 台式机」「AMD 笔记本」「Intel 台式机」「Intel 笔记本」；
    无法确认时返回「通用」。仅依据文件名特征，不臆造平台归属。
    """
    low = filename.lower()
    is_amd = any(k in low for k in ("amd", "9800x3d", "xlst", "cat", "dunx", "fsos+amd"))
    is_intel = any(k in low for k in ("intel", "risintel"))
    is_laptop = any(k in low for k in ("hybred", "notebook", "laptop"))
    is_community_perf = any(
        k in low for k in ("xos", "peakos", "framesync", "xilly", "kaisen", "nexus", "calypto", "lawliet", "kizzimo", "powerx")
    )
    if is_amd:
        return "AMD 笔记本" if is_laptop else "AMD 台式机"
    if is_intel:
        return "Intel 笔记本" if is_laptop else "Intel 台式机"
    if is_community_perf:
        return "通用 · 电竞"
    return "通用"
