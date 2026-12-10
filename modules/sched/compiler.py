# -*- coding: utf-8 -*-
"""意图编译器：把「想要什么样的核」算成「这台机器上具体是哪几个核」。

这一层是**纯函数**：零 Win32、零 Qt、零 IO、零磁盘。输入是拓扑视图 + 意图，输出是
编号集合、CPU Set ID 列表、掩码与锚点。所以它能在任何一台机器上被完整度量 ——
包括本机这类"只有一档能效、两个 CCD、单处理器组"的机器**永远走不到**的那几条分支
（Intel 混合架构、跨处理器组、没有 SMT）。`engine.py` 与 `enforce.tick` 都调它，
掩码全仓只算这一份（判据：`tests/test_sched_mask_single_source.py`）。

四条不可协商的口径
------------------
1. **不静默裁剪**。校验失败返回结构化 ``code``（``flag_unmet`` / ``cross_group`` /
   ``empty_selection`` / ``same_core_anchor`` …），并且**拒绝时不产出半个答案**
   （``logicals`` 空、``mask`` 为 0）。这条直接来自 :func:`engine._write_affinity`
   的教训：「用户点了 8 个、实际绑了 7 个，而回读按跳过后的集合比对 ⇒ 一致，
   看不出丢了哪个」。
2. **不猜拓扑**。前置条件不成立就是 ``flag_unmet``，绝不"当成满足"。AMD 只有一个
   能效档时 ``top_efficiency_only`` 必须被拒，而不是把全部核心当成性能核 ——
   那是用第二条谎盖第一条谎（同 :func:`engine.cpu_threads` 里「不要据此给 AMD 编 P/E」）。
3. **落点没有执行面的开关不产出结果**。``soft_cpuset`` / ``pin_main_thread`` 在
   S3/S4 接上写入路径之前一律返回 ``executor_missing``。模式目录里可以先收录一个
   还没接上的能力（按阶段推进），但产物里不可能出现"声称做了、其实没做"——
   这正是 ISS-167（注释里的能力代码里没有）与 ISS-050（死配置）的病根。
4. **处理器组之间不翻译**。``_group_ambiguity`` 在**选核之前**就拒：编号是组内编号，
   跨组的一份视图里同一个编号指向两个真实存在的核，选出来的集合根本无法解释
   （ISS-085，理由与 :func:`engine.affinity_writable` 同一条，不另写一份判定）。

确定性
------
候选一律按 ``(group, core, logical)`` 升序 —— **同一物理核的两个线程相邻**，不是编号
升序。开关按 :data:`FLAG_ORDER` 的固定顺序处理，与意图里 ``flags`` 的书写顺序、与面板
勾选顺序无关。同一份意图 + 同一份拓扑 ⇒ 逐字段相同的输出；这是 S2「换机自动重编译」
唯一的安全网（自洽重放）。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ...core.cpu_mask import logicals_to_mask
from ...core.result import Result
from . import intents

# ---------------------------------------------------------------- 失败码（结构化、可断言）

CODE_OK = ''
CODE_NO_TOPOLOGY = 'no_topology'
CODE_UNKNOWN_FLAG = 'unknown_flag'
CODE_EXECUTOR_MISSING = 'executor_missing'
CODE_FLAG_UNMET = 'flag_unmet'
CODE_CROSS_GROUP = 'cross_group'
CODE_EMPTY_SELECTION = 'empty_selection'
CODE_BAD_ANCHOR = 'bad_anchor'
CODE_SAME_CORE = 'same_core_anchor'
CODE_SECONDARY_IS_LEAD = 'secondary_is_lead_core'
CODE_NO_CPU_SET_ID = 'no_cpu_set_id'
CODE_BAD_VERSION = 'unsupported_intent_version'
CODE_OUT_OF_RANGE = 'logical_out_of_mask_range'
CODE_EXPLICIT_ABSENT = 'explicit_cores_not_in_topology'

#: 开关的处理顺序 = 目录的键集合（判据 `test_目录与编译器的开关清单同源` 钉住相等）。
#: **顺序即语义**：先按硬件事实缩小集合（L3 / 能效档），再做 SMT 与首核这类减法，
#: 最后处理锚点与上限（它们要在已缩小的集合上核对约束）。
FLAG_ORDER = (
    'single_l3',
    'top_efficiency_only',
    'drop_smt_sibling',
    'avoid_lead_core',
    'dual_anchor',
    'soft_cpuset',
    'pin_main_thread',
)

#: 只改"怎么写"、不改"选哪些核"的开关。
MODE_FLAGS = frozenset({'soft_cpuset', 'pin_main_thread'})
#: 需要一段独立校验（锚点）而不是交给 `_apply_flag` 的开关。
ANCHOR_FLAGS = frozenset({'dual_anchor'})


@dataclass(frozen=True)
class ThreadInfo:
    """一个逻辑处理器。字段与 :func:`engine.cpu_threads` 的 dict 一一对应。"""

    logical: int
    group: int
    core: int
    cpu_set_id: int | None = None
    efficiency: int = 0
    thread_index: int = 0

    @property
    def core_key(self) -> tuple[int, int]:
        return (self.group, self.core)


@dataclass(frozen=True)
class TopologyView:
    """编译所需的最小拓扑事实。``l3_groups`` 为空 = 拿不到 L3 分组（非 AMD）。"""

    threads: tuple[ThreadInfo, ...] = ()
    l3_groups: tuple[tuple[int, ...], ...] = ()
    vendor: str = ''

    @property
    def groups(self) -> tuple[int, ...]:
        return tuple(sorted({t.group for t in self.threads}))

    def by_logical(self) -> dict[int, ThreadInfo]:
        return {t.logical: t for t in self.threads}

    def cores(self) -> dict[tuple[int, int], list[ThreadInfo]]:
        out: dict[tuple[int, int], list[ThreadInfo]] = {}
        for t in self.threads:
            out.setdefault(t.core_key, []).append(t)
        for key in out:
            out[key].sort(key=lambda t: t.logical)
        return out


def make_view(threads: Iterable[dict], l3_groups: Iterable[Iterable[int]] = (),
              vendor: str = '', with_ids: bool = True) -> TopologyView:
    """把 :func:`engine.cpu_threads()` 的 dict 列表转成 :class:`TopologyView`。

    单独一个构造函数而不是让编译器直接吃 dict：**缺编号就 KeyError 当场炸**，
    不许 `t.get('logical', 0)` 那种"缺了当成 0 号核"的静默降级 ——
    0 号核是一个真实的存在，不是一个默认值（ISS-059 口径）。
    ``with_ids=False`` 造"这台机器的拓扑给不出 CPU Set 标识"的形状（S3 用得到）。
    """
    infos = [ThreadInfo(logical=int(t['logical']), group=int(t['group']),
                        core=int(t['core']),
                        cpu_set_id=(int(t['cpu_set_id'])
                                    if with_ids and t.get('cpu_set_id') is not None else None),
                        efficiency=int(t.get('efficiency') or 0),
                        thread_index=int(t.get('thread_index') or 0))
             for t in threads]
    infos.sort(key=lambda t: (t.group, t.core, t.logical))
    groups = tuple(sorted(tuple(sorted(g)) for g in l3_groups if tuple(g)))
    return TopologyView(threads=tuple(infos), l3_groups=groups, vendor=vendor)


@dataclass(frozen=True)
class Intent:
    """一份「想要什么」，与机器无关。S2 存盘的就是它。"""

    name: str = ''
    flags: tuple[str, ...] = ()
    max_cores: int = 0                       # 0 = 不限
    anchors: tuple[int, ...] = ()            # dual_anchor 用：(主锚, 副锚)
    #: 钉死的编号集合。非空时**候选集从这里开始**（而不是全部核），开关仍在它上面做减法。
    #: 它存在的唯一理由是无损接住 v0 预设 —— 旧数据只有"最终编号"，没有意图；
    #: 把那种数据说成 `portable=True` 的可移植意图就是编造（S2 的迁移因此给
    #: `portable=False`）。换一台机器时这些编号多半不在拓扑里，编译器如实拒。
    explicit: tuple[int, ...] = ()
    priority: int | None = None
    io: int | None = None
    memory: int | None = None
    portable: bool = True                    # 换机时重编译（S2），而不是整条拒载
    version: int = intents.INTENT_VERSION

    def flag_set(self) -> set[str]:
        return set(self.flags)

    def ordered_flags(self) -> list[str]:
        """按 :data:`FLAG_ORDER` 归一化；书写顺序不参与语义（判据有一条专门测它）。"""
        uniq = list(dict.fromkeys(self.flags))
        known = [f for f in FLAG_ORDER if f in set(uniq)]
        return known + [f for f in uniq if f not in FLAG_ORDER]


@dataclass(frozen=True)
class Compiled:
    """编译产物。失败时 ``logicals`` / ``mask`` 为空 —— 不给"半个答案"。"""

    ok: bool = False
    code: str = CODE_OK
    logicals: tuple[int, ...] = ()
    cpu_set_ids: tuple[int, ...] = ()
    mask: int = 0
    group: int = 0
    main_thread: int | None = None
    secondary: tuple[int, ...] = ()
    #: 执行器据此决定**怎么写**：True = 走 CPU Sets（软绑，可被系统再平衡），
    #  False = 走亲和性掩码（硬绑）。放在产物里而不是让调用方去看意图的开关表，
    #  是为了让"编译说软绑、执行器写硬绑"这种两本账对不上的情况不可能出现。
    soft: bool = False
    reasons: tuple[str, ...] = ()

    @staticmethod
    def fail(code: str, reason: str, extra: Iterable[str] = ()) -> 'Compiled':
        return Compiled(ok=False, code=code, reasons=tuple([reason] + list(extra)))

    def as_result(self) -> Result:
        """摊成仓内统一的结果形状（S6 的 `--sched-plan` 与审计都吃这个）。

        走 :class:`Result` 而不是手写一个 ``{"ok": ...}`` 字面量：结果协议在
        `core/result.py` 只定义一次，`verify_result_contract` 的 R2/R2b 两条棘轮
        数的就是这种手写字面量的个数（这里本来会添一处新债）。
        ``noop`` 恒真：**编译不触碰任何系统状态** —— 这是 ISS-058 的口径，
        `ok` 只回答"有没有出故障"，"没动系统"必须是显式的第二个字段，不能靠文案猜。
        """
        msg = (f'编译得到 {len(self.logicals)} 个逻辑处理器（掩码 0x{self.mask:X}）'
               if self.ok else (self.reasons[0] if self.reasons else '编译失败'))
        return Result(ok=self.ok, msg=msg, noop=True, extra={
            'code': self.code,
            'logicals': list(self.logicals),
            'cpu_set_ids': list(self.cpu_set_ids),
            'mask': self.mask,
            'group': self.group,
            'main_thread': self.main_thread,
            'secondary': list(self.secondary),
            'reasons': list(self.reasons),
        })

    def as_dict(self) -> dict[str, Any]:
        """:meth:`as_result` 的摊平视图（测试与面板用它比形状）。"""
        return self.as_result().as_dict()


def intent_to_dict(it: Intent) -> dict[str, Any]:
    """存盘形状（JSON 没有 tuple，落盘一律 list）。

    三档优先级**也在意图里**：`Intent` 就是"这次要什么"的完整描述，把它拆成
    "开关在意图里、优先级在条目里"两份存放，就等于又开了一条"两份账本迟早错位"的路
    （ISS-076/150 同族）。`None` 原样存 `None` = 这一项不动。
    """
    return {
        'name': it.name,
        'flags': list(it.flags),
        'max_cores': int(it.max_cores),
        'anchors': [int(a) for a in it.anchors],
        'explicit': [int(n) for n in it.explicit],
        'priority': it.priority,
        'io': it.io,
        'memory': it.memory,
        'portable': bool(it.portable),
        'version': int(it.version),
    }


def _knob(data: dict, key: str):
    """三档优先级：`None` 就是"这一项不动"，**不许**折成 0。

    0 在许多档位表里是一个真实档位（如 IO 的 Low），折一下就变成"读不到"和
    "要求最低档"共用一个答案（ISS-059 口径）。
    """
    raw = data.get(key)
    return None if raw is None else int(raw)


def _seq(data: dict, key: str) -> tuple:
    """序列字段取原样。给成字符串就抛 —— `'flags': 'abc'` 会被静默拆成三个开关名，
    那是把坏数据演成能用的答案（ISS-059 那一族）。"""
    raw = data.get(key) or ()
    if isinstance(raw, (str, bytes)):
        raise TypeError(f'预设字段 {key} 是 {type(raw).__name__}，要求列表：{raw!r}')
    return tuple(raw)


def intent_from_dict(data: dict) -> Intent:
    """读盘形状 → :class:`Intent`；缺的键用默认值，**不猜**。

    字段类型错了（`flags` 给成字符串、编号不是整数）时直接抛 —— 这里抛是对的：
    预设文件被手工编辑过 / 被半截写坏，比"退化成一份看起来能用的意图"更容易查
    （空意图会编排出"全部核"这样一个答案，把坏数据演成好数据，ISS-059 那一族）。
    """
    return Intent(
        name=str(data.get('name') or ''),
        flags=tuple(str(f) for f in _seq(data, 'flags')),
        max_cores=int(data.get('max_cores') or 0),
        anchors=tuple(int(a) for a in _seq(data, 'anchors')),
        explicit=tuple(int(n) for n in _seq(data, 'explicit')),
        priority=_knob(data, 'priority'),
        io=_knob(data, 'io'),
        memory=_knob(data, 'memory'),
        portable=bool(data.get('portable', True)),
        version=int(data.get('version') or intents.INTENT_VERSION),
    )


def _order_of(view: TopologyView) -> dict[int, tuple[int, int, int]]:
    """编号 → 规范排序键。视图构造时已排序，这里只是把顺序摊成查表。"""
    return {t.logical: (t.group, t.core, t.logical) for t in view.threads}


def _group_ambiguity(view: TopologyView) -> tuple[bool, str]:
    """这份拓扑的编号能不能被无歧义地解释。**在选核之前**就要问。

    两个形状都算歧义：
    ① 跨处理器组 —— `logical` 是**组内**编号，组 0 和组 1 都有「CPU 3」（ISS-085）；
    ② 同组内编号重复 —— 不可能的数据，也不能"取后者"把它糊过去。
    与 :func:`engine.affinity_writable` 保持一致：那台机器整条拒，不各写一份判定。
    """
    groups = {t.group for t in view.threads}
    unique = len({t.logical for t in view.threads}) == len(view.threads)
    if len(groups) > 1 or not unique:
        return True, (f'本机拓扑跨 {len(groups)} 个处理器组 {sorted(groups)}'
                      f'（或编号不唯一），而核心编号是组内编号、回读只能给出当前组的'
                      f' 64 位掩码 ⇒ 无法保证绑的是你点的那几个核，也无法回读校验。'
                      f'优先级 / I/O / 内存三项不受影响。')
    return False, ''


def _apply_flag(flag: str, pool: list[int], view: TopologyView,
                reasons: list[str]) -> tuple[bool, str, str]:
    """处理一个「改集合」的开关：就地修改 ``pool``，说明写进 ``reasons``。

    返回 ``(是否继续, 失败码, 失败理由)``。
    """
    spec = intents.FLAG_CATALOG[flag]

    if flag == 'single_l3':
        if view.vendor != 'AMD' or not view.l3_groups:
            return False, CODE_FLAG_UNMET, f'{spec.label}：{spec.unmet_note}'
        # 取线程最多的那块 L3；同尺寸时取首元素最小的 —— 同型号两台机器给出同一个答案
        best = min(view.l3_groups, key=lambda g: (-len(g), min(g)))
        in_l3 = [n for n in pool if n in set(best)]
        reasons.append(f'限制在 L3 分组 {list(best)}（{len(in_l3)} 个线程，'
                       f'本机共 {len(view.l3_groups)} 块）')
        pool[:] = in_l3
        return True, '', ''

    if flag == 'top_efficiency_only':
        classes: dict[int, list[int]] = {}
        for t in view.threads:
            classes.setdefault(t.efficiency, []).append(t.logical)
        if len(classes) < 2:
            return False, CODE_FLAG_UNMET, f'{spec.label}：{spec.unmet_note}'
        top = max(classes)
        keep = set(classes[top])
        reasons.append(f'只取能效档 {top}（{len(keep)} 个线程，本机共 {len(classes)} 档）')
        pool[:] = [n for n in pool if n in keep]
        return True, '', ''

    if flag == 'drop_smt_sibling':
        cores = view.cores()
        if all(len(v) == 1 for v in cores.values()):
            return False, CODE_FLAG_UNMET, f'{spec.label}：{spec.unmet_note}'
        keep = []
        for key in sorted(cores):
            members = [t.logical for t in cores[key] if t.logical in set(pool)]
            if members:
                keep.append(min(members))
        reasons.append(f'每物理核只留一个线程（{len(pool)} → {len(keep)}，留编号小的那个）')
        pool[:] = keep
        return True, '', ''

    if flag == 'avoid_lead_core':
        lead = view.threads[0].logical          # 规范顺序的第一个 = 拓扑首核的第一个线程
        if len(pool) <= 1:
            return False, CODE_EMPTY_SELECTION, f'{spec.label}：{spec.unmet_note}'
        if lead in pool:
            # 不用 list.remove：那个名字在 `verify_service_manifest` 的"删文件"证据表里，
            # 为了让名字像删除而改声明会把一个模块的 deletes_files 翻True —— 假信号。
            pool[:] = [n for n in pool if n != lead]
            reasons.append(f'已排除拓扑首线程 LP{lead}')
        else:
            reasons.append(f'拓扑首线程 LP{lead} 本来就不在候选里，无需排除')
        return True, '', ''

    return True, '', ''


def compile_intent(it: Intent, view: TopologyView) -> Compiled:
    """把意图在这份拓扑上编译成选择集合。失败也是**结果**，不是异常。"""
    if it.version != intents.INTENT_VERSION:
        return Compiled.fail(
            CODE_BAD_VERSION,
            f'意图版本 {it.version} 不是当前版本 {intents.INTENT_VERSION}，'
            f'不做猜测式兼容（要迁移就显式迁移）')
    if not view.threads:
        return Compiled.fail(CODE_NO_TOPOLOGY, '没有拓扑信息，无法编译任何选择')

    unknown = intents.unknown_keys(it.flags)
    if unknown:
        return Compiled.fail(
            CODE_UNKNOWN_FLAG,
            f'模式目录里没有这些开关：{unknown}（已知的：{sorted(intents.FLAG_CATALOG)}）')
    pending = [f for f in it.ordered_flags() if not intents.landing_ready(f)]
    if pending:
        lands = {f: list(intents.FLAG_CATALOG[f].lands) for f in pending}
        return Compiled.fail(
            CODE_EXECUTOR_MISSING,
            f'这些开关还没有执行面，不产出掩码：{sorted(pending)}；落点 {lands}',
            ['落点没接上的开关若被编译成功，就是在声称"做了"而实际什么都没做'
             '（ISS-167/050 那一族）'])

    ambiguous, why = _group_ambiguity(view)
    if ambiguous:
        return Compiled.fail(CODE_CROSS_GROUP, why)
    group = view.threads[0].group

    order = _order_of(view)
    reasons: list[str] = []
    pool = sorted({t.logical for t in view.threads}, key=lambda n: order[n])
    if it.explicit:
        missing = [n for n in it.explicit if n not in order]
        if missing:
            return Compiled.fail(
                CODE_EXPLICIT_ABSENT,
                f'这份意图钉死的编号 {sorted(missing)} 不在本机拓扑里（本机可用 '
                f'{min(order)}-{max(order)}）。钉死的编号**不做翻译**：换一台机器同一个数字'
                f'指向另一个物理核，照套就是 ISS-085 那个「静默绑错核」的形状')
        pool = sorted(set(it.explicit), key=lambda n: order[n])
        reasons.append(f'候选集来自钉死的编号：{list(pool)}')
    flags = it.flag_set()

    for flag in it.ordered_flags():
        if flag in ANCHOR_FLAGS:
            continue                    # 锚点要在集合收敛之后单独核对（见下面那一段）
        if flag in MODE_FLAGS:
            reasons.append(f'{intents.FLAG_CATALOG[flag].label}：只改变写入方式，不改变集合')
            continue
        go, code, why2 = _apply_flag(flag, pool, view, reasons)
        if not go:
            return Compiled.fail(code, why2)
        if not pool:
            # 走到这里说明喂进来的拓扑自相矛盾（例如 L3 分组里的编号不在线程表里）。
            # 宁可拒，也不"按剩下的算"——那种静默裁剪正是 _write_affinity 那条教训。
            return Compiled.fail(CODE_EMPTY_SELECTION,
                                 f'{flag} 之后一个核都不剩（拓扑数据自相矛盾，已拒绝）')

    # ---- 锚点：约束逐条核对，任何一条不成立就拒，不猜替代锚点
    primary: int | None = None
    secondary_threads: tuple[int, ...] = ()
    if 'dual_anchor' in flags:
        spec = intents.FLAG_CATALOG['dual_anchor']
        if len(it.anchors) != 2 or any(a not in order for a in it.anchors):
            return Compiled.fail(
                CODE_BAD_ANCHOR,
                f'{spec.label}：需要两个都在本机拓扑里的编号，实到 {list(it.anchors)}'
                f'（可用编号 {min(order)}-{max(order)}）')
        first, second = it.anchors
        primary, secondary = first, second
        if order[primary][:2] == order[secondary][:2]:
            return Compiled.fail(CODE_SAME_CORE,
                                 f'主锚 LP{primary} 与副锚 LP{secondary} 是同一个物理核的两个'
                                 f'超线程：整核移出会把主锚一起移出去')
        if secondary == view.threads[0].logical:
            return Compiled.fail(
                CODE_SECONDARY_IS_LEAD,
                f'副锚 LP{secondary} 就是拓扑首核，而首核正是该留给系统的那一个'
                f'（要把它挪出去请改用 avoid_lead_core，那条是减法不是独占）')
        moved = {t.logical for t in view.threads if t.core_key == order[secondary][:2]}
        pool = [n for n in pool if n not in moved]
        secondary_threads = tuple(sorted(moved))
        reasons.append(f'副锚 LP{secondary} 整核移出工作池：{sorted(moved)}')
        if primary not in pool:
            # 主锚是用户点名的核，不可协商：它回来，并顶掉同核的代表位
            victims = [n for n in pool if order[n][:2] == order[primary][:2]]
            pool = [n for n in pool if n not in victims] + [primary]
            pool.sort(key=lambda n: order[n])
            reasons.append(f'主锚 LP{primary} 顶掉同核代表 {victims}，仍保持每核一个线程')

    # ---- 上限：截尾必须点名舍掉了谁，且主锚不在舍去之列
    if it.max_cores and len(pool) > it.max_cores:
        kept = list(pool[:it.max_cores])
        dropped = list(pool[it.max_cores:])
        if primary is not None and primary not in kept:
            victim = kept.pop()
            kept.append(primary)
            dropped.append(victim)
            reasons.append(f'主锚 LP{primary} 不参与截尾（换下 {victim}）')
        pool = sorted(kept, key=lambda n: order[n])
        reasons.append(f'按上限 {it.max_cores} 截取，舍去 '
                       f'{sorted(dropped, key=lambda n: order[n])}')

    try:
        mask = logicals_to_mask(pool)
    except ValueError as exc:
        return Compiled.fail(CODE_OUT_OF_RANGE, f'编号超出 64 位掩码：{exc}')

    by_logical = view.by_logical()
    ids = [by_logical[n].cpu_set_id for n in pool]
    if 'soft_cpuset' in flags and any(i is None for i in ids):
        return Compiled.fail(CODE_NO_CPU_SET_ID,
                             '软绑需要每个线程都有 CPU Set 标识，本机拓扑给不出这些编号的 '
                             'cpu_set_id')

    main_target = None
    if 'pin_main_thread' in flags:
        main_target = primary if primary is not None else pool[0]

    return Compiled(ok=True, code=CODE_OK, logicals=tuple(pool),
                    cpu_set_ids=tuple(sorted(i for i in ids if i is not None)),
                    mask=mask, group=group, main_thread=main_target,
                    secondary=secondary_threads, soft='soft_cpuset' in flags,
                    reasons=tuple(reasons))
