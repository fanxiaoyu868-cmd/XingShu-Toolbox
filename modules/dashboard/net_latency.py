"""网络延迟检测（ICMP 直连，子进程兜底）。

默认探测 223.5.5.5（阿里公共 DNS，国内稳定），走 iphlpapi 的
``IcmpSendEcho``——比 spawn ``ping.exe`` 子进程轻一个量级；IcmpCreateFile
不可用等异常时回退 ``ping -n 1`` 解析。供首页「网络延迟」监控瓦片轮询。
"""
from __future__ import annotations

import ctypes
import socket
import struct

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

#: 默认探测目标（阿里公共 DNS，国内连通性好、极少丢包）。
DEFAULT_HOST = "223.5.5.5"

#: 延迟质量分级阈值（ms）：≤30 优 / ≤80 良 / 其余高。
QUALITY_GOOD_MAX = 30
QUALITY_OK_MAX = 80

#: 环形历史（最近 N 次成功延迟，ms）——供首页迷你曲线。
_HISTORY_MAX = 40
_history_ms: list[int] = []


def history_append(ms: int | None) -> None:
    if ms is None:
        return
    _history_ms.append(int(ms))
    if len(_history_ms) > _HISTORY_MAX:
        del _history_ms[: len(_history_ms) - _HISTORY_MAX]


#: 迷你曲线用的块字符（U+2581..U+2588）。**不是 ASCII**，也不是每个字体都有 ——
#: 本机首页字体渲染不出来，界面上就是一个方块（tofu）。所以用之前必须先问
#: 字体认不认识（见 `panel._sparkline_renderable`），画不出来就宁可不画。
SPARK_CHARS = "▁▂▃▄▅▆▇█"


def history_sparkline() -> str:
    """把历史画成块字符迷你曲线（无 UI 依赖，状态栏可用）。"""
    data = _history_ms
    if not data:
        return ""
    chars = SPARK_CHARS
    peak = max(data) or 1
    parts = []
    for v in data:
        idx = min(len(chars) - 1, int(v / peak * (len(chars) - 1)))
        parts.append(chars[idx])
    return "".join(parts)


def latency_quality(ms: int | None) -> str:
    """把延迟毫秒映射为质量标签：优 / 良 / 高；无延迟（超时）返回 无响应。"""
    if ms is None:
        return "无响应"
    if ms <= QUALITY_GOOD_MAX:
        return "优"
    if ms <= QUALITY_OK_MAX:
        return "良"
    return "高"


def ping_latency(host: str = DEFAULT_HOST, timeout_ms: int = 1000) -> dict:
    """对 ``host`` 做一次 ICMP ECHO，返回 ``{"ok", "latency_ms", "msg"}``。

    ``latency_ms`` 仅在 ``ok=True`` 时有意义；超时/不可达返回 ``ok=False``。
    """
    try:
        r = _ping_icmp(host, timeout_ms)
    except Exception as exc:  # noqa: BLE001
        logger.debug("icmp ping failed, falling back to ping.exe: %s", exc)
        r = _ping_subprocess(host, timeout_ms)
    return r


def ping_stats(host: str = DEFAULT_HOST, count: int = 3, timeout_ms: int = 800) -> dict:
    """连续采样 ``count`` 次只读 ICMP，返回均值、相邻抖动（jitter_ms）与丢包率（loss_pct）。"""
    from ...core.result import Result

    n = max(1, min(10, int(count)))
    samples: list[float] = []
    for _ in range(n):
        r = ping_latency(host=host, timeout_ms=timeout_ms)
        if r.get("ok") and r.get("latency_ms") is not None:
            try:
                samples.append(float(r["latency_ms"]))
            except (TypeError, ValueError) as exc:
                logger.debug("ignore invalid latency sample %r: %s", r.get("latency_ms"), exc)
    loss_pct = round(100.0 * (n - len(samples)) / n, 1)
    if not samples:
        return Result(ok=False, msg="全部请求超时", extra={
            "avg_ms": None, "jitter_ms": None, "loss_pct": loss_pct, "samples": [],
        }).as_dict()
    avg_ms = round(sum(samples) / len(samples), 1)
    if len(samples) >= 2:
        diffs = [abs(samples[i] - samples[i - 1]) for i in range(1, len(samples))]
        jitter_ms = round(sum(diffs) / len(diffs), 1)
    else:
        jitter_ms = 0.0
    return Result(ok=True, msg="采样完成", extra={
        "avg_ms": avg_ms, "jitter_ms": jitter_ms, "loss_pct": loss_pct, "samples": samples,
    }).as_dict()


def _ping_icmp(host: str, timeout_ms: int) -> dict:
    ip = socket.gethostbyname(host)
    iphlpapi = ctypes.windll.iphlpapi

    class _EchoReply(ctypes.Structure):
        _fields_ = [
            ("address", ctypes.c_uint32),
            ("status", ctypes.c_uint32),
            ("round_trip_time", ctypes.c_uint32),
            ("data_size", ctypes.c_uint16),
            ("reserved", ctypes.c_uint16),
            ("data", ctypes.c_void_p),
        ]

    # 注意：IcmpCreateFile 返回 HANDLE（64 位指针），必须显式 restype，
    # 否则 ctypes 默认按 c_int 截断为 32 位 —— 句柄高位丢失且无法与
    # INVALID_HANDLE_VALUE(-1→0xFFFFFFFFFFFFFFFF) 比较（分支成死代码）。
    iphlpapi.IcmpCreateFile.restype = ctypes.c_void_p
    handle = iphlpapi.IcmpCreateFile()
    if handle in (None, 0, 0xFFFFFFFFFFFFFFFF):
        raise OSError("IcmpCreateFile 失败")
    try:
        payload = b"jintoolbox"
        reply = ctypes.create_string_buffer(32 + len(payload) + 64)
        dest = struct.unpack("<I", socket.inet_aton(ip))[0]
        count = iphlpapi.IcmpSendEcho(
            ctypes.c_void_p(handle),
            ctypes.c_uint32(dest),
            payload,
            ctypes.c_uint16(len(payload)),
            None,
            reply,
            ctypes.c_uint32(len(reply)),
            ctypes.c_uint32(timeout_ms),
        )
        if count == 0:
            return {"ok": False, "latency_ms": None, "msg": "超时或不可达"}
        parsed = _EchoReply.from_buffer_copy(reply.raw[: ctypes.sizeof(_EchoReply)])
        if parsed.status != 0:
            return {"ok": False, "latency_ms": None, "msg": f"ICMP 状态 {parsed.status}"}
        return {"ok": True, "latency_ms": int(parsed.round_trip_time), "msg": ""}
    finally:
        iphlpapi.IcmpCloseHandle(ctypes.c_void_p(handle))


def _ping_subprocess(host: str, timeout_ms: int) -> dict:
    import re
    import subprocess

    try:
        r = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), host],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=max(2, timeout_ms / 1000 + 1), check=False,
        )
        m = re.search(r"[=：:]\s*(\d+)\s*ms", (r.stdout or ""), re.IGNORECASE)
        if m:
            return {"ok": True, "latency_ms": int(m.group(1)), "msg": ""}
        return {"ok": False, "latency_ms": None, "msg": "超时或不可达"}
    except Exception as exc:  # noqa: BLE001
        logger.debug("ping.exe fallback failed: %s", exc)
        return {"ok": False, "latency_ms": None, "msg": "探测失败"}
