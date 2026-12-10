"""XLST 网络优化器 V3 只读扩展能力（clean-room Python 移植）。

提供两项无需管理员与外部二进制的只读探测：
1. **DNS UDP/53 基准测速**：并行向内置公共 DNS 发送标准轻量域名查询，实测往返延迟并排序；
2. **24 款主流游戏加速器兼容探测**：从运行中进程与注册表卸载项识别已安装/运行中的加速器，
   提示玩家避免与本工具 HypoMux / QoS DSCP 发生策略叠加或路由冲突。
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import socket
import struct
import time
import winreg

from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

#: 24 款主流游戏加速器特征：(显示名, 进程名关键字列表, 安装名关键字列表)
ACCELERATOR_SIGNATURES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("网易 UU 加速器", ("uu.exe", "uu_launcher.exe", "uubooster"), ("网易uu", "uu加速器")),
    ("迅游加速器", ("xunyou", "xyapp"), ("迅游",)),
    ("雷神加速器", ("leigod", "lsbox"), ("雷神加速器", "leigod")),
    ("奇游加速器", ("qiyou", "qeeyou"), ("奇游", "qeeyou")),
    ("27 代理 / 加速器", ("27proxy", "27booster"), ("27代理", "27加速器")),
    ("玲珑加速器", ("lonlife",), ("玲珑", "lonlife")),
    ("海豚加速器", ("htjsq", "dolphin"), ("海豚",)),
    ("腾讯网游加速器", ("tencentbooster", "qmgamebooster"), ("腾讯网游加速器",)),
    ("炽焰加速器", ("chiyan",), ("炽焰",)),
    ("斧牛加速器", ("fnbooster", "funiu"), ("斧牛",)),
    ("泡咖加速器", ("paoka",), ("泡咖",)),
    ("奇妙加速器", ("qimiao",), ("奇妙加速器",)),
    ("野豹加速器", ("yebao",), ("野豹",)),
    ("NN 加速器", ("nnbooster", "nn.exe"), ("nn加速器",)),
    ("风喵加速器", ("fengmiao",), ("风喵",)),
    ("鲜牛加速器", ("xianniu",), ("鲜牛",)),
    ("熊猫加速器", ("xiongmao", "pandabooster"), ("熊猫加速器",)),
    ("立马加速器", ("lima",), ("立马",)),
    ("快乐游加速器", ("kuaileyou",), ("快乐游",)),
    ("赛博加速器", ("cyber", "saibo"), ("赛博加速器",)),
    ("安游加速器", ("anyou",), ("安游",)),
    ("百分加速器", ("baifen",), ("百分",)),
    ("游侠加速器", ("ali213", "youxia"), ("游侠加速器",)),
    ("GA Booster", ("gabooster",), ("ga booster",)),
)


def _build_dns_query(domain: str = "www.baidu.com", tx_id: int = 0x4A49) -> bytes:
    """构造最小标准 DNS A 记录 UDP 查询报文。"""
    header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(p)]) + p.encode("ascii")
        for p in domain.split(".") if p
    ) + b"\x00"
    question = labels + struct.pack("!HH", 1, 1)  # QTYPE=A, QCLASS=IN
    return header + question


def probe_dns_udp(ip: str, timeout: float = 1.2) -> float | None:
    """向指定 DNS IP 的 UDP 53 端口发送只读查询，成功返回毫秒 RTT，超时/异常返回 None。"""
    pkt = _build_dns_query()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        t0 = time.perf_counter()
        sock.sendto(pkt, (ip, 53))
        data, _ = sock.recvfrom(512)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if len(data) >= 12 and data[:2] == pkt[:2]:
            return round(elapsed_ms, 1)
        return None
    except OSError as exc:
        logger.debug("dns udp probe failed (%s): %s", ip, exc)
        return None
    finally:
        with contextlib.suppress(OSError):
            sock.close()


def benchmark_dns_presets(presets: dict[str, list[str]], *, probe_fn=None, samples: int = 1) -> list[dict]:
    """并发测速 ``presets`` 中全部静态公共 DNS，返回按延迟升序排列的榜单。"""
    fn = probe_fn or probe_dns_udp
    targets = [(name, ips[0]) for name, ips in presets.items() if ips]
    results: list[dict] = []
    n_samples = max(1, int(samples))

    def _measure(item: tuple[str, str]) -> dict:
        name, primary = item
        vals = [v for v in (fn(primary) for _ in range(n_samples)) if v is not None]
        if not vals:
            rtt = None
        else:
            vals.sort()
            rtt = round(vals[len(vals) // 2], 1)
        return {"name": name, "ip": primary, "rtt_ms": rtt}

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(targets)))) as pool:
        for res in pool.map(_measure, targets):
            results.append(res)

    results.sort(key=lambda r: (r["rtt_ms"] is None, r["rtt_ms"] if r["rtt_ms"] is not None else 99999.0))
    return results


def _list_running_process_names() -> list[str]:
    """用 Toolhelp 快照只读枚举运行中进程可执行文件名（零外部进程）。"""
    try:
        from ..sched import engine as sched_engine

        return [str(p.get("name", "")).lower() for p in sched_engine.list_processes()]
    except Exception as exc:
        logger.debug("process snapshot fallback failed: %s", exc)
        return []


def _list_installed_display_names() -> list[str]:
    """只读枚举注册表 Uninstall 项中的已安装软件显示名。"""
    names: list[str] = []
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as hk:
                i = 0
                while True:
                    try:
                        child = winreg.EnumKey(hk, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(hk, child) as ch:
                            val, _ = winreg.QueryValueEx(ch, "DisplayName")
                            if isinstance(val, str) and val.strip():
                                names.append(val.strip().lower())
                    except OSError:
                        continue
        except OSError:
            continue
    return names


def detect_game_accelerators(
    running_procs: list[str] | None = None,
    installed_names: list[str] | None = None,
) -> dict:
    """只读识别本机正在运行或已安装的 24 款主流游戏加速器，防止路由/代理冲突。"""
    procs = [p.lower() for p in (running_procs if running_procs is not None else _list_running_process_names())]
    installed = [n.lower() for n in (installed_names if installed_names is not None else _list_installed_display_names())]

    running_hits: list[str] = []
    installed_hits: list[str] = []
    for label, p_kws, i_kws in ACCELERATOR_SIGNATURES:
        if any(kw in p for kw in p_kws for p in procs):
            running_hits.append(label)
        elif any(kw in n for kw in i_kws for n in installed):
            installed_hits.append(label)

    if running_hits:
        msg = (
            f"检测到正在运行：{'、'.join(running_hits)}。"
            "建议保持关闭本工具 HypoMux 代理以免与加速器隧道重叠；原生 QoS DSCP 可正常共存。"
        )
    elif installed_hits:
        msg = f"检测到已安装（未运行）：{'、'.join(installed_hits)}。"
    else:
        msg = "未检测到正在运行或常见已安装游戏加速器。"

    return Result(
        ok=True,
        msg=msg,
        extra={"running": running_hits, "installed": installed_hits},
    ).as_dict()
