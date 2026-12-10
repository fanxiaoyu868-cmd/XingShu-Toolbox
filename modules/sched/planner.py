# -*- coding: utf-8 -*-
"""只读的意图编译门面：把「意图」在本机拓扑上算成一个看得见的答案，一个字节都不写（S6 第一步）。

为什么这个文件必须存在
----------------------
S1/S2 造出模式目录与编译器之后，**产品里没有任何调用者** —— 单测能证明它算得对，
却不能证明用户拿得到（ISS-172 记的就是这种"执行面在包里、入口没接线"的中间态）。
`--sched-plan` 是纯计算层的第一个真调用者，也正是这条设计能验收的那一面：
门面只读，所以它可以被一条 AST 判据钉死「整条路径不许出现任何写入 API」。

只读的门面为什么值得单独一层，而不是写在 cli.py 里
------------------------------------------------
`core/framework/cli.py` 在 `core/` 之下，`core → modules` 是**向上依赖**，
被 `tests/verify_layering.py` 禁止；所以 CLI 只能通过 `hooks.provider()` 拿实现。
这一层就是那个被拿走的实现，同时也是以后新页面「核心调度台」要调的同一个门面 ——
**读侧口径只此一份**：面板与命令行如果各算各的，选核结果迟早和引擎对不上
（同 ISS-150/156/166/168 那一族，一个口径散成多份）。

刻意不做的一件事
--------------
不报告"某个进程的主线程现在钉在哪"。那要打开具体进程、枚举它的线程；
命令行上随手挑一个进程去开句柄既没必要也不安全。本门面只说清**这条意图要不要主线程定核**，
pid 与显式确认留给界面那一步（`threads.pin_main_thread`，它的 `protected` 名单是必填参数，
漏传就是 TypeError —— 硬闸不会因为换了入口就变软）。
"""
from __future__ import annotations

from ...core.cpu_mask import logicals_to_mask
from ...core.result import Result
from . import compiler, engine, intents, presets

#: 内置意图：只用来让命令行第一次就有东西可编译，**不是预设**（不落盘、不参与规则）。
#: 每条的 label 必须说清算的是什么，因为这条答案直接决定用户在界面上点"应用"时
#: 系统被改成什么样 —— 名字与语义对不上，就是 ISS-021 那一族（话跟着结果，不是结果跟着话）。
BUILTIN_INTENTS: tuple[compiler.Intent, ...] = (
    compiler.Intent(
        name="全集（不改选核）",
        flags=(), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="每物理核只留一个线程",
        flags=('drop_smt_sibling',), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="去 SMT 兄弟并避开首核",
        flags=('drop_smt_sibling', 'avoid_lead_core'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="单 CCD 的 8 个核",
        flags=('single_l3', 'drop_smt_sibling'), max_cores=8,
        portable=True,
    ),
    # --- FlexCore V1-V9 全模式集成（公益免费全开放）---
    compiler.Intent(
        name="V1 · 轻量兼容（CPU Set 软绑）",
        flags=('soft_cpuset',), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V2 · 日常均衡（软绑 + 主线程定核）",
        flags=('soft_cpuset', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V3 · 分区稳态（硬掩码圈定核心）",
        flags=(), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V4 · 分区强化（硬掩码 + 主线程定核）",
        flags=('pin_main_thread',), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V5 · 闪电的极意（排除主核 SMT 兄弟）",
        flags=('drop_smt_sibling', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V6 · 主核韧性（去 SMT + 避首核 + 主线程）",
        flags=('drop_smt_sibling', 'avoid_lead_core', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V7 · 主核专注（单 CCD/L3 + 去 SMT + 主线程）",
        flags=('single_l3', 'drop_smt_sibling', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V8 · 双星（主/副双锚点 + 副锚整核排除）",
        flags=('dual_anchor', 'drop_smt_sibling', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
    compiler.Intent(
        name="V9 · 揽月（避首核 + 双锚点 + 副锚整核排除）",
        flags=('dual_anchor', 'avoid_lead_core', 'drop_smt_sibling', 'pin_main_thread'), max_cores=0,
        portable=True,
    ),
)

#: 命令行上 `--flags` 的分隔符；一次解析、两处复用（CLI 与测试都走 parse_flags）。
_FLAG_SEPS = (',', '，', '、', ' ')


def parse_flags(text: str) -> tuple[list[str], list[str]]:
    """把用户写的开关串拆成（认识的，不认识的）。

    **不认识的绝不静默丢掉**：`Intent` 里有 `unknown_flag` 这条 code，但那是编译器的
    兜底；门面拿到"没落盘的一个词"就直接拒绝，因为把 `drop_smt_sibiling`（拼错）
    当成"用户没勾这个开关"是静默改变结果 —— 与"点了 8 个只绑 7 个"同一条病。
    """
    raw = str(text or '')
    for sep in _FLAG_SEPS[1:]:
        raw = raw.replace(sep, _FLAG_SEPS[0])
    parts = [p.strip() for p in raw.split(_FLAG_SEPS[0]) if p.strip()]
    known, unknown = [], []
    for part in parts:
        (known if intents.is_known(part) else unknown).append(part)
    return known, unknown


def _flat(res: Result, **payload) -> dict:
    """把 Result 与附加字段**平铺**成同一个 dict（与 `_status_payload()` 同一约定）。

    CLI 侧的 `_result_of()` 用的是 `strip_core(d)`：核心键进字段、**其余直接进 extra**。
    门面如果返回 `Result.as_dict()`（payload 嵌在 `extra` 里），用户在 `--json` 看到的
    就是 `extra.extra` —— 同一个包在不同层被解释成两种形状（ISS-156 那一族）。
    """
    d = res.as_dict()
    merged = dict(d.pop("extra", None) or {})
    merged.update(payload)
    d.update(merged)
    return d


def available() -> list[dict]:
    """能编译的候选清单：内置意图 + 用户存过的预设。"""
    out = [{"name": it.name, "source": "内置", "flags": list(it.flags),
            "max_cores": int(it.max_cores)} for it in BUILTIN_INTENTS]
    for entry in presets.list_presets():
        name = str(entry.get("name") or "")
        if not name:
            continue
        it = presets.intent_of(entry)
        out.append({
            "name": name,
            "source": "预设",
            "flags": list(it.flags) if it is not None else [],
            "max_cores": int(it.max_cores) if it is not None else 0,
            "has_intent": it is not None,
            "portable": bool(it.portable) if it is not None else False,
            "stored_logicals": sorted({int(n) for n in (entry.get("logicals") or [])
                                       if isinstance(n, int)}),
        })
    return out


def _builtin(name: str) -> compiler.Intent | None:
    for it in BUILTIN_INTENTS:
        if it.name == name:
            return it
    return None


def compiled(name: str = "", flags_text: str = "", max_cores: int = 0,
             threads: list[dict] | None = None):
    """把「内置意图 / 命令行临时开关」编译成 `compiler.Compiled`；预设与清单给 None。

    `plan()` 的这两条分支也走这里 —— **预览与写入必须是同一次编译的产物**，
    否则界面上说"7 个核"而真下发的是另一份掩码（"点了 8 个只绑 7 个"那一族）。
    未知开关在这里抛 `ValueError`（不是返回 None）：返回 None 会被调用方读成
    "这不是内置意图"，把拼错当成没填。
    """
    if isinstance(max_cores, bool) or not isinstance(max_cores, int):
        raise TypeError(f"max_cores 必须是 int，给的是 {max_cores!r}")
    if max_cores < 0:
        raise ValueError(f"max_cores 不能是负数（{max_cores}）")
    known, unknown = parse_flags(flags_text)
    if unknown:
        raise ValueError(f"开关 {unknown} 不在模式目录里")
    if threads is None:
        threads = engine.cpu_threads()
    view = presets.view_of(threads)
    if known:
        intent = compiler.Intent(name="(命令行临时)", flags=tuple(known),
                                 max_cores=max_cores)
    else:
        intent = _builtin(str(name or ""))
    if intent is None:
        return None
    return compiler.compile_intent(intent, view)


def _describe(logicals: list[int], view_threads: list[dict],
              compiled_soft: bool) -> dict:
    """把一份编号结果补成"看得见的东西"：掩码、CPU Set 标识、软绑与否。"""
    mask = logicals_to_mask(logicals) if logicals else 0
    ids = engine.cpusets_of_selection(view_threads, logicals) if logicals else None
    return {"logicals": list(logicals), "mask": mask, "mask_hex": f"0x{mask:X}",
            "cpu_set_ids": list(ids) if ids else [], "cpuset_lookup_ok": ids is not None,
            "soft": bool(compiled_soft)}


def plan(name: str = "", flags_text: str = "", max_cores: int = 0) -> dict:
    """编译一个意图并返回结果（**零写入**）。返回 `Result.as_dict()`。

    三种来源，优先级从明确到宽：
    ① `flags_text` 非空 ⇒ 现场拼一个临时意图（不读任何存储）；
    ② `name` 命中内置意图 ⇒ 用内置；
    ③ `name` 命中预设 ⇒ 走 `presets.resolve()` 那**一份**载入判定
       （同机 / 换机不可移植 / 换机自洽重放三条路都在它里面，门面不另写第二份）；
    ④ 三个都不给 ⇒ 内置清单 + 预设清单，让用户知道有什么可点名。
    """
    if isinstance(max_cores, bool) or not isinstance(max_cores, int):
        raise TypeError(f"max_cores 必须是 int，给的是 {max_cores!r}")
    if max_cores < 0:
        raise ValueError(f"max_cores 不能是负数（{max_cores}）")

    threads = engine.cpu_threads()
    view = presets.view_of(threads)

    known, unknown = parse_flags(flags_text)
    if unknown:
        return _flat(Result.failure(
            f"开关 {unknown} 不在模式目录里；目录里的开关是 "
            f"{sorted(intents.FLAG_CATALOG)}"))

    # ---------- ① ad-hoc ----------
    if known:
        if name:
            return Result.failure("给了 --flags 就别再同时给预设名：现场拼的意图"
                                  "与存档的意图是两件事，不能混着要").as_dict()
        got = compiled(flags_text=flags_text, max_cores=max_cores, threads=threads)
        assert got is not None  # known 非空 ⇒ 临时意图一定编得出来
        payload = {"source": "临时", "flags": known, "max_cores": max_cores,
                   **_describe(list(got.logicals), threads, got.soft),
                   "main_thread": bool('pin_main_thread' in known)}
        if 'pin_main_thread' in known:
            payload["note"] = ("这条意图要求主线程定核；本命令不打开任何进程，"
                               "要钉某个进程的主线程请在界面上点名该进程")
        return _flat(got.as_result(), **payload)

    # ---------- ② 内置 ----------
    hit = _builtin(name)
    if hit is not None:
        got = compiled(name=hit.name, threads=threads)
        assert got is not None
        return _flat(got.as_result(), source="内置", name=hit.name,
                     flags=list(hit.flags), max_cores=hit.max_cores,
                     **_describe(list(got.logicals), threads, got.soft),
                     main_thread=bool('pin_main_thread' in hit.flags))

    # ---------- ③ 预设 ----------
    if name:
        listed = [row["name"] for row in available() if row["source"] == "预设"]
        if name not in listed:
            return Result.failure(
                f"没有叫「{name}」的可编译对象；内置：{[i.name for i in BUILTIN_INTENTS]}；"
                f"已存预设：{listed or ['（一个都没有）']}").as_dict()
        resolved = presets.resolve(name, threads)
        logicals = [n for n in (resolved.get("extra") or {}).get("logicals") or []
                    if isinstance(n, int)]
        entry = next((e for e in presets.list_presets()
                      if str(e.get("name") or "") == name), {})
        it = presets.intent_of(entry)
        soft = bool(it is not None and 'soft_cpuset' in it.flags)
        described = _describe(logicals, threads, soft)
        ok = bool(resolved.get("ok"))
        merged = {"source": "预设", "name": name,
                  "flags": list(it.flags) if it is not None else [],
                  "main_thread": bool(it is not None and 'pin_main_thread' in it.flags),
                  "portable": bool(it.portable) if it is not None else False,
                  "recompiled": bool((resolved.get("extra") or {}).get("recompiled"))}
        if ok:
            # 拒绝时不产出半个答案（编译器那条「点 8 个只绑 7 个」的教训在这里同样成立）：
            # 一份空 logicals + mask=0 混在失败结果里，下游很容易读成"那就绑 0 个核"。
            merged.update(resolved.get("extra") or {})
            merged.update(described)
        return _flat(Result(ok=ok, msg=str(resolved.get("msg") or ""), noop=True),
                     **merged)

    # ---------- ④ 清单 ----------
    rows = available()
    msg = (f"本机 {len(view.threads)} 个逻辑处理器、{len(view.l3_groups)} 组共享 L3"
           f"（{view.vendor or '厂商未知'}）；可编译对象 {len(rows)} 个")
    return _flat(Result(ok=True, msg=msg, noop=True),
                 source="清单", count=len(rows), items=rows)
