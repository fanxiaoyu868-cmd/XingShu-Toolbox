"""具体能力注册（F3 的实现侧）。

放在 `modules` 而不是 `core`：core 只定义协议（`core/framework/capability.py`），
这里负责把**既有原子实现**包成能力——全部是转调，**不搬迁、不重写、不改行为**。

三类能力：

1. **编排原子**（`power.default_plan` / `win32.foreground` / `network.master_optimize`）：
   即 `oneclick.game_mode` 现有的三步，label 与历史逐字一致，避免 UI 文案漂移。
2. **场景三档步骤**（`scene.<key>.*`）：电竞/会议/静音档的逐步能力，转调
   `scenes` 既有原子（电源/Win32/网络/服务/工作集），label 贴近 `scenes._build_steps`
   的步骤标题；`scene_capability_ids(key)` 给出执行顺序。
3. **优化项**（`tweak:<id>`）：由各模块已有的 ``TWEAKS: list[TweakDef]`` **自动派生**，
   这样 `diagnose` / `scenes` 之类编排方可以按 id 引用一个优化项，而不必 import
   别的模块的内部函数（此前它们只能各自手写 import，或干脆复制一份调用）。
"""
from __future__ import annotations

from ..core.framework.capability import Capability, register
from ..core.framework.descriptor import RISK_HIGH, RISK_MEDIUM, RISK_SAFE

#: TweakDef 用中文风险串，框架用 risk 常量；这张映射表是两者之间唯一的桥。
_RISK_MAP = {"低风险": RISK_SAFE, "中风险": RISK_MEDIUM, "高风险": RISK_HIGH}

#: 供注册的 TweakDef 宿主模块（新增模块往这里加一行即可，不必写胶水代码）
_TWEAK_MODULES = (
    "privacy.engine",
    "desktop.engine",
    "audio.engine",
    "peripheral.engine",
    "tweaks.registry_tweaks",
    "tasks.engine",
)


def _register_orchestration_atoms() -> None:
    """oneclick 的三步。转调既有实现，label 保持历史文案。"""

    def _power() -> dict:
        from .power.manager import activate_profile
        from .power.profiles import DEFAULT_PLAN, PROFILES

        plan = DEFAULT_PLAN if DEFAULT_PLAN in PROFILES else next(iter(PROFILES), None)
        if not plan:
            return {"ok": True, "msg": "跳过（无可用方案）"}
        guid = activate_profile(plan, PROFILES[plan]["desc"], PROFILES[plan])
        ok = bool(guid)
        return {"ok": ok, "msg": "完成" if ok else "失败（未能激活）"}

    def _win32() -> dict:
        from .tweaks import win32sched

        # 预设名必须引用后端常量：曾因半角/全角括号字面量不一致而静默未命中。
        return win32sched.apply_preset(win32sched.PRESET_FOREGROUND)

    def _network() -> dict:
        from .network.optimizer import master_optimize

        return master_optimize()

    register(Capability(
        id="power.default_plan", label="电源方案", category="power",
        run=_power, risk=RISK_MEDIUM, requires_admin=True,
        tags=("game_mode",),
    ))
    register(Capability(
        id="win32.foreground", label="前台窗口调度", category="tweaks",
        run=_win32, risk=RISK_MEDIUM, requires_admin=True,
        tags=("game_mode",),
    ))
    register(Capability(
        id="network.master_optimize", label="网络加速", category="network",
        run=_network, risk=RISK_MEDIUM, requires_admin=True,
        tags=("game_mode",),
    ))


def game_mode_capability_ids() -> tuple[str, ...]:
    """`oneclick.game_mode` 的步骤顺序（顺序即历史顺序，勿重排）。"""
    return ("power.default_plan", "win32.foreground", "network.master_optimize")


def _make_scene_power(plan_name: str, *, keep_cpu_active: bool):
    """场景电源步：与 ``scenes.engine._build_steps`` 的 ``_do_power`` 同构。

    ``plan_name`` 在注册时从 ``scenes._power_plan_name`` 解析（电竞档动态取
    ``DEFAULT_PLAN``），与步骤标题共用同一取值，避免「标题写 A、实际激活 B」。
    """

    def _run() -> dict:
        from .power.manager import activate_profile
        from .power.profiles import PROFILES

        plan_cfg = PROFILES.get(plan_name)
        if not plan_cfg:
            return {"ok": False, "msg": f"未知电源方案：{plan_name}"}
        guid = activate_profile(f"烬-场景-{plan_name}", plan_cfg.get("desc", ""), plan_cfg)
        ok = bool(guid)
        extra = "（保留 CPU 活跃参数）" if keep_cpu_active else ""
        return {
            "ok": ok,
            "msg": f"已激活电源方案 {plan_name}{extra}" if ok else f"电源方案 {plan_name} 激活失败",
        }

    return _run


#: 场景档 → 步骤能力 id（顺序即执行顺序，与迁移前 ``_build_steps`` 同构）。
_SCENE_CAP_IDS: dict[str, tuple[str, ...]] = {
    "esports": (
        "scene.esports.power",
        "scene.esports.win32",
        "scene.esports.network",
        "scene.esports.services",
    ),
    "meeting": ("scene.meeting.power",),
    "silent": (
        "scene.silent.power",
        "scene.silent.working_set",
    ),
    "unbox": (
        "scene.unbox.power",
        "scene.unbox.win32",
        "scene.unbox.tweaks",
    ),
}

#: 可选步骤（仅 ``include_optional=True`` 时进入步骤表）
_SCENE_OPTIONAL_CAP_IDS = frozenset({
    "scene.esports.services",
    "scene.silent.working_set",
})


def scene_capability_ids(key: str, include_optional: bool = False) -> tuple[str, ...]:
    """场景档的步骤能力 id（顺序即历史顺序，勿重排）。

    默认不含可选步骤，与 ``apply_scene(include_optional=False)`` 同口径。
    未知 key 返回空元组（由调用方按「未知场景」处理）。
    """
    ids = _SCENE_CAP_IDS.get((key or "").strip())
    if not ids:
        return ()
    if include_optional:
        return ids
    return tuple(i for i in ids if i not in _SCENE_OPTIONAL_CAP_IDS)


def _register_scene_atoms() -> None:
    """场景三档（电竞/会议/静音）步骤能力。转调既有原子，label 贴近 scenes 步骤标题。"""
    from .scenes.engine import SCENES, _power_plan_name
    from .tweaks.win32sched import PRESET_FOREGROUND

    def _win32() -> dict:
        from .tweaks import win32sched

        # 预设名必须引用后端常量（同 win32.foreground：半角/全角括号曾静默未命中）
        return win32sched.apply_preset(win32sched.PRESET_FOREGROUND)

    def _network() -> dict:
        from .network.optimizer import master_optimize

        return master_optimize()

    def _services() -> dict:
        from .scenes.engine import ESPORTS_SERVICE_GROUP
        from .tweaks import services as svc_mod

        return svc_mod.apply_group(ESPORTS_SERVICE_GROUP)

    def _working_set() -> dict:
        from .tweaks import cleanup

        trimmed, skipped = cleanup.trim_working_sets(deep=False)
        return {
            "ok": True,
            "msg": f"已收缩 {trimmed} 个进程工作集（跳过 {skipped}）",
        }

    def _unbox_safe_tweaks() -> dict:
        from ..core.result import Result
        from .tweaks.registry_tweaks import REGISTRY_TWEAKS, apply_tweak_set

        safe_ids: list[str] = []
        for tw in REGISTRY_TWEAKS:
            if getattr(tw, "risk", "") != "低风险":
                continue
            try:
                st = tw.read() if callable(getattr(tw, "read", None)) else {}
                if isinstance(st, dict) and st.get("state") == "applied":
                    continue
            except Exception as exc:
                from ..core.log import get_logger

                logger = get_logger()
                logger.debug("unbox probe %s failed: %s", tw.id, exc)
            safe_ids.append(tw.id)
        if not safe_ids:
            return Result(ok=True, msg="低风险推荐项已全部处于优化状态").as_dict()
        return apply_tweak_set(safe_ids)

    esports_plan = _power_plan_name(SCENES["esports"])
    meeting_plan = _power_plan_name(SCENES["meeting"])
    silent_plan = _power_plan_name(SCENES["silent"])
    unbox_plan = _power_plan_name(SCENES["unbox"])

    register(Capability(
        id="scene.esports.power",
        label=f"电源·{esports_plan}", category="power",
        run=_make_scene_power(esports_plan, keep_cpu_active=False),
        risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "esports"),
    ))
    register(Capability(
        id="scene.esports.win32",
        label=f"Win32·{PRESET_FOREGROUND}", category="tweaks",
        run=_win32, risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "esports"),
    ))
    register(Capability(
        id="scene.esports.network",
        label="网络加速", category="network",
        run=_network, risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "esports"),
    ))
    register(Capability(
        id="scene.esports.services",
        label=f"服务·{SCENES['esports']['optional_services']}（可选）",
        category="services",
        run=_services, risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "esports", "optional"),
    ))
    register(Capability(
        id="scene.meeting.power",
        label=f"电源·{meeting_plan}", category="power",
        run=_make_scene_power(meeting_plan, keep_cpu_active=True),
        risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "meeting"),
    ))
    register(Capability(
        id="scene.silent.power",
        label=f"电源·{silent_plan}", category="power",
        run=_make_scene_power(silent_plan, keep_cpu_active=False),
        risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "silent"),
    ))
    register(Capability(
        id="scene.silent.working_set",
        label="工作集清理（可选）", category="tweaks",
        run=_working_set, risk=RISK_SAFE, requires_admin=False,
        tags=("scene", "silent", "optional"),
    ))
    register(Capability(
        id="scene.unbox.power",
        label=f"电源·{unbox_plan}", category="power",
        run=_make_scene_power(unbox_plan, keep_cpu_active=False),
        risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "unbox"),
    ))
    register(Capability(
        id="scene.unbox.win32",
        label=f"Win32·{PRESET_FOREGROUND}", category="tweaks",
        run=_win32, risk=RISK_MEDIUM, requires_admin=True,
        tags=("scene", "unbox"),
    ))
    register(Capability(
        id="scene.unbox.tweaks",
        label="低风险推荐调优集", category="tweaks",
        run=_unbox_safe_tweaks, risk=RISK_SAFE, requires_admin=True,
        tags=("scene", "unbox"),
    ))


def _register_tweaks() -> None:
    import importlib

    pkg = __name__.rsplit(".", 1)[0]          # chudong_toolbox.modules
    for suffix in _TWEAK_MODULES:
        mod = importlib.import_module(f".{suffix}", pkg)
        for tweak in getattr(mod, "TWEAKS", ()):
            risk = _RISK_MAP.get(tweak.risk)
            if risk is None:
                raise ValueError(f"{tweak.id} 的风险串无法映射: {tweak.risk!r}")
            register(Capability(
                id=f"tweak:{tweak.id}",
                label=tweak.name,
                category=f"tweak:{tweak.category}",
                run=tweak.apply,
                undo=tweak.restore,
                risk=risk,
                requires_admin=bool(tweak.check_admin),
            ))


def register_all() -> None:
    _register_orchestration_atoms()
    _register_scene_atoms()
    _register_tweaks()


register_all()
