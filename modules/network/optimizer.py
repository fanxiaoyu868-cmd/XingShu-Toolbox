"""Network optimization helpers built on official Windows commands.

Every operation goes through ``ipconfig`` / ``netsh`` / the TCP-IP registry so
behaviour is predictable and reversible. Destructive operations (Winsock /
TCP-IP reset) require a reboot and are flagged by the caller.
"""
from __future__ import annotations

from ...core import paths
import os
import re
import subprocess

from ...core.admin import is_admin
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.registry import (
    HKEY_LOCAL_MACHINE, enumerate_subkeys, read_value, write_value,
)
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

#: 网络栈 HKLM 写入前的原值备份（ISS-008）
_NET_BACKUP_PATH = paths.app_data_path("network_opt_backup.json")

_TCPIP_IFACES = (
    r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
)

DNS_PRESETS: dict[str, list[str]] = {
    "自动获取": [],
    "114 DNS": ["114.114.114.114", "114.114.115.115"],
    "阿里 DNS": ["223.5.5.5", "223.6.6.6"],
    "腾讯 DNS": ["119.29.29.29", "182.254.116.116"],
    "百度 DNS": ["180.76.76.76"],
    "Google DNS": ["8.8.8.8", "8.8.4.4"],
    "Cloudflare DNS": ["1.1.1.1", "1.0.0.1"],
    "OpenDNS": ["208.67.222.222", "208.67.220.220"],
    "Quad9": ["9.9.9.9", "149.112.112.112"],
}


def _run(cmd: list[str]) -> tuple[int, str]:
    logger.debug("net: %s", " ".join(cmd))
    # 编码交给 core.subproc 的 CMD_ENCODING（native：UTF-8 优先、ANSI 回退），
    # 避免手写 utf-8/gbk 循环；超时保护：netsh 偶发在适配器繁忙时长时间无响应。
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS, timeout=30,
        )
    except subprocess.TimeoutExpired:
        logger.warning("net command timed out: %s", " ".join(cmd))
        return 1, "命令执行超时（30s）"
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def flush_dns() -> tuple[int, str]:
    return _run(["ipconfig", "/flushdns"])


def release_renew() -> tuple[int, str]:
    c1, o1 = _run(["ipconfig", "/release"])
    c2, o2 = _run(["ipconfig", "/renew"])
    return (c1 or c2), (o1 + "\n" + o2)


def reset_winsock() -> tuple[int, str]:
    # Requires a reboot to take effect.
    return _run(["netsh", "winsock", "reset"])


def reset_tcpip() -> tuple[int, str]:
    return _run(["netsh", "int", "ip", "reset"])


def list_adapters() -> list[str]:
    """仅返回「已启用且已连接」的网卡名（批量优化/一键加速目标）。"""
    code, out = _run(["netsh", "interface", "show", "interface"])
    if code != 0:
        return []
    names: list[str] = []
    for line in out.splitlines():
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) < 4:
            continue
        admin = parts[0].lower()
        state = parts[1].lower()
        if admin not in ("enabled", "已启用", "启用"):
            continue
        # 正向白名单：仅 connected/已连接 进入批量目标
        if state not in ("connected", "已连接"):
            continue
        name = " ".join(parts[3:]).strip()
        if name:
            names.append(name)
    return names


def _ps_quote(value: str) -> str:
    """把字符串嵌进 PowerShell 的单引号字面量（单引号翻倍即字面量）。"""
    return value.replace("'", "''")


#: 会被拼进 PowerShell 脚本的网卡名里，一律拒绝的元字符。
#: 网卡名正常来自 ``netsh`` 输出，但这是外部可控输入，不能只靠"应该没人这么叫"。
_PS_FORBIDDEN = (";", "\n", "\r", "\t", "\x00", "&", "|", "`", "$", "\"", "(" , ")")


def _valid_adapter_name(name: str) -> bool:
    if not name or len(name) > 128:
        return False
    return not any(ch in name for ch in _PS_FORBIDDEN)


def get_dns(adapter: str) -> dict | None:
    """读某适配器当前的 IPv4 DNS 与是否 DHCP；读不到返回 ``None``。

    刻意不用 ``netsh interface ip show dns``：它的列名与提示语随系统语言变化，
    解析在中文/英文系统之间必然二选一失败，而"读不到原值"就等于"改完无法恢复"。
    PowerShell 走属性名（``Dhcp`` / ``ServerAddresses``）+ ``ConvertTo-Json``，跨语言一致。
    """
    if not _valid_adapter_name(adapter):
        return None
    alias = _ps_quote(adapter)
    script = (
        "$ErrorActionPreference='Stop';"
        f"$i=Get-NetIPInterface -InterfaceAlias '{alias}' -AddressFamily IPv4;"
        f"$d=Get-DnsClientServerAddress -InterfaceAlias '{alias}' -AddressFamily IPv4;"
        "@{dhcp=($i.Dhcp -eq 'Enabled');servers=@($d.ServerAddresses)}"
        "|ConvertTo-Json -Compress"
    )
    code, out = _run(["powershell", "-NoProfile", "-Command", script])
    if code != 0 or not out:
        return None
    import json

    start = out.find("{")
    if start < 0:
        return None
    try:
        data = json.loads(out[start:])
    except ValueError:
        return None
    servers = data.get("servers") or []
    if isinstance(servers, str):
        servers = [servers]
    return {"dhcp": bool(data.get("dhcp")),
            "servers": [str(s) for s in servers if s]}


def _dns_backup_key(adapter: str) -> str:
    return f"dns\\{adapter}"


def _backup_dns(adapter: str) -> None:
    """改 DNS 前记录原值（首写为准）。读不到原值或落盘失败一律抛 ``OSError``。

    ISS-049：DNS 原先是"点了就写静态"，改前不记录、一键恢复也不管它 ⇒ 用户原有的
    静态/企业 DNS 一旦被覆盖，本工具没有任何恢复路径。
    """
    current = get_dns(adapter)
    if current is None:
        raise OSError(f"读取「{adapter}」当前 DNS 失败，已拒绝修改（没有原值就没有恢复依据）")
    data = load_backup(_NET_BACKUP_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    key = _dns_backup_key(adapter)
    if key in data:
        return
    data[key] = current
    if not save_backup(_NET_BACKUP_PATH, data, hard_fail=True):
        raise OSError(f"网络优化原值备份失败: {_NET_BACKUP_PATH}")


def _dns_note(adapter: str) -> str:
    """成功文案里带上"改之前是什么"，用户即使不用一键恢复也能自己核对。"""
    data = load_backup(_NET_BACKUP_PATH, default={})
    entry = data.get(_dns_backup_key(adapter)) if isinstance(data, dict) else None
    if not entry:
        return ""
    if entry.get("dhcp"):
        return "；原为自动获取（DHCP），已备份，可在「一键恢复」还原"
    old = "、".join(entry.get("servers") or [])
    return f"；原为 {old or '无'}，已备份，可在「一键恢复」还原" if old else ""


def _apply_dns(adapter: str, servers: list[str]) -> tuple[int, str]:
    """真正下发 netsh 的那一步（不含备份，供还原侧复用）。"""
    if not servers:
        return _run(["netsh", "interface", "ip", "set", "dns",
                     f'name="{adapter}"', "dhcp"])
    code, out = _run(["netsh", "interface", "ip", "set", "dns",
                      f'name="{adapter}"', "static", servers[0]])
    if code != 0:
        return code, out
    for extra in servers[1:]:
        _run(["netsh", "interface", "ip", "add", "dns",
              f'name="{adapter}"', extra, "index=2"])
    return 0, out


def set_dns(adapter: str, servers: list[str]) -> tuple[int, str]:
    if not adapter:
        return 1, "未选择网络适配器"
    try:
        _backup_dns(adapter)
    except OSError as exc:
        return 1, str(exc)
    code, out = _apply_dns(adapter, servers)
    if code == 0:
        note = _dns_note(adapter)
        if note:
            out = (out + note) if out else note.lstrip("；")
    return code, out


def dns_backups() -> list[str]:
    """已记录「改前 DNS」的网卡名，供 UI 判断「恢复原 DNS」是否可用。

    只读备份文件，不碰网络。
    """
    data = load_backup(_NET_BACKUP_PATH, default={})
    if not isinstance(data, dict):
        return []
    return sorted(k.split("\\", 1)[1] for k in data
                  if isinstance(k, str) and k.startswith("dns\\") and "\\" in k)


def restore_dns() -> bool:
    """把备份过的网卡 DNS 写回原值；没有备份时是成功的空操作。

    只有写回成功的条目才从备份里丢——失败项保留，下次「一键恢复」还能重试。
    """
    data = load_backup(_NET_BACKUP_PATH, default={})
    if not isinstance(data, dict):
        return True
    keys = [k for k in data if isinstance(k, str) and k.startswith("dns\\")]
    if not keys:
        return True
    ok = True
    done: list[str] = []
    for key in keys:
        adapter = key.split("\\", 1)[1]
        entry = data[key] or {}
        if entry.get("dhcp"):
            code, _ = _apply_dns(adapter, [])
        elif entry.get("servers"):
            code, _ = _apply_dns(adapter, list(entry["servers"]))
        else:
            code = 0          # 备份说"原本没有 DNS"，没什么可写回的
        if code == 0:
            done.append(key)
        else:
            ok = False
    if done:
        for key in done:
            data.pop(key, None)
        if not save_backup(_NET_BACKUP_PATH, data, hard_fail=False):
            ok = False
    return ok


def _backup_registry_value(key, sub: str, name: str) -> None:
    """首次写入前记录原值（存在则保留首次备份）。失败抛 OSError（ISS-008）。"""
    data = load_backup(_NET_BACKUP_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    path = f"{sub}\\{name}"
    if path in data:
        return
    data[path] = {"value": read_value(key, sub, name, None)}
    if not save_backup(_NET_BACKUP_PATH, data, hard_fail=True):
        raise OSError(f"网络优化原值备份失败: {_NET_BACKUP_PATH}")


def _restore_net_value(key, sub: str, name: str) -> bool:
    """按备份还原；无备份则删除值（保持旧语义）。**返回是否成功**。

    ⚠ ISS-027/P1（2026-09-14 修复）：此前返回 ``None`` 且把 ``DeleteValue`` 的
    ``OSError`` 静默吞掉，导致**所有 disable 分支无条件报成功**（假成功，
    与 ISS-021 同型）。现在写/删结果如实上报，调用方必须聚合返回值。
    """
    data = load_backup(_NET_BACKUP_PATH, default={})
    entry = data.get(f"{sub}\\{name}") if isinstance(data, dict) else None
    if entry and entry.get("value") is not None:
        return bool(write_value(key, sub, name, entry["value"], 4))
    try:
        import winreg

        with winreg.OpenKey(key, sub, 0, winreg.KEY_SET_VALUE) as hk:
            winreg.DeleteValue(hk, name)
        return True
    except FileNotFoundError:
        # 值本就不存在（从未写过）——目标状态已达成，算成功
        return True
    except OSError as exc:
        logger.warning("restore net value failed (%s\\%s): %s", sub, name, exc)
        return False


def tcp_tweak(enable: bool) -> bool:
    """Enable/disable low-latency TCP tweaks on every interface.

    Sets ``TCPAckFrequency=1`` and ``TcpDelAckTicks=0`` (faster ACKs) when
    enabled, removes them when disabled. Requires administrator rights.
    """
    status, guids = enumerate_subkeys(HKEY_LOCAL_MACHINE, _TCPIP_IFACES)
    if status != "ok":
        # ISS-153：枚举失败时下面的循环体一次都不会执行，旧写法带着 ok=True 直接返回
        # True ⇒ 界面、restore_all、进游戏自动应用三处一起报"已应用/已恢复"，
        # 而系统一个字节都没被碰过。读不到就必须拒报成功，与备份失败那条分支同一种处理。
        logger.warning("tcp_tweak 读不到网卡接口列表（%s：%s），拒绝报告成功",
                       status, _TCPIP_IFACES)
        return False
    ok = True
    for guid in guids:
        sub = f"{_TCPIP_IFACES}\\{guid}"
        if enable:
            try:
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, "TCPAckFrequency")
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, "TCPNoDelay")
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, "TcpDelAckTicks")
            except OSError as exc:
                logger.warning("tcp_tweak backup failed: %s", exc)
                return False
            ok &= write_value(HKEY_LOCAL_MACHINE, sub, "TCPAckFrequency", 1, 4)
            ok &= write_value(HKEY_LOCAL_MACHINE, sub, "TCPNoDelay", 1, 4)
            ok &= write_value(HKEY_LOCAL_MACHINE, sub, "TcpDelAckTicks", 0, 4)
        else:
            # ISS-027：逐个聚合真实结果，避免"回切失败却报成功"
            ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, "TCPAckFrequency")
            ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, "TCPNoDelay")
            ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, "TcpDelAckTicks")
    return ok


def afd_tweak(enable: bool) -> bool:
    """Tweak AFD (Ancillary Function Driver) socket buffers.

    Larger send/receive windows and lower fast thresholds can improve
    responsiveness for real-time applications. Based on community socket
    tuning guides (IzanagiOP Scatter Pack, DRX Optimizer).
    """
    sub = r"SYSTEM\CurrentControlSet\Services\AFD\Parameters"
    names = (
        "DefaultSendWindow",
        "DefaultReceiveWindow",
        "FastSendDatagramThreshold",
        "FastCopyReceiveThreshold",
    )
    if enable:
        try:
            for n in names:
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, n)
        except OSError as exc:
            logger.warning("afd_tweak backup failed: %s", exc)
            return False
        return (
            write_value(HKEY_LOCAL_MACHINE, sub, "DefaultSendWindow", 65536, 4)
            and write_value(HKEY_LOCAL_MACHINE, sub, "DefaultReceiveWindow", 65536, 4)
            and write_value(HKEY_LOCAL_MACHINE, sub, "FastSendDatagramThreshold", 1024, 4)
            and write_value(HKEY_LOCAL_MACHINE, sub, "FastCopyReceiveThreshold", 1024, 4)
        )
    ok = True
    for n in names:
        ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, n)
    return ok


def ndis_tweak(enable: bool) -> bool:
    """Disable NDIS packet ownership tracking to reduce per-packet overhead."""
    sub = r"SYSTEM\CurrentControlSet\Services\NDIS\Parameters"
    name = "TrackNblOwner"
    if enable:
        try:
            _backup_registry_value(HKEY_LOCAL_MACHINE, sub, name)
        except OSError as exc:
            logger.warning("ndis_tweak backup failed: %s", exc)
            return False
        return write_value(HKEY_LOCAL_MACHINE, sub, name, 0, 4)
    return _restore_net_value(HKEY_LOCAL_MACHINE, sub, name)


def _netsh_snapshot_path() -> str:
    return os.path.join(os.path.dirname(_NET_BACKUP_PATH), "netsh_global_snapshot.txt")


def _save_netsh_snapshot() -> None:
    """首次应用游戏档前，把 `netsh int tcp show global` 原文存一份。

    为什么存原文而不做结构化备份：这些字段只能靠 netsh 读，而它的输出标签**随系统
    语言变化**（"Initial RTO" / "初始 RTO"），按标签解析成字典再回写，在别的 locale
    上会静默解析失败、把"还原"变成"什么都没还原"。存原文至少保证人可查证与手工恢复。
    """
    path = _netsh_snapshot_path()
    if os.path.exists(path):
        return                      # 首次快照即最终快照：重复应用不该覆盖掉"最原始"那份
    code, out = _run(["netsh", "int", "tcp", "show", "global"])
    if code != 0 or not out.strip():
        logger.warning("netsh 快照读取失败，无法留存原始全局档 (code=%s)", code)
        return
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(out)
    except OSError as exc:
        logger.warning("netsh 快照写入失败: %s", exc)


def tcp_global_optimize(enable: bool) -> tuple[int, str]:
    """Apply / restore the netsh global TCP gaming profile (ALit-NetworkOptimizer).

    Enable: autotuninglevel=normal, ecncapability=enabled, rss=enabled,
    timestamps=disabled, initialrto=300, congestion provider ctcp.
    Restore: back to Windows defaults (autotuning=normal, ecn=enabled,
    rss=enabled, timestamps=enabled, initialrto=1000, congestion cubic).

    ⚠ ISS-045：``enable=False`` 是**重置为 Windows 默认值**，不是"还原到你原来的
    自定义值"——netsh 没有注册表那样的原值可查。为把这件事变可查、可手工恢复，
    首次 ``enable=True`` 前会把原始输出存成 ``netsh_global_snapshot.txt``，
    并在返回文案里如实说明，不再假装"已还原"。

    注意：原 ``netsh_global_tweaks`` 会关闭 autotuninglevel，这可能反而损害
    吞吐；此处改为游戏社区推荐的 ``normal`` 档，更稳妥。
    """
    if enable:
        _save_netsh_snapshot()
        cmds = [
            ["netsh", "int", "tcp", "set", "global", "autotuninglevel=normal"],
            ["netsh", "int", "tcp", "set", "global", "ecncapability=enabled"],
            ["netsh", "int", "tcp", "set", "global", "rss=enabled"],
            ["netsh", "int", "tcp", "set", "global", "timestamps=disabled"],
            ["netsh", "int", "tcp", "set", "global", "initialrto=300"],
            # Win11 默认 cubic 在现代宽带与丢包恢复上显著优于老旧 ctcp，
            # 作为推荐拥塞控制算法可防止部分链路降速。
            ["netsh", "int", "tcp", "set", "global", "supplemental",
             "template=internet", "congestionprovider=cubic"],
        ]
    else:
        cmds = [
            ["netsh", "int", "tcp", "set", "global", "autotuninglevel=normal"],
            ["netsh", "int", "tcp", "set", "global", "ecncapability=enabled"],
            ["netsh", "int", "tcp", "set", "global", "rss=enabled"],
            ["netsh", "int", "tcp", "set", "global", "timestamps=enabled"],
            ["netsh", "int", "tcp", "set", "global", "initialrto=1000"],
            ["netsh", "int", "tcp", "set", "global", "supplemental",
             "template=internet", "congestionprovider=cubic"],
        ]
    out_lines: list[str] = []
    last_code = 0
    for idx, cmd in enumerate(cmds):
        code, out = _run(cmd)
        # supplemental 子模板拥塞控制在部分精简/Win11 构建版下可能受限；
        # 核心 5 项全局设置已全部成功时不因末尾 supplemental 单独报错而否定前项。
        if code != 0 and "supplemental" in cmd and last_code == 0:
            logger.warning("netsh supplemental 未应用 (rc=%s): %s", code, out)
            if out:
                out_lines.append(f"supplemental 提示：{out}")
            continue
        last_code = last_code or code
        if out:
            out_lines.append(out)
    if not enable:
        snap = _netsh_snapshot_path()
        out_lines.append(
            "（已重置为 Windows 默认全局档；如需核对改动前的原始值见 %s）"
            % snap if os.path.exists(snap)
            else "（已重置为 Windows 默认全局档；本机未留存改动前的快照）"
        )
    return last_code, "\n".join(out_lines)


def tcp_global_status() -> bool:
    """检测 netsh 全局 TCP 游戏档是否生效（initialrto=300 为优化态标志）。

    与 :func:`tcp_global_optimize` 配套：面板据此刷新按钮文案，避免
    应用重启后 UI 显示与系统实际状态不一致（旧实现仅靠按钮文案记忆）。
    """
    code, out = _run(["netsh", "int", "tcp", "show", "global"])
    if code != 0:
        return False
    for line in out.splitlines():
        if "rto" not in line.lower():
            continue
        # 行形如 "Initial RTO : 300"（英） / "初始 RTO   : 300"（中）
        val = line.split(":", 1)[-1].strip()
        if val == "300":
            return True
        if val.isdigit():
            return False
    return False


def tcp_fastopen_tweak(enable: bool) -> bool:
    """Enable/disable TCP Fast Open (TFO) on the system.

    Sets ``TcpFastOpen=1`` and ``TcpFastOpenFallback=1`` so new connections can
    skip a round-trip (reference: AmazeNetwork / Pingle low-latency guides).
    Restore restores from backup or deletes so Windows falls back to default.
    """
    sub = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
    names = ("TcpFastOpen", "TcpFastOpenFallback")
    if enable:
        try:
            for n in names:
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, n)
        except OSError as exc:
            logger.warning("tcp_fastopen backup failed: %s", exc)
            return False
        return (
            write_value(HKEY_LOCAL_MACHINE, sub, "TcpFastOpen", 1, 4)
            and write_value(HKEY_LOCAL_MACHINE, sub, "TcpFastOpenFallback", 1, 4)
        )
    ok = True
    for n in names:
        ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, n)
    return ok


def tcp_timed_wait_delay(enable: bool) -> bool:
    """Set ``TcpTimedWaitDelay=30`` to speed up ephemeral port recycling.

    Restore restores from backup so Windows falls back to the original value.
    """
    sub = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
    name = "TcpTimedWaitDelay"
    if enable:
        try:
            _backup_registry_value(HKEY_LOCAL_MACHINE, sub, name)
        except OSError as exc:
            logger.warning("timed_wait backup failed: %s", exc)
            return False
        return write_value(HKEY_LOCAL_MACHINE, sub, name, 30, 4)
    return _restore_net_value(HKEY_LOCAL_MACHINE, sub, name)


def tcp_windows_at_tcpip(enable: bool) -> bool:
    """Set ``DefaultSendWindow`` / ``DefaultReceiveWindow`` = 65535 under
    ``Tcpip\\Parameters`` (complements the AFD\\Parameters windows)."""
    sub = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
    names = ("DefaultSendWindow", "DefaultReceiveWindow")
    if enable:
        try:
            for n in names:
                _backup_registry_value(HKEY_LOCAL_MACHINE, sub, n)
        except OSError as exc:
            logger.warning("tcp_windows backup failed: %s", exc)
            return False
        return (
            write_value(HKEY_LOCAL_MACHINE, sub, "DefaultSendWindow", 65535, 4)
            and write_value(HKEY_LOCAL_MACHINE, sub, "DefaultReceiveWindow", 65535, 4)
        )
    ok = True
    for n in names:
        ok &= _restore_net_value(HKEY_LOCAL_MACHINE, sub, n)
    return ok


# ---------------------------------------------------------------------------
# 状态回读（供 UI 按钮显示「启用 / 禁用」真实状态）
# ---------------------------------------------------------------------------

def _has_value(sub: str, name: str) -> bool:
    """子键下指定值是否存在。"""
    return read_value(HKEY_LOCAL_MACHINE, sub, name, None) is not None


def _has_any(sub: str, names: tuple[str, ...]) -> bool:
    """子键下是否存在任一指定值。"""
    return any(_has_value(sub, n) for n in names)


def tcp_tweak_status() -> bool:
    """任一网卡是否写入了 TCP 低延迟值。

    ISS-153 的已知残留：读不到接口列表时这里只能返回 False（卡片于是显示「未优化」），
    而「读不到」和「没优化」是两件事。它不再造成假成功 —— 点应用会走上面那条拒报成功的分支；
    但**标签仍然是错的**，要等卡片支持三态（同 ISS-059 的 `reg_state`）才能改对，已记在台账里。
    """
    status, guids = enumerate_subkeys(HKEY_LOCAL_MACHINE, _TCPIP_IFACES)
    if status != "ok":
        logger.warning("tcp_tweak_status 读不到网卡接口列表（%s：%s），按未知处理",
                       status, _TCPIP_IFACES)
        return False
    for guid in guids:
        if _has_any(f"{_TCPIP_IFACES}\\{guid}", ("TCPAckFrequency", "TCPNoDelay", "TcpDelAckTicks")):
            return True
    return False


def afd_tweak_status() -> bool:
    return _has_any(r"SYSTEM\CurrentControlSet\Services\AFD\Parameters",
                    ("DefaultSendWindow", "DefaultReceiveWindow", "FastSendDatagramThreshold"))


def ndis_tweak_status() -> bool:
    return _has_value(r"SYSTEM\CurrentControlSet\Services\NDIS\Parameters", "TrackNblOwner")


def tcp_fastopen_status() -> bool:
    return _has_value(r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "TcpFastOpen")


def tcp_timed_wait_status() -> bool:
    return _has_value(r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "TcpTimedWaitDelay")


def tcp_windows_status() -> bool:
    return _has_any(r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters",
                    ("DefaultSendWindow", "DefaultReceiveWindow"))


#: 网络开关「当前是否已写入」只读映射——gamesession 等只读引用本表，
#: 勿再用字符串 getattr（键改名会静默 False）。
#: ⚠ 刻意**不含** fast_open：`tcp_fastopen_status` 存在但 gamesession 的
#: NETWORK_KEYS 没有它，进表=悄悄扩大游戏档可开关集合（test_unit 钉着
#: STATUS_FNS == NETWORK_KEYS）。操作契约的步骤表与本表按函数同源，
#: fastopen 因此也不在 F6 操作里（见 _NETWORK_OP_STEPS 注释）。
STATUS_FNS: dict[str, callable] = {
    "tcp": tcp_tweak_status,
    "afd": afd_tweak_status,
    "ndis": ndis_tweak_status,
    "timed_wait": tcp_timed_wait_status,
    "windows": tcp_windows_status,
}


#: 每族只读元信息与核验规则表（用于面板结构化开关行 + 双层真伪核验抽屉）。
NETWORK_STACK_SPECS: tuple[dict, ...] = (
    {
        "key": "tcp",
        "title": "TCP 低延迟 (AckFrequency / NoDelay) [传统兼容]",
        "desc": "关闭延迟确认；仅作用于 TCP，现代游戏多走 UDP，且会提高 ACK 中断开销（已移出默认一键加速，按需单独测试）。",
        "requires_reboot": True,
    },
    {
        "key": "afd",
        "title": "AFD Socket 缓冲区优化",
        "desc": "扩大 AFD 默认收发窗口并降低快发阈值（64KB / 1024B，修改后需重启生效）。",
        "requires_reboot": True,
    },
    {
        "key": "ndis",
        "title": "NDIS 报文所有权开销精简",
        "desc": "关闭 TrackNblOwner 冗余追踪，降低高 PPS 驱动开销。",
        "requires_reboot": True,
    },
    {
        "key": "netsh",
        "title": "Netsh TCP 全局游戏档",
        "desc": "Autotuning=normal、ECN+RSS 启用、关闭时间戳、InitialRTO=300ms、拥塞控制 Cubic。",
        "requires_reboot": False,
    },
    {
        "key": "tfo",
        "title": "TCP Fast Open 快速打开",
        "desc": "允许受支持的 TCP 连接在握手阶段携带首包数据（含回退保护）。",
        "requires_reboot": True,
    },
    {
        "key": "twt",
        "title": "TcpTimedWaitDelay 端口快速回收",
        "desc": "将 TIME_WAIT 回收时间设为 30s，避免高频重连耗尽端口。",
        "requires_reboot": True,
    },
    {
        "key": "win",
        "title": "Tcpip 全局收发窗口 (65535) [传统兼容]",
        "desc": "固定默认 Send/Receive Window=65535；高带宽链路可能限速，仅老旧兼容排障用（已移出默认一键加速）。",
        "requires_reboot": True,
    },
)


def probe_network_stack(*, include_netsh: bool = True) -> dict:
    """只读双层核验 7 项网络协议栈优化状态与逐键 Diff。"""
    from ...core.verify_probe import verify_reg_entries

    rows: list[dict] = []

    # 1. TCP 接口族（汇总当前注册表接口覆盖情况）
    iface_status, guids = enumerate_subkeys(HKEY_LOCAL_MACHINE, _TCPIP_IFACES)
    tcp_items: list[dict] = []
    tcp_hit = 0
    tcp_total = 0
    if iface_status == "ok" and guids:
        for guid in guids:
            sub = f"{_TCPIP_IFACES}\\{guid}"
            vals = {
                "TCPAckFrequency": read_value(HKEY_LOCAL_MACHINE, sub, "TCPAckFrequency", None),
                "TCPNoDelay": read_value(HKEY_LOCAL_MACHINE, sub, "TCPNoDelay", None),
                "TcpDelAckTicks": read_value(HKEY_LOCAL_MACHINE, sub, "TcpDelAckTicks", None),
            }
            if any(v is not None for v in vals.values()):
                tcp_total += 1
                ok_iface = (
                    vals["TCPAckFrequency"] == 1
                    and vals["TCPNoDelay"] == 1
                    and vals["TcpDelAckTicks"] == 0
                )
                if ok_iface:
                    tcp_hit += 1
                if len(tcp_items) < 6:
                    tcp_items.append({
                        "path": f"HKLM\\...\\Interfaces\\{guid[:10]}…",
                        "expected": "Ack=1, NoDelay=1, DelAck=0",
                        "actual": f"Ack={vals['TCPAckFrequency']}, NoDelay={vals['TCPNoDelay']}, DelAck={vals['TcpDelAckTicks']}",
                        "matched": ok_iface,
                    })
    tcp_verify = {
        "status": "reboot_pending" if (tcp_hit > 0 and tcp_hit == tcp_total) else ("partial" if tcp_total > 0 else "default"),
        "tone": "warn" if (tcp_hit > 0 and tcp_hit == tcp_total) else ("warn" if tcp_total > 0 else "neutral"),
        "badge": "已写入·待重启" if (tcp_hit > 0 and tcp_hit == tcp_total) else (f"部分接口 ({tcp_hit}/{tcp_total})" if tcp_total > 0 else "未应用(默认)"),
        "matched": tcp_hit,
        "total": tcp_total or len(guids or []),
        "requires_reboot": True,
        "runtime_note": f"已配置 {tcp_total}/{len(guids or [])} 个网络接口子键" if iface_status == "ok" else "读取网卡接口注册表失败",
        "items": tcp_items,
    }
    rows.append({"key": "tcp", "enabled": tcp_total > 0, "verify": tcp_verify})

    # 2/3/5/6/7. 单键/多键固定 HKLM 路径族（AFD 修改必须重启驱动栈方生效）
    reg_specs = (
        ("afd", True, (
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\AFD\Parameters", "DefaultSendWindow", 65536),
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\AFD\Parameters", "DefaultReceiveWindow", 65536),
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\AFD\Parameters", "FastSendDatagramThreshold", 1024),
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\AFD\Parameters", "FastCopyReceiveThreshold", 1024),
        )),
        ("ndis", True, (
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\NDIS\Parameters", "TrackNblOwner", 0),
        )),
        ("tfo", True, (
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "TcpFastOpen", 1),
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "TcpFastOpenFallback", 1),
        )),
        ("twt", True, (
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "TcpTimedWaitDelay", 30),
        )),
        ("win", True, (
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "DefaultSendWindow", 65535),
            (HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters", "DefaultReceiveWindow", 65535),
        )),
    )
    for key, req_reboot, entries in reg_specs:
        res = verify_reg_entries(entries, requires_reboot=req_reboot)
        vf = res.get("verify") or {}
        rows.append({"key": key, "enabled": int(vf.get("matched") or 0) > 0, "verify": vf})

    # 4. Netsh 全局游戏档（实测 netsh show global）
    if include_netsh:
        netsh_on = tcp_global_status()
        netsh_vf = {
            "status": "verified_live" if netsh_on else "default",
            "tone": "ok" if netsh_on else "neutral",
            "badge": "已核验生效" if netsh_on else "未应用(默认)",
            "matched": 1 if netsh_on else 0,
            "total": 1,
            "requires_reboot": False,
            "runtime_note": "netsh int tcp show global 实时实测（Initial RTO=300ms）",
            "items": [{
                "path": "netsh int tcp global (Initial RTO)",
                "expected": "300",
                "actual": "300" if netsh_on else "系统默认 (!=300)",
                "matched": netsh_on,
            }],
        }
    else:
        netsh_on = False
        netsh_vf = {
            "status": "default",
            "tone": "neutral",
            "badge": "查询中…",
            "matched": 0,
            "total": 1,
            "requires_reboot": False,
            "runtime_note": "",
            "items": [],
        }
    # 按 NETWORK_STACK_SPECS 固定顺序返回
    by_key = {r["key"]: r for r in rows}
    by_key["netsh"] = {"key": "netsh", "enabled": netsh_on, "verify": netsh_vf}
    ordered = [by_key[spec["key"]] for spec in NETWORK_STACK_SPECS]
    active = sum(1 for r in ordered if r["enabled"])
    return {"items": ordered, "active": active, "total": len(ordered)}


def restore_network_optimize() -> dict:
    """网络页「一键还原网络默认」：可逆恢复协议栈 + Netsh + DNS + Hosts + QoS。"""
    from ...core.result import Result
    from . import hosts_opt, qos_policy

    if not is_admin():
        return Result(ok=False, msg="需要以管理员身份运行才能还原网络优化设置").as_dict()

    steps: list[tuple[str, bool]] = [
        ("TCP 低延迟", tcp_tweak(False)),
        ("AFD 缓冲", afd_tweak(False)),
        ("NDIS 开销", ndis_tweak(False)),
        ("TCP Fast Open", tcp_fastopen_tweak(False)),
        ("TcpTimedWaitDelay", tcp_timed_wait_delay(False)),
        ("Tcpip 窗口", tcp_windows_at_tcpip(False)),
    ]
    code, _ = tcp_global_optimize(False)
    steps.append(("Netsh 全局", code == 0))
    steps.append(("DNS", restore_dns()))
    hr = hosts_opt.restore_hosts()
    steps.append(("Hosts", bool(hr.get("ok"))))
    qr = qos_policy.remove_game_qos(None)
    steps.append(("游戏 QoS", bool(qr.get("ok"))))

    failed = [name for name, ok in steps if not ok]
    done = [name for name, ok in steps if ok]
    if failed:
        return Result(
            ok=False,
            msg=f"已还原 {len(done)} 项，{len(failed)} 项失败：{'、'.join(failed)}",
            extra={"failed": failed, "done": done},
        ).as_dict()
    return Result(
        ok=True,
        msg=f"已还原全部 {len(done)} 项网络优化（协议栈 / Netsh / DNS / Hosts / QoS）",
        extra={"failed": [], "done": done},
    ).as_dict()


def master_optimize(*, include_legacy: bool = False) -> dict:
    """一键网络加速（现代 Win11 游戏档）：批量执行非破坏性且无过时副作用的网络优化。

    默认排除在 Win11 高带宽/UDP 游戏中无收益或易限速的传统兼容项
    （``TCP 低延迟`` 与静态 65535 ``Tcpip 窗口``）；若显式传入 ``include_legacy=True``
    则全量应用。每步独立隔离并留有可还原备份，全部成功 ``ok`` 才为 True。
    """
    from . import adapter_opt

    steps = [
        ("刷新 DNS", lambda: flush_dns()),
        ("AFD 缓冲", lambda: afd_tweak(True)),
        ("NDIS 开销", lambda: ndis_tweak(True)),
        ("Netsh 全局游戏档", lambda: tcp_global_optimize(True)),
        ("TCP Fast Open", lambda: tcp_fastopen_tweak(True)),
        ("TcpTimedWaitDelay", lambda: tcp_timed_wait_delay(True)),
    ]
    if include_legacy:
        steps.extend([
            ("TCP 低延迟", lambda: tcp_tweak(True)),
            ("Tcpip 窗口", lambda: tcp_windows_at_tcpip(True)),
        ])
    msgs: list[str] = []
    failed: list[str] = []

    def _step_ok(result) -> bool:
        """统一判定步骤返回值：(code, out) 元组看 code==0；dict 看 ok 字段；
        其余（True / None）视为成功。"""
        if isinstance(result, tuple) and len(result) == 2:
            return result[0] == 0
        if isinstance(result, dict):
            return bool(result.get("ok"))
        return result is not False

    for name, fn in steps:
        try:
            if _step_ok(fn()):
                msgs.append(f"{name}：完成")
            else:
                logger.warning("master_optimize %s reported failure", name)
                msgs.append(f"{name}：失败")
                failed.append(name)
        except Exception as exc:
            logger.warning("master_optimize %s failed: %s", name, exc)
            msgs.append(f"{name}：失败({exc})")
            failed.append(name)
    try:
        if is_admin():
            res = adapter_opt.apply_adapter_optimize(None)
            if res.get("ok"):
                msgs.append(f"网卡优化：{res.get('msg', '')}")
            else:
                msgs.append(f"网卡优化：失败({res.get('msg', '')})")
                failed.append("网卡优化")
    except Exception as exc:
        msgs.append(f"网卡优化：失败({exc})")
        failed.append("网卡优化")
    return {"ok": not failed, "msg": "；".join(msgs), "failed": failed}


def detect_mtu(host: str = "www.baidu.com") -> dict:
    """Find the largest unfragmented packet size to a host (binary search)."""
    import socket

    try:
        addr = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
    except Exception as exc:
        return {"ok": False, "msg": str(exc), "mtu": None}

    lo, hi = 548, 1472
    best = lo
    while lo <= hi:
        mid = (lo + hi) // 2
        code, _ = _run(["ping", "-f", "-n", "1", "-l", str(mid), "-w", "1000", addr])
        if code == 0:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return {"ok": True, "msg": f"到 {host} 的最大不分片载荷：{best} bytes（MTU ≈ {best + 28}）", "mtu": best + 28}


# --- F6 操作契约接入（GPT 阶段 B：网络族并行入口，2026-10-08） ----------------
# 把六个注册表开关族（TCP 低延迟 / AFD / NDIS / Fast Open / TimedWait / 窗口）
# 表达为**一个**可声明操作的六步。三个刻意决策：
# 1. 粒度 = 每 tweak 一步而不是每注册表值一步：这些函数本来就是完整子操作
#    （内部自带磁盘备份 _backup_registry_value，首写为准；disable 分支走
#    _restore_net_value），拆细只会把模块私有原语暴露进声明；
# 2. restore = 同函数的反向开关：备份与恢复都落在模块自己的磁盘备份上，
#    比 runner 的内存备份更强（进程死了也能还原）；
# 3. **行为差异要明说**：旧 master_optimize 是"一步失败不中断其余、已生效项
#    保留"；管线是"任一步失败 ⇒ 逆序回滚全部已写项"。全有或全无更安全
#    （不留半残状态），作为并行入口先并行存在，面板切换由后续决定。
# 非注册表步骤（刷新 DNS / netsh 全局档 / 网卡优化）不进本操作：它们没有
# "读原值-写-读回"形状，硬塞是假契约。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    execute as _execute_operation,
)

#: (人读名, 开关函数, 只读状态函数)。与 STATUS_FNS **按函数**同源（tests/
#: test_network_operation 钉住），别只加一边。⚠ TCP Fast Open 刻意不在内：
#: 它的状态函数不在 STATUS_FNS（= gamesession 可开关集合）里，进操作就等于
#: 让它获得了与其它族不同的"无消费方的执行入口"；要么一起进 STATUS_FNS 并扩
#: NETWORK_KEYS（功能变更），要么保持只读旁路——本仓选后者。
_NETWORK_OP_STEPS: tuple[tuple[str, callable, callable], ...] = (
    ("TCP 低延迟", tcp_tweak, tcp_tweak_status),
    ("AFD 缓冲", afd_tweak, afd_tweak_status),
    ("NDIS 开销", ndis_tweak, ndis_tweak_status),
    ("TcpTimedWaitDelay", tcp_timed_wait_delay, tcp_timed_wait_status),
    ("Tcpip 窗口", tcp_windows_at_tcpip, tcp_windows_status),
)


def build_network_registry_operation(*, enable: bool = True) -> OperationDescriptor:
    """构建"网络注册表开关族"操作。步骤静态（六族固定），无需构建期 IO。"""
    return OperationDescriptor(
        id="network.registry_tweaks",
        module="modules.network.optimizer",
        title="网络注册表优化（批量启用）" if enable else "网络注册表优化（批量关闭）",
        risk=RISK_MEDIUM,           # 批量 HKLM 写；逐族有磁盘备份可还原
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="network",
        success_msg=f"已{'启用' if enable else '关闭'} {len(_NETWORK_OP_STEPS)} 族网络优化",
        steps=tuple(
            OpStep(
                name=label,
                do_write=lambda fn=fn, e=enable: fn(e),
                restore=lambda fn=fn, e=enable: fn(not e),
                read_back=lambda sf=sf: sf(),
                expect=enable,
                # read_before 缺省：这六族没有"单值原值"可读（tcp 族按接口枚举
                # 动态展开），原值事实存在模块自己的磁盘备份里。
            )
            for label, fn, sf in _NETWORK_OP_STEPS
        ),
    )


def run_network_registry_operation(
    *, enable: bool = True,
    admin_ok: bool | None = None,
    confirm=None,
    dry_run: bool = False,
    audit=None,
) -> dict:
    """并行入口：经 F6 管线执行。返回 Result.as_dict()（ok/msg/noop + extra）。"""
    op = build_network_registry_operation(enable=enable)
    return _execute_operation(op, admin_ok=admin_ok, confirm=confirm,
                              dry_run=dry_run, audit=audit).as_dict()
