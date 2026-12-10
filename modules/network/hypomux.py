"""多网卡带宽聚合 HTTP 代理（HypoMux 算法纯 Python 复刻）。

原始 ``HypoMuxLite.cs`` 的思路：在 ``127.0.0.1:10801`` 起一个 HTTP/HTTPS 代理，
对每条新连接用**轮询**方式选择一块活动网卡，并通过
``socket.Bind(本机网卡IP)`` + ``IP_UNICAST_IF``（Windows socket 选项 31）强制
该连接从指定网卡出站，从而把多条链路的带宽叠加。

相比原版（需要 .NET 运行时与编译），本实现：
* 纯标准库（``socket`` / ``threading`` / ``ctypes``），无需任何外部二进制；
* 用 ``ctypes`` 调用 ``iphlpapi.GetAdaptersAddresses`` 枚举活动 IPv4 网卡与
  IfIndex（等价于 .NET 的 ``NetworkInterface``）；
* 启动代理时自动设置 Windows 系统代理（HKCU Internet Settings），停止时恢复；
* 暴露清晰的 ``HypoMuxProxy`` 类接口，便于其它模块复用。

接口速览
--------
* :meth:`HypoMuxProxy.list_nics`   —— 枚举可用活动网卡（IP / IfIndex / 速率）
* :meth:`HypoMuxProxy.start`       —— 启动代理（设置系统代理）
* :meth:`HypoMuxProxy.stop`        —— 停止代理（恢复系统代理）
* :meth:`HypoMuxProxy.status`      —— 返回运行状态与统计
* :func:`set_system_proxy` / :func:`restore_system_proxy` —— 系统代理设/恢复

注意：绑定到特定网卡出站与设置系统代理在普通用户下通常即可工作；
若系统代理写入受限，请以管理员身份运行。该代理仅在「多网卡同时在线」时
才能体现带宽聚合效果，单网卡下仍可作为普通加速代理使用。
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import socket
import struct
import threading
import time

from ...core.log import get_logger
from ...core.paths import app_data_path

logger = get_logger()

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 10801

# Windows socket 选项：强制 IPv4 出站接口（等价于 C# 的 IP_UNICAST_IF）。
_IP_UNICAST_IF = 31

# --- iphlpapi 常量 ---
AF_INET = 2
GAA_FLAG_SKIP_ANYCAST = 0x0002
GAA_FLAG_SKIP_MULTICAST = 0x0004
GAA_FLAG_SKIP_DNS_SERVER = 0x0008
GAA_FLAG_INCLUDE_PREFIX = 0x0010
ERROR_BUFFER_OVERFLOW = 111
MAX_ADAPTER_ADDRESS_LENGTH = 8


class _SOCKADDR(ctypes.Structure):
    _fields_ = [("sa_family", ctypes.c_ushort), ("sa_data", ctypes.c_byte * 14)]


class _SOCKADDR_IN(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_byte * 8),
    ]


# 简化版 IP_ADAPTER_ADDRESSES（仅需我们关心的字段，布局对齐 Windows x64）。
class _IP_ADAPTER_ADDRESSES(ctypes.Structure):
    pass


_IP_ADAPTER_ADDRESSES._fields_ = [
    ("Length", ctypes.c_ulong),
    ("IfIndex", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_IP_ADAPTER_ADDRESSES)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.c_void_p),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", ctypes.c_wchar_p),
    ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p),
    ("PhysicalAddress", ctypes.c_byte * MAX_ADAPTER_ADDRESS_LENGTH),
    ("PhysicalAddressLength", ctypes.c_ulong),
    ("Flags", ctypes.c_ulong),
    ("Mtu", ctypes.c_ulong),
    ("IfType", ctypes.c_ulong),
    ("OperStatus", ctypes.c_ulong),
    ("Ipv4IfIndex", ctypes.c_ulong),
    ("NetProfile", ctypes.c_void_p),
    ("MulticastCast", ctypes.c_void_p),
]


class _SOCKET_ADDRESS(ctypes.Structure):
    """Windows ``SOCKET_ADDRESS``: pointer to a sockaddr plus its length."""
    _fields_ = [
        ("lpSockaddr", ctypes.POINTER(_SOCKADDR)),
        ("iSockaddrLength", ctypes.c_int),
    ]


class _IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
    _fields_ = [
        ("Length", ctypes.c_ulong),
        ("Flags", ctypes.c_ulong),
        ("Next", ctypes.c_void_p),
        ("Address", _SOCKET_ADDRESS),
        ("PrefixOrigin", ctypes.c_int),
        ("SuffixOrigin", ctypes.c_int),
        ("DadState", ctypes.c_int),
        ("ValidLifetime", ctypes.c_ulong),
        ("PreferredLifetime", ctypes.c_ulong),
        ("LeaseLifetime", ctypes.c_ulong),
        ("OnLinkPrefixLength", ctypes.c_byte),
    ]


def _iphlpapi():
    return ctypes.windll.iphlpapi


def list_nics() -> list[dict]:
    """Enumerate active IPv4 adapters with IP, IfIndex and link speed.

    Returns a list of ``{"name", "ip", "if_index", "up"}`` dicts.
    Only adapters that are 'Up' and have an IPv4 address are returned.
    """
    try:
        api = _iphlpapi()
    except Exception as exc:  # pragma: no cover - non-Windows
        logger.warning("iphlpapi unavailable: %s", exc)
        return []

    flags = (GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST |
             GAA_FLAG_SKIP_DNS_SERVER | GAA_FLAG_INCLUDE_PREFIX)
    size = ctypes.c_ulong(15000)
    buf = ctypes.create_string_buffer(size.value)
    ret = api.GetAdaptersAddresses(
        AF_INET, flags, None, ctypes.byref(buf), ctypes.byref(size)
    )
    if ret == ERROR_BUFFER_OVERFLOW:
        buf = ctypes.create_string_buffer(size.value)
        ret = api.GetAdaptersAddresses(
            AF_INET, flags, None, ctypes.byref(buf), ctypes.byref(size)
        )
    if ret != 0:
        logger.warning("GetAdaptersAddresses failed: %s", ret)
        return []

    nics: list[dict] = []
    adapter = ctypes.cast(buf, ctypes.POINTER(_IP_ADAPTER_ADDRESSES))
    while adapter:
        a = adapter.contents
        up = a.OperStatus == 1  # IfOperStatusUp
        ip = None
        ua = a.FirstUnicastAddress
        while ua:
            ua_s = ctypes.cast(ua, ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)).contents
            sockaddr = ua_s.Address.lpSockaddr
            if not sockaddr:
                ua = ua_s.Next
                continue
            fam = sockaddr.contents.sa_family
            if fam == AF_INET:
                sin = ctypes.cast(sockaddr, ctypes.POINTER(_SOCKADDR_IN)).contents
                ip = ".".join(str(b) for b in sin.sin_addr)
                break
            ua = ua_s.Next
        if up and ip:
            # 只用 IfIndex（结构体前 8 字段布局与 SDK 一致）。
            # 旧代码优先 Ipv4IfIndex，但简化结构体该字段错位，会读到链路速率。
            if_index = int(a.IfIndex or 0)
            if if_index <= 0 or if_index > 0xFFFF:
                adapter = a.Next
                continue
            nics.append({
                "name": a.FriendlyName or a.Description or "",
                "ip": ip,
                "if_index": if_index,
                "up": True,
            })
        adapter = a.Next
    return nics


# ---------------------------------------------------------------------------
# 系统代理设置 / 恢复（HKCU Internet Settings，无需管理员）
# ---------------------------------------------------------------------------

_INTERNET_SETTINGS_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
)

# 默认绕过白名单：内网/本机直连，不走聚合代理
_DEFAULT_OVERRIDE = (
    "<local>;localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;"
    "172.2*;172.30.*;172.31.*;192.168.*"
)

# 原值备份：内存 + 落盘双保险。落盘用于崩溃/强杀后重启仍可还原，
# 避免用户原有代理配置被永久破坏且不可逆。
_proxy_backup: dict | None = None
_proxy_backup_lock = threading.Lock()
_PROXY_BACKUP_FILE = "hypomux_proxy_backup.json"


def _proxy_backup_path() -> str:
    return app_data_path(_PROXY_BACKUP_FILE)


def has_proxy_backup() -> bool:
    """是否存在系统代理备份文件（即本工具设置过代理、尚未还原）。

    公共 API：供「一键恢复」（tweaks/restore_all）判断崩溃残留使用，
    勿跨模块引用 ``_proxy_backup_path`` 私有函数。
    """
    return os.path.isfile(_proxy_backup_path())


def _read_proxy_values(key) -> dict:
    """读取系统代理三项关键值（不存在的项为 None）。"""
    import winreg
    values = {"ProxyEnable": None, "ProxyServer": None, "ProxyOverride": None}
    for name in values:
        try:
            values[name] = winreg.QueryValueEx(key, name)[0]
        except OSError:
            values[name] = None
    return values


def _save_backup(backup: dict) -> None:
    try:
        path = _proxy_backup_path()
        from ...core.jsonstore import save_json

        save_json(path, backup, indent=None)
    except Exception as exc:  # noqa: BLE001 - 备份失败不应阻断主流程
        logger.warning("save proxy backup failed: %s", exc)


def _load_backup() -> dict | None:
    from ...core.jsonstore import load_json

    data = load_json(_proxy_backup_path(), default=None)
    if isinstance(data, dict):
        return data
    return None


def _clear_backup() -> None:
    try:
        path = _proxy_backup_path()
        if os.path.exists(path):
            os.remove(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("clear proxy backup failed: %s", exc)


def set_system_proxy(port: int = LISTEN_PORT) -> bool:
    """把 Windows 系统代理指向本地 HypoMux 监听端口。

    覆盖前保存原有 ProxyEnable/ProxyServer/ProxyOverride（内存 + 落盘），
    :func:`restore_system_proxy` 据此原样还原，不再破坏用户原有代理配置。
    重复调用（幂等启动）不会覆盖已保存的原值。
    """
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _INTERNET_SETTINGS_KEY,
            0, winreg.KEY_READ | winreg.KEY_SET_VALUE,
        )
        with _proxy_backup_lock:
            global _proxy_backup
            if _proxy_backup is None:
                # 崩溃/强杀后重启：磁盘上可能已有正确的原始备份。
                # 必须优先沿用落盘备份，绝不能把「当前系统代理」（可能就是
                # 上一次会话写入的 127.0.0.1）当成原值覆盖，否则用户原配置丢失。
                disk = _load_backup()
                if disk is not None:
                    _proxy_backup = disk
                else:
                    _proxy_backup = _read_proxy_values(key)
                    _save_backup(_proxy_backup)
            with key:
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ,
                                  f"127.0.0.1:{port}")
                winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ,
                                  _DEFAULT_OVERRIDE)
        _notify_proxy_change()
        return True
    except OSError as exc:
        logger.warning("set system proxy failed: %s", exc)
        return False


def restore_system_proxy() -> bool:
    """把系统代理恢复到本程序设置前的状态。

    * 有备份（本程序设置的代理）→ 按原值逐一还原 ProxyEnable/ProxyServer/
      ProxyOverride，还原后清除备份（含崩溃重启后的落盘兜底）；
    * 无备份（本程序从未设置过）→ 仅在代理处于启用状态时把 ProxyEnable 置 0，
      不删除任何值，避免误伤用户其它程序设置的代理。
    """
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _INTERNET_SETTINGS_KEY,
            0, winreg.KEY_READ | winreg.KEY_SET_VALUE,
        )
        with _proxy_backup_lock:
            global _proxy_backup
            backup = _proxy_backup
            if backup is None:
                backup = _load_backup()  # 崩溃重启后的兜底
            with key:
                if backup is None:
                    # 非本程序设置的代理：仅禁用，不删除用户的值
                    try:
                        enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
                    except OSError:
                        enabled = 0
                    if enabled:
                        winreg.SetValueEx(key, "ProxyEnable", 0,
                                          winreg.REG_DWORD, 0)
                else:
                    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD,
                                      1 if backup.get("ProxyEnable") else 0)
                    # 注意用 is not None 判定而非真值判断：原值可能是**空字符串**
                    # （真值判断会把 '' 误当"不存在"而删除注册表值，破坏原样还原）。
                    if backup.get("ProxyServer") is not None:
                        winreg.SetValueEx(key, "ProxyServer", 0,
                                          winreg.REG_SZ, backup["ProxyServer"])
                    else:
                        with contextlib.suppress(OSError):
                            winreg.DeleteValue(key, "ProxyServer")
                    if backup.get("ProxyOverride") is not None:
                        winreg.SetValueEx(key, "ProxyOverride", 0,
                                          winreg.REG_SZ, backup["ProxyOverride"])
                    else:
                        with contextlib.suppress(OSError):
                            winreg.DeleteValue(key, "ProxyOverride")
            _proxy_backup = None
            _clear_backup()
        _notify_proxy_change()
        return True
    except OSError as exc:
        logger.warning("restore system proxy failed: %s", exc)
        return False


def _notify_proxy_change() -> None:
    """Tell WinINET that proxy settings changed."""
    try:
        ctypes.windll.wininet.InternetSetOptionW(None, 39, None, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        ctypes.windll.wininet.InternetSetOptionW(None, 37, None, 0)  # INTERNET_OPTION_REFRESH
    except Exception as exc:  # noqa: BLE001 - 通知失败不影响代理功能本身
        logger.debug("notify wininet proxy change failed: %s", exc)


# ---------------------------------------------------------------------------
# 代理核心
# ---------------------------------------------------------------------------

class HypoMuxProxy:
    """Round-robin multi-NIC HTTP/HTTPS forward proxy."""

    def __init__(self, port: int = LISTEN_PORT):
        self.port = port
        self._running = False
        self._server: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._nics: list[dict] = []
        self._next = 0
        self._start_time: float = 0.0
        #: 活动客户端连接集合：stop 时遍历 shutdown，避免代理残留半开连接。
        self._active: set[socket.socket] = set()
        self._active_lock = threading.Lock()
        self.stats = {"connections": 0, "bytes_up": 0, "bytes_down": 0}
        self._stats_lock = threading.Lock()

    # -- 公共接口 ----------------------------------------------------------
    def list_nics(self) -> list[dict]:
        return list_nics()

    def start(self) -> dict:
        """Start the proxy and set the system proxy. Idempotent."""
        if self._running:
            return {"ok": True, "msg": "代理已在运行", "listening": f"{LISTEN_HOST}:{self.port}"}
        self._nics = list_nics()
        if not self._nics:
            return {"ok": False, "msg": "未检测到活动网卡，无法启动"}
        try:
            self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._server.bind((LISTEN_HOST, self.port))
            self._server.listen(128)
        except OSError as exc:
            return {"ok": False, "msg": f"监听失败：{exc}"}

        self._running = True
        self._start_time = time.time()
        with self._stats_lock:
            self.stats = {"connections": 0, "bytes_up": 0, "bytes_down": 0}
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        proxy_ok = set_system_proxy(self.port)
        logger.info("HypoMux started on %s:%d with %d nics (proxy=%s)",
                    LISTEN_HOST, self.port, len(self._nics), proxy_ok)
        if not proxy_ok:
            return {
                "ok": True,
                "msg": (
                    f"代理已监听 {LISTEN_HOST}:{self.port}（{len(self._nics)} 块网卡），"
                    "但写入系统代理失败——浏览器可能不会自动走代理。"
                ),
                "listening": f"{LISTEN_HOST}:{self.port}",
            }
        return {
            "ok": True,
            "msg": f"已启动（{len(self._nics)} 块网卡），系统代理已设置",
            "listening": f"{LISTEN_HOST}:{self.port}",
        }

    def stop(self) -> dict:
        """Stop the proxy and restore the system proxy."""
        if not self._running:
            return {"ok": True, "msg": "代理未运行"}
        self._running = False
        with contextlib.suppress(OSError):
            if self._server:
                self._server.close()
        self._server = None
        # 主动关停活动连接，避免客户端/上游 socket 半开残留占用端口与线程。
        with self._active_lock:
            conns = list(self._active)
            self._active.clear()
        for s in conns:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                s.close()
        # ⚠ 铁律：写失败必须报失败（此前丢弃返回值，无条件报成功）。
        # 此处尤其危险：代理仍指向**已停止的端口**会让整机断网，必须如实告知。
        proxy_ok = restore_system_proxy()
        logger.info("HypoMux stopped (%d active conns closed)；系统代理还原%s",
                    len(conns), "成功" if proxy_ok else "失败")
        if not proxy_ok:
            return {
                "ok": False,
                "msg": "HypoMux 已停止，但**系统代理还原失败**：代理可能仍指向已停止的端口，"
                       "会导致整机断网。请到「网络」页手动关闭系统代理，"
                       "或在 Windows 设置 → 网络和 Internet → 代理 中关闭使用代理服务器。",
            }
        return {"ok": True, "msg": "已停止并恢复系统代理"}

    def status(self) -> dict:
        up = self._running
        elapsed = 0.0
        if up and self._start_time:
            elapsed = time.time() - self._start_time
        with self._stats_lock:
            stats = dict(self.stats)
        return {
            "running": up,
            "listening": f"{LISTEN_HOST}:{self.port}" if up else None,
            "nics": self._nics,
            "elapsed": elapsed,
            "stats": stats,
        }

    # -- 内部 --------------------------------------------------------------
    def _select_nic(self) -> dict:
        with self._lock:
            nic = self._nics[self._next % len(self._nics)]
            self._next += 1
        return nic

    def _accept_loop(self) -> None:
        assert self._server is not None
        while self._running:
            try:
                conn, _ = self._server.accept()
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _handle_client(self, client: socket.socket) -> None:
        with self._active_lock:
            self._active.add(client)
        try:
            client.settimeout(30)
            header = self._recv_until_double_crlf(client)
            if not header:
                return
            lines = header.split(b"\r\n")
            if not lines:
                return
            parts = lines[0].split(b" ")
            if len(parts) < 3:
                return
            method = parts[0].decode("ascii", "ignore").upper()
            target = parts[1].decode("ascii", "ignore")

            host = None
            port = 80
            if method == "CONNECT":
                hp = target.split(":")
                host = hp[0]
                port = int(hp[1]) if len(hp) > 1 else 443
            else:
                try:
                    import urllib.parse as up
                    uri = up.urlparse(target if target.startswith("http") else "http://" + target)
                    host = uri.hostname
                    port = uri.port or 80
                except Exception:
                    for ln in lines[1:]:
                        ls = ln.decode("ascii", "ignore").lower()
                        if ls.startswith("host:"):
                            host = ls[5:].strip().split(":")[0]
                            break
            if not host:
                return

            nic = self._select_nic()
            upstream = self._connect_bound(host, port, nic)
            if upstream is None:
                return
            try:
                if method == "CONNECT":
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\nProxy-Agent: JinHypoMux\r\n\r\n")
                else:
                    # 去掉代理相关头，重写请求行
                    out_lines = [lines[0]]
                    for ln in lines[1:]:
                        ls = ln.decode("ascii", "ignore").lower()
                        if ls.startswith("proxy-connection:") or ls.startswith("proxy-authorization:"):
                            continue
                        out_lines.append(ln)
                    out_lines.append(b"")
                    upstream.sendall(b"\r\n".join(out_lines))
                    # 发送请求体：按 Content-Length 读满，避免分段到达时截断
                    rest = self._drain_remaining(client, header)
                    need = self._content_length(header)
                    if need > len(rest):
                        # 继续读到读满 body（或对端关闭）
                        while len(rest) < need:
                            chunk = client.recv(min(65536, need - len(rest)))
                            if not chunk:
                                break
                            rest += chunk
                    if rest:
                        upstream.sendall(rest[:need] if need else rest)
                self._relay(client, upstream, nic)
            finally:
                with contextlib.suppress(OSError):
                    upstream.close()
        except Exception as exc:  # noqa: BLE001 - never crash the accept loop
            logger.debug("hypomux client error: %s", exc)
        finally:
            with self._active_lock:
                self._active.discard(client)
            with contextlib.suppress(OSError):
                client.close()

    @staticmethod
    def _recv_until_double_crlf(client: socket.socket, max_bytes: int = 65536) -> bytes:
        buf = b""
        while len(buf) < max_bytes:
            try:
                chunk = client.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            if b"\r\n\r\n" in buf:
                break
        return buf

    @staticmethod
    def _drain_remaining(client: socket.socket, header: bytes) -> bytes:
        idx = header.find(b"\r\n\r\n")
        if idx < 0:
            return b""
        return header[idx + 4:]

    def _connect_bound(self, host: str, port: int, nic: dict) -> socket.socket | None:
        try:
            # 解析目标地址（inet_aton 仅作 IPv4 格式校验，成功则直接用原始文本）
            try:
                socket.inet_aton(host)
                target_ip = host
            except OSError:
                infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
                if not infos:
                    return None
                target_ip = infos[0][4][0]
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(30)
            # 关键：绑定到所选网卡的本地 IP，强制从该网卡出站
            s.bind((nic["ip"], 0))
            if_index = int(nic["if_index"])
            if if_index:
                # Windows IP_UNICAST_IF 期望 **网络字节序**（大端）的 4 字节 IfIndex。
                # 旧实现用 "<I"（小端）会被内核按大端解读，setsockopt 几乎必失败。
                s.setsockopt(socket.IPPROTO_IP, _IP_UNICAST_IF,
                             struct.pack(">I", if_index))
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.connect((target_ip, port))
            return s
        except OSError as exc:
            logger.debug("hypomux upstream connect failed (%s:%s via %s): %s",
                         host, port, nic.get("ip"), exc)
            return None

    @staticmethod
    def _content_length(header: bytes) -> int:
        """解析请求头 Content-Length；无/非法返回 0。"""
        with contextlib.suppress(ValueError):
            for line in header.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    return max(0, int(line.split(b":", 1)[1].strip() or 0))
        return 0

    def _relay(self, client: socket.socket, upstream: socket.socket, nic: dict) -> None:
        # 连接/握手阶段用的 30s 超时必须清掉：relay 阶段要阻塞 IO，
        # 否则 keep-alive / WebSocket 空闲 >30s 会被误杀。
        for s in (client, upstream):
            with contextlib.suppress(OSError):
                s.settimeout(None)

        def pipe(src: socket.socket, dst: socket.socket, direction: str) -> None:
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
                    with self._stats_lock:
                        if direction == "up":
                            self.stats["bytes_up"] += len(data)
                        else:
                            self.stats["bytes_down"] += len(data)
            except OSError as exc:
                logger.debug("hypomux relay %s ended: %s", direction, exc)
            finally:
                with contextlib.suppress(OSError):
                    dst.shutdown(socket.SHUT_WR)

        t_up = threading.Thread(target=pipe, args=(client, upstream, "up"), daemon=True)
        t_down = threading.Thread(target=pipe, args=(upstream, client, "down"), daemon=True)
        with self._stats_lock:
            self.stats["connections"] += 1
        t_up.start()
        t_down.start()
        t_up.join()
        t_down.join()


# 模块级便捷函数（供 UI / 其它模块直接调用）
_default: HypoMuxProxy | None = None
_default_lock = threading.Lock()


def get_proxy() -> HypoMuxProxy:
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = HypoMuxProxy()
    return _default
