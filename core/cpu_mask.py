# -*- coding: utf-8 -*-
"""「64 位亲和性掩码 ↔ 逻辑处理器编号」的**唯一**一份实现（ISS-166 → S1 扩面）。

为什么在 `core/` 而不是留在 `modules/sched/engine.py`
----------------------------------------------------
ISS-166 把 `engine.py` 里手写的四份收成一份时，把判据的射程也写成了「只扫 engine.py，
别处若长出新的掩码手写，要靠 review 或将来把 helper 提到 `core/` 后再扩面」。
本模块就是那次"将来"：S1 的编译器（`modules/sched/compiler.py`）**必须**产出一个掩码，
而它被要求零 Win32、零 IO —— 于是不能去 import `engine`（那里 `ctypes`/`winreg` 是模块级导入）。
留两个选择：编译器自己再手写一份（那就是第五份），或把 helper 提到一个纯模块。
选后者。**扩面当天就量到第五份**：`core/cpu_topology.py` 里
`[i for i in range(64) if (mask >> i) & 1]` —— 同一件事、另一种写法、另一份实现。

判据：`tests/test_sched_mask_single_source.py`（全产品代码扫 `1 << 非常量` / `range(64)` /
掩码文件里的 `(x >> y) & 1`，并钉「这两个函数名全仓只许在本模块定义」）。

不做的事：不缓存、不校验编号是否在本机拓扑里（那是调用方的职责，
`_write_affinity` 已经拿 `cpu_threads()` 逐编号拒过一遍）。
"""
from __future__ import annotations

from collections.abc import Iterable

#: 一个处理器组的掩码宽度（`GROUP_AFFINITY.Mask` 是 `KAFFINITY` = 64 位）
MASK_BITS = 64


def logicals_to_mask(logicals: Iterable[int]) -> int:
    """把逻辑处理器编号并成 64 位亲和性掩码。

    越界编号一律抛 `ValueError`：手写版本遇到 `n >= 64` 会**静默**产生一个高位被丢弃的
    掩码（Python 整数无上限），于是「绑 70 号核」变成「绑 6 号核」—— 而写完还要回读，
    两处都用同一份错口径时连回读都对得上，错得看不出来。
    """
    mask = 0
    for n in logicals:
        if not 0 <= int(n) < MASK_BITS:
            raise ValueError(f"逻辑处理器编号越界（须 0-{MASK_BITS - 1}）：{n}")
        mask |= 1 << int(n)
    return mask


def mask_to_logicals(mask: int | None) -> list[int]:
    """把掩码拆回升序的编号列表。

    `None` 与 `0` 都返回空表，但**含义由调用方区分**（ISS-059 口径）：
    `None` 通常是「没读到」，`0` 是「读到了空集合」。这里不做三态判定，
    只保证不抛、不猜。
    """
    if not mask:
        return []
    return [bit for bit in range(MASK_BITS) if int(mask) & (1 << bit)]
