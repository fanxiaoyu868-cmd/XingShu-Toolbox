"""游戏 DLSS DLL 管理（参考 dlss-swapper 的思路）。

dlss-swapper 的核心能力是：扫描已安装游戏自带的 DLSS DLL、显示其版本，
并把游戏的 DLL 换成其它版本（自动备份原始 DLL，可随时还原）。

扫描策略（v1.2.24，对齐常见桌面安装形态）：
1. **注册表定位** Steam / Epic / EA / Ubisoft / Rockstar 等启动器；
2. **解析** Steam ``libraryfolders.vdf`` 全部磁盘库；
3. **固定盘符** 上常见的 ``\\steamapps\\common``、``\\Epic Games``、
   ``\\XboxGames``、``\\Games`` 等库根；
4. **独立安装目录**（如 ``D:\\Delta Force``）：在每个固定盘的一级目录下
   按文件名深度搜索 ``nvngx_dlss*.dll``——这类 UE/定制启动器游戏
   不在任何官方库清单里，旧实现会漏扫。

不联网、不下载任何文件；替换前自动 ``.jinbak`` 备份。
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from ...core.log import get_logger
from .nvapi import _DLSS_OVERRIDE_DIR, _PACKAGE_TYPES, dlss_dll_version

logger = get_logger()

#: 受支持的 DLSS DLL 文件名（nvngx_dlss*.dll 家族）
_DLL_NAMES = tuple(_PACKAGE_TYPES)

#: 启动器注册表：(hive 路径, 值名, 是否 WOW64 优先) → 父目录推断规则
_REG_STEAM = (
    r"SOFTWARE\WOW6432Node\Valve\Steam",
    r"SOFTWARE\Valve\Steam",
    r"SOFTWARE\WOW6432Node\Valve\Steam",
)
_REG_EPIC = (
    r"SOFTWARE\WOW6432Node\EpicGames\EpicGamesLauncher",
    r"SOFTWARE\EpicGames\EpicGamesLauncher",
)
_REG_UBI = (
    r"SOFTWARE\WOW6432Node\Ubisoft\Launcher",
    r"SOFTWARE\Ubisoft\Launcher",
)
_REG_EA = (
    r"SOFTWARE\WOW6432Node\EA Games",
    r"SOFTWARE\EA Games",
    r"SOFTWARE\WOW6432Node\Origin",
    r"SOFTWARE\Origin",
)

#: 每个根目录的扫描深度上限（DLSS DLL 通常位于游戏目录下 3–8 层；
#: 独立安装的 UE 游戏可能深至 Plugins\\Runtime\\Nvidia\\DLSS\\...）
_MAX_DEPTH = 12
#: 每个根目录最多扫描的文件数（防御性上限）
_MAX_FILES = 40000


def _is_processable_dir(name: str) -> bool:
    """是否允许 os.walk 进入。

    注意：**不能**把 ``nvidia`` 放进黑名单——独立安装的 UE 游戏常把
    DLSS 放在 ``Plugins\\Runtime\\Nvidia\\...``。此处只排除系统/缓存目录。
    """
    low = name.lower()
    skip = {
        "windows", "appdata", "common files", "programdata", "node_modules",
        "$recycle.bin", "system volume information", "winrar", "7-zip",
        "$windows.~bt", "$windows.~ws", "onedrive", "dropbox", "google drive",
        "intel", "amd", "realtek", ".git", "__pycache__",
    }
    return low not in skip and not low.startswith("$")


def _reg_install_path(subkeys: tuple[str, ...], value: str = "InstallPath") -> str | None:
    import winreg

    for sub in subkeys:
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, sub) as key:
                    val, _ = winreg.QueryValueEx(key, value)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
            except OSError:
                continue
    return None


def _steam_from_registry() -> list[str]:
    paths: list[str] = []
    p = _reg_install_path(_REG_STEAM)
    if p:
        paths.append(p)
    # 常见默认
    for default in (
        r"C:\Program Files (x86)\Steam",
        r"C:\Program Files\Steam",
        r"D:\Steam",
        r"D:\SteamLibrary",
    ):
        if os.path.isdir(default):
            paths.append(default)
    return paths


def _parse_libraryfolders(steam_root: str) -> list[str]:
    """从 Steam 安装根解析 libraryfolders.vdf → 所有 steamapps\\common。"""
    out: list[str] = []
    vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    if not os.path.isfile(vdf):
        # 直接把安装根当库
        common = os.path.join(steam_root, "steamapps", "common")
        if os.path.isdir(common):
            out.append(common)
        return out
    try:
        text = Path(vdf).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for m in re.finditer(r'"path"\s*"([^"]+)"', text):
        base = m.group(1).replace("\\\\", "\\")
        common = os.path.join(base, "steamapps", "common")
        if os.path.isdir(common):
            out.append(common)
    return out


def _epic_roots() -> list[str]:
    roots: list[str] = []
    # Epic 安装位置本身不一定是游戏库；游戏常在其同级或 Epic Games 目录
    launcher = _reg_install_path(_REG_EPIC, "InstallLocation") or _reg_install_path(_REG_EPIC, "AppDataPath")
    for base in (
        launcher,
        r"C:\Program Files\Epic Games",
        r"C:\Program Files (x86)\Epic Games",
        r"D:\Epic Games",
        r"E:\Epic Games",
        r"D:\Program Files\Epic Games",
    ):
        if base and os.path.isdir(base):
            roots.append(base)
    return roots


def _launcher_extra_roots() -> list[str]:
    """EA / Ubisoft / Rockstar / Xbox / GOG / Battle.net / Riot 等常见库。"""
    roots: list[str] = []
    candidates = [
        # EA
        r"C:\Program Files\EA Games",
        r"C:\Program Files (x86)\EA Games",
        r"D:\EA Games",
        r"D:\Origin Games",
        # Ubisoft
        r"C:\Program Files (x86)\Ubisoft\Ubisoft Game Launcher\games",
        r"C:\Program Files\Ubisoft\Ubisoft Game Launcher\games",
        r"D:\Ubisoft\Ubisoft Game Launcher\games",
        r"D:\Ubisoft Games",
        # Rockstar
        r"C:\Program Files\Rockstar Games",
        r"D:\Rockstar Games",
        r"D:\GTAV",
        # Xbox / Game Pass（部分为文件夹形式）
        r"C:\XboxGames",
        r"D:\XboxGames",
        r"E:\XboxGames",
        # GOG / Battle.net / Riot / Amazon
        r"C:\Program Files (x86)\GOG Galaxy\Games",
        r"C:\Program Files (x86)\Battle.net",
        r"D:\Battle.net",
        r"D:\Riot Games",
        r"C:\Riot Games",
        r"D:\Amazon Games",
        r"C:\Program Files\Amazon Games",
        # 通用游戏目录习惯
        r"D:\Games",
        r"E:\Games",
        r"F:\Games",
        r"D:\Game",
        r"D:\Steam",
        r"E:\Steam",
        r"E:\SteamLibrary",
        r"F:\SteamLibrary",
        r"D:\Program Files (x86)\Steam\steamapps\common",
        r"D:\Program Files\Steam\steamapps\common",
    ]
    # 启动器注册表
    ubi = _reg_install_path(_REG_UBI, "InstallDir")
    if ubi:
        candidates.append(os.path.join(ubi, "games"))
        candidates.append(ubi)
    for c in candidates:
        if c and os.path.isdir(c):
            roots.append(c)
    return roots


def _fixed_drives() -> list[str]:
    """返回可用固定盘根（C:\\ D:\\ …），排除光驱/网络盘上明显非游戏路径。"""
    drives: list[str] = []
    import string

    for letter in string.ascii_uppercase:
        d = f"{letter}:\\"
        if os.path.isdir(d):
            drives.append(d)
    return drives


def _drive_library_roots() -> list[str]:
    """每个固定盘上常见的游戏库子路径。"""
    roots: list[str] = []
    patterns = (
        "steamapps\\common",
        "Steam\\steamapps\\common",
        "SteamLibrary\\steamapps\\common",
        "SteamLibrary2\\steamapps\\common",
        "Program Files (x86)\\Steam\\steamapps\\common",
        "Program Files\\Steam\\steamapps\\common",
        "Epic Games",
        "Program Files\\Epic Games",
        "Program Files (x86)\\Epic Games",
        "XboxGames",
        "Games",
        "Game",
        "Origin Games",
        "EA Games",
        "Ubisoft Games",
        "Rockstar Games",
        "Battle.net",
        "GOG Galaxy\\Games",
        "GOG Games",
        "Amazon Games",
    )
    for drive in _fixed_drives():
        for rel in patterns:
            p = os.path.normpath(os.path.join(drive, rel))
            if os.path.isdir(p):
                roots.append(p)
    return roots


def _discover_install_roots_for_fallback() -> list[str]:
    """独立安装盘：每个固定盘的一级游戏向目录（深度搜 nvngx）。

    例如 ``D:\\Delta Force`` 不在任何 Steam/Epic 清单里——把 D:\\\\ 下
    名称像游戏的目录也当作扫描根（一级目录 + 深度搜索）。
    仅对「非系统盘」与 C 盘特殊目录执行，避免翻 Windows。
    """
    roots: list[str] = []
    skip_top = {
        "windows", "program files", "program files (x86)", "programdata",
        "users", "recycler", "$recycle.bin", "system volume information",
        "appdata", "intel", "nvidia", "amd", "perflogs", "msocache",
        "recovery", "boot", "documents and settings",
    }
    for drive in _fixed_drives():
        try:
            for entry in os.scandir(drive):
                if not entry.is_dir(follow_symlinks=False):
                    continue
                name = entry.name.lower()
                if name in skip_top or name.startswith("$"):
                    continue
                # 过滤明显的非游戏顶层（太短或纯工具名）
                if name in {"git", "tmp", "temp", "ai", "ai_models", "weixin", "dingding", "学习", "c", "1"}:
                    continue
                roots.append(entry.path)
        except OSError:
            continue
    return roots


def library_roots() -> list[str]:
    """返回实际存在的游戏库扫描根目录。"""
    raw: list[str] = []

    # 1) Steam 注册表 + 默认 + libraryfolders
    for steam in _steam_from_registry():
        raw.extend(_parse_libraryfolders(steam))
        common = os.path.join(steam, "steamapps", "common")
        if os.path.isdir(common):
            raw.append(common)

    # 2) 其它启动器 / 通用库
    raw.extend(_epic_roots())
    raw.extend(_launcher_extra_roots())
    raw.extend(_drive_library_roots())

    # 3) 非标准独立安装（Delta Force 等）：一级目录深度搜
    raw.extend(_discover_install_roots_for_fallback())

    roots: list[str] = []
    seen: set[str] = set()
    for root in raw:
        root = os.path.normpath(root)
        if os.path.isdir(root) and root not in seen:
            seen.add(root)
            roots.append(root)
    return roots


def _game_name(root: str, dll_path: str) -> str:
    """取库根目录下的第一级子目录名作为游戏名。

    独立安装时 root 可能是游戏目录本身（如 ``D:\\Delta Force``），
    此时回退到含 Nvidia 插件的上级或父目录名。
    """
    try:
        rel = os.path.relpath(dll_path, root)
    except ValueError:
        return Path(dll_path).parent.name
    parts = [p for p in rel.split(os.sep) if p]
    if not parts:
        return Path(dll_path).parent.name
    # 若 root 即游戏根（dll 直接在 root 下或深度嵌套但无中间游戏文件夹名），
    # 且 parts[0] 看起来像引擎/插件路径，用 root 文件夹名。
    first = parts[0]
    if first.lower() in {
        "plugins", "engine", "binaries", "thirdparty", "nvngx",
        "streamline", "dx12", "win64", "win32", "x64", "x86",
    }:
        return Path(root).name or first
    return first


def _looks_like_system_or_cache(path: str) -> bool:
    parts = [p.lower() for p in Path(path).parts]
    banned = {"windows", "appdata", "programdata", "$recycle.bin", "system volume information"}
    return any(p in banned for p in parts)


def _scan_root(root: str, found: list[dict]) -> None:
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep)
        if depth >= _MAX_DEPTH:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if _is_processable_dir(d)]
        # 剪枝：系统目录
        if _looks_like_system_or_cache(dirpath):
            dirnames[:] = []
            continue
        for fn in filenames:
            low = fn.lower()
            if not low.endswith(".dll"):
                continue
            if low not in _DLL_NAMES:
                continue
            scanned += 1
            dll_path = os.path.join(dirpath, fn)
            version = dlss_dll_version(dll_path)
            if version is None:
                # 仍登记，版本未知也比漏扫好；UI 可显示「未知」
                version = "未知"
            found.append(
                {
                    "game": _game_name(root, dll_path),
                    "dll_path": dll_path,
                    "dll_name": fn,
                    "version": version,
                }
            )
            if scanned >= _MAX_FILES:
                return
        if scanned >= _MAX_FILES:
            return


def scan_games(extra_roots: list[str] | None = None) -> dict:
    """扫描全部游戏库，返回 ``{"ok", "games": [...], "msg"}``。

    ``extra_roots`` 为用户手动添加的额外目录（本次会话内有效）。
    结果按「游戏 + DLL 名 + 版本」去重，并保留原始路径。
    """
    roots = list(library_roots())
    for r in extra_roots or []:
        r = os.path.normpath(r)
        if os.path.isdir(r) and r not in roots:
            roots.append(r)
    found: list[dict] = []
    for root in roots:
        try:
            _scan_root(root, found)
        except OSError as exc:
            logger.warning("scan root %s failed: %s", root, exc)
    # 去重（同文件可能被多个根目录命中）
    seen: set[str] = set()
    games: list[dict] = []
    for g in found:
        key = os.path.normcase(g["dll_path"])
        if key in seen:
            continue
        seen.add(key)
        games.append(g)
    games.sort(key=lambda g: (g["game"].lower(), g["dll_name"], g["version"]))
    if not games:
        return {
            "ok": True,
            "games": [],
            "msg": "未在常见游戏库中发现 DLSS DLL，可点击「添加目录…」手动指定游戏目录。",
        }
    n_games = len({g["game"] for g in games})
    return {
        "ok": True,
        "games": games,
        "msg": f"发现 {len(games)} 处 DLSS DLL（约 {n_games} 款游戏，扫描 {len(roots)} 个根目录）。",
    }


# ---------------------------------------------------------------------------
# 备份 / 替换 / 还原
# ---------------------------------------------------------------------------
def _backup_path(dll_path: str) -> str:
    return dll_path + ".jinbak"


def has_backup(dll_path: str) -> bool:
    return os.path.isfile(_backup_path(dll_path))


def _atomic_copy(src: str, dst: str) -> None:
    """同目录临时文件 + os.replace，避免半截 DLL（ISS-005）。"""
    directory = os.path.dirname(dst) or "."
    fd, tmp = tempfile.mkstemp(prefix=".jin-tmp-", suffix=".dll", dir=directory)
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    except Exception:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)
        raise


def _backup_dll(dll_path: str) -> None:
    """把原始 DLL 备份为 ``<dll>.jinbak``（已存在则不覆盖；原子写）。"""
    if has_backup(dll_path):
        return
    _atomic_copy(dll_path, _backup_path(dll_path))


def swap_dll(dll_path: str, source_dll: str) -> dict:
    """把 ``dll_path`` 替换为 ``source_dll``（同类型 DLL）。"""
    dll_path = os.path.normpath(dll_path)
    source_dll = os.path.normpath(source_dll)
    if not os.path.isfile(dll_path):
        return {"ok": False, "msg": f"目标 DLL 不存在：{dll_path}"}
    if not os.path.isfile(source_dll):
        return {"ok": False, "msg": f"来源 DLL 不存在：{source_dll}"}
    if os.path.normcase(dll_path) == os.path.normcase(source_dll):
        return {"ok": False, "msg": "来源与目标为同一文件，无需替换"}
    if Path(dll_path).name.lower() != Path(source_dll).name.lower():
        return {
            "ok": False,
            "msg": f"类型不匹配：{Path(dll_path).name} 与 {Path(source_dll).name} 不是同一种 DLSS DLL",
        }
    ver = dlss_dll_version(source_dll)
    try:
        _backup_dll(dll_path)
        _atomic_copy(source_dll, dll_path)
    except PermissionError:
        return {
            "ok": False,
            "msg": "写入游戏目录失败，请以管理员身份运行后重试。",
        }
    except Exception as exc:
        return {"ok": False, "msg": f"替换失败：{exc}"}
    return {
        "ok": True,
        "msg": f"已替换 {Path(dll_path).name} 为 v{ver or '未知'}（原文件已备份为 .jinbak，可一键还原）",
    }


def restore_dll(dll_path: str) -> dict:
    """从 ``.jinbak`` 还原原始 DLL 并删除备份。"""
    dll_path = os.path.normpath(dll_path)
    bak = _backup_path(dll_path)
    if not os.path.isfile(bak):
        return {"ok": False, "msg": "该 DLL 没有备份，无法还原"}
    try:
        _atomic_copy(bak, dll_path)
        os.remove(bak)
    except PermissionError:
        return {"ok": False, "msg": "写入游戏目录失败，请以管理员身份运行后重试。"}
    except Exception as exc:
        return {"ok": False, "msg": f"还原失败：{exc}"}
    return {"ok": True, "msg": f"已还原 {Path(dll_path).name} 的原始 DLL"}


def available_versions() -> list[dict]:
    """返回全局覆盖目录中可用作替换来源的 DLL 列表（按版本降序）。"""
    sources: list[dict] = []
    if not _DLSS_OVERRIDE_DIR.is_dir():
        return sources
    try:
        for ver_dir in sorted(
            (d for d in _DLSS_OVERRIDE_DIR.iterdir() if d.is_dir()),
            key=lambda d: d.name,
            reverse=True,
        ):
            default_dir = ver_dir / "files" / "default"
            if not default_dir.is_dir():
                continue
            for dll in sorted(default_dir.glob("nvngx_dlss*.dll")):
                pkg = _PACKAGE_TYPES.get(dll.name.lower())
                if pkg:
                    sources.append(
                        {
                            "label": f"{pkg} v{ver_dir.name}",
                            "package": pkg,
                            "path": str(dll),
                        }
                    )
    except OSError as exc:
        logger.warning("list override versions failed: %s", exc)
    return sources
