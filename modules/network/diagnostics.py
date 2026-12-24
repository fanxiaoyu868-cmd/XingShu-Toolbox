"""网络路径测试模块（只读，无需管理员）。

提供与 ALit-NetworkOptimizer 的 ``NetworkDiagnostics`` 等价的能力：
* 延迟 / 抖动 / 丢包率（ICMP ping 统计）
* 最优 MTU 探测（复用 ``optimizer.detect_mtu``）
* 带宽测速（下载固定大小数据并计时）

所有函数均为只读探测，不会修改系统任何设置；失败时返回结构化结果而非抛异常。
"""
from __future__ import annotations

import contextlib
import re
import time
import urllib.request

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS
from .optimizer import detect_mtu

logger = get_logger()

_PING_COUNT = 20
_DEFAULT_SPEED_URL = "https://speed.cloudflare.com/__down?bytes=25000000"

PING_PRESETS: tuple[tuple[str, str], ...] = (
    ("国内·百度 CDN", "www.baidu.com"),
    ("国内·阿里公共 DNS", "223.5.5.5"),
    ("国内·腾讯 DNSPod", "119.29.29.29"),
    ("海外·Cloudflare", "1.1.1.1"),
)

SPEED_URL_PRESETS: tuple[tuple[str, str], ...] = (
    ("跳过测速（仅测延迟/抖动/丢包/MTU）", ""),
    ("Cloudflare (25MB·海外节点)", _DEFAULT_SPEED_URL),
    ("微软 WinGet 官方 CDN 源", "https://cdn.winget.microsoft.com/cache/source.msix"),
)

# 中英文 ping 输出里的往返时间（时间=32ms / time=32ms）
_RTT_RE = re.compile(r"(?:时间|time)\s*=\s*(\d+(?:\.\d+)?)\s*ms", re.IGNORECASE)
# 中英文丢包率百分比（10% 丢失 / 10% loss）
_LOSS_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
# 丢包数 / 已发送数（退化场景：输出无百分比时按比例计算）
_LOSS_CNT_RE = re.compile(r"(?:丢失|lost)\s*=\s*(\d+)", re.IGNORECASE)
_SENT_CNT_RE = re.compile(r"(?:已发送|sent)\s*=\s*(\d+)", re.IGNORECASE)


def _parse_ping(out: str) -> dict:
    rtts: list[float] = []
    loss = 100
    for line in out.splitlines():
        for m in _RTT_RE.finditer(line):
            with contextlib.suppress(ValueError):
                rtts.append(float(m.group(1)))
    # 丢包率：优先解析百分比（中英文皆形如 "10%"），
    # 避免旧的 split("丢失")[0] 把 "已发送=20，已接收=18，丢失=2" 拼成 2018。
    m = _LOSS_PCT_RE.search(out)
    if m:
        with contextlib.suppress(ValueError):
            loss = float(m.group(1))
    else:
        m_loss = _LOSS_CNT_RE.search(out)
        m_sent = _SENT_CNT_RE.search(out)
        if m_loss and m_sent:
            with contextlib.suppress(ValueError, ZeroDivisionError):
                sent = int(m_sent.group(1))
                lost = int(m_loss.group(1))
                if sent > 0:
                    loss = round(lost / sent * 100, 1)
    if not rtts:
        return {"ok": False, "rtt_min": None, "rtt_avg": None,
                "rtt_max": None, "jitter": None, "loss": loss}
    rtts_sorted = sorted(rtts)
    avg = sum(rtts) / len(rtts)
    jitter = (
        sum(abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))) / (len(rtts) - 1)
        if len(rtts) > 1 else 0.0
    )
    return {
        "ok": True,
        "rtt_min": round(rtts_sorted[0], 1),
        "rtt_avg": round(avg, 1),
        "rtt_max": round(rtts_sorted[-1], 1),
        "jitter": round(jitter, 2),
        "loss": loss,
        "samples": len(rtts),
    }


def ping_stats(host: str = "www.baidu.com", count: int = _PING_COUNT) -> dict:
    """Return latency / jitter / packet-loss statistics for ``host``."""
    import subprocess

    try:
        r = subprocess.run(
            ["ping", "-n", str(count), "-w", "1000", host],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=max(15, int(count) * 2),
        )
    except subprocess.TimeoutExpired:
        from ...core.result import Result

        logger.warning("ping_stats timed out for %s", host)
        return Result(
            ok=False, msg=f"ping {host} 超时",
            extra={"rtt_min": None, "rtt_avg": None, "rtt_max": None,
                   "jitter": None, "loss": 100, "host": host},
        ).as_dict()
    out = r.stdout + r.stderr
    if r.returncode != 0 and not out.strip():
        return {"ok": False, "msg": f"无法 ping 通 {host}", "rtt_min": None,
                "rtt_avg": None, "rtt_max": None, "jitter": None, "loss": 100,
                "host": host}
    stats = _parse_ping(out)
    stats["host"] = host
    if stats.get("ok"):
        stats["msg"] = (
            f"平均 {stats['rtt_avg']} ms，抖动 {stats['jitter']} ms，丢包 {stats['loss']}%"
        )
    else:
        stats["msg"] = f"未收到来自 {host} 的回复（可能禁用了 ICMP）"
    return stats


def speed_test(url: str = _DEFAULT_SPEED_URL, timeout: int = 30) -> dict:
    """Download a fixed-size payload and report throughput in Mbps."""
    try:
        start = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": "XingShu-Toolbox/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
        elapsed = time.time() - start
        if elapsed <= 0:
            return {"ok": False, "msg": "测速耗时异常"}
        mbps = (total * 8) / elapsed / 1_000_000
        return {
            "ok": True,
            "bytes": total,
            "seconds": round(elapsed, 2),
            "mbps": round(mbps, 2),
            "msg": f"下载 {total / 1_000_000:.1f} MB 用时 {elapsed:.2f}s，约 {mbps:.2f} Mbps",
        }
    except Exception as exc:  # noqa: BLE001 - surfaced to caller
        logger.debug("speed_test failed: %s", exc)
        return {"ok": False, "msg": f"测速失败：{exc}"}


def run_diagnostics(host: str = "www.baidu.com", speed: bool = True,
                    speed_url: str = "") -> dict:
    """Run a full read-only diagnostic sweep.

    Returns a dict with ``ping`` / ``mtu`` / ``speed`` sub-results.
    """
    result: dict = {"host": host}
    result["ping"] = ping_stats(host)
    result["mtu"] = detect_mtu(host)
    if speed:
        result["speed"] = speed_test(speed_url or _DEFAULT_SPEED_URL)
    return result
