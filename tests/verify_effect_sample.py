"""效果 A/B 采样器（**零系统写入**）：应用优化前后各采一次，输出可对照的 JSON。

背景（2026-10-03）：``docs/ACCEPTANCE_v1.2.50.md`` 的 §6「effect-verify A/B」
被标 SKIP，理由是「需真实前后采样，且采样期机器要独占」。前半句（采样）其实
可以自动化——本脚本就是把「采样」这件事做掉：只读取一组关键指标，两次输出做
差即得**效果对照**，与清理页 v1.2.72 的 before/after 对照同一套思路。

剩下那半句（机器独占、长采样期）**确实解决不了**：本脚本给的是**瞬时快照**，
适合回答「这些设置生效了吗、数值变没变」，**不**适合回答「游戏帧率提升了多少」
——后者需要长时间独占采样，应在用户自己的游戏场景里量。

用法::

    "$PY" tests/verify_effect_sample.py                     # 采一次，直接打印
    "$PY" tests/verify_effect_sample.py --out before.json   # 应用优化前
    # （在工具里应用优化 / 还原）
    "$PY" tests/verify_effect_sample.py --out after.json    # 应用后
    "$PY" tests/verify_effect_sample.py --diff before.json after.json

⚠ 本脚本**只读**：不写注册表、不动服务、不改网络配置，任何时候都能安全跑。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from datetime import datetime

BASE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import registry  # noqa: E402
from chudong_toolbox.modules.dashboard import system as _sys  # noqa: E402

#: 网络接口的 TCP 参数路径（读回用，与 optimizer 写入的是同一批键）
_TCPIP_PARAMS = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
_IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"


def _reg(path: str, name: str):
    try:
        return registry.read_value(registry.HKEY_LOCAL_MACHINE, path, name, None)
    except Exception:  # noqa: BLE001 - 采样器不允许因单项失败而整体失败
        return None


def sample() -> dict:
    """采一份瞬时快照（只读）。任何单项取不到就记 None，不抛。"""
    snap: dict = {
        "sampled_at": datetime.now().isoformat(timespec="seconds"),
        "host": os.environ.get("COMPUTERNAME", "?"),
    }

    # --- 存储：可用空间 / 占用率 ---
    try:
        snap["disk"] = _sys.get_disk_usage()
    except Exception:  # noqa: BLE001
        snap["disk"] = None

    # --- 内存 ---
    try:
        mem = _sys.get_memory_gb()
        snap["memory_gb"] = mem
    except Exception:  # noqa: BLE001
        snap["memory_gb"] = None

    # --- 电源：当前活动计划（只读 GUID；注意 powercfg 只有 get_active_guid，
    #     带「进游戏前记录」语义的 get_active_scheme 在 lock.py，不适合采样器）---
    try:
        from chudong_toolbox.modules.power import powercfg

        snap["power_scheme"] = powercfg.get_active_guid()
    except Exception:  # noqa: BLE001
        snap["power_scheme"] = None

    # --- 网络：全局 TCP 参数（优化器真正改的那批键）---
    tcp_keys = ("TcpDelAckTicks", "TCPAckFrequency", "TcpNoDelay", "TcpWindowSize",
                "DefaultSendWindow", "DefaultReceiveWindow", "TcpTimedWaitDelay")
    snap["tcp_global"] = {k: _reg(_TCPIP_PARAMS, k) for k in tcp_keys}

    # --- 网络：活动接口的 MTU / 自动调优 ---
    ifaces = {}
    try:
        guids = list(registry.list_subkeys(registry.HKEY_LOCAL_MACHINE, _IFACES))
    except Exception:  # noqa: BLE001
        guids = []
    for g in guids:
        p = f"{_IFACES}\\{g}"
        row = {k: _reg(p, k) for k in ("MTU", "TcpAutotuningLevel", "TcpNoDelay", "Tcp1323Opts")}
        if any(v is not None for v in row.values()):
            ifaces[g[:8]] = row          # 只留前 8 位，够定位又便于阅读
    snap["tcp_interfaces"] = ifaces

    # --- GPU（可读时；非 NVIDIA 机器为 None）---
    try:
        from chudong_toolbox.modules.gpu import gpu_monitor

        q = gpu_monitor.query_gpu() or {}
        snap["gpu"] = {k: q.get(k) for k in ("available", "name", "temp_c", "util_pct", "mem_used_mb")}
    except Exception:  # noqa: BLE001
        snap["gpu"] = None

    return snap


def _flat(snap: dict, prefix: str = "") -> dict:
    """把嵌套快照摊平成 ``路径 -> 值``，便于逐键比较。"""
    out: dict = {}
    for k, v in (snap or {}).items():
        if k in ("sampled_at", "host"):
            continue
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(v, f"{key}."))
        else:
            out[key] = v
    return out


def diff(a: dict, b: dict) -> dict:
    """比较两份快照：返回变化项（只列真正不同的）。"""
    fa, fb = _flat(a), _flat(b)
    changed = {}
    for k in sorted(set(fa) | set(fb)):
        va, vb = fa.get(k), fb.get(k)
        if va != vb:
            changed[k] = {"before": va, "after": vb}
    return changed


def main() -> int:
    ap = argparse.ArgumentParser(description="效果 A/B 采样器（只读）")
    ap.add_argument("--out", help="把本次快照写入 JSON 文件")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"), help="比较两份快照并列出变化项")
    args = ap.parse_args()

    if args.diff:
        a = json.load(io.open(args.diff[0], encoding="utf-8"))
        b = json.load(io.open(args.diff[1], encoding="utf-8"))
        changed = diff(a, b)
        print("=== 效果对照（前 → 后）===")
        if not changed:
            print("  两次采样无差异（或采样项均不可读）")
        for k, v in changed.items():
            print(f"  {k}: {v['before']!r} → {v['after']!r}")
        print(f"\n共 {len(changed)} 项变化")
        return 0

    snap = sample()
    text = json.dumps(snap, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        io.open(args.out, "w", encoding="utf-8").write(text + "\n")
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
