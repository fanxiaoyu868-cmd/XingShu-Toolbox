"""F5 启动编排：把 `main.py` 的过程性逻辑收进一个可命名的入口。

`main.py` 只保留 PyInstaller 相关的 sys.path / 控制台隐藏（那部分必须在导入业务包
**之前**执行，放进本模块就已经太晚），其余按顺序交给 :func:`run`。

顺序是有约束的，别调：
1. ``hide_console_windows`` 由 main.py 在导入本包前调用（windowed 打包下防子进程弹窗）；
2. QApplication 必须先于任何 QWidget；
3. 主题 `apply` 先于建窗（否则首帧闪一下默认色）；
4. `lifecycle.startup` 在建窗**之后**触发？——不，保持原实现顺序：主题后、建窗前，
   这样常驻优化不等待首屏；改动会让"启动即应用"的时序后移，勿动；
5. 自检模式下用 `os._exit` 传码：windowed bootloader 常在 Qt 退出路径上把正常 RC
   抹成 0xC0000409 等怪值，调用方以自检码为准。
"""
from __future__ import annotations

import os
import sys
from typing import Sequence

from ..log import get_logger
from . import lifecycle

logger = get_logger()


def startup(cfg_get) -> None:
    """按配置触发全部启动期后台动作（原 `main._apply_persistent_tweaks` 的编排段）。"""
    lifecycle.start_power_lock()
    lifecycle.start_persistent_tweaks(cfg_get)
    if cfg_get().get("network_optimize_on_boot", False):
        lifecycle.start_network_boot()
    # A4：这个勾选框从进仓起就只有写入方、没有消费方（勾了不会发生任何事），
    # 2026-09-16 差距报告点名为 A4，本次补上消费方 lifecycle.start_game_optimize_boot。
    lifecycle.start_game_optimize_boot(cfg_get)
    if cfg_get().get("game_session_auto", False):
        lifecycle.start_game_session_watcher(cfg_get)
    lifecycle.start_scheduler_poller()
    lifecycle.start_sched_rules()
    # 回收已退出进程留下的改动前快照（ISS-091）。这是**写盘**动作，所以给一个
    # 默认开的配置键让人能关掉它 —— 与 `start_sched_rules()` 刻意不加总开关不同：
    # 那边的「开关」就是规则本身有没有启用，这边没有任何用户意图可以推断。
    if cfg_get().get("sched_prune_on_boot", True):
        lifecycle.prune_sched_snapshots()


def _emit_selftest_summary(built: list[int], failed: list[int]) -> int:
    """把自检结论打到**当前可用**的那条流上，并返回进程退出码。

    为什么不是直接 `print(..., file=sys.stderr)`（ISS-143）：windowed 打包下
    `sys.stdout` / `sys.stderr` 都可能是 `None`，此时 print 抛 `RuntimeError: lost sys.stdout`。
    原先这句连同后面的两次 `flush()` 都排在 `os._exit()` **之前**，于是一抛就
    既不退出也丢退出码——现场表现是"自检进程永远不死"，而 `tools/build.py` 因为用
    `capture_output=True`（有管道）恰好碰不到，所以这个洞只在照文档命令手敲时才暴露。
    ⇒ 结论：任何拦在退出前的输出都必须是"写不出去就算了"，退出码不能依赖 stdio 存在。
    """
    line = f"[SELFTEST] built={len(built)} failed={len(failed)} failed_pages={failed}"
    for name, stream in (("stderr", sys.stderr), ("stdout", sys.stdout)):
        if stream is None:  # windowed 打包且没重定向：两条流都不存在，没什么可写的
            continue
        try:
            stream.write(line + "\n")
            stream.flush()
            break
        except Exception as exc:  # noqa: BLE001 — 打印失败不许改变自检结论，但必须留痕
            logger.warning("SELFTEST 摘要写入 %s 失败：%s: %s",
                           name, type(exc).__name__, exc)
    return 0 if not failed else 1


def _selftest(window) -> None:
    """逐个切换所有页面，强制懒加载每个面板并捕捉构造/导入错误。

    生产环境默认关闭（仅当显式设置 CHUDONG_SELFTEST），无副作用。
    """
    from PySide6.QtCore import QTimer

    built: list[int] = []
    failed: list[int] = []

    def _step(i: int = 0) -> None:
        n = window._stack.count()
        if i >= n:
            logger.info("SELFTEST summary: built=%d failed=%d", len(built), len(failed))
            os._exit(_emit_selftest_summary(built, failed))
            return
        try:
            window._switch_page(i, animate=False)
        except Exception:  # noqa: BLE001
            logger.exception("SELFTEST page %d build raised", i)
            failed.append(i)
        else:
            if window._page_widgets[i] is None:
                logger.error("SELFTEST page %d failed to build", i)
                failed.append(i)
            else:
                built.append(i)
        QTimer.singleShot(60, window, lambda: _step(i + 1))

    # 同 ISS-192：延后回调必须带 context（窗口本人），否则窗口被销毁后
    # `_step` 仍会开火，读 `window._stack.count()` 直接 RuntimeError。
    QTimer.singleShot(150, window, lambda: _step(0))


def run(argv: Sequence[str]) -> int:
    """构建 QApplication、应用主题、启动常驻动作、显示主窗口并进入事件循环。

    第一行先给无头 CLI 一次机会（F6）：命中就**完全不导入 PySide6、不建 QApplication**。
    分派放在这里而不是 `main.py`，是因为 main.py 的早期导入（sys.path /
    hide_console_windows）是承重结构，动它就等于动打包；本函数是唯一的正常入口。
    """
    from . import cli

    code = cli.dispatch(argv)
    if code is not None:
        return code

    # 单实例互斥：**在 CLI 分派之后**（只读命令不受窗口占用影响），
    # 在 QApplication 之前（拿不到所有权就不必起 Qt）。
    # 依据：FlexCore 技术文档 §2.9「全局所有权」——两个实例同时施加保留域会互相覆盖。
    from .single_instance import acquire as _acquire_single, \
        notify_already_running as _notify_running

    got, why = _acquire_single()
    if not got:
        _notify_running(why)
        return 0

    from PySide6.QtWidgets import QApplication

    from ... import __app_name__
    from ..app import MainWindow
    from ..config import get_config
    from ..icons import app_icon
    from ..theme import apply

    app = QApplication(list(argv))
    app.setApplicationName(__app_name__)
    app.setOrganizationName("XingShu")
    app.setWindowIcon(app_icon())

    theme = apply(app)
    logger.info("%s started (theme=%s)", __app_name__, theme)

    # ISS-207（C2）：启动时只读枚举未收口事务并告警。**不自动重放** ——
    # 现有写入步骤只有内存 restore 闭包，没有可序列化的恢复描述，
    # 擅自「改回原值」的风险大于收益；恢复必须显式提供执行器。
    from .journal import warn_on_startup

    warn_on_startup()

    startup(lambda: get_config())

    window = MainWindow()
    window.show()

    if os.environ.get("CHUDONG_SELFTEST"):
        _selftest(window)

    return app.exec()
