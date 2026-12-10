"""F4 运行时生命周期：启动编排与退出回切（ISS-022 / ISS-034 口径的落点）。

为什么把退出清理从 `MainWindow._cleanup_on_exit` 挪到这里：那段逻辑真正的约束是
**顺序**——`watcher.stop()` → `wait_idle()` → `restore_all_sessions(only_if_game_not_running
=True)`，错一步就复现 ISS-034（游戏运行中被切回非游戏方案）或 ISS-022（退出后残留再也
回不去）。顺序写在 Qt 槽函数里没法测，只能靠注释和人的记性；放进本函数后可直接用 mock
钉住调用顺序。

`core` → `modules` 的反向依赖已在**一期分层**中摘除（2026-10-07）：本模块对业务实现
的取用全部走 :mod:`core.framework.hooks` 注册表（依赖倒置），登记在
``modules/runtime_bindings.py``、由入口层接线。惰性语义原样保留——取用发生在
各动作函数体内、登记项是惰性工厂，单个引擎 import 失败仍只影响它自己的动作。
"""
from __future__ import annotations

from typing import Callable

from ..log import get_logger
from . import hooks

logger = get_logger()


# --- 启动 -------------------------------------------------------------------


def start_power_lock() -> None:
    """电源防漂移锁：与页面懒加载解耦，登录后即恢复（配置 enabled 时）。"""
    try:
        hooks.provider("boot.power.lock_service").ensure_started()
    except Exception:  # noqa: BLE001 - 启动期失败不得挡主窗
        logger.exception("restore power lock failed")


def start_scheduler_poller() -> None:
    """T93 场景档调度：daemon 轮询线程（仅当 scheduler_enabled 且有 job 时 tick）。"""
    try:
        hooks.provider("boot.scheduler.engine").start_background_poller()
    except Exception:  # noqa: BLE001
        logger.exception("scheduler poller start failed")


def start_sched_rules() -> None:
    """调度规则常驻执行：**仅当存在已启用的规则时**才起轮询线程。

    刻意不加 `sched_rules_enabled` 这种总开关：规则本身就是用户一条条建出来的，
    没有启用中的规则时线程无事可做，多一个键只会变成没人读的摆设（ISS-050）。
    """
    try:
        presets = hooks.provider("boot.sched.presets")
        if any(r.get("enabled") for r in presets.list_rules()):
            hooks.provider("boot.sched.enforce").start_poller()
    except Exception:  # noqa: BLE001 - 启动失败不许拖垮界面，但必须留痕
        logger.exception("sched rules poller start failed")


def prune_sched_snapshots() -> None:
    """开机回收「已退出进程留下的改动前快照」——那份记录已经无从恢复也没人清理（ISS-091）。

    清理失败**不阻断启动**（它是回收，不是前提），但必须留痕：`prune_dead()` 自己会
    在「读不到进程表 / 枚举少到不可信」时一条都不删，那种情况要看得见。
    """
    try:
        engine = hooks.provider("boot.sched.engine")
        r = engine.prune_dead()
        if r.get("ok"):
            logger.info("sched snapshot prune: %s", r.get("msg"))
        elif not r.get("noop"):
            logger.warning("sched snapshot prune 没做成：%s", r.get("msg"))
    except Exception:  # noqa: BLE001 - 启动路径不许抛，但必须留痕
        logger.exception("sched snapshot prune failed")


def start_network_boot() -> None:
    """开机网络优化（非破坏性），后台线程执行以免阻塞首屏。"""
    import threading

    def _run() -> None:
        try:
            res = hooks.provider("boot.network.optimizer").master_optimize()
            logger.info("Network boot optimization: %s", res.get("msg"))
        except Exception:
            logger.exception("Network boot optimization failed")

    threading.Thread(target=_run, daemon=True).start()


def start_game_optimize_boot(get_cfg: Callable[[], dict]) -> None:
    """开机自动套用「游戏优化推荐项」（设置页那个勾选框的执行面）。

    2026-09-16 差距报告 A4：`game_optimize_on_boot` 此前**只写不读** —— 设置页有勾选框、
    配置里有默认值、tooltip 明明白白写着"登录后自动套用游戏模式、HAGS、关闭全屏优化…"，
    但全仓没有任何一处消费它 ⇒ 勾了也什么都不会发生。本函数就是补上的那个消费方。

    三条刻意的设计：
    * 配置判定放在**起线程之前**同步做：这样"没勾就一条都不动"是可以用测试钉死的性质，
      不必去 join 一个 daemon 线程。
    * 非管理员**整批跳过并记一条 warning**：这 17 项多数写 HKLM，逐条失败会在日志里
      刷出 17 行"需要管理员"，把真正的信息埋掉；而 tooltip 本来就写了"需管理员权限"。
    * 逐项结果按 `applied` / `skipped` 计数记录，**不看 `ok`** —— `apply_tweak_set`
      的 `ok` 恒为 True（它只表达"这轮跑完了"），拿它当成功判据就是 ISS-058 那一族。
      备份侧是安全的：`engine.backup_value` 对同一 `(tweak_id, alias)` **首写为准**，
      重复启动不会把"已优化值"覆盖成新的原值。
    """
    import threading

    if not get_cfg().get("game_optimize_on_boot", False):
        return

    def _run() -> None:
        try:
            from ..admin import is_admin

            if not is_admin():
                logger.warning(
                    "勾选了「开机自动应用游戏优化」但本次不是管理员运行 —— 一项都没应用"
                )
                return
            registry_tweaks = hooks.provider("boot.tweaks.registry_tweaks")

            ids = [tid for tid, _ in registry_tweaks.GAME_OPT_TWEAKS]
            res = registry_tweaks.apply_tweak_set(ids)
            applied = res.get("applied") or []
            skipped = res.get("skipped") or []
            logger.info(
                "Game boot optimization: 已应用 %d 项，跳过 %d 项",
                len(applied), len(skipped),
            )
            for tid, why in skipped:
                logger.warning("游戏优化 %s 未生效：%s", tid, why)
        except Exception:
            logger.exception("Game boot optimization failed")

    threading.Thread(target=_run, daemon=True, name="game-optimize-boot").start()


def start_persistent_tweaks(get_cfg: Callable[[], dict]) -> None:
    """按配置在启动时应用一小撮可逆、安全的常驻优化。

    各步返回 ``{"ok", "msg"}`` 而不抛异常，因此**必须逐项检查返回值**并记日志——
    此处是用户尚未看到 UI 的静默场景，不记日志就完全无感知。
    """
    import threading

    def _run() -> None:
        try:
            if not get_cfg().get("auto_apply_tweaks", False):
                return
            manager = hooks.provider("boot.power.manager")
            profiles = hooks.provider("boot.power.profiles")
            win32sched = hooks.provider("boot.tweaks.win32sched")

            logger.info("Auto-applying persistent tweaks at startup")
            plan = profiles.DEFAULT_PLAN if profiles.DEFAULT_PLAN in profiles.PROFILES \
                else next(iter(profiles.PROFILES), None)
            if plan:
                r = manager.activate_profile(
                    plan, profiles.PROFILES[plan]["desc"], profiles.PROFILES[plan])
                # activate_profile 成功返回新 GUID，失败返回 None。
                logger.info("Auto-apply power plan: %s", "ok" if r else f"failed ({plan})")
            # 预设名必须引用常量：曾因半角/全角括号字面量不一致而静默未命中。
            r = win32sched.apply_preset(win32sched.PRESET_FOREGROUND)
            if r.get("ok"):
                logger.info("Auto-apply win32 sched: %s", r.get("msg"))
            else:
                logger.warning("Auto-apply win32 sched failed: %s", r.get("msg"))
        except Exception:
            logger.exception("Auto-apply persistent tweaks failed")

    # 电源方案激活含子进程，放后台线程避免阻塞首屏绘制。
    threading.Thread(target=_run, daemon=True, name="persistent-tweaks").start()


def start_game_session_watcher(get_cfg: Callable[[], dict]) -> None:
    """后台轮询已保存的游戏档案，命中进程时应用一次深度配置（B 轮）。

    与首页 UI 共用 `get_shared_watcher()` 单例，避免双 apply（T26）。
    """
    import threading

    def _run() -> None:
        try:
            gs = hooks.provider("boot.gamesession.engine")
            get_shared_watcher = hooks.provider("boot.gamesession.watcher").get_shared_watcher

            if not gs.load_profiles():
                logger.info("game_session_auto: no profiles, skip watcher")
                return
            # 启动对账（ISS-022）：崩溃/强杀残留 —— 游戏已不在运行则回切
            try:
                r = gs.restore_all_sessions(only_if_game_not_running=True)
                if r.get("details"):
                    logger.info("game_session_auto startup reconcile: %s", r.get("msg"))
            except Exception:
                logger.exception("game_session_auto startup reconcile failed")

            cfg = get_cfg()
            # feat/perf：interval 走 config（默认 8s）；与首页 UI 共用单例
            w = get_shared_watcher(
                interval_ms=None,
                restore_power_on_exit=bool(cfg.get("game_session_restore_exit", True)),
                restore_network_on_exit=bool(cfg.get("game_session_restore_network", True)),
                restore_adapter_on_exit=bool(cfg.get("game_session_restore_adapter", True)),
            )
            logger.info(
                "game_session_auto: watcher started (shared, interval_ms=%s)",
                w.interval_ms,
            )
            import time

            while not w.stopped:
                hit = w.tick()
                if hit:
                    logger.info(
                        "game_session_auto applied %s: ok=%s %s",
                        hit.get("name"), hit.get("ok"), hit.get("msg"),
                    )
                # 与 watcher 间隔对齐，避免硬编码 5s 忙轮询
                time.sleep(max(1.0, float(w.interval_ms) / 1000.0))
        except Exception:
            logger.exception("game_session_auto watcher failed")

    threading.Thread(target=_run, daemon=True, name="gs-watcher").start()


# --- 退出 -------------------------------------------------------------------


def restore_hypomux_proxy() -> str:
    """停止代理并还原系统代理；处理上次异常退出的残留。返回一行结果描述。

    代理工作线程全是 daemon，进程退出即死；若不还原注册表里的系统代理，代理地址将
    指向一个已死端口，用户浏览器等应用会**整机断网**。残留还原走 HKCU，不需管理员。
    """
    line = ""
    try:
        hypomux = hooks.provider("exit.network.hypomux")

        proxy = hypomux.get_proxy()
        if proxy.status().get("running"):
            r = proxy.stop()
            line = f"hypomux -> {r.get('msg')}"
        elif hypomux.has_proxy_backup():
            # 残留分支：进程未运行但备份仍在 → 还原到本程序设置前的状态
            line = ("已还原崩溃残留的系统代理" if hypomux.restore_system_proxy()
                    else "崩溃残留的系统代理还原失败")
    except Exception:  # noqa: BLE001 - 清理失败不阻断退出
        logger.exception("exit cleanup (hypomux) failed")
        return ""
    if line:
        # 级别保持与原实现一致：失败是 warning，其余 info（统一降成 info 会丢告警）。
        (logger.warning if "失败" in line else logger.info)("exit cleanup: %s", line)
    return line


def restore_game_sessions() -> str:
    """停 watcher → 等在途 tick 结束 → 仅在游戏未运行时回切（ISS-022 + ISS-034）。

    顺序不可调换：`stop()` 只置标志不 join，若不等 `wait_idle()` 就让 restore 与
    进行中的 tick 并发写系统状态；而**无条件**回切会在游戏运行中从托盘退出时把电源
    中途切回非游戏方案。游戏仍在跑时不消费记录，交由下次启动的对账继续处理。
    """
    line = ""
    try:
        gs = hooks.provider("boot.gamesession.engine")
        watcher = hooks.provider("boot.gamesession.watcher").get_shared_watcher()
        watcher.stop()
        watcher.wait_idle(timeout=5.0)
        r = gs.restore_all_sessions(only_if_game_not_running=True)
        if r.get("details"):
            line = f"gamesession -> {r.get('msg')}"
    except Exception:  # noqa: BLE001
        logger.exception("exit cleanup (gamesession) failed")
        return ""
    if line:
        logger.info("exit cleanup: %s", line)
    return line


def restore_sched_rules(restore: bool | None = None) -> str:
    """退出时对「本工具改过且仍在运行」的进程调度做一件事：报告，或按配置恢复。

    默认只报告（`sched_restore_on_exit` = False）：在游戏还开着的时候把亲和性抽掉
    比留着更糟，而进程级设置本来就会随进程退出失效。打开配置项才真去逐个恢复；
    恢复失败**不静默**——计数写进日志与返回行。

    `restore` 是给「不是用户配置、而是用户这一把按了哪个菜单项」准备的第三态：
    `None` 听配置；`True` 强制恢复（托盘「退出并恢复调度状态」）；`False` 强制只报告。
    """
    try:
        enforce = hooks.provider("boot.sched.enforce")
        from ..config import get

        if restore is True or (
            restore is None and get("sched_restore_on_exit", False)
        ):
            return enforce.restore_live()
        return enforce.report_live()
    except Exception:  # noqa: BLE001 - 退出清理不许抛，但必须留痕
        logger.exception("exit cleanup (sched rules) failed")
        return ""


def restore_runtime_state(restore_sched: bool | None = None) -> list[str]:
    """退出时的统一回切入口。返回已执行动作的日志行（供调用方/测试断言）。

    `restore_sched` 只有托盘「退出并恢复调度状态」会传 `True`，其余退出路径传 `None`
    ⇒ 行为完全由 `sched_restore_on_exit` 决定。
    """
    return [ln for ln in (restore_hypomux_proxy(), restore_game_sessions(),
                          restore_sched_rules(restore_sched)) if ln]
