"""《三角洲行动》PSO 缓存检测与清理。

功能还原自上传样本「DeltaForcePSOCleaner.exe / Champion OS 三角洲 PSO 缓存清理器」：
自动探测 WeGame / Steam 及卸载注册表里的游戏安装位置，定位 DeltaForce/Saved 下的
PSO 缓存目录，清理时保留 *.ini 配置文件，默认移动回收站、可永久删除。

* 存储目录：%LocalAppData%\\烬工具箱\\delta_pso.json（记住手动选择的目录）
"""
from __future__ import annotations

from ...core import fsutil
from ...core import paths
from ...core.log import get_logger
import json

logger = get_logger()
import os
import re
import shutil
import winreg
from pathlib import Path

_DATA_DIR = paths.app_data_dir()
_CONFIG = os.path.join(_DATA_DIR, "delta_pso.json")

# PSO 缓存目录名（样本内出现 PSOCach，真实目录常为 PSOCache，两者都探测）
_CACHE_NAMES = ("PSOCach", "PSOCache")


def _read_custom() -> str:
    try:
        with open(_CONFIG, encoding="utf-8") as fh:
            return json.load(fh).get("saved_dir", "")
    except Exception:
        return ""


def _write_custom(saved_dir: str) -> None:
    try:
        os.makedirs(os.path.dirname(_CONFIG), exist_ok=True)
        with open(_CONFIG, "w", encoding="utf-8") as fh:
            json.dump({"saved_dir": saved_dir}, fh)
    except Exception as exc:  # noqa: BLE001
        logger.debug("save psocleaner config failed: %s", exc)


def _saved_candidates() -> list[Path]:
    """枚举所有可能的 DeltaForce\\Saved 目录（固定路径 + 卸载注册表 + 自定义）。"""
    found: list[Path] = []
    seen: set[str] = set()

    def push(saved: Path) -> None:
        if saved.is_dir() and str(saved) not in seen:
            seen.add(str(saved))
            found.append(saved)

    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    pf64 = os.environ.get("ProgramFiles") or r"C:\Program Files"
    local = paths.local_appdata()
    store_roots = [
        Path(pf86) / r"WeGameApps\rail_apps\DeltaForce(2001918)",
        Path(pf64) / r"WeGameApps\rail_apps\DeltaForce(2001918)",
        Path(pf86) / r"Steam\steamapps\common\Delta Force",
        Path(pf64) / r"Steam\steamapps\common\Delta Force",
    ]
    for root in store_roots:
        if not root.is_dir():
            continue
        for rel in ("DeltaForce", "Game\\DeltaForce"):
            push(root / rel / "Saved")

    # UE 项目数据目录（PSO/着色器缓存最常见存放位置）：
    # %LOCALAPPDATA%\DeltaForce\Saved\PSOCache
    if local:
        for rel in ("DeltaForce", r"DeltaForce\Game", "WeGame", r"WeGame\rail_apps\DeltaForce(2001918)"):
            root = Path(local) / rel
            if root.is_dir():
                push(root / "Saved")

    # 卸载注册表：以 Delta Force 相关安装目录推导 Saved
    uninstall = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, sub in uninstall:
        try:
            with winreg.OpenKey(hive, sub) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        sk = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(key, sk) as k:
                            values = {
                                n: d for n, d, _ in
                                (winreg.EnumValue(k, j) for j in range(winreg.QueryInfoKey(k)[1]))
                            }
                    except OSError:
                        continue
                    name = values.get("DisplayName", "") or ""
                    loc = values.get("InstallLocation", "") or values.get("InstallSource", "") or ""
                    if not loc:
                        # 部分游戏（尤其 WeGame）不写 InstallLocation：从卸载程序
                        # 路径推导安装目录（取到「路径\xxx.exe」中的路径部分）。
                        for ukey in ("UninstallString", "QuietUninstallString"):
                            u = values.get(ukey, "") or ""
                            m = re.search(r'^"?([A-Za-z]:[\\/][^\\/"]*[\\/])[^\\/"]*\.exe', u, re.IGNORECASE)
                            if m:
                                loc = m.group(1).rstrip("\\/")
                                break
                    if not loc:
                        continue
                    # 显示名或安装路径命中即视为 Delta Force（覆盖 WeGame / 非中文名安装）
                    name_l = name.lower()
                    loc_l = loc.lower()
                    if not ("delta" in name_l or "三角洲" in name_l
                            or "deltaforce" in loc_l.replace(" ", "")
                            or "delta force" in loc_l):
                        continue
                    root = Path(loc)
                    for rel in ("", "DeltaForce", "Game\\DeltaForce"):
                        push(root / rel / "Saved")
        except OSError:
            continue

    custom = _read_custom()
    if custom:
        push(Path(custom))
    return found


def detect() -> dict:
    """识别全部 PSOCache 目录（可能多处：Steam / WeGame / LocalAppData）。

    返回 ``{found, total_mb, caches:[{cache,saved,size_mb}], cache, saved, size_mb}``，
    其中 ``cache/saved/size_mb`` 为第一处命中（保持向后兼容）。
    """
    caches: list[dict] = []
    total = 0
    for saved in _saved_candidates():
        for name in _CACHE_NAMES:
            cache = saved / name
            if cache.is_dir():
                size = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file())
                size_mb = round(size / 1048576, 1)
                total += size_mb
                caches.append({"cache": str(cache), "saved": str(saved), "size_mb": size_mb})
                break
    if not caches:
        return {"found": False, "caches": [], "total_mb": 0,
                "cache": None, "saved": None, "size_mb": 0}
    first = caches[0]
    return {
        "found": True,
        "caches": caches,
        "total_mb": round(total, 1),
        "cache": first["cache"],
        "saved": first["saved"],
        "size_mb": first["size_mb"],
    }


def set_custom_dir(picked: str) -> dict:
    """把用户选择的目录规整为 Saved 目录并记住。"""
    p = Path(picked)
    if p.name in _CACHE_NAMES:
        p = p.parent
    if p.name == "Saved":
        target = p
    elif (p / "Saved").is_dir():
        target = p / "Saved"
    else:
        try:
            for child in p.iterdir():
                if child.is_dir() and (child / "Saved").is_dir():
                    target = child / "Saved"
                    break
            else:
                return {"ok": False, "msg": "所选目录里未找到 DeltaForce\\Saved 结构"}
        except OSError as exc:
            return {"ok": False, "msg": f"无法读取所选目录：{exc}"}
    _write_custom(str(target))
    return {"ok": True, "msg": f"已记住目录：{target}"}


def clean(recycle: bool = True) -> dict:
    """清理所有检测到的 PSO 缓存，跳过 *.ini；返回清理条目数与总大小。"""
    det = detect()
    if not det["found"]:
        return {"ok": False, "msg": "未找到 DeltaForce PSO 缓存目录"}
    total_removed = total_kept = total_skipped = 0
    cleaned_dirs = 0
    for entry in det["caches"]:
        cache = Path(entry["cache"])
        kept = removed = skipped = 0
        for item in list(cache.iterdir()):
            if _is_reparse_point(item):
                # 跳过 junction / 符号链接，避免永久删除时跟随并误删链接目标。
                skipped += 1
                continue
            if item.is_file() and item.suffix.lower() == ".ini":
                kept += 1
                continue
            try:
                _remove(item, recycle)
                removed += 1
            except OSError:
                return {"ok": False, "msg": f"清理失败：{item}"}
        total_removed += removed
        total_kept += kept
        total_skipped += skipped
        cleaned_dirs += 1
    return {
        "ok": True,
        "msg": (f"已清理 {cleaned_dirs} 处 PSO 缓存（{total_removed} 项；保留 {total_kept} 个配置文件；"
                + (f"跳过 {total_skipped} 个链接项；" if total_skipped else "")
                + f"已{'移入回收站' if recycle else '永久删除'}）"),
    }


#: 判据只有一份（`core/fsutil.py`）。这里原来是 `path.stat()` —— 会解析 junction、
#: 恒返回 False，等于"守卫在、眼睛没有"。口径与踩坑记录见该模块 docstring。
_is_reparse_point = fsutil.is_reparse_point


def _remove(item: Path, recycle: bool) -> None:
    if not recycle:
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
        return
    # 移入回收站（SHFileOperationW，带 FOF_ALLOWUNDO）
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
    src = str(item) + "\0\0"
    op = ShOp(None, FO_DELETE, src, None, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT, 0, None, None)
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))