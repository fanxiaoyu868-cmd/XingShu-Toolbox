"""跨平台游戏库只读发现引擎（Steam / Epic / Riot / DLSS 兜底）。

仅执行只读目录与清单解析，不启动任何外部进程、不写注册表。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ...core.log import get_logger

logger = get_logger()

_SKIP_EXE_TOKENS = (
    "unins",
    "crash",
    "redist",
    "setup",
    "dxweb",
    "vcredist",
    "easyanticheat_setup",
    "battleye",
    "ue4prereq",
    "ueprereq",
    "dotnet",
    "helper",
    "report",
    "updater",
)


def _is_candidate_exe(name: str) -> bool:
    low = name.strip().lower()
    if not low.endswith(".exe"):
        return False
    return not any(tok in low for tok in _SKIP_EXE_TOKENS)


def _pick_main_exe(folder: Path) -> str | None:
    """从游戏安装目录两层深度内挑选最像主程序的 exe 文件名。"""
    if not folder.is_dir():
        return None
    best_name: str | None = None
    best_score = -1
    try:
        candidates: list[Path] = []
        for entry in folder.iterdir():
            if entry.is_file() and _is_candidate_exe(entry.name):
                candidates.append(entry)
            elif entry.is_dir() and entry.name.lower() not in ("_commonredist", "directx", "support", "logs"):
                try:
                    for sub in entry.iterdir():
                        if sub.is_file() and _is_candidate_exe(sub.name):
                            candidates.append(sub)
                        elif sub.is_dir() and sub.name.lower() in ("binaries", "win64"):
                            for deep in sub.rglob("*.exe"):
                                if _is_candidate_exe(deep.name):
                                    candidates.append(deep)
                except OSError as exc:
                    logger.debug("scan sub dir %s skipped: %s", entry, exc)
        for p in candidates:
            try:
                sz = p.stat().st_size
            except OSError:
                sz = 0
            low = p.name.lower()
            bonus = 50_000_000 if ("shipping" in low or "win64" in low) else 0
            score = sz + bonus
            if score > best_score:
                best_score = score
                best_name = p.name.lower()
    except OSError as exc:
        logger.debug("scan game dir %s skipped: %s", folder, exc)
    return best_name


def _scan_steam() -> list[dict]:
    out: list[dict] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam_path, _ = winreg.QueryValueEx(k, "SteamPath")
    except OSError as exc:
        logger.debug("Steam registry unavailable: %s", exc)
        return out

    base = Path(str(steam_path))
    lib_dirs: list[Path] = [base / "steamapps"]
    vdf = base / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                p = Path(m.group(1).replace("\\\\", "\\")) / "steamapps"
                if p not in lib_dirs and p.is_dir():
                    lib_dirs.append(p)
        except OSError as exc:
            logger.debug("read libraryfolders.vdf failed: %s", exc)

    seen_exe: set[str] = set()
    for s_dir in lib_dirs:
        if not s_dir.is_dir():
            continue
        for acf in s_dir.glob("appmanifest_*.acf"):
            try:
                txt = acf.read_text(encoding="utf-8", errors="ignore")
                name_m = re.search(r'"name"\s+"([^"]+)"', txt)
                inst_m = re.search(r'"installdir"\s+"([^"]+)"', txt)
                if not name_m or not inst_m:
                    continue
                game_dir = s_dir / "common" / inst_m.group(1)
                exe = _pick_main_exe(game_dir)
                if exe and exe not in seen_exe:
                    seen_exe.add(exe)
                    out.append({"exe": exe, "name": name_m.group(1), "source": "Steam"})
            except OSError as exc:
                logger.debug("parse acf %s failed: %s", acf, exc)
    return out


def _scan_epic() -> list[dict]:
    out: list[dict] = []
    manifest_dir = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if not manifest_dir.is_dir():
        return out
    seen_exe: set[str] = set()
    for item in manifest_dir.glob("*.item"):
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
            if not isinstance(data, dict):
                continue
            launch = os.path.basename(str(data.get("LaunchExecutable") or "")).strip().lower()
            if not _is_candidate_exe(launch) or launch in seen_exe:
                continue
            seen_exe.add(launch)
            title = str(data.get("DisplayName") or launch).strip()
            out.append({"exe": launch, "name": title, "source": "Epic"})
        except (OSError, ValueError) as exc:
            logger.debug("parse epic manifest %s failed: %s", item, exc)
    return out


def discover_installed_games(dlss_games: list[dict] | None = None) -> list[dict]:
    """发现本机已安装游戏（Steam + Epic + DLSS 已扫目录），按 exe 去重。"""
    found: list[dict] = []
    seen: set[str] = set()

    for entry in _scan_steam() + _scan_epic():
        exe = entry["exe"].lower()
        if exe not in seen:
            seen.add(exe)
            found.append(entry)

    for g in dlss_games or ():
        d = os.path.dirname(str(g.get("dll_path") or ""))
        if not d:
            continue
        exe = _pick_main_exe(Path(d))
        if exe and exe not in seen:
            seen.add(exe)
            found.append({
                "exe": exe,
                "name": str(g.get("game") or os.path.splitext(exe)[0]),
                "source": "DLSS目录",
            })

    return found
