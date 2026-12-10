"""系统级应用与防护工具（参考 ZyperWinOptimize 的「应用管理 / Defender / Edge」思路）。

设计原则（与工具箱整体一致）：
* 仅暴露真实、可逆向/可恢复的操作，不做破坏性「一键全清」。
* 所有写操作均需管理员权限，并在 UI 层二次确认。
* **不实现**任何 Windows/Office 激活破解（KMS / KEY 生成）；仅提供
  打开系统「激活设置」的合规入口，由用户自行使用正版密钥激活。

功能：
* Appx 预装/内置应用清理（可勾选，移除当前用户包 + 预置包，防止重新预装）；
* Windows Defender 实时防护**临时**暂停/恢复（受防篡改保护时可能无效，会自动回退）；
* Microsoft Edge **强制卸载**（高级，可能破坏依赖 WebView2 的程序，系统可能重装）；
* 打开 Windows 激活设置（合规入口）。
"""
from __future__ import annotations

import json
import subprocess

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

# 常见可清理的内置/预装应用（bloatware）。仅作参考清单；删除后均可从
# Microsoft Store 或系统恢复重新获取。不含任何系统关键组件。
_REMOVABLE_FAMILIES = [
    "Microsoft.3DBuilder",
    "Microsoft.BingWeather",
    "Microsoft.GetHelp",
    "Microsoft.Getstarted",
    "Microsoft.MicrosoftOfficeHub",
    "Microsoft.MicrosoftSolitaireCollection",
    "Microsoft.People",
    "Microsoft.SkypeApp",
    "Microsoft.WindowsFeedbackHub",
    "Microsoft.XboxApp",
    "Microsoft.Xbox.TCUI",
    "Microsoft.XboxGameOverlay",
    "Microsoft.XboxGamingOverlay",
    "Microsoft.XboxIdentityProvider",
    "Microsoft.XboxSpeechToTextOverlay",
    "Microsoft.ZuneMusic",
    "Microsoft.ZuneVideo",
    "Microsoft.Office.OneNote",
    "Microsoft.WindowsMaps",
    "Microsoft.OneConnect",
    "Microsoft.549981C3F5F10",          # Cortana
    "Microsoft.BingNews",
    "Microsoft.BingSearch",
    "Microsoft.Copilot",
    "Microsoft.GamingApp",
    "Microsoft.MicrosoftStickyNotes",
    "Microsoft.OutlookForWindows",
    "Microsoft.PowerAutomateDesktop",
    "Microsoft.Todos",
    "Microsoft.Windows.DevHome",
    "MicrosoftWindows.CrossDevice",
    "MicrosoftWindows.Client.WebExperience",
    "Microsoft.MixedReality.Portal",
    "Microsoft.WindowsSoundRecorder",
    "Microsoft.YourPhone",
    "MicrosoftCorporationII.QuickAssist",
    "MicrosoftTeams",
    "MSTeams",
    "Clipchamp.Clipchamp",
    "king.com.CandyCrushSaga",
    "king.com.CandyCrushFriends",
    "SpotifyAB.SpotifyMusic",
]


def _ps(script: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding=CMD_ENCODING,
        errors=CMD_ERRORS,
        timeout=timeout,
        check=False,
    )


def list_removable_apps() -> dict:
    """List which curated bloatware families are currently installed/provisioned."""
    fam_block = "\n".join(f'"{f}"' for f in _REMOVABLE_FAMILIES)
    script = f"""
$ErrorActionPreference = 'SilentlyContinue'
$fams = @({fam_block})
# 只调用一次 Get-AppxProvisionedPackage -Online（避免循环内每次冷查 WMI/Appx API）
$allProv = @(Get-AppxProvisionedPackage -Online)
$result = @()
foreach ($f in $fams) {{
    $pkg = Get-AppxPackage -Name "$f*" | Select-Object -First 1
    $prov = $allProv | Where-Object {{ $_.DisplayName -like "$f*" }} | Select-Object -First 1
    $installed = $null -ne $pkg
    $provisioned = $null -ne $prov
    if ($installed -or $provisioned) {{
        $result += @{{
            family = $f
            display = if ($pkg) {{ $pkg.Name }} else {{ $prov.DisplayName }}
            installed = $installed
            provisioned = $provisioned
        }}
    }}
}}
if ($result.Count -eq 0) {{ '[]' }} else {{ $result | ConvertTo-Json -Compress }}
"""
    r = _ps(script)
    if r.returncode != 0 or not r.stdout.strip():
        return {"ok": False, "msg": (r.stderr.strip() or "查询失败，可能需要管理员权限"), "apps": []}
    try:
        apps = json.loads(r.stdout.strip())
        if isinstance(apps, dict):
            apps = [apps]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "msg": f"解析失败：{exc}", "apps": []}
    return {"ok": True, "apps": apps, "msg": f"共 {len(apps)} 个可清理应用"}


def remove_apps(families: list[str]) -> dict:
    """Remove the given Appx families for the current user and from provisioning."""
    if not families:
        return {"ok": False, "msg": "未选择任何应用"}
    fams_ps = ", ".join(f'"{f}"' for f in families)
    script = f"""
$ErrorActionPreference = 'Stop'
$fams = @({fams_ps})
# 只调用一次 Get-AppxProvisionedPackage -Online，循环内本地过滤（避免每类应用重复冷查）
$allProv = @(Get-AppxProvisionedPackage -Online)
$count = 0
foreach ($f in $fams) {{
    Get-AppxPackage -Name "$f*" -AllUsers | ForEach-Object {{ Remove-AppxPackage -Package $_.PackageFullName -AllUsers -ErrorAction SilentlyContinue }}
    Get-AppxPackage -Name "$f*" | ForEach-Object {{ Remove-AppxPackage -Package $_.PackageFullName -ErrorAction SilentlyContinue }}
    $allProv | Where-Object {{ $_.DisplayName -like "$f*" }} | ForEach-Object {{ Remove-AppxProvisionedPackage -Online -PackageName $_.PackageName -ErrorAction SilentlyContinue }}
    $count++
}}
"已处理 $count 类应用"
"""
    r = _ps(script)
    if r.returncode != 0:
        return {"ok": False, "msg": (r.stderr.strip() or "移除失败")[:300]}
    return {"ok": True, "msg": r.stdout.strip() or f"已处理 {len(families)} 类应用"}


#: 护栏开关键名（默认 False）。三处读取之一：引擎层。
ADVANCED_DEFENDER_KEY = "advanced_defender"
GUARD_MSG = ("该操作默认关闭：它会让本机在短时间内失去实时防护。"
             "请在 设置 → 高级 → 「显示 Defender 相关操作」中显式开启后再试。")


def defender_guard_off() -> bool:
    """护栏是否处于"禁止"状态。True = 未开启，不得执行。"""
    try:
        from ...core.config import get

        return not bool(get(ADVANCED_DEFENDER_KEY, False))
    except Exception:  # noqa: BLE001 — 读不到配置时按"禁止"处理，绝不默认放行
        return True


def defender_set_pause(pause: bool) -> dict:
    """Temporarily disable/enable Defender real-time monitoring.

    Note: if Tamper Protection is on, this will fail — that is expected and
    the change (if applied) auto-reverts after a reboot.

    护栏（2026-10-02 拍板「保留但加护栏」）：默认禁止，须用户在设置页显式开启。
    引擎层也拦一道，不依赖 UI 是否藏了控件 —— 无头调用同样过不去。
    """
    if defender_guard_off():
        return {"ok": False, "noop": True, "msg": GUARD_MSG}
    val = "$true" if pause else "$false"
    script = f"Set-MpPreference -DisableRealtimeMonitoring {val}"
    r = _ps(script)
    # 每次执行都落审计：这条改的是"本机还有没有防护"，事后必须能查到是谁在什么时候动的
    try:
        from ..audit.engine import log_change

        log_change("defender", "pause" if pause else "resume",
                   (r.stdout or r.stderr or "")[:200], r.returncode == 0)
    except Exception:  # noqa: BLE001 — 审计失败不阻断已执行的操作，但必须留痕
        logger.warning("Defender 操作审计写入失败", exc_info=True)
    if r.returncode != 0:
        err = r.stderr.strip()
        if "tamper" in err.lower() or "防篡改" in err:
            return {"ok": False, "msg": "被「防篡改保护」阻止；请先在 Windows 安全中心关闭防篡改保护后再试。"}
        return {"ok": False, "msg": (err or "操作失败")[:300]}
    return {"ok": True, "msg": "已暂停实时防护（重启后可能自动恢复）" if pause else "已恢复实时防护"}


def uninstall_edge() -> dict:
    """Force-uninstall Microsoft Edge via its own setup.exe.

    Advanced. May break applications that depend on WebView2; Windows may
    reinstall Edge on a future update. Requires administrator.
    """
    script = r"""
$up = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Microsoft Edge' -ErrorAction SilentlyContinue).UninstallString
if (-not $up) { $up = (Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Microsoft Edge' -ErrorAction SilentlyContinue).UninstallString }
if (-not $up) { Write-Error '未找到 Edge 卸载项'; exit 2 }
# 取 UninstallString 中的可执行文件路径：优先取第一个带引号的 .exe 路径，
# 否则取首个空白分隔 token，最后统一加引号交给 cmd（路径含空格也能执行）。
if ($up -match '"([^"]+\.exe)"') { $setup = $Matches[1] } else { $setup = ($up -split ' ')[0] }
& cmd /c "`"$setup`" --force-uninstall"
exit $LASTEXITCODE
"""
    r = _ps(script, timeout=240)
    if r.returncode != 0:
        return {"ok": False, "msg": (r.stderr.strip() or "Edge 卸载失败，可能需要手动在设置中卸载")[:300]}
    return {"ok": True, "msg": "已提交 Edge 强制卸载，请稍候并在「应用和功能」确认结果"}
