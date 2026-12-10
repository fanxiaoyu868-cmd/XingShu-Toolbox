# -*- coding: utf-8 -*-
r"""F2 事务 journal 的**生产接线**（ISS-207，C2）。

C1 已在 `write_txn.py` 实现落盘与冷启动重放，但 `journal_dir` 默认关闭 ——
生产路径从未传它，等于源码有机制、产品没有机制。本模块把三件事接到产品上：

1. :func:`default_journal_dir` —— 生产落点 ``%LOCALAPPDATA%\烬工具箱\txn``；
2. :func:`pending_summary` / :func:`warn_on_startup` —— 启动时**只读**枚举残留并告警；
3. :func:`recover_pending` —— 显式重放入口，调用方必须自己提供 ``restorer``。

**边界（如实写清）**：现有 `OperationStep` 只带内存 ``restore`` 闭包、没有可序列化的
``restore_spec``，所以生产侧残留会被 `write_txn.replay_pending` 计入 ``unrecoverable``。
本模块**不在启动时自动改系统**：自动回滚需要声明式恢复描述与经过实机验证的执行器，
在那之前擅自写回原值的风险大于收益。能自动重放的只有将来显式声明了 ``restore_spec`` 的步。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from ..log import get_logger
from ..paths import app_data_path
from .write_txn import pending_journals, replay_pending

logger = get_logger()

__all__ = ["default_journal_dir", "pending_summary", "warn_on_startup",
           "recover_pending"]


def default_journal_dir() -> Path:
    """生产落点；路径部件由 `core.paths._check_part` 校验，绝不落到 CWD。"""
    return Path(app_data_path("txn"))


def pending_summary() -> dict:
    """只读枚举未收口事务，返回可打印的计数与 id 清单。"""
    entries = pending_journals(default_journal_dir())
    steps = [s for e in entries for s in (e.get("steps") or [])]
    recoverable = sum(1 for s in steps
                      if isinstance(s.get("restore_spec"), dict))
    return {
        "transactions": len(entries),
        "steps": len(steps),
        "recoverable": recoverable,
        "unrecoverable": len(steps) - recoverable,
        "ids": [str(e.get("txn_id") or "") for e in entries],
    }


def warn_on_startup() -> dict:
    """GUI 启动钩子：**只告警，不改系统**。有残留时日志里点名数量与处理路径。"""
    summary = pending_summary()
    if summary["transactions"]:
        logger.warning(
            "检测到 %d 笔未收口写入事务（%d 步，其中 %d 步需人工处理）；"
            "可用 `--journal-status` 查看，恢复需显式提供执行器",
            summary["transactions"], summary["steps"],
            summary["unrecoverable"])
    return summary


def recover_pending(restorer: Callable[[dict], bool]) -> dict:
    """显式重放：只有带 ``restore_spec`` 的步会被自动恢复，其余如实上报。

    ``restorer`` 由调用方注入 —— 本模块不内置任何写注册表/服务的实现，
    这样「谁把系统改回去了」永远可追，也便于单测用 mock 验证逆序与失败保留。
    """
    return replay_pending(default_journal_dir(), restorer)
