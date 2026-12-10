"""网卡（适配器）游戏优化模块。

对应 ALit-NetworkOptimizer 仓库的 ``AdapterOptimizer``：通过 Windows 原生的
PowerShell NetAdapter cmdlet 调整网卡高级属性，降低延迟、提升吞吐，无需任何
第三方驱动。所有写操作在管理员权限下进行，并提供一一对应的恢复逻辑。

优化项（Gaming 档）：
* 关闭网卡电源管理（``Disable-NetAdapterPowerManagement``）
* 接收 / 发送缓冲区 ``*ReceiveBuffers`` / ``*TransmitBuffers`` = 2048
* 启用接收端缩放 ``Enable-NetAdapterRss``
* 关闭大型发送卸载 ``*LSOv2IPv4`` / ``*LSOv2IPv6``
* 关闭中断调制 ``*InterruptModeration``
* 固定 MTU = 1500（``netsh interface ipv4 set subinterface``）

注意：并非所有网卡都暴露上述高级属性；对某一项不可用时仅记录并跳过，
不影响其余优化。
"""
from __future__ import annotations

from ...core import paths
import subprocess

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.jsonstore import load_json, save_json
from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS
from .optimizer import list_adapters

logger = get_logger()

_RX_BUFFERS = 2048
_TX_BUFFERS = 2048

# 布尔型高级属性使用 DisplayValue；数值型使用 RegistryValue。
_BOOL_ON = "Enabled"
_BOOL_OFF = "Disabled"

#: 应用前高级属性快照落盘路径（restore 优先按此还原原值）。
_SNAPSHOT_PATH = paths.app_data_path("adapter_opt_backup.json")
#: 需要快照/优化的高级属性关键字（enable/restore 均覆盖）。
_ADV_KEYWORDS = (
    "*ReceiveBuffers", "*TransmitBuffers",
    "*LSOv2IPv4", "*LSOv2IPv6", "*InterruptModeration",
)
#: 可选节能以太网 / 断线休眠属性（结合 XLST NIC调整.bat 全面覆盖，存在即关闭/快照还原，不存在安全跳过）。
_ENERGY_ADV: tuple[tuple[str, str], ...] = (
    ("*EEE", "eee"),
    ("EnableGreenEthernet", "green_eth"),
    ("*DeviceSleepOnDisconnect", "sleep_disc"),
    ("*SelectiveSuspend", "sel_susp"),
    ("PowerSavingMode", "pwr_mode"),
    ("EEELinkAdvertisement", "eee_adv"),
    ("EeePhyEnable", "eee_phy"),
    ("AutoPowerSaveModeEnabled", "auto_psm"),
    ("GigaLite", "giga_lite"),
    ("PowerDownPll", "pwr_pll"),
    ("ReduceSpeedOnPowerDown", "reduce_spd"),
    ("SavePowerNowEnabled", "save_pwr"),
    ("ULPMode", "ulp_mode"),
    ("EnableModernStandby", "mod_standby"),
    ("*WakeOnMagicPacket", "wol_magic"),
    ("*WakeOnPattern", "wol_pat"),
    ("WakeOnLink", "wol_link"),
)

#: 回退硬编码默认值（无快照时 restore 使用；与旧实现一致）。
_FALLBACK_ADV = {
    "*ReceiveBuffers": ("512", False),
    "*TransmitBuffers": ("512", False),
    "*LSOv2IPv4": (_BOOL_ON, True),
    "*LSOv2IPv6": (_BOOL_ON, True),
    "*InterruptModeration": (_BOOL_ON, True),
}


def _ps_str(s: str) -> str:
    """转义嵌入 PowerShell 双引号字符串的文本（防注入 / 防语法破坏）。

    适配器名来自系统枚举，理论不含引号，但作为纵深防御统一转义：
    反引号转义为双反引号，双引号翻倍（PS 字符串内转义规则）。
    """
    return (s or "").replace("`", "``").replace('"', '""')


def _ps(script: str) -> tuple[int, str]:
    logger.debug("adapter ps: %s", script[:200])
    try:
        # 超时保护：PowerShell 冷启动或 WMI 查询卡顿时避免线程永久挂起。
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        logger.warning("adapter ps timed out: %s", script[:120])
        return -1, "PowerShell 执行超时（60s）"
    return r.returncode, (r.stdout + r.stderr).strip()


def _step_cmd(step_id: str, cmd: str) -> str:
    """把单条 Set/Enable/Disable 包成 try/catch，输出 ``###<step_id>=OK/ERR:...`` 行协议。

    高级属性在部分网卡上不存在：用 Get 先探活，不存在则记 OK（跳过），
    与旧实现 SilentlyContinue 下「不可用不阻断」语义一致；存在但 Set 失败才 ERR。
    """
    return (
        f"try{{& {{ {cmd} }} | Out-Null;"
        f"Write-Output '###{step_id}=OK'}}"
        f"catch{{Write-Output ('###{step_id}=ERR:' + "
        f"($_.Exception.Message -replace '[\\r\\n]', ' '))}}"
    )


def _step_cmd_adv(step_id: str, name: str, keyword: str, set_args: str) -> str:
    """高级属性专用：属性不存在→OK 跳过；存在→执行 Set 并按 OK/ERR 上报。"""
    return (
        f"$__p = Get-NetAdapterAdvancedProperty -Name \"{name}\" "
        f"-RegistryKeyword \"{keyword}\" -ErrorAction SilentlyContinue; "
        f"if ($null -eq $__p) {{ Write-Output '###{step_id}=OK' }} "
        f"else {{ try {{ Set-NetAdapterAdvancedProperty -Name \"{name}\" "
        f"-RegistryKeyword \"{keyword}\" {set_args} -NoRestart -ErrorAction Stop | Out-Null; "
        f"Write-Output '###{step_id}=OK' }} "
        f"catch {{ Write-Output ('###{step_id}=ERR:' + "
        f"($_.Exception.Message -replace '[\\r\\n]', ' ')) }} }}"
    )


def _step_cmd_native(step_id: str, cmd: str) -> str:
    """原生命令（netsh 等）：捕获 $LASTEXITCODE 非零并输出 ERR 行。"""
    return (
        f"try{{$out = {cmd} 2>&1 | Out-String; "
        f"if ($LASTEXITCODE -ne 0) {{ throw ($out.Trim()) }}; "
        f"Write-Output '###{step_id}=OK'}}"
        f"catch{{Write-Output ('###{step_id}=ERR:' + "
        f"($_.Exception.Message -replace '[\\r\\n]', ' '))}}"
    )


def _parse_step_results(out: str, step_ids: list[str]) -> dict[str, tuple[bool, str]]:
    """解析 ###name=OK / ###name=ERR:msg 行协议；未出现的步骤按失败处理。"""
    results: dict[str, tuple[bool, str]] = {}
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("###"):
            continue
        body = line[3:]
        sid, _, state = body.partition("=")
        if sid not in step_ids:
            continue
        if state == "OK":
            results[sid] = (True, "")
        else:
            results[sid] = (False, state[4:][:120] if state.startswith("ERR:") else state[:120])
    for sid in step_ids:
        results.setdefault(sid, (False, "未返回结果"))
    return results


def _snapshot_adapters(names: list[str]) -> bool:
    """应用前用 Get-NetAdapterAdvancedProperty 快照原值到本地 JSON。

    失败仅记日志不阻断主流程（restore 仍有硬编码回退）。
    """
    try:
        data = load_json(_SNAPSHOT_PATH, default=None)
        if not isinstance(data, dict):
            data = {}
        for name in names:
            # 已有快照则跳过：重复应用优化时不能把「已优化值」当成原值覆盖首份快照
            if name in data:
                continue
            escaped = _ps_str(name)
            script = (
                f"Get-NetAdapterAdvancedProperty -Name \"{escaped}\" -ErrorAction SilentlyContinue | "
                f"Select-Object Name, RegistryKeyword, DisplayValue, RegistryValue | "
                f"ConvertTo-Json -Compress"
            )
            code, out = _ps(script)
            if code != 0 or not out.strip():
                logger.warning("adapter snapshot empty for %s (rc=%s)", name, code)
                continue
            import json
            try:
                parsed = json.loads(out)
            except (ValueError, TypeError):
                logger.warning("adapter snapshot parse failed for %s", name)
                continue
            if isinstance(parsed, dict):
                parsed = [parsed]
            props: dict[str, dict] = {}
            for p in parsed:
                if not isinstance(p, dict):
                    continue
                kw = p.get("RegistryKeyword")
                if not kw:
                    continue
                props[kw] = {
                    "DisplayValue": p.get("DisplayValue"),
                    "RegistryValue": p.get("RegistryValue"),
                }
            # 一并记录当前 MTU，restore 时按原值还原（勿硬编码 1500）
            mtu = _read_mtu(name)
            if mtu is not None:
                props["_mtu"] = {"value": mtu}
            data[name] = props
        save_json(_SNAPSHOT_PATH, data, indent=None)
        logger.info("adapter snapshot saved to %s", _SNAPSHOT_PATH)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("adapter snapshot failed: %s", exc)
        return False


def _read_mtu(name: str) -> int | None:
    try:
        escaped = _ps_str(name)
        script = (
            f'(Get-NetIPInterface -InterfaceAlias \"{escaped}\" -AddressFamily IPv4 '
            f'-ErrorAction SilentlyContinue | Select-Object -First 1).NlMtu'
        )
        code, out = _ps(script)
        if code != 0:
            return None
        text = (out or "").strip().splitlines()
        if not text:
            return None
        return int(float(text[-1].strip()))
    except (ValueError, TypeError, OSError):
        return None


def _build_apply_script(name: str) -> tuple[str, list[str]]:
    """构造单卡全量优化的合并 PowerShell 脚本（一次进程冷启动）。"""
    escaped = _ps_str(name)
    parts: list[str] = [
        _step_cmd("power_mgmt", f'Disable-NetAdapterPowerManagement -Name "{escaped}" -NoRestart -ErrorAction Stop'),
        _step_cmd_adv("recv_buf", escaped, "*ReceiveBuffers", f"-RegistryValue {_RX_BUFFERS}"),
        _step_cmd_adv("tx_buf", escaped, "*TransmitBuffers", f"-RegistryValue {_TX_BUFFERS}"),
        _step_cmd("rss", f'Enable-NetAdapterRss -Name "{escaped}" -NoRestart -ErrorAction Stop'),
        _step_cmd_adv("lso4", escaped, "*LSOv2IPv4", f'-DisplayValue "{_BOOL_OFF}"'),
        _step_cmd_adv("lso6", escaped, "*LSOv2IPv6", f'-DisplayValue "{_BOOL_OFF}"'),
        _step_cmd_adv("int_mod", escaped, "*InterruptModeration", f'-DisplayValue "{_BOOL_OFF}"'),
    ]
    step_ids = ["power_mgmt", "recv_buf", "tx_buf", "rss", "lso4", "lso6", "int_mod"]
    for kw, sid in _ENERGY_ADV:
        parts.append(_step_cmd_adv(sid, escaped, kw, f'-DisplayValue "{_BOOL_OFF}"'))
        step_ids.append(sid)
    mtu_cmd = f'netsh interface ipv4 set subinterface "{name.replace(chr(34), "")}" mtu=1500 store=persistent'
    parts.append(_step_cmd_native("mtu", mtu_cmd))
    step_ids.append("mtu")
    return ";".join(parts), step_ids


def _build_restore_script(name: str, snapshot: dict | None) -> tuple[str, list[str]]:
    """构造单卡恢复脚本：优先按快照原值还原，无快照时用硬编码回退。

    ``snapshot`` 结构为 ``{RegistryKeyword: {DisplayValue, RegistryValue}}``
    （由 :func:`_snapshot_adapters` 写入），直接透传而非包一层 ``props``。
    """
    escaped = _ps_str(name)
    parts: list[str] = [
        _step_cmd("power_mgmt", f'Enable-NetAdapterPowerManagement -Name "{escaped}" -NoRestart -ErrorAction Stop')
    ]
    step_ids = ["power_mgmt"]

    props = snapshot if isinstance(snapshot, dict) else {}
    for kw in _ADV_KEYWORDS:
        sid = {
            "*ReceiveBuffers": "recv_buf",
            "*TransmitBuffers": "tx_buf",
            "*LSOv2IPv4": "lso4",
            "*LSOv2IPv6": "lso6",
            "*InterruptModeration": "int_mod",
        }[kw]
        step_ids.append(sid)
        entry = props.get(kw) if isinstance(props, dict) else None
        if entry and entry.get("RegistryValue") is not None:
            rv = entry["RegistryValue"]
            if isinstance(rv, list):
                # 多字符串注册表值：Set 接受数组字面量
                set_args = f"-RegistryValue ({','.join(chr(39) + str(x) + chr(39) for x in rv)})"
            else:
                set_args = f"-RegistryValue {rv}"
        elif entry and entry.get("DisplayValue") is not None:
            set_args = f'-DisplayValue "{entry["DisplayValue"]}"'
        else:
            fb_val, fb_display = _FALLBACK_ADV[kw]
            set_args = f'-DisplayValue "{fb_val}"' if fb_display else f"-RegistryValue {fb_val}"
        parts.append(_step_cmd_adv(sid, escaped, kw, set_args))
    # 节能项仅在快照里真实存在该属性时按原值还原
    for kw, sid in _ENERGY_ADV:
        entry = props.get(kw) if isinstance(props, dict) else None
        if not entry:
            continue
        if entry.get("RegistryValue") is not None:
            rv = entry["RegistryValue"]
            set_args = f"-RegistryValue {rv}" if not isinstance(rv, list) else f"-RegistryValue ({','.join(chr(39) + str(x) + chr(39) for x in rv)})"
        elif entry.get("DisplayValue") is not None:
            set_args = f'-DisplayValue "{entry["DisplayValue"]}"'
        else:
            continue
        step_ids.append(sid)
        parts.append(_step_cmd_adv(sid, escaped, kw, set_args))
    # MTU：优先快照原值；快照存在但缺 _mtu 时**跳过** MTU（勿写死 1500）；
    # 仅完全无该卡快照时才回退 1500。
    mtu_val = None
    if isinstance(snapshot, dict):
        mtu_entry = snapshot.get("_mtu")
        if isinstance(mtu_entry, dict) and mtu_entry.get("value"):
            try:
                mtu_val = int(mtu_entry["value"])
            except (TypeError, ValueError):
                mtu_val = None
    if mtu_val is not None:
        mtu_cmd = (
            f'netsh interface ipv4 set subinterface "{name.replace(chr(34), "")}" '
            f"mtu={mtu_val} store=persistent"
        )
        parts.append(_step_cmd_native("mtu", mtu_cmd))
        step_ids.append("mtu")
    return ";".join(parts), step_ids


def _apply_batch(names: list[str], enable: bool) -> list[tuple[str, bool, str]]:
    """每卡一次 PowerShell 调用，脚本内合并全部 Set/Enable/Disable 步骤。"""
    results: list[tuple[str, bool, str]] = []
    if enable:
        _snapshot_adapters(names)
    snapshot_data = load_json(_SNAPSHOT_PATH, default=None) if not enable else None
    for name in names:
        if enable:
            script, step_ids = _build_apply_script(name)
        else:
            snap = None
            if isinstance(snapshot_data, dict) and name in snapshot_data:
                snap = snapshot_data[name]
            script, step_ids = _build_restore_script(name, snap)
        code, out = _ps(script)
        parsed = _parse_step_results(out, step_ids)
        all_ok = code == 0 and all(ok for ok, _ in parsed.values())
        summary = "; ".join(
            f"{sid}:{'OK' if ok else 'FAIL ' + msg[:60]}" for sid, (ok, msg) in parsed.items()
        )
        results.append((name, all_ok, summary))
    return results


def merge_profile_snapshot(profile_snap: dict) -> bool:
    """把每游戏深 profile 内的网卡快照并入全局快照文件（仅补缺，不覆盖）。

    供 gamesession 在 apply 前调用：profile 里存的是「捕获时原值」，
    全局 `_SNAPSHOT_PATH` 若无该卡则写入，restore_adapter_optimize 才能还原。
    """
    if not isinstance(profile_snap, dict) or not profile_snap:
        return False
    try:
        data = load_json(_SNAPSHOT_PATH, default=None)
        if not isinstance(data, dict):
            data = {}
        changed = False
        for name, props in profile_snap.items():
            if name in data or not props:
                continue
            data[name] = props
            changed = True
        if changed:
            save_json(_SNAPSHOT_PATH, data, indent=None)
            logger.info("merged profile adapter snapshot for %s", list(profile_snap))
        return changed
    except Exception as exc:  # noqa: BLE001
        logger.warning("merge_profile_snapshot failed: %s", exc)
        return False


def apply_adapter_optimize(adapter: str | None = None) -> dict:
    """Optimize one adapter (``name``) or every active adapter (``None``)."""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG, "applied": [], "failed": []}
    targets = [adapter] if adapter else list_adapters()
    if not targets:
        return {"ok": False, "msg": "未找到可用网络适配器", "applied": [], "failed": []}
    applied, failed = [], []
    for name, all_ok, summary in _apply_batch(targets, True):
        if all_ok:
            applied.append(name)
        else:
            failed.append((name, summary))
    ok = len(applied) > 0 and not failed
    msg = f"已优化 {len(applied)} 块网卡" + (f"，{len(failed)} 块部分失败" if failed else "")
    return {"ok": ok, "msg": msg, "applied": applied, "failed": failed}


def restore_adapter_optimize(adapter: str | None = None) -> dict:
    """Restore one adapter (``name``) or every adapter that has a snapshot (``None``).

    恢复目标优先取**快照键**（曾优化过的网卡），而不是当前 ``list_adapters()``
    ——否则已断开的网卡不会还原，从未优化的在线网卡反而会被 fallback 改写。
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG, "restored": [], "failed": []}
    if adapter:
        targets = [adapter]
    else:
        data = load_json(_SNAPSHOT_PATH, default=None)
        targets = list(data.keys()) if isinstance(data, dict) else []
        if not targets:
            return {
                "ok": True,
                "msg": "无网卡优化快照，无需恢复",
                "restored": [],
                "failed": [],
            }
    restored, failed = [], []
    for name, all_ok, summary in _apply_batch(targets, False):
        if all_ok:
            restored.append(name)
        else:
            failed.append((name, summary))
    ok = not failed
    msg = f"已恢复 {len(restored)} 块网卡" + (f"，{len(failed)} 块部分失败" if failed else "")
    return {"ok": ok, "msg": msg, "restored": restored, "failed": failed}
