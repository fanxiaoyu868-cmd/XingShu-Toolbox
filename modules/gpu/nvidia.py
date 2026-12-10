"""NVIDIA driver-level tweaks for the "NVIDIA 预设" tab.

共享后端：本模块被 ``modules/dlss/panel.py``（DRS 备份/恢复/硬锁、P-State 开关）
与 ``modules/tweaks/restore_all.py``（一键恢复）共同引用，故从 ``tweaks`` 迁到
``gpu`` 包 —— GPU 相关后端统一存放在此处，避免跨模块反向依赖。

Operations here are intentionally conservative: we can back up / restore the
NVIDIA DRS database, toggle the DRS folder read-only lock, and disable dynamic
P-State via ``nvidia-smi`` or a documented registry value. We do **not** ship
or parse the proprietary nvdrsdb.bin format.
"""
from __future__ import annotations

import os
import subprocess
import winreg
from pathlib import Path

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.framework.write_txn import WriteTxn
from ...core.log import get_logger
from ...core.registry import HKEY_LOCAL_MACHINE, probe_value, write_value
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS
from ...core.tweaks_kit import _load_backup, backup_value, restore_value

logger = get_logger()

_DRS_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "NVIDIA Corporation" / "Drs"
def has_nvidia_gpu() -> bool:
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS, check=False, timeout=10)
        return r.returncode == 0 and "GPU" in r.stdout
    except Exception:
        return False


def set_drs_readonly(readonly: bool) -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    if not _DRS_DIR.exists():
        return {"ok": False, "msg": "未找到 NVIDIA DRS 目录"}
    try:
        import ctypes
        FILE_ATTRIBUTE_READONLY = 0x0001
        FILE_ATTRIBUTE_NORMAL = 0x0080
        for f in _DRS_DIR.iterdir():
            if f.is_file():
                ctypes.windll.kernel32.SetFileAttributesW(str(f), FILE_ATTRIBUTE_READONLY if readonly else FILE_ATTRIBUTE_NORMAL)
        # Also set directory read-only bit.
        ctypes.windll.kernel32.SetFileAttributesW(str(_DRS_DIR), FILE_ATTRIBUTE_READONLY if readonly else FILE_ATTRIBUTE_NORMAL)
        return {"ok": True, "msg": "已启用驱动数据库硬锁" if readonly else "已解除驱动数据库硬锁"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def _get_max_graphics_clock() -> int | None:
    """Read the GPU's maximum supported graphics clock in MHz from nvidia-smi."""
    try:
        r = subprocess.run(["nvidia-smi", "-q", "-d", "CLOCK"], capture_output=True,
                           text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=30)
        in_max = False
        for line in r.stdout.splitlines():
            if "Max Clocks" in line:
                in_max = True
                continue
            if in_max:
                # Stop once we leave the Max Clocks block (next top-level key).
                if line and not line.startswith(" ") and "Max Clocks" not in line:
                    break
                if "Graphics" in line:
                    after = line.split(":", 1)[-1]
                    digits = "".join(ch for ch in after if ch.isdigit())
                    if digits:
                        return int(digits)
    except Exception:
        return None
    return None


def disable_pstate() -> dict:
    """Lock the GPU graphics clock to its maximum to disable dynamic P-State.

    This keeps the GPU from dropping down clock states, reducing frequency
    wobble that can cause frame-time jitter. It is fully reversible with
    :func:`enable_pstate` (``nvidia-smi -rgc``). Requires a restart to clear.
    """
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    try:
        pm = subprocess.run(["nvidia-smi", "-pm", "1"], capture_output=True, text=True,
                            encoding=CMD_ENCODING, errors=CMD_ERRORS, check=False, timeout=30)
        if pm.returncode != 0:
            err = (pm.stderr or pm.stdout or "").strip().splitlines()
            return {"ok": False, "msg": "启用持久模式失败：" + (err[-1] if err else "未知错误")}
        max_clk = _get_max_graphics_clock()
        if max_clk is None:
            return {"ok": False, "msg": "无法读取显卡最大频率，当前驱动不支持此功能"}
        lock = subprocess.run(["nvidia-smi", "-lgc", str(max_clk)], capture_output=True,
                              text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
                              check=False, timeout=30)
        if lock.returncode != 0:
            err = (lock.stderr or lock.stdout or "").strip().splitlines()
            return {"ok": False, "msg": "锁定频率失败：" + (err[-1] if err else "未知错误")}
        return {"ok": True, "msg": f"已锁定 GPU 频率至 {max_clk} MHz（禁用动态 P-State），重启后恢复"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def enable_pstate() -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    try:
        r = subprocess.run(["nvidia-smi", "-rgc"], capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS, check=False, timeout=30)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip().splitlines()
            return {"ok": False, "msg": "恢复频率失败：" + (err[-1] if err else "未知错误")}
        return {"ok": True, "msg": "已恢复动态 P-State"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def _query_current_clocks() -> tuple[int | None, int | None]:
    """Read ``(max_gr, applications_gr)`` via the numeric query fields.

    ``clocks.applications.gr`` reflects the currently applied graphics clock;
    when the user has locked clocks (``nvidia-smi -lgc``), it stays pinned at
    the locked value instead of dropping during idle. Returns ``(None, None)``
    on any failure (driver/query unsupported).
    """
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=clocks.max.gr,clocks.applications.gr",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding=CMD_ENCODING,
            errors=CMD_ERRORS, check=False, timeout=10,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None, None
        parts = r.stdout.strip().splitlines()[-1].split(",")
        if len(parts) != 2:
            return None, None
        return int(float(parts[0].strip())), int(float(parts[1].strip()))
    except (ValueError, TypeError, IndexError):
        return None, None
    except Exception:
        return None, None


def pstate_status() -> str:
    """检测显卡动态 P-State 是否被锁定（:func:`disable_pstate` 生效中）。

    锁定频率后 nvidia-smi 的 Max/Min Clocks 两段 Graphics 值会被压到同一
    锁定频率（相等）；未锁定则 Max > Min。
    旧实现用 ``Clocks Event Reasons`` 里的 "Idle" 行判断，因分支条件恒真
    永远返回「已启用」，属逻辑错误。

    已知驱动差异：部分笔记本驱动（如本机 RTX 4060 Laptop）的
    ``nvidia-smi -q -d CLOCK`` 只输出 Max Clocks 段、无 Min Clocks 段，
    导致旧实现 min_g=None 误报「未检测到 GPU」。修复：先经
    :func:`has_nvidia_gpu` 区分「无 GPU」与「无法判定」；Min Clocks 缺失时
    改用数值字段 ``clocks.max.gr / clocks.applications.gr``——锁定后当前
    应用频率恒等于锁定频率，据此判定。
    """
    try:
        if not has_nvidia_gpu():
            return "未检测到 NVIDIA GPU"
        r = subprocess.run(["nvidia-smi", "-q", "-d", "CLOCK"], capture_output=True,
                           text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
                           check=False, timeout=30)
        if r.returncode != 0:
            return "未检测到 NVIDIA GPU 或状态未知"
        section = ""
        max_g: int | None = None
        min_g: int | None = None
        for line in r.stdout.splitlines():
            if "Max Clocks" in line:
                section = "max"
                continue
            if "Min Clocks" in line:
                section = "min"
                continue
            if not section:
                continue
            if line.strip().startswith("Graphics"):
                digits = "".join(ch for ch in line.split(":", 1)[-1] if ch.isdigit())
                if digits:
                    if section == "max":
                        max_g = int(digits)
                    elif section == "min":
                        min_g = int(digits)
            elif line and not line.startswith(" "):
                section = ""  # 离开 Max/Min Clocks 段
        if max_g is not None and min_g is not None:
            return "已锁定（动态 P-State 已禁用）" if max_g == min_g else "未锁定（动态 P-State 正常）"
        # 驱动未报告 Min Clocks 段：改用数值字段兜底判定。
        max_q, cur_q = _query_current_clocks()
        if max_q is None or cur_q is None:
            return "状态未知（驱动未报告频率信息）"
        # 当前应用频率贴近最大频率 → 说明被锁在高频（disable_pstate 锁到最大值）。
        return "已锁定（动态 P-State 已禁用）" if cur_q >= max_q * 0.98 else "未锁定（动态 P-State 正常）"
    except Exception as exc:
        logger.debug("pstate_status 查询失败: %s", exc)
        return "未检测到 NVIDIA GPU"


_DISPLAY_CLASS_SUBKEY = (
    r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
)

_NV_TELEMETRY_ENTRIES: tuple[tuple[str, str, str, int], ...] = (
    ("optin", r"SOFTWARE\NVIDIA Corporation\NvControlPanel2\Client", "OptInOrOutPreference", 0),
    ("fts_44231", r"SOFTWARE\NVIDIA Corporation\Global\FTS", "EnableRID44231", 0),
    ("fts_64640", r"SOFTWARE\NVIDIA Corporation\Global\FTS", "EnableRID64640", 0),
    ("fts_66610", r"SOFTWARE\NVIDIA Corporation\Global\FTS", "EnableRID66610", 0),
    ("nvlddmkm_telem", r"SYSTEM\CurrentControlSet\Services\nvlddmkm\Global\Startup", "SendTelemetryData", 0),
)


def _find_nvidia_class_subkeys() -> list[str]:
    """枚举显示适配器类键下属于 NVIDIA 的子键名（如 ``0000``）。"""
    found: list[str] = []
    try:
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, _DISPLAY_CLASS_SUBKEY) as root:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not (len(sub) == 4 and sub.isdigit()):
                    continue
                full_sub = rf"{_DISPLAY_CLASS_SUBKEY}\{sub}"
                for field in ("ProviderName", "DriverDesc"):
                    st, val = probe_value(HKEY_LOCAL_MACHINE, full_sub, field)
                    if st == "ok" and isinstance(val, str) and "nvidia" in val.lower():
                        found.append(sub)
                        break
    except OSError as exc:
        logger.debug("枚举 NVIDIA 显示类键失败: %s", exc)
    return found


def get_registry_p0_status() -> str:
    """读取注册表 ``DisableDynamicPstate`` 状态文本（XLST P0 持久锁定）。"""
    subs = _find_nvidia_class_subkeys()
    if not subs:
        return "未检测到 NVIDIA 注册表项"
    locked = 0
    for sub in subs:
        st, val = probe_value(
            HKEY_LOCAL_MACHINE, rf"{_DISPLAY_CLASS_SUBKEY}\{sub}", "DisableDynamicPstate"
        )
        if st == "ok" and val == 1:
            locked += 1
    if locked == len(subs):
        return f"已锁定（注册表 {locked}/{len(subs)}）"
    if locked > 0:
        return f"部分锁定（{locked}/{len(subs)}）"
    return "未锁定（动态 P-State 默认）"


def _run_reg_apply_txn(action: str, backup_key: str, ops: list[tuple[str, str, str, int, object, object]],
                       success_msg: str) -> dict:
    """共享 WriteTxn 注册表写入循环（先备份、写后读回校验、失败自动回滚）。"""
    txn = WriteTxn("gpu", action)
    for alias, subkey, val_name, want, bk_fn, rs_fn in ops:
        guard = (backup_key, alias)
        try:
            bk_fn()
            txn.backup(guard, backup_key)
        except Exception as exc:
            logger.warning("%s 备份失败 (%s): %s", backup_key, alias, exc)
            txn.reject(alias, f"备份失败：{exc}")
            continue
        txn.write(
            alias,
            lambda sk=subkey, n=val_name, w=want: write_value(
                HKEY_LOCAL_MACHINE, sk, n, w, winreg.REG_DWORD
            ),
            target=guard,
            restore=rs_fn,
            read_back=lambda sk=subkey, n=val_name: probe_value(HKEY_LOCAL_MACHINE, sk, n)[1],
            expect=want,
        )
    res = txn.commit(success_msg=success_msg)
    return Result(ok=res.ok, msg=res.msg).as_dict()


def _run_reg_restore_txn(action: str, backup_key: str, ops: list[tuple[str, object]],
                         success_msg: str) -> dict:
    """共享 WriteTxn 注册表还原循环。"""
    txn = WriteTxn("gpu", action)
    for alias, rs_fn in ops:
        guard = (backup_key, alias)
        txn.backup(guard, backup_key)
        txn.write(alias, rs_fn, target=guard)
    res = txn.commit(success_msg=success_msg)
    return Result(ok=res.ok, msg=res.msg).as_dict()


def set_registry_p0_lock() -> dict:
    """持久化禁用 NVIDIA 动态 P-State（写入 ``DisableDynamicPstate=1``，重启仍生效）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    subs = _find_nvidia_class_subkeys()
    if not subs:
        return Result(ok=False, msg="未检测到 NVIDIA 显示适配器注册表项").as_dict()

    ops = []
    for sub in subs:
        subkey = rf"{_DISPLAY_CLASS_SUBKEY}\{sub}"
        alias = f"adapter_{sub}"
        ops.append((
            alias, subkey, "DisableDynamicPstate", 1,
            lambda a=alias, sk=subkey: backup_value(
                "gpu_reg_p0", a, HKEY_LOCAL_MACHINE, sk, "DisableDynamicPstate", winreg.REG_DWORD
            ),
            lambda a=alias: restore_value("gpu_reg_p0", a),
        ))
    return _run_reg_apply_txn(
        "apply:gpu_reg_p0", "gpu_reg_p0", ops,
        f"已持久锁定注册表 P0（{len(subs)} 个 NVIDIA 适配器，重启显卡驱动/系统后生效）",
    )


def restore_registry_p0_lock() -> dict:
    """按备份还原 ``DisableDynamicPstate`` 注册表值。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    aliases = sorted(
        {f"adapter_{s}" for s in _find_nvidia_class_subkeys()}
        | set(_load_backup().get("gpu_reg_p0", {}).keys())
    )
    if not aliases:
        return Result(ok=True, msg="未找到注册表 P0 备份记录，无需还原").as_dict()
    ops = [(a, lambda al=a: restore_value("gpu_reg_p0", al)) for a in aliases]
    return _run_reg_restore_txn(
        "restore:gpu_reg_p0", "gpu_reg_p0", ops,
        "已还原注册表动态 P-State 设置（重启驱动/系统后生效）",
    )


def nv_telemetry_status() -> str:
    """检测 NVIDIA 遥测注册表关闭状态（XLST 遥测精简）。"""
    disabled = 0
    total = len(_NV_TELEMETRY_ENTRIES)
    for _alias, subkey, name, want in _NV_TELEMETRY_ENTRIES:
        st, val = probe_value(HKEY_LOCAL_MACHINE, subkey, name)
        if st == "ok" and val == want:
            disabled += 1
    if disabled == total:
        return f"已关闭（{disabled}/{total}）"
    if disabled > 0:
        return f"部分关闭（{disabled}/{total}）"
    return "未关闭（默认）"


def apply_nv_telemetry_off() -> dict:
    """关闭 NVIDIA 驱动与控制面板遥测上报（写入注册表，带事务备份）。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    ops = [
        (
            alias, subkey, name, want,
            lambda a=alias, sk=subkey, n=name: backup_value(
                "gpu_nv_telem", a, HKEY_LOCAL_MACHINE, sk, n, winreg.REG_DWORD
            ),
            lambda a=alias: restore_value("gpu_nv_telem", a),
        )
        for alias, subkey, name, want in _NV_TELEMETRY_ENTRIES
    ]
    return _run_reg_apply_txn(
        "apply:gpu_nv_telem", "gpu_nv_telem", ops,
        "已关闭 NVIDIA 驱动与控制面板遥测",
    )


def restore_nv_telemetry() -> dict:
    """按备份还原 NVIDIA 遥测注册表设置。"""
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()
    ops = [(e[0], lambda a=e[0]: restore_value("gpu_nv_telem", a)) for e in _NV_TELEMETRY_ENTRIES]
    return _run_reg_restore_txn(
        "restore:gpu_nv_telem", "gpu_nv_telem", ops,
        "已还原 NVIDIA 遥测设置",
    )


# --- F6 声明化（模板声明，注册到操作注册表，真实写入仍由上方函数执行） ---
from ...core.framework.descriptor import RISK_HIGH, RISK_SAFE  # noqa: E402
from ...core.framework.operation import (  # noqa: E402
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_gpu_p0_apply_decl() -> OperationDescriptor:
    sample_sk = rf"{_DISPLAY_CLASS_SUBKEY}\0000"
    return OperationDescriptor(
        id="gpu.p0_registry.apply.decl",
        module="modules.gpu.nvidia",
        title="持久锁定 NVIDIA 注册表 P0（模板声明）",
        risk=RISK_HIGH,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="gpu",
        steps=(OpStep(
            name="DisableDynamicPstate",
            do_write=lambda: write_value(
                HKEY_LOCAL_MACHINE, sample_sk, "DisableDynamicPstate", 1, winreg.REG_DWORD
            ),
            restore=lambda: restore_value("gpu_reg_p0", "adapter_0000"),
            target="adapter_0000",
            read_back=lambda: probe_value(HKEY_LOCAL_MACHINE, sample_sk, "DisableDynamicPstate")[1],
            expect=1,
            read_before=lambda: probe_value(HKEY_LOCAL_MACHINE, sample_sk, "DisableDynamicPstate")[1],
            before=lambda: backup_value(
                "gpu_reg_p0", "adapter_0000", HKEY_LOCAL_MACHINE, sample_sk,
                "DisableDynamicPstate", winreg.REG_DWORD,
            ),
        ),),
    )


def _build_gpu_p0_restore_decl() -> OperationDescriptor:
    return OperationDescriptor(
        id="gpu.p0_registry.restore.decl",
        module="modules.gpu.nvidia",
        title="还原 NVIDIA 注册表动态 P-State（模板声明）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="gpu",
        steps=(OpStep(
            name="adapter_0000",
            do_write=lambda: restore_value("gpu_reg_p0", "adapter_0000"),
            target="adapter_0000",
        ),),
    )


register_operation(_build_gpu_p0_apply_decl())
register_operation(_build_gpu_p0_restore_decl())
