"""游戏 QoS / DSCP 流量优先级模块。

原始「网络优化器 V3」使用 WinDivert 内核驱动逐包改写 IPv4 TOS / DSCP 字段
（DSCP 46 = Expedited Forwarding），让路由器在拥塞时优先转发游戏流量。
本模块改用 **Windows 原生 QoS 策略**（``New-NetQosPolicy``），无需安装任何
内核驱动即可达到同样的 DSCP 标记效果，更安全、可一键移除。

核心接口
--------
* :func:`apply_game_qos`  —— 按预设（minecraft / fps / custom）创建游戏 QoS 策略
* :func:`remove_game_qos` —— 按策略名移除
* :func:`list_qos_policies` —— 列出当前由本工具创建的策略

所有操作需要管理员权限；标记仅在支持 DSCP 的路由器/网络环境下生效。
"""
from __future__ import annotations

import re
import subprocess
import winreg

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.log import get_logger
from ...core.registry import HKEY_LOCAL_MACHINE, write_value
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS
from ...core.tweaks_kit import backup_value, restore_value

logger = get_logger()

DSCP_EF = 46  # Expedited Forwarding
_TCPIP_QOS_SUBKEY = r"SYSTEM\CurrentControlSet\Services\Tcpip\QoS"
_SAFE_EXE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}\.exe$", re.IGNORECASE)

# 本工具创建的 QoS 策略统一前缀，便于枚举与清理。
POLICY_PREFIX = "Jin_GameQoS_"

# 常见游戏进程名（用于按应用程序匹配，融合本地 QoS 方案与主流端游）。
_FPS_APPS = [
    "cs2.exe", "csgo.exe", "valorant.exe", "VALORANT-Win64-Shipping.exe", "apex.exe",
    "r5apex.exe", "fortnite.exe", "FortniteClient-Win64-Shipping.exe",
    "DeltaForceClient-Win64-Shipping.exe", "NarakaBladepoint.exe",
    "pubg.exe", "tslgame.exe", "overwatch.exe", "cod.exe",
    "Marvel-Win64-Shipping.exe", "RainbowSix.exe", "Deadlock.exe",
    "destiny2.exe", "battle.net.exe", "leagueclient.exe", "dota2.exe",
]
_MC_APPS = ["javaw.exe", "java.exe", "minecraft.exe"]

# 常见游戏端口（用于按端口匹配，TCP/UDP 各一份）。
_FPS_TCP_PORTS = [27015, 27036, 3074, 27005, 25200, 7000, 9000]
_FPS_UDP_PORTS = [27015, 27031, 27036, 3074, 5000, 7000, 9000, 9988]
_MC_TCP_PORTS = [25565]
_MC_UDP_PORTS = [19132, 19133]


def _ps(script: str, timeout: int = 30) -> tuple[int, str]:
    logger.debug("qos ps: %s", script[:200])
    try:
        # 超时保护：PowerShell 冷启动或策略存储繁忙时避免线程永久挂起。
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        logger.warning("qos ps timed out: %s", script[:120])
        return -1, f"PowerShell 执行超时（{timeout}s）"
    return r.returncode, (r.stdout + r.stderr).strip()


def _policy_params(app: str | None = None, protocol: str | None = None,
                   port: int | None = None) -> str:
    """构造一条 New-NetQosPolicy 的匹配条件参数串。

    端口维度：`IPDstPortMatchCondition` **只接受单个 UInt16**（经 Get-Command
    + 实测确认，不接受数组），因此一个端口一条策略。旧实现的
    ``-TCPPortMatchCondition`` / ``-UDPPortMatchCondition`` /
    ``-DestinationPortMatchCondition`` 均不存在，导致 PowerShell 报
    「找不到参数」、端口策略恒失败。
    """
    if app:
        return f'-AppPathNameMatchCondition "{app}"'
    return f"-IPProtocolMatchCondition {protocol} -IPDstPortMatchCondition {port}"


def apply_game_qos(profile: str = "fps") -> dict:
    """Create game QoS policies for the given profile.

    全部策略在**单次 PowerShell 调用**内逐条创建（每条 try/catch 隔离），
    避免 29 次进程冷启动（实测逐条调用约 58s，合并后数秒）。

    Parameters
    ----------
    profile : str
        ``"fps"``（默认，FPS 竞技游戏）、``"minecraft"``（MC Java/基岩）、
        或 ``"custom"``（两者合并）。

    Returns
    -------
    dict
        ``{"ok", "msg", "created": list[str], "failed": list[str]}``
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG, "created": [], "failed": []}

    apps: list[str] = []
    tcp: list[int] = []
    udp: list[int] = []
    if profile in ("minecraft", "custom"):
        apps += _MC_APPS
        tcp += _MC_TCP_PORTS
        udp += _MC_UDP_PORTS
    if profile in ("fps", "custom"):
        apps += _FPS_APPS
        tcp += _FPS_TCP_PORTS
        udp += _FPS_UDP_PORTS

    # 为避免策略条件冲突，按「应用名」与「端口」分别建策略；
    # IPDstPortMatchCondition 仅接受单端口，逐端口一条。
    entries: list[tuple[str, str]] = []
    for app in apps:
        entries.append((f"{POLICY_PREFIX}App_{app[:-4]}", _policy_params(app=app)))
    for protocol, port_list in (("TCP", tcp), ("UDP", udp)):
        for port in port_list:
            entries.append((f"{POLICY_PREFIX}Port_{protocol}_{port}",
                            _policy_params(protocol=protocol, port=port)))
    if not entries:
        return {"ok": True, "msg": "该预设没有可创建的策略", "created": [], "failed": []}

    # 单脚本逐条创建；每条输出 ###<策略名>=OK 或 ###<策略名>=ERR:<消息>，
    # 错误消息压平换行避免破坏行协议。策略名仅含 [A-Za-z0-9_.]，可安全内嵌。
    parts = [
        f"try{{New-NetQosPolicy -Name \"{name}\" -DSCPAction {DSCP_EF} {params} "
        f"-Confirm:$false -ErrorAction Stop|Out-Null;"
        f"Write-Output '###{name}=OK'}}"
        f"catch{{Write-Output ('###{name}=ERR:' + "
        f"($_.Exception.Message -replace '[\\r\\n]', ' '))}}"
        for name, params in entries
    ]
    code, out = _ps(";".join(parts), timeout=120)

    created: list[str] = []
    failed: list[tuple[str, str]] = []
    by_name = dict(entries)
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("###"):
            continue
        body = line[3:]
        pname, _, state = body.partition("=")
        if pname not in by_name:
            continue
        if state == "OK":
            created.append(pname)
        else:
            failed.append((pname, state[4:][:120] if state.startswith("ERR:") else state[:120]))
    # 未出现在输出中的条目按失败处理（脚本整体超时/崩溃）
    for name, _params in entries:
        if name not in created and not any(n == name for n, _ in failed):
            failed.append((name, f"未返回结果（rc={code}）"))

    ok = len(failed) == 0
    if created:
        # 设置「Do not use NLA = 1」（对标本地 DSCP 优化方案），允许家用网络下直接放行 DSCP 46 标记
        try:
            backup_value("net_qos_nla", "HKLM", HKEY_LOCAL_MACHINE, _TCPIP_QOS_SUBKEY, "Do not use NLA", winreg.REG_SZ)
            write_value(HKEY_LOCAL_MACHINE, _TCPIP_QOS_SUBKEY, "Do not use NLA", "1", winreg.REG_SZ)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tcpip QoS NLA 设置失败（不影响 NetQosPolicy）: %s", exc)
    msg = (
        f"已为「{profile}」创建 {len(created)} 条 DSCP {DSCP_EF} 游戏 QoS 策略"
        if ok else
        f"部分失败：成功 {len(created)} 条，失败 {len(failed)} 条"
    )
    return {"ok": ok, "msg": msg, "created": created,
            "failed": [f"{n}: {o}" for n, o in failed]}


def apply_custom_app_qos(exe_name: str) -> dict:
    """为玩家指定的单个游戏进程（如 ``Game.exe``）创建 DSCP 46 高优 QoS 策略。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    exe = (exe_name or "").strip()
    if exe and not exe.lower().endswith(".exe"):
        exe = f"{exe}.exe"
    if not _SAFE_EXE_RE.match(exe):
        return Result(
            ok=False,
            msg="进程名格式无效，请仅输入可执行文件名（例如 cs2.exe，不含路径或特殊符号）",
        ).as_dict()
    stem = re.sub(r"[^A-Za-z0-9_]", "_", exe[:-4])
    policy_name = f"{POLICY_PREFIX}App_{stem}"
    params = _policy_params(app=exe)
    script = (
        f"try{{Remove-NetQosPolicy -Name \"{policy_name}\" -Confirm:$false -ErrorAction SilentlyContinue | Out-Null;"
        f"New-NetQosPolicy -Name \"{policy_name}\" -DSCPAction {DSCP_EF} {params} -Confirm:$false -ErrorAction Stop | Out-Null;"
        f"Write-Output '###{policy_name}=OK'}}"
        f"catch{{Write-Output ('###{policy_name}=ERR:' + ($_.Exception.Message -replace '[\\r\\n]', ' '))}}"
    )
    code, out = _ps(script, timeout=30)
    ok = f"###{policy_name}=OK" in out
    if ok:
        try:
            backup_value("net_qos_nla", "HKLM", HKEY_LOCAL_MACHINE, _TCPIP_QOS_SUBKEY, "Do not use NLA", winreg.REG_SZ)
            write_value(HKEY_LOCAL_MACHINE, _TCPIP_QOS_SUBKEY, "Do not use NLA", "1", winreg.REG_SZ)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tcpip QoS NLA 设置失败（不影响 NetQosPolicy）: %s", exc)
        return Result(ok=True, msg=f"已为「{exe}」创建 DSCP {DSCP_EF} 游戏优先策略（{policy_name}）",
                      extra={"policy": policy_name}).as_dict()
    err = out.split("ERR:", 1)[-1].strip() if "ERR:" in out else (out or f"rc={code}")
    return Result(ok=False, msg=f"为「{exe}」创建 QoS 失败：{err[:140]}").as_dict()


def remove_game_qos(name: str | None = None) -> dict:
    """Remove one or all Jin game QoS policies.

    全量移除走**单条管道**（Get | Where | Remove），一次 PowerShell 完成，
    避免逐条调用（29 条 ≈ 58s）；移除结果以删除后的实际列表核对为准。

    Parameters
    ----------
    name : str | None
        指定策略名则只移除该条；``None`` 则移除全部（前缀匹配）。

    Returns
    -------
    dict ``{"ok", "msg", "removed": list[str], "failed": list[str]}``

    L-3（2026-09-17）：单条删除路径同样以「删除后实际剩余列表」核对返回码；
    目标策略不存在时如实 noop，不假装删除成功；复核查询失败时返回码反映失败
    且**不**引用尚未赋值的 ``removed``（旧实现在该路径会 NameError）。
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG, "removed": [], "failed": []}

    before_raw = list_qos_policies()
    if before_raw is None:
        return {"ok": False, "msg": "查询 QoS 策略失败，无法确认是否需要移除",
                "removed": [], "failed": []}
    before = [p.get("Name") for p in before_raw]
    if not before:
        return {"ok": True, "msg": "没有本工具创建的 QoS 策略，无需移除",
                "removed": [], "failed": []}

    if name:
        # 单条路径：目标不在既有列表 → 如实「不存在」，不得报已移除
        if name not in before:
            return {"ok": True, "msg": f"策略「{name}」不存在，无需移除",
                    "removed": [], "failed": []}
        targets = [name]
        # 单条用 Stop 以便日志可见；成败仍以删除后剩余列表为准
        script = f'Remove-NetQosPolicy -Name "{name}" -Confirm:$false -ErrorAction Stop'
        _ps(script)
    else:
        targets = before
        # 管道批量移除；不加 -ErrorAction Stop，单条失败不中断其余。
        script = (
            f'Get-NetQosPolicy -ErrorAction SilentlyContinue | '
            f'Where-Object {{ $_.Name -like "{POLICY_PREFIX}*" }} | '
            f'Remove-NetQosPolicy -Confirm:$false -ErrorAction SilentlyContinue'
        )
        _ps(script, timeout=120)

    # 以删除后的实际剩余核对（Remove 的返回码不反映单条失败）
    remaining_raw = list_qos_policies()
    if remaining_raw is None:
        return {
            "ok": False,
            "msg": "移除后无法复核 QoS 状态（查询失败）",
            "removed": [],
            "failed": list(targets),
        }
    remaining = {p.get("Name") for p in remaining_raw}
    removed = [n for n in targets if n not in remaining]
    left = [n for n in targets if n in remaining]
    if name is None and not left:
        try:
            restore_value("net_qos_nla", "HKLM")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tcpip QoS NLA 还原失败: %s", exc)
    ok = not left
    msg = f"已移除 {len(removed)} 条游戏 QoS 策略"
    if left:
        msg += f"，{len(left)} 条未能移除：{'、'.join(left[:5])}"
    return {"ok": ok, "msg": msg, "removed": removed, "failed": left}


def list_qos_policies() -> list[dict] | None:
    """List QoS policies created by this toolbox.

    :returns: 策略列表；查询失败/超时/解析失败返回 ``None``（与「确实为空」区分）。
    """
    script = (
        f'Get-NetQosPolicy -ErrorAction SilentlyContinue | '
        f'Where-Object {{ $_.Name -like "{POLICY_PREFIX}*" }} | '
        f'Select-Object Name, DSCPAction, AppPathNameMatchCondition, '
        f'IPProtocol, IPDstPort | '
        f'ConvertTo-Json -Compress'
    )
    code, out = _ps(script)
    if code != 0:
        return None
    if not out.strip():
        return []
    try:
        import json
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        return data if isinstance(data, list) else None
    except (ValueError, TypeError):
        return None
