"""创建 Windows 系统还原点（轻量、可逆的系统级保险）。

参考 YuqiEngine 的「系统还原点入口」理念：在应用任何系统修改前，
先建立一个系统还原点，出问题可用 Windows 系统还原回退。

注意：本模块刻意只做「系统还原点」，不吸收 YuqiEngine 的网络与
电源策略相关功能（按需求明确排除）。

实现使用 PowerShell 的 ``Checkpoint-Computer``，这是 Windows 原生的
系统保护机制，无需第三方依赖，也不需要内核驱动。
"""
from __future__ import annotations

import subprocess

from .log import get_logger
from .subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

# PowerShell 退出码：0=成功；1=已存在太近的还原点（系统限制，可视为成功）；
# 其它=失败（如系统保护未开启、VSS 服务不可用）。
_RP_TYPE = "MODIFY_SETTINGS"


def create_restore_point(description: str = "烬工具箱-手动还原点") -> dict:
    """Create a Windows system restore point.

    Returns ``{"ok": bool, "msg": str}``. Best-effort; never raises.
    Requires administrator privileges and System Protection enabled on the
    system drive.
    """
    try:
        # 转义单引号，避免 description 破坏 PowerShell 字符串（防御性加固）。
        desc = description.replace("'", "''")
        ps = (
            f"Checkpoint-Computer -Description '{desc}' "
            f"-RestorePointType '{_RP_TYPE}'"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding=CMD_ENCODING,
            errors=CMD_ERRORS,
            timeout=120,
            check=False,
        )
        if r.returncode == 0:
            return {"ok": True, "msg": f"已创建系统还原点：{description}"}
        out = (r.stdout + r.stderr).strip()
        # 系统限制：短时间内已创建过还原点。这不算失败，提示即可。
        if "already" in out.lower() or "810001" in out or "0x810001" in out:
            return {
                "ok": True,
                "msg": "系统限制：距上次创建还原点不足间隔，本次未重复创建（原有还原点仍可用）。",
            }
        if "system protection" in out.lower() or "系统保护" in out:
            return {
                "ok": False,
                "msg": "该系统盘未开启「系统保护」，无法创建还原点。请在「系统属性→系统保护」中启用。",
            }
        if r.returncode != 0:
            return {"ok": False, "msg": f"创建失败（code={r.returncode}）：{out[:240] or '未知错误'}"}
        return {"ok": True, "msg": f"已创建系统还原点：{description}"}
    except Exception as exc:  # noqa: BLE001 - 上层只需知道成败
        logger.exception("create_restore_point failed")
        return {"ok": False, "msg": f"创建还原点异常：{exc}"}
