"""Safe temporary / cache file scanner.

Only whitelisted locations are ever touched. The scanner never follows
reparse points (junctions / symlinks) into system directories, so a temp folder
symlinked elsewhere cannot escalate the deletion scope. Files that are in use
are skipped rather than force-deleted.
"""
from __future__ import annotations

from ...core import fsutil
from ...core import paths
import fnmatch
import os
import subprocess

from ...core.log import get_logger
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

#: 判据只有一份，见 `core/fsutil.py`。本模块是这条判据的**出处**：旧实现同时用了
#: `os.stat()` 与 `os.path.islink()`，两者对 junction 都看不见 ⇒ 白名单外目录
#: 可经 TEMP 内的 junction 被扫/删穿透（已修；口径与实测记录留在 fsutil 里）。
_is_reparse_point = fsutil.is_reparse_point


def _prune_reparse(root: str, dirs: list[str]) -> None:
    """就地过滤 ``dirs``，去掉 reparse 子目录（供 ``os.walk`` 使用）。

    只在 **``topdown=True``** 时有效：``topdown=False`` 下 walk 已先递归进
    子目录再 yield 父节点，修改 ``dirs`` 不会阻止穿透。
    """
    dirs[:] = [d for d in dirs if not _is_reparse_point(os.path.join(root, d))]


def _is_usable_target(path) -> bool:
    """白名单清理目标必须是**绝对路径**（ISS-082）。

    `os.environ.get("USERPROFILE", "")` 这类读法在变量缺失时拼出来的是
    `.nuget\\packages` 这种**相对**路径——它照样非空、照样 `isdir()` 为真
    （只要进程 CWD 下恰好有同名目录），于是界面上写着"清理 NuGet 包缓存"的
    那个勾选框删的是**运行目录**里的东西。真值守卫挡不住这一种，只有 isabs 挡得住。

    刻意不把取值改成 `paths.env_dir("USERPROFILE")`：那会在变量缺失时**凭空造出**
    一个删除目标（扩大删除范围），而这里的正确姿势是"取不到就不清"。
    """
    return bool(path) and os.path.isabs(path)


def _candidate_targets() -> list[dict]:
    """Whitelisted cleanup locations.

    Each entry is a directory that is safe to scan/clean. ``default`` controls
    whether the box is ticked on first scan (safe items on, aggressive off).
    ``aggressive`` marks locations that may contain user-relevant data and are
    only included when the user opts into 深度清理.
    """
    local = paths.local_appdata()
    windir = os.environ.get("SYSTEMROOT", r"C:\Windows")
    home = os.environ.get("USERPROFILE", "")
    prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    targets = [
        # --- safe, on by default ---
        {"id": "user_temp", "label": "用户临时文件", "path": os.environ.get("TEMP", ""), "default": True, "safe": True},
        {"id": "win_temp", "label": "系统临时文件", "path": os.path.join(windir, "Temp"), "default": True, "safe": True},
        {"id": "win_update", "label": "Windows 更新缓存", "path": os.path.join(windir, "SoftwareDistribution", "Download"), "default": True, "safe": True},
        {"id": "delivery_cache", "label": "传递优化缓存", "path": os.path.join(local, "Microsoft", "Windows", "DeliveryOptimization", "Cache"), "default": True, "safe": True},
        # --- moderate, off by default ---
        {"id": "prefetch", "label": "预读取文件 (Prefetch)", "path": os.path.join(windir, "Prefetch"), "default": False, "safe": True},
        {"id": "edge_cache", "label": "Edge 缓存", "path": os.path.join(local, "Microsoft", "Edge", "User Data", "Default", "Cache"), "default": False, "safe": True},
        {"id": "edge_code", "label": "Edge 代码缓存", "path": os.path.join(local, "Microsoft", "Edge", "User Data", "Default", "Code Cache"), "default": False, "safe": True},
        {"id": "chrome_cache", "label": "Chrome 缓存", "path": os.path.join(local, "Google", "Chrome", "User Data", "Default", "Cache"), "default": False, "safe": True},
        {"id": "brave_cache", "label": "Brave 缓存", "path": os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data", "Default", "Cache"), "default": False, "safe": True},
        {"id": "opera_cache", "label": "Opera 缓存", "path": os.path.join(local, "Opera Software", "Opera", "Cache"), "default": False, "safe": True},
        {"id": "thumbnails", "label": "缩略图缓存", "path": os.path.join(local, "Microsoft", "Windows", "Explorer"), "pattern": "thumbcache_*.db", "default": False, "safe": True},
        {"id": "wer", "label": "Windows 错误报告 (WER)", "path": os.path.join(local, "Microsoft", "Windows", "WER"), "default": False, "safe": True},
        {"id": "cbs_logs", "label": "CBS / 组件安装日志", "path": os.path.join(windir, "Logs", "CBS"), "default": False, "safe": True},
        {"id": "discord_cache", "label": "Discord 缓存", "path": os.path.join(local, "Discord", "Cache"), "default": False, "safe": True},
        {"id": "steam_logs", "label": "Steam 日志与缓存", "path": os.path.join(prog86, "Steam", "logs"), "default": False, "safe": True},
        {"id": "nuget", "label": "NuGet 包缓存", "path": os.path.join(home, ".nuget", "packages"), "default": False, "safe": True},
        {"id": "pip_cache", "label": "pip 缓存", "path": os.path.join(local, "pip"), "default": False, "safe": True},
        # --- DISM++ / HiBit 风格的缓存清理（着色器缓存、网络缓存等）---
        {"id": "d3d_shader", "label": "DirectX 着色器缓存 (D3DSCache)", "path": os.path.join(local, "D3DSCache"), "default": False, "safe": True},
        {"id": "d3d11_shader", "label": "DirectX 11 缓存", "path": os.path.join(local, "Microsoft", "D3D11"), "default": False, "safe": True},
        {"id": "nv_dx_cache", "label": "NVIDIA 着色器缓存", "path": os.path.join(local, "NVIDIA", "DXCache"), "default": False, "safe": True},
        {"id": "inetcache", "label": "IE/Edge 临时网络缓存 (INetCache)", "path": os.path.join(local, "Microsoft", "Windows", "INetCache"), "default": False, "safe": True},
        # --- aggressive, only in 深度清理 ---
        {"id": "minidump", "label": "内存转储 (Minidump)", "path": os.path.join(windir, "Minidump"), "default": False, "safe": False, "aggressive": True},
        {"id": "defender_quar", "label": "Defender 隔离历史", "path": os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Microsoft", "Windows Defender", "Scans", "History"), "default": False, "safe": False, "aggressive": True},
    ]
    from ..tweaks.system_tools import defender_guard_off

    guard_off = defender_guard_off()
    out: list[dict] = []
    for t in targets:
        if not _is_usable_target(t.get("path")):
            # 不静默丢弃：一个"消失的清理目标"和"被拒绝的相对路径"是两件事，
            # 后者必须能在日志里查到原因（否则用户以为功能坏了）。
            logger.warning("清理目标路径不是绝对路径，已跳过：%r (id=%s)",
                           t.get("path"), t.get("id"))
            continue
        # 护栏（Defender 拍板「保留但加护栏」）：Defender 相关目标默认不列入，
        # 连"扫给你看"都不做 —— 删隔离历史会让取证线索消失，不该出现在默认清单里。
        if t["id"] == "defender_quar" and guard_off:
            continue
        out.append(t)
    return out


def scan(deep: bool = False) -> list[dict]:
    """Return ``[{"id","label","path","size","count","default","safe"}]`` for each target.

    When ``deep`` is True, aggressive locations (e.g. minidumps, defender
    quarantine) are included as well.
    """
    results = []
    for t in _candidate_targets():
        if t.get("aggressive") and not deep:
            continue
        size, count = _measure(t["path"], t.get("pattern", "*"))
        results.append(
            {
                "id": t["id"],
                "label": t["label"],
                "path": t["path"],
                "size": size,
                "count": count,
                "default": t["default"] and not t.get("aggressive"),
                "safe": t.get("safe", True),
            }
        )
    return results


def clean_component_store() -> dict:
    """Run DISM component-store cleanup (DISM++ 风格). Needs admin."""
    try:
        r = subprocess.run(
            ["dism", "/Online", "/Cleanup-Image", "/StartComponentCleanup"],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=300,
        )
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "未知错误"
            return {"ok": False, "msg": "组件商店清理失败：" + tail}
        return {"ok": True, "msg": "已清理 WinSxS 组件商店"}
    except Exception as exc:
        return {"ok": False, "msg": f"组件商店清理失败：{exc}"}


def empty_recycle_bin() -> dict:
    """Empty all recycle bins via PowerShell. Best-effort; reports outcome."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Clear-RecycleBin -Force -Confirm:$false"],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=60,
        )
        if r.returncode != 0:
            tail = (r.stderr or r.stdout or "").strip().splitlines()
            detail = tail[-1] if tail else f"exit={r.returncode}"
            return {"ok": False, "msg": f"清空回收站失败：{detail}"}
        return {"ok": True, "msg": "已清空回收站"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "msg": "清空回收站超时"}
    except Exception as exc:
        return {"ok": False, "msg": f"清空回收站失败：{exc}"}


def dism_restore_health() -> dict:
    """运行 DISM /Online /Cleanup-Image /RestoreHealth 修复系统映像（WinUtil/Wintoys 风格）。"""
    try:
        r = subprocess.run(
            ["dism", "/Online", "/Cleanup-Image", "/RestoreHealth"],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=600,
        )
        tail = ((r.stderr or r.stdout or "").strip().splitlines() or ["未知结果"])[-1]
        if r.returncode != 0:
            return Result(ok=False, msg=f"DISM 映像修复失败（rc={r.returncode}）：{tail}").as_dict()
        return Result(ok=True, msg=f"DISM 映像健康修复完成：{tail}").as_dict()
    except subprocess.TimeoutExpired:
        return Result(ok=False, msg="DISM 映像修复超时（600s）").as_dict()
    except Exception as exc:
        logger.warning("dism_restore_health failed: %s", exc)
        return Result(ok=False, msg=f"DISM 映像修复失败：{exc}").as_dict()


def sfc_scannow() -> dict:
    """运行 sfc /scannow 扫描并修复系统受保护文件（WinUtil/Wintoys 风格）。"""
    try:
        r = subprocess.run(
            ["sfc", "/scannow"],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=600,
        )
        lines = [ln.strip() for ln in ((r.stdout or "") + "\n" + (r.stderr or "")).splitlines() if ln.strip()]
        tail = lines[-1] if lines else f"exit={r.returncode}"
        if r.returncode != 0:
            return Result(ok=False, msg=f"SFC 扫描未完成（rc={r.returncode}）：{tail}").as_dict()
        return Result(ok=True, msg=f"SFC 系统文件校验完成：{tail}").as_dict()
    except subprocess.TimeoutExpired:
        return Result(ok=False, msg="SFC 系统文件校验超时（600s）").as_dict()
    except Exception as exc:
        logger.warning("sfc_scannow failed: %s", exc)
        return Result(ok=False, msg=f"SFC 系统文件校验失败：{exc}").as_dict()


def _measure(path: str, pattern: str = "*") -> tuple[int, int]:
    total = 0
    count = 0
    if not path or not os.path.isdir(path):
        return 0, 0
    # 根目录本身是 junction/symlink 时不计量：白名单只授权真实目录。
    if _is_reparse_point(path):
        return 0, 0
    try:
        for root, dirs, files in os.walk(path):
            # topdown=True：过滤 dirs 才能真正阻止再深入 reparse 子目录。
            _prune_reparse(root, dirs)
            for f in files:
                if pattern != "*" and not fnmatch.fnmatch(f.lower(), pattern.lower()):
                    continue
                fp = os.path.join(root, f)
                if _is_reparse_point(fp):
                    continue
                try:
                    total += os.path.getsize(fp)
                    count += 1
                except OSError:
                    continue
    except OSError as exc:
        logger.warning("scan error %s: %s", path, exc)
    return total, count


def clean(selected_ids: list[str]) -> dict:
    """Delete files under the selected targets. Returns a summary dict.

    The pseudo-target ``recycle`` empties all recycle bins instead of walking
    a directory.

    仅删除白名单目录下的普通文件；junction / 符号链接自身与其指向的内容
    一律不碰（防止 TEMP 内 junction 指向系统目录时被误删）。
    """
    removed_files = 0
    freed_bytes = 0
    errors = 0

    if "recycle" in selected_ids:
        res = empty_recycle_bin()
        if not res["ok"]:
            errors += 1
        selected_ids = [i for i in selected_ids if i != "recycle"]

    targets = {t["id"]: t for t in _candidate_targets() if t["id"] in selected_ids}
    for t in targets.values():
        path = t["path"]
        pattern = t.get("pattern", "*")
        # 再核一次绝对性：`_candidate_targets()` 已经过滤过，但删除是不可逆动作，
        # 不该把安全性寄托在"上游一定没改错"上（这道闸本身也要能被测试打到）。
        if not _is_usable_target(path) or not os.path.isdir(path):
            continue
        # 根目录是 reparse point：跳过整个目标，绝不沿链接删除。
        if _is_reparse_point(path):
            continue
        # 必须 topdown=True：topdown=False 时修改 dirs 无法阻止 walk
        # 先递归进 junction 再 yield 父节点（旧实现即此穿透路径）。
        all_dirs: list[str] = []
        for root, dirs, files in os.walk(path, topdown=True):
            _prune_reparse(root, dirs)
            all_dirs.extend(os.path.join(root, d) for d in dirs)
            for f in files:
                if pattern != "*" and not fnmatch.fnmatch(f.lower(), pattern.lower()):
                    continue
                fp = os.path.join(root, f)
                if _is_reparse_point(fp):
                    continue
                try:
                    sz = os.path.getsize(fp)
                    os.remove(fp)
                    removed_files += 1
                    freed_bytes += sz
                except OSError:
                    errors += 1
        # 自底向上移除变空的真实目录；reparse 目录永不 rmdir。
        for d in sorted(all_dirs, key=len, reverse=True):
            if _is_reparse_point(d):
                continue
            try:
                if not os.listdir(d):
                    os.rmdir(d)
            except OSError as exc:
                logger.debug("rmdir skipped %s: %s", d, exc)
    return {"removed": removed_files, "freed": freed_bytes, "errors": errors}


fmt_size = fsutil.fmt_size
