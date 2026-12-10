r"""服务层向应用层登记实现（F4 生命周期 / F6 CLI 的依赖倒置接线）。

方向说明
--------
本模块在 ``modules/`` 之下，import ``core.framework.hooks`` 是**向下依赖**，合法；
反过来 ``core/framework`` import 本模块是**向上依赖**，被
``tests/verify_layering.py`` 禁止。所以接线动作（import 本模块 → 触发登记）只能由
**入口层**做：``main.py`` 在 ``bootstrap.run()`` 之前 import 一次；
测试环境由 ``tests/_env_guard.py`` 统一接线。

为什么登记的是**惰性工厂**（调用时才 import），而不是在这里把引擎全部 import 一遍：

* 保持与原实现逐点一致的故障隔离——原先 lifecycle/cli 每个动作函数内各自惰性导入，
  一个引擎 import 失败只影响那一个动作（被调用方的 try/except 接住、记日志）；
  登记期 eager import 会把"一个引擎坏"放大成"整个登记失败、全部动作失效"。
* 保持 headless CLI 的按需导入——``--timer`` 不该为了取 ``timer_engine`` 把
  drivers / profiles / audit 七个引擎全拉起来。

工厂返回**模块对象**：与原先 ``from ...modules.X import Y as mod`` 的取用语义逐点
一致（含 sys.modules 打桩兼容，见 :mod:`core.framework.hooks` 的 docstring）。

键的完整性：``tests/test_layering.py`` 把 lifecycle.py / cli.py 源码里
``hooks.provider("...")`` 引用的键与本表做 AST 交叉核对，多键少键都红。
"""
from __future__ import annotations

import importlib
from typing import Any, Callable

from ..core.framework import hooks


def _mod(qualname: str) -> Callable[[], Any]:
    """惰性取模块：``_mod("modules.health.engine")`` → 返回该模块的零参工厂。

    ``chudong_toolbox.`` 前缀在本函数内补齐——登记表里只写仓内相对名，
    与 lifecycle/cli 原先的相对导入书写习惯一致，肉眼可对照。
    """
    full = "chudong_toolbox." + qualname

    def _factory() -> Any:
        return importlib.import_module(full)

    return _factory


#: 键 → 惰性工厂。键按"使用方前缀 + 模块路径"命名，与源码里的取用点一一对应。
BINDINGS: dict[str, Callable[[], Any]] = {
    # --- F4 生命周期（core/framework/lifecycle.py） -------------------------
    "boot.power.lock_service": _mod("modules.power.lock_service"),
    "boot.scheduler.engine": _mod("modules.scheduler.engine"),
    "boot.sched.enforce": _mod("modules.sched.enforce"),
    "boot.sched.presets": _mod("modules.sched.presets"),
    "boot.sched.engine": _mod("modules.sched.engine"),
    "boot.network.optimizer": _mod("modules.network.optimizer"),
    "boot.tweaks.registry_tweaks": _mod("modules.tweaks.registry_tweaks"),
    "boot.power.manager": _mod("modules.power.manager"),
    "boot.power.profiles": _mod("modules.power.profiles"),
    "boot.tweaks.win32sched": _mod("modules.tweaks.win32sched"),
    "boot.gamesession.engine": _mod("modules.gamesession.engine"),
    "boot.gamesession.watcher": _mod("modules.gamesession.watcher"),
    "exit.network.hypomux": _mod("modules.network.hypomux"),
    # --- F6 无头 CLI（core/framework/cli.py，全部只读命令） -----------------
    "cli.health.engine": _mod("modules.health.engine"),
    "cli.gpu.nvdrs": _mod("modules.gpu.nvdrs"),
    "cli.tweaks.rt.timer_engine": _mod("modules.tweaks.rt.timer_engine"),
    "cli.audit.engine": _mod("modules.audit.engine"),
    "cli.drivers.engine": _mod("modules.drivers.engine"),
    "cli.tweaks.rollback_report": _mod("modules.tweaks.rollback_report"),
    "cli.profiles.engine": _mod("modules.profiles.engine"),
    "cli.sched.planner": _mod("modules.sched.planner"),
    "cli.power.unlock": _mod("modules.power.unlock"),
    "cli.tweaks.services": _mod("modules.tweaks.services"),
}


def register() -> None:
    """把本表登记进应用层注册表（幂等：同键同工厂重复登记无害）。"""
    hooks.register_providers(BINDINGS)
