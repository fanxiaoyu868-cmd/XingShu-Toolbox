"""Service group management for the "服务优化" tab.

Uses ``sc config`` to change only the *start type* of services (manual /
disabled). Current running services are left alone; changes take effect after a
reboot. Original start types are backed up to a JSON file so they can be
restored per-group.
"""
from __future__ import annotations

from ...core import paths
import subprocess

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

_BACKUP_PATH = paths.app_data_path("services_backup.json")

# Service groups derived from widely used gaming optimization references.
# Risk levels and notes are shown in the UI.
SERVICE_GROUPS = {
    "普通电脑通常用不到的服务": {
        "risk": "中风险",
        "desc": "展台、零售演示、智能卡和旧式企业组件所需，普通家用或游戏电脑通常不会使用。",
        "services": [
            "RetailDemo", "TabletInputService", "WarpJITSvc", "PhoneSvc",
            "WalletService", "MapsBroker", "DiagTrack", "dmwappushservice",
        ],
    },
    "打印、扫描和传真": {
        "risk": "中风险",
        "desc": "连接打印机、扫描仪、传真机或从部分相机导入照片时使用。",
        "services": ["Spooler", "Fax"],
    },
    "蓝牙设备": {
        "risk": "中风险",
        "desc": "连接蓝牙耳机、手柄、键盘、鼠标和手机时使用。",
        "services": ["BluetoothUserService", "BluetoothAudioGateway", "bthserv"],
    },
    "VPN、拨号和自动代理": {
        "risk": "高风险",
        "desc": "连接大型学校 VPN、宽带拨号以及自动获取代理设置时使用。",
        "services": ["RasMan", "RasAuto", "WinHttpAutoProxySvc"],
    },
    "局域网共享、投屏和热点": {
        "risk": "高风险",
        "desc": "访问共享文件、NAS、网络打印机、电视投屏或开启移动热点时使用。",
        "services": ["fdResPub", "SSDPSRV", "upnphost", "icssvc", "SharedAccess"],
    },
    # v1.2.36：游戏机推荐精简档——与 Dism++ 通用档差异点：偏「腾资源给游戏」
    "游戏机推荐精简": {
        "risk": "中风险",
        "desc": "为游戏机准备的推荐精简：关遥测/索引/打印/传真/零售演示等，保留蓝牙与共享（耳机/手柄/投屏常用）。改后可一键还原。",
        "services": [
            "DiagTrack", "dmwappushservice", "WSearch", "SysMain",
            "Spooler", "Fax", "RetailDemo", "WarpJITSvc", "MapsBroker",
            "WalletService", "PhoneSvc", "TabletInputService",
        ],
    },
}


def _run_sc(args: list[str]) -> tuple[int, str, str]:
    """执行 ``sc`` 命令。

    必须带超时：本函数是服务域全部读写（含 ``get_group_states`` 一次刷新
    约 20 次 ``sc qc``）的公共路径，SCM 偶发无响应时若无超时会让调用线程
    永久挂起。超时按失败处理（code=1），由调用方按既有失败分支降级。
    """
    try:
        r = subprocess.run(["sc", *args], capture_output=True, text=True,
                           encoding=CMD_ENCODING, errors=CMD_ERRORS, check=False,
                           timeout=30)
    except subprocess.TimeoutExpired:
        logger.warning("sc command timed out: %s", " ".join(args))
        return 1, "", "命令执行超时（30s）"
    return r.returncode, r.stdout, r.stderr


def _get_start_type(name: str) -> str | None:
    """读取服务启动类型，返回小写模式（auto/demand/disabled/boot/system）。

    用注册表 ``Start`` 值而非 ``sc qc`` 输出解析——``sc qc`` 输出随系统
    语言本地化（中文系统上无 ``START_TYPE`` 英文标签，原实现在目标用户群
    上恒解析失败，导致服务组状态全判缺失、分组禁用静默零处理）。
    注册表读取无本地化问题、免子进程，也更快速。
    """
    from ...core.registry import HKEY_LOCAL_MACHINE, read_value

    val = read_value(
        HKEY_LOCAL_MACHINE,
        f"SYSTEM\\CurrentControlSet\\Services\\{name}",
        "Start",
        None,
    )
    if val is None:
        return None
    try:
        return _NUM_TO_MODE.get(int(val))
    except (TypeError, ValueError):
        return None


def _set_start_type(name: str, mode: str) -> bool:
    code, _, _ = _run_sc(["config", name, "start=", mode])
    return code == 0


_MODE_MAP = {
    "disabled": "disabled",
    "manual": "demand",
    "auto": "auto",
    "AUTO_START": "auto",
    "DEMAND_START": "demand",
    "DISABLED": "disabled",
    "BOOT_START": "boot",
    "SYSTEM_START": "system",
}

#: 注册表 ``Start`` 值 → 规范化小写模式（与 _MODE_MAP 键一致）。
_NUM_TO_MODE = {
    0: "boot",
    1: "system",
    2: "auto",
    3: "demand",
    4: "disabled",
}


def _load_backup() -> dict:
    return load_backup(_BACKUP_PATH, default={})


def _save_backup(data: dict) -> None:
    save_backup(_BACKUP_PATH, data, hard_fail=False)


def get_group_states() -> dict[str, dict]:
    """Return per-group summary: exists count, disabled count, etc."""
    result: dict[str, dict] = {}
    for group_name, cfg in SERVICE_GROUPS.items():
        total = 0
        disabled = 0
        manual = 0
        auto = 0
        missing = 0
        for svc in cfg["services"]:
            st = _get_start_type(svc)
            if st is None:
                missing += 1
                continue
            total += 1
            if st == "disabled":
                disabled += 1
            elif st in ("demand", "manual"):
                manual += 1
            else:
                auto += 1
        if disabled == total and total > 0:
            state = "已禁用"
        elif disabled > 0 or manual > 0:
            state = "部分禁用"
        elif total == 0:
            state = "无可用服务"
        else:
            state = "已启用"
        result[group_name] = {
            "state": state,
            "total": total,
            "disabled": disabled,
            "manual": manual,
            "auto": auto,
            "missing": missing,
        }
    return result


def apply_group(group_name: str) -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    cfg = SERVICE_GROUPS.get(group_name)
    if not cfg:
        return {"ok": False, "msg": "未知服务组"}
    backup = _load_backup()
    group_backup = backup.setdefault(group_name, {})
    # 先收集全部原值，落盘成功后再 sc config——避免「服务已禁但备份未写」
    pending: list[tuple[str, str]] = []
    for svc in cfg["services"]:
        original = _get_start_type(svc)
        if original is None:
            continue
        if svc not in group_backup:
            group_backup[svc] = original
        mode = _MODE_MAP.get(original, original)
        if mode == "disabled":
            target = "disabled"
        elif mode in ("auto", "boot", "system"):
            target = "disabled"
        else:
            target = "demand"
        pending.append((svc, target))
    from ...core.backup_store import save_backup

    try:
        save_backup(_BACKUP_PATH, backup, hard_fail=True)
    except OSError as exc:
        logger.warning("save services backup failed before apply: %s", exc)
        return {"ok": False, "msg": f"备份写入失败，已中止应用服务组：{exc}"}
    ok_count = 0
    fail_count = 0
    for svc, target in pending:
        if _set_start_type(svc, target):
            ok_count += 1
        else:
            fail_count += 1
    return {"ok": fail_count == 0, "msg": f"已处理 {ok_count} 个服务" + (f"，{fail_count} 个失败" if fail_count else "")}


def restore_group(group_name: str) -> dict:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    backup = _load_backup().get(group_name, {})
    if not backup:
        # 未应用过 = 无需恢复，而非失败：新机器上一键恢复不应被误计为失败。
        return {"ok": True, "msg": "该服务组尚未应用过，无需恢复"}
    ok_count = 0
    skip_count = 0
    fail_count = 0
    for svc, original in backup.items():
        mode = _MODE_MAP.get(original, original)
        current = _get_start_type(svc)
        if current is None:
            # 服务已不存在：无需恢复，不报失败。
            skip_count += 1
            continue
        if current == mode:
            # 当前已是原状态：可能是上次应用也未能改动的受保护服务，
            # 无需重复操作，避免把「本就未变更」误计为失败。
            skip_count += 1
            continue
        if _set_start_type(svc, mode):
            ok_count += 1
        else:
            fail_count += 1
    msg = f"已恢复 {ok_count} 个服务"
    if skip_count:
        msg += f"，{skip_count} 个无需恢复"
    if fail_count:
        msg += f"，{fail_count} 个失败"
    return {"ok": fail_count == 0, "msg": msg}


# --------------------------------------------------------------------------- #
# 单项服务接口（供「服务优化」页的常见服务开关与完整列表复用）
#
# 统一走本后端有两个目的：
#   1) 只有一处拼装 ``sc`` 命令，避免令牌格式不一致（``sc`` 只接受英文令牌，
#      传中文会直接报「无效 start= 域」）；
#   2) 单项与分组共用同一个持久化备份文件，避免"内存字典重启即丢失"导致
#      单项服务无法还原。
# --------------------------------------------------------------------------- #

#: 数值启动类型 → 中文显示名（仅用于拼返回给 UI 的消息）
_NUM_TO_LABEL = {0: "引导", 1: "系统", 2: "自动", 3: "手动", 4: "禁用"}

#: 单项服务（非分组）备份桶名；与分组备份同处一个 JSON 文件，便于统一查看。
_INDIVIDUAL_BUCKET = "__individual__"


def set_start_type(name: str, start: int) -> str:
    """按**数值**启动类型设置服务，返回可直接展示给用户的中文消息。

    :param name: 服务名
    :param start: 注册表 ``Start`` 数值（0 引导 / 1 系统 / 2 自动 / 3 手动 / 4 禁用）
    :returns: 中文结果消息（成功或失败原因）
    """
    mode = _NUM_TO_MODE.get(start)
    if mode is None:
        return f"失败：不支持的启动类型 {start}"
    # 改系统前先记原值（硬失败）：单项服务必须可逆
    try:
        save_individual_original(name)
    except OSError as exc:
        return f"失败：无法写入 {name} 原值备份（{exc}），已中止"
    if not _set_start_type(name, mode):
        return f"失败：sc 命令执行失败（{name}），请确认以管理员身份运行"
    return f"已将 {name} 设为「{_NUM_TO_LABEL.get(start, start)}」"


def save_individual_original(name: str) -> None:
    """记录单个服务的原始启动类型（持久化）。仅首次记录，避免被禁用后的值覆盖。"""
    original = _get_start_type(name)
    if original is None:
        return
    backup = _load_backup()
    bucket = backup.setdefault(_INDIVIDUAL_BUCKET, {})
    if name not in bucket:
        bucket[name] = original
        from ...core.backup_store import save_backup

        if not save_backup(_BACKUP_PATH, backup, hard_fail=True):
            raise OSError(f"无法写入单项服务备份: {_BACKUP_PATH}")


def restore_individual(name: str) -> str:
    """把单个服务恢复到记录在案的原始启动类型，返回中文结果消息。"""
    original = _load_backup().get(_INDIVIDUAL_BUCKET, {}).get(name)
    if original is None:
        # 无备份时不得假报「已恢复」为自动——方向可能错误（ISS-009）
        return f"失败：未找到 {name} 的原始启动类型备份，中止恢复以免改错方向"
    mode = _MODE_MAP.get(original, original)
    if not _set_start_type(name, mode):
        return f"失败：sc 命令执行失败（{name}），请确认以管理员身份运行"
    return f"已恢复 {name} 的原始启动类型"


def restore_all_individuals() -> dict:
    """恢复所有单项（``__individual__``）服务备份。一键恢复时调用。"""
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    bucket = _load_backup().get(_INDIVIDUAL_BUCKET, {})
    if not bucket:
        return {"ok": True, "msg": "无单项服务备份，无需恢复"}
    ok_count = skip_count = fail_count = 0
    for name, original in bucket.items():
        mode = _MODE_MAP.get(original, original)
        current = _get_start_type(name)
        if current is None or current == mode:
            skip_count += 1
            continue
        if _set_start_type(name, mode):
            ok_count += 1
        else:
            fail_count += 1
    msg = f"已恢复 {ok_count} 个单项服务"
    if skip_count:
        msg += f"，{skip_count} 个无需恢复"
    if fail_count:
        msg += f"，{fail_count} 个失败"
    return {"ok": fail_count == 0, "msg": msg}


# --- F6 操作契约接入（GPT 阶段 B：服务族并行入口，2026-10-08） ----------------
# 把"应用服务组"表达为可声明操作走 F6 固定管线。与 :func:`apply_group` 的
# 语义对照（迁移前必须说清）：
# * 相同：原值先落盘（services_backup.json，同键首写为准）、逐服务 sc config、
#   备份落盘失败中止全部；
# * 增量：管线补上 apply_group 没有的**读回校验**（sc config 后读回启动类型
#   是否为目标）与**失败回滚**（把已改服务写回原模式——旧实现部分失败时保留
#   已改状态，只靠备份可 restore）；外加 dry-run 预览与统一审计。
# **并行入口**：旧 :func:`apply_group` 原样保留，面板切换待四项验收在真实
# 流量里验证通过之后再做。
from ...core.framework.descriptor import RISK_HIGH
from ...core.result import Result
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    execute as _execute_operation,
)


def _record_service_backup(group_name: str, svc: str, original: str) -> None:
    """单服务磁盘备份（同键首写为准）；落盘失败抛 OSError ⇒ 管线拒绝该步。"""
    backup = _load_backup()
    group_backup = backup.setdefault(group_name, {})
    if svc in group_backup:
        return
    group_backup[svc] = original
    if not save_backup(_BACKUP_PATH, backup, hard_fail=True):
        raise OSError(f"写入备份失败（{_BACKUP_PATH}）")


def _target_mode(original: str) -> str:
    """原模式 → 目标模式（与 apply_group 的推导完全一致）。"""
    mode = _MODE_MAP.get(original, original)
    if mode in ("auto", "boot", "system", "disabled"):
        return "disabled"
    return "demand"


def build_group_operation(group_name: str) -> OperationDescriptor | None:
    """构建"应用服务组"操作描述符；组内没有可操作服务时返回 None。

    步骤在**构建期**由组成员与各自原值决定（每服务一步）——动态步骤用
    构建期工厂表达，与电源族同构。
    """
    cfg = SERVICE_GROUPS.get(group_name)
    if cfg is None:
        raise ValueError(f"未知服务组：{group_name!r}")
    steps = []
    for svc in cfg["services"]:
        original = _get_start_type(svc)
        if original is None:
            continue        # 服务不存在：没有可操作的对象，如实跳过
        target = _target_mode(original)
        expect = _MODE_MAP.get(target, target)   # sc 写入后的读回归一化值
        steps.append(OpStep(
            name=svc,
            before=lambda s=svc, o=original, g=group_name: _record_service_backup(g, s, o),
            read_before=lambda o=original: o,
            do_write=lambda s=svc, t=target: _set_start_type(s, t),
            restore=lambda s=svc, o=original: _set_start_type(s, _MODE_MAP.get(o, o)),
            read_back=lambda s=svc: _get_start_type(s),
            expect=expect,
        ))
    if not steps:
        return None
    return OperationDescriptor(
        id=f"services.apply:{group_name}",
        module="modules.tweaks.services",
        title=f"应用服务组：{cfg.get('label', group_name)}",
        risk=RISK_HIGH,             # 批量 sc config 改服务启动类型，影响系统服务行为
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="services",
        success_msg=f"已处理 {len(steps)} 个服务（{group_name}）",
        steps=tuple(steps),
    )


def run_group_operation(group_name: str, *, admin_ok: bool | None = None,
                        confirm=None, dry_run: bool = False, audit=None) -> dict:
    """并行入口：经 F6 管线应用服务组。返回 Result.as_dict()。"""
    op = build_group_operation(group_name)
    if op is None:
        return Result(True, "该服务组没有可操作的服务（组员缺失或已处理）").as_dict()
    return _execute_operation(op, admin_ok=admin_ok, confirm=confirm,
                              dry_run=dry_run, audit=audit).as_dict()


def repair_network_icon_services() -> dict:
    """XLST XExtra：恢复网络托盘状态图标依赖的 5 项网络核心服务（设为按需/自动并尝试启动）。"""
    from ...core.result import Result

    if not is_admin():
        return Result(False, NEED_ADMIN_MSG).as_dict()
    targets = (
        ("NetSetupSvc", "demand"),
        ("Netman", "demand"),
        ("netprofm", "demand"),
        ("NlaSvc", "auto"),
        ("NcbService", "demand"),
    )
    ok_n = 0
    failed: list[str] = []
    for svc, mode in targets:
        code, _, err = _run_sc(["config", svc, "start=", mode])
        if code == 0:
            ok_n += 1
            sc_code, _, _ = _run_sc(["start", svc])
            if sc_code != 0:
                logger.debug("repair_network_icon_services: sc start %s rc=%s", svc, sc_code)
        else:
            failed.append(f"{svc}({err.strip()[:40] or code})")
    if failed:
        return Result(
            False,
            f"部分网络服务配置失败（成功 {ok_n}/{len(targets)}）：{', '.join(failed)}",
        ).as_dict()
    return Result(
        True,
        f"已恢复 {ok_n}/{len(targets)} 项网络托盘与状态检测服务，托盘网络图标应已恢复",
    ).as_dict()


def repair_camera_services() -> dict:
    """XLST XExtra：恢复摄像头/内核流式传输依赖服务（swenum / ksthunk 设为手动并尝试启动）。"""
    from ...core.result import Result

    if not is_admin():
        return Result(False, NEED_ADMIN_MSG).as_dict()
    targets = ("swenum", "ksthunk")
    ok_n = 0
    failed: list[str] = []
    for svc in targets:
        code, _, err = _run_sc(["config", svc, "start=", "demand"])
        if code == 0:
            ok_n += 1
            sc_code, _, _ = _run_sc(["start", svc])
            if sc_code != 0:
                logger.debug("repair_camera_services: sc start %s rc=%s", svc, sc_code)
        else:
            failed.append(f"{svc}({err.strip()[:40] or code})")
    if failed:
        return Result(
            False,
            f"摄像头流服务修复失败（成功 {ok_n}/{len(targets)}）：{', '.join(failed)}",
        ).as_dict()
    return Result(
        True,
        "已恢复 swenum / ksthunk 服务为按需启动（若仍异常可在设备管理器重新扫描硬件改动）",
    ).as_dict()


def repair_obs_ndi() -> dict:
    """XLST XExtra：启用 IP 组播 MLD 全量级别（``netsh int ip set global mldlevel=all``）。"""
    from ...core.result import Result

    if not is_admin():
        return Result(False, NEED_ADMIN_MSG).as_dict()
    try:
        r = subprocess.run(
            ["netsh", "int", "ip", "set", "global", "mldlevel=all"],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            check=False, timeout=15,
        )
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip()[:120]
            return Result(False, f"netsh 返回错误码 {r.returncode}: {detail}").as_dict()
        return Result(True, "已启用全局组播 MLD（mldlevel=all），OBS NDI 发现已修复").as_dict()
    except Exception as exc:
        logger.warning("repair_obs_ndi 失败: %s", exc)
        return Result(False, str(exc)).as_dict()
