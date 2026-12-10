"""ACE（AntiCheatExpert）反作弊优化引擎。

移植自 `RyanCleanAOE`（.NET WinForms，抖音「小周fps&yanyan调机器」出品），
按烬工具箱的铁律与风格重构。原工具解决的具体痛点：

* 游戏（如《三角洲行动》）更新后，ACE 目录里会留下**多个旧版本的驱动与日志缓存**，
  旧的 `ACE-CORE*.sys` / `ACE-BASE*.sys` 等被内核加载时会拖慢磁盘与 CPU；
* ACE 的托盘/扫盘进程（`SGuard*`）默认优先级较高，会与游戏抢 CPU / 磁盘 / 内存。

本模块提供两类能力：

1. **残留清理**：识别 ACE 目录下的旧版本驱动文件与日志/缓存；
2. **优先级降级**：通过 IFEO（`Image File Execution Options`）把 ACE 相关进程
   设为最低优先级，可一键恢复。

设计上的安全约束（比原工具更保守，遵循本仓铁律）：

* **清理 = 移入隔离区**，不是删除 —— 文件被移动到工具数据目录下的
  ``ace_quarantine/<时间戳>/``，随时可一键还原（本机没有"可还原的删除"，
  连回收站 API 都是永久删除，见 SOUL.md 的实测校正）。
* **不自动停止反作弊服务/驱动** —— 那会让所有依赖 ACE 的游戏无法启动。
  本模块只**枚举并提示**，由用户自行决定（原工具会自动停，风险更高）。
* 驱动文件默认**只扫描报告**，需要显式传入 ``include_drivers=True`` 才纳入清理。
* 所有写操作走 ``is_admin`` 校验 + UI 层 ``confirm``。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import winreg
from pathlib import Path

from ...core import fsutil
from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

#: ACE 安装目录名（原工具用「ACE 目录动态检测」兼容非 C 盘系统）。
_ACE_DIR_NAMES = ("AntiCheatExpert",)

#: 也扫描 WeGame 插件目录（原工具同时检测）。
_WEGAME_SUBDIR = ("WeGame", "Plugins")

#: 缓存/日志扩展名。
_CACHE_EXTS = (".log", ".tmp", ".bak", ".old", ".dmp", ".etl")

#: ACE 驱动文件名前缀（原工具 v2.1.7「驱动系列补全 ACE-BOOT」）。
_DRIVER_PREFIXES = ("ACE-CORE", "ACE-BASE", "ACE-GAME", "ACE-BOOT", "ACE-ADVT", "ACE-SSC")

#: ACE 相关进程名（补入 ACE-Tray.exe；刻意不收通用名 browser.exe 防误伤正常浏览器）。
_ACE_PROCS = ("SGuard64.exe", "SGuardSvc64.exe", "SGuard32.exe", "SGuardSvc32.exe", "ACE-Tray.exe")

#: IFEO 注册表根（HKLM）。
_IFEO_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"

#: 单文件扫描上限（防误入超大目录时卡死）。
_MAX_SCAN_FILES = 20000


def _run(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    """跑外部命令；统一编码（本仓铁律：禁止写死 utf-8/mbcs）。"""
    return subprocess.run(
        args, capture_output=True, text=True,
        encoding=CMD_ENCODING, errors=CMD_ERRORS, timeout=timeout,
    )


def _candidate_roots() -> list[Path]:
    """枚举可能的 ACE 安装根目录（所有盘符的 Program Files / ProgramData）。

    原工具「ACE 目录动态检测（兼容非 C 盘系统）」——这里同样不写死 C 盘。
    """
    roots: list[Path] = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = Path(f"{letter}:/")
        if not drive.exists():
            continue
        for sub in ("Program Files", "Program Files (x86)", "ProgramData"):
            base = drive / sub
            for name in _ACE_DIR_NAMES:
                p = base / name
                if p.is_dir():
                    roots.append(p)
        # WeGame 插件目录
        wg = drive.joinpath(*_WEGAME_SUBDIR)
        for name in _ACE_DIR_NAMES:
            p = wg / name
            if p.is_dir():
                roots.append(p)
    return roots


def find_ace_dirs() -> dict:
    """检测 ACE 安装目录。"""
    from ...core.result import Result

    dirs = _candidate_roots()
    if not dirs:
        return Result(ok=True, msg="未检测到 ACE 安装目录（未安装或路径不在常见位置）",
                      extra={"dirs": []}).as_dict()
    return Result(ok=True, msg=f"检测到 {len(dirs)} 个 ACE 目录",
                  extra={"dirs": [str(d) for d in dirs]}).as_dict()


def _classify(path: Path) -> str | None:
    """把文件归类：``"cache"``（日志/缓存）或 ``"driver"``（驱动本体），无关返回 None。"""
    name = path.name
    up = name.upper()
    if any(up.startswith(p) for p in _DRIVER_PREFIXES):
        return "driver"
    if path.suffix.lower() in _CACHE_EXTS:
        return "cache"
    return None


def scan_leftovers() -> dict:
    """**只读**扫描 ACE 目录下的旧版本驱动与日志缓存。

    ``items`` 每项：``{"path","kind","size","mtime"}``（``kind`` 为 cache/driver）。
    """
    from ...core.result import Result

    dirs = _candidate_roots()
    items: list[dict] = []
    scanned = 0
    for root in dirs:
        for dirpath, dirnames, filenames in os.walk(root):
            # 不下钻 reparse point（junction/symlink），避免穿透到别处
            dirnames[:] = [
                d for d in dirnames
                if not _is_reparse(Path(dirpath) / d)
            ]
            for fn in filenames:
                scanned += 1
                if scanned > _MAX_SCAN_FILES:
                    logger.warning("ACE 扫描超过 %d 个文件，提前停止", _MAX_SCAN_FILES)
                    break
                p = Path(dirpath) / fn
                kind = _classify(p)
                if kind is None:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                items.append({
                    "path": str(p),
                    "kind": kind,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                })
    cache_n = sum(1 for i in items if i["kind"] == "cache")
    driver_n = sum(1 for i in items if i["kind"] == "driver")
    total = sum(i["size"] for i in items)
    base_extra = {"items": items, "total_bytes": total,
                  "dirs": [str(d) for d in dirs],
                  "cache_count": cache_n, "driver_count": driver_n}
    if not items:
        return Result(ok=True, msg="未发现可清理的 ACE 残留",
                      extra={**base_extra, "items": [], "total_bytes": 0}).as_dict()
    return Result(
        ok=True,
        msg=(f"发现 {len(items)} 个残留（缓存/日志 {cache_n}，驱动 {driver_n}），"
             f"合计 {_fmt_size(total)}"),
        extra=base_extra).as_dict()


#: 判据只有一份，见 `core/fsutil.py`（必须 lstat / 不能用 islink / 读失败视为链接）。
_is_reparse = fsutil.is_reparse_point


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024.0
    return f"{n:.1f} GB"


def quarantine_dir() -> Path:
    """隔离区根目录（工具数据目录下）。"""
    from ...core import paths

    return Path(paths.app_data_path("ace_quarantine"))


#: 批次目录里的"文件名 → 原路径"清单。名字带下划线前缀以外的字符无约束，
#: 但必须与 `_classify` 的两种后缀都不重合，否则它会被当成待还原文件搬走。
_MANIFEST_NAME = "aceclean_originals.json"


def _load_manifest(batch: Path) -> dict[str, str]:
    from ...core.jsonstore import load_json

    data = load_json(str(batch / _MANIFEST_NAME), {})
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save_manifest(batch: Path, mapping: dict[str, str]) -> bool:
    from ...core.jsonstore import save_json_safe

    return save_json_safe(str(batch / _MANIFEST_NAME), mapping)


def clean_leftovers(paths: list[str], *, include_drivers: bool = False) -> dict:
    """把选中的残留**移入隔离区**（不是删除，可还原）。

    参数
    ----
    paths:
        要处理的文件绝对路径列表（来自 :func:`scan_leftovers` 的 items）。
    include_drivers:
        是否一并处理驱动文件。**默认 False** —— 驱动本体默认不动，
        只清日志/缓存（这是最安全的子集）。

    返回 ``{"ok","msg","noop","moved","skipped","failed","unrecorded","dest"}``。

    **搬之前先记下原路径**（``_MANIFEST_NAME``）：原实现只在内存里知道来自哪儿，
    批次目录落盘的是裸文件，于是 :func:`restore_quarantine` 只能"还原到 ACE 目录根"
    —— 一个在 ``Xgame/Logs/a.log`` 的文件会被写成 ``Xgame/a.log``，看起来成功了，
    实际上游戏再想要它时找不到。记录失败 ⇒ 本项**不搬**（搬了就再也回不去）。
    """
    from ...core.result import Result

    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = quarantine_dir() / stamp
    moved: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []
    unrecorded: list[str] = []

    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            skipped.append(raw)
            continue
        if _is_reparse(p):
            skipped.append(raw)
            continue
        kind = _classify(p)
        if kind is None:
            skipped.append(raw)
            continue
        if kind == "driver" and not include_drivers:
            skipped.append(raw)
            continue
        try:
            # 保持相对结构，避免同名覆盖
            target = dest / p.name
            n = 1
            while target.exists() or target.name == _MANIFEST_NAME:
                target = dest / f"{p.stem}_{n}{p.suffix}"
                n += 1
            dest.mkdir(parents=True, exist_ok=True)
            originals = _load_manifest(dest)
            originals[target.name] = str(p)
            if not _save_manifest(dest, originals):
                unrecorded.append(raw)
                continue
            shutil.move(str(p), str(target))
            moved.append(raw)
        except (OSError, shutil.Error) as exc:
            logger.warning("移入隔离区失败 %s: %s", raw, exc)
            failed.append(raw)

    ok = not failed and not unrecorded
    msg = f"已移入隔离区 {len(moved)} 个文件"
    if skipped:
        msg += f"，跳过 {len(skipped)} 个（占用/非目标类型/驱动未勾选）"
    if unrecorded:
        msg += f"，{len(unrecorded)} 个**没搬**（原路径记不上 ⇒ 搬了就还原不回原位置）"
    if failed:
        msg += f"，**失败 {len(failed)} 个**"
    return Result(ok=ok, msg=msg, noop=not moved,
                  extra={"moved": moved, "skipped": skipped, "failed": failed,
                         "unrecorded": unrecorded,
                         "dest": str(dest) if moved else ""}).as_dict()


def list_quarantine() -> dict:
    """列出隔离区里的批次（供还原用）。"""
    from ...core.result import Result

    base = quarantine_dir()
    if not base.is_dir():
        return Result(ok=True, msg="隔离区为空", extra={"batches": []}).as_dict()
    batches = []
    for d in sorted(base.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        files = [f for f in d.iterdir() if f.is_file() and f.name != _MANIFEST_NAME]
        batches.append({
            "name": d.name,
            "path": str(d),
            "count": len(files),
            "bytes": sum(f.stat().st_size for f in files if f.is_file()),
            # 清单丢了就只能还原到目录根，界面必须提前说清楚，而不是等用户点还原
            "exact": (d / _MANIFEST_NAME).is_file(),
        })
    return Result(ok=True, msg=f"{len(batches)} 个批次",
                  extra={"batches": batches}).as_dict()


def restore_quarantine(batch_path: str, originals: dict[str, str] | None = None) -> dict:
    """把隔离区批次里的文件还原回原位置。

    ``originals`` 可提供 ``{隔离后的文件名: 原路径}`` 映射；缺省时自动读批次目录里的
    :data:`_MANIFEST_NAME`。两者都没有时**只能还原到 ACE 目录根**，此时 `ok=False`
    并在消息里写明——把文件落在错误位置不是"还原成功"。
    """
    from ...core.result import Result

    d = Path(batch_path)
    if not d.is_dir():
        return Result.failure(f"批次不存在：{batch_path}").as_dict()
    mapping = dict(_load_manifest(d))
    if originals:
        mapping.update(originals)
    exact = bool(mapping)
    files = [f for f in d.iterdir() if f.is_file() and f.name != _MANIFEST_NAME]
    if not files:
        return Result(ok=True, msg="该批次没有待还原的文件（可能已经还原过）",
                      noop=True, extra={"restored": 0, "failed": 0,
                                         "relocated": 0, "pending": 0}).as_dict()
    targets = [Path(p) for p in _candidate_roots()]
    if not exact and not targets:
        return Result.failure(
            f"批次 {d.name} 没有原路径清单，当前又检测不到 ACE 目录 ⇒ 一个都没动。"
            f"文件仍在 {d}",
            restored=0, failed=0, relocated=0, pending=len(files)).as_dict()

    restored = 0
    failed = 0
    relocated = 0
    for f in files:
        want = mapping.get(f.name)
        if want:
            dst = Path(want)
        else:
            # 清单里没有这个文件名：可能是老批次（本工具记下这条缺口之前搬的）
            dst = targets[0] / f.name
            relocated += 1
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                dst = dst.with_name(f"{dst.stem}_restored{dst.suffix}")
            shutil.move(str(f), str(dst))
            restored += 1
        except (OSError, shutil.Error) as exc:
            logger.warning("还原失败 %s: %s", f, exc)
            failed += 1
    msg = f"已还原 {restored} 个文件"
    if relocated:
        msg += f"（其中 {relocated} 个缺原路径清单，落到了 ACE 目录根 {targets[0]}）"
    if failed:
        msg += f"，**失败 {failed} 个**"
    if not exact:
        msg += "；本批次没有原路径清单，位置不保证与清理前一致"
    return Result(ok=not failed and (exact or not relocated), msg=msg,
                  noop=not restored,
                  extra={"restored": restored, "failed": failed,
                         "relocated": relocated}).as_dict()


# ---------------------------------------------------------------- IFEO 优先级降级

def _ifeo_path(exe_name: str) -> str:
    return f"{_IFEO_KEY}\\{exe_name}\\PerfOptions"


def _state_path() -> str:
    """改动前原值的落盘位置（惰性求值：导入期求值会踩 ISS-042 那族相对路径坑）。"""
    from ...core import paths

    return paths.app_data_path("aceclean_state.json")


def _load_state() -> dict:
    from ...core.jsonstore import load_json

    data = load_json(_state_path(), {})
    return data if isinstance(data, dict) else {}


def _save_state(data: dict) -> bool:
    from ...core.jsonstore import save_json_safe

    return save_json_safe(_state_path(), data)


def _read_ifeo_cpu_priority(exe_name: str) -> tuple[str, int | None]:
    """``("ok", 值)`` / ``("missing", None)`` / ``("error", None)`` —— 三态不许合并。

    用 `registry.probe_value` 而不是 `read_value`：后者把"HKLM 读不了"和"这个值本来
    就没有"都折成同一个默认值（ISS-059）。混起来的后果很具体：权限不足时本函数会以为
    "原本没设过"，于是恢复时**删除**，把用户或别的工具设过的优先级永久抹掉。
    """
    from ...core.registry import probe_value

    return probe_value(winreg.HKEY_LOCAL_MACHINE, _ifeo_path(exe_name),
                       "CpuPriorityClass")


#: 本工具「优先级降级」写的目标值（IDLE_PRIORITY_CLASS）。
_IDLE_CLASS = 5


def priority_status() -> dict:
    """读取 ACE 进程当前的 IFEO 优先级设置，并**如实区分是谁设的**。

    旧写法是「值非空即报『已设优先级降级』」—— 本机实测：4 个 SGuard 键上都带着
    `CpuPriorityClass=1`（REALTIME），连同 `PagePriority`/`IoPriority` 等一共 7 个值，
    键的 last-write 是 2026-01-10 与 2026-09-19，都**早于本模块进仓**。
    照旧说法就会把别人配的实时优先级报告成"本工具降级过了"，
    而「降级」的反义词正是"恢复"——一句假状态能把用户引去点那条会删值的按钮。

    归属判据只用**改动前快照**（那是本工具动过手的唯一凭据）：
    * `ours` —— 快照里有这个 exe ⇒ 本工具改过（值等不等于 5 都不改变归属）；
    * `other` —— 键上有值但快照里没有 ⇒ **不是本工具设的**，点名实际值；
    * `unset` —— 值不存在（`missing`）；
    * `unreadable` —— 读不到（`error`），与「没设过」分开列（ISS-059）。
    """
    from ...core.result import Result

    snapshot = _load_state().get("ifeo") or {}
    entries = []
    unreadable = []
    other_values = set()
    for exe in _ACE_PROCS:
        status, val = _read_ifeo_cpu_priority(exe)
        if status == "error":
            kind = "unreadable"
            unreadable.append(exe)
        elif status == "missing":
            kind = "unset"
        elif exe in snapshot:
            kind = "ours"
        else:
            kind = "other"
            other_values.add(val)
        entries.append({"exe": exe, "cpu_priority": val,
                        "status": status, "kind": kind})
    n = len(_ACE_PROCS)
    counts = {k: sum(1 for e in entries if e["kind"] == k)
              for k in ("ours", "other", "unset", "unreadable")}
    msg = (f"本工具改过 {counts['ours']}/{n} 个；"
           f"没动过 {counts['unset']}/{n} 个")
    if counts["other"]:
        msg += (f"；另有 {counts['other']}/{n} 个带着**不是本工具设的** "
                f"CpuPriorityClass（实际值 {sorted(other_values)}）"
                f"—— 那是别的程序配的，本工具的「恢复」不会去动它以外的东西")
    if unreadable:
        msg += (f"；{counts['unreadable']}/{n} 个读不到（{','.join(unreadable)}）"
                f"—— 读不到不等于「没设过」")
        return Result(ok=False, msg=msg,
                      extra={"entries": entries, "counts": counts,
                             "unreadable": unreadable}).as_dict()
    return Result(ok=True, msg=msg, extra={"entries": entries,
                                           "counts": counts}).as_dict()


def apply_priority_downgrade() -> dict:
    """把 ACE 相关进程设为**最低** CPU 优先级（IFEO ``CpuPriorityClass=5``）。

    原工具：让 ACE 托盘与扫盘进程不再跟游戏抢 CPU / 磁盘 / 内存。
    需要管理员权限（写 HKLM）。

    **写之前必须先有原值**（本仓铁律，与 `modules/sched/engine.py::apply` 同一口径）：
    - 三态读取：`missing` ⇒ 记 ``None``（恢复时删除）；`ok` ⇒ 记原值（恢复时**写回**）；
      `error` ⇒ 整批**拒写**，不拿"大概没设过"当依据；
    - 快照**先落盘**，落盘失败就一条都不写系统；
    - 写入走 `WriteTxn`：没有备份它会结构性拒写，任一步失败还会把本事务里
      已写的项**回滚**（原实现是逐个裸 `SetValueEx`，中途失败就把一半的 exe 留在系统里）。
    """
    from ...core.admin import is_admin
    from ...core.framework.write_txn import WriteTxn
    from ...core.result import Result

    if not is_admin():
        return Result.failure("设置 IFEO 优先级需要管理员权限").as_dict()

    originals: dict[str, int | None] = {}
    unreadable: list[str] = []
    for exe in _ACE_PROCS:
        status, value = _read_ifeo_cpu_priority(exe)
        if status == "error":
            unreadable.append(exe)
            continue
        originals[exe] = value if status == "ok" else None
    if unreadable:
        return Result.failure(
            f"{len(unreadable)} 个 ACE 进程的 IFEO 原值读不到（{','.join(unreadable)}），"
            f"本次一条都没改 —— 没有原值就没有恢复路径").as_dict()

    state = _load_state()
    merged = dict(state.get("ifeo") or {})
    merged.update({exe: originals[exe] for exe in originals
                   # 首写为准：同一 exe 重复应用时，最早那份原值才是"用户的状态"
                   if exe not in (state.get("ifeo") or {})})
    if not _save_state({**state, "ifeo": merged, "ts": int(time.time())}):
        return Result.failure("改动前快照写入失败，已拒绝修改 IFEO 优先级").as_dict()

    txn = WriteTxn("aceclean", "apply_priority_downgrade")
    for exe in _ACE_PROCS:
        before = merged.get(exe)
        txn.backup(("ifeo", exe), before)
        txn.write(
            f"ifeo:{exe}",
            do_write=lambda e=exe: _write_cpu_priority(e, _IDLE_CLASS),
            restore=lambda e=exe, b=before: _restore_one_priority(e, b),
            target=("ifeo", exe),
            read_back=lambda e=exe: _read_ifeo_cpu_priority(e)[1],
            expect=_IDLE_CLASS,
        )
    res = txn.commit(success_msg=f"已把 {len(_ACE_PROCS)} 个 ACE 进程设为最低优先级"
                                f"（重启后生效）")
    return Result(ok=res.ok, msg=res.msg,
                  extra={"applied": res.applied, "rolled_back": res.rolled_back,
                         "failed": [{"name": s.name, "detail": s.detail}
                                    for s in res.failed],
                         "rollback_failed": list(res.rollback_failed)}).as_dict()


def _write_cpu_priority(exe_name: str, value: int) -> bool:
    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _ifeo_path(exe_name),
                                0, winreg.KEY_SET_VALUE) as key:
            # 5 = IDLE_PRIORITY_CLASS（最低）
            winreg.SetValueEx(key, "CpuPriorityClass", 0, winreg.REG_DWORD, int(value))
        return True
    except OSError as exc:
        logger.warning("写 IFEO %s 失败: %s", exe_name, exc)
        return False


def _restore_one_priority(exe_name: str, before) -> bool:
    """把一个 exe 退回快照里的原状：原本不存在就删除，原本有值就写回那个值。"""
    try:
        if before is None:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ifeo_path(exe_name),
                                0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, "CpuPriorityClass")
            return True
        return _write_cpu_priority(exe_name, int(before))
    except FileNotFoundError:
        return True          # 要删的东西已经不在了，等于已还原
    except OSError as exc:
        logger.warning("还原 IFEO %s 失败: %s", exe_name, exc)
        return False


def restore_priority() -> dict:
    """按**改动前快照**把 IFEO 优先级退回原状。

    原实现是"无条件 `DeleteValue` + 永远 ok=True"：那既不是恢复（用户原本设过值的
    会被删掉），也不诚实（删除失败只写日志，界面照样显示"已恢复"）。
    现在：没快照就如实说"没有本工具的改动记录"，有快照就逐条按原状回写并如实计数。
    """
    from ...core.admin import is_admin
    from ...core.result import Result

    if not is_admin():
        return Result.failure("恢复 IFEO 优先级需要管理员权限").as_dict()
    state = _load_state()
    snapshot = state.get("ifeo") or {}
    if not snapshot:
        return Result.skipped("没有本工具的 IFEO 改动前快照（未用过本功能，或已恢复过）").as_dict()
    restored, failed = [], []
    for exe, before in list(snapshot.items()):
        if _restore_one_priority(exe, before):
            restored.append(exe)
        else:
            failed.append(exe)
    if restored:
        # 只把成功的条目从快照里划掉：失败的下次还得能重试
        left = {k: v for k, v in snapshot.items() if k not in restored}
        if not _save_state({**state, "ifeo": left}):
            logger.warning("aceclean: 恢复后的快照清理写入失败（系统已还原，仅记录未清）")
    if failed:
        return Result.failure(
            f"已恢复 {len(restored)} 个，失败 {len(failed)} 个（{','.join(failed)}）").as_dict()
    return Result(ok=True,
                  msg=f"已恢复 {len(restored)} 个 ACE 进程的原本优先级"
                      f"（重启后生效）").as_dict()


# ---------------------------------------------------------------- 运行时状态

def running_ace() -> dict:
    """枚举正在运行的 ACE 进程（只读提示，**不会去结束它们**）。

    读不到进程表时返回 `ok=False`：原实现把异常吞成"ok=True + 空列表"，
    界面于是显示"正在运行：无 ACE 进程"——那是"我没看清"，不是"没有"。
    """
    from ...core.result import Result

    running = []
    try:
        r = _run(["tasklist", "/FO", "CSV", "/NH"])
        # 非零退出码也算「读不到」：命令被策略拦、或 tasklist 自身失败时，
        # stdout 可能是空串或错误文本 —— 那会让下面的匹配全部落空，
        # 于是又回到"ok=True + 空列表"的老谎（本函数 docstring 要防的正是它）。
        if r.returncode != 0:
            logger.warning("tasklist 退出码 %s：%s", r.returncode, (r.stderr or "")[:200])
            return Result(ok=False,
                          msg=f"进程枚举失败（tasklist 退出码 {r.returncode}）",
                          extra={"running": []}).as_dict()
        out = r.stdout or ""
        for line in out.splitlines():
            low = line.lower()
            for exe in _ACE_PROCS:
                if exe.lower() in low:
                    running.append(exe)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("枚举 ACE 进程失败: %s", exc)
        return Result(ok=False, msg=f"进程枚举失败：{exc}",
                      extra={"running": []}).as_dict()
    names = sorted(set(running))
    return Result(ok=True,
                  msg=(f"正在运行 {len(names)} 个 ACE 进程" if names else "无 ACE 进程"),
                  extra={"running": names}).as_dict()


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# 现有 apply_priority_downgrade() 仍直连 WriteTxn，行为一行未动；下方声明只描述
# 同一批写动作的契约，待隔离机点检后再决定是否切换。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_apply_priority_downgrade_operation() -> OperationDescriptor:
    """4 个 ACE 进程各一步，与 apply_priority_downgrade() 的 txn.write 逐点同构。

    原值从落盘快照 ``_load_state()['ifeo']`` 读（首写为准），与现有 restore 同源；
    read_back/expect 用真实读取函数与真实目标值，不做假校验。
    """
    return OperationDescriptor(
        id="aceclean.apply_priority_downgrade.decl",
        module="modules.aceclean.engine",
        title="把 ACE 进程设为最低 CPU 优先级（IFEO）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="aceclean",
        success_msg=f"已把 {len(_ACE_PROCS)} 个 ACE 进程设为最低优先级（重启后生效）",
        steps=tuple(
            OpStep(
                name=f"ifeo:{exe}",
                do_write=lambda e=exe: _write_cpu_priority(e, _IDLE_CLASS),
                restore=lambda e=exe: _restore_one_priority(
                    e, (_load_state().get("ifeo") or {}).get(e)),
                target=("ifeo", exe),
                read_back=lambda e=exe: _read_ifeo_cpu_priority(e)[1],
                expect=_IDLE_CLASS,
                read_before=lambda e=exe: _read_ifeo_cpu_priority(e)[1],
            )
            for exe in _ACE_PROCS
        ),
    )


register_operation(_build_apply_priority_downgrade_operation())
