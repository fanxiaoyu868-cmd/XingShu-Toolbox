r"""应用层取用服务层的**唯一通道**：键 → 惰性工厂注册表（依赖倒置，一期分层）。

为什么需要它
------------
分层规则（``tests/verify_layering.py`` 从一期起钉住）：应用层（``core/framework``）
不得 import 服务层/页面层（``modules.*``）。但 F4 生命周期要触发「电源锁 / 调度轮询 /
游戏会话」等业务动作、F6 CLI 要调「健康体检 / 驱动盘点」等只读实现——这些天然要
跨到服务层。

解法不是「到函数里再 import」：那只是把环藏进函数体，AST 照样看得见
（2026-10-07 实测：全仓函数内惰性导入 71 处，靠它绕出的环远多于静态层）。
真正的解法是**依赖倒置**：

* 应用层只声明"我要什么"——一个字符串键，本模块即注册表；
* 服务层在 ``modules/runtime_bindings.py`` 里登记"我提供什么"。登记项是**惰性工厂**：
  登记期不导入任何引擎，取用时才 import——单个引擎坏掉只影响它自己的动作，
  与原先函数内惰性导入的隔离语义完全一致；
* 入口层（``main.py``）在 ``bootstrap.run()`` 之前 import 那份登记完成接线；
  测试/门禁直调生命周期函数前同样先登记（``tests/_env_guard.py`` 已统一接线）。

工厂返回**模块对象**而不是函数：与原先 ``from ...modules.X import Y as mod`` 的语义
逐点一致——对真实模块属性打桩的测试（``mock.patch.object(hypomux, "get_proxy", ...)``）
拿到的是同一个 ``sys.modules`` 里的模块对象，桩照常生效。

键的完整性有测试钉住（``tests/test_layering.py``）：lifecycle / cli 源码里引用的每个键
必须恰好有一份登记，多键少键都红——键是字符串，没有这道闸它就是第二份真相。
"""
from __future__ import annotations

from typing import Any, Callable

Factory = Callable[[], Any]

_PROVIDERS: dict[str, Factory] = {}


def register_providers(mapping: dict[str, Factory], *, _replace: bool = False) -> None:
    """批量登记。默认**不覆盖**已有键（重复登记多半是两处接线在打架，早暴露早好）。"""
    if _replace:
        _PROVIDERS.clear()
    for key, factory in mapping.items():
        if key in _PROVIDERS and _PROVIDERS[key] is not factory:
            raise ValueError(f"提供方键重复登记且工厂不同：{key!r}")
        _PROVIDERS[key] = factory


def provider(key: str) -> Any:
    """取用：执行该键的惰性工厂并返回其产物（通常是模块对象）。

    未登记 → ``KeyError``，消息里列出全部已登记键——让"忘了接线"一眼可诊，
    而不是一条不含方向的裸 KeyError。调用方（lifecycle/cli）的既有 try/except
    会把它与原先的 ImportError 同样处理：记日志、动作降级，不炸进程。
    """
    try:
        factory = _PROVIDERS[key]
    except KeyError:
        raise KeyError(
            f"应用层提供方未登记：{key!r}（已登记 {len(_PROVIDERS)} 个："
            f"{', '.join(sorted(_PROVIDERS)) or '无'}）。"
            "入口层应 import modules.runtime_bindings 完成接线；测试请先 import _env_guard。"
        ) from None
    return factory()


def registered_keys() -> tuple[str, ...]:
    """当前已登记的键（排序），供测试与诊断。"""
    return tuple(sorted(_PROVIDERS))


def reset_providers() -> None:
    """清空注册表。**仅供测试**的隔离手段，产品代码不得调用。"""
    _PROVIDERS.clear()
