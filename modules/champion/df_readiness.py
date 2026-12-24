"""《三角洲行动》合规备战体检、Overlay 干扰排查与安全 Defender 排除项管理。

定位与安全红线（对齐 ACE / SGuard 反作弊政策）：
* 严禁修改游戏 ``Engine.ini`` / ``GameUserSettings.ini`` / 内存 / DLL 或注入进程；
* 体检与 Overlay 排查为 100% 只读操作，绝不自动强杀任何用户进程；
* Defender 排除项管理严格要求管理员 + 绝对路径 + 拒绝盘符根与重解析点，
  并在添加前记录本地清单、执行后通过 ``Get-MpPreference`` 读回核验。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ...core import fsutil, paths
from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger
from ...core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, probe_value
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

COMPLIANCE_NOTE = (
    "合规声明：本区仅做只读体检与系统级可逆优化，绝不修改游戏 .ini 配置文件、"
    "不读写游戏内存、不注入 DLL，符合 ACE / SGuard 反作弊规则。"
)

#: 常见高开销叠加层 / 录屏 / 帧率监控进程（仅提示，绝不强杀）
OVERLAY_PROCESSES: dict[str, str] = {
    "discord.exe": "Discord 叠加层（建议在设置中关闭 Game Overlay）",
    "nvidia share.exe": "NVIDIA GeForce 覆盖层 / ShadowPlay 后台",
    "nvidia overlay.exe": "NVIDIA App 覆盖层（高回报率鼠标下偶发微卡顿）",
    "rtss.exe": "RivaTuner 叠加层（可能与反作弊/帧生成冲突）",
    "overwolf.exe": "Overwolf 插件叠加层（后台 CPU/Hook 开销较高）",
    "gamebar.exe": "Xbox Game Bar 覆盖层",
    "gamebarftserver.exe": "Xbox Game Bar 后台录制服务",
    "medal.exe": "Medal 录屏覆盖层",
    "obs64.exe": "OBS Studio（录屏/推流会占用编码器与部分 CPU）",
}

#: Defender 排除项本工具管理记录路径（用于区分“本工具添加”与用户原有项）
_EXCL_RECORD_PATH = paths.app_data_path("df_defender_exclusions.json")

_GAME_BAR_KEY = r"Software\Microsoft\GameBar"
_GFX_DRV_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
_DWM_KEY = r"SOFTWARE\Microsoft\Windows\Dwm"
_KERNEL_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel"
_PWR_THROTTLE_KEY = r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling"


def _list_running_process_names() -> tuple[bool, set[str], str]:
    """只读枚举当前运行进程名（小写）；失败返回 ``(False, set(), reason)``。"""
    try:
        proc = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding=CMD_ENCODING,
            errors=CMD_ERRORS,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("tasklist failed: %s", exc)
        return False, set(), str(exc)
    if proc.returncode != 0:
        return False, set(), f"tasklist 退出码 {proc.returncode}"
    names: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if not s or not s.startswith('"'):
            continue
        first = s.split('"', 2)[1].strip().lower()
        if first:
            names.add(first)
    return True, names, ""


def detect_overlays(running_names: set[str] | None = None) -> dict:
    """只读检测运行中的常见 Overlay / 录屏进程。"""
    if running_names is None:
        ok, names, err = _list_running_process_names()
        if not ok:
            return Result(
                ok=False,
                msg=f"无法枚举运行中进程：{err}",
                extra={"detected": []},
            ).as_dict()
    else:
        names = {str(x).strip().lower() for x in running_names if x}

    detected = [
        {"exe": exe, "desc": desc}
        for exe, desc in OVERLAY_PROCESSES.items()
        if exe in names
    ]
    if not detected:
        return Result(
            ok=True,
            msg="未发现常见高开销 Overlay / 录屏进程",
            extra={"detected": []},
        ).as_dict()
    return Result(
        ok=True,
        msg=f"检测到 {len(detected)} 个 Overlay / 录屏进程：" + "、".join(x["exe"] for x in detected),
        extra={"detected": detected},
    ).as_dict()


def _probe_reg_check(
    check_id: str,
    label: str,
    hive,
    subkey: str,
    name: str,
    good_values: tuple,
    advice_on_other: str,
    *,
    good_text: str,
    other_text: str,
    missing_text: str,
) -> dict:
    st, val = probe_value(hive, subkey, name)
    if st == "error":
        return {
            "id": check_id,
            "label": label,
            "state": "读取失败",
            "tone": "warn",
            "detail": f"无法读取 {subkey}\\{name}",
            "advice": "请确认权限或系统策略状态后重试。",
        }
    if st == "missing":
        return {
            "id": check_id,
            "label": label,
            "state": missing_text,
            "tone": "neutral",
            "detail": "注册表项未设置（当前使用系统默认值）",
            "advice": advice_on_other,
        }
    if val in good_values:
        return {
            "id": check_id,
            "label": label,
            "state": good_text,
            "tone": "ok",
            "detail": f"当前值 = {val}",
            "advice": "当前配置符合竞技推荐。",
        }
    return {
        "id": check_id,
        "label": label,
        "state": other_text,
        "tone": "warn",
        "detail": f"当前值 = {val}",
        "advice": advice_on_other,
    }


def _summarize_msi() -> dict:
    try:
        from ..sched.msi_mode import list_pci_msi_devices

        devs = list_pci_msi_devices()
    except Exception as exc:  # noqa: BLE001
        logger.debug("msi scan failed: %s", exc)
        return {
            "id": "msi_mode",
            "label": "PCI MSI 中断模式（GPU/网卡/USB）",
            "state": "读取失败",
            "tone": "warn",
            "detail": f"枚举失败：{exc}",
            "advice": "可前往「电源与调度 → MSI 中断」手动查看。",
        }
    key_devs = [d for d in devs if d.get("device_class") in ("Display", "Net", "USB")]
    if not key_devs:
        return {
            "id": "msi_mode",
            "label": "PCI MSI 中断模式（GPU/网卡/USB）",
            "state": "未检出",
            "tone": "neutral",
            "detail": "未枚举到具备 Interrupt Management 的关键设备",
            "advice": "通常无需手动改动。",
        }
    enabled = sum(1 for d in key_devs if d.get("msi_supported") == 1)
    pending = [d.get("name") or d.get("pnp_id") for d in key_devs if d.get("msi_supported") != 1]
    if pending:
        sample = "、".join(str(x) for x in pending[:2])
        return {
            "id": "msi_mode",
            "label": "PCI MSI 中断模式（GPU/网卡/USB）",
            "state": f"{enabled}/{len(key_devs)} 已开",
            "tone": "warn",
            "detail": f"未开启 MSI：{sample}" + (f" 等 {len(pending)} 项" if len(pending) > 2 else ""),
            "advice": "可前往「电源与调度」检查显卡/网卡 MSI 中断，修改前会自动备份并支持回滚。",
        }
    return {
        "id": "msi_mode",
        "label": "PCI MSI 中断模式（GPU/网卡/USB）",
        "state": f"{enabled}/{len(key_devs)} 已开",
        "tone": "ok",
        "detail": "关键性能设备已启用 MSI 中断模式",
        "advice": "保持当前状态即可。",
    }


def run_readiness_check() -> dict:
    """执行《三角洲行动》一站式只读备战体检。"""
    checks: list[dict] = []

    # 1. PSO 缓存
    try:
        from . import psocleaner

        pso = psocleaner.detect()
        if pso.get("found"):
            mb = pso.get("total_mb", pso.get("size_mb", 0))
            checks.append({
                "id": "pso_cache",
                "label": "三角洲 PSO 缓存",
                "state": f"约 {mb} MB",
                "tone": "ok" if mb < 1500 else "warn",
                "detail": str(pso.get("cache") or f"检测到 {len(pso.get('caches') or [])} 处缓存"),
                "advice": "版本更新后持续卡顿时再清理 PSO；日常对局请保留缓存避免首次进图重编译。",
            })
        else:
            checks.append({
                "id": "pso_cache",
                "label": "三角洲 PSO 缓存",
                "state": "未定位",
                "tone": "neutral",
                "detail": "未自动检测到 DeltaForce\\Saved\\PSOCache",
                "advice": "可在上方「选择目录」手动指定游戏 Saved 目录。",
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("pso check failed: %s", exc)
        checks.append({
            "id": "pso_cache",
            "label": "三角洲 PSO 缓存",
            "state": "读取失败",
            "tone": "warn",
            "detail": str(exc),
            "advice": "请稍后重试。",
        })

    # 2. 着色器缓存
    try:
        from . import graphics

        shd = graphics.shader_status()
        mb = shd.get("total_mb", 0)
        checks.append({
            "id": "shader_cache",
            "label": "DX / NVIDIA 着色器缓存",
            "state": f"约 {mb} MB",
            "tone": "ok" if mb < 4096 else "warn",
            "detail": "已检查 NV_Cache / DXCache / D3DSCache",
            "advice": "更新显卡驱动或游戏大版本后出现偶发卡顿再清理。",
        })
    except Exception as exc:  # noqa: BLE001
        logger.debug("shader check failed: %s", exc)
        checks.append({
            "id": "shader_cache",
            "label": "DX / NVIDIA 着色器缓存",
            "state": "读取失败",
            "tone": "warn",
            "detail": str(exc),
            "advice": "请稍后重试。",
        })

    # 3. 系统级关键开关（只读 probe_value 三态）
    checks.append(_probe_reg_check(
        "game_mode", "Windows 游戏模式",
        HKEY_CURRENT_USER, _GAME_BAR_KEY, "AutoGameModeEnabled", (1,),
        "建议在「系统与去臃肿 → 系统设置」开启 Windows 游戏模式。",
        good_text="已开启", other_text="未开启", missing_text="默认",
    ))
    checks.append(_probe_reg_check(
        "hags", "硬件加速 GPU 调度 (HAGS)",
        HKEY_LOCAL_MACHINE, _GFX_DRV_KEY, "HwSchMode", (2,),
        "RTX 40/50 系显卡建议开启 HAGS 以支持帧生成；修改需重启。",
        good_text="已开启", other_text="未开启", missing_text="默认",
    ))
    checks.append(_probe_reg_check(
        "mpo_dwm", "MPO 多平面叠加 (OverlayTestMode)",
        HKEY_LOCAL_MACHINE, _DWM_KEY, "OverlayTestMode", (5,),
        "切屏闪屏或双屏掉帧时可在「系统设置」按需禁用 MPO。",
        good_text="已禁用", other_text="自定义", missing_text="默认开启",
    ))
    checks.append(_probe_reg_check(
        "timer_res", "全局定时器分辨率请求",
        HKEY_LOCAL_MACHINE, _KERNEL_KEY, "GlobalTimerResolutionRequests", (1,),
        "现代 UEFI 平台建议保持 BIOS HPET 默认，仅在帧时间抖动时评估本项。",
        good_text="已开启", other_text="未开启", missing_text="默认",
    ))
    checks.append(_probe_reg_check(
        "power_throttle", "EcoQoS 电源节流关闭",
        HKEY_LOCAL_MACHINE, _PWR_THROTTLE_KEY, "PowerThrottlingOff", (1,),
        "插电台式机/电竞本可按需关闭电源节流避免辅助线程降频。",
        good_text="已禁用节流", other_text="默认", missing_text="默认",
    ))

    # 4. ACE / SGuard 状态（只读）
    try:
        from ..aceclean import engine as ace

        procs = ace.running_ace()
        prio = ace.priority_status()
        running = procs.get("running") or []
        checks.append({
            "id": "ace_status",
            "label": "ACE / SGuard 运行与优先级",
            "state": f"运行 {len(running)} 个" if procs.get("ok") else "读取失败",
            "tone": "neutral" if not running else "accent",
            "detail": (
                ("运行中：" + "、".join(running) + " · " if running else "当前无 ACE 进程 · ")
                + str(prio.get("msg") or "")
            ),
            "advice": "绝不强杀/停用反作弊服务；如需降低后台争抢，可在「清理与大文件」安全降级优先级。",
        })
    except Exception as exc:  # noqa: BLE001
        logger.debug("ace check failed: %s", exc)
        checks.append({
            "id": "ace_status",
            "label": "ACE / SGuard 运行与优先级",
            "state": "读取失败",
            "tone": "warn",
            "detail": str(exc),
            "advice": "请稍后重试。",
        })

    # 5. Overlay / 录屏进程排查（只读）
    ov = detect_overlays()
    det = ov.get("detected") or []
    checks.append({
        "id": "overlays",
        "label": "Overlay / 录屏叠加层排查",
        "state": "清爽" if (ov.get("ok") and not det) else (f"{len(det)} 个运行中" if ov.get("ok") else "读取失败"),
        "tone": "ok" if (ov.get("ok") and not det) else "warn",
        "detail": ov.get("msg", ""),
        "advice": "高回报率鼠标（2K/4K/8K）环境下建议关闭不必要的叠加层以降低 1% Low 抖动。",
    })

    # 6. MSI 模式摘要
    checks.append(_summarize_msi())

    ok_cnt = sum(1 for c in checks if c["tone"] == "ok")
    warn_cnt = sum(1 for c in checks if c["tone"] == "warn")
    return Result(
        ok=True,
        msg=f"三角洲备战体检完成：{ok_cnt} 项就绪，{warn_cnt} 项可关注",
        extra={
            "checks": checks,
            "ok_count": ok_cnt,
            "warn_count": warn_cnt,
            "compliance_note": COMPLIANCE_NOTE,
        },
    ).as_dict()


# ---------------------------------------------------------------------------
# 安全 Defender 游戏目录排除项管理（对标 PC-Optimization-Hub，严格白名单与读回核验）
# ---------------------------------------------------------------------------

def _run_ps_utf8(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
    wrapped = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + script
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", wrapped],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _ps_quote(value: str) -> str:
    """PowerShell 单引号字面量转义（防命令注入）。"""
    return "'" + str(value).replace("'", "''") + "'"


def _load_tracked_exclusions() -> list[str]:
    raw = load_json(_EXCL_RECORD_PATH, [])
    return [str(x) for x in raw if isinstance(x, str) and x.strip()] if isinstance(raw, list) else []


def _save_tracked_exclusions(items: list[str]) -> bool:
    dedup = sorted({str(Path(x)) for x in items if str(x).strip()})
    return save_json_safe(_EXCL_RECORD_PATH, dedup)


def validate_exclusion_path(raw_path: str) -> tuple[bool, str]:
    """校验待加入 Defender 排除项的目录路径安全性。"""
    s = (raw_path or "").strip()
    if not s:
        return False, "路径不能为空"
    p = Path(s)
    if not p.is_absolute():
        return False, "必须使用绝对路径"
    if len(p.parts) <= 1:
        return False, "拒绝排除整个磁盘根目录（安全风险过高）"
    if not p.exists() or not p.is_dir():
        return False, "目标目录不存在或不是文件夹"
    if fsutil.is_reparse_point(p):
        return False, "拒绝排除符号链接/联接目录（junction）"
    norm = os.path.normcase(os.path.normpath(str(p)))
    for env_name in ("SYSTEMROOT", "WINDIR", "USERPROFILE", "PROGRAMDATA", "LOCALAPPDATA", "APPDATA"):
        base = os.environ.get(env_name, "")
        if base and norm == os.path.normcase(os.path.normpath(base)):
            return False, f"拒绝排除系统/用户根目录（{env_name}）"
    return True, str(p)


def list_defender_exclusions() -> dict:
    """只读读取当前 Windows Defender 排除目录与本工具添加记录。"""
    tracked = _load_tracked_exclusions()
    try:
        proc = _run_ps_utf8(
            "$p = (Get-MpPreference -ErrorAction Stop).ExclusionPath; "
            "if ($null -eq $p) { '[]' } else { ConvertTo-Json -InputObject @($p) -Compress }"
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Get-MpPreference failed: %s", exc)
        return Result(
            ok=False,
            msg=f"无法读取 Defender 排除项：{exc}",
            extra={"paths": [], "tracked": tracked, "unavailable": True},
        ).as_dict()
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[0][:140] if err else f"退出码 {proc.returncode}"
        return Result(
            ok=False,
            msg=f"Defender 不可用或权限不足（{detail}）",
            extra={"paths": [], "tracked": tracked, "unavailable": True},
        ).as_dict()
    try:
        parsed = json.loads((proc.stdout or "[]").strip() or "[]")
        paths_list = [str(x) for x in parsed if isinstance(x, str) and x.strip()] if isinstance(parsed, list) else []
    except json.JSONDecodeError as exc:
        return Result(
            ok=False,
            msg=f"解析 Defender 排除项失败：{exc}",
            extra={"paths": [], "tracked": tracked, "unavailable": True},
        ).as_dict()
    return Result(
        ok=True,
        msg=f"当前共有 {len(paths_list)} 条 Defender 排除路径",
        extra={"paths": paths_list, "tracked": tracked, "unavailable": False},
    ).as_dict()


def _log_excl_audit(action: str, detail: str, ok: bool) -> None:
    try:
        from ..audit.engine import log_change

        log_change("champion", action, detail, ok)
    except Exception:  # noqa: BLE001
        logger.debug("audit log_change skipped for %s", action)


def add_defender_exclusion(raw_path: str) -> dict:
    """安全添加单个游戏目录到 Defender 排除列表（需管理员 + 读回核验）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    valid, norm_or_err = validate_exclusion_path(raw_path)
    if not valid:
        return Result(ok=False, msg=f"已拒绝添加：{norm_or_err}").as_dict()
    target = norm_or_err
    try:
        proc = _run_ps_utf8(f"Add-MpPreference -ExclusionPath {_ps_quote(target)} -ErrorAction Stop")
    except Exception as exc:  # noqa: BLE001
        _log_excl_audit("defender_excl_add", f"{target} ({exc})", False)
        return Result(ok=False, msg=f"添加排除项失败：{exc}").as_dict()
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[0][:140] if err else f"退出码 {proc.returncode}"
        _log_excl_audit("defender_excl_add", f"{target} ({detail})", False)
        return Result(ok=False, msg=f"添加排除项失败：{detail}").as_dict()

    verify = list_defender_exclusions()
    target_key = os.path.normcase(os.path.normpath(target))
    present = any(os.path.normcase(os.path.normpath(p)) == target_key for p in verify.get("paths") or [])
    if not verify.get("ok") or not present:
        _log_excl_audit("defender_excl_add", f"{target} (readback missing)", False)
        return Result(ok=False, msg=f"命令已执行但未在排除列表中核验到：{target}").as_dict()

    tracked = _load_tracked_exclusions()
    if not any(os.path.normcase(os.path.normpath(t)) == target_key for t in tracked):
        tracked.append(target)
        _save_tracked_exclusions(tracked)
    _log_excl_audit("defender_excl_add", target, True)
    return Result(ok=True, msg=f"已添加并核验 Defender 排除目录：{target}").as_dict()


def remove_defender_exclusion(raw_path: str) -> dict:
    """移除指定的 Defender 排除目录（需管理员 + 读回核验）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    target = (raw_path or "").strip()
    if not target:
        return Result(ok=False, msg="请先选择要移除的排除路径").as_dict()
    try:
        proc = _run_ps_utf8(f"Remove-MpPreference -ExclusionPath {_ps_quote(target)} -ErrorAction Stop")
    except Exception as exc:  # noqa: BLE001
        _log_excl_audit("defender_excl_remove", f"{target} ({exc})", False)
        return Result(ok=False, msg=f"移除排除项失败：{exc}").as_dict()
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[0][:140] if err else f"退出码 {proc.returncode}"
        _log_excl_audit("defender_excl_remove", f"{target} ({detail})", False)
        return Result(ok=False, msg=f"移除排除项失败：{detail}").as_dict()

    verify = list_defender_exclusions()
    target_key = os.path.normcase(os.path.normpath(target))
    still_present = any(os.path.normcase(os.path.normpath(p)) == target_key for p in verify.get("paths") or [])
    if not verify.get("ok") or still_present:
        _log_excl_audit("defender_excl_remove", f"{target} (still present)", False)
        return Result(ok=False, msg=f"命令已执行但该路径仍存在：{target}").as_dict()

    tracked = [t for t in _load_tracked_exclusions() if os.path.normcase(os.path.normpath(t)) != target_key]
    _save_tracked_exclusions(tracked)
    _log_excl_audit("defender_excl_remove", target, True)
    return Result(ok=True, msg=f"已移除并核验 Defender 排除目录：{target}").as_dict()
