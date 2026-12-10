"""NVIDIA Reflex / 低延迟模式 —— **只读检测**，不写 DRS（B 轮约定）。

在 NVIDIA App / 驱动面板才能改写；本模块只汇总「当前是否已启用」线索，
供显卡页展示卡片，引导用户去驱动面板操作。
"""
from __future__ import annotations

from ...core.log import get_logger

logger = get_logger()


def detect_status() -> dict:
    """尽力检测 Reflex / 超低延迟相关状态（可能不完整，不抛异常）。

    :returns: ``{"ok", "items": [{"label","state","hint"}], "msg"}``
    """
    items: list[dict] = []

    # 1) 注册表：部分驱动/工具会写 NGX 相关键；不存在则标「未知」
    try:
        import winreg

        candidates = [
            (
                r"SYSTEM\CurrentControlSet\Services\nvlddmkm\Global",
                "LowLatencyMode",
                "低延迟模式 (Low Latency Mode)",
            ),
            (
                r"SOFTWARE\NVIDIA Corporation\Global\NVSVC",
                "LowLatencyMode",
                "NVSVC 低延迟",
            ),
        ]
        found_any = False
        for sub, name, label in candidates:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as k:
                    val, _ = winreg.QueryValueEx(k, name)
                found_any = True
                state = str(val)
                items.append(
                    {
                        "label": label,
                        "state": f"={state}",
                        "hint": "具体档位含义随驱动版本变化，请以 NVIDIA 控制面板为准",
                    }
                )
            except OSError:
                continue
        if not found_any:
            items.append(
                {
                    "label": "系统注册表低延迟键",
                    "state": "未发现",
                    "hint": "驱动可能未写入可读键；请到 NVIDIA App / 控制面板查看",
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("reflex registry probe failed: %s", exc)

    # 2) 引导文案（不调 DRS）
    items.append(
        {
            "label": "Reflex / 帧生成 / DLSS 帧生成",
            "state": "请在驱动中设置",
            "hint": "打开 NVIDIA App → 游戏 → 按游戏开启 Reflex、低延迟、帧生成。本工具不写驱动 DRS（已知第三方写入被拒）。",
        }
    )
    return {"ok": True, "items": items, "msg": "只读检测完成；写入请使用 NVIDIA 官方面板"}
