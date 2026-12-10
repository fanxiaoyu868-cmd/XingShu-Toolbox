"""端口监听查看器（只读）。

参考 tubatools 的「端口查看」思路：可视化展示本机当前的 TCP 监听端口
与 UDP 绑定端口，便于排查端口占用、确认游戏/加速代理是否正常监听。

纯只读、无需管理员，使用系统自带的 ``netstat`` 与 ``tasklist`` 命令，
不引入第三方依赖，避免与系统网络栈产生任何交互风险。
"""
from __future__ import annotations

import csv
import subprocess

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding=CMD_ENCODING,
        errors=CMD_ERRORS,
        timeout=30,
        check=False,
    )


def _resolve_names(pids: set[int]) -> dict[int, str]:
    """Map PIDs to process names via ``tasklist`` (CSV, no header)."""
    if not pids:
        return {}
    try:
        r = _run(["tasklist", "/fo", "CSV", "/nh"])
        if r.returncode != 0:
            return {}
        mapping: dict[int, str] = {}
        for row in csv.reader(r.stdout.splitlines()):
            if len(row) >= 2:
                try:
                    mapping[int(row[1])] = row[0]
                except ValueError:
                    continue
        return mapping
    except Exception as exc:  # noqa: BLE001
        logger.debug("resolve names failed: %s", exc)
        return {}


def list_listeners() -> dict:
    """Return local TCP listening sockets and UDP bound sockets.

    Returns ``{"ok", "tcp", "udp", "msg"}`` where each entry is a dict with
    ``local`` (addr:port), ``pid`` and ``name``. Read-only; never modifies
    the system.
    """
    try:
        r = _run(["netstat", "-ano"])
        if r.returncode != 0:
            return {"ok": False, "msg": "netstat 执行失败", "tcp": [], "udp": []}

        tcp: list[dict] = []
        udp: list[dict] = []
        for line in r.stdout.splitlines():
            line = line.strip()
            parts = line.split()
            if line.startswith("TCP") and len(parts) >= 5:
                # TCP  local  foreign  state  pid
                if parts[3] == "LISTENING":
                    tcp.append({"local": parts[1], "pid": parts[4], "name": ""})
            elif line.startswith("UDP") and len(parts) >= 4:
                # UDP  local  foreign  pid   (foreign is *:* typically)
                udp.append({"local": parts[1], "pid": parts[3], "name": ""})

        pids = {int(t["pid"]) for t in tcp} | {int(u["pid"]) for u in udp}
        names = _resolve_names(pids)
        for entry in (*tcp, *udp):
            entry["name"] = names.get(int(entry["pid"]), "（未知）")

        return {
            "ok": True,
            "tcp": tcp,
            "udp": udp,
            "msg": f"TCP 监听 {len(tcp)} 个 · UDP 绑定 {len(udp)} 个",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("list_listeners failed")
        return {"ok": False, "msg": str(exc), "tcp": [], "udp": []}
