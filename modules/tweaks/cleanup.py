"""运行时内存与缓存清理：工作集收缩（EmptyWorkingSet）+ 缓存文件删除 + 自动阈值触发。

clean-room 移植 MoBai ``MainController.Memory``（GPL-3.0）概念：仅使用公开的
Win32 / Psapi API 与常规文件枚举逻辑，不复制其源码。

对外函数：
- ``memory_status()``            当前内存使用快照（已用 / 可用 / 总 / 百分比）
- ``run_cleanup(deep)``          一次完整清理（删缓存 + 收缩工作集），返回统计
- ``load_options / save_options`` 自动清理配置持久化（%LOCALAPPDATA%\\烬工具箱）

安全边界：
- 跳过系统关键进程（注册表为驱动的 pseudo 进程、dwm、explorer、svchost 等）
- 跳过与工具同会话之外的其他会话进程
- 简单模式不收缩带可见主窗口的前台应用（避免影响正在使用的程序）
- 缓存删除跳过重解析点（符号链接 / junction），不跟随
"""
from __future__ import annotations

import contextlib
from ...core import fsutil
from ...core import paths
import ctypes
import fnmatch
import json
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

from ...core.log import get_logger

logger = get_logger()

_psapi = ctypes.windll.psapi
_kernel32 = ctypes.windll.kernel32
_user32 = ctypes.windll.user32

PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002

_psapi.EmptyWorkingSet.restype = wintypes.BOOL
_psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
_psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
_kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


# ---------------------------------------------------------------------------
# 内存状态
# ---------------------------------------------------------------------------

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def memory_status() -> dict:
    """返回当前内存使用快照；读取失败时 percent/bytes 为 None（UI 显示 —）。"""
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return {"used_percent": None, "used_bytes": None, "available_bytes": None, "total_bytes": None}
    return {
        "used_percent": int(stat.dwMemoryLoad),
        "used_bytes": int(stat.ullTotalPhys - stat.ullAvailPhys),
        "available_bytes": int(stat.ullAvailPhys),
        "total_bytes": int(stat.ullTotalPhys),
    }


def format_bytes(size: int) -> str:
    size = max(0, int(size))
    if size >= 1 << 30:
        return f"{size / (1 << 30):.2f} GB"
    if size >= 1 << 20:
        return f"{size / (1 << 20):.2f} MB"
    if size >= 1 << 10:
        return f"{size / (1 << 10):.2f} KB"
    return f"{size} B"


def format_signed_bytes(size: int) -> str:
    if size > 0:
        return "+" + format_bytes(size)
    if size < 0:
        return "-" + format_bytes(-size)
    return "0 B"


# ---------------------------------------------------------------------------
# 工作集收缩
# ---------------------------------------------------------------------------

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


# 系统关键 / 本工具进程：不收缩，避免拖慢系统或破坏自身
_EXCLUDED_PROCESSES = {
    "system", "idle", "registry", "memory compression", "secure system", "smss", "csrss",
    "wininit", "winlogon", "services", "lsass", "svchost", "fontdrvhost", "dwm", "explorer",
    "sihost", "taskhostw", "startmenuexperiencehost", "shellexperiencehost", "searchhost",
    "runtimebroker", "audiodg", "spoolsv", "securityhealthservice", "securityhealthsystray",
    "msmpeng", "nissrv", "winmgmt", "wmiprvse", "wudfhost", "searchindexer", "ctfmon",
    "conhost", "taskmgr", "chudong_toolbox", "烬工具箱", "星枢工具箱", "python", "pythonw",
}


def _proc_key(name: str) -> str:
    """把 ``szExeFile``（如 ``dwm.exe``）折成白名单键（``dwm``）。

    ``Process32FirstW`` 返回名**总是带** ``.exe``（伪进程除外：System / Idle /
    Registry / Memory Compression）。白名单表存的是无扩展名键，旧实现直接
    ``name.lower() in _EXCLUDED_PROCESSES`` 导致 21 个关键进程（dwm/explorer/
    svchost/python…）全部漏过、被 EmptyWorkingSet 误收缩。
    """
    n = (name or "").strip().lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n


def _session_id(pid: int) -> int:
    sid = wintypes.DWORD()
    if _kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
        return int(sid.value)
    return -1


def _iter_processes():
    """枚举 (pid, 进程名)，使用 CreateToolhelp32Snapshot。"""
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return
        while True:
            pid = int(entry.th32ProcessID)
            if pid:
                yield pid, entry.szExeFile
            if not _kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snapshot)


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _visible_window_pids() -> set[int]:
    """枚举所有可见顶层窗口所属的进程 PID。"""
    pids: set[int] = set()

    @_WNDENUMPROC
    def _cb(hwnd, _lparam):
        if _user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(int(pid.value))
        return True

    _user32.EnumWindows(_cb, 0)
    return pids


def _working_set(pid: int, handle) -> int | None:
    counters = _PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
    # 走 _psapi，不是 _kernel32：`GetProcessMemoryInfo` 是 **psapi.dll** 的导出，
    # kernel32 那边叫 `K32GetProcessMemoryInfo`（psapi.h 里它是个宏）。
    # 上面第 44 行的 argtypes/restype 一直声明在 _psapi 上，而调用写成 _kernel32 ——
    # `ctypes.windll` 取不到函数时抛的是 **AttributeError**，被调用点那句
    # `except Exception: skipped += 1` 吞掉 ⇒ 这个功能从来没有真正跑通过一次
    # （台账 ISS-171，判据 `tests/test_sched_pinvoke_symbols.py` 现在静态盯着这件事）
    if _psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return int(counters.WorkingSetSize)
    return None


def trim_working_sets(deep: bool) -> tuple[int, int]:
    """收缩非系统进程的工作集。返回 (收缩进程数, 跳过项数)。

    - 简单模式：跳过有可见主窗口的进程（前台应用不受影响），且只处理
      工作集 ≥ 100MB 的进程；深度模式处理 ≥ 50MB 并包含有窗口进程。
    """
    minimum = (50 if deep else 100) * 1024 * 1024
    my_pid = os.getpid()
    my_session = _session_id(my_pid)
    window_pids = set() if deep else _visible_window_pids()
    trimmed = skipped = 0

    for pid, name in _iter_processes():
        try:
            if pid == my_pid:
                skipped += 1
                continue
            if _session_id(pid) != my_session:
                skipped += 1
                continue
            if _proc_key(name) in _EXCLUDED_PROCESSES:
                skipped += 1
                continue
            if not deep and pid in window_pids:
                skipped += 1
                continue
            handle = _kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA, False, pid)
            if not handle:
                skipped += 1
                continue
            try:
                ws = _working_set(pid, handle)
                if ws is None or ws < minimum:
                    skipped += 1
                    continue
                if _psapi.EmptyWorkingSet(handle):
                    trimmed += 1
                else:
                    skipped += 1
            finally:
                _kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - 单进程失败不中断
            skipped += 1
    return trimmed, skipped


# ---------------------------------------------------------------------------
# 缓存文件删除
# ---------------------------------------------------------------------------

#: 判据只有一份，见 `core/fsutil.py`。
_is_reparse_point = fsutil.is_reparse_point


def _match_filter(pattern: str, name: str) -> bool:
    if pattern in ("", "*"):
        return True
    return fnmatch.fnmatch(name, pattern)


def _safe_subdirs(root: Path) -> list[Path]:
    try:
        return [p for p in root.iterdir() if p.is_dir() and not _is_reparse_point(p)]
    except OSError:
        return []


def _clear_target(root: Path, older_than: float, pattern: str, recurse: bool) -> tuple[int, int, int]:
    """删除目标目录中符合条件的文件。返回 (删除数, 释放字节, 跳过数)。"""
    deleted = freed = skipped = 0
    if not root.is_dir() or _is_reparse_point(root):
        return 0, 0, 0
    dirs: list[Path] = []
    queue: list[Path] = [root]
    while queue:
        directory = queue.pop()
        try:
            entries = list(directory.iterdir())
        except OSError:
            skipped += 1
            continue
        for entry in entries:
            try:
                if _is_reparse_point(entry):
                    skipped += 1
                    continue
                if entry.is_dir():
                    if recurse:
                        dirs.append(entry)
                        queue.append(entry)
                    continue
                if not _match_filter(pattern, entry.name):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    skipped += 1
                    continue
                # older_than=0 表示"不限时间，全部删除"（D3D 缓存/缩略图/深度
                # 临时文件等场景）；>0 时才按"早于该时间戳"过滤。旧实现写成
                # `if st.st_mtime > older_than` 在 older_than=0 时恒真，
                # 导致所有目标一个文件都删不掉。
                if older_than and st.st_mtime > older_than:
                    continue
                try:
                    if st.st_mode & 0o200 == 0:  # 解除只读
                        entry.chmod(0o777)
                    freed += st.st_size
                    entry.unlink()
                    deleted += 1
                except OSError:
                    skipped += 1
            except OSError:
                skipped += 1
    for d in sorted(dirs, key=lambda p: len(str(p)), reverse=True):
        with contextlib.suppress(OSError):
            d.rmdir()
    return deleted, freed, skipped


def _get_targets(deep: bool) -> list[tuple[str, Path, float, str, bool]]:
    """返回清理目标列表：(名称, 根目录, 早于时间戳, 通配过滤, 是否递归)。"""
    now = time.time()
    local = paths.local_appdata()
    roaming = os.environ.get("APPDATA", "")
    targets: list[tuple[str, Path, float, str, bool]] = []
    # TEMP 缺失或非绝对路径时跳过该目标：Path("") 会退化为当前工作目录，
    # 按通配符清理会把 exe 运行目录下的过期文件一并删掉，属误删风险。
    temp = os.environ.get("TEMP", "")
    if temp and os.path.isabs(temp):
        targets.append(("Windows 临时文件", Path(temp),
                        now - 86400 if not deep else 0, "*", True))
    targets += [
        ("Direct3D 缓存", Path(local) / "D3DSCache", 0, "*", True),
        ("资源管理器缩略图缓存", Path(local) / "Microsoft" / "Windows" / "Explorer",
         0, "thumbcache_*.db", False),
        ("Windows 网络缓存", Path(local) / "Microsoft" / "Windows" / "INetCache",
         now - 7 * 86400 if not deep else 0, "*", True),
        ("应用崩溃转储", Path(local) / "CrashDumps",
         now - 14 * 86400 if not deep else 0, "*", True),
    ]
    if not deep:
        return targets

    for name, root in (
        ("Chrome", Path(local) / "Google" / "Chrome" / "User Data"),
        ("Edge", Path(local) / "Microsoft" / "Edge" / "User Data"),
        ("Brave", Path(local) / "BraveSoftware" / "Brave-Browser" / "User Data"),
    ):
        if not root.is_dir():
            continue
        for profile in _safe_subdirs(root):
            if not _is_browser_profile(profile.name):
                continue
            for cache in ("Cache", "Code Cache", "GPUCache",
                          str(Path("Service Worker") / "CacheStorage")):
                targets.append((f"{name} {profile.name} {cache}",
                                profile / cache, 0, "*", True))
    firefox_roots = [Path(local) / "Mozilla" / "Firefox" / "Profiles"]
    if roaming and os.path.isabs(roaming):
        firefox_roots.insert(0, Path(roaming) / "Mozilla" / "Firefox" / "Profiles")
    for root in firefox_roots:
        if not root.is_dir():
            continue
        for profile in _safe_subdirs(root):
            for cache in ("cache2", "startupCache"):
                targets.append((f"Firefox {profile.name} {cache}",
                                profile / cache, 0, "*", True))
    return targets


def _is_browser_profile(name: str) -> bool:
    return bool(fnmatch.fnmatch(name, "Default") or
                fnmatch.fnmatch(name, "Profile *") or
                name in ("Guest Profile", "System Profile"))


def delete_caches(deep: bool) -> tuple[int, int, int]:
    """删除缓存文件。返回 (删除文件数, 释放字节, 跳过数)。"""
    deleted = freed = skipped = 0
    for _name, root, older_than, pattern, recurse in _get_targets(deep):
        d, f, s = _clear_target(root, older_than, pattern, recurse)
        deleted += d
        freed += f
        skipped += s
    return deleted, freed, skipped


# ---------------------------------------------------------------------------
# 一键清理 + 自动阈值触发
# ---------------------------------------------------------------------------

_run_lock = threading.Lock()


def run_cleanup(deep: bool = False) -> dict:
    """执行一次完整清理，返回统计汇总。防止并发重复执行。"""
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "msg": "已有清理正在进行，请稍候"}
    try:
        before = memory_status()["available_bytes"]
        deleted, freed, skipped1 = delete_caches(deep)
        trimmed, skipped2 = trim_working_sets(deep)
        time.sleep(0.4)
        after = memory_status()["available_bytes"]
        delta = after - before
        return {
            "ok": True,
            "deep": deep,
            "deleted_files": deleted,
            "deleted_bytes": freed,
            "trimmed": trimmed,
            "skipped": skipped1 + skipped2,
            "delta": delta,
        }
    finally:
        _run_lock.release()


def summarize(result: dict) -> str:
    """把 run_cleanup 的返回转成一行人类可读的摘要。"""
    if not result.get("ok"):
        return result.get("msg", "清理失败")
    mode = "深度" if result.get("deep") else "普通"
    return (
        f"{mode}清理完成：删除 {result.get('deleted_files', 0)} 个缓存文件"
        f"（{format_bytes(result.get('deleted_bytes', 0))}）；"
        f"收缩 {result.get('trimmed', 0)} 个进程；"
        f"可用内存变化 {format_signed_bytes(result.get('delta', 0))}；"
        f"跳过 {result.get('skipped', 0)} 项。"
    )


# ---------------------------------------------------------------------------
# 自动清理配置持久化
# ---------------------------------------------------------------------------

_OPTIONS_PATH = Path(paths.app_data_path("memory_cleanup_options.json"))
_DEFAULT_OPTIONS = {"enabled": False, "threshold": 80, "last_cleanup": 0.0}
THRESHOLDS = (70, 75, 80, 85, 90, 95)


def load_options() -> dict:
    try:
        if _OPTIONS_PATH.exists():
            data = json.loads(_OPTIONS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**_DEFAULT_OPTIONS, **data}
    except Exception as exc:  # noqa: BLE001 - 损坏时回退默认
        logger.warning("load memory cleanup options failed: %s", exc)
    return dict(_DEFAULT_OPTIONS)


def save_options(opts: dict) -> None:
    try:
        _OPTIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _OPTIONS_PATH.write_text(
            json.dumps({**_DEFAULT_OPTIONS, **opts}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("save memory cleanup options failed: %s", exc)
