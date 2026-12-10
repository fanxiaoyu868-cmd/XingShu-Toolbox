"""F3 能力索引（capability）：把"原子动作"变成可被编排引用的一等对象。

为什么需要它（**不是为抽象而抽象**）：`modules/oneclick.py::game_mode` 与
`modules/scenes/engine.py` 的电竞档各自实现了一遍同样的三步——"电源默认方案 +
Win32 前台调度 + 网络一键加速"，电竞档自己的 docstring 就写着「游戏模式等价」。
两份实现的步骤标题、结果聚合方式、跳过语义都各写各的，改一处就会漏另一处。
本模块让编排方引用**同一批能力 id**，原子实现仍归各模块自己（**不搬迁、不重写**）。

分层约束（与 `write_txn` 同一口径）：core 层**只定义协议与注册表**，绝不在模块级
导入 `modules.*`——否则形成 core→modules 静态反向依赖，模块增删会波及 core。
具体注册发生在 `modules/capabilities.py`，由消费方按需触发导入。

`label` 是要**锁死**的：它直接进 UI 步骤列表与审计文案（如「电源方案」「网络加速」）。
改 label 等于改用户可见文案，需一并核对 `TestCapabilities` 里的历史值断言。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from .descriptor import RISK_LEVELS, RISK_SAFE


@dataclass(frozen=True)
class Capability:
    """一个可编排的原子动作。`run` 的返回沿用各模块既有的 ``{"ok", "msg"}`` 契约。"""

    id: str
    label: str
    category: str
    run: Callable[[], dict]
    risk: str = RISK_SAFE
    requires_admin: bool = False
    #: 可选的逆操作（如网络回切）。缺省表示该能力由自身模块负责还原，不纳入编排。
    undo: Callable[[], dict] | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.risk not in RISK_LEVELS:
            raise ValueError(f"未知 risk: {self.risk!r}")
        if not self.id or not self.label:
            raise ValueError("Capability 需要 id 与 label")


_REGISTRY: dict[str, Capability] = {}


def register(cap: Capability, *, replace: bool = False) -> Capability:
    """登记一个能力。默认**禁止静默覆盖**——两个模块撞同一个 id 必须是显式决定。"""
    if cap.id in _REGISTRY and not replace:
        raise ValueError(f"能力 id 重复：{cap.id}（确需覆盖请传 replace=True）")
    _REGISTRY[cap.id] = cap
    return cap


def ensure_loaded() -> None:
    """触发具体注册（延迟导入，避免 core→modules 静态依赖与启动期开销）。"""
    if _REGISTRY:
        return
    from ...modules import capabilities  # noqa: F401  (导入即完成注册)


def get(cap_id: str) -> Capability:
    ensure_loaded()
    try:
        return _REGISTRY[cap_id]
    except KeyError:
        raise KeyError(
            f"未登记的能力 id: {cap_id}（已知: {sorted(_REGISTRY)}）"
        ) from None


def ids() -> list[str]:
    ensure_loaded()
    return sorted(_REGISTRY)


def steps_for(cap_ids: Sequence[str] | Iterable[str]) -> list[tuple[str, Callable[[], dict]]]:
    """把能力 id 列表换成 `core.multistep.run_steps_blocking` 需要的步骤表。

    返回 ``(label, run)``；`run` 用闭包绑定，避免循环变量晚绑定的经典错误。
    """
    steps: list[tuple[str, Callable[[], dict]]] = []
    for cap_id in cap_ids:
        cap = get(cap_id)
        # 注意：这里存的是**函数本身**，不是调用结果。曾在末尾多写一对括号，
        # 于是"列步骤表"就把能力真跑了一遍（= 只是读一下就改了用户系统）。
        steps.append((cap.label, lambda c=cap: c.run()))
    return steps


def labels(cap_ids: Sequence[str]) -> list[str]:
    return [get(i).label for i in cap_ids]
