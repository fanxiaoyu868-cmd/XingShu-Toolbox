"""Hosts 文件优化模块。

将「网络优化器 V3」提供的优选 hosts 列表（经 Base64+Gzip 解码、清洗后
以资源文件形式打包）应用到系统 ``hosts``，从而把常用域名预解析到优选 IP，
绕过 DNS 解析抖动、加快首连。

所有写操作都遵循工具箱统一的安全准则：
* 修改前自动备份原始 ``hosts`` 到 ``%LOCALAPPDATA%/烬工具箱/hosts_backup.txt``
  （只保留「首次修改前」的版本，``restore_hosts`` 以此为准一键还原）；
* **每次应用前**额外做一次带时间戳的全量备份（保留最近 5 份），用于
  二次应用后按需回滚；
* 写入采用**合并策略**：保留用户自定义条目与注释，仅替换本工具管理的
  优化条目块 —— 不再整文件覆盖，避免清空用户自定义 hosts 条目；
* 仅接受经过校验的合法 ``IP<空白>域名`` 条目，绝不写入损坏行；
* 写 ``hosts`` 需要管理员权限。
"""
from __future__ import annotations

import contextlib
from ...core import paths
import os
import shutil
import tempfile
from datetime import datetime

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts"
_DATA_DIR = paths.app_data_dir()
BACKUP_PATH = os.path.join(_DATA_DIR, "hosts_backup.txt")

#: 工具管理块标记（出现在标题注释与结束标记中，供定位/合并/状态识别）。
_MARKER = "烬工具箱 Hosts 优化"
_END_MARKER = "# ---------- end 烬工具箱 Hosts 优化 ----------"
_TELEM_MARKER = "烬工具箱 遥测域屏蔽"
_TELEM_END = "# ---------- end 烬工具箱 遥测域屏蔽 ----------"

#: 社区常见 Windows 遥测上报域黑洞列表（参考 hellzerg/optimizer，全部可一键剥离/还原）。
TELEMETRY_DOMAINS: tuple[str, ...] = (
    "vortex.data.microsoft.com",
    "vortex-win.data.microsoft.com",
    "telecommand.telemetry.microsoft.com",
    "telecommand.telemetry.microsoft.com.nsatc.net",
    "oca.telemetry.microsoft.com",
    "sqm.telemetry.microsoft.com",
    "watson.telemetry.microsoft.com",
    "telemetry.microsoft.com",
    "telemetry.appex.bing.net",
    "telemetry.urs.microsoft.com",
    "settings-sandbox.data.microsoft.com",
    "v10.events.data.microsoft.com",
    "v20.events.data.microsoft.com",
    "watson.microsoft.com",
    "feedback.windows.com",
    "feedback.microsoft-hohm.com",
)
#: 带时间戳备份保留的最大份数（超出后清理最旧）。
_MAX_TIMESTAMPED_BACKUPS = 5

# 打包后资源路径：开发态在 chudong_toolbox/assets/network/，冻结态在 assets/network/
_ASSET_CANDIDATES = [
    os.path.join(os.path.dirname(__file__), "..", "..", "assets", "network", "hosts_optimized.txt"),
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "network", "hosts_optimized.txt"),
]


def _asset_path() -> str | None:
    for p in _ASSET_CANDIDATES:
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def _is_safe_hosts_entry(ip: str, host: str) -> bool:
    """内置清单仅允许 0.0.0.0 / 127.0.0.1 黑洞与本地回环条目，禁止注入公网 CDN/GitHub IP。"""
    return ip in ("0.0.0.0", "127.0.0.1", "::1") and bool(host) and " " not in host


def _read_optimized_entries() -> list[tuple[str, str]]:
    """Return the cleaned safe ``(ip, host)`` list bundled with the toolbox."""
    path = _asset_path()
    if not path:
        return []
    out: list[tuple[str, str]] = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split()
            if len(parts) >= 2 and _is_safe_hosts_entry(parts[0], parts[1]):
                out.append((parts[0], parts[1]))
    return out


_STALE_CDN_KEYWORDS = (
    "github.com",
    "githubusercontent.com",
    "githubassets.com",
    "github.io",
    "githubstatus.com",
    "fastly.net",
    "amazonaws.com",
    "mojang.com",
    "minecraftservices.com",
    "google.com",
    "googleusercontent.com",
    "googleapis.com",
    "gstatic.com",
)


def _is_private_or_loopback_ip(ip: str) -> bool:
    if ip in ("0.0.0.0", "127.0.0.1", "::1") or ip.startswith(("127.", "10.", "192.168.")):
        return True
    if ip.startswith("172."):
        parts = ip.split(".")
        if len(parts) >= 2 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return True
    return False


def scan_stale_static_hosts() -> dict:
    """只读扫描系统 hosts 中是否残留写入 GitHub / Google / CDN 等错误公网静态 IP。"""
    try:
        lines = _read_current_hosts().splitlines()
    except OSError as exc:
        return Result(ok=False, msg=str(exc), extra={"hits": []}).as_dict()
    hits: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        ip, domain = parts[0], parts[1].lower()
        if _is_private_or_loopback_ip(ip):
            continue
        if any(kw in domain for kw in _STALE_CDN_KEYWORDS):
            hits.append(f"{ip} -> {parts[1]}")
    if hits:
        msg = f"检测到 {len(hits)} 条可能已失效的 GitHub/CDN 静态 IP 映射（示例：{hits[0]}）"
    else:
        msg = "未检测到写入 GitHub/CDN 公网静态 IP 的陈旧 Hosts 劫持条目。"
    return Result(ok=True, msg=msg, extra={"hits": hits, "count": len(hits)}).as_dict()


def clean_stale_hosts_ips() -> dict:
    """清理系统 hosts 中的旧静态 IP 优化块及 GitHub/CDN 公网静态 IP 映射（保留 0.0.0.0/本地规则）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG, extra={"removed": 0}).as_dict()
    bak = backup_hosts()
    if not bak["ok"]:
        return Result(ok=False, msg=bak["msg"], extra={"removed": 0}).as_dict()
    _backup_timestamped()
    try:
        lines = _read_current_hosts().splitlines()
    except OSError as exc:
        return Result(ok=False, msg=str(exc), extra={"removed": 0}).as_dict()

    stripped = _strip_block(lines, _MARKER, _END_MARKER)
    kept: list[str] = []
    removed = len(lines) - len(stripped)
    removed_cdn = 0
    for ln in stripped:
        s = ln.strip()
        if s and not s.startswith("#"):
            parts = s.split()
            if len(parts) >= 2:
                ip, domain = parts[0], parts[1].lower()
                if not _is_private_or_loopback_ip(ip) and any(kw in domain for kw in _STALE_CDN_KEYWORDS):
                    removed_cdn += 1
                    continue
        kept.append(ln)
    total_removed = removed + removed_cdn
    if total_removed == 0:
        return Result(ok=True, noop=True, msg="hosts 干净，无需清理 GitHub/CDN 静态 IP 映射",
                      extra={"removed": 0}).as_dict()
    content = ("\n".join(kept).rstrip("\n") + "\n") if kept else ""
    try:
        _atomic_write_hosts(content)
        return Result(
            ok=True,
            msg=f"已清理 {total_removed} 行陈旧 Hosts（含 {removed_cdn} 条 GitHub/CDN 静态 IP），已保留全部 0.0.0.0 与自定义条目",
            extra={"removed": total_removed},
        ).as_dict()
    except OSError as exc:
        return Result(ok=False, msg=str(exc), extra={"removed": 0}).as_dict()


def count_optimized() -> int:
    """Number of bundled optimized host entries (for UI preview)."""
    return len(_read_optimized_entries())


def _read_current_hosts() -> str:
    try:
        with open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError as exc:
        raise OSError(f"读取 hosts 失败：{exc}") from exc


def _backup_timestamped() -> str | None:
    """把当前 hosts 带时间戳备份一份（每次应用前调用）。

    与首次原始备份 ``hosts_backup.txt`` 相互独立：本备份供二次应用后
    按需回滚，超出 :data:`_MAX_TIMESTAMPED_BACKUPS` 份时自动清理最旧。
    失败仅记日志（不阻断应用），返回备份路径或 ``None``。

    文件名的唯一性由两层保证：
    1. ``datetime.now().strftime`` 的微秒字段（``%f``）—— 用 ``datetime``
       而非 ``time.strftime``，因为 ``%f`` 在 Windows 的 ``time.strftime``
       中不受支持（会抛 ``ValueError: Invalid format string``），而
       ``datetime`` 在 Windows / Linux / macOS 全平台均支持微秒；
    2. 自增序号兜底 —— 即使时间戳完全相同（同微秒多次调用、时钟回拨等），
       也依次追加 ``_001`` / ``_002`` …，绝不覆盖已有备份。
    """
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        dst = os.path.join(_DATA_DIR, f"hosts_backup_{stamp}.txt")
        seq = 1
        while os.path.exists(dst):
            # 零填充三位保证字典序 = 时间序，便于 _prune_timestamped_backups 正确裁剪
            dst = os.path.join(_DATA_DIR, f"hosts_backup_{stamp}_{seq:03d}.txt")
            seq += 1
        shutil.copyfile(HOSTS_PATH, dst)
        _prune_timestamped_backups()
        logger.info("hosts timestamped backup: %s", dst)
        return dst
    except OSError as exc:
        logger.warning("hosts timestamped backup failed: %s", exc)
        return None


def _prune_timestamped_backups() -> None:
    """清理最旧的时间戳备份，只保留最近 :data:`_MAX_TIMESTAMPED_BACKUPS` 份。"""
    with contextlib.suppress(OSError):
        names = [
            f for f in os.listdir(_DATA_DIR)
            if f.startswith("hosts_backup_") and f.endswith(".txt")
        ]
        # 文件名时间戳格式固定，字典序即时间序。
        for old in sorted(names)[:-_MAX_TIMESTAMPED_BACKUPS]:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(_DATA_DIR, old))


def _strip_block(lines: list[str], start_marker: str, end_marker: str) -> list[str]:
    """从 hosts 行列表中剥离指定标题/结束标记块，保留用户其余行。"""
    marker_idx = next(
        (i for i, ln in enumerate(lines) if start_marker in ln), None
    )
    if marker_idx is None:
        return lines

    hdr_sep = "# ------------------------------------------------------------------"
    start = marker_idx
    while start > 0:
        prev = lines[start - 1].rstrip("\r\n")
        if not prev.strip():
            start -= 1
            continue
        if prev.strip() == hdr_sep or start_marker in prev:
            start -= 1
            continue
        break

    end = marker_idx
    for j in range(marker_idx + 1, len(lines)):
        ln = lines[j]
        s = ln.strip()
        if end_marker in ln:
            end = j
            break
        if not s or s.startswith("#"):
            end = j
            continue
        if len(s.split()) >= 2:
            end = j
            continue
        break
    return lines[:start] + lines[end + 1:]


def _parse_user_lines(lines: list[str]) -> list[str]:
    """从现有 hosts 行中剥离优选 Hosts 管理块（保留遥测块与用户自定义行）。"""
    return _strip_block(lines, _MARKER, _END_MARKER)


def _atomic_write_hosts(content: str) -> None:
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".hosts-", suffix=".tmp", dir=os.path.dirname(HOSTS_PATH) or None
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, HOSTS_PATH)
    except Exception:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        raise


def _dedupe_hosts(user_lines: list[str], optimized_hosts: set[str]) -> list[str]:
    """去掉与优化条目域名重复的用户行（由优化条目接管，避免重复解析）。"""
    kept: list[str] = []
    for ln in user_lines:
        s = ln.strip()
        if s and not s.startswith("#"):
            parts = s.split()
            if len(parts) >= 2 and parts[1].lower() in optimized_hosts:
                continue
        kept.append(ln)
    return kept


def backup_hosts() -> dict:
    """Back up the current hosts file (idempotent — only first time).

    Returns a summary dict ``{"ok", "msg", "backed_up"}``.
    """
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        if os.path.isfile(BACKUP_PATH):
            return {"ok": True, "msg": "已存在备份，无需重复备份", "backed_up": False}
        shutil.copyfile(HOSTS_PATH, BACKUP_PATH)
        return {"ok": True, "msg": f"已备份原 hosts 到 {BACKUP_PATH}", "backed_up": True}
    except OSError as exc:
        return {"ok": False, "msg": str(exc), "backed_up": False}


def apply_optimized_hosts() -> dict:
    """Apply the bundled optimized hosts list (merge-write, keeps user entries).

    流程：检查管理员 → 时间戳备份（每次）→ 首次原始备份（仅首次）→
    合并写入（保留用户自定义条目，仅替换工具管理块）。
    返回 ``{"ok", "msg", "entries", "backed_up"}``。
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG, "entries": 0, "backed_up": False}

    entries = _read_optimized_entries()
    if not entries:
        return {"ok": False, "msg": "未找到内置优化 hosts 资源", "entries": 0, "backed_up": False}

    bak = backup_hosts()
    if not bak["ok"]:
        return {"ok": False, "msg": bak["msg"], "entries": 0, "backed_up": False}
    ts_backup = _backup_timestamped()

    try:
        cur = _read_current_hosts()
    except OSError as exc:
        return {"ok": False, "msg": str(exc), "entries": 0, "backed_up": bak["backed_up"]}

    # 合并：保留用户行（剥离旧管理块、去掉与优化条目重复的域名）
    user_lines = _parse_user_lines(cur.splitlines())
    optimized_hosts = {host.lower() for _, host in entries}
    kept = _dedupe_hosts(user_lines, optimized_hosts)

    header = (
        "# ------------------------------------------------------------------\n"
        f"# {_MARKER}（由网络优化器 V3 数据生成，可用「还原 Hosts」撤销）\n"
        "# ------------------------------------------------------------------\n"
    )
    block = [header] + [f"{ip}\t{host}\n" for ip, host in entries] + [_END_MARKER + "\n"]
    # kept 来自 splitlines()（无行尾换行），须以 \n 连接还原原行结构。
    content = "\n".join(kept) + "\n" + "".join(block)
    try:
        _atomic_write_hosts(content)
        logger.info(
            "hosts optimized: %d entries merged, %d user lines kept%s",
            len(entries), len(kept),
            f" (timestamped backup: {ts_backup})" if ts_backup else "",
        )
        return {
            "ok": True,
            "msg": f"已合并写入 {len(entries)} 条优选 hosts（保留 {len(kept)} 行自定义条目）",
            "entries": len(entries),
            "backed_up": bak["backed_up"],
        }
    except OSError as exc:
        return {"ok": False, "msg": str(exc), "entries": 0, "backed_up": bak["backed_up"]}


def apply_telemetry_hosts(enable: bool = True) -> dict:
    """开启或移除 Hosts 遥测域名屏蔽块（0.0.0.0 黑洞，写前自动备份）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    bak = backup_hosts()
    if not bak["ok"]:
        return Result(ok=False, msg=bak["msg"]).as_dict()
    _backup_timestamped()
    try:
        cur = _read_current_hosts()
    except OSError as exc:
        return Result(ok=False, msg=str(exc)).as_dict()

    kept = _strip_block(cur.splitlines(), _TELEM_MARKER, _TELEM_END)
    if enable:
        telem_set = {d.lower() for d in TELEMETRY_DOMAINS}
        kept = _dedupe_hosts(kept, telem_set)
        header = (
            "# ------------------------------------------------------------------\n"
            f"# {_TELEM_MARKER}（参考 Optimizer 屏蔽微软遥测域，可用按钮或「还原 Hosts」移除）\n"
            "# ------------------------------------------------------------------\n"
        )
        block = [header] + [f"0.0.0.0\t{d}\n" for d in TELEMETRY_DOMAINS] + [_TELEM_END + "\n"]
        content = "\n".join(kept).rstrip("\n") + "\n\n" + "".join(block)
        done_msg = f"已通过 Hosts 屏蔽 {len(TELEMETRY_DOMAINS)} 个系统遥测域名"
    else:
        if _TELEM_MARKER not in cur:
            return Result(ok=True, noop=True, msg="当前未启用 Hosts 遥测屏蔽").as_dict()
        content = ("\n".join(kept).rstrip("\n") + "\n") if kept else ""
        done_msg = "已从 Hosts 移除遥测屏蔽块"

    try:
        _atomic_write_hosts(content)
        return Result(ok=True, msg=done_msg).as_dict()
    except OSError as exc:
        return Result(ok=False, msg=str(exc)).as_dict()


def restore_hosts() -> dict:
    """Restore the hosts file from the backup created by :func:`backup_hosts`.

    返回 ``{"ok", "msg"}``。若没有备份则视为「已是默认/无操作」。
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    if not os.path.isfile(BACKUP_PATH):
        # 没有备份 = 本工具从未备份过原始 hosts：此时还原会覆盖用户手工配置
        # 的现有 hosts（可能根本不是本工具改的），因此绝不写默认值，直接返回。
        return {"ok": True, "msg": "未找到备份，未修改 hosts（本工具尚未优化过，无需还原）"}
    try:
        shutil.copyfile(BACKUP_PATH, HOSTS_PATH)
        return {"ok": True, "msg": "已还原 hosts 到修改前状态"}
    except OSError as exc:
        return {"ok": False, "msg": str(exc)}


def get_status() -> dict:
    """Return a status dict describing the current hosts state.

    ``{"optimized": bool, "entry_count": int, "has_backup": bool}``.
    ``optimized`` 为真表示当前 hosts 含有本工具写入的标记行。
    """
    try:
        cur = _read_current_hosts()
    except OSError:
        return {"optimized": False, "telemetry_blocked": False, "entry_count": 0, "has_backup": os.path.isfile(BACKUP_PATH)}
    marker = "烬工具箱 Hosts 优化"
    optimized = marker in cur
    telemetry_blocked = _TELEM_MARKER in cur
    entry_count = sum(
        1 for ln in cur.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    )
    return {
        "optimized": optimized,
        "telemetry_blocked": telemetry_blocked,
        "entry_count": entry_count,
        "has_backup": os.path.isfile(BACKUP_PATH),
    }


def preview_hosts_conflicts() -> list[str]:
    """返回当前用户 hosts 中将与工具优选条目冲突或含陈旧 GitHub/CDN IP 的行列表。"""
    entries = _read_optimized_entries()
    opt_hosts = {host.lower() for _, host in entries}
    try:
        cur_lines = _read_current_hosts().splitlines()
    except OSError:
        return []
    user_lines = _strip_block(_parse_user_lines(cur_lines), _TELEM_MARKER, _TELEM_END)
    conflicts: list[str] = []
    for ln in user_lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        host_low = parts[1].lower()
        if host_low in opt_hosts or any(dom in host_low for dom in _STALE_CDN_DOMAINS):
            conflicts.append(s)
    return conflicts


def preview() -> str:
    """Return a short human-readable preview of the bundled optimized hosts."""
    entries = _read_optimized_entries()
    head = "\n".join(f"{ip}\t{host}" for ip, host in entries[:12])
    return f"内置 {len(entries)} 条优选 hosts（示例）：\n{head}\n…"
