# -*- coding: utf-8 -*-
"""调度规则的执行侧：常驻轮询，把「进程名 → 方案」真的落到进程上。

判定与执行分开（本文件分成两半的原因）
--------------------------------------
常驻自动应用最容易出的两类事故，都不需要真起线程就能验，所以先写成纯函数：

1. **对同一批 pid 反复重写**：每 5 秒一次就是每分钟 12 次开进程句柄 + 12 条审计记录，
   而且第一次之后值已经一样，"成功"是假的。⇒ ``plan()`` 用 `applied` 集合去重，
   并在每轮结束时**剔除已退出的 pid**（否则 pid 复用会漏掉新进程）。
2. **把规则套到系统关键进程上**：用户可以写一条 ``svc*.exe`` 这样的**通配**规则
   （``*`` / ``?``，见 :func:`rule_matches`），也可能直接给 ``svchost.exe`` 建规则，
   自动绑定会让机器不稳。⇒ ``PROTECTED`` 名单是**硬闸**：它在建 ``by_name`` 时就把
   受保护进程滤掉，所以通配规则也命中不到它们；规则键本身是受保护名时同样跳过。
   ⚠ 这张名单**只管无人看管的自动路径**：界面上手动点「应用」仍然按原有规则
   （管理员 + 二次确认 + 回读 + 可恢复），因为那是用户当着面做的决定。
   另外 :func:`rule_is_too_broad` 拒掉「字面部分少于 3 个字符」的通配键
   （``*.exe`` 这种一键绑全机的写法多半是手滑，而它一旦套错要逐个进程回滚）。
3. **退出侧只看内存**：``_applied`` 是本进程的集合，而改动跟着**进程寿命**走。
   重启工具后内存全空，磁盘上的 ``sched_state.json`` 却还记着「这个 pid 是我们改的、
   原值是什么」⇒ 只看内存的「退出报告 / 退出恢复 / 托盘一键恢复」会返回空串，
   把「我们没读到」演成「这台机器上没有本工具的改动」（ISS-089）。
   ⇒ ``exit_targets()`` 一律取 **磁盘 ∪ 内存**，并要求快照里的进程名与当前一致
   才允许**自动**恢复（pid 会被 Windows 复用）。

失败要留下可见的痕迹：规则连续失败（没管理员、方案被删、跨组机器）会把原因写回
``last_error`` 并**停用该规则的自动重试**，而不是每 5 秒刷一条同样的审计。
"""
from __future__ import annotations

import fnmatch
import os
import threading

from ...core.log import get_logger
from . import engine, presets

logger = get_logger()

#: 轮询间隔（秒）。5s 足够"启动游戏后几秒内生效"，又不会忙等。
POLL_INTERVAL_S = 5.0

#: 永不**自动**套规则的进程名（小写比较）。含 pid 4 / pid 0 两个伪进程。
PROTECTED = frozenset({
    "system", "registry", "memory compression process",
    "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe",
    "svchost.exe", "winlogon.exe", "dwm.exe", "explorer.exe",
    "fontdrvhost.exe", "taskhostw.exe", "sihost.exe", "runtimebroker.exe",
})

_poller: threading.Thread | None = None
_stop = threading.Event()
_lock = threading.Lock()

#: 本轮进程内已经套过方案的 pid（不持久化：重启工具后允许再套一次，
#: 因为进程可能已经换了，而重启本身也是用户重新确认意图的一次机会）
_applied: set[int] = set()


#: 永不允许进入**无人看管路径**的进程优先级档位（`SetPriorityClass` 的取值）。
#: 只有「实时」一个：它抢占有的是包括磁盘与网络驱动中断路径在内的一切 —— 一个进程在
#: 没人看着的时候被提到实时，代价是**整台机器假死**（要重启才恢复），不是这一个游戏卡。
#: 其余档位最坏也只是互相抢 CPU，所以这里不多管。
#: 取值不手抄：从 `engine.PRIORITY_CLASSES` 里按**档位名**取，档位表改了这条跟着动。
UNATTENDED_FORBIDDEN_PRIORITIES = frozenset({engine.PRIORITY_CLASSES["实时"]})


def unattended_refusal(priority) -> str:
    """这条规则能不能自动应用。返回拒绝理由，空串 = 可以。

    拒的是**整条规则**，不是"把优先级这一步偷偷去掉、其余照套"：用户存的是
    「绑这几个核 + 实时」，只执行前一半就是替他改决定（ISS-182 那条"确认 A 执行 B"
    的教训在自动路径上更严重 —— 连当场反对的机会都没有）。
    """
    if priority in UNATTENDED_FORBIDDEN_PRIORITIES:
        return ("档位「实时」不允许自动应用：它会抢占磁盘与网络驱动的中断路径，"
                "无人看管时把进程提到实时，卡住的是一台机器而不是一个游戏；"
                "要用实时请在应用调度页当面点（那条路径有管理员与二次确认）")
    return ""


def rule_is_too_broad(key: str) -> bool:
    """通配键的字面部分是否短到会「一把绑全机」。

    只判通配键：精确键（``foo.exe``）本来就是用户一个个打出来的，不在这里管。
    ``*`` / ``?`` 与扩展名都不算字面部分 —— ``*.exe`` 的字面部分是空的，
    ``s*.exe`` 也只剩 1 个字符（``s``），两条都拦；``svc*.exe``（``svc`` = 3）放过。
    拦的理由是可逆性而不是对错：绑错一个进程能恢复，绑错整台机器的每一个进程
    意味着要逐进程回滚，而自动路径没有人当场看着（第 2 条事故的同一条理由）。
    """
    if "*" not in key:
        return False        # 只有 `*` 才有"一把绑全机"的量级；`?` 只吃一个字符
    literal = key.split(".", 1)[0]
    for ch in "?*":
        literal = literal.replace(ch, "")
    return len(literal) < 3


def _has_wildcard(key: str) -> bool:
    return "*" in key or "?" in key


def rule_matches(name: str, key: str) -> bool:
    """纯判定：进程名 ``name`` 是否被规则键 ``key`` 命中。

    默认仍是精确相等；只有键里带 ``*`` / ``?`` 才按通配匹配（fnmatch 语义）。
    两者都已由调用方小写归一（规则键走 :func:`presets.norm_exe`，进程名在
    :func:`plan` 里 ``lower()``），所以这里用大小写敏感的 ``fnmatchcase``——
    再忽略一次大小写就会把「谁归一化」这件事变成两份口径。
    """
    if not name or not key:
        return False
    if _has_wildcard(key):
        return fnmatch.fnmatchcase(name, key)
    return name == key


def plan(rules: list[dict], processes: list[dict], applied: set[int] | None = None,
         self_pid: int | None = None) -> list[tuple[str, int]]:
    """纯判定：返回 ``[(规则键/进程名, pid), ...]``——这一轮该动手的目标。

    规则键用 ``rule["exe"]`` 原样带出，调用方据此回查方案与写错误。
    """
    applied = _applied if applied is None else applied
    self_pid = os.getpid() if self_pid is None else self_pid
    by_name: dict[str, list[int]] = {}
    for p in processes:
        name = str(p.get("name") or "").lower()
        pid = int(p.get("pid") or 0)
        if not name or pid <= 4 or pid == self_pid or name in PROTECTED:
            continue     # pid 0/4 是 Idle/System，名字可能被任何程序伪装
        by_name.setdefault(name, []).append(pid)

    out: list[tuple[str, int]] = []
    for rule in rules:
        exe = str(rule.get("exe") or "").lower()
        if not exe or not rule.get("enabled") or not rule.get("preset"):
            continue
        if exe in PROTECTED:
            continue                      # 双保险：规则键本身也不许是系统进程
        if rule_is_too_broad(exe):
            continue                      # `*.exe` 这类一键绑全机的写法多半是手滑
        for name, pids in by_name.items():
            # by_name 已经把 PROTECTED 与 pid<=4 滤掉了 ⇒ 通配规则也命中不到系统进程
            if not rule_matches(name, exe):
                continue
            for pid in pids:
                if pid not in applied:
                    out.append((exe, pid))
    return out


def prune(processes: list[dict]) -> None:
    """丢掉已退出进程的 pid，否则 pid 被复用时会漏掉新起的同名进程。"""
    alive = {int(p.get("pid") or 0) for p in processes}
    _applied.intersection_update(alive)


def tick(now: dict | None = None, processes: list[dict] | None = None) -> list[str]:
    """走一轮。返回人类可读的动作行（供日志与测试断言），不做静默吞。"""
    rules = presets.list_rules()
    wanted = [(exe, pid) for exe, pid in plan(rules, processes or engine.list_processes())]
    if not wanted:
        return []
    threads = now if now is not None else engine.topology().get("threads") or []
    lines: list[str] = []
    by_exe = {str(r.get("exe") or "").lower(): r for r in rules}
    for exe, pid in wanted:
        rule = by_exe.get(exe) or {}
        res = presets.resolve(str(rule.get("preset") or ""), threads)
        if not res.get("ok"):
            # 结构性失败（方案被删、换机后指纹不符）重试永远不会突然变好，
            # 所以**停用**它：不停用就是每 5 秒刷一条一样的审计、界面永远挂着同一条错。
            msg = res.get("msg") or "方案不可用"
            presets.mark_rule_error(exe, msg)
            presets.set_rule_enabled(exe, False)
            lines.append(f"{exe}(pid {pid}) 失败并停用：{msg}")
            logger.warning("sched rule %s skipped and disabled: %s", exe, msg)
            continue
        refusal = unattended_refusal(res.get("priority"))
        if refusal:
            # 这是**结构性**拒绝而不是"这次没写成"：等 5 秒再试不会突然变安全 ⇒ 与
            # 方案被删同一种处理（记原因 + 停用），让界面看得见、审计不刷屏。
            presets.mark_rule_error(exe, refusal)
            presets.set_rule_enabled(exe, False)
            lines.append(f"{exe}(pid {pid}) 拒绝自动应用并停用：{refusal}")
            logger.warning("sched rule %s blocked on the unattended path: %s", exe, refusal)
            continue
        applied = engine.apply(pid, logicals=res.get("logicals"),
                               priority=res.get("priority"), io=res.get("io"),
                               memory=res.get("memory"))
        if applied.get("ok"):
            _applied.add(pid)
            presets.mark_rule_error(exe, "")
            lines.append(f"{exe}(pid {pid}) 已套用方案「{rule.get('preset')}」")
        else:
            # 失败原因写回规则并停用它：不停用就会每 5 秒刷一条同样的审计
            msg = applied.get("msg") or "应用失败"
            presets.mark_rule_error(exe, msg)
            presets.set_rule_enabled(exe, False)
            lines.append(f"{exe}(pid {pid}) 失败并停用：{msg}")
            logger.warning("sched rule %s failed, disabled: %s", exe, msg)
    return lines


def _loop() -> None:
    while not _stop.is_set():
        try:
            procs = engine.list_processes()
            prune(procs)
            for line in tick(processes=procs):
                logger.info("sched rule: %s", line)
        except Exception as exc:  # noqa: BLE001 - 轮询线程不许把异常抛出去，但必须留痕
            logger.warning("sched poller tick failed: %s: %s", type(exc).__name__, exc)
        _stop.wait(POLL_INTERVAL_S)


def start_poller() -> bool:
    """启动常驻轮询线程（幂等）。返回本次是否新启动。"""
    global _poller
    with _lock:
        if _poller is not None and _poller.is_alive():
            return False
        _stop.clear()
        _poller = threading.Thread(target=_loop, daemon=True, name="jin-sched-rules")
        _poller.start()
        logger.info("sched rule poller started (interval=%ss)", POLL_INTERVAL_S)
        return True


def stop_poller(timeout: float = 2.0) -> None:
    global _poller
    _stop.set()
    with _lock:
        thread = _poller
        _poller = None
    if thread is not None and thread.is_alive():
        thread.join(timeout)


def reset_state() -> None:
    """清掉进程内的去重集合（测试用；也让"重新开始"有一个明确入口）。"""
    _applied.clear()


def applied_pids() -> set[int]:
    return set(_applied)


def exit_targets(alive: dict[int, str] | None = None) -> list[dict]:
    """退出侧（报告 / 恢复 / 托盘一键）到底该看哪些进程 —— **磁盘快照 ∪ 本会话内存**。

    为什么必须看磁盘：`_applied` 只在内存里，而改动是**跟着进程寿命**的。重启工具
    （崩溃、更新、用户自己关掉再开）之后内存全空，此时游戏还开着、`sched_state.json`
    里明明白白记着「这个 pid 是本工具改的、原值是什么」，而只看内存的报告/恢复会
    返回空串 —— 那是 ISS-058/059 那一族的「读不到就说没有」，只是这次读得到却没去读。

    每条返回 `{pid, name, source, restorable, kind, why}`：
    - `source` = `disk` / `memory` / `both`；
    - `kind` = 拒绝自动恢复的**种类**（`no_snapshot` / `reused_pid`）。文案按种类计数
      （见 `_tally`）而不是引用第一条的 `why` —— 原因不同时，「拿第一条代表全体」就是假归因；
    - `restorable` 要求**磁盘快照记的名字与当前进程名一致**：Windows 会复用 pid，
      名字对不上就说明那份「改动前原值」属于另一个进程，自动把它写上去等于制造新状态。
      这一道闸是因为本函数**第一次让恢复变得无人看管**（重启后也能自动恢复），
      风险等级变了才加的；界面上手动点「恢复原始设置」仍按原规则（用户当面决定）。
    """
    if alive is None:
        alive = {int(p.get("pid") or 0): str(p.get("name") or "")
                 for p in engine.list_processes()}
    disk: dict[int, dict] = {}
    for item in engine.tracked():
        try:
            pid = int(item.get("pid") or 0)
        except (TypeError, ValueError):
            continue
        if pid > 4:
            disk[pid] = item
    out: list[dict] = []
    for pid in sorted(set(disk) | {p for p in _applied if p > 4}):
        if pid not in alive:
            continue        # 进程级设置随进程消失： dead 的 pid 不是「仍带着我们的改动」
        entry = disk.get(pid) or {}
        now_name = str(alive.get(pid) or "")
        if not entry:
            restorable, kind = False, "no_snapshot"
            why = "磁盘上没有改动前快照（这份内存记录无从回滚）"
        else:
            # 判定口径与 engine.apply / engine.restore 共用同一个纯函数，
            # 免得三处「这条快照还属于当前实例吗」互相打架（ISS-087 那一族）。
            stale = engine.snapshot_is_stale(entry, now_name,
                                             engine._process_start_time(pid))
            restorable = not stale
            kind = "reused_pid" if stale else ""
            why = ("" if not stale else
                   f"改动前快照记的是 {entry.get('name') or '无名'}，"
                   f"与当前 pid {pid} 对不上号（可能已被复用）")
        source = ("both" if pid in _applied and entry else
                  "memory" if pid in _applied else "disk")
        out.append({"pid": pid, "name": now_name or str(entry.get("name") or ""),
                    "source": source, "restorable": restorable,
                    "kind": kind, "why": why})
    return out


#: 拒绝自动恢复的原因种类（文案与计数都按种类走，见 `_tally`）。
REASON_LABELS = {
    "no_snapshot": "磁盘上没有改动前快照",
    "reused_pid": "PID 可能已被复用（快照属于另一个进程实例）",
}


def _tally(items: list[dict]) -> str:
    """把一组目标按**原因种类**计数，而不是拿第一条的原因代表全体。

    形状：`PID 可能已被复用（…） ×2、磁盘上没有改动前快照 ×1`。
    以前这里写的是 `{len(x)} 个…（{x[0]['why']}）` —— 两条原因不同时，
    那句话就把其中一条安到了另一条头上（本仓反复登记的「合并成一个说法」族）。
    """
    counts: dict[str, int] = {}
    for t in items:
        key = str(t.get("kind") or "other")
        counts[key] = counts.get(key, 0) + 1
    return "、".join(f"{REASON_LABELS.get(k, k)} ×{n}" for k, n in sorted(counts.items()))


def _refusals(items: list[dict]) -> str:
    """拒绝原因的文案：**只有一条时给具体原因，多条时按种类计数**。

    分成两档是因为两种写法各有一种失败：只给种类会把「那份快照其实属于
    `ancient.exe`」这种可操作的信息丢掉（单条时用户就是要知道这个）；
    而多条时引用第一条就是假归因（ISS-093）。
    """
    if len(items) == 1:
        return items[0].get("why") or REASON_LABELS.get(
            str(items[0].get("kind") or ""), "原因未记录")
    return _tally(items)


def _pid_names(items: list[dict], limit: int = 3) -> str:
    shown = "、".join(f"{t['name']}({t['pid']})" for t in items[:limit])
    return shown + (f" 等 {len(items)} 个" if len(items) > limit else "")


def report_live() -> str:
    """退出时如实报告：本工具改过、且此刻仍在运行的进程。

    默认**不**自动恢复（用户拍板：只如实报告 + 配置项默认关）——
    在游戏还开着的时候把亲和性抽掉，比留着更糟。
    """
    targets = exit_targets()
    if not targets:
        return ""
    names = "、".join(f"{t['name']}({t['pid']})" for t in targets[:5])
    more = f" 等 {len(targets)} 个" if len(targets) > 5 else ""
    risky = [t for t in targets if not t["restorable"]]
    tail = (f"；其中 {len(risky)} 个**只报告不自动恢复**（{_refusals(risky)}）"
            if risky else "")
    return (f"调度：{names}{more} 仍带着本工具的改动（进程自己退出后自动失效；"
            f"要立刻还原可在应用调度页点「恢复原始设置」，或打开配置项 "
            f"sched_restore_on_exit）{tail}")


def restore_live() -> str:
    """真正去恢复那些还活着的进程（`sched_restore_on_exit` 打开、或托盘一键恢复时调用）。"""
    targets = exit_targets()
    hits = [t for t in targets if t["restorable"]]
    skipped = [t for t in targets if not t["restorable"]]
    if not hits:
        if not skipped:
            return ""
        return (f"调度：{len(skipped)} 个进程（{_pid_names(skipped)}）带着本工具的改动，"
                f"但都没动 —— {_refusals(skipped)}；可在应用调度页核对后手动恢复")
    ok, bad = 0, 0
    for t in hits:
        res = engine.restore(t["pid"])
        if res.get("ok"):
            ok += 1
            _applied.discard(t["pid"])
        else:
            bad += 1
            logger.warning("sched restore on exit failed for pid %s: %s",
                           t["pid"], res.get("msg"))
    return (f"调度：退出时恢复 {ok} 个进程"
            + (f"，{bad} 个失败（详见日志）" if bad else "")
            + (f"，{len(skipped)} 个没敢自动恢复（{_refusals(skipped)}）" if skipped else ""))
