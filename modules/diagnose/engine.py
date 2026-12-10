"""诊断驱动优化（T92）：只读探针 + 启发式瓶颈 + 推荐（不自动改系统）。

公开 API：

* :func:`collect_probes` — 只读采集延迟 / 可用内存% / GPU util / CPU 占用
* :func:`diagnose` — 由探针推瓶颈与推荐（场景档 / 网络动作）
* :func:`apply_recommendation` — 复用 scenes / F3 能力 / optimizer 原子能力
  （推荐 key 与 ``scene_capability_ids`` 对齐，见 ``REC_*`` 常量）

``collect_probes`` **绝不写系统**；``apply_recommendation`` 的系统级写由
UI 层强制 ``is_admin()`` + ``confirm(danger=True)``（铁律）。
采样含 ICMP / NVML，调用方须走 ``run_task`` 后台执行。
"""
from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING, Any

from ...core.log import get_logger

if TYPE_CHECKING:
    from ...core.multistep import MultiStepController

logger = get_logger()

#: 探针/瓶颈阈值（可测、可调；勿在 UI 层另写一套）。
LATENCY_HIGH_MS = 80
MEM_AVAIL_LOW_PCT = 20.0
GPU_UTIL_HIGH_PCT = 90.0
CPU_UTIL_HIGH_PCT = 90.0

#: 推荐 key（UI/测试按 key 断言，勿依赖显示名字符串）。
#: 场景 key 与 F3 能力索引对齐：``scene.<key>`` 即 ``scene_capability_ids(key)``
#: 各能力 id 的公共前缀；网络项 key **就是** 能力 id ``network.master_optimize``。
REC_KEEP = "keep_current"
REC_SCENE_ESPORTS = "scene.esports"
REC_SCENE_SILENT = "scene.silent"
REC_SCENE_MEETING = "scene.meeting"
REC_NET_OPTIMIZE = "network.master_optimize"

#: 旧 key 兼容（历史 UI/脚本可能仍传下划线形式；apply 侧继续接受）。
_LEGACY_REC_ALIASES = {
    "scene_esports": REC_SCENE_ESPORTS,
    "scene_silent": REC_SCENE_SILENT,
    "scene_meeting": REC_SCENE_MEETING,
    "net_optimize": REC_NET_OPTIMIZE,
}


#: GPU 探针不可用时的说明文案（非 NVIDIA / NVML+smi 均不可用 / 未识别）。
GPU_SKIP_NOTE = "非 NVIDIA 或未识别，GPU 探针跳过"


def _probe(key: str, label: str, value: float | None, unit: str = "",
           note: str = "") -> dict:
    """统一探针结构：``{key,label,value,unit,note}``；value=None 表示未知。

    ``note`` 在 value 为 None 时供 UI/报告说明原因（如 GPU 非 NVIDIA）。
    """
    return {"key": key, "label": label, "value": value, "unit": unit, "note": note}


def collect_probes() -> list[dict]:
    """只读采集探针列表（延迟 / 可用内存% / GPU util / CPU 占用）。

    T112：采集统一走 :func:`modules.health.engine.read_probes`（与 ab_score
    同一快照层，ping/内存/GPU/CPU 只采一次）；本函数只做字段映射。

    单项失败该探针 ``value=None``，不抛、不假 0。
    GPU 不可用（非 NVIDIA / 监控路径失败）时 ``value=None`` 且
    ``note=GPU_SKIP_NOTE``——**推荐规则不得因 GPU 缺失而误报**（瓶颈只在
    util 为数值且超阈值时才记 gpu_busy）。
    耗时项（ICMP / NVML）应在后台线程调用。
    """
    from ..health.engine import read_probes

    snap = read_probes()
    lat = snap.get("ping_ms")
    lat = float(lat) if lat is not None else None
    mem = snap.get("avail_pct")
    mem = float(mem) if mem is not None else None
    gpu = snap.get("gpu_util")
    gpu = float(gpu) if gpu is not None else None
    cpu = snap.get("cpu_util")
    cpu = float(cpu) if cpu is not None else None
    gpu_note = "" if gpu is not None else GPU_SKIP_NOTE
    return [
        _probe("latency_ms", "网络延迟", lat, "ms"),
        _probe("mem_avail_pct", "可用内存", mem, "%"),
        _probe("gpu_util_pct", "GPU 占用", gpu, "%", note=gpu_note),
        _probe("cpu_util_pct", "CPU 占用", cpu, "%"),
    ]


#: 工具箱依赖的**外部命令** →（用途，探测参数）。
#:
#: 为什么值得体检（2026-10-06 实测）：这些命令会被**安全软件 / 组策略 / 沙箱**
#: 单独拦截，而拦截后对应功能不是"崩"，是**静默失效**——本机开发环境里 sc.exe
#: 就被安全策略挡下，于是"服务优化"整页不可用，界面上却没有任何地方说这件事。
#: 探测一律用**只读参数**（query / list），绝不为检测去改系统；也**不尝试绕过**
#: 用户的策略——只如实报告"它不能用、影响哪些功能"。
_EXTERNAL_DEPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("sc", "服务启动类型（禁用/恢复服务）", ("query", "wuauserv")),
    ("powercfg", "电源方案切换与参数", ("/list")),
    ("pnputil", "第三方驱动盘点与导出", ("/enum-drivers")),
    ("netsh", "网络栈优化", ("interface", "ip", "show", "interfaces")),
    ("dism", "系统组件清理与修复", ("/online", "/Get-Features")),
    ("tasklist", "进程枚举（工作集清理 / 端口查看）", ("/FI", "PID eq 4", "/FO", "CSV", "/NH")),
    ("nvidia-smi", "显卡监控与占用", ("--query-gpu=name", "--format=csv,noheader")),
    ("schtasks", "计划任务读取", ("/query", "/fo", "LIST")),
)


def _probe_restore_point() -> dict:
    """系统还原（还原点）是否真的可用 —— 它是「改动前的安全网」。

    为什么值得体检（2026-10-06 本机实测命中）：创建还原点走 Checkpoint-Computer，
    它依赖**卷影复制**。若 VSS / swprv / SDRSVC 被禁用（本机三者 Start 全为 4）
    或「系统保护」被关，创建会失败 —— 而 `core/restore_point.py` 只在**用户点了**
    之后才把这句话说出来（它注释里已经写明这个坑），此前没有任何地方预告。
    用户据此以为自己有后悔药，实际没有。

    只读注册表判断，不启动服务、不尝试修复（那是用户的选择）。
    """
    from ...core import registry as reg

    HKLM = reg.HKEY_LOCAL_MACHINE
    sr_key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore"
    reasons: list[str] = []
    #: 「读不到」单独一条清单。判据不能写成"没读到禁用标记 ⇒ 可用"——
    #: 那正是 ISS-059 的形状（把权限/路径问题谎报成"系统本来就这样"），
    #: 而这一项回答的是"你有没有后悔药"，说错的代价是用户以为安全网在。
    unknown: list[str] = []

    st_sr, disable_sr = reg.probe_value(HKLM, sr_key, "DisableSR")
    if st_sr == "error":
        unknown.append("「系统保护」开关（DisableSR）读不到")
    elif disable_sr == 1:
        reasons.append("「系统保护」被关闭（DisableSR=1）")

    stopped: list[str] = []
    for svc, label in (("VSS", "卷影复制"), ("swprv", "卷影复制提供程序"),
                       ("SDRSVC", "Windows 备份")):
        st_start, start = reg.probe_value(
            HKLM, rf"SYSTEM\CurrentControlSet\Services\{svc}", "Start")
        if st_start == "error":
            unknown.append(f"{svc}（{label}）的启动类型读不到")
        elif start == 4:
            stopped.append(f"{svc}（{label}）")
    if stopped:
        reasons.append("卷影复制服务已被禁用：" + "、".join(stopped))

    if unknown and not reasons:
        # 没有任何禁用证据、但有东西没读到 ⇒ 只能说"判不了"，不能说"可用"。
        return {"key": "restore", "label": "系统还原", "state": "na",
                "value": "无法判定（注册表读不到）",
                "hint": "读不到不等于「没禁用」：" + "；".join(unknown)
                        + "。请确认本程序能读 HKLM\\SYSTEM\\CurrentControlSet\\Services "
                        "与 \\Windows NT\\CurrentVersion\\SystemRestore（通常需要管理员身份）"
                        "后重新自检。"}
    if not reasons:
        return {"key": "restore", "label": "系统还原",
                "state": "ok", "value": "可用（未见禁用标记）", "hint": ""}
    return {
        "key": "restore", "label": "系统还原", "state": "warn",
        "value": "创建还原点会失败 —「改动前的安全网」实际不存在",
        "hint": "原因：" + "；".join(reasons)
                + ("；另有读不到的项：" + "；".join(unknown) if unknown else "")
                + "。修复：把 VSS 与 swprv 服务的启动类型改为「手动」并确认「系统保护」已启用；"
                + "在此之前，请把工具自带的备份（数据目录内）当作唯一回退依据。",
    }


def _probe_rollback() -> dict:
    """回滚快照是否真的存在、真的有内容 —— 「一键还原」的凭据（ISS-104）。

    为什么值得体检：本工具所有改系统的动作都承诺「先备份再改」，但**备份本身
    也可能没有落地**，而界面不会因为备份为空就改口。两类典型假象：

    1. **文件在、内容空**：本机实测 `memory_backup.json` 是 2 字节的 `{}`
       （`rollback_report` 的注释里也记着这条）。多数时候这**是正常的**——
       还原成功后模块会主动清空备份——但它也可能是"备份没写成"，而界面不会
       因此改口。本项不把它判成故障（那会把正常状态说成坏消息），只如实写出
       "哪几份当前为空、没有待还原内容"。
    2. **目录不可写**：数据目录被权限/安全软件挡住时，`save_backup` 要么抛
       ``OSError`` 让优化直接失败，要么在 ``hard_fail=False`` 的路径上只记一行
       日志继续改系统 —— 后者是纯粹的假成功。这个才是真故障，必须报 ⚠。

    三部分
    ------
    * ①② 目录位置与可写性：本项独有。可写性走**与真实备份完全同一条写入路径**
      （``core.jsonstore.save_json``：同目录临时文件 + ``os.replace``），写完立刻删。
    * ③ 备份内容：**交给** ``modules.tweaks.rollback_report`` 盘点，不在本文件里
      另抄一份"有哪些备份文件"的表 —— 抄一份就意味着两份真相，改一边忘另一边
      （ISS-056/057 的老毛病，也是 `rollback_report` 自己的第一条纪律）。

    不触碰任何系统设置。
    """
    from ...core import paths
    from ...core.jsonstore import save_json
    from ..tweaks.rollback_report import build_report

    problems: list[str] = []
    have = 0
    empty: list[str] = []
    broken: list[str] = []

    # ① 数据目录位置：走了兜底说明 %LOCALAPPDATA% 不可得，快照可能与"还原时
    #    去找的地方"不是同一个目录（ISS-056 记的就是这个坑）。
    try:
        reason = paths.fallback_reason()
    except Exception as exc:  # noqa: BLE001 - 连"走没走兜底"都读不到，本身就是个问题
        logger.warning("读 paths.fallback_reason() 失败：%s: %s",
                       type(exc).__name__, exc)
        problems.append(f"数据目录状态读不到（{type(exc).__name__}: {exc}）—— "
                        "这不代表目录正常，只代表这次体检没读到它")
        reason = ""
    if reason:
        problems.append(f"数据目录走了兜底（{reason}）—— 以前写的快照可能落在别处，"
                        "还原时会找不到")

    # ② 可写性：备份落不了盘，"已备份"就是假的
    writable = False
    try:
        probe_path = paths.app_data_path(".write_probe.json")
        save_json(probe_path, {"probe": 1})
        with contextlib.suppress(OSError):  # 删不掉只是留个几十字节的残渣，不影响结论
            os.remove(probe_path)
        writable = True
    except Exception as exc:  # noqa: BLE001 - 权限/被拦/磁盘满都算不可写
        logger.warning("数据目录可写性探测失败：%s: %s", type(exc).__name__, exc)
        problems.append(f"数据目录不可写（{type(exc).__name__}: {exc}）—— 备份根本存不下来")

    # ③ 已有快照：存在 ≠ 有内容
    try:
        rep = build_report()
    except Exception as exc:  # noqa: BLE001 - 盘点自己炸了要如实说，不能当成"没问题"
        logger.warning("回滚快照盘点失败：%s: %s", type(exc).__name__, exc)
        rep = None
        problems.append(f"备份盘点读不出来（{type(exc).__name__}: {exc}）—— "
                        "这不代表没有备份，只代表这次体检没读到")

    if rep is not None:
        unread = [str(s.get("key")) for s in rep.get("stores", [])
                  if s.get("status") not in ("present", "absent")]
        if not rep.get("ok") or unread:
            problems.append("以下备份存储读不到（体检覆盖面不全，**不能**当成"
                            "「没问题」）：" + "、".join(unread or ["未知"]))
        for s in rep.get("stores", []):
            label = str(s.get("label") or s.get("key"))
            status = s.get("status")
            if status == "absent":
                continue        # 没用过这个功能 ⇒ 没有要还原的东西，不算问题
            have += 1
            if status != "present":
                broken.append(f"{label}（{status}）")
            elif not (s.get("entries") or 0):
                empty.append(label)

    if broken:
        problems.append("快照读不出内容：" + "、".join(broken))

    # 空备份**不算故障**：模块在"还原成功之后"本来就会把备份清成 `{}`
    # （见 `tweaks.memory.restore`：系统已恢复，此处仅清理备份）。它也可能是
    # "从没应用过"。两种情况都没有待还原的东西 —— 报 ⚠ 就是误报，会把
    # 正常状态说成坏消息。所以只如实写进 hint，不动 state。
    note_empty = ""
    if empty:
        note_empty = ("为空的是：" + "、".join(empty)
                      + " —— 没有待还原内容（未应用过，或已还原并清了备份）；"
                      + "如果你确实改过、这里却显示为空，请重新应用一次以重建备份")

    if broken:
        value = (f"已有 {have} 份快照，其中 {len(broken)} 份读不出内容 "
                 "—— 这些模块的「一键还原」不可用")
    elif not writable:
        value = "数据目录不可写 —— 备份根本落不了盘"
    elif problems:
        value = "数据目录位置异常或盘点读不到，快照和「一键还原」要找的可能不是同一个地方"
    elif have:
        value = ("数据目录可写；已有 " + str(have) + " 份快照"
                 + (f"，其中 {len(empty)} 份当前为空（无待还原内容）" if empty
                    else "，均有内容"))
    else:
        value = "数据目录可写；尚无快照（还没改过系统，也就没有要还原的东西）"

    if problems:
        return {
            "key": "rollback", "label": "回滚快照", "state": "warn", "value": value,
            "hint": "；".join(problems)
                    + "。修复：确认数据目录（%LOCALAPPDATA%\\烬工具箱）可写，"
                    + "并且是在同一身份/同一目录下做的改动与还原。",
        }
    return {"key": "rollback", "label": "回滚快照",
            "state": "ok", "value": value, "hint": note_empty}


def _probe_external_deps(*, has_nvidia: bool = True) -> dict:
    """探测外部命令可用性，聚合成**一项**体检结果。

    逐条列出会让体检表挤满八行；用户关心的其实是"有没有东西用不了、影响什么"，
    所以全可用时只报一行，有不可用时**点名**是哪几个 + 对应功能。

    ``has_nvidia=False`` 时跳过 ``nvidia-smi``：没有 N 卡的机器上它本来就
    不存在，报成"不可用"会让每台 A 卡机器都挂一个没有意义的警告
    （ISS-104）。
    """
    import shutil
    import subprocess

    missing: list[str] = []
    detail: list[str] = []
    for cmd, purpose, args in _EXTERNAL_DEPS:
        if cmd == "nvidia-smi" and not has_nvidia:
            continue
        if shutil.which(cmd) is None:
            missing.append(cmd)
            detail.append(f"{cmd}（不存在）→ 影响：{purpose}")
            continue
        try:
            subprocess.run([cmd, *args], capture_output=True, timeout=20, check=False)
        except Exception as exc:  # noqa: BLE001 - 被策略拦/无权限/超时都算不可用
            logger.warning("外部命令 %s 探测失败：%s: %s", cmd,
                           type(exc).__name__, exc)
            missing.append(cmd)
            detail.append(f"{cmd}（{type(exc).__name__}）→ 影响：{purpose}")

    total = sum(1 for cmd, _p, _a in _EXTERNAL_DEPS
                if has_nvidia or cmd != "nvidia-smi")
    if not missing:
        return {"key": "external", "label": "外部命令",
                "state": "ok", "value": f"{total} 项全部可用", "hint": ""}
    return {
        "key": "external", "label": "外部命令", "state": "warn",
        "value": f"{total} 项中 {len(missing)} 项不可用：" + "、".join(missing),
        "hint": "以下功能会受影响（被安全软件/组策略拦截或命令缺失，本工具不绕过策略）："
                + "；".join(detail),
    }


def collect_capabilities() -> list[dict]:
    """**环境能力体检**（只读）：本机哪些功能能用、哪些不能、为什么。

    与 :func:`collect_probes` 的分工
    -------------------------------
    探针量的是**性能现状**（延迟 / 占用 / 可用内存）——它回答"现在快不快"。
    能力项答的是**功能能不能用**——换一台机器，性能指标照样好看，但某些功能会
    **静默失效**：例如没有 NVIDIA 卡时驱动级设置无从谈起；有卡但驱动版本变了时
    DRS 结构体尺寸可能不再被接受，读出来只是"空结果"（详见
    :func:`modules.gpu.nvdrs.probe_compat` 的说明）。这两件事不该混在一起：
    能力项**不参与**瓶颈推断，否则"没有独显"会被误判成"性能瓶颈"。

    返回 ``[{key, label, state, value, hint}]``，``state`` ∈
    ``ok``（可用）/ ``warn``（有问题）/ ``na``（本机不适用）。

    单项失败一律如实标注（``state=warn`` + ``hint`` 说明），**不猜、不假 OK**。
    ``probe_compat`` 要建一次 DRS 会话，耗时项，调用方应在后台线程执行。
    """
    out: list[dict] = []

    # --- ① 管理员权限：多数优化项与全部服务/注册表写入的前提 -------------
    admin: bool | None
    admin_err = ""
    try:
        from ...core.admin import is_admin

        admin = bool(is_admin())
    except Exception as exc:  # noqa: BLE001 - 判不出身份就说读不到，不许猜一个方向
        logger.warning("is_admin() 探测失败：%s: %s", type(exc).__name__, exc)
        admin = None
        admin_err = f"{type(exc).__name__}: {exc}"
    if admin is None:
        admin_hint = f"管理员身份读不到（{admin_err}）—— 这不代表你不是管理员，只是这次没判出来"
    elif admin:
        admin_hint = ""
    else:
        admin_hint = "多数优化项需要管理员身份；请以管理员身份运行后再试"
    out.append({
        "key": "admin", "label": "管理员权限",
        "state": "ok" if admin else ("warn" if admin is False else "na"),
        "value": "是" if admin else ("否" if admin is False else "读不到"),
        "hint": admin_hint,
    })

    # --- ② 显卡与驱动：决定"驱动级设置"这一整类功能是否存在 --------------
    gpus: list[dict] = []
    gpu_err = ""
    try:
        from ..gpu import gpu_registry

        gpus = gpu_registry.enumerate_gpus() or []
    except Exception as exc:  # noqa: BLE001 - "读不到显卡"与"这台机器没显卡"是两件事
        logger.warning("显卡枚举失败：%s: %s", type(exc).__name__, exc)
        gpu_err = f"{type(exc).__name__}: {exc}"
    if gpus:
        first = gpus[0]
        desc = str(first.get("description") or first.get("driver_desc") or "未知显卡")
        ver = str(first.get("driver_version") or "")
        out.append({
            "key": "gpu", "label": "显卡",
            "state": "ok", "value": desc + (f"（驱动 {ver}）" if ver else ""), "hint": "",
        })
    elif gpu_err:
        out.append({
            "key": "gpu", "label": "显卡",
            "state": "na", "value": "显卡枚举失败（不等于本机没有显卡）",
            "hint": f"{gpu_err} —— 依赖显卡的整类功能（驱动级设置 / 色彩 / 监控）本次"
                    "无法判断可用性。这与「这台机器没有独显」是完全不同的结论，"
                    "前者要修的是枚举权限/驱动，后者是硬件本身。",
        })
    else:
        out.append({
            "key": "gpu", "label": "显卡",
            "state": "na", "value": "未枚举到显示适配器", "hint": "",
        })

    # --- ③ 驱动级设置（nvapi/DRS）：跨机最容易静默失效的一类 -------------
    is_nvidia = any("nvidia" in str(g.get("description") or g.get("driver_desc") or "").lower()
                    for g in gpus)
    if gpu_err and not gpus:
        # 枚举失败时**不许**下"本机无 NVIDIA 显卡"的结论 —— 那是把"没读到"说成"没有"
        # （ISS-059 同族），而且这一支会顺带决定 DRS 项的措辞。
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "na", "value": "无法判定（显卡枚举失败）",
            "hint": "上一步没能列出显卡，因此既不能说「此功能不适用」，也不能说「可用」。"
                    "先让显卡枚举恢复，再重跑自检。",
        })
        _append_machine_wide_capabilities(out, has_nvidia=False)
        return out
    if not is_nvidia:
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "na", "value": "本机无 NVIDIA 显卡，此功能不适用", "hint": "",
        })
        # 注意：这里**不再提前 return**（ISS-104）。④⑤⑥ 三项与显卡品牌无关，
        # A 卡机器上照样会有"外部命令被拦""还原点建不了""快照是空的"，
        # 提前结束等于这些机器永远看不到自己真正的问题。
        _append_machine_wide_capabilities(out, has_nvidia=False)
        return out

    try:
        from ..gpu import nvdrs

        r = nvdrs.probe_compat()
    except Exception as exc:  # noqa: BLE001 - 建会话失败要说成"检测异常"，不能当成不兼容
        logger.warning("DRS 兼容性探测失败：%s: %s", type(exc).__name__, exc)
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "warn", "value": "检测异常",
            "hint": f"{type(exc).__name__}: {exc}",
        })
        _append_machine_wide_capabilities(out, has_nvidia=True)
        return out

    size = (r.get("expected") or {}).get("profile_size")
    if r.get("compatible"):
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "ok",
            "value": f"可用（结构体 {size} 被驱动接受"
                     + (f"，驱动 {r['driver']}" if r.get("driver") else "") + "）",
            "hint": "",
        })
    elif r.get("ok"):
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "warn", "value": "部分可用（字段偏移可能已变）",
            "hint": str(r.get("hint") or "读到的值可能不可信"),
        })
    else:
        out.append({
            "key": "drs", "label": "驱动级设置（DRS）",
            "state": "warn", "value": "不可用",
            "hint": str(r.get("hint") or "本机驱动与当前结构体标定值不匹配"),
        })

    _append_machine_wide_capabilities(out, has_nvidia=True)
    return out


def _append_machine_wide_capabilities(out: list[dict], *, has_nvidia: bool) -> None:
    """追加**与显卡品牌无关**的三项（④⑤⑥），任何机器都要检。

    单独提成函数是因为 DRS 分支有三条出口（不适用 / 检测异常 / 正常），
    以前每条出口都自己 return，结果"把公共项漏掉"这种错发生过一次
    （外部命令项曾被插进 if 分支里，DRS 之后就再没执行过）。
    """
    # ④ 外部命令：被安全软件/组策略拦掉时，对应功能会静默失效
    out.append(_probe_external_deps(has_nvidia=has_nvidia))
    # ⑤ 系统还原：改动前的「安全网」是否真的在
    out.append(_probe_restore_point())
    # ⑥ 回滚快照：「一键还原」到底有没有凭据
    out.append(_probe_rollback())


def _bottleneck(key: str, severity: str, detail: str) -> dict:
    return {"key": key, "severity": severity, "detail": detail}


def _recommendation(key: str, scene: str | None, action: str | None,
                    reason: str, steps_desc: str) -> dict:
    """推荐结构：scene/action 二选一（或都空 = 保持现状）。

    带 scene 时附 ``capability_ids``（= ``scene_capability_ids(scene)``），
    与 F3 能力索引对齐；网络项的 ``capability_ids`` 就是其能力 id。
    """
    rec: dict[str, Any] = {
        "key": key,
        "reason": reason,
        "steps_desc": steps_desc,
    }
    if scene:
        rec["scene"] = scene
        try:
            from ..capabilities import scene_capability_ids

            rec["capability_ids"] = list(scene_capability_ids(scene))
        except Exception as exc:  # noqa: BLE001
            logger.debug("diagnose capability_ids failed: %s", exc)
            rec["capability_ids"] = []
    if action:
        rec["action"] = action
        if action == "master_optimize":
            rec["capability_ids"] = [REC_NET_OPTIMIZE]
    return rec


def _probe_value(probes: list[dict], key: str) -> float | None:
    for p in probes or []:
        if p.get("key") == key:
            v = p.get("value")
            if v is None:
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
    return None


def _infer_bottlenecks(probes: list[dict]) -> list[dict]:
    """由探针推启发式瓶颈；空探针/全 None → 空列表。"""
    out: list[dict] = []

    lat = _probe_value(probes, "latency_ms")
    if lat is not None and lat >= LATENCY_HIGH_MS:
        out.append(_bottleneck(
            "latency_high", "high",
            f"网络延迟 {lat:.0f}ms（阈值 ≥{LATENCY_HIGH_MS}ms）",
        ))

    mem = _probe_value(probes, "mem_avail_pct")
    if mem is not None and mem < MEM_AVAIL_LOW_PCT:
        out.append(_bottleneck(
            "mem_tight", "high",
            f"可用内存仅 {mem:.1f}%（阈值 <{MEM_AVAIL_LOW_PCT}%）",
        ))

    gpu = _probe_value(probes, "gpu_util_pct")
    if gpu is not None and gpu >= GPU_UTIL_HIGH_PCT:
        out.append(_bottleneck(
            "gpu_busy", "medium",
            f"GPU 占用 {gpu:.0f}%（阈值 ≥{GPU_UTIL_HIGH_PCT}%）",
        ))

    cpu = _probe_value(probes, "cpu_util_pct")
    if cpu is not None and cpu >= CPU_UTIL_HIGH_PCT:
        out.append(_bottleneck(
            "cpu_busy", "medium",
            f"CPU 占用 {cpu:.0f}%（阈值 ≥{CPU_UTIL_HIGH_PCT}%）",
        ))

    return out


def _infer_recommendations(bottlenecks: list[dict]) -> list[dict]:
    """由瓶颈推推荐；无明显瓶颈 →「保持现状」。

    优先级：高延迟（网络加强 + master_optimize）→ 内存紧张（静音档/工作集）
    → GPU 高（电竞档）→ CPU 高（保持现状提示）。
    """
    keys = {b.get("key") for b in bottlenecks or []}

    if "latency_high" in keys:
        return [
            _recommendation(
                REC_SCENE_ESPORTS,
                scene="esports",
                action=None,
                reason="延迟偏高：电竞档含网络一键加速 + 高性能电源/前台调度",
                steps_desc="应用场景档「电竞档」；或单独执行网络一键加速（master_optimize）",
            ),
            _recommendation(
                REC_NET_OPTIMIZE,
                scene=None,
                action="master_optimize",
                reason="仅优化网络栈，不动电源/服务",
                steps_desc="执行网络一键加速（network.optimizer.master_optimize）",
            ),
        ]

    if "mem_tight" in keys:
        return [
            _recommendation(
                REC_SCENE_SILENT,
                scene="silent",
                action=None,
                reason="内存紧张：静音档含可选工作集清理，不关必要服务",
                steps_desc="应用场景档「静音档」（可勾选「含可选步骤」执行工作集清理）",
            ),
        ]

    if "gpu_busy" in keys:
        return [
            _recommendation(
                REC_SCENE_ESPORTS,
                scene="esports",
                action=None,
                reason="GPU 高占用：电竞档高性能电源 + 前台调度有利于游戏帧稳定",
                steps_desc="应用场景档「电竞档」",
            ),
        ]

    if "cpu_busy" in keys:
        return [
            _recommendation(
                REC_KEEP,
                scene=None,
                action=None,
                reason="CPU 占用偏高：先排查后台进程；无明显可自动套用的场景档",
                steps_desc="保持现状；可在系统优化页查看启动项/服务",
            ),
        ]

    return [
        _recommendation(
            REC_KEEP,
            scene=None,
            action=None,
            reason="未发现明显瓶颈",
            steps_desc="保持现状",
        ),
    ]


def diagnose() -> dict:
    """采集探针并推瓶颈 + 推荐。

    返回 ``{probes, bottlenecks, recommendations}``（结构见模块 docstring）。
    只读采集 + 纯规则，**不写系统**。
    """
    probes = collect_probes()
    bottlenecks = _infer_bottlenecks(probes)
    recommendations = _infer_recommendations(bottlenecks)
    return {
        "probes": probes,
        "bottlenecks": bottlenecks,
        "recommendations": recommendations,
    }


def _rec_to_scene(key: str) -> str | None:
    """推荐 key → scenes 档 key；非场景推荐返回 None。

    接受对齐后的 ``scene.<key>`` 与旧别名 ``scene_<key>``。
    """
    k = _LEGACY_REC_ALIASES.get((key or "").strip(), (key or "").strip())
    if k.startswith("scene."):
        return k.split(".", 1)[1] or None
    if k.startswith("scene_"):
        return k[len("scene_"):] or None
    return None


def apply_recommendation(
    key: str,
    ctrl: "MultiStepController | None" = None,
) -> dict:
    """按推荐 key 执行（**复用** scenes / capability / optimizer，不重复实现）。

    * ``scene.<key>`` → ``scenes.engine.apply_scene``（内部已是 F3 能力编排）
    * ``network.master_optimize`` → F3 能力 ``network.master_optimize``
      （无登记时回退 ``network.optimizer.master_optimize``）
    * ``keep_current`` → noop

    旧别名 ``scene_esports`` / ``net_optimize`` 等仍接受。返回 ``{ok, msg, ...}``；
    系统级写由 UI 层保证 admin + confirm。
    """
    key = _LEGACY_REC_ALIASES.get((key or "").strip(), (key or "").strip())
    if key == REC_KEEP:
        return {"ok": True, "msg": "保持现状，无需应用", "noop": True}

    scene = _rec_to_scene(key)
    if scene is None and not key.startswith("scene"):
        # 允许直接传 scenes 的 key（esports / meeting / silent）
        from ..scenes import engine as scenes_mod

        if scenes_mod._resolve(key):
            scene = key
    if scene:
        from ..scenes import engine as scenes

        r = scenes.apply_scene(scene, ctrl)
        try:
            from ..audit.engine import log_change

            log_change("diagnose", "apply_recommendation",
                       f"{key}→scene={scene}: {r.get('msg', '')}", bool(r.get("ok")))
        except Exception as exc:  # noqa: BLE001
            logger.debug("diagnose audit failed: %s", exc)
        return r

    if key == REC_NET_OPTIMIZE:
        r = _run_net_optimize()
        try:
            from ..audit.engine import log_change

            log_change("diagnose", "apply_recommendation",
                       f"{key}: {r.get('msg', '')}", bool(r.get("ok")))
        except Exception as exc:  # noqa: BLE001
            logger.debug("diagnose audit failed: %s", exc)
        return r

    return {"ok": False, "msg": f"未知推荐：{key}", "noop": True}


def _run_net_optimize() -> dict:
    """优先走 F3 能力 id；未登记时回退原子。"""
    try:
        from ...core.framework.capability import get as cap_get

        return dict(cap_get(REC_NET_OPTIMIZE).run())
    except Exception as exc:  # noqa: BLE001
        logger.debug("diagnose net capability fallback: %s", exc)
        from ..network.optimizer import master_optimize

        return master_optimize()


def format_report(result: dict) -> str:
    """把 diagnose 结果格式化为 UI 文本（瓶颈 + 推荐）。"""
    if not result or not isinstance(result, dict):
        return "诊断失败：无结果"

    lines: list[str] = []
    probes = result.get("probes") or []
    if probes:
        parts = []
        for p in probes:
            v = p.get("value")
            unit = p.get("unit") or ""
            label = p.get("label") or p.get("key")
            if v is None:
                note = (p.get("note") or "").strip()
                if note:
                    parts.append(f"{label}—（{note}）")
                else:
                    parts.append(f"{label}—")
            else:
                parts.append(f"{label}{v:g}{unit}")
        lines.append("探针：" + " · ".join(parts))
    else:
        lines.append("探针：（无）")

    bottles = result.get("bottlenecks") or []
    if bottles:
        lines.append("瓶颈：")
        for b in bottles:
            lines.append(f"  · [{b.get('severity', '?')}] {b.get('detail', b.get('key', ''))}")
    else:
        lines.append("瓶颈：无明显")

    recs = result.get("recommendations") or []
    if recs:
        lines.append("推荐：")
        for r in recs:
            target = r.get("scene") or r.get("action") or "保持现状"
            lines.append(f"  · [{r.get('key', '')}] {target}")
            if r.get("reason"):
                lines.append(f"    理由：{r['reason']}")
            if r.get("steps_desc"):
                lines.append(f"    步骤：{r['steps_desc']}")
    else:
        lines.append("推荐：无")

    return "\n".join(lines)
