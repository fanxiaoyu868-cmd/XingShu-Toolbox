"""首页「图吧式常用装机与检测工具」纯逻辑（无 Qt 依赖）。

负责鼠标连击/双击故障判定、纯色屏幕检测色板序列、Windows 原生系统工具白名单
以及本机已存在便携版硬件工具（如图吧工具箱）的只读发现。
"""
from __future__ import annotations

import glob
import os
from dataclasses import dataclass

#: 屏幕坏点/漏光纯色测试色板：(显示名, 背景HEX, 前景提示文字HEX)
SCREEN_COLORS: tuple[tuple[str, str, str], ...] = (
    ("纯黑（检查亮点 / 漏光）", "#000000", "#888888"),
    ("纯白（检查暗点 / 色温）", "#ffffff", "#444444"),
    ("纯红（检查红子像素）", "#ff0000", "#ffffff"),
    ("纯绿（检查绿子像素）", "#00ff00", "#111111"),
    ("纯蓝（检查蓝子像素）", "#0000ff", "#ffffff"),
    ("中灰 50%（检查灰阶均匀度）", "#808080", "#ffffff"),
)

#: 受白名单约束的 Windows 原生系统诊断命令（固定字面量，禁止用户输入拼接）。
BUILTIN_SYSTEM_TOOLS: tuple[tuple[str, str, str], ...] = (
    ("devmgmt.msc", "设备管理器", "查看硬件驱动与设备中断状态"),
    ("dxdiag", "DirectX 诊断", "查看显卡 / 声卡 / DirectX 详细信息"),
    ("resmon", "资源监视器", "实时查看 CPU / 内存 / 磁盘 / 网络句柄占用"),
    ("perfmon", "性能监视器", "查看实时系统性能计数器与诊断报告"),
)


@dataclass(frozen=True)
class QuickToolEntry:
    id: str
    label: str
    tip: str
    target: str
    available: bool = True


def evaluate_click_intervals(
    intervals_ms: list[float],
    threshold_ms: float = 80.0,
) -> dict:
    """分析鼠标相邻点击时间间隔（ms），识别潜在微动双击连击。

    返回包含 ``count`` / ``fault_count`` / ``min_ms`` / ``avg_ms`` / ``healthy`` 的汇总字典。
    """
    valid = [float(x) for x in intervals_ms if isinstance(x, (int, float)) and x >= 0.0]
    if not valid:
        return {
            "count": 0,
            "fault_count": 0,
            "min_ms": None,
            "avg_ms": None,
            "healthy": True,
        }
    faults = sum(1 for x in valid if x < float(threshold_ms))
    return {
        "count": len(valid),
        "fault_count": faults,
        "min_ms": round(min(valid), 1),
        "avg_ms": round(sum(valid) / len(valid), 1),
        "healthy": faults == 0,
    }


def _find_local_tuba() -> str:
    """只读探测常见便携目录下的图吧工具箱主程序，找到返回完整路径否则空串。"""
    patterns = (
        r"D:\1\图吧工具箱*\图吧工具箱*.exe",
        r"D:\图吧工具箱*\图吧工具箱*.exe",
        r"C:\图吧工具箱*\图吧工具箱*.exe",
    )
    for pat in patterns:
        hits = sorted(glob.glob(pat))
        for p in hits:
            if os.path.isfile(p):
                return p
    return ""


def discover_quick_tools() -> list[QuickToolEntry]:
    """返回首页可展示的装机/诊断快捷工具条目列表。"""
    entries: list[QuickToolEntry] = [
        QuickToolEntry(
            id=cmd,
            label=label,
            tip=tip,
            target=cmd,
            available=True,
        )
        for cmd, label, tip in BUILTIN_SYSTEM_TOOLS
    ]
    tuba = _find_local_tuba()
    if tuba:
        entries.append(
            QuickToolEntry(
                id="local_tuba",
                label="图吧工具箱",
                tip=f"已检测到本机便携版：{tuba}",
                target=tuba,
                available=True,
            )
        )
    return entries
