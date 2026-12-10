"""单实例互斥：同一时刻只允许一个**会写系统**的实例在跑。

文档依据（2026-11-03 对账 FlexCore 技术文档 §2.9）：原程序用 `Global\\` 命名同步对象
做「动态隔离的全局所有权」，并同时记录 PID **与进程启动时间**（防 PID 复用）。
本仓的对应物分两层：

* **本模块**：`CreateMutexW` 命名互斥体 —— 防「两个实例同时施加保留域/调度规则」
  （各自的快照记录会互相覆盖，谁都不知道对方改了什么）；
* **既有实现**：`modules/sched/engine.proc_state_key(pid, start)` —— 防「跨实例的旧记录
  被误认成当前进程」（ISS-090/187 同族）。

边界（三条都不许动）：

1. **只约束 GUI 路径**：CLI 只读命令**不进这里**——否则窗口开着时脚本 `--status` 会被
   莫名拒绝，等于把只读能力挂在一个界面的存活上。接线点在 ``bootstrap.run`` 的
   CLI 分派**之后**。
2. **失败一律放行**：非 Windows / API 失败 / 拿不到 handle ⇒ 放行。宁可罕见多开，
   也不要"打不开"（这是启动路径，宁松不紧）。
3. **显式放行开关** ``JIN_ALLOW_MULTI=1``：诊断、双实例对比测量需要多开时用，
   并在提示文案里告诉用户这个开关存在——不让用户去猜为什么打不开第二个。

windowed 产物没有控制台：拿不到所有权时必须弹**系统消息框**（`MessageBoxW`），
否则双击毫无反应，用户会以为程序坏了。
"""
from __future__ import annotations

import ctypes
import os
import sys

from ..log import get_logger

logger = get_logger()

#: 互斥体名。带版本号：将来语义变了（比如允许"只读实例 + 一个读写实例"）时换名，
#: 不会让旧版本的判断被新版本误读。
MUTEX_NAME = "Local\\ChudongToolbox.Instance.v1"

#: ERROR_ALREADY_EXISTS
_ERROR_ALREADY_EXISTS = 183

#: 持住的 handle —— 必须有人引用，否则被 GC 关掉，互斥随进程名义释放。
_HELD: list[int] = []


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def acquire(name: str = MUTEX_NAME) -> tuple[bool, str]:
    """尝试取得单实例所有权。返回 ``(got, reason)``；``got=False`` 时 reason 可直接展示。

    放行顺序（每一条都有实测理由）：

    * ``JIN_ALLOW_MULTI``：诊断、双实例对比测量、以及**门禁的测量子进程**（见下）；
    * ``CHUDONG_SELFTEST``：自检不是"会写系统的正常实例"，它只构建页面；
    * 非 Windows / API 异常 / handle 为空：启动路径宁松不紧。

    ⚠ 2026-11-03 实测事故：`verify_ui_geometry` 在 offscreen 字体库为空时会**用 windows
    平台重跑自己**（子进程走 GUI 路径）⇒ 被互斥体挡住 ⇒ 卡在模态 MessageBoxW ⇒
    父进程等子进程 ⇒ **600 秒超时**（整条 `--quick` 变红）。所以测量子进程必须带
    ``JIN_ALLOW_MULTI=1``（该门禁已加上），并且本模块的提示框改成**带超时**（下面）。
    """
    if os.environ.get("JIN_ALLOW_MULTI"):
        return True, "JIN_ALLOW_MULTI=1，跳过单实例检查"
    if os.environ.get("CHUDONG_SELFTEST"):
        return True, "CHUDONG_SELFTEST，跳过单实例检查（自检只建页面）"
    if not sys.platform.startswith("win"):
        return True, "非 Windows 平台，跳过单实例检查"
    try:
        k32 = _kernel32()
        handle = k32.CreateMutexW(None, True, name)
        err = ctypes.get_last_error()
    except Exception as exc:  # noqa: BLE001 - 启动路径：任何异常都放行
        logger.warning("单实例检查不可用，按放行处理：%s: %s", type(exc).__name__, exc)
        return True, f"单实例 API 不可用，按放行处理（{type(exc).__name__}）"
    if not handle:
        return True, "CreateMutexW 未返回句柄，按放行处理"
    if err == _ERROR_ALREADY_EXISTS:
        from ... import __app_name__

        k32.CloseHandle(handle)
        return False, f"已经有一个{__app_name__}在运行"
    _HELD.append(int(handle))
    return True, ""


def release() -> None:
    """主动释放（正常路径不需要：进程退出由系统回收；测试与自检需要）。"""
    try:
        k32 = _kernel32()
    except Exception as exc:  # noqa: BLE001
        logger.warning("单实例释放时取不到 kernel32，按已释放处理：%s: %s",
                       type(exc).__name__, exc)
        _HELD.clear()
        return
    while _HELD:
        handle = _HELD.pop()
        try:
            k32.ReleaseMutex(handle)
            k32.CloseHandle(handle)
        except Exception as exc:  # noqa: BLE001 - 释放失败不构成启动失败
            logger.warning("单实例句柄释放失败（进程退出时系统会回收）：%s: %s",
                           type(exc).__name__, exc)


def is_held() -> bool:
    return bool(_HELD)


def notify_already_running(reason: str) -> None:
    """windowed 产物没有控制台：用系统消息框告知，否则双击表现为"没反应"。

    **必须带超时**：无人值守/自动化场景（门禁子进程、CI）里模态框会永久阻塞——
    实测把 `verify_ui_geometry` 卡到 600 秒超时。优先用 `MessageBoxTimeoutW`
    （user32 导出，未文档化但长期存在），取不到就退回 `MessageBoxW` 并接受风险
    只发生在人工可见的启动路径。
    """
    text = (f"{reason}。\n\n"
            "为避免两个实例互相覆盖对调度设置/保留域的改动，本进程退出。\n"
            "如果你确实需要并行运行（诊断、对比测量），设置环境变量 "
            "JIN_ALLOW_MULTI=1 后再启动。")
    try:
        from ... import __app_name__

        u32 = ctypes.windll.user32
        fn = getattr(u32, "MessageBoxTimeoutW", None)
        if fn is not None:
            # (hwnd, text, caption, type, wLanguageId, dwMilliseconds)
            fn(None, text, __app_name__, 0x40, 0, 8000)
        else:
            u32.MessageBoxW(None, text, __app_name__, 0x40)
    except Exception as exc:  # noqa: BLE001 - 消息框失败也不能让进程崩
        logger.warning("提示框弹不出来（用户可能不知道第二个实例为何没启动）：%s: %s",
                       type(exc).__name__, exc)
