"""场景化一键档（T90）。

复用既有原子能力组合场景步骤，**不改原子行为**：

* **电竞档**：游戏模式等价——电源高性能 + Win32 前台 + 网络一键加速；
  服务「游戏机推荐精简」为**可选**步骤。
* **会议档**：电源 SapphireOS/均衡 + **不动网卡** + 保留 CPU 活跃；
  **隐私不强制**。
* **静音档**：电源均衡 + **可选**内存工作集清理；**不关必要服务**。

``apply_scene(name, ctrl=None)`` 走 :func:`core.multistep.run_steps_blocking`；
步骤表由 **F3 能力索引**给出（`modules/capabilities.py::scene_capability_ids` +
`core.framework.capability.steps_for`），对外签名与返回形状不变。
成功后标记 ``current_scene``，并记下应用前活动电源 GUID 供
:func:`restore_scene` 回切（ISS-020 口径：已有 before 记录时不覆盖）。

系统级写步骤在 UI 层强制 ``is_admin()`` + ``confirm(danger=True)``（铁律）；
引擎侧依赖原子能力自身的管理员校验（如 ``services.apply_group``）。
"""
from __future__ import annotations

from ...core import paths
from typing import TYPE_CHECKING, Any

from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger

if TYPE_CHECKING:
    from ...core.multistep import MultiStepController

logger = get_logger()

#: 场景状态（current_scene / previous_power_guid / 可选步骤记录）
_STATE_PATH = paths.app_data_path("scene_state.json")

#: 电竞档可选服务组名（与 ``tweaks.services.SERVICE_GROUPS`` 键一致）
ESPORTS_SERVICE_GROUP = "游戏机推荐精简"

#: 会议/静音使用的均衡电源方案（PROFILES 键）
BALANCED_PLAN = "SapphireOS 均衡电竞"

#: 电竞档电源（与 oneclick.game_mode 的 DEFAULT_PLAN 口径一致，构建时动态取）
# 不在此处硬编码具体方案名，_power_plan 时读 DEFAULT_PLAN。

#: 场景档定义。``optional_*`` 仅在 ``include_optional=True`` 时进入步骤表。
SCENES: dict[str, dict[str, Any]] = {
    "esports": {
        "name": "电竞档",
        "desc": (
            "游戏模式等价：电源高性能 + Win32 前台调度 + 网络一键加速；"
            f"服务「{ESPORTS_SERVICE_GROUP}」可选。"
        ),
        "power_plan": "",  # 空 = 运行时取 power.profiles.DEFAULT_PLAN
        "win32": True,
        "network_master": True,
        "optional_services": ESPORTS_SERVICE_GROUP,
        "optional_working_set": False,
        "touch_adapters": False,
        "privacy_forced": False,
        "keep_cpu_active": False,
        "trim_services": False,
    },
    "meeting": {
        "name": "会议档",
        "desc": (
            f"电源 {BALANCED_PLAN}（均衡）+ 不动网卡 + 保留 CPU 活跃"
            "（方案参数含最低处理器状态/关闭核心停放）；隐私不强制。"
        ),
        "power_plan": BALANCED_PLAN,
        "win32": False,
        "network_master": False,
        "optional_services": "",
        "optional_working_set": False,
        "touch_adapters": False,
        "privacy_forced": False,
        "keep_cpu_active": True,
        "trim_services": False,
    },
    "silent": {
        "name": "静音档",
        "desc": (
            f"电源均衡（{BALANCED_PLAN}）+ 可选内存工作集清理；"
            "不关必要服务、不动网卡。"
        ),
        "power_plan": BALANCED_PLAN,
        "win32": False,
        "network_master": False,
        "optional_services": "",
        "optional_working_set": True,
        "touch_adapters": False,
        "privacy_forced": False,
        "keep_cpu_active": False,
        "trim_services": True,
    },
    "unbox": {
        "name": "新机开箱",
        "desc": (
            f"电源 {BALANCED_PLAN}（均衡）+ 前台窗口调度 + "
            "一键补齐安全推荐调优（仅低风险、可无痛还原）。"
        ),
        "power_plan": BALANCED_PLAN,
        "win32": True,
        "network_master": False,
        "optional_services": "",
        "optional_working_set": True,
        "safe_tweaks_only": True,
        "touch_adapters": False,
        "privacy_forced": False,
        "keep_cpu_active": False,
        "trim_services": True,
    },
}

#: UI 按钮顺序（兼容历史 list_scenes 接口）
SCENE_ORDER = ("esports", "meeting", "silent")

#: 扩展场景顺序（Dashboard Bento 驾驶舱与托盘快捷切换用）
EXTENDED_SCENE_ORDER = ("esports", "unbox", "meeting", "silent")


def _resolve(name: str) -> tuple[str, dict] | None:
    """按 key 或显示名解析场景；找不到返回 None。"""
    key = (name or "").strip()
    if not key:
        return None
    if key in SCENES:
        return key, SCENES[key]
    low = key.lower()
    for k, cfg in SCENES.items():
        title = str(cfg.get("name") or "")
        if key == title or low == k or key in title:
            return k, cfg
    return None


def _power_plan_name(cfg: dict) -> str:
    plan = str(cfg.get("power_plan") or "")
    if plan:
        return plan
    from ..power.profiles import DEFAULT_PLAN

    return DEFAULT_PLAN


def steps_desc(cfg: dict) -> str:
    """场景步骤的人类可读摘要（``list_scenes`` / UI 确认框用）。"""
    parts: list[str] = [f"电源 {_power_plan_name(cfg)}"]
    if cfg.get("keep_cpu_active"):
        parts.append("保留 CPU 活跃")
    if cfg.get("win32"):
        parts.append("Win32 前台调度")
    if cfg.get("network_master"):
        parts.append("网络一键加速")
    if cfg.get("optional_services"):
        parts.append(f"可选服务组「{cfg['optional_services']}」")
    if cfg.get("optional_working_set"):
        parts.append("可选工作集清理")
    if not cfg.get("touch_adapters", True):
        parts.append("不动网卡")
    if not cfg.get("privacy_forced", True):
        parts.append("隐私不强制")
    if cfg.get("trim_services"):
        parts.append("不关必要服务")
    if cfg.get("safe_tweaks_only"):
        parts.append("低风险推荐项")
    return "；".join(parts)


def _format_scene_entry(key: str, cfg: dict) -> dict:
    return {
        "key": key,
        "name": cfg["name"],
        "desc": cfg["desc"],
        "steps_desc": steps_desc(cfg),
    }


def list_scenes() -> list[dict]:
    """返回标准场景档列表：``{name, desc, steps_desc}``（另附 ``key``）。"""
    return [
        _format_scene_entry(key, SCENES[key])
        for key in SCENE_ORDER
        if key in SCENES
    ]


def list_all_scenes() -> list[dict]:
    """返回完整场景档列表（含新机开箱预设）。"""
    return [
        _format_scene_entry(key, SCENES[key])
        for key in EXTENDED_SCENE_ORDER
        if key in SCENES
    ]


def get_scene_history() -> list[dict]:
    """返回最近的场景切换快照时间线（新→旧）。"""
    hist = load_scene_state().get("scene_history")
    if not isinstance(hist, list):
        return []
    return list(reversed([x for x in hist if isinstance(x, dict)]))


def preview_scene(name: str, *, include_optional: bool = False) -> dict:
    """只读预演场景切换将产生的系统变化，供 Dry-Run 对比弹窗展示。"""
    from ...core.result import Result

    resolved = _resolve(name)
    if not resolved:
        return Result(
            ok=False,
            msg=f"未知场景：{name}",
            extra={"changes": [], "scene": "", "title": ""},
        ).as_dict()
    key, cfg = resolved

    cur_power = "未知电源方案"
    try:
        from ..power.powercfg import get_active_guid, list_schemes

        guid = get_active_guid() or ""
        schemes = {s.get("guid", "").lower(): s.get("name", "") for s in list_schemes() if isinstance(s, dict)}
        cur_name = schemes.get(guid.lower(), "")
        cur_power = f"{cur_name} ({guid[:8]}…)" if cur_name else (f"{guid[:8]}…" if guid else "未知")
    except Exception as exc:
        logger.debug("preview_scene read power failed: %s", exc)

    cur_win32 = "未知"
    try:
        from ..tweaks import win32sched

        cur_win32 = win32sched.get_current_preset()
    except Exception as exc:
        logger.debug("preview_scene read win32 failed: %s", exc)

    target_plan = _power_plan_name(cfg)
    changes: list[dict] = [
        {
            "module": "电源方案",
            "before": cur_power,
            "after": f"激活「{target_plan}」" + ("（保持 CPU 活跃）" if cfg.get("keep_cpu_active") else ""),
            "risk": "中风险",
            "optional": False,
        }
    ]
    if cfg.get("win32"):
        changes.append(
            {
                "module": "前台窗口调度",
                "before": f"当前：{cur_win32}",
                "after": "前台程序优先（推荐）",
                "risk": "中风险",
                "optional": False,
            }
        )
    if cfg.get("network_master"):
        changes.append(
            {
                "module": "网络栈加速",
                "before": "当前 TCP/网卡/QoS 现状",
                "after": "应用游戏低延迟网栈组合（写前备份）",
                "risk": "中风险",
                "optional": False,
            }
        )
    if cfg.get("safe_tweaks_only"):
        changes.append(
            {
                "module": "系统安全推荐项",
                "before": "扫描未应用的低风险推荐项",
                "after": "自动应用全部低风险、可回滚基础优化",
                "risk": "低风险",
                "optional": False,
            }
        )
    if cfg.get("optional_services"):
        changes.append(
            {
                "module": "后台服务精简（可选）",
                "before": "当前服务启动状态" if include_optional else "本次跳过（未勾选可选）",
                "after": f"精简服务组「{cfg['optional_services']}」" if include_optional else "保持当前不变",
                "risk": "中风险",
                "optional": True,
            }
        )
    if cfg.get("optional_working_set"):
        changes.append(
            {
                "module": "内存工作集（可选）",
                "before": "当前进程常驻工作集" if include_optional else "本次跳过（未勾选可选）",
                "after": "温和修剪后台进程闲置内存" if include_optional else "保持当前不变",
                "risk": "低风险",
                "optional": True,
            }
        )

    return Result(
        ok=True,
        msg=f"场景「{cfg['name']}」预演就绪（{len(changes)} 项）",
        extra={
            "scene": key,
            "title": cfg["name"],
            "desc": cfg["desc"],
            "current_scene": get_current_scene(),
            "include_optional": bool(include_optional),
            "changes": changes,
            "snapshot_note": "确认后将自动记录切换前电源 GUID 与服务快照，支持从首页/托盘一键还原。",
        },
    ).as_dict()


def load_scene_state() -> dict:
    data = load_json(_STATE_PATH, default={})
    return data if isinstance(data, dict) else {}


def save_scene_state(state: dict) -> bool:
    return save_json_safe(_STATE_PATH, state if isinstance(state, dict) else {}, logger=logger)


def get_current_scene() -> str | None:
    """当前已标记的场景 key；无则 None。"""
    key = load_scene_state().get("current_scene")
    return str(key) if key else None


def apply_scene(
    name: str,
    ctrl: "MultiStepController | None" = None,
    *,
    include_optional: bool = False,
) -> dict:
    """按场景名应用步骤表。

    返回 ``{ok, msg, steps, scene, title}``。
    ``ctrl``：可选多步进度控制器（worker 线程 emit）。
    ``include_optional``：是否执行可选步骤（电竞服务组 / 静音工作集清理）。
    """
    from ...core.framework.capability import steps_for
    from ...core.multistep import MultiStepController, run_steps_blocking
    from ..capabilities import scene_capability_ids

    resolved = _resolve(name)
    if not resolved:
        return {"ok": False, "msg": f"未知场景：{name}", "steps": [], "scene": "", "title": ""}
    key, cfg = resolved
    plan_steps = steps_for(scene_capability_ids(key, include_optional=include_optional))

    # 记下应用前活动电源 GUID（ISS-020：已有记录时不覆盖）
    prev_guid = ""
    try:
        from ..power.powercfg import get_active_guid

        prev_guid = get_active_guid() or ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("scenes apply: get_active_guid failed: %s", exc)

    if not plan_steps:
        msg = f"场景「{cfg['name']}」无可执行步骤"
        return {
            "ok": False,
            "msg": msg,
            "steps": [],
            "scene": key,
            "title": cfg["name"],
        }

    use_ctrl = ctrl if ctrl is not None else MultiStepController()
    results = run_steps_blocking(plan_steps, use_ctrl)
    steps = [
        (title, r.get("msg", "完成" if r.get("ok", True) else "失败"))
        for title, r in results
    ]
    oks = [bool(r.get("ok", True)) for _, r in results]
    ok = all(oks) if oks else True
    msg = "；".join(f"{n}：{s}" for n, s in steps)

    state = load_scene_state()
    if ok:
        from datetime import datetime

        prev_scene = state.get("current_scene")
        state["current_scene"] = key
        if prev_guid and not state.get("previous_power_guid"):
            state["previous_power_guid"] = prev_guid
        if include_optional and cfg.get("optional_services"):
            state["services_applied"] = cfg["optional_services"]
        else:
            state.pop("services_applied", None)
        state["last_include_optional"] = bool(include_optional)
        hist = state.get("scene_history")
        if not isinstance(hist, list):
            hist = []
        hist.append(
            {
                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "from_scene": prev_scene or "",
                "to_scene": key,
                "title": cfg["name"],
                "previous_power_guid": state.get("previous_power_guid", ""),
                "services_applied": state.get("services_applied", ""),
            }
        )
        state["scene_history"] = hist[-12:]
        save_scene_state(state)

    try:
        from ..audit.engine import log_change

        log_change("scenes", "apply", f"{key}: {msg}", ok)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scenes audit log failed: %s", exc)

    return {
        "ok": ok,
        "msg": msg,
        "steps": steps,
        "scene": key,
        "title": cfg["name"],
    }


def restore_scene(ctrl: "MultiStepController | None" = None) -> dict:
    """恢复场景档应用前状态：回切电源 +（若曾应用）还原可选服务组。

    无状态时 noop；非管理员时**保留状态**并报失败（ISS-026 口径）。
    """
    from ...core.multistep import MultiStepController, run_steps_blocking

    state = load_scene_state()
    scene_key = str(state.get("current_scene") or "")
    prev_guid = str(state.get("previous_power_guid") or "")
    svc = str(state.get("services_applied") or "")

    if not scene_key and not prev_guid and not svc:
        return {
            "ok": True,
            "msg": "无场景档状态，无需恢复",
            "noop": True,
            "steps": [],
            "scene": "",
        }

    plan_steps: list[tuple[str, Any]] = []

    if prev_guid:
        def _do_power(_g=prev_guid):
            from ..power.manager import set_active

            if not set_active(_g):
                return {"ok": False, "msg": f"回切电源 {_g[:8]}… 失败"}
            return {"ok": True, "msg": f"已回切电源至 {_g[:8]}…"}

        plan_steps.append(("回切电源", _do_power))

    if svc:
        def _do_svc(_g=svc):
            from ..tweaks import services as svc_mod

            return svc_mod.restore_group(_g)

        plan_steps.append((f"还原服务·{svc}", _do_svc))

    if not plan_steps:
        state["current_scene"] = None
        state.pop("services_applied", None)
        save_scene_state(state)
        return {
            "ok": True,
            "msg": "已清除场景档标记",
            "noop": True,
            "steps": [],
            "scene": scene_key,
        }

    from ...core.admin import is_admin

    if not is_admin():
        return {
            "ok": False,
            "msg": "恢复场景档需要管理员权限；已**保留**状态待下次恢复",
            "noop": False,
            "steps": [],
            "scene": scene_key,
        }

    use_ctrl = ctrl if ctrl is not None else MultiStepController()
    results = run_steps_blocking(plan_steps, use_ctrl)
    steps = [
        (title, r.get("msg", "完成" if r.get("ok", True) else "失败"))
        for title, r in results
    ]
    oks = [bool(r.get("ok", True)) for _, r in results]
    ok = all(oks) if oks else True
    msg = "；".join(f"{n}：{s}" for n, s in steps)

    if ok:
        state["current_scene"] = None
        state["previous_power_guid"] = ""
        state.pop("services_applied", None)
        save_scene_state(state)

    try:
        from ..audit.engine import log_change

        log_change("scenes", "restore", f"{scene_key}: {msg}", ok)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scenes audit log failed: %s", exc)

    return {
        "ok": ok,
        "msg": msg,
        "noop": False,
        "steps": steps,
        "scene": scene_key,
    }
