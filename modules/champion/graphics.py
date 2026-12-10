"""三角洲优化 —— 着色器缓存管理。

管理 DirectX / NVIDIA 着色器缓存（NV_Cache、DXCache、D3DSCache），
查看占用并可安全清理（可移入回收站），清理后游戏会重新编译着色器。
"""
from __future__ import annotations

import contextlib
import os

from ...core import fsutil

_SHADER_DIRS = [
    (r"%ProgramData%\NVIDIA Corporation\NV_Cache", "NVIDIA 着色器缓存(NV_Cache)"),
    (r"%LOCALAPPDATA%\NVIDIA\DXCache", "NVIDIA DX 缓存(DXCache)"),
    (r"%LOCALAPPDATA%\D3DSCache", "DirectX 着色器缓存(D3DSCache)"),
]


def _expand(path: str) -> str:
    return os.path.expandvars(path)


#: 判据只有一份，见 `core/fsutil.py`（"必须 lstat" 这条本机实测过）。
_is_reparse_point = fsutil.is_reparse_point


def _children_to_delete(path: str) -> tuple[list[str], int]:
    """列出可删的子项，并把 reparse 子项挡在外面。

    单独抽出来只为一件事：让"junction 不会被交进删除函数"这一点**可测**
    （`shader_clear` 自己跑在真系统目录上，测试没法拿它当被测对象）。
    """
    kept: list[str] = []
    skipped = 0
    for name in list(os.listdir(path)):
        full = os.path.join(path, name)
        if _is_reparse_point(full):
            skipped += 1
            continue
        kept.append(full)
    return kept, skipped


# ------------------------------------------------------------------ 着色器缓存
def shader_status() -> dict:
    rows: list[dict] = []
    total = 0
    for tmpl, label in _SHADER_DIRS:
        path = _expand(tmpl)
        exists = os.path.isdir(path)
        size = 0
        if exists:
            for root, _, files in os.walk(path):
                for fn in files:
                    with contextlib.suppress(OSError):
                        size += os.path.getsize(os.path.join(root, fn))
        total += size
        rows.append({
            "label": label, "path": path, "exists": exists,
            "size_mb": round(size / 1048576, 1),
        })
    return {"rows": rows, "total_mb": round(total / 1048576, 1)}


def shader_clear(recycle: bool = True) -> dict:
    """清理已存在的着色器缓存文件（保留目录本身）。"""
    removed = 0
    skipped_link = 0
    errors: list[str] = []
    for tmpl, label in _SHADER_DIRS:
        path = _expand(tmpl)
        if not os.path.isdir(path):
            continue
        children, skipped = _children_to_delete(path)
        skipped_link += skipped
        for full in children:
            try:
                _remove_item(full, recycle)
                removed += 1
            except OSError as exc:
                errors.append(f"{label}:{os.path.basename(full)} {exc}")
    if errors:
        return {"ok": False, "msg": "清理完成但有失败项 " + "; ".join(errors[:4])}
    msg = (f"已清理 {removed} 项着色器缓存（{'移入回收站' if recycle else '永久删除'}）"
           + (f"；跳过 {skipped_link} 个链接项" if skipped_link else "") + "。")
    return {"ok": True, "msg": msg}


def _remove_item(full: str, recycle: bool) -> None:
    """按需求移入回收站或永久删除一个路径。"""
    import shutil
    if not recycle:
        if os.path.isdir(full):
            shutil.rmtree(full)
        else:
            os.remove(full)
        return
    # 移入回收站（SHFileOperationW，允许 UNDO）
    import ctypes
    from ctypes import wintypes

    class ShOp(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", wintypes.LPVOID),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_ALLOWUNDO = 0x40
    FOF_NOCONFIRMATION = 0x10
    FOF_SILENT = 0x4
    src = full + "\0\0"
    op = ShOp(None, FO_DELETE, src, None,
              FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT, 0, None, None)
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
