"""每游戏深度配置（deep profile）——B 轮核心。

按可执行文件名绑定：电源 GUID+params、网络开关、网卡快照子集、前台窗口调度、
工作集清理、备注。存储：``%LOCALAPPDATA%\\烬工具箱\\game_profiles.json``
（jsonstore 原子写）。应用/还原委托既有原子模块，**不**新建平行实现。
"""
from __future__ import annotations

from ...core import paths
import os
from typing import TYPE_CHECKING, Any

from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.backup_store import load_backup, save_backup
from ...core.log import get_logger
from ...core.result import Result
from ..power.manager import activate_profile, set_active
from ..power.profiles import PROFILES

if TYPE_CHECKING:
    from ...core.multistep import MultiStepController

logger = get_logger()

_PROFILE_PATH = paths.app_data_path("game_profiles.json")
#: 进游戏前电源 GUID 记忆（进程退出时回切）；独立于 profile，避免污染深配置本体。
_SESSION_PATH = paths.app_data_path("game_session_state.json")

#: 可在 profile 中开关的网络项（与 optimizer.STATUS_FNS 键对齐）
NETWORK_KEYS = ("tcp", "afd", "ndis", "timed_wait", "windows")

#: 默认深 profile：进游戏时全量低延迟倾向
_DEFAULTS = {
    "notes": "",
    "power_plan": "",  # 内置方案名；空则走 power.guid / 不动电源
    "network": {k: True for k in NETWORK_KEYS},
    "win32_foreground": True,
    "clean_working_set": True,
    "adapter_opt": False,
}


def _normalize(profile: dict) -> dict:
    exe = str(profile.get("exe", "")).strip().lower()
    name = str(profile.get("name") or exe or "").strip()
    net = profile.get("network") or {}
    if not isinstance(net, dict):
        net = {}
    power = profile.get("power") or {}
    if not isinstance(power, dict):
        power = {}
    # 兼容扁平 power_plan 字段
    plan = str(power.get("plan") or profile.get("power_plan") or "")
    guid = str(power.get("guid") or "")
    params = power.get("params")
    if params is not None and not isinstance(params, dict):
        params = None
    scheme_snap = power.get("scheme_snapshot")
    if scheme_snap is not None and not isinstance(scheme_snap, dict):
        scheme_snap = None
    adapter_snap = profile.get("adapter_snapshot")
    if adapter_snap is not None and not isinstance(adapter_snap, dict):
        adapter_snap = None
    return {
        "exe": exe,
        "name": name or exe,
        "notes": str(profile.get("notes") or ""),
        "power": {
            "plan": plan,
            "guid": guid,
            "params": params,
            "scheme_snapshot": scheme_snap,
        },
        "network": {k: bool(net.get(k, _DEFAULTS["network"].get(k, False))) for k in NETWORK_KEYS},
        "win32_foreground": bool(profile.get("win32_foreground", True)),
        "win32_preset": str(profile.get("win32_preset") or ""),
        "sched_preset": str(profile.get("sched_preset") or "").strip(),
        "clean_working_set": bool(profile.get("clean_working_set", True)),
        "adapter_opt": bool(profile.get("adapter_opt", False)),
        "adapter_snapshot": adapter_snap,
    }


def load_profiles() -> list[dict]:
    """读游戏档案列表。走 jsonstore TTL 缓存（1.5s）。

    首页 gs 定时器 / watcher tick 会频繁 list_profiles；写路径
    ``save_profiles`` → ``save_backup`` → ``save_json_safe`` 会失效缓存。
    """
    from ...core.jsonstore import load_json_cached

    data = load_json_cached(_PROFILE_PATH, default={})
    items = data.get("profiles") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out = []
    for p in items:
        if isinstance(p, dict) and p.get("exe"):
            out.append(_normalize(p))
    return out


def save_profiles(profiles: list[dict]) -> bool:
    norm = [_normalize(p) for p in profiles if isinstance(p, dict) and p.get("exe")]
    by_exe = {p["exe"]: p for p in norm}
    return save_backup(
        _PROFILE_PATH,
        {"profiles": list(by_exe.values())},
        hard_fail=True,
    )


def _merge_profile_fill_only(prev: dict, raw: dict) -> dict:
    """ISS-033：把**原始** raw 的非空字段 fill-only 并入 prev，再 ``_normalize``。

    ⚠ **禁止先对 raw 调 ``_normalize`` 再合并**（2026-09-15 复审发现的回归）：
    ``_normalize`` 会把缺失的 ``network``/``power``/bool 填成非空默认值
    （network 全 True、power 变成带空串的 dict）——再走「非空才覆盖」时，
    「导入最小 profile」会把用户已抓取的深配置**整体抹掉**：
    电源 GUID+params 清空、网络项全被打开、win32/clean 被翻成 True。

    fill-only 口径（与 ``adapter_opt.merge_profile_snapshot`` 对齐）：
    * name/notes：仅在 prev 为空时补
    * 简单 bool：仅在 prev 缺失该键时补（绝不翻转已有 False）
    * network：仅补 prev 没有的键
    * power：仅当 prev 既无 plan 也无 guid 时才从 raw 填入
    * adapter_snapshot：仅当 prev 为空时补
    """
    merged = dict(prev)
    exe = str(raw.get("exe") or prev.get("exe") or "").strip().lower()

    for k in ("name", "notes", "win32_preset", "sched_preset"):
        if not merged.get(k) and raw.get(k):
            merged[k] = raw[k]

    for k in ("win32_foreground", "clean_working_set", "adapter_opt"):
        if k not in merged or merged.get(k) is None:
            if k in raw and raw.get(k) is not None:
                merged[k] = bool(raw[k])

    raw_net = raw.get("network") if isinstance(raw.get("network"), dict) else {}
    net = dict(merged.get("network") or {})
    if not net:
        for nk, nv in raw_net.items():
            if nk in NETWORK_KEYS and nv is not None:
                net[nk] = bool(nv)
    else:
        for nk, nv in raw_net.items():
            if nk in NETWORK_KEYS and nk not in net and nv is not None:
                net[nk] = bool(nv)
    if net:
        merged["network"] = net

    power = dict(merged.get("power") or {})
    if not power.get("plan") and not power.get("guid"):
        raw_power = raw.get("power") if isinstance(raw.get("power"), dict) else {}
        plan = str(raw_power.get("plan") or raw.get("power_plan") or "").strip()
        if plan:
            power["plan"] = plan
        guid = str(raw_power.get("guid") or "").strip()
        if guid:
            power["guid"] = guid
        params = raw_power.get("params")
        if isinstance(params, dict) and params:
            power["params"] = params
        snap = raw_power.get("scheme_snapshot")
        if isinstance(snap, dict) and snap:
            power["scheme_snapshot"] = snap
    if power:
        merged["power"] = power

    if not merged.get("adapter_snapshot"):
        adapter_snap = raw.get("adapter_snapshot")
        if isinstance(adapter_snap, dict) and adapter_snap:
            merged["adapter_snapshot"] = adapter_snap

    merged["exe"] = exe
    return _normalize(merged)


def upsert_profile(profile: dict, *, merge: bool = False) -> dict:
    """插入或按 exe 覆盖一条 profile。返回 ``{ok, msg, profile}``。

    ⚠ **ISS-033/P1（2026-09-14 修复；2026-09-15 修合并实现回归）**：
    ``merge=True`` 时与既有条目做 **fill-only 字段级合并**，而不是整体替换
    —— 批量导入 / 磁盘扫描这类"最小 profile"走此路径，避免把用户已抓取的
    深配置（``power`` / ``params`` / ``scheme_snapshot`` / ``adapter_snapshot``）
    静默抹掉。合并必须在**原始** profile 上做（见 :func:`_merge_profile_fill_only`），
    不能先把 raw ``_normalize`` 再按「非空覆盖」。
    """
    raw = profile if isinstance(profile, dict) else {}
    if merge:
        raw_exe = str(raw.get("exe", "")).strip().lower()
        prev = (
            next((x for x in load_profiles() if x["exe"] == raw_exe), None)
            if raw_exe
            else None
        )
        if prev:
            p = _merge_profile_fill_only(prev, raw)
        else:
            p = _normalize(raw)
    else:
        p = _normalize(raw)
    if not p["exe"]:
        return {"ok": False, "msg": "exe 不能为空"}
    profiles = [x for x in load_profiles() if x["exe"] != p["exe"]]
    profiles.append(p)
    profiles.sort(key=lambda x: x["name"].lower())
    if not save_profiles(profiles):
        return {"ok": False, "msg": "保存 profile 失败"}
    return {"ok": True, "msg": f"已保存「{p['name']}」的深度配置", "profile": p}


def remove_profile(exe: str) -> dict:
    exe = (exe or "").strip().lower()
    profiles = [x for x in load_profiles() if x["exe"] != exe]
    if not save_profiles(profiles):
        return {"ok": False, "msg": "保存失败"}
    return {"ok": True, "msg": f"已删除「{exe}」的配置"}


def get_profile(exe: str) -> dict | None:
    exe = (exe or "").strip().lower()
    for p in load_profiles():
        if p["exe"] == exe:
            return p
    return None


def _network_current() -> dict:
    """读取当前网络开关状态（只读；失败按 False）。"""
    from ..network.optimizer import STATUS_FNS

    out: dict[str, bool] = {}
    for key, fn in STATUS_FNS.items():
        try:
            out[key] = bool(fn())
        except Exception:  # noqa: BLE001
            out[key] = False
    return out


def capture_deep(
    *,
    exe: str,
    name: str = "",
    notes: str = "",
    power_plan: str = "",
    network: dict | None = None,
    adapter_opt: bool = False,
) -> dict:
    """从当前系统状态抓取深 profile（电源 GUID+params、TCP 快照、网卡子集、备注）。

    ``power_plan`` 传内置方案名则写入该方案的 GUID+params；否则尝试把当前活动
    方案 GUID 记下（不自动应用 params）。``network`` 省略时按当前状态勾选已开启项。
    """
    from ..power.lock import get_active_scheme, snapshot_scheme
    from ..power.powercfg import get_active_guid

    net = dict(network) if isinstance(network, dict) else _network_current()
    power: dict[str, Any] = {"plan": "", "guid": "", "params": None, "scheme_snapshot": None}
    if power_plan and power_plan in PROFILES:
        cfg = PROFILES[power_plan]
        power["plan"] = power_plan
        # 预写 params，apply 时仍走 activate_profile（幂等 ensure_scheme）
        power["params"] = {k: cfg[k] for k in cfg if k not in ("desc", "src")}
    else:
        guid = ""
        try:
            guid = get_active_guid() or get_active_scheme()
        except Exception as exc:  # noqa: BLE001
            logger.debug("capture active guid failed: %s", exc)
        if guid:
            power["guid"] = guid
            try:
                power["scheme_snapshot"] = snapshot_scheme(guid)
            except Exception as exc:  # noqa: BLE001
                logger.debug("capture scheme snapshot failed: %s", exc)

    adapter_snapshot = None
    if adapter_opt:
        try:
            from ...core.jsonstore import load_json
            from ..network.adapter_opt import _SNAPSHOT_PATH

            data = load_json(_SNAPSHOT_PATH, default=None)
            if isinstance(data, dict):
                # 子集：只保留前 4 块网卡（避免 profile 过大）
                adapter_snapshot = {k: data[k] for k in list(data)[:4]}
        except Exception as exc:  # noqa: BLE001
            logger.debug("capture adapter snapshot failed: %s", exc)

    return _normalize(
        {
            "exe": exe,
            "name": name or os.path.splitext(os.path.basename(exe))[0],
            "notes": notes,
            "power": power,
            "network": net,
            "adapter_opt": adapter_opt,
            "adapter_snapshot": adapter_snapshot,
            "win32_foreground": True,
            "clean_working_set": True,
        }
    )


#: Windows **内置电源方案**的真实 GUID（按名字索引，中英文都收）。
#:
#: 为什么要这张表（2026-10-03 实测）：`powercfg /list` 对内置方案只暴露**符号
#: GUID**（平衡 = 33333333-3333-…），而 `/setactive` **不接受符号 GUID**（实测
#: 激活失败）；注册表 ``PowerSettings\*\Alias`` 里也没有"符号→真实"的映射
#: （实测 0 条）。真实 GUID 在各 Windows 版本上是固定的，故只能按名字对照
#: ——这也是 libpowertux 等第三方工具的通行做法。
#:
#: 匹配时大小写与首尾空白不敏感；查不到就落回原来的报错路径，不猜。
_BUILTIN_SCHEME_GUIDS = {
    "平衡": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "节能": "a1841308-3541-4fab-bc81-f71556f20b4a",
    "powersaver": "a1841308-3541-4fab-bc81-f71556f20b4a",
    "power saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
    "高性能": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    "high performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    "卓越性能": "e9a42b02-d5df-448d-aa00-03f14749eb61",
    "ultimate performance": "e9a42b02-d5df-448d-aa00-03f14749eb61",
}


def _builtin_scheme_guid(name: str) -> str | None:
    """内置方案名 → 真实 GUID；不是内置方案则返回 None。"""
    return _BUILTIN_SCHEME_GUIDS.get(str(name or "").strip().lower())


def apply_profile(
    profile: dict,
    *,
    dry_run: bool = False,
    ctrl: "MultiStepController | None" = None,
) -> dict:
    """按深度 profile 应用电源/网络/调度/清理。

    每步失败不中断后续；返回 ``{ok, msg, steps: [(name, detail)]}``。
    ``dry_run=True`` 只记录将执行什么，不改系统（用于预览）。
    ``ctrl``：可选多步进度控制器（worker 线程 emit）。
    步骤执行统一走 :func:`core.multistep.run_steps_blocking`（ctrl 为 None 时用哑控制器）。
    """
    from ...core.multistep import MultiStepController, run_steps_blocking
    from ..network import optimizer
    from ..tweaks import cleanup, win32sched

    p = _normalize(profile)
    power = p.get("power") or {}
    plan = power.get("plan") or ""
    guid = power.get("guid") or ""
    params = power.get("params")
    scheme_snap = power.get("scheme_snapshot")
    adapter_snap = p.get("adapter_snapshot")

    # 应用前记下当前活动方案/网络项，供进程退出时回切（不写入 profile 本体）
    if (plan or guid) and not dry_run:
        try:
            from ..power.powercfg import get_active_guid

            before = get_active_guid()
            if before:
                remember_power_before(p["exe"], before)
        except Exception as exc:  # noqa: BLE001
            logger.debug("remember power before failed: %s", exc)

    net = p.get("network") or {}
    net_keys = [k for k in NETWORK_KEYS if net.get(k)]
    if net_keys and not dry_run:
        try:
            remember_network_before(p["exe"], net_keys)
        except Exception as exc:  # noqa: BLE001
            logger.debug("remember network before failed: %s", exc)

    plan_steps: list[tuple[str, object]] = []

    if plan:
        def _do_plan(_plan=plan):
            """按名字激活电源方案：**先认系统里已有的**，再退回本工具预设（ISS-066/P2）。

            原实现只查本工具的 ``PROFILES``，于是 profile 填「平衡」「高性能」这类
            **系统自带方案**时报"未知内置方案"——用户明明在系统里看得到那个方案，
            却无法把游戏配置指向它。判据按顺序：
            ① ``powercfg.list_schemes()`` 里按名字（大小写/空白不敏感）命中 ⇒ 直接激活；
            ② 否则走本工具 ``PROFILES`` 的参数化建模（保持既有行为与命名"游戏-X"）；
            ③ 两条都没命中才报错，并把可选项说清楚。
            """
            try:
                from ..power.powercfg import list_schemes

                for item in list_schemes() or []:
                    name = str(item.get("name") or "").strip()
                    if name.lower() == str(_plan).strip().lower():
                        g = item.get("guid")
                        # 内置方案在 /list 里是符号 GUID（3333…），必须换成真实
                        # GUID 才能激活；换不到就如实说"内置方案无法激活"。
                        real = _builtin_scheme_guid(name)
                        if real:
                            g = real
                        elif str(g or "").startswith("33333333"):
                            return Result.failure(
                                f"「{name}」是系统内置方案，其真实 GUID 本机查不到，"
                                f"无法直接激活（请改用导入 .pow 或本工具预设）").as_dict()
                        okk = bool(g) and set_active(g)
                        if okk:
                            return Result(ok=True,
                                          msg=f"已激活系统电源方案「{name}」").as_dict()
                        # 失败原因要说清：实测本机报的是「存在多个组策略覆盖设置」，
                        # 即企业/组织 GPO 锁了电源方案 —— 这不是代码或权限问题，
                        # 换个方案能不能切取决于策略，改本工具无济于事。
                        return Result.failure(
                            f"激活系统方案「{name}」失败；"
                            f"若本机有组策略/域策略锁定电源方案，Windows 会直接拒绝"
                            f"（错误原文含「组策略覆盖设置」），此时本工具无法绕过").as_dict()
            except Exception as exc:  # noqa: BLE001 - 查不到就退回预设，不阻断
                logger.debug("list_schemes failed: %s", exc)
            cfg = PROFILES.get(_plan)
            if not cfg:
                return {"ok": False,
                        "msg": f"未知方案：{_plan}（系统里没有同名方案，本工具预设里也没有）"}
            g = activate_profile(f"游戏-{_plan}", cfg.get("desc", ""), cfg)
            return {"ok": bool(g), "msg": f"已激活电源方案 {_plan}" if g else "电源激活失败"}

        plan_steps.append((f"电源·{plan}", _do_plan))
    elif guid:
        def _do_guid(_guid=guid, _params=params, _snap=scheme_snap):
            if _params:
                from ..power.manager import apply_params

                if not apply_params(_guid, _params):
                    return {"ok": False, "msg": "写入方案参数失败"}
            if not set_active(_guid):
                return {"ok": False, "msg": f"激活 {_guid[:8]}… 失败"}
            # 真消费 scheme_snapshot：回写捕获时的 AC/DC 值，避免「只存不用」
            if isinstance(_snap, dict) and _snap:
                try:
                    from ..power.lock import apply_snapshot

                    n = apply_snapshot(_guid, _snap)
                    return {
                        "ok": True,
                        "msg": f"已激活电源方案 {_guid[:8]}…（校正 {n} 项漂移）",
                    }
                except Exception as exc:  # noqa: BLE001
                    logger.warning("apply scheme_snapshot failed: %s", exc)
                    return {
                        "ok": True,
                        "msg": f"已激活电源方案 {_guid[:8]}…（快照回写失败：{exc}）",
                    }
            return {"ok": True, "msg": f"已激活电源方案 {_guid[:8]}…"}

        plan_steps.append((f"电源·{guid[:8]}…", _do_guid))

    if p.get("win32_foreground"):
        preset = p.get("win32_preset") or win32sched.PRESET_FOREGROUND
        plan_steps.append((f"Win32·{preset}", lambda: win32sched.apply_preset(preset)))

    def _net_step(label: str, fn):
        """网络项步骤工厂：**msg 必须跟随真实 ok**，禁止硬编码「已应用」（ISS-021/P1）。

        回归背景：原实现把 msg 硬编码为「已应用 / 已设置」，而 `run_steps_blocking`
        的结果展示取的是 `r["msg"]` —— 于是底层 tweak 返回 False（**失败**）时，
        用户看到的仍是「TCP 调优已应用」，与 `ok=False` 自相矛盾
        （与 ISS-004「未落盘却报成功」同型的假成功）。
        同时异常不再静默吞掉：如实返回 `ok=False` + 原因。
        """

        def _run():
            try:
                okk = bool(fn())
            except Exception as exc:  # noqa: BLE001 - 单项失败不中断整轮，但必须如实报失败
                logger.warning("%s 执行失败：%s", label, exc)
                return {"ok": False, "msg": f"{label}失败：{exc}"}
            return {"ok": okk, "msg": f"{label}已应用" if okk else f"{label}应用失败"}

        return _run

    if net.get("tcp"):
        plan_steps.append(("TCP 低延迟", _net_step("TCP 低延迟", lambda: optimizer.tcp_tweak(True))))
    if net.get("afd"):
        plan_steps.append(("AFD 缓冲", _net_step("AFD 缓冲", lambda: optimizer.afd_tweak(True))))
    if net.get("ndis"):
        plan_steps.append(("NDIS", _net_step("NDIS", lambda: optimizer.ndis_tweak(True))))
    if net.get("timed_wait"):
        plan_steps.append(("TcpTimedWaitDelay",
                           _net_step("TcpTimedWaitDelay",
                                     lambda: optimizer.tcp_timed_wait_delay(True))))
    if net.get("windows"):
        plan_steps.append(("Tcpip 窗口",
                           _net_step("Tcpip 窗口", lambda: optimizer.tcp_windows_at_tcpip(True))))

    if p.get("adapter_opt"):
        from ..network import adapter_opt

        def _do_adapter(_snap=adapter_snap, _exe=p["exe"]):
            # 真消费 profile 内网卡快照：先并入全局快照（仅当全局尚无该卡时），
            # 再走既有 apply_adapter_optimize（内部按全局快照记录原值）。
            if isinstance(_snap, dict) and _snap:
                try:
                    adapter_opt.merge_profile_snapshot(_snap)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("merge adapter_snapshot failed: %s", exc)
            result = adapter_opt.apply_adapter_optimize()
            # 记住本会话实际优化过的网卡名（adapter_snapshot_keys）：全局快照共享，
            # 退出时只还原这些卡，避免误伤其它游戏/用户手动优化的网卡。
            if not dry_run:
                applied = list(result.get("applied") or []) if isinstance(result, dict) else []
                if applied:
                    try:
                        remember_adapter_before(_exe, applied)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("remember adapter before failed: %s", exc)
            return result

        plan_steps.append(("网卡优化", _do_adapter))

    if p.get("clean_working_set"):
        def _trim():
            trimmed, skipped = cleanup.trim_working_sets(deep=False)
            return {"ok": True, "msg": f"已收缩 {trimmed} 个进程工作集（跳过 {skipped}）"}

        plan_steps.append(("收缩工作集", _trim))

    sched_preset = str(p.get("sched_preset") or "").strip()
    if sched_preset:
        plan_steps.append((
            f"CoreX 调度（{sched_preset}）",
            lambda _exe=p["exe"], _sp=sched_preset: apply_sched_for_exe(_exe, _sp),
        ))

    if dry_run:
        steps = [(title, "预览（未执行）") for title, _ in plan_steps]
        msg = "；".join(f"{n}：{s}" for n, s in steps) if steps else "profile 无可执行步骤"
        return {"ok": True, "msg": msg, "steps": steps, "dry_run": True}

    use_ctrl = ctrl if ctrl is not None else MultiStepController()
    results = run_steps_blocking(plan_steps, use_ctrl)
    steps = [
        (title, r.get("msg", "完成" if r.get("ok", True) else "失败"))
        for title, r in results
    ]
    oks = [bool(r.get("ok", True)) for _, r in results]
    ok = all(oks) if oks else True
    msg = "；".join(f"{n}：{s}" for n, s in steps) if steps else "profile 无可执行步骤"
    # ISS-067/P2：步骤是顺序执行、单项失败不中断（这是既有交互，不改成原子回滚），
    # 但**必须把"哪些生效了、哪些没有"说清楚** —— 否则用户只看到"失败"，
    # 不知道系统已经被改了一半（实测：电源步骤失败后 Win32 仍被应用）。
    applied = [t for t, r in results if r.get("ok", True)]
    failed = [t for t, r in results if not r.get("ok", True)]
    partial = bool(failed) and bool(applied)
    if partial:
        msg += (f"｜**部分生效**：{len(applied)} 项已生效，{len(failed)} 项未生效"
                f"（{'、'.join(failed)}）；已生效的项不会因整体失败而自动撤销")
    # T91：变更审计埋点（尽力而为）
    if not dry_run:
        try:
            from ..audit.engine import log_change

            log_change("gamesession", "apply", f"{p['exe']}: {msg}", ok)
        except Exception as exc:
            logger.warning("gamesession apply 审计记录失败: %s", exc)
    return {"ok": ok, "msg": msg, "steps": steps, "dry_run": False,
            "applied": applied, "failed": failed, "partial": partial}


def import_from_disk_scan(candidates: list[str]) -> dict:
    """把用户提供的 exe 名批量建成最小 profile（仅 exe+name）。"""
    n = 0
    for c in candidates:
        exe = os.path.basename(c).strip().lower()
        if not exe.endswith(".exe"):
            continue
        name = os.path.splitext(exe)[0]
        # ISS-033：merge=True —— 导入只补最小字段，绝不覆盖已抓取的深配置
        r = upsert_profile({"exe": exe, "name": name, "clean_working_set": True}, merge=True)
        if r.get("ok"):
            n += 1
    return {"ok": True, "msg": f"已导入 {n} 个游戏的最小配置（可再编辑电源/网络）"}


# ---------------------------------------------------------------------------
# 进游戏前状态记忆 / 退出回切（电源 + 可选网络）
# ---------------------------------------------------------------------------

def _load_session_raw() -> dict:
    data = load_backup(_SESSION_PATH, default={})
    if not isinstance(data, dict):
        return {"power_before": {}, "network_before": {}, "adapter_before": {}, "sched_before": {}}
    # 兼容旧文件：只有 power_before 顶层，或直接就是 power map
    if any(k in data for k in ("power_before", "network_before", "adapter_before", "sched_before")):
        power = data.get("power_before") if isinstance(data.get("power_before"), dict) else {}
        net = data.get("network_before") if isinstance(data.get("network_before"), dict) else {}
        adapter = data.get("adapter_before") if isinstance(data.get("adapter_before"), dict) else {}
        sched = data.get("sched_before") if isinstance(data.get("sched_before"), dict) else {}
        return {"power_before": power, "network_before": net, "adapter_before": adapter, "sched_before": sched}
    return {"power_before": dict(data), "network_before": {}, "adapter_before": {}, "sched_before": {}}


def _save_session_raw(power_before: dict, network_before: dict,
                      adapter_before: dict | None = None,
                      sched_before: dict | None = None) -> bool:
    """落盘会话 before 记录。

    ``adapter_before`` / ``sched_before`` 为 ``None`` 时从磁盘保留既有记录，
    避免旧调用方只关心电源/网络时顺手抹掉它们。
    """
    cur = None
    if adapter_before is None or sched_before is None:
        try:
            cur = load_backup(_SESSION_PATH, default={})
        except Exception:  # noqa: BLE001
            cur = {}
    if adapter_before is None:
        adapter_before = cur["adapter_before"] if isinstance(cur, dict) and isinstance(cur.get("adapter_before"), dict) else {}
    if sched_before is None:
        sched_before = cur["sched_before"] if isinstance(cur, dict) and isinstance(cur.get("sched_before"), dict) else {}
    return save_backup(
        _SESSION_PATH,
        {
            "power_before": power_before,
            "network_before": network_before,
            "adapter_before": adapter_before if isinstance(adapter_before, dict) else {},
            "sched_before": sched_before if isinstance(sched_before, dict) else {},
        },
        hard_fail=True,
    )


def _load_session() -> dict:
    """电源 before map（兼容旧调用方）。"""
    return _load_session_raw().get("power_before") or {}


def remember_power_before(exe: str, guid: str) -> None:
    """记录应用深配置前的活动电源 GUID（按 exe）。

    ⚠ **幂等保护（2026-09-14，ISS-020/P0）：仅在该 exe 尚无记录时写入，绝不覆盖。**

    回归背景：`apply_profile` 每次执行都会把「当前活动 GUID」记为 `power_before`。
    若**工具重启、或 watcher 在游戏仍在运行时重跑 `apply_profile`**，
    此刻「当前活动 GUID」**已经是上一次的游戏计划**，无条件赋值就会把
    游戏计划当成「用户的原始计划」写进 `power_before` ——
    后果是**用户原本的电源计划被永久覆盖、退出时再也回不去**（不可逆）。

    所以：已有记录时保持原值不动 —— **首次记录才是真正的原始值**。
    """
    exe = (exe or "").strip().lower()
    guid = (guid or "").strip()
    if not exe or not guid:
        return
    sess = _load_session_raw()
    if sess["power_before"].get(exe):
        # 已有记录 ⇒ 该 exe 正处于「已应用游戏计划」状态，
        # 此刻的活动 GUID 不是用户原值，绝不能覆盖。
        logger.debug("power_before 已有记录，保持原值不覆盖：exe=%s", exe)
        return
    sess["power_before"][exe] = guid
    try:
        _save_session_raw(sess["power_before"], sess["network_before"])
    except OSError as exc:
        logger.warning("remember_power_before save failed: %s", exc)


def pop_power_before(exe: str) -> str | None:
    """取出并清除某 exe 的进游戏前电源 GUID。"""
    exe = (exe or "").strip().lower()
    sess = _load_session_raw()
    guid = sess["power_before"].pop(exe, None)
    try:
        _save_session_raw(sess["power_before"], sess["network_before"])
    except OSError as exc:
        logger.warning("pop_power_before save failed: %s", exc)
    return guid if isinstance(guid, str) and guid else None


def restore_power_to_before(exe: str, *, dry_run: bool = False) -> dict:
    """游戏退出后把电源切回进游戏前的 GUID。

    无记忆或与当前活动方案相同则 noop；返回 ``{ok, msg, noop}``。

    ⚠ **ISS-026/P0（2026-09-14 修复）：必须「先写成功、再消费记录」。**

    回归背景：原实现第一步就 `pop_power_before()` **清盘**、再写系统，
    而本函数**没有 `is_admin()` 校验** —— 非管理员下 `set_active` 必然失败，
    于是「记录已消失 + 回切未生效」。下次进游戏便会把**游戏方案**记成新原值，
    使 ISS-020 的幂等保护**失效**，用户原电源计划**永久不可还原**。
    且本函数由 `core/app.py`（退出清理）与 `main.py`（启动对账）**无条件**触发，
    该路径会**稳定命中**。

    修复：① 只读 peek 不删除；② **写成功后才 pop**；
    ③ 缺权限或写失败时**保留记录并明确报失败**，绝不吞掉恢复路径。
    """
    key = (exe or "").strip().lower()
    sess = _load_session_raw()
    before = sess["power_before"].get(key)
    if not before:
        return {"ok": True, "msg": "无进游戏前电源记录，跳过", "noop": True}
    try:
        from ..power.powercfg import get_active_guid

        cur = get_active_guid() or ""
    except Exception:  # noqa: BLE001
        cur = ""
    if cur and cur.lower() == before.lower():
        # 已是目标方案：记录已完成使命，可安全消费
        if not dry_run:
            pop_power_before(exe)
        return {"ok": True, "msg": "电源已是进游戏前方案，无需回切", "noop": True}
    if dry_run:
        return {"ok": True, "msg": f"预览：将回切电源至 {before[:8]}…", "noop": False}

    # 铁律：系统级写操作必须先校验管理员权限
    # （缺权限时 set_active 必然失败 —— 此时**绝不能**消费记录）
    from ...core.admin import is_admin

    if not is_admin():
        return {
            "ok": False,
            "msg": f"回切电源需要管理员权限；已**保留**记录（{before[:8]}…）待下次回切",
            "noop": False,
        }
    if not set_active(before):
        # 写入失败：保留记录，下次仍有机会回切
        try:
            from ..audit.engine import log_change

            log_change("gamesession", "restore_power", f"{exe}: 回切失败，保留记录", False)
        except Exception as exc:
            logger.warning("gamesession restore_power 失败审计记录失败: %s", exc)
        return {
            "ok": False,
            "msg": f"回切电源 {before[:8]}… 失败（已**保留**记录，下次仍会尝试）",
            "noop": False,
        }
    # 只有真正写成功，才消费记录
    pop_power_before(exe)
    try:
        from ..audit.engine import log_change

        log_change("gamesession", "restore_power", f"{exe}: 已回切 {before[:8]}…", True)
    except Exception as exc:
        logger.warning("gamesession restore_power 成功审计记录失败: %s", exc)
    return {"ok": True, "msg": f"已回切电源至 {before[:8]}…", "noop": False}


#: key → 关闭用的 optimizer 函数名（与 NETWORK_KEYS 对应）
_NET_DISABLE_FN = {
    "tcp": "tcp_tweak",
    "afd": "afd_tweak",
    "ndis": "ndis_tweak",
    "timed_wait": "tcp_timed_wait_delay",
    "windows": "tcp_windows_at_tcpip",
}


def remember_network_before(exe: str, keys: list[str]) -> None:
    """记录 profile 将启用、且当前为关的网络项（退出时只需关掉这些）。"""
    exe = (exe or "").strip().lower()
    if not exe:
        return
    current = _network_current()
    snap = {k: bool(current.get(k)) for k in keys if k in _NET_DISABLE_FN}
    if not snap:
        return
    sess = _load_session_raw()
    if exe in sess["network_before"]:
        # 与 remember_power_before 同因（ISS-020/P0）：已有记录说明该 exe 正处于
        # 「已应用游戏网络配置」状态，此刻读到的网络状态不是用户原值，
        # 覆盖会导致退出时无法回切（残留开启的 TCP/AFD/NDIS 等项）。
        logger.debug("network_before 已有记录，保持原值不覆盖：exe=%s", exe)
        return
    sess["network_before"][exe] = snap
    try:
        _save_session_raw(sess["power_before"], sess["network_before"])
    except OSError as exc:
        logger.warning("remember_network_before save failed: %s", exc)


def pop_network_before(exe: str) -> dict:
    exe = (exe or "").strip().lower()
    sess = _load_session_raw()
    snap = sess["network_before"].pop(exe, None)
    try:
        _save_session_raw(sess["power_before"], sess["network_before"])
    except OSError as exc:
        logger.warning("pop_network_before save failed: %s", exc)
    return snap if isinstance(snap, dict) else {}


def restore_network_to_before(exe: str, *, dry_run: bool = False) -> dict:
    """游戏退出后关闭「进游戏前为关、却被 profile 打开」的网络项。

    进游戏前已是开的项**不关**（避免误伤用户常驻优化）。
    """
    from ..network import optimizer

    # ⚠ ISS-026/P0：与 restore_power_to_before 同因 —— 必须「先写成功、再消费记录」。
    # 原实现先 pop 清盘，失败时记录已消失 → 下次把「已开启」记成原值，回切路径永久丢失。
    key_name = (exe or "").strip().lower()
    sess = _load_session_raw()
    snap = sess["network_before"].get(key_name) or {}
    if not snap:
        return {"ok": True, "msg": "无进游戏前网络记录，跳过", "noop": True}
    to_off = [k for k, was in snap.items() if not was and k in _NET_DISABLE_FN]
    if not to_off:
        # 记录已完成使命，可安全消费
        if not dry_run:
            pop_network_before(exe)
        return {"ok": True, "msg": "网络项进游戏前已开启，无需回切", "noop": True}
    if dry_run:
        return {"ok": True, "msg": f"预览：将关闭 {','.join(to_off)}", "noop": False}

    # 铁律：网络优化写 HKLM，非管理员必然失败 —— 此时绝不能消费记录
    from ...core.admin import is_admin

    if not is_admin():
        return {
            "ok": False,
            "msg": f"回切网络项需要管理员权限；已**保留**记录（{','.join(to_off)}）待下次回切",
            "noop": False,
        }

    failed: list[str] = []
    for key in to_off:
        fn = getattr(optimizer, _NET_DISABLE_FN[key], None)
        try:
            ok = bool(fn(False)) if fn else False
        except Exception as exc:  # noqa: BLE001
            logger.warning("restore network %s failed: %s", key, exc)
            ok = False
        if not ok:
            failed.append(key)
    if failed:
        # 部分/全部失败：保留记录，下次仍会重试（绝不因失败而丢掉恢复路径）
        done = [k for k in to_off if k not in failed]
        return {
            "ok": False,
            "msg": (f"已关闭 {'、'.join(done) if done else '（无）'}；"
                    f"失败 {','.join(failed)}（已**保留**记录，下次仍会尝试）"),
            "noop": False,
        }
    # 只有全部成功，才消费记录
    pop_network_before(exe)
    return {"ok": True, "msg": f"已关闭进游戏时开启的网络项：{','.join(to_off)}", "noop": False}


def remember_adapter_before(exe: str, names: list[str]) -> None:
    """记录本次 apply 实际优化过的网卡名（退出时仅还原这些）。

    ⚠ **幂等（ISS-020 同型）**：已有记录时不覆盖 —— 重跑 apply 时全局快照
    可能已含「已优化值」，覆盖会把本会话的还原范围写坏。
    """
    exe = (exe or "").strip().lower()
    names = [str(n) for n in (names or []) if n]
    if not exe or not names:
        return
    sess = _load_session_raw()
    prev = dict(sess.get("adapter_before") or {})
    if prev.get(exe):
        logger.debug("adapter_before 已有记录，保持原值不覆盖：exe=%s", exe)
        return
    prev[exe] = names
    try:
        _save_session_raw(sess.get("power_before") or {},
                          sess.get("network_before") or {}, prev)
    except OSError as exc:
        logger.warning("remember_adapter_before save failed: %s", exc)


def pop_adapter_before(exe: str) -> list[str]:
    """取出并清除某 exe 的网卡优化会话记录（网卡名列表）。"""
    exe = (exe or "").strip().lower()
    sess = _load_session_raw()
    adapter = dict(sess.get("adapter_before") or {})
    names = adapter.pop(exe, None)
    try:
        _save_session_raw(sess.get("power_before") or {},
                          sess.get("network_before") or {}, adapter)
    except OSError as exc:
        logger.warning("pop_adapter_before save failed: %s", exc)
    return list(names) if isinstance(names, list) else []


def restore_adapter_to_before(exe: str, *, dry_run: bool = False) -> dict:
    """游戏退出后还原「本会话 apply 过 adapter_opt」的网卡高级属性。

    只还原会话记录里的网卡名（``adapter_before[exe]`` = adapter_snapshot_keys），
    不动全局 ``_SNAPSHOT_PATH`` 中的其它卡 —— 全局快照是共享的，整包还原会
    误伤其它游戏或用户手动优化过的网卡。

    ⚠ **ISS-026/P0 同型：先写成功再消费记录；失败保留。**
    """
    key = (exe or "").strip().lower()
    sess = _load_session_raw()
    table = sess.get("adapter_before") if isinstance(sess.get("adapter_before"), dict) else {}
    targets = table.get(key) if isinstance(table, dict) else None
    if not targets:
        return {"ok": True, "msg": "无进游戏前网卡优化记录，跳过", "noop": True}
    if dry_run:
        return {"ok": True, "msg": f"预览：将还原网卡 {','.join(targets)}", "noop": False}

    from ...core.admin import is_admin

    if not is_admin():
        return {
            "ok": False,
            "msg": (f"回切网卡高级属性需要管理员权限；"
                    f"已**保留**记录（{','.join(targets)}）待下次回切"),
            "noop": False,
        }

    from ..network import adapter_opt

    restored: list[str] = []
    failed: list[str] = []
    for name in targets:
        try:
            r = adapter_opt.restore_adapter_optimize(name)
            if isinstance(r, dict) and (r.get("ok") or name in (r.get("restored") or [])):
                restored.append(name)
            else:
                failed.append(name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("restore adapter %s failed: %s", name, exc)
            failed.append(name)

    if failed:
        return {
            "ok": False,
            "msg": (f"已还原网卡 {'、'.join(restored) if restored else '（无）'}；"
                    f"失败 {','.join(failed)}（已**保留**记录，下次仍会尝试）"),
            "noop": False,
        }
    pop_adapter_before(exe)
    return {"ok": True, "msg": f"已还原进游戏时优化的网卡：{','.join(restored)}", "noop": False}


def remember_sched_before(exe: str, pids: list[int]) -> bool:
    """记录本会话为 ``exe`` 施加过 CoreX 调度的 pid 列表（仅首次记录）。"""
    exe_l = (exe or "").strip().lower()
    clean_pids = [int(p) for p in (pids or []) if isinstance(p, int) and p > 4]
    if not exe_l or not clean_pids:
        return True
    sess = _load_session_raw()
    sb = dict(sess.get("sched_before") or {})
    if exe_l not in sb or not sb[exe_l]:
        sb[exe_l] = clean_pids
        return _save_session_raw(
            sess["power_before"],
            sess["network_before"],
            sess["adapter_before"],
            sb,
        )
    return True


def pop_sched_before(exe: str) -> list[int] | None:
    exe_l = (exe or "").strip().lower()
    sess = _load_session_raw()
    sb = dict(sess.get("sched_before") or {})
    val = sb.pop(exe_l, None)
    if val is not None:
        _save_session_raw(
            sess["power_before"],
            sess["network_before"],
            sess["adapter_before"],
            sb,
        )
    return val if isinstance(val, list) else None


def apply_sched_for_exe(exe: str, preset_name: str) -> dict:
    """按 CoreX 调度预设 ``preset_name`` 为当前运行的 ``exe`` 进程施加调度并记录回切凭据。"""
    exe_l = (exe or "").strip().lower()
    if not exe_l or not preset_name:
        return Result(ok=True, noop=True, msg="未指定目标进程或调度预设").as_dict()
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()

    from ..sched import engine as sched_engine, enforce as sched_enforce, presets as sched_presets

    if exe_l in sched_enforce.PROTECTED:
        return Result(ok=False, msg=f"受保护系统进程 {exe_l} 禁止自动调度").as_dict()

    threads = sched_engine.cpu_threads()
    resolved = sched_presets.resolve(preset_name, threads)
    if not resolved.get("ok"):
        return Result(ok=False, msg=str(resolved.get("msg") or f"调度预设 {preset_name} 不可用")).as_dict()

    logicals = resolved.get("logicals") or []
    procs = sched_engine.list_processes()
    targets = [
        int(pr["pid"])
        for pr in procs
        if str(pr.get("name") or "").strip().lower() == exe_l and int(pr.get("pid") or 0) > 4
    ]
    if not targets:
        return Result(ok=True, noop=True, msg=f"进程 {exe_l} 当前未运行，跳过 CoreX 调度").as_dict()

    applied_pids: list[int] = []
    errors: list[str] = []
    for pid in targets:
        r = sched_engine.apply(
            pid,
            logicals=logicals,
            priority=resolved.get("priority"),
            io=resolved.get("io"),
            memory=resolved.get("memory"),
        )
        if r.get("ok"):
            applied_pids.append(pid)
        else:
            errors.append(f"PID {pid}: {r.get('msg', '失败')}")

    if applied_pids:
        remember_sched_before(exe_l, applied_pids)

    if errors and not applied_pids:
        return Result(ok=False, msg="；".join(errors)).as_dict()
    if errors:
        return Result(
            ok=False,
            msg=f"CoreX 调度部分生效（{len(applied_pids)}/{len(targets)}）：" + "；".join(errors),
        ).as_dict()
    return Result(
        ok=True,
        msg=f"已对 {exe_l}（{len(applied_pids)} 个进程）应用调度方案「{preset_name}」",
    ).as_dict()


def restore_sched_to_before(exe: str) -> dict:
    """按会话记录回切 ``exe`` 的 CoreX 进程调度（进程已退出或无快照时安全收口）。"""
    exe_l = (exe or "").strip().lower()
    sess = _load_session_raw()
    pids = (sess.get("sched_before") or {}).get(exe_l)
    if not isinstance(pids, list) or not pids:
        return Result(ok=True, noop=True, msg="无 CoreX 调度会话记录，无需回切").as_dict()
    if not is_admin():
        return Result(ok=False, msg=f"{NEED_ADMIN_MSG}（保留 CoreX 调度恢复记录）").as_dict()

    from ..sched import engine as sched_engine

    sched_engine.prune_dead()
    failed: list[str] = []
    restored = 0
    for pid in pids:
        try:
            pid_i = int(pid)
        except (TypeError, ValueError):
            continue
        if not sched_engine.saved(pid_i):
            continue
        r = sched_engine.restore(pid_i)
        if r.get("ok"):
            restored += 1
        else:
            failed.append(f"PID {pid_i}: {r.get('msg', '回切失败')}")

    if failed:
        return Result(
            ok=False,
            msg="CoreX 调度回切部分失败（已保留记录）：" + "；".join(failed),
        ).as_dict()

    pop_sched_before(exe_l)
    return Result(
        ok=True,
        msg=f"已回切 {exe_l} 的 CoreX 进程调度（{restored} 个进程）" if restored else f"{exe_l} 已退出，CoreX 调度记录已清理",
    ).as_dict()


def list_session_exes() -> list[str]:
    """会话文件里仍有 before 记录的 exe（电源 / 网络 / 网卡 / CoreX 调度任一）。"""
    sess = _load_session_raw()
    return sorted(
        set(sess.get("power_before") or {})
        | set(sess.get("network_before") or {})
        | set(sess.get("adapter_before") or {})
        | set(sess.get("sched_before") or {})
    )


def restore_all_sessions(*, only_if_game_not_running: bool = False) -> dict:
    """按会话记录批量回切（ISS-022）。

    * 退出清理：``only_if_game_not_running=True``（ISS-034 口径）—— 游戏仍在跑
      则跳过该会话、不留也不打断优化；记录留待下次启动对账继续处理。
    * 启动对账：``only_if_game_not_running=True`` —— 仅游戏已不在运行时回切，
      防崩溃残留；游戏仍在跑则保持优化。
    * ``only_if_game_not_running=False``：无条件回切（仅测试 / 特殊场景）。

    覆盖电源 + 网络项 + 网卡高级属性（仅本会话优化过的网卡）+ CoreX 进程调度。

    返回 ``{ok, msg, details: [(exe, detail)]}``。
    """
    from .watcher import running_exes

    live = running_exes() if only_if_game_not_running else set()
    details: list[tuple[str, str]] = []
    ok_all = True
    touched = 0
    for exe in list_session_exes():
        if only_if_game_not_running and exe in live:
            continue
        pr = restore_power_to_before(exe)
        nr = restore_network_to_before(exe)
        ar = restore_adapter_to_before(exe)
        sr = restore_sched_to_before(exe)
        joined = "；".join(
            m for m in (pr.get("msg", ""), nr.get("msg", ""), ar.get("msg", ""), sr.get("msg", "")) if m
        )
        details.append((exe, joined))
        if not (pr.get("ok") and nr.get("ok") and ar.get("ok") and sr.get("ok")):
            ok_all = False
        if not (pr.get("noop") and nr.get("noop") and ar.get("noop") and sr.get("noop")):
            touched += 1
    if not details:
        return {"ok": True, "msg": "无 gamesession 会话记录，无需回切", "details": []}
    msg = f"已处理 {len(details)} 条会话" + (f"，回切 {touched} 条" if touched else "")
    try:
        from ..audit.engine import log_change

        log_change("gamesession", "restore_all_sessions", msg, ok_all)
    except Exception as exc:
        logger.warning("gamesession restore_all_sessions 审计记录失败: %s", exc)
    return {"ok": ok_all, "msg": msg, "details": details}
