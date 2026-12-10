r"""LIVE 脚本的自拒护栏（ISS-152）。

**为什么需要这一份**：`tests/run_all.py` 里有 `LIVE_SCRIPTS` 与
`STATE_CHANGING_SCRIPTS` 两份名单，`--quick`/`--all` 会避开它们、只有 `--live` 才收。
但那只是**收录面**的分类 —— 名单管不住 `python tests/verify_nvdrs.py` 这一行命令，
而 `verify_nvdrs.py` 真写 NVIDIA DRS 设置。2026-10-12 我自己就是这么绕过去的
（当时只是想确认 ANSI 口径改动在真驱动上读得对不对，直接点了那个脚本），
护栏在名单里、执行面零防线，等于没有护栏。

`run_all.py` 自己的注释早就写过同一句道理：
「靠『别人记得写黑名单』来保证安全不是保证」—— 这里只是把那句话往下推一层。

沿用 v1.2.39 / ISS-001 已定型的约定：`verify_restore_all_idempotent` 默认 dry-run、
真实路径要显式 `JIN_ALLOW_RESTORE_ALL=1`。本护栏是同一个形状的通用版，
开关统一为 `CHUDONG_ALLOW_LIVE=1`，由 `run_all.py --live` 注入子进程环境。

用法（**必须放在该脚本任何 `chudong_toolbox` / `PySide6` 导入之前**，
否则被拦下时那些导入的模块级副作用已经发生 —— 这正是
`tests/exit_proxy_test.py` 的形状：它模块级就起 Qt 窗口并真实启停系统代理）：

    from _live_gate import require_live
    require_live("verify_nvdrs.py", "真实写入 NVIDIA DRS 设置")
"""
from __future__ import annotations

import os
import sys

#: 放行开关。`run_all.py --live` 会给子进程设上它。
ALLOW_ENV = "CHUDONG_ALLOW_LIVE"

#: 拒绝时的退出码：3 = 「没跑成，但不是失败」，与脚本自身的 FAIL（1）区分开。
REFUSE_EXIT = 3

MARKER = "[REFUSED]"


def live_allowed() -> bool:
    return os.environ.get(ALLOW_ENV) == "1"


def require_live(script: str, what: str) -> None:
    """没给放行开关就当场拒绝并退出，**不做任何事**。"""
    if live_allowed():
        return
    print(f"{MARKER} {script} 会{what}。")
    print(f"{MARKER} 这是 LIVE/改状态类脚本，默认拒绝直接执行 —— "
          f"跑它的正规入口是 \"$PY\" tests/run_all.py --live。")
    print(f"{MARKER} 确认要单独跑：设 {ALLOW_ENV}=1 并自行承担后果。")
    raise SystemExit(REFUSE_EXIT)
