"""游戏进程侦测：匹配 profile 的 exe 出现时应用深度配置（B 轮）。

用 ``tasklist`` 轮询（无第三方依赖）。进程级**单例**（:func:`get_shared_watcher`），
避免 ``main.py`` 开机后台线程与首页 UI 定时器各建一份导致同一 exe 双 apply。
应用失败不重试风暴：同一 exe 在进程存活期间只应用一次。
"""
from __future__ import annotations

import subprocess
import threading

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS
from . import engine

logger = get_logger()

#: 进程级共享 watcher（开机自动 + 首页手动共用；绝不再建第二份）。
_shared: "GameSessionWatcher | None" = None
_shared_lock = threading.Lock()

#: 旧默认 UI/watcher 间隔 5s；feat/perf 默认放缓为 8s（config 可覆盖）。
DEFAULT_INTERVAL_MS = 8000


def _default_interval_ms() -> int:
    """watcher 轮询间隔（ms）：config ``poll_interval_gs_ms``，默认 8s，下限 1s。"""
    try:
        from ...core.config import poll_interval_ms

        return poll_interval_ms("gs")
    except Exception:  # noqa: BLE001
        return DEFAULT_INTERVAL_MS


def running_exes() -> set[str]:
    """返回当前运行中的可执行文件名集合（小写）。

    ``tasklist`` 子进程 timeout=15s；调用方（watcher.tick）用非阻塞锁串行化，
    **不会**因本函数超时产生忙等或任务堆积。
    """
    try:
        r = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            encoding=CMD_ENCODING,
            errors=CMD_ERRORS,
            check=False,
            timeout=15,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("tasklist failed: %s", exc)
        return set()
    names: set[str] = set()
    for line in (r.stdout or "").splitlines():
        # CSV: "name.exe","pid",...
        if '"' not in line:
            continue
        name = line.split('"', 2)[1].strip().lower()
        if name.endswith(".exe"):
            names.add(name)
    return names


def get_shared_watcher(
    *,
    interval_ms: int | None = None,
    restore_power_on_exit: bool | None = None,
    restore_network_on_exit: bool | None = None,
    restore_adapter_on_exit: bool | None = None,
) -> "GameSessionWatcher":
    """返回进程级唯一 watcher；首次调用可传参，后续调用忽略重建参数。

    ``interval_ms=None`` 时读 config 默认（feat/perf：8s）。非阻塞 tick 锁 +
    tasklist timeout 15s，无忙等。
    """
    global _shared
    with _shared_lock:
        if _shared is None:
            if interval_ms is None:
                interval_ms = _default_interval_ms()
            try:
                from ...core.config import get_config

                cfg = get_config()
            except Exception:  # noqa: BLE001
                cfg = {}
            if restore_power_on_exit is None:
                restore_power_on_exit = bool(cfg.get("game_session_restore_exit", True))
            if restore_network_on_exit is None:
                restore_network_on_exit = bool(
                    cfg.get("game_session_restore_network", True)
                )
            if restore_adapter_on_exit is None:
                restore_adapter_on_exit = bool(
                    cfg.get("game_session_restore_adapter", True)
                )
            _shared = GameSessionWatcher(
                interval_ms=interval_ms,
                restore_power_on_exit=bool(restore_power_on_exit),
                restore_network_on_exit=bool(restore_network_on_exit),
                restore_adapter_on_exit=bool(restore_adapter_on_exit),
            )
        return _shared


class GameSessionWatcher:
    """进程轮询 → 命中 profile 则 apply 一次；退出时可选回切电源/网络/网卡。"""

    def __init__(
        self,
        interval_ms: int | None = None,
        *,
        restore_power_on_exit: bool = True,
        restore_network_on_exit: bool = True,
        restore_adapter_on_exit: bool = True,
    ):
        self._interval_ms = int(interval_ms) if interval_ms is not None else _default_interval_ms()
        self._restore_power_on_exit = restore_power_on_exit
        self._restore_network_on_exit = restore_network_on_exit
        self._restore_adapter_on_exit = restore_adapter_on_exit
        self._active: set[str] = set()  # 已应用过且仍应视为「进行中」的 exe
        self._last_result: dict | None = None
        self._last_exit: dict | None = None
        self._stopped = False
        #: ISS-030/P1：串行化 tick —— GUI 定时器与后台守护线程两路都会调用，
        #: 此前无锁，两线程可同时判定「未应用」→ 双 apply。
        self._tick_lock = threading.Lock()

    @property
    def interval_ms(self) -> int:
        """当前 watcher 轮询间隔（ms）；与 config 默认/UI 对齐。"""
        return self._interval_ms

    @property
    def last_exit(self) -> dict | None:
        return self._last_exit

    @property
    def stopped(self) -> bool:
        return self._stopped

    def stop(self) -> None:
        """请求停止后台 tick 循环（ISS-022）；不回切系统状态。

        ISS-034/P2：置标志后等待进行中的 tick 结束，避免退出清理与 tick
        并发写电源/网络。
        """
        self._stopped = True
        self.wait_idle(timeout=5.0)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """等待进行中的 tick 结束（ISS-034/P2）。

        通过 ``_tick_lock`` 做一次空等待：取得锁后立即释放，表示当前无 tick
        在跑。退出清理应在 ``stop()`` 后、``restore_all_sessions`` 前调用。
        超时或无法取得锁时返回 ``False``。
        """
        if timeout is None:
            ok = self._tick_lock.acquire()
        else:
            ok = self._tick_lock.acquire(timeout=timeout)
        if ok:
            self._tick_lock.release()
        return ok

    def tick(self) -> dict | None:
        """执行一次侦测；有新命中并应用时返回 apply 结果，否则 None。

        游戏退出时的回切结果写入 ``last_exit``，本方法仍只返回「新应用」。

        ⚠ **ISS-029/P1（2026-09-14 修复）**：整个 tick 做**异常隔离** ——
        此前异常会穿透到 ``main.py`` 守护循环的外层 try，导致 daemon 线程
        **永久退出**（自动应用静默失效、无重启、无 UI 提示）。
        ⚠ **ISS-030/P1**：用**非阻塞锁**串行化，拿不到锁说明另一路正在 tick，
        直接跳过本轮（比排队更安全，避免堆积与重复 apply）。
        """
        if not self._tick_lock.acquire(blocking=False):
            logger.debug("tick skipped: 另一路正在 tick")
            return None
        try:
            return self._tick_inner()
        except Exception:  # noqa: BLE001 - 单轮失败绝不能终止轮询线程
            logger.exception("game session tick failed（本轮跳过，轮询线程继续）")
            return None
        finally:
            self._tick_lock.release()

    def _tick_inner(self) -> dict | None:
        """tick 的实际主体（由 :meth:`tick` 串行化并隔离异常后调用）。"""
        live = running_exes()
        profiles = engine.load_profiles()
        exited = {e for e in self._active if e not in live}
        self._active = {e for e in self._active if e in live}
        if exited:
            for exe in sorted(exited):
                msgs: list[str] = []
                ok_all = True
                noop_all = True
                if self._restore_power_on_exit:
                    r = engine.restore_power_to_before(exe)
                    msgs.append(r.get("msg", ""))
                    ok_all = ok_all and bool(r.get("ok"))
                    noop_all = noop_all and bool(r.get("noop"))
                    logger.info(
                        "game session exit power %s: ok=%s %s",
                        exe, r.get("ok"), r.get("msg"),
                    )
                if self._restore_network_on_exit:
                    r = engine.restore_network_to_before(exe)
                    msgs.append(r.get("msg", ""))
                    ok_all = ok_all and bool(r.get("ok"))
                    noop_all = noop_all and bool(r.get("noop"))
                    logger.info(
                        "game session exit network %s: ok=%s %s",
                        exe, r.get("ok"), r.get("msg"),
                    )
                if self._restore_adapter_on_exit:
                    r = engine.restore_adapter_to_before(exe)
                    msgs.append(r.get("msg", ""))
                    ok_all = ok_all and bool(r.get("ok"))
                    noop_all = noop_all and bool(r.get("noop"))
                    logger.info(
                        "game session exit adapter %s: ok=%s %s",
                        exe, r.get("ok"), r.get("msg"),
                    )
                r_sched = engine.restore_sched_to_before(exe)
                if not r_sched.get("noop"):
                    msgs.append(r_sched.get("msg", ""))
                    ok_all = ok_all and bool(r_sched.get("ok"))
                    noop_all = False
                    logger.info(
                        "game session exit sched %s: ok=%s %s",
                        exe, r_sched.get("ok"), r_sched.get("msg"),
                    )
                if msgs or not noop_all:
                    self._last_exit = {
                        "exe": exe,
                        "ok": ok_all,
                        "noop": noop_all,
                        "msg": "；".join(m for m in msgs if m),
                    }
        for p in profiles:
            exe = p["exe"]
            if not exe or exe in self._active:
                continue
            if exe not in live:
                continue
            logger.info("game session hit: %s", p.get("name") or exe)
            r = engine.apply_profile(p)
            self._active.add(exe)
            self._last_result = {
                "exe": exe,
                "name": p.get("name") or exe,
                "ok": bool(r.get("ok")),
                "msg": r.get("msg", ""),
            }
            return self._last_result
        return None

    def reset(self) -> None:
        self._active.clear()
