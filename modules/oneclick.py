"""一键「游戏模式」编排。

组合现有原子能力（**不改变任何原子工具的行为/输出格式**）：
1. 高性能电源方案（power.manager.activate_profile）
2. 推荐 Win32 前台调度（tweaks.win32sched.apply_preset）
3. 网络一键加速（network.optimizer.master_optimize）

逐步隔离：单项失败不影响其余，返回分步结果汇总，便于 UI 展示。
步骤执行统一走 ``core.multistep.run_steps_blocking``（U1）。

v1.2.52+：步骤表改由 **F3 能力索引**给出（`modules/capabilities.py` 里的
`game_mode_capability_ids()`），本文件不再自己 import 三个原子实现——同一批动作
现在也能被 `scenes` / `diagnose` 按 id 复用，而不必复制一份调用。步骤标题、顺序、
聚合方式与审计埋点均与迁移前逐字一致。
"""
from __future__ import annotations

from ..core.framework.capability import steps_for
from ..core.log import get_logger
from ..core.multistep import MultiStepController, run_steps_blocking
from ..core.result import Result
from .capabilities import game_mode_capability_ids

logger = get_logger()


def game_mode(ctrl: "MultiStepController | None" = None, *, create_restore_pt: bool = False) -> dict:
    """执行一键游戏模式，返回 ``{ok, msg, steps: [(名称, 结果)]}``。

    ``ctrl``：可选多步进度控制器；在 worker 线程 emit，UI 需自行 bind 对话框。
    """
    rp_prefix = ""
    if create_restore_pt:
        from ..core.restore_point import create_restore_point

        rp = create_restore_point("星枢工具箱-一键游戏模式前")
        rp_prefix = f"系统还原点：{rp.get('msg', '')}；"
        if not rp.get("ok"):
            return Result(
                ok=False,
                msg=rp_prefix.rstrip("；"),
                extra={"steps": [("系统还原点", rp.get("msg", "失败"))]},
            ).as_dict()
    plan = steps_for(game_mode_capability_ids())
    use_ctrl = ctrl if ctrl is not None else MultiStepController()
    results = run_steps_blocking(plan, use_ctrl)
    steps = [
        (title, r.get("msg", "完成" if r.get("ok", True) else "失败"))
        for title, r in results
    ]
    oks = [bool(r.get("ok", True)) for _, r in results]
    ok = all(oks) if oks else True
    msg = rp_prefix + "；".join(f"{n}：{s}" for n, s in steps)
    # T91：变更审计埋点（尽力而为，失败不影响 game_mode 本体）
    try:
        from .audit.engine import log_change

        log_change("oneclick", "game_mode", msg, ok)
    except Exception as exc:
        logger.warning("game_mode 审计记录失败: %s", exc)
    return {"ok": ok, "msg": msg, "steps": steps}
