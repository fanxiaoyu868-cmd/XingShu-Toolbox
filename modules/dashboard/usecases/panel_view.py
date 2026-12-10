r"""dashboard 页的**用例层**：四卡 / 三瓦片 / GPU 卡 / 网络瓦片的渲染（无 Qt）。

三期第三步"壳卡拆分"第八刀（最后一页）。抽的是 `DashboardPanel` 里五段
"读引擎结果 → 拼给用户看的文本"。

两条铁律在用例层落到字面：

* **绝不显示假 0**：NVML 单项读取失败用 ``None`` 表达「未知」，显示层一律渲染
  成占位符 ``—``（``num_text``，与 ``modules.gpu.gpu_monitor`` 的约定一致）；
* **装饰不许连累数据**：网络瓦片的迷你曲线渲染失败时宁可没有，延迟数值照常显示
  （v1.2.77 的教训——spark 异常发生在 ``set_value`` 之前，把数据一起吞了）。

边界：不 import PySide6 / core.ui / 引擎（输入是引擎返回的 dict）。
"""
from __future__ import annotations


def num_text(value, digits: int = 0, suffix: str = "") -> str:
    """把监控数值格式化为文本；``None``（单项读取失败）降级显示「—」。

    绝不显示假 0：``0`` 是真实测量值，``None`` 才是"读不到"，两者显示必须不同。
    """
    if value is None:
        return "—" + suffix if suffix else "—"
    return f"{value:.{digits}f}{suffix}"


def summary_cards(data: dict) -> dict:
    """系统摘要 → 四卡的 ``(value, sub)``，键：cpu / mem / os / gpu。

    GPU 子行四段（显存 / 驱动 / PCI / 适配器数）按存在性拼接；没有适配器时
    如实写"未检测到独立显卡"，不留空。
    """
    cpu = data.get("cpu") or {}
    os_info = data.get("os") or {}
    gpus = data.get("gpus") or []
    if gpus:
        g = gpus[0]
        gpu_value = g.get("driver_desc") or g.get("description") or "未知显卡"
        sub_parts = []
        if g.get("vram_mb"):
            sub_parts.append(f"{g['vram_mb'] / 1024:.0f} GB 显存")
        if g.get("driver_version"):
            sub_parts.append(f"驱动 {g['driver_version']}")
        if g.get("pci_id"):
            sub_parts.append(f"PCI {g['pci_id']}")
        if len(gpus) > 1:
            sub_parts.append(f"共 {len(gpus)} 个适配器")
        gpu = (gpu_value, " · ".join(sub_parts))
    else:
        gpu = ("未检测到独立显卡", "")
    return {
        "cpu": (cpu.get("name", "Unknown"),
                f"{cpu.get('cores', 0)} 核 / {cpu.get('threads', 0)} 线程"),
        "mem": (f"{data.get('memory_gb', 0):.1f} GiB", ""),
        "os": (os_info.get("caption", "Windows"), f"版本 {os_info.get('version', '')}"),
        "gpu": gpu,
    }


def summary_cards_failed() -> dict:
    """读取系统信息失败的降级视图（四卡全部表态为"未知"，不显示旧数据冒充新鲜）。"""
    return {
        "cpu": ("未知", ""), "mem": ("—", ""),
        "os": ("未知", ""), "gpu": ("未知", ""),
    }


def monitor_tiles(st: dict) -> dict:
    """系统监控三瓦片 ``(value, sub)``，键：cpu / mem / disk。

    mem 的 used/total 与 disk 的 free 读不到时 sub 显示「—」——数字不知道就写破折号。
    """
    mem = st.get("mem") or {}
    disk = st.get("disk") or {}
    if mem.get("used_bytes") is not None:
        mem_sub = (f"{(mem.get('used_bytes') or 0) / (1024 ** 3):.1f}"
                   f" / {(mem.get('total_bytes') or 0) / (1024 ** 3):.1f} GB")
    else:
        mem_sub = "—"
    free = disk.get("free_gb")
    disk_sub = f"可用 {free:.0f} GB" if free is not None else "—"
    return {
        "cpu": (num_text(st.get("cpu"), 0, "%"), "实时占用"),
        "mem": (num_text(mem.get("used_percent"), 0, "%"), mem_sub),
        "disk": (num_text(disk.get("percent"), 0, "%"), disk_sub),
    }


def gpu_tile_live(gpu: dict) -> tuple[str, str]:
    """GPU 实时瓦片（轮询）。不可用 → 「—」+ 说明；正常 → 占用率百分比。"""
    if not gpu.get("available"):
        return "—", str(gpu.get("msg") or "不可用")
    detail_parts = []
    if gpu.get("temp_c") is not None:
        detail_parts.append(f"{num_text(gpu.get('temp_c'), 0, '°C')}")
    return f"{gpu.get('util_pct', 0):.0f}%", " · ".join(detail_parts)


def gpu_card_texts(st: dict) -> tuple[str, str]:
    """GPU 监控卡（标题行, 明细行）。不可用时两条都说明原因。"""
    if not st.get("available"):
        return ("不可用", "未检测到 NVIDIA GPU 或通用 GPU 性能计数器不可用，无法实时监控。")
    util = st.get("util_pct")
    name = st.get("name") or ""
    util_txt = num_text(util, 0, "% 负载")
    label = util_txt + (f" · {name}" if name else "")
    mem_used = num_text(st.get("mem_used_mb"), 0)
    mem_total = num_text(st.get("mem_total_mb"), 0)
    detail = (f"温度 {num_text(st.get('temp_c'), 0, '°C')} · "
              f"功耗 {num_text(st.get('power_w'), 0, 'W')} · "
              f"风扇 {num_text(st.get('fan_pct'), 0, '%')}（无风扇则 —）\n"
              f"核心 {num_text(st.get('sm_clock_mhz'), 0, ' MHz')} · "
              f"显存 {num_text(st.get('mem_clock_mhz'), 0, ' MHz')} · "
              f"显存占用 {mem_used}/{mem_total} MB")
    return label, detail


def net_tile(r: dict, host: str, quality: str = "", spark: str = "") -> tuple[str, str]:
    """网络延迟瓦片 ``(value, sub)``。

    ``quality``（如"优秀/良好"）由调用方经引擎的 ``latency_quality(ms)`` 算好传入；
    ``spark`` 是渲染好的迷你曲线（**可选**）：调用方探测过字体画不出来就传空串。
    曲线出问题不许连累"这一轮延迟是多少"（v1.2.77 教训）。
    """
    if r.get("ok"):
        sub = f"{host} · {quality}" + (f" · {spark}" if spark else "")
        return f"{r.get('latency_ms')} ms", sub
    return "—", f"{host} · {r.get('msg', '无响应')}"


def net_sub_with_spark(sub: str, spark: str) -> str:
    """把迷你曲线拼到 sub 尾巴（空 spark 原样返回）。

    为什么单拆一个函数：v1.2.77 事故的钉子（``test_dashboard_appearance``）
    要求**数据先落、装饰后算**——面板必须先 ``set_value`` 再去碰 spark；把
    "sub 尾巴拼接"单独给出来，面板才能把两步分开而不在闭包里重拼格式串。
    """
    return sub + (f" · {spark}" if spark else "")


def normalize_sparkline_points(
    values,
    width: float,
    height: float,
    *,
    pad: float = 2.0,
) -> list[tuple[float, float]]:
    """将采样序列归一化为画布坐标 ``[(x, y), ...]``（纯数学，无 Qt）。

    - 过滤 ``None`` / ``bool`` / ``NaN`` / ``Inf``；
    - 少于 2 个有效点或画布宽高不足时返回空列表（调用方不绘制）；
    - 所有值相等时画在中线，避免除零。
    """
    import math

    clean: list[float] = []
    for v in values or ():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        fv = float(v)
        if math.isfinite(fv):
            clean.append(fv)

    usable_w = float(width) - 2.0 * pad
    usable_h = float(height) - 2.0 * pad
    if len(clean) < 2 or usable_w <= 0 or usable_h <= 0:
        return []

    lo = min(clean)
    hi = max(clean)
    span = hi - lo
    n = len(clean)
    pts: list[tuple[float, float]] = []
    for i, val in enumerate(clean):
        x = pad + usable_w * (i / (n - 1))
        if span <= 1e-9:
            y = pad + usable_h * 0.5
        else:
            ratio = (val - lo) / span
            y = pad + usable_h * (1.0 - ratio)
        pts.append((round(x, 2), round(y, 2)))
    return pts
