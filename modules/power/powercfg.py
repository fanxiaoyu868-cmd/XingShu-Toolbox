"""Thin wrapper around the Windows ``powercfg`` command-line tool.

All scheme manipulations go through ``powercfg.exe`` so we rely on the
official, supported interface rather than poking at undocumented registry keys.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from ...core import paths
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

# Well-known power-setting GUIDs (stable across Windows versions).
SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
SUB_DISK = "0012ee47-9041-4b5d-9b77-535fba8b1442"
SUB_SLEEP = "238c9fa8-0aad-41ed-83f4-97be242c8f20"
SUB_PCIE = "501a4d13-42af-4429-9fd1-a8218c268e20"
SUB_USB = "2a737441-1930-4402-8d77-b2beb694d2a2"

PROC_MIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
PROC_MAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"
DISK_IDLE = "6738e2c4-e8a5-4a42-b16a-d8204f0aeac0"
STANDBY_IDLE = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da"
HIBERNATE_IDLE = "9d7815a6-7ee4-497e-8888-515a05f02364"
PCIE_ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"
BOOST_MODE = "be337238-0d82-4146-a960-4f3749d470c7"  # Processor performance boost mode
USB_SUSPEND = "48e6b7a6-50f5-4782-a5d4-53bddea4fbd8"  # USB selective suspend setting
# 大小核异构线程调度策略（Intel 12-14代/Ultra、AMD 混合架构）
HETERO_POLICY = "93b8b6dc-0698-4d1c-9ee4-0644e900c85d"
SHORT_THREAD_HETERO_POLICY = "bae08b81-2d5e-4688-ad6a-132433566544"

# Well-known built-in scheme GUIDs.
HIGH_PERF_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
#: 卓越性能在部分 Windows 版本默认隐藏，需先 /DUPLICATESCHEME 复制一份。
ULTIMATE_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"

_TIMEOUT = 30


def _run(args: list[str]) -> subprocess.CompletedProcess:
    logger.debug("powercfg %s", " ".join(args))
    return subprocess.run(
        ["powercfg", *args],
        capture_output=True,
        text=True,
        encoding=CMD_ENCODING,
        errors=CMD_ERRORS,
        timeout=_TIMEOUT,
    )


def list_schemes() -> list[dict]:
    """Return ``[{"guid", "name", "active"}]`` for every power scheme."""
    out = _run(["/LIST"]).stdout
    schemes = []
    # 中英文系统前缀均可匹配，避免英文系统上列表恒空导致
    # ensure_ultimate() 每次重复 /DUPLICATESCHEME 复制「卓越性能」。
    # Example: 电源方案 GUID: 381b4222-...  (平衡) * / Power Scheme GUID: ... (Balanced) *
    pat = re.compile(
        r"(?:电源方案|Power Scheme) GUID:\s*([0-9a-fA-F\-]+)\s*\(([^)]*)\)\s*(\*)?"
    )
    for m in pat.finditer(out):
        schemes.append(
            {"guid": m.group(1), "name": m.group(2).strip(), "active": m.group(3) == "*"}
        )
    return schemes


def get_active_guid() -> str | None:
    for s in list_schemes():
        if s["active"]:
            return s["guid"]
    return None


def set_active_reason(guid: str, *, record_original: bool = True) -> tuple[bool, str]:
    """激活方案，并把**失败原因**一起带出来：``(是否成功, 原因)``。

    为什么要有这一层（ISS-074）：:func:`set_active` 只回 `returncode == 0` 的布尔，
    powercfg 的 stderr 被整段丢掉 ⇒ 用户和门禁都只看到"激活失败"。而失败原因是
    **结构性不同**的两件事：管理员权限不足（可修）vs「存在多个组策略覆盖设置」
    （本机实测就是后者：GPO 锁了电源方案，本工具改不动）。把后者说成前者，
    用户会白花时间去提权，甚至怀疑是工具箱把系统写坏了。

    成功时原因恒为空串；失败时若 powercfg 连 stderr 都没给，原因写成显式的
    "powercfg 未给出 stderr"——**不拿空串冒充"有原因"**，
    否则上层"有原因就算报到了"的判据会假绿。
    """
    if not guid:
        return False, "未给出方案 GUID"
    if record_original:
        _guid, write_failed = record_status()
        if write_failed:
            # **E1 约定**（`core/backup_store` 文档 + test_highrisk 首段）：
            # 备份写不下去就不许继续改系统。此刻我们**已经知道**原值、
            # 只是存不住——继续改的结果正是一条"看似可恢复、实际没有恢复依据"的路。
            logger.error("已读到改动前激活方案 %s，但备份写入失败 ⇒ 拒绝切换电源计划（E1）",
                         _guid)
            return False, "改动前的激活方案记录写不进磁盘，已拒绝切换（E1）"
        # 注意：**读不到**原值（_guid 为 None 且没写失败）时不拦。
        # 那不是"备份失败"，而是"这台机器上连当前是哪个方案都解析不出来"；
        # E1 管的是前者。在这里也拒会把 gamesession / scenes 已在工作的功能停摆，
        # 换的是一个本来就没有的全局能力。此时全局快照缺位，
        # `restore_all` 会如实报「无记录」，不冒充可恢复。
    r = _run(["/SETACTIVE", guid])
    if r.returncode == 0:
        return True, ""
    reason = (r.stderr or "").strip() or (r.stdout or "").strip() or "powercfg 未给出 stderr"
    logger.error("激活电源方案 %s 失败（rc=%d）：%s", guid, r.returncode, reason)
    return False, reason


def set_active(guid: str, *, record_original: bool = True) -> bool:
    """激活指定方案。全仓**唯一**的 powercfg 激活出口，故原值记录挂在这里。

    `record_original=False` 只给 :func:`restore_recorded_active` 用——
    恢复时再记一次会把"刚恢复到的值"写成新的原值，等于把自己的产物当成历史事实。

    想知道"为什么没切成"请用 :func:`set_active_reason`；本函数签名不变
    （gamesession / scenes / manager / activate_plan 都依赖它），原因改由日志留下。
    """
    ok, _reason = set_active_reason(guid, record_original=record_original)
    return ok


# ---------------------------------------------------------------------------
# 原始激活方案快照（B1 / ISS-063）
#
# 为什么放这一层：改激活方案的调用点分散在 gamesession / scenes / manager /
# activate_plan 四处，逐点各写一份备份必然漂；`set_active()` 是它们的共同出口。
#
# 为什么拦不拦：**备份写不进**时拒绝改动（E1，见 :func:`record_status`）；
# 只是**读不到当前方案**时不拦——那会把 gamesession / scenes 已经在工作的回切
# 功能停摆，换的是一个本来就没有的全局能力，且 `restore_all` 会如实报「无记录」。
# ---------------------------------------------------------------------------

#: 备份文件名与键名。目录一律走 `core.paths`（ISS-056：不许拼出相对路径）。
ACTIVE_BACKUP_PATH = os.path.join(paths.app_data_dir(), "power_plan_backup.json")
_ORIG_GUID = "original_active_guid"
_ORIG_NAME = "original_active_name"
#: 加固层：方案**内容**的 .pow 快照路径。没有这个键 = 只记到了 GUID，
#: 方案被删时无法重建 —— restore 侧会照实说，不冒充"能从文件恢复"。
_ORIG_POW = "original_pow_path"


def has_active_record() -> bool:
    """是否存有"本工具第一次改动前"的激活方案。"""
    return bool(load_backup(ACTIVE_BACKUP_PATH).get(_ORIG_GUID))


def record_status() -> tuple[str | None, bool]:
    """返回 ``(记到的GUID, 是否写盘失败)``。**幂等**：已有记录即原样返回。

    为什么把"读不到"和"写不进"分成两个信号（调用方据此走两条路）：
    * **写不进** = E1 直接覆盖的情形——我们已经知道原值却存不下，
      继续改系统就会造出一条"看着可恢复、实际没有恢复依据"的路 ⇒ 必须拒写。
    * **读不到** = `powercfg /LIST` 解析为空（非中英文系统、电源服务被停等）。
      这不是备份失败而是这台机器上取不到事实；在此拒写会把 gamesession / scenes
      **已经在工作的功能**换成"一个本来就没有的恢复能力"。
      此时全局快照缺位，`restore_all` 如实报「无记录」，不冒充可恢复。
    """
    data = load_backup(ACTIVE_BACKUP_PATH)
    had = str(data.get(_ORIG_GUID) or "")
    if had:
        return had, False
    try:
        current = get_active_guid()
    except Exception as exc:  # noqa: BLE001 - 读原值失败只影响"能不能恢复"
        logger.warning("读取当前激活电源方案异常，未记录原值: %s", exc)
        return None, False
    if not current:
        logger.warning("读不到当前激活电源方案（powercfg /LIST 解析为空），未记录原值")
        return None, False
    name = ""
    try:
        for s in list_schemes():
            if str(s.get("guid", "")).lower() == current.lower():
                name = str(s.get("name", ""))
                break
    except Exception as exc:  # noqa: BLE001 - 名字只是给人看的，拿不到不影响可恢复性
        logger.debug("读取方案名称失败（不影响记录）: %s", exc)
    data[_ORIG_GUID] = current
    data[_ORIG_NAME] = name
    try:
        save_backup(ACTIVE_BACKUP_PATH, data, hard_fail=True)
    except OSError as exc:
        logger.warning("写入电源方案原值备份失败: %s", exc)
        return current, True
    logger.info("已记录改动前激活方案 %s (%s)", current, name or "?")
    # 第二层快照：把方案**内容**也导出来（B1 的 /EXPORT 那一半）。
    # 只有 GUID 的记录回答"当时激活的是哪个"，方案被删或被改参数就救不回来。
    # 导出失败**不升级为拒写**：GUID 记录已经立住了基础可恢复性，
    # .pow 只是加固层；这里失败就如实不写 `original_pow`，
    # restore 侧看不见该键就不会冒充"能从文件重建"。
    pow_path = original_pow_path(current)
    if export_scheme(current, pow_path):
        data[_ORIG_POW] = pow_path
        try:
            save_backup(ACTIVE_BACKUP_PATH, data, hard_fail=False)
            logger.info("已导出改动前方案内容 → %s", pow_path)
        except OSError as exc:  # noqa: BLE001 - 加固层没记上，基础记录仍在
            logger.warning("导出路径写进备份失败（只影响加固层）: %s", exc)
    else:
        logger.warning("导出改动前方案失败，仅保留 GUID 记录（不可重建被删的方案）")
    return current, False


def original_pow_path(guid: str) -> str:
    """原值 .pow 的存放路径。目录走 `core.paths`（ISS-056：绝不相对路径）。"""
    safe = re.sub(r"[^0-9a-zA-Z\-]", "_", str(guid or "unknown"))
    return os.path.join(paths.app_data_dir(), "power_plans", f"original_{safe}.pow")


def record_active_before() -> str | None:
    """首次改动前记下当前激活方案；**已有记录即不动**（首写为准）。

    返回记到的 GUID，没记到返回 `None`。不抛异常。
    需要区分"读不到"与"写不进"的调用方请用 :func:`record_status`。
    """
    guid, _write_failed = record_status()
    return guid


def restore_recorded_active(*, dry_run: bool = False) -> dict:
    """把激活方案切回记录里的那个。返回 ``{"ok", "msg", "noop"}``（ISS-058）。

    失败**保留记录**以便重试；只有确认切换成功才消费记录（与 gamesession
    `restore_power_to_before` 同一口径）。
    """
    data = load_backup(ACTIVE_BACKUP_PATH)
    guid = str(data.get(_ORIG_GUID) or "")
    name = str(data.get(_ORIG_NAME) or "")
    label = f"{name or guid}"
    # 返回一律走 `core.result.Result`（P1 契约）：这里**不手写** ok/msg 裸 dict，
    # 否则 `tests/verify_result_contract.py` 的 R2 棘轮会把它记成新债——
    # 而抬基线正是棘轮作废的开始。`.as_dict()` 摊平后与历史形状逐键相同，
    # restore_all 侧零改动。
    if not guid:
        return Result(ok=True, noop=True,
                      msg="无电源计划改动记录（本工具未记录过原始激活方案）").as_dict()
    if dry_run:
        return Result(ok=True, msg=f"将切回电源方案 {label}").as_dict()
    current = get_active_guid()
    if current and current.lower() == guid.lower():
        _consume_active_record(data)
        return Result(ok=True, noop=True,
                      msg=f"当前已是 {label}，无需切换（记录已清）").as_dict()
    alive = _scheme_exists(guid)
    if alive is False:
        # 原方案已经不在了（被删 / 被第三方工具清掉）。有 .pow 才能重建；
        # 没有就必须**直说救不回来**，绝不能"切到别的方案"冒充恢复成功。
        pow_path = str(data.get(_ORIG_POW) or "")
        if not pow_path or not os.path.isfile(pow_path):
            return Result.failure(
                f"原方案 {label} 已不存在，且没有 .pow 内容快照可供重建"
                f"（当时只记到了 GUID）⇒ 需手动选择方案；记录已保留").as_dict()
        rebuilt = import_scheme(pow_path)
        if not rebuilt:
            return Result.failure(
                f"从 .pow 重建方案 {label} 失败（powercfg /IMPORT 未成功）；记录已保留").as_dict()
        act_ok, act_reason = set_active_reason(rebuilt, record_original=False)
        if not act_ok:
            return Result.failure(
                f"已重建方案 {label}（新 GUID {rebuilt}）但激活失败：{act_reason}；"
                f"记录已保留").as_dict()
        _consume_active_record(data)
        return Result(ok=True, msg=(
            f"原方案 {label} 已不存在，已从 .pow 重建并激活。"
            f"注意：重建后的 GUID 是 {rebuilt}，与原来不同 ⇒ "
            f"按 GUID 记账的旧记录（游戏会话 / 场景档）不会指向它")).as_dict()
    act_ok, act_reason = set_active_reason(guid, record_original=False)
    if act_ok:
        _consume_active_record(data)
        return Result(ok=True, msg=f"已切回电源方案 {label}").as_dict()
    return Result.failure(
        f"切回 {label} 失败：{act_reason}；已保留记录可重试"
        f"（原因来自 powercfg 原文，不是本工具猜的）").as_dict()


def _scheme_exists(guid: str) -> bool | None:
    """方案还在不在。`None` = 查不了（列不出来），此时**不许当成"不存在"**去走重建分支。"""
    try:
        schemes = list_schemes()
    except Exception as exc:  # noqa: BLE001 - 查不了就按"存在"走常规切换，别误判成丢失
        logger.warning("列举电源方案失败，无法判断原方案是否仍存在: %s", exc)
        return None
    if not schemes:
        return None
    return any(str(s.get("guid", "")).lower() == guid.lower() for s in schemes)


def _consume_active_record(data: dict) -> None:
    """清掉已用掉的原值记录。清失败只告警——系统已经回到原方案，比记录重要。"""
    data.pop(_ORIG_GUID, None)
    data.pop(_ORIG_NAME, None)
    try:
        save_backup(ACTIVE_BACKUP_PATH, data, hard_fail=True)
    except OSError as exc:  # noqa: BLE001
        logger.warning("清除电源方案原值记录失败: %s", exc)


_GUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _extract_guid(text: str) -> str | None:
    """Extract the first 36-char GUID from command output (locale-robust)."""
    m = _GUID_RE.search(text or "")
    return m.group(0) if m else None


def duplicate_scheme(guid: str) -> str | None:
    # 注意：powercfg 的子命令是 /DUPLICATESCHEME（不是 /DUPLICATE），
    # 后者会报「参数无效」导致复制恒失败（曾导致自定义模式/一键游戏模式电源步骤失败）。
    r = _run(["/DUPLICATESCHEME", guid])
    if r.returncode != 0:
        logger.error("duplicate failed: %s", r.stderr)
        return None
    return _extract_guid(r.stdout)


def import_scheme(path: str) -> str | None:
    r = _run(["/IMPORT", path])
    if r.returncode != 0:
        logger.error("import failed: %s", r.stderr)
        return None
    return _extract_guid(r.stdout)


def export_scheme(guid: str, dest: str) -> bool:
    """把一个方案（含其全部参数设置）导出成 .pow 文件。

    与 :func:`import_scheme` 配对，是 B1 的另一半：`.pow` 是**方案内容**的快照，
    而只记 GUID 仅回答"当时激活的是哪个"——方案被删或被改参数就都救不回来。

    本机实测（v1.2.72）：
    * 成功时 `powercfg` **rc=0 且 stdout / stderr 全空** ⇒ 不能靠输出判断，
      只能"文件存在且非空"才算成（`/IMPORT` 反过来是 rc=0 + stdout 带 GUID）；
    * **父目录不存在时 rc=1** 且不建目录 ⇒ 必须自己 `mkdir`；
    * 目标文件已存在时可直接覆盖（rc=0）；
    * GUID 不存在时 rc=1，且不会留下半个文件。
    """
    if not guid or not dest:
        return False
    try:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.error("export_scheme 建目录失败 %s: %s", dest, exc)
        return False
    r = _run(["/EXPORT", dest, guid])
    if r.returncode != 0:
        logger.error("export failed rc=%s: %s", r.returncode, (r.stderr or "").strip())
        return False
    try:
        if Path(dest).stat().st_size <= 0:
            logger.error("export 产出空文件，视为失败: %s", dest)
            return False
    except OSError as exc:
        logger.error("export 后读不到文件（powercfg 报成功也没用）: %s", exc)
        return False
    return True


def set_value_index(guid: str, subgroup: str, setting: str, acdc: str, value: int) -> bool:
    """Set a numeric power setting for AC or DC (native powrprof first, powercfg fallback)."""
    try:
        from .lock import write_value_index_native

        if write_value_index_native(guid, subgroup, setting, acdc, int(value)):
            return True
    except Exception as exc:  # noqa: BLE001 - 非 Windows/测试桩场景回退到 powercfg
        logger.debug("native set_value_index fallback to powercfg: %s", exc)
    flag = "/SETACVALUEINDEX" if acdc == "AC" else "/SETDCVALUEINDEX"
    r = _run([flag, guid, subgroup, setting, str(value)])
    return r.returncode == 0


def set_attribute(subgroup: str, setting: str, visible: bool) -> bool:
    """Unhide (``visible=True``) or hide a power setting in the advanced-power UI.

    Hidden advanced settings can still be assigned via ``SETACVALUEINDEX`` on most
    systems, but making them visible first guarantees the value "sticks" and is
    inspectable in the Windows power options. ``attr`` is 0 = show, 1 = hide.
    """
    attr = "0" if visible else "1"
    r = _run(["/ATTRIBUTES", subgroup, setting, attr])
    return r.returncode == 0


def activate_plan(guid: str) -> dict:
    """激活指定电源计划，返回 ``{"ok": bool, "msg": str}``。

    与 :func:`set_active` 互补：后者返回纯布尔，本函数额外给出可直接展示
    给用户的中文消息。
    """
    ok = set_active(guid)
    return {"ok": ok, "msg": "已激活电源计划" if ok else "激活失败，请确认以管理员身份运行"}


def ensure_ultimate() -> dict:
    """确保「卓越性能」计划存在并激活，返回 ``{"ok": bool, "msg": str}``。

    卓越性能在部分 Windows 版本默认不出现在计划列表中；此时先用
    ``/DUPLICATESCHEME`` 从内置 GUID 复制一份，再激活。
    """
    try:
        existing = {str(s.get("guid", "")).lower() for s in list_schemes()}
    except Exception as exc:  # noqa: BLE001 - 枚举失败不应抛出到 UI
        logger.warning("list schemes for ultimate failed: %s", exc)
        existing = set()
    if ULTIMATE_GUID.lower() not in existing:
        if not duplicate_scheme(ULTIMATE_GUID):
            return {"ok": False, "msg": "无法创建卓越性能计划（powercfg /DUPLICATESCHEME 失败）"}
    return activate_plan(ULTIMATE_GUID)
