# -*- coding: utf-8 -*-
"""反向绑核保留域（S5 路线②）：把选定的核从**其它进程**的允许集合里摘出去。

为什么需要这条绕道路
------------------
路线①（`SetSystemCpuSetInformation` 把 CPU Set 标成排除/保留）在本机**没有文档化写出口**
—— 三个写导出连读侧 `GetProcessCpuSet` 一起缺席（ISS-177，记 blocked）。而「这几个核只留给
这个游戏」正是用户要的东西，所以这里退而求其次：**不动系统，而是把每个别的进程的允许集合里
那几个核减掉**，效果上等价于「那几个核没人跟游戏抢」。

这个降级必须对用户如实说清 —— 它和系统级保留**不是同一件事**：

* 它不改任何系统状态，改的是**每一个被处理的进程**的亲和性；
* 新建的进程**继承不到**这个限制（它从父进程拿掩码），所以「维持保留域」需要重复施加，
  而重复施加正是无人看管路径最不该做的事 ⇒ **本模块只允许显式动作**：`enforce.tick` /
  场景档 / gamesession 里出现对本模块的引用会被判据直接打红
  （`tests/test_sched_reserve.py::TestAutoPathsStayClean`）；
* 进程退出后限制随进程消失，而这里留下的快照条目要靠清单入口回收
  （ISS-091/175 那条病，这里一并配 :func:`prune_dead_reserved`）。

三条不让的规矩
------------
1. **`PROTECTED` 是硬闸，不是提示**：`protected` 参数没有默认值且**不许传空**，
   名单里的进程连候选都不进。系统服务被摘核是要重启机器的那种事故 —— 计划原文把
   这一条列为「S5.2 最大风险」。
2. **每个进程摘完必须还剩 :data:`MIN_WORKING_CORES` 个核**：把某个进程逼成空允许集合比不改
   更糟 —— 要么写失败留下半套保留域，要么更坏：写成功而它永远调不上核。
3. **整批要么全部成立、要么逆序回滚**：半套保留域是「看着生效其实没生效」，所以所有进程
   共用**一个** `WriteTxn`（F2 自带失败逆序回滚），而不是逐进程各提交。

实现纪律
------
「掩码↔编号」用 `core/cpu_mask`、「读原值 / 写 / 陈旧判定」用 `engine` 的现成出口，
本文件里**不该出现** `1 << n`、`ctypes`、`winreg` —— 有判据 `TestNoSecondImplementation`
钉着（同一件事写两份是这个仓库反复登记过的病根，ISS-150/156/166/168）。

快照条目主键也一样：写用 :func:`engine.proc_state_key`（`pid@进程创建时间`），
读回与清单用 :func:`engine.key_pid`。这条是 ISS-187 的收口 —— 之前这里按 `str(pid)` 存，
同一个 pid 的两个实例在盘上抢同一个槽，第二次施加直接把第一次记的「摘之前有哪些核」换掉。
**这里刻意不用线程那侧的四元键**：四元键要多出来的两段是因为 `tid` 复用比 `pid` 更快、
而且线程记录要能穿过"进程还活着但线程已经退出"这种状态；保留域改的是进程允许集合，
进程一退整条记录就同时失效，所以两级键正好够用 —— 键的强度跟着"什么会失效"走，
不是越复杂越安全。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

from ...core import paths
from ...core.cpu_mask import logicals_to_mask, mask_to_logicals
from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger
from ...core.result import Result
from . import engine

logger = get_logger()

_STATE_DIR = paths.app_data_dir()
_STATE_PATH = os.path.join(_STATE_DIR, "sched_reserved_state.json")

#: 摘完之后**每个进程**至少还要能跑到几个核。少一个就跳过那个进程（不是否掉整批：
#: 「某个进程本来只允许这几个核」是常态，它该被跳过，其余进程照常构成保留域）。
MIN_WORKING_CORES = 1

#: 这条路线唯一的落点 API（小写，与 `intents.EXECUTED_LANDINGS` 同一口径）。
#: 真正的调用发生在 :func:`engine._write_affinity` 里 —— 这里登记的是事实，不是第二份实现。
LANDING = "setprocessaffinitymask"


def _load() -> dict:
    data = load_json(_STATE_PATH, {})
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> bool:
    os.makedirs(_STATE_DIR, exist_ok=True)
    return save_json_safe(_STATE_PATH, data)


def current_logicals(pid: int) -> list[int]:
    """该进程**当前**允许的编号；读不到返回空表（由 :func:`plan_process` 判成
    `unknown_current`，不是当成「允许 0 个核」—— ISS-059 的三态口径）。"""
    return mask_to_logicals(engine.read_state(pid).get("affinity"))


# ------------------------------------------------------------------ 纯判定
@dataclass(frozen=True)
class Removal:
    """一个进程「该被摘成什么样」的判定结果。

    用 dataclass 而不是 `{"ok": ...}` 字面量：结果契约棘轮（R2/R2b）数的就是手写字面量，
    而这里的返回**不是**对外的操作结果（它是一次内部判定），不该占用那条预算 ——
    S4 的 `MainGuess` 是同一个理由、同一个修法。
    """

    ok: bool
    code: str
    before: tuple[int, ...] = ()
    after: tuple[int, ...] = ()
    msg: str = ""


@dataclass(frozen=True)
class Sift:
    """候选筛分结果（`ok=False` 时 `msg` 就是拒绝理由，`candidates` 必为空）。"""

    ok: bool
    msg: str = ""
    candidates: tuple[dict, ...] = ()
    skipped: tuple[dict, ...] = ()


def plan_process(reserved, current) -> Removal:
    """一个进程该被改成什么 —— 纯函数，不碰 Win32、不碰进程。

    ``code`` 的取值就是判据的表：

    * ``planned``         可以摘；`after` 是摘完之后仍允许的那批核；
    * ``empty_reserved``  没给要保留的核（调用方手滑，不等于「保留 0 个」）；
    * ``unknown_current`` 读不到当前允许集合 ⇒ **不动**（没有原值就没有恢复路径）；
    * ``already_out``     这些核本来就不在它的集合里，无需写；
    * ``would_strand``    摘完剩的核少于 :data:`MIN_WORKING_CORES` ⇒ 跳过该进程。
    """
    want = sorted({int(n) for n in (reserved or ())})
    have = tuple(sorted({int(n) for n in (current or ())}))
    if not want:
        return Removal(False, "empty_reserved", have, (), "没有给出要保留的逻辑处理器编号")
    if not have:
        return Removal(False, "unknown_current", (), (),
                       "读不到该进程当前的亲和性集合，没有原值就不动手")
    keep_set = set(want)
    remaining = tuple(n for n in have if n not in keep_set)
    if len(remaining) == len(have):
        return Removal(False, "already_out", have, have,
                       "要保留的核本来就不在这个进程的允许集合里，无需修改")
    if len(remaining) < MIN_WORKING_CORES:
        return Removal(False, "would_strand", have, remaining,
                       f"摘掉保留核后只剩 {len(remaining)} 个可用核（下限 "
                       f"{MIN_WORKING_CORES}），已跳过这个进程")
    return Removal(True, "planned", have, remaining, "")


def candidates(processes, protected, self_pid=None) -> Sift:
    """谁有资格被摘核 —— `PROTECTED` 在这里是**硬闸**：名单内的进程连候选都不进。

    枚举不可信时（条数低于 `engine.MIN_PLAUSIBLE_PROCESS_COUNT`）**整批拒绝**：
    保留域要的是「所有别的进程都不占这几个核」，枚举少了一块的结果是
    「看着像保留了，其实还有进程在抢」—— 那比不做更坏。

    ⚠ `engine.list_processes()` 默认已经把**本进程**滤掉了，但调用方也可以直接传一份
    列表进来（面板、判据、探针都会）。那种情况下"我自己"会在列表里，而把工具箱自己的
    允许集合摘掉是一件很荒谬的事：它要在用户按下恢复时去改一个正在跑的进程的亲和性。
    所以这里再按 pid 排一次 —— `protected` 名单**挡不住**自己（本工具不在名单里）。
    """
    guard = {str(p).lower() for p in (protected or ())}
    me = os.getpid() if self_pid is None else int(self_pid)
    rows = processes or []
    if len(rows) < engine.MIN_PLAUSIBLE_PROCESS_COUNT:
        return Sift(False,
                    f"本次只枚举到 {len(rows)} 个进程，低于可信下限 "
                    f"{engine.MIN_PLAUSIBLE_PROCESS_COUNT}；保留域是对全机施加的动作，"
                    "枚举不全时做下去只会得到一个「看着像保留了、其实有的进程还在抢这些核」"
                    "的假结果")
    keep: list[dict] = []
    skipped: list[dict] = []
    for row in rows:
        name = str(row.get("name") or "").lower()
        pid = int(row.get("pid") or 0)
        if not name or pid <= 4:
            skipped.append({"pid": pid, "name": name, "why": "pid<=4 或无名（伪进程）"})
        elif pid == me:
            skipped.append({"pid": pid, "name": name, "why": "本工具自己的进程"})
        elif name in guard:
            skipped.append({"pid": pid, "name": name, "why": "在 PROTECTED 硬闸名单里"})
        else:
            keep.append({"pid": pid, "name": name})
    return Sift(True, "", tuple(keep), tuple(skipped))


# ------------------------------------------------------------------ 预览
def preview(reserved, *, protected, processes=None, threads=None) -> dict:
    """只读地算一遍「真按下去会改哪些进程、每个改成什么」。**零写入**。

    它同时是 dry-run 与确认框文案的来源。`apply_reserved` 的写入分支调的是**同一个**
    :func:`plan_process`（口径只有一份），所以「确认的是这份计划、下发的也是这份计划」
    在结构上成立，不靠运气 —— 这正是 ISS-182 那条教训在本模块的落地方式。
    """
    if isinstance(reserved, (str, bytes)) or isinstance(protected, (str, bytes)):
        return Result.failure("reserved 与 protected 都必须是集合，不能是字符串").as_dict()
    if not protected:
        return Result.failure(
            "拒绝执行：没有给出 PROTECTED 名单。这条路线会改写机器上每一个非保护进程，"
            "去掉硬闸等于把系统服务一起算进去（ISS-177 记过的最大风险）").as_dict()
    try:
        want = sorted({int(n) for n in reserved})
    except (TypeError, ValueError) as exc:
        return Result.failure(f"保留核编号必须是整数：{exc}").as_dict()
    if not want:
        return Result.failure("没有给出要保留的逻辑处理器编号").as_dict()
    if any(n < 0 for n in want):
        return Result.failure(f"保留核编号不能为负：{[n for n in want if n < 0]}").as_dict()

    threads = engine.cpu_threads() if threads is None else threads
    universe = {int(t["logical"]) for t in threads}
    if not universe:
        return Result.failure("读不到本机 CPU 拓扑，无法判断这些编号是否存在").as_dict()
    unknown = [n for n in want if n not in universe]
    if unknown:
        return Result.failure(
            f"这些编号不在本机拓扑里：{unknown}（本机逻辑处理器 "
            f"{sorted(universe)[:1]}…{max(universe)}）").as_dict()
    if set(want) >= universe:
        return Result.failure(
            "要保留的核覆盖了本机全部逻辑处理器：那等于要求每个进程都在空集合上运行，"
            "没有任何进程还能被调度 ⇒ 拒绝").as_dict()
    ok, why = engine.affinity_writable(threads)
    if not ok:
        return Result.failure(why).as_dict()

    rows = engine.list_processes() if processes is None else processes
    cand = candidates(rows, protected)
    if not cand.ok:
        return Result.failure(cand.msg).as_dict()

    planned: list[dict] = []
    refused: list[dict] = []
    for row in cand.candidates:
        pid = int(row["pid"])
        step = plan_process(want, current_logicals(pid))
        item = {"pid": pid, "name": row["name"], "code": step.code,
                "before": list(step.before), "after": list(step.after),
                "msg": step.msg}
        (planned if step.ok else refused).append(item)

    stranded = sum(1 for r in refused if r["code"] == "would_strand")
    unknown_now = sum(1 for r in refused if r["code"] == "unknown_current")
    msg = (f"保留 {want}：将改写 {len(planned)} 个进程，跳过 {len(refused)} 个"
           f"（其中 {stranded} 个是「摘完就没有可用核」，{unknown_now} 个读不到原值）"
           if planned or refused else
           "没有任何进程需要改写：这些核本来就没人用")
    return Result(ok=True, msg=msg,
                  extra={"reserved": want, "planned": planned, "refused": refused,
                         "skipped_protected": list(cand.skipped)}).as_dict()


# ------------------------------------------------------------------ 写入
def apply_reserved(reserved, *, protected, processes=None, threads=None,
                   dry_run: bool = True) -> dict:
    """施加保留域。**`dry_run` 默认 True**：要真写必须显式说。

    护栏顺序（每一步都是一个可核对的拒绝码，不静默）：
    ① 名单/编号/拓扑/跨组检查 → ② 枚举可信度 → ③ 逐进程判定（:func:`plan_process`）
    → ④ 落快照（写盘失败就**一个进程都不改**）→ ⑤ 一个 `WriteTxn` 批量写 + 写后读回，
    任一步失败由 F2 **逆序回滚**已写成的进程。
    """
    from ...core.framework.write_txn import WriteTxn

    plan = preview(reserved, protected=protected, processes=processes, threads=threads)
    if not plan.get("ok"):
        return plan
    want = list(plan["reserved"])
    todo = list(plan["planned"])
    if not todo:
        return Result.skipped(plan["msg"]).as_dict()
    if dry_run:
        return Result(ok=True, noop=True,
                      msg=f"[dry-run] {plan['msg']}；未写入任何进程",
                      extra={"dry_run": True, "reserved": want, "planned": todo,
                             "refused": plan["refused"]}).as_dict()

    threads = engine.cpu_threads() if threads is None else threads
    # 先落快照再写：崩溃/断电之后「我们改过哪些进程、原值是什么」必须已经在盘上
    # （顺序同 engine.apply，动机是 ISS-089 那条"退出侧只看内存"）。
    stamp = int(time.time())
    data = _load()
    written_keys: list[str] = []
    for item in todo:
        pid = int(item["pid"])
        start = engine._process_start_time(pid)
        # 键**复用引擎那一份拼法**（ISS-187）：同一个问题（"这条记录属于哪个进程实例"）
        # 在两个存储里出现两种写法，迟早会有人写第二份判据，然后两份开始互相矛盾
        # （ISS-150/156/166 同族）。这里也不造第三种形状：它正是线程四元键的前两段。
        key = engine.proc_state_key(pid, start)
        data[key] = {
            "ts": stamp,
            "pid": pid,
            "name": item["name"],
            "start": start,
            "before": item["before"],
            "after": item["after"],
            "reserved": want,
            "batch": stamp,
            "phase": "captured",
        }
        written_keys.append(key)
    if not _save(data):
        return Result.failure("改动前快照写入失败，已拒绝修改任何进程的亲和性").as_dict()

    txn = WriteTxn("sched", f"reserve:{stamp}")
    for item in todo:
        pid = int(item["pid"])
        before, after = list(item["before"]), list(item["after"])
        target = ("reserve", pid)
        txn.backup(target, logicals_to_mask(before))
        txn.write(f"保留域摘核 pid{pid}",
                  lambda p=pid, a=after, th=threads: engine._write_affinity(p, a, th),
                  target=target,
                  restore=lambda p=pid, b=before, th=threads: engine._write_affinity(p, b, th),
                  read_back=lambda p=pid: engine.read_state(p).get("affinity"),
                  expect=logicals_to_mask(after))

    res = txn.commit()
    out = res.as_dict()
    fresh = _load()
    if out.get("ok"):
        for key in written_keys:
            if isinstance(fresh.get(key), dict):
                fresh[key]["phase"] = "written"
        phase_note = ""
    elif out.get("rollback_failed"):
        # 回滚没做成：这些进程现在处于"被摘了一半"的状态而我们没有可信的恢复依据。
        # **保留记录**并标 recovery_required，让清单去说这句话（同 threads/ engine 的口径）。
        for key in written_keys:
            if isinstance(fresh.get(key), dict):
                fresh[key]["phase"] = "recovery_required"
        phase_note = f"；{len(out['rollback_failed'])} 个进程回滚失败，已标记待人工恢复"
    else:
        # 干净回滚 = 系统回到改动前，这份记录不再有任何用途 ⇒ 删掉，
        # 否则清单会长期挂着"有 N 个进程带着本工具的改动"这种谎话（ISS-091 的动机）。
        for key in written_keys:
            fresh.pop(key, None)
        phase_note = "；本批已逆序回滚，系统回到改动前"
    if not _save(fresh):
        logger.warning("保留域写入后的阶段标记落盘失败（系统状态已改，清单可能不准）")
    out["reserved"] = want
    out["touched"] = len(todo) if out.get("ok") else 0
    out["batch"] = stamp
    if not out.get("ok") and out.get("msg"):
        out["msg"] = out["msg"] + phase_note
    elif not out.get("ok"):
        out["msg"] = f"保留域未能全部施加{phase_note}"
    return out


# ------------------------------------------------------------------ 恢复
def restore_reserved(pid=None) -> dict:
    """把保留域摘掉的核**加回去**。`pid=None` 恢复全部在册进程。

    陈旧判定复用 :func:`engine.snapshot_is_stale` 这**一份**口径：pid 被复用之后那份
    「改动前集合」属于另一个进程实例，写上去是在给别人改亲和性还报「已恢复」。
    """
    from ...core.framework.write_txn import WriteTxn

    data = _load()
    if not data:
        return Result.skipped("没有本工具施加的保留域记录，无需恢复").as_dict()
    if pid is None:
        keys = sorted(data)
    else:
        try:
            want_pid = int(pid)
        except (TypeError, ValueError):
            return Result.failure(
                f"pid 必须是整数或 None，给的是 {pid!r}").as_dict()
        # 按 pid 找**这个进程的所有条目**，而不是去猜某一种键形状：
        # 复合键 `pid@创建时间` 与旧形状 `pid` 都要能命中（解不出 pid 的键永远不命中 ——
        # 那类条目属于"不知道是谁"的记录，宁可放着不写，也不许凭猜测去改别人的亲和性）。
        keys = [k for k in data if engine.key_pid(k) == want_pid]
    targets: list[tuple[str, dict, int]] = []
    stale: list[dict] = []
    gone: list[int] = []
    for key in keys:
        entry = data.get(key)
        if not isinstance(entry, dict) or not entry.get("before"):
            continue
        pid_i = int(entry.get("pid") or 0)
        name = engine._process_name(pid_i)
        if not name:
            gone.append(pid_i)              # 进程已经退了：没东西可恢复
            continue
        if engine.snapshot_is_stale(entry, name, engine._process_start_time(pid_i)):
            stale.append({"pid": pid_i, "name": name, "was": entry.get("name"),
                          "phase": entry.get("phase")})
            continue
        targets.append((key, entry, pid_i))

    if not targets:
        why = []
        if stale:
            why.append(f"{len(stale)} 条的 pid 已被复用（不敢写）")
        if gone:
            why.append(f"{len(gone)} 条对应的进程已退出")
        return Result.skipped("没有恢复任何进程：" +
                              ("；".join(why) if why else "在册条目都没有可用的原值"),
                              stale=stale, unreadable=[], restored=0).as_dict()

    threads = engine.cpu_threads()
    txn = WriteTxn("sched", f"unreserve:{len(targets)}")
    skipped_unreadable: list[int] = []
    queued: list[int] = []
    for key, entry, pid_i in targets:
        before = list(entry["before"])
        after = list(entry.get("after") or [])
        now = engine.read_state(pid_i).get("affinity")
        if now is None:
            # 连"现在是什么"都读不到 ⇒ 没有可回滚的基线，这一步不写（无读回即无写）。
            skipped_unreadable.append(pid_i)
            continue
        target = ("unreserve", pid_i)
        queued.append(pid_i)
        txn.backup(target, now)
        txn.write(f"恢复 pid{pid_i}",
                  lambda p=pid_i, b=before, th=threads: engine._write_affinity(p, b, th),
                  target=target,
                  restore=lambda p=pid_i, a=after, th=threads: engine._write_affinity(p, a, th),
                  read_back=lambda p=pid_i: engine.read_state(p).get("affinity"),
                  expect=logicals_to_mask(before))

    if not queued:
        # ⚠ 空事务的 `commit()` 是 ok=True —— "一步都没写成"与"全都恢复了"在
        # TxnResult 上**长得一模一样**。这里必须自己拦下来：否则用户看到"已恢复 N 个"，
        # 而盘上的记录还挂着、进程也还被人摘着核（ISS-058/159 那一族的又一种形状）。
        return Result.skipped(
            f"没有恢复任何进程：{len(skipped_unreadable)} 个都读不到当前亲和性，"
            "没有可回滚的基线就不写；记录已原样保留，可稍后重试",
            stale=stale, unreadable=skipped_unreadable, restored=0).as_dict()

    res = txn.commit()
    out = res.as_dict()
    if out.get("ok"):
        fresh = _load()
        for key, _entry, _pid in targets:
            fresh.pop(key, None)
        if not _save(fresh):
            logger.warning("保留域已恢复，但清单清除写盘失败（下次刷新仍会看到这些条目）")
    else:
        fresh = _load()
        for key, _entry, _pid in targets:
            if isinstance(fresh.get(key), dict):
                fresh[key]["phase"] = "restore_pending"
        if not _save(fresh):
            logger.warning("保留域恢复失败后的阶段标记也没能落盘")
    out["restored"] = len(targets) - len(skipped_unreadable) if out.get("ok") else 0
    out["stale"] = stale
    out["unreadable"] = skipped_unreadable
    return out


# ------------------------------------------------------------------ 清单
def tracked_reserved() -> list[dict]:
    """本工具施加过的保留域条目（含已退出的，由面板/:func:`prune_dead_reserved` 核对）。

    pid 由 :func:`engine.key_pid` 从键里解 —— 与进程级存储同一个口径：
    `int(key)` 见到 `pid@创建时间` 会抛，`isdigit()` 退一步就会把它报成 0，
    于是清单上挂着一个**不存在的进程**而读数照旧（ISS-172 在引擎侧抓到的同形缺陷）。
    """
    out = []
    for key, entry in _load().items():
        if isinstance(entry, dict):
            item = dict(entry)
            if item.get("pid") is None:
                pid = engine.key_pid(key)
                item["pid"] = pid if pid is not None else 0
                if pid is None:
                    item["key_unreadable"] = True
            item.setdefault("key_shape",
                            "pid@start" if "@" in str(key) else "pid")
            out.append(item)
    return sorted(out, key=lambda x: -int(x.get("ts") or 0))


def pending_recovery() -> list[dict]:
    """还需要人来处理的条目（写了没恢复 / 回滚失败 / 恢复没做成）。"""
    return [e for e in tracked_reserved()
            if e.get("phase") in ("captured", "written", "recovery_required",
                                  "restore_pending")]


def prune_dead_reserved(processes=None) -> dict:
    """删掉「进程已经不在了」的保留域条目（清单入口的调用者）。

    三态口径**沿用** :data:`engine.MIN_PLAUSIBLE_PROCESS_COUNT`，不在这里另写一个数字：
    枚举条数不够时「进程不在列表里」不等于「进程不在了」，那时**一条都不删**。
    """
    if processes is None:
        try:
            processes = engine.list_processes(include_idle=True)
        except OSError as exc:
            return {"deleted": 0, "kept": len(tracked_reserved()),
                    "reason": f"进程枚举失败，一条都不删：{exc}"}
    rows = processes or []
    if len(rows) < engine.MIN_PLAUSIBLE_PROCESS_COUNT:
        return {"deleted": 0, "kept": len(tracked_reserved()),
                "reason": f"本次只枚举到 {len(rows)} 个进程，低于可信下限 "
                          f"{engine.MIN_PLAUSIBLE_PROCESS_COUNT}，不据此删除任何记录"}
    alive = {int(p.get("pid") or 0) for p in rows}
    data = _load()
    doomed = [k for k, v in data.items()
              if isinstance(v, dict) and int(v.get("pid") or 0) not in alive]
    if not doomed:
        return {"deleted": 0, "kept": len(data), "reason": ""}
    for key in doomed:
        data.pop(key, None)
    if not _save(data):
        return {"deleted": 0, "kept": len(tracked_reserved()),
                "reason": "清理写盘失败，记录原样保留"}
    return {"deleted": len(doomed), "kept": len(data), "reason": ""}


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# apply_reserved/restore_reserved 的进程清单在调用期由 preview/备份决定，故登记
# **模板声明**：固定一份真实形状的 (pid, before, after)，逐点契约（含读回校验）
# 与现有 txn.write 一致；真实步骤仍由函数现展开，现有函数体一行未动。
from ...core.framework.descriptor import RISK_MEDIUM
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)

#: 声明模板占位 pid 与集合（绝不执行）。
_DECL_PID = -1
_DECL_BEFORE = [0]
_DECL_AFTER = [1]


def _build_apply_reserved_operation() -> OperationDescriptor:
    pid = _DECL_PID
    return OperationDescriptor(
        id="sched.reserve_apply.decl",
        module="modules.sched.reserve",
        title="保留域摘核（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=(OpStep(
            name=f"保留域摘核 pid{pid}",
            do_write=lambda: engine._write_affinity(pid, _DECL_AFTER, None),
            restore=lambda: engine._write_affinity(pid, _DECL_BEFORE, None),
            target=("reserve", pid),
            read_back=lambda: engine.read_state(pid).get("affinity"),
            expect=logicals_to_mask(_DECL_AFTER),
        ),),
    )


def _build_restore_reserved_operation() -> OperationDescriptor:
    pid = _DECL_PID
    return OperationDescriptor(
        id="sched.reserve_restore.decl",
        module="modules.sched.reserve",
        title="保留域恢复核（restore 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="sched",
        steps=(OpStep(
            name=f"恢复 pid{pid}",
            do_write=lambda: engine._write_affinity(pid, _DECL_BEFORE, None),
            restore=lambda: engine._write_affinity(pid, _DECL_AFTER, None),
            target=("unreserve", pid),
            read_back=lambda: engine.read_state(pid).get("affinity"),
            expect=logicals_to_mask(_DECL_BEFORE),
        ),),
    )


register_operation(_build_apply_reserved_operation())
register_operation(_build_restore_reserved_operation())
