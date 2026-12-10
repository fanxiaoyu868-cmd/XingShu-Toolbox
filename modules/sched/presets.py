# -*- coding: utf-8 -*-
"""调度预设与调度规则：把「哪一组核心 + 三档优先级」存成命名方案，并可按进程名常驻自动套用。

为什么载入前必须比指纹（本模块存在的全部理由）
--------------------------------------------
核心编号**按机器变**：`logical`（`SYSTEM_CPU_SET_INFORMATION.Number`）是组内编号，
同一份「CPU 0-3」在 8 核机器与 32 核机器上指向完全不同的东西，换一台机器照套
就是绑错核——与 ISS-085 同源。所以预设连同**拓扑指纹**一起存，载入前比对，
**不符就拒绝**，不做"尽力而为地照套"。规则引用的也是预设，因此同一道闸自动管住规则。

指纹只记能判等的最小集合：厂商、逻辑线程数、处理器组数、能效等级多重集、CCD 尺寸多重集。
**刻意不记 `cpu_set_id`**：它也按机器/BIOS 变，记了反而在换机时给出一个假的"匹配"。

v2 之后：存的是意图，编号退化成"存档时算出的结果"
----------------------------------------------
上面那道闸是**因为**旧格式只有编号才存在的。S2 起条目带 `intent`（模式目录里的开关）、
`topo`（存档那一刻的拓扑快照，自洽重放要用）、`compiled`（存档时算出的编号与掩码）、
`derived_by`，于是同一份选择在另一台机器上可以**重编译**而不必整条拒载。

三条不是"胆量"而是"事实"的约束，写在代码里而不只写在这里：

1. **v0 存量一律包成"钉死编号"的意图（`explicit`）且 `portable=False`**。旧数据里没有
   任何意图信息，从编号反推一组开关是**拟合**不是还原：本机这类「LP0-15」既可能是
   「每物理核留一个」也可能是「就是这 16 个编号」，两种解释都能对上存档编号，而它们在
   另一台机器上给出完全不同的集合。挑一个当"用户的意图"就是编造，而这条编造的后果
   正是 ISS-085（换机静默绑错核）。所以迁移只做无损那一种，并在 `derived_by` 里写明
   是包装 —— 要可移植就用新页面按开关重存一份。
2. **换机重编译前必须做意图自洽重放**：拿条目里存档的 `topo` 把这条意图重算一遍，
   结果与存档 `compiled` 逐等才允许换机重编译。不自洽（多半是编译器语义变了、或文件
   被手工编辑过）就退回整条拒载，并把"不自洽"点名说出去。
3. **同机路径一行未改**：:func:`resolve` 在同机时仍返回存档编号，沿用原有两道闸
   （无指纹拒、编号不在本机拒），所以这次改动**没有**让任何既有拒绝变得更宽松。

预设不是备份
------------
它不改任何机器状态、没有"恢复"语义，因此不走 F2 `WriteTxn`，也不进
`modules/backup_ownership.py` 的归属表（那套管的是「谁写的键谁能还」）。
真正改进程的是 :func:`engine.apply`，那条路自带快照 + 回读 + 回滚 + 审计。
迁移会重写这份文件，所以先落 `.bak`、整批一次原子写：写失败就是没迁移，
不许留下"一半条目是 v2、一半是 v1"的中间态。

返回值一律走 `Result`：`verify_result_contract` 的 R2/R2b 两条棘轮要求产品代码里
手写的 ok 结果字面量数量**恰好等于基线**，在这里手写一个 dict 就得改一次基线数字。
"""
from __future__ import annotations

import os
import time

from ...core import paths
from ...core.jsonstore import load_json, save_json_safe
from ...core.result import Result
from . import compiler

_PRESETS_DIR = paths.app_data_dir()
_PRESETS_PATH = os.path.join(_PRESETS_DIR, "sched_presets.json")

#: 三档优先级里"不修改"用 None 表示（与面板的 `（不修改）` 项同形）
KNOBS = ("priority", "io", "memory")

#: 磁盘格式版本。1 = 旧的「摊平编号 + 拓扑指纹」（读路径仍接受，见 `_load`）；
#: 2 = 存**意图**（`intent` / `topo` / `compiled` / `derived_by`），编号仍在条目里
#: 作为"存档时算出的结果"，所以旧读取路径（面板列表、`resolve` 的同机分支）零改动。
#: 只有 2 会被写出，故只留这一个常量——写 1 的那条分支早已不在。
PRESET_VERSION_INTENT = 2


def _load() -> dict:
    """整份文件：``{"presets": {名字: 方案}, "rules": {进程名: 规则}}``。

    只认这一种形状，读不到或形状不对一律当空的。
    **不做旧格式兼容**：预设与规则都还没进过任何构建产物，不存在真实用户数据，
    加一段"如果是旧格式就……"只会多一条永远测不到的分支。
    """
    data = load_json(_PRESETS_PATH, {})
    if not isinstance(data, dict):
        return {"presets": {}, "rules": {}}
    presets = data.get("presets")
    rules = data.get("rules")
    return {
        "presets": presets if isinstance(presets, dict) else {},
        "rules": rules if isinstance(rules, dict) else {},
    }


def _save(data: dict) -> bool:
    os.makedirs(_PRESETS_DIR, exist_ok=True)
    return save_json_safe(_PRESETS_PATH, data)


def fingerprint(threads: list[dict]) -> dict:
    """拓扑指纹：只记**跨机可变、同机稳定**的量。"""
    from .engine import ccd_groups, cpu_vendor

    classes: dict[int, int] = {}
    for t in threads:
        classes[t["efficiency"]] = classes.get(t["efficiency"], 0) + 1
    return {
        "vendor": cpu_vendor(),
        "logical": len(threads),
        "groups": len({t["group"] for t in threads}),
        "classes": {str(k): v for k, v in sorted(classes.items())},
        "ccds": sorted(len(g) for g in ccd_groups()),
    }


def fingerprint_reason(saved: dict, now: dict) -> str:
    """返回空串表示匹配；否则返回**为什么不能载入**（点名差异，不说"不匹配"三个字）。"""
    if not isinstance(saved, dict) or not saved:
        return "这条预设没有拓扑指纹（老数据或手工编辑过），无法确认它是在哪台机器上存的"
    diffs = []
    for key, label in (("vendor", "CPU 厂商"), ("logical", "逻辑线程数"), ("groups", "处理器组数")):
        if saved.get(key) != now.get(key):
            diffs.append(f"{label} {saved.get(key)}→{now.get(key)}")
    if saved.get("classes") != now.get("classes"):
        diffs.append(f"能效等级分布 {saved.get('classes')}→{now.get('classes')}")
    if saved.get("ccds") != now.get("ccds"):
        diffs.append(f"CCD 尺寸 {saved.get('ccds')}→{now.get('ccds')}")
    if diffs:
        return "本机拓扑与保存时不同：" + "；".join(diffs)
    return ""


# ---------------------------------------------------------------- 拓扑视图与自洽重放


def view_of(threads: list[dict]) -> compiler.TopologyView:
    """当前这份线程表 → 编译器要的视图（厂商与 L3 分组按现机器取）。

    与 :func:`fingerprint` 用**同一批**来源（`engine.cpu_vendor()` /
    `engine.ccd_groups()`），否则"指纹说是一台机器、编译器看到的是另一台拓扑"
    就成了两份口径 —— 那正是这批缺陷反复登记的病。
    这里**不包 try**：那两个函数自己就把失败折成 `""` / `[]` 返回了（读不到 L3 关系
    就是"拿不到分组"，不是异常），再套一层 `except Exception` 只是给 R3 棘轮添一处
    吞异常站点。
    """
    from . import engine

    return compiler.make_view(threads, engine.ccd_groups(), engine.cpu_vendor())


def archived_view(entry: dict) -> compiler.TopologyView:
    """把条目里存档的 `topo` 还原成视图；没有存档就返回空视图（自洽重放会因此拒）。"""
    topo = entry.get("topo") or {}
    rows = topo.get("threads") or []
    dicts = [{"logical": r[0], "group": r[1], "core": r[2], "cpu_set_id": r[3],
              "efficiency": r[4]} for r in rows]
    return compiler.make_view(dicts, topo.get("l3_groups") or [],
                              str(topo.get("vendor") or ""))


def topo_snapshot(view: compiler.TopologyView) -> dict:
    """存档用的紧凑拓扑：每线程 5 个数，够用且不塞进用不上的字段。"""
    return {
        "threads": [[t.logical, t.group, t.core, t.cpu_set_id, t.efficiency]
                    for t in view.threads],
        "l3_groups": [list(g) for g in view.l3_groups],
        "vendor": view.vendor,
    }


def intent_of(entry: dict):
    """条目里的意图；v1（没有意图）返回 None，调用方据此走旧的整条拒载语义。"""
    data = entry.get("intent")
    return compiler.intent_from_dict(data) if isinstance(data, dict) else None


def replay(entry: dict) -> tuple[bool, str]:
    """**意图自洽重放**：这条意图在它存档时的拓扑上，算出来是不是就是存档编号。

    返回 `(自洽, 理由)`。这是换机重编译唯一的护栏 —— 过了它才说明"这份意图和这份结果
    确实配套"，而不是有人手改过其中一个。编译器以后改了语义，旧条目会在这里被抓住，
    而不是在新机器上悄悄给出一个不同的集合。
    """
    it = intent_of(entry)
    if it is None:
        return False, "这条预设没有记录意图（旧格式且未迁移），无从重放"
    stored = [n for n in (entry.get("logicals") or []) if isinstance(n, int)]
    if not stored:
        return False, "存档里没有编号，自洽重放无从比对"
    got = compiler.compile_intent(it, archived_view(entry))
    if not got.ok:
        return False, f"意图在存档拓扑上就编不出结果（{got.code}）：{got.reasons[0]}"
    if list(got.logicals) != sorted(stored):
        return False, (f"意图与存档编号不自洽：重放得到 {list(got.logicals)}，"
                       f"存档记的是 {sorted(stored)}")
    return True, ""


# ---------------------------------------------------------------- 预设


def list_presets() -> list[dict]:
    """按存储顺序返回预设，每项带 `name` 与 `fp`。"""
    out = []
    for name, entry in _load()["presets"].items():
        if isinstance(entry, dict):
            out.append(dict(entry, name=name))
    return out


def save_preset(name: str, *, logicals: list[int] | None = None,
                intent: compiler.Intent | None = None,
                priority=None, io=None, memory=None,
                threads: list[dict] | None = None, overwrite: bool = False) -> dict:
    """把一份选择存成命名方案。`threads` 缺省时现读本机拓扑（测试里传合成数据）。

    两种存法，语义不同且**都如实存下来**（`derived_by`）：

    * `logicals=[...]` —— 面板现在的用法：用户勾的就是编号。存成"钉死编号"的意图
      （`explicit`）且 `portable=False`。理由见本文件 docstring 第 1 条约束：
      从编号反推开关是拟合不是还原，猜一个解释就是准备在换机时绑错核。
    * `intent=Intent(flags=(...))` —— 新页面 / CLI 的用法：存的是开关，
      换机时按意图重编译（`portable` 由意图自己说）。
    """
    name = (name or "").strip()
    if not name:
        return Result.failure("方案名不能为空").as_dict()
    if len(name) > 40:
        return Result.failure(f"方案名太长（{len(name)} 字，上限 40）").as_dict()
    if intent is None and not logicals:
        return Result.failure("至少要选一个逻辑处理器；什么都不选不构成一个方案").as_dict()
    if threads is None:
        from .engine import cpu_threads
        threads = cpu_threads()
    view = view_of(threads)

    if intent is None:
        unknown = [n for n in logicals if n not in {t.logical for t in view.threads}]
        if unknown:
            return Result.failure(f"这些编号不在本机拓扑里：{unknown}").as_dict()
        it = compiler.Intent(name=name, explicit=tuple(sorted(set(int(n) for n in logicals))),
                             priority=priority, io=io, memory=memory, portable=False)
        derived_by = "explicit"
    else:
        if priority is not None or io is not None or memory is not None:
            # 三档优先级给了两个来源（意图里一份、 kwargs 一份）就是两条账本，
            # 迟早出现"存的是 128、生效的是 32"。只能有一个出处。
            return Result.failure("传了 intent 就不要另传 priority/io/memory："
                                  "档位以意图里的为准").as_dict()
        it = compiler.intent_from_dict({**compiler.intent_to_dict(intent), "name": name})
        derived_by = "user"

    compiled = compiler.compile_intent(it, view)
    if not compiled.ok:
        # 存一条本机都编不出结果的预设 = 当场造一条僵尸配置（ISS-050 那一族）
        return Result.failure(f"这份意图在本机编不出结果，已拒绝保存（{compiled.code}）："
                              f"{compiled.reasons[0]}").as_dict()
    if not compiled.logicals:
        return Result.failure("这份意图在本机上一个核都不剩，已拒绝保存").as_dict()

    data = _load()
    stored = data["presets"]
    if name in stored and not overwrite:
        return Result.failure(f"已存在同名方案「{name}」；要覆盖请勾确认").as_dict()
    stored[name] = {
        "logicals": list(compiled.logicals),          # 存档时算出的结果（同机直接用）
        **{k: v for k, v in zip(KNOBS, (it.priority, it.io, it.memory))},
        "fp": fingerprint(threads),
        "version": PRESET_VERSION_INTENT,
        "intent": compiler.intent_to_dict(it),
        "compiled": {"logicals": list(compiled.logicals), "mask": compiled.mask},
        "topo": topo_snapshot(view),
        "derived_by": derived_by,
        "saved_at": int(time.time()),
    }
    if not _save(data):
        return Result.failure("写入预设文件失败，已拒绝保存（没有落盘就没有下次载入）").as_dict()
    how = ("按开关存的意图，换一台机器会自动重编译" if it.portable
           else "钉的是编号，换一台机器会拒绝载入（要可移植请按开关重存）")
    return Result(ok=True, msg=f"已存为方案「{name}」（{len(compiled.logicals)} 个核心；{how}）",
                  extra={"derived_by": derived_by, "portable": it.portable}).as_dict()


def delete_preset(name: str) -> dict:
    data = _load()
    if name not in data["presets"]:
        return Result.failure(f"没有名为「{name}」的方案").as_dict()
    refs = rules_referencing(name)          # 删方案会留下引用它的僵尸规则，必须当场说
    data["presets"].pop(name)
    if not _save(data):
        return Result.failure("删除未能落盘，文件里还有这条方案").as_dict()
    tail = f"；仍有 {len(refs)} 条规则引用它（{', '.join(refs[:3])}），它们会一直报错直到改绑" if refs else ""
    return Result(ok=True, msg=f"已删除方案「{name}」{tail}").as_dict()


def resolve(name: str, threads: list[dict]) -> dict:
    """把方案翻回**这次真能应用**的选择；不能应用时 `ok=False` 并说明原因。

    三条路径，宽松程度**只在"有意图、且自洽重放过"时才比今天大**：

    1. 指纹相符（同一台机器）—— 与今天逐字一致：返回存档编号，编号不在本机就拒。
    2. 指纹不符 + 不可移植（v0 包装、或面板按编号存的）—— 仍整条拒载，
       并把"为什么这条不可移植"说清楚（`derived_by`）。
    3. 指纹不符 + 可移植 —— 先做**意图自洽重放**（:func:`replay`），过了才在当前拓扑上
       重编译；重编译失败就拒，不猜、不"尽量套"。
    """
    entry = _load()["presets"].get(name)
    if not isinstance(entry, dict):
        return Result.failure(f"读不到方案「{name}」").as_dict()
    reason = fingerprint_reason(entry.get("fp") or {}, fingerprint(threads))
    knobs = {k: entry.get(k) for k in KNOBS}
    stored = [n for n in (entry.get("logicals") or []) if isinstance(n, int)]

    if not reason:
        # ---------- 同机：旧语义一行未改 ----------
        known = {t["logical"] for t in threads}
        missing = [n for n in stored if n not in known]
        if missing:
            return Result.failure(f"拒绝载入「{name}」：编号 {missing} 不在本机拓扑里").as_dict()
        if not stored:
            return Result.failure(f"方案「{name}」没有记录任何核心").as_dict()
        return Result(ok=True, msg=f"方案「{name}」可用（{len(stored)} 个核心）",
                      extra={"logicals": sorted(set(stored)), **knobs}).as_dict()

    # ---------- 换机 ----------
    it = intent_of(entry)
    if it is None or not it.portable:
        who = ("这条预设没有记录意图（旧格式且未迁移）" if it is None else
               f"这条预设钉的是编号（derived_by={entry.get('derived_by') or 'v1'}）")
        return Result.failure(
            f"拒绝载入「{name}」：{reason}；{who}，换机器照抄编号就是绑错核（ISS-085）。"
            f"要跨机器可用请按开关重存一份意图").as_dict()

    is_consistent, bad = replay(entry)
    if not is_consistent:
        return Result.failure(
            f"拒绝载入「{name}」：{reason}，且换机重编译的前置没通过 —— {bad}").as_dict()

    got = compiler.compile_intent(it, view_of(threads))
    if not got.ok or not got.logicals:
        code = got.code or "empty_selection"
        tail = got.reasons[0] if got.reasons else "本机拓扑上一个核都不剩"
        return Result.failure(
            f"拒绝载入「{name}」：{reason}；按意图在本机重编译失败（{code}）：{tail}").as_dict()
    return Result(ok=True,
                  msg=f"方案「{name}」已按意图在本机重编译（存档 {len(stored)} 个 → "
                      f"{len(got.logicals)} 个）",
                  extra={"logicals": list(got.logicals), "recompiled": True, **knobs}).as_dict()


# ---------------------------------------------------------------- 迁移（v1 → v2）


def migrate_to_intents(threads: list[dict] | None = None) -> dict:
    """把只有编号的旧条目**无损**包装成意图条目。

    做三件事，缺一件就宁可不迁：

    1. **先落 `.bak`**（原样字节），`.bak` 写不成就不碰原文件。
    2. **只迁移"存档指纹 == 当前指纹"的条目。** 旧条目没存拓扑，包装时要用当前拓扑当
       存档快照 —— 如果此刻已经换了机器，那这一步会把「存档机器」的证据抹掉，
       自洽重放立刻退化成自证（拿当前拓扑算一遍、再和当前拓扑算出的结果比，永远一致）。
       指纹不符的条目**保持 v1 原样**：`resolve` 仍按今天的方式拒载它，行为不变。
    3. **包装只做那一种无损的**：`explicit` = 存档编号、`portable=False`、
       `derived_by="v0-wrap"`。不猜开关（理由见本文件 docstring 第 1 条约束）。

    整批一次原子写：要么全部落盘，要么磁盘上还是原来那份 —— 不留"半条 v2 半条 v1"。
    """
    data = _load()
    presets = data["presets"]
    pending = sorted(n for n, e in presets.items() if intent_of(e) is None)
    print(f"[den] 预设 {len(presets)} 条，其中没有意图的 {len(pending)} 条")
    if not pending:
        return Result.skipped("预设文件里没有待迁移的条目（已迁移或本来为空）",
                              migrated=0, kept=len(presets)).as_dict()

    if threads is None:
        from .engine import cpu_threads
        threads = cpu_threads()
    view = view_of(threads)
    now_fp = fingerprint(threads)

    migrated: list[str] = []
    kept: list[str] = []
    for name in pending:
        entry = presets[name]
        stored = sorted({n for n in (entry.get("logicals") or []) if isinstance(n, int)})
        if fingerprint_reason(entry.get("fp") or {}, now_fp) or not stored:
            kept.append(name)          # 换了机器 / 没有编号：不硬包装
            continue
        it = compiler.Intent(name=name, explicit=tuple(stored),
                             priority=entry.get("priority"), io=entry.get("io"),
                             memory=entry.get("memory"), portable=False)
        got = compiler.compile_intent(it, view)
        if not got.ok or list(got.logicals) != stored:
            kept.append(name)          # 连"钉死编号"都编不出存档结果：这条数据本身对不上
            continue
        presets[name] = {
            "logicals": list(got.logicals),
            **{k: entry.get(k) for k in KNOBS},
            "fp": entry.get("fp") or fingerprint(threads),   # **沿用存档指纹**，不是当前指纹
            "version": PRESET_VERSION_INTENT,
            "intent": compiler.intent_to_dict(it),
            "compiled": {"logicals": list(got.logicals), "mask": got.mask},
            "topo": topo_snapshot(view),
            "derived_by": "v0-wrap",
            "saved_at": entry.get("saved_at") or int(time.time()),
        }
        migrated.append(name)

    if not migrated:
        return Result.skipped(
            f"没有条目被迁移（{len(kept)} 条保持旧格式：本机与存档指纹不符，"
            f"或存档编号本身就编不出自己）", migrated=0, kept=kept).as_dict()

    backup = _PRESETS_PATH + ".bak"
    try:
        with open(_PRESETS_PATH, "rb") as src:
            original = src.read()
        with open(backup, "wb") as dst:
            dst.write(original)
    except OSError as exc:
        return Result.failure(f"备份文件写不成，已放弃迁移（原文件一行未动）："
                              f"{type(exc).__name__}: {exc}").as_dict()

    if not _save(data):
        return Result.failure(f"迁移未能落盘（已放弃，磁盘上还是原来那份；备份在 {backup}）"
                              ).as_dict()
    tail = f"；{len(kept)} 条保持旧格式（指纹不符或数据自相矛盾，载入时照旧拒绝）" if kept else ""
    return Result(ok=True, msg=f"已把 {len(migrated)} 条预设包装成意图条目{tail}",
                  extra={"migrated": migrated, "kept": kept, "backup": backup}).as_dict()


# ---------------------------------------------------------------- 规则（进程名 → 方案）

def norm_exe(name: str) -> str:
    """规则键的归一化。Toolhelp 给的进程名**总带扩展名**，
    用户敲「delta」而存成「delta」⇒ 规则永远不命中，是"看起来设好了、
    实际什么都没发生"那一类最难查的失效，所以这里补上 `.exe`。
    """
    n = (name or "").strip().lower()
    if n and not n.endswith(".exe"):
        n += ".exe"
    return n


def list_rules() -> list[dict]:
    out = []
    for exe, entry in _load()["rules"].items():
        if isinstance(entry, dict):
            out.append(dict(entry, exe=exe))
    return out


def set_rule(exe: str, preset: str, enabled: bool = True) -> dict:
    key = norm_exe(exe)
    if not key:
        return Result.failure("进程名不能为空").as_dict()
    if "/" in key or "\\" in key:
        return Result.failure(f"规则只接受进程名（如 game.exe），不接受路径：{exe}").as_dict()
    if not (preset or "").strip():
        return Result.failure("规则必须绑定一个方案；先存方案再建规则").as_dict()
    data = _load()
    if preset not in data["presets"]:
        # 不校验这一条，规则就成了一条"永远什么都不会做"的僵尸配置
        return Result.failure(f"没有名为「{preset}」的方案，规则没有创建").as_dict()
    data["rules"][key] = {"preset": preset, "enabled": bool(enabled), "last_error": ""}
    if not _save(data):
        return Result.failure("规则未能落盘（没落盘就不会在下次启动时生效）").as_dict()
    return Result(ok=True,
                  msg=f"已为 {key} 绑定方案「{preset}」（{'启用' if enabled else '暂不启用'}）").as_dict()


def delete_rule(exe: str) -> dict:
    key = norm_exe(exe)
    data = _load()
    if key not in data["rules"]:
        return Result.failure(f"没有为 {key} 建的规则").as_dict()
    data["rules"].pop(key)
    if not _save(data):
        return Result.failure("规则删除未能落盘，下次启动它还会回来").as_dict()
    return Result(ok=True, msg=f"已删除 {key} 的规则").as_dict()


def set_rule_enabled(exe: str, enabled: bool) -> dict:
    key = norm_exe(exe)
    data = _load()
    entry = data["rules"].get(key)
    if not isinstance(entry, dict):
        return Result.failure(f"没有为 {key} 建的规则").as_dict()
    entry["enabled"] = bool(enabled)
    if enabled:
        entry["last_error"] = ""      # 重新启用 = 允许它再试一次
    if not _save(data):
        return Result.failure("启用状态未能落盘").as_dict()
    return Result(ok=True, msg=f"{key} 的规则已{'启用' if enabled else '停用'}").as_dict()


def mark_rule_error(exe: str, msg: str) -> bool:
    """把失败原因写回规则（供界面显示，也让轮询不再反复重试同一条坏规则）。"""
    data = _load()
    entry = data["rules"].get(norm_exe(exe))
    if not isinstance(entry, dict) or entry.get("last_error") == (msg or ""):
        return False
    entry["last_error"] = msg or ""
    return _save(data)


def rules_referencing(preset: str) -> list[str]:
    """哪些规则正引用这个方案（删方案前要能报出来）。"""
    return sorted(exe for exe, entry in _load()["rules"].items()
                  if isinstance(entry, dict) and entry.get("preset") == preset)
