# -*- coding: utf-8 -*-
"""模式目录：把「想要什么样的核」拆成一组**有落点、有前置条件**的布尔开关。

为什么要单独一张目录（S1 的第一半）
----------------------------------
现在的预设存的是**摊平后的最终编号**（`presets.save_preset(logicals=[0,1,2,3])`）。
那存的是"算式的结果"，不是"算式"：换一台机器（甚至同一台机器改了 SMT/停车设置）
编号指向就变了，只能整条拒载 —— `presets.fingerprint_reason()` 干的就是这个。
改成存**意图**之后，同一份选择在 8 核与 32 核上可以各自重编译出一份掩码。

这张目录就是"意图"的字母表。每个开关必须回答四个问题，缺一个就不许进目录：

1. **语义**：用户勾它的时候在要什么（面板、`--sched-plan`、审计文案都从这里取，
   不再各处另写一遍 —— 同一句话写四份迟早和代码对不上，ISS-150/156/166 同族）。
2. **落点**：最终落到哪个 Win32 API。空元组表示**纯选择约束**：它只改变候选集合，
   由 :func:`engine.apply` 现有的 `SetProcessAffinityMask` 那一步承载。
3. **前置条件**：硬件上必须成立的事实。不成立时编译器**明确拒绝**（`flag_unmet`），
   而不是"这条开关这次没作用"——静默忽略是 ISS-058/059 那一族最难查的形状。
4. **读回**：写完用什么接口证明它真的生效了。**填不出读回的开关不许有执行面**
   （本仓铁律：读不回来的东西不改；见 ISS-045/047/069 与 `affinity_writable` 第二条理由）。

``EXECUTED_LANDINGS`` 是这张目录与执行面之间唯一的耦合点：目录可以先收录一个
"Windows 给了接口、本工具还没接上"的开关，但只要它的落点不在这张表里，
编译器就返回 ``executor_missing`` 而**不产出掩码** —— 于是"计划里有、代码里没有"
这件事在判据层面不可能存在（ISS-167 那条注释骗人的病根）。
"""
from __future__ import annotations

from dataclasses import dataclass, field


#: 意图格式的当前版本。v0 = 今天磁盘上那份「摊平编号 + 拓扑指纹」的预设，
#: 由 S2 一次性包装成 v1（`portable=True`），不改写用户的原始编号。
INTENT_VERSION = 1

#: 已经**接上执行面**的落点 API（小写比较）。这张表说的是"写入路径存在于产品里并且带写后读回"，
#: **不是**"用户现在点得到"——入口那一层缺的是 ISS-172，两者分开记，否则一张表要背两种意思。
#: 本机有没有这对导出是另一道闸（`engine.cpusets_supported()` / `threads.api_supported()`），
#: 编译器不碰 Win32，所以它只看这张表。
#:
#: ⚠ 这张表在 S3 落地时**漏更过一次**：`setprocessdefaultcpusets` 已经写进 engine 并带读回，
#: 表里却还只有亲和性 ⇒ `landing_ready('soft_cpuset')` 恒假，编译器把一个可执行的开关判成
#: "执行面缺失"而拒绝 —— 与 ISS-059 同一族（把"有但没登记"读成"没有"）。
#: 现在由 `tests/test_sched_compiler.py::test_能力表与真实执行面双向对齐` 双向钉住，
#: 不再靠阶段锁的常量。
EXECUTED_LANDINGS: frozenset[str] = frozenset({
    'setprocessaffinitymask',
    'setprocessdefaultcpusets',
    'setthreadselectedcpusets',
})

#: 代码里有写入函数、但**刻意不算接上执行面**的落点，连同"凭什么不算"的可核对事实。
#: 例：`threads.write_ideal_processor` 存在，但跨进程实测六次全 err=31（ISS-174），
#: 所以 `pin_main_thread` 的默认路径不调用它 —— 表里没有它，目录里的落点也不列它。
NOT_WIRED_LANDINGS: dict[str, str] = {
    'setthreadidealprocessorex': '跨进程写入实测六次全部 ERROR_GEN_FAILURE(31)（ISS-174），'
                                 'product 路径默认关（pin_main_thread.set_ideal=False）',
}


@dataclass(frozen=True)
class FlagSpec:
    key: str
    label: str
    semantics: str
    lands: tuple[str, ...]
    requires: str
    read_back: str
    #: 前置条件不成立时的拒绝口径（写进 reasons，让人知道这不是"忘了勾"）
    unmet_note: str = ''
    #: 与其他开关的关系：'independent' / 需要别的开关先满足时才可用
    needs: tuple[str, ...] = field(default=())

    @property
    def pure_selection(self) -> bool:
        return not self.lands


FLAG_CATALOG: dict[str, FlagSpec] = {
    'drop_smt_sibling': FlagSpec(
        key='drop_smt_sibling',
        label='每物理核只留一个线程',
        semantics='把超线程的兄弟线程从选择集合里剔掉：同一个物理核的两个逻辑线程共享'
                  '取指/执行资源，游戏主线程在兄弟线程上被抢时延迟会抖。',
        lands=(),
        requires='存在 SMT（至少一个物理核有 2 个以上逻辑线程）',
        read_back='GetProcessAffinityMask（与写入同一个掩码口径）',
        unmet_note='本机没有超线程：每个物理核本来就只有一个线程，这条开关无从生效',
    ),
    'avoid_lead_core': FlagSpec(
        key='avoid_lead_core',
        label='避开首核（中断/DPC 常落点）',
        semantics='把拓扑上排在最前的那个逻辑线程从工作集合里减掉，给系统中断与 DPC 留位置。',
        lands=(),
        requires='候选集合在减掉首线程后仍非空',
        read_back='GetProcessAffinityMask',
        unmet_note='只有一个可用逻辑线程：减掉首核就什么都不剩了',
    ),
    'single_l3': FlagSpec(
        key='single_l3',
        label='全部落在同一块 L3（同 CCD）',
        semantics='跨 CCD 要过 Infinity Fabric，核间通信与共享缓存都会掉速；'
                  '这条把选择集合限制在一个 L3 实例内。',
        lands=(),
        requires='厂商为 AMD 且系统给出至少两个 L3 分组',
        read_back='GetProcessAffinityMask',
        unmet_note='本机拿不到 CCD/L3 分组（非 AMD，或 L3 关系读不到）——'
                   '不做"当成一条满足"的放宽',
    ),
    'top_efficiency_only': FlagSpec(
        key='top_efficiency_only',
        label='只取最高能效档（性能核）',
        semantics='Intel 混合架构下按 EfficiencyClass 取最高档；把游戏限制在大核上。',
        lands=(),
        requires='本机有 2 个以上能效档',
        read_back='GetProcessAffinityMask',
        unmet_note='本机只有一个能效档（AMD 全部为 0）：据此分 P/E 就是编造，'
                   '见 cpu_threads 里那条提醒',
    ),
    'dual_anchor': FlagSpec(
        key='dual_anchor',
        label='主/副双锚点：副锚整核移出工作池',
        semantics='指定两个锚点核：主锚给关键线程，副锚独占（连同它的 SMT 兄弟）不放进'
                  '普通工作集合，避免系统线程把它挤满。',
        lands=(),
        requires='两个锚点编号都在本机拓扑里、同组、不同物理核，且副锚不是拓扑首核；'
                 '排除副锚整核后仍有工作核',
        read_back='GetProcessAffinityMask',
        unmet_note='锚点约束不成立时逐项拒绝（same_core_anchor / '
                   'secondary_is_lead_core / empty_selection），不猜一个替代锚点',
    ),
    'soft_cpuset': FlagSpec(
        key='soft_cpuset',
        label='软绑（CPU Set，可被系统再平衡）',
        semantics='用 Process CPU Sets 表达"允许在这些核上跑"，调度器仍可在集合内再平衡；'
                  '硬掩码则完全锁死。',
        lands=('SetProcessDefaultCpuSets',),
        requires='本机有 Process CPU Sets 接口（Win11+）且选中的每个线程都有 cpu_set_id',
        read_back='GetProcessDefaultCpuSets（required=0 且返回真值 = 未设置，不是失败）',
        unmet_note='本机 kernel32 没有这对导出，或选中的线程没有 CPU Set 标识',
    ),
    'pin_main_thread': FlagSpec(
        key='pin_main_thread',
        label='主线程单独定核',
        semantics='只把进程的主线程钉在锚点核上，其余线程留在工作集合里。'
                  '收益比整进程绑核小得多、风险却更大 —— **绑错线程比绑错核更糟**。',
        #: 只列真在默认写路径上的那一个 API。`SetThreadIdealProcessorEx` 有写入函数但
        #: 跨进程实测不可用（ISS-174），列进落点就等于让"就绪"两个字说谎。
        lands=('SetThreadSelectedCpuSets',),
        requires='能唯一确定主线程（创建时间唯一最早，且它离进程创建时间不超过 1 毫秒），'
                 '且进程未跨处理器组',
        read_back='GetThreadSelectedCpuSets（默认 [] = 未选择；读不回原值即拒绝写）',
        unmet_note='并列最早 / 偏差超上限 / 读不到创建时间时返回对应 code 并一个字节都不写；'
                   '计划原本的第二个信号（离进程创建时间最近）与第一个数学等价、不构成互证，'
                   '已按 ISS-173 从实现里删掉 —— 剩下的置信度由"只允许显式动作"兜',
    ),
}


def is_known(key: str) -> bool:
    return key in FLAG_CATALOG


def unknown_keys(keys) -> list[str]:
    """目录里没有的开关名（编译器据此拒绝，不静默丢掉）。"""
    return [k for k in keys if k not in FLAG_CATALOG]


def landing_ready(key: str) -> bool:
    """这个开关的落点是否已经有执行面（纯选择开关恒真）。"""
    spec = FLAG_CATALOG.get(key)
    if spec is None or spec.pure_selection:
        return True
    return all(api.lower() in EXECUTED_LANDINGS for api in spec.lands)
