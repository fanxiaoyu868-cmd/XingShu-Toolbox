# -*- coding: utf-8 -*-
"""C 盘 / 系统盘大文件与空间占用透视引擎（WizTree / SpaceSniffer 思路）。

仅做快速只读目录汇总（跳过符号链接与 Junction 防重复统计与死循环）；
删除入口严格排除 Windows 核心系统目录，仅允许用户二次确认后清除指定大文件或已知大体积残留。
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from ...core.log import get_logger
from ...core.result import Result
from .scanner import fmt_size

logger = get_logger()

_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_SKIP_NAMES = frozenset({
    "system volume information",
    "$winreagent",
    "recovery",
    "documents and settings",
})

_PROTECTED_SYSTEM_PREFIXES = (
    r"\windows\system32",
    r"\windows\syswow64",
    r"\windows\winsxs",
    r"\windows\boot",
    r"\program files\windowsapps",
)


def _is_reparse(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR)
    except OSError:
        return True


def _classify_path(path: str) -> str:
    low = path.lower()
    if low.endswith("windows.old") or "\\windows.old\\" in low:
        return "旧系统备份 (Windows.old)"
    if low.endswith("hiberfil.sys"):
        return "休眠文件 (关闭休眠可释放)"
    if low.endswith("pagefile.sys") or low.endswith("swapfile.sys"):
        return "系统虚拟内存分页"
    if "\\nvidia corporation\\downloader" in low or "\\nvidia\\" in low and low.endswith(".exe"):
        return "显卡驱动下载解包残留"
    if "\\softwaredistribution\\download" in low:
        return "Windows 更新缓存"
    if "\\temp\\" in low or low.endswith("\\temp"):
        return "临时文件目录"
    if low.endswith((".iso", ".wim", ".esd", ".gho", ".vhd", ".vhdx", ".zip", ".7z", ".rar")):
        return "镜像 / 压缩大文件"
    if low.endswith((".log", ".dmp", ".mdmp", ".etl")):
        return "日志 / 转储文件"
    return "常规大体积内容"


def _is_safe_to_delete(path: str) -> tuple[bool, str]:
    """判断路径是否允许用户主动删除（拦截系统关键核心目录）。"""
    p = Path(path)
    if not p.exists():
        return False, "文件已不存在"
    if p.is_dir():
        return False, "为防误删，透视视图暂仅支持单文件删除；大目录请点「打开位置」自行核实处理"
    norm = str(p.resolve()).lower()
    # 拒绝直接删系统盘根目录重要系统文件（hiberfil / pagefile 等需由系统策略开关关闭）
    base_name = p.name.lower()
    if base_name in ("hiberfil.sys", "pagefile.sys", "swapfile.sys", "bootmgr"):
        return False, f"{base_name} 受系统占用，请前往「系统与去臃肿 -> 系统设置」关闭休眠或调整分页"
    for prefix in _PROTECTED_SYSTEM_PREFIXES:
        if prefix in norm:
            return False, "受保护的 Windows 核心系统路径，禁止直接删除"
    return True, ""


def list_fixed_drives() -> list[str]:
    """枚举本机可用的固定磁盘盘符，优先把系统盘放第一位。"""
    sys_drive = (os.environ.get("SystemDrive", "C:") + os.sep).upper()
    drives: list[str] = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{letter}:\\"
        if os.path.isdir(root):
            drives.append(root)
    if sys_drive in drives:
        drives.remove(sys_drive)
        drives.insert(0, sys_drive)
    return drives or [sys_drive]


def analyze_drive(
    root_path: str = "",
    *,
    max_depth: int = 3,
    top_n: int = 25,
    min_file_mb: int = 50,
    max_entries: int = 250000,
) -> dict:
    """快速扫描指定盘符或目录的空间占用 Top 目录与大文件。"""
    target = (root_path or "").strip() or (os.environ.get("SystemDrive", "C:") + os.sep)
    if not os.path.isdir(target):
        return Result(False, f"目录不存在：{target}", extra={"items": []}).as_dict()

    try:
        usage = shutil.disk_usage(target)
        total_bytes = int(usage.total)
        used_bytes = int(usage.used)
        free_bytes = int(usage.free)
    except OSError as exc:
        logger.warning("disk_usage(%s) failed: %s", target, exc)
        total_bytes = used_bytes = free_bytes = 0

    min_bytes = max(1, int(min_file_mb)) * 1024 * 1024
    dir_totals: dict[str, int] = {}
    large_files: list[dict] = []
    scanned_files = 0
    truncated = False

    def _walk(cur: str, depth: int, bucket_dir: str | None) -> int:
        nonlocal scanned_files, truncated
        subtotal = 0
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if scanned_files >= max_entries:
                        truncated = True
                        break
                    name_low = entry.name.lower()
                    if name_low in _SKIP_NAMES:
                        continue
                    if _is_reparse(entry):
                        continue
                    try:
                        if entry.is_file(follow_symlinks=False):
                            sz = int(entry.stat(follow_symlinks=False).st_size)
                            subtotal += sz
                            scanned_files += 1
                            if sz >= min_bytes:
                                can_del, hint = _is_safe_to_delete(entry.path)
                                large_files.append({
                                    "path": entry.path,
                                    "name": entry.name,
                                    "size_bytes": sz,
                                    "size_fmt": fmt_size(sz),
                                    "category": _classify_path(entry.path),
                                    "deletable": can_del,
                                    "hint": hint or "可右键定位或确认删除",
                                })
                        elif entry.is_dir(follow_symlinks=False):
                            sub_bucket = entry.path if depth < 2 else (bucket_dir or entry.path)
                            sub_sz = _walk(entry.path, depth + 1, sub_bucket) if depth < max_depth + 3 else 0
                            subtotal += sub_sz
                            if depth <= 2:
                                dir_totals[entry.path] = dir_totals.get(entry.path, 0) + sub_sz
                    except OSError:
                        continue
        except OSError:
            return 0
        return subtotal

    _walk(target, 0, None)

    denom = float(used_bytes or sum(dir_totals.values()) or 1)
    sorted_dirs = sorted(dir_totals.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    top_dirs = [
        {
            "path": path,
            "size_bytes": sz,
            "size_fmt": fmt_size(sz),
            "share_pct": round(min(100.0, (sz / denom) * 100.0), 1),
            "category": _classify_path(path),
        }
        for path, sz in sorted_dirs
        if sz > 0
    ]
    large_files.sort(key=lambda x: x["size_bytes"], reverse=True)
    large_files = large_files[:top_n]

    free_pct = round((free_bytes / total_bytes) * 100.0, 1) if total_bytes else 0.0
    note = "（目录数极大，已快速采样封顶）" if truncated else ""
    msg = (
        f"扫描 {target} 完成：{scanned_files} 个文件，已发现 {len(large_files)} 个 >= {min_file_mb}MB 大文件{note}。"
    )
    return Result(
        True,
        msg,
        extra={
            "root": target,
            "total_bytes": total_bytes,
            "used_bytes": used_bytes,
            "free_bytes": free_bytes,
            "free_pct": free_pct,
            "scanned_files": scanned_files,
            "top_dirs": top_dirs,
            "large_files": large_files,
        },
    ).as_dict()


def open_in_explorer(path: str) -> dict:
    """在 Windows 资源管理器中选中并打开文件或目录位置。"""
    p = Path(path)
    if not p.exists():
        return Result(False, f"路径已不存在：{path}").as_dict()
    try:
        arg = f"/select,{p}" if p.is_file() else str(p)
        subprocess.Popen(
            ["explorer.exe", arg] if p.is_file() else ["explorer.exe", str(p)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return Result(True, f"已在资源管理器中定位：{p.name}").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("open_in_explorer(%s) failed: %s", path, exc)
        return Result(False, f"打开资源管理器失败：{exc}").as_dict()


def delete_large_file(path: str) -> dict:
    """删除单个用户显式选定的非系统核心大文件。"""
    ok, reason = _is_safe_to_delete(path)
    if not ok:
        return Result(False, reason).as_dict()
    try:
        sz = os.path.getsize(path)
        os.remove(path)
        return Result(True, f"已删除 {os.path.basename(path)}（释放 {fmt_size(sz)}）", extra={"freed": sz}).as_dict()
    except OSError as exc:
        return Result(False, f"删除失败（可能正被占用或需管理员权限）：{exc}").as_dict()
