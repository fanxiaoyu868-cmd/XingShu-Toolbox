"""配置档（P5-①）：把"这台机器的优化组合"变成可分享、可核对的清单。

公开 API：

* :func:`export_profile` — 导出本机卡片状态成 JSON（唯一落盘点是**用户点名的那个文件**）
* :func:`read_profile`   — 只读校验一个配置档（只用 stdlib）
* :func:`plan_profile`   — 只读对照："这份档在本机每一项会怎样"
* :func:`apply_profile`  — 显式 `confirm=True` 才动手；否则**结构性拒绝**

## 两个被我实测否掉的假设（写在这里免得下次又这么设计）

1. **「备份台账里有哪些键 = 做过哪些优化」——错。**
   `%LOCALAPPDATA%\\烬工具箱\\tweaks_backup.json` 的顶层键是各处历史手写的字符串，
   与 `TweakDef.id` 不是一套：本机实测 34 个键只有 17 个能对上卡片，对不上的包括
   `audio_duck`（卡片 id 其实是 `audio_ducking`）、`privacy_adv`、`desk_tips`、
   `win32sched`、`game_mode`。拿它当真相会导出半截清单，而且**看不出少了什么**。
2. **「卡片状态里的『已优化』就是本工具的意图态」——也错。**
   实测 90 张卡的状态词表是杂的：`已优化`(45) / `系统默认`(11) / `已自定义`(11) /
   `未安装`(8) / `系统默认 / 未启用`(3) / `已关闭`(3) / `已启用`(2) / `已禁用`(2) /
   `系统默认 / 运行中`(2) / `Queued`(1) / `未禁用`(1)……
   只挑「已优化」会把 `vbs`（已关闭）、`large_cache`（已启用）、`wsearch`（已禁用）
   这类**确实按本工具意图设好的**卡静默丢掉。

⇒ 所以本模块**不做任何"哪项算优化"的推断**：配置档就是"每张卡此刻读到什么状态"的逐条快照，
对照时比**状态字符串是否相同**，应用时调卡片自己的 `apply()`（终态由各卡自己定义）。
代价是档里信息量大（90 条），交给 UI 折叠；好处是不会有"我们替你猜了"的失效。

## 为什么校验不用 jsonschema

venv 里装了 jsonschema 4.26.0，但**一旦 import 就把 attrs / rpds 这些原生扩展拖进冻结产物**，
包体、启发式误报面、构建可复现性三头都变差；这里要的只是"必需键 + 类型 + schema 版本"，
stdlib 十几行足够。

## 为什么 CLI 里没有 `--profile-apply`

命令行目前**只读**（`core/framework/cli.py` 的硬约束之一）。`apply_profile()` 因此把
`confirm=True` 做成**必需参数**而不是"默认问一句"：忘记传就等于没拿到授权，
这比"默认执行"错得便宜。
"""
from __future__ import annotations

import json
import os
import platform
import time

from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

#: 配置档格式版本。**只加不改**：读侧认得的版本必须列在 KNOWN_SCHEMAS 里。
SCHEMA_VERSION = 1
KNOWN_SCHEMAS = (1,)

#: `scan_states` 给不出真实状态时的两个显式标记（它们**不是**状态词表的一部分）。
STATE_UNREADABLE = "读不到"
STATE_NO_FIELD = "该卡无 state 字段"
_UNSURE = (STATE_UNREADABLE, STATE_NO_FIELD)


def all_defs() -> list:
    """全仓 `TweakDef`（本机实测 **90** 个，id 无重复）。

    来源与 `modules/tweaks/restore_all.py` 恢复的那批**同一套模块**——两处各列一份必然漂，
    所以"来源清单"收在这一个函数里：谁新增模块只改这里。
    """
    from ..audio import engine as audio_engine
    from ..desktop import engine as desktop_engine
    from ..peripheral import engine as peripheral_engine
    from ..privacy import engine as privacy_engine
    from ..tasks import engine as tasks_engine
    from ..tweaks import registry_tweaks

    defs: list = []
    for group in (registry_tweaks.REGISTRY_TWEAKS, audio_engine.TWEAKS,
                  peripheral_engine.TWEAKS, desktop_engine.TWEAKS,
                  privacy_engine.TWEAKS, tasks_engine.TWEAKS):
        defs.extend(group)
    return defs


def _probe_gpu_driver_value() -> str:
    from ..health import engine as health

    # 只取驱动这一个探针：`summarize()` 会跑满 6 项（含 PowerShell / WMI），
    # 导出一份配置文件不该等那些。
    return str((health._probe_gpu_driver() or {}).get("value") or "")


def _machine_meta() -> dict:
    from ...core.admin import is_admin

    try:
        vendor = _probe_gpu_driver_value()
    except Exception as exc:  # noqa: BLE001 - 元数据只是给人看的，拿不到不影响导出
        logger.debug("读取 GPU 驱动元数据失败（不影响导出）: %s", exc)
        vendor = ""
    return {
        "os": f"Windows {platform.release()}",
        "build": platform.version(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "gpu_driver": vendor,
        "admin": bool(is_admin()),
    }


def scan_states(defs=None) -> dict:
    """读每张卡的状态，返回 ``{id: state}``。单卡读不动记显式标记，**不抛也不猜**。"""
    states: dict[str, str] = {}
    for d in (defs if defs is not None else all_defs()):
        try:
            r = d.read() or {}
        except Exception as exc:  # noqa: BLE001 - 一张卡炸掉不该让整份档没了
            logger.debug("卡片 %s 读数失败: %s", d.id, exc)
            states[d.id] = STATE_UNREADABLE
            continue
        state = r.get("state")
        if isinstance(state, str) and state.strip():
            states[d.id] = state.strip()
        elif isinstance(r.get("ok"), bool):
            # 少数卡返回 {"ok":...} 而没有 state：这里**不猜**它是"已优化"还是"默认"，
            # 标成显式的"无 state 字段"，让对照时看得见是卡片没给依据。
            states[d.id] = STATE_NO_FIELD
        else:
            states[d.id] = STATE_UNREADABLE
    return states


def _item(d, state: str) -> dict:
    return {
        "id": d.id,
        "name": d.name,
        "category": d.category,
        "risk": d.risk,
        "requires_admin": bool(d.check_admin),
        "state": state,
    }


def export_profile(dest: str, *, ids: list[str] | None = None) -> dict:
    """把本机每张卡的**当前状态**写成配置档 JSON。

    默认导出**全部**卡片（不做"哪些算优化"的推断，理由见模块 docstring）；
    `ids` 显式点名时只导那几条（给 UI 的"勾选打包"用）。
    点名里若有本机不存在的 id，如实列进 `unknown_asked`——**不静默丢**。

    落盘判据不信"函数没抛异常"：写完**读回**并核对条目数，
    对不上就报失败（"未落盘不得报成功"）。
    """
    if not dest:
        return Result.skipped("导出需要一个明确的目标路径").as_dict()
    dest = os.path.abspath(dest)
    defs = all_defs()
    by_id = {d.id: d for d in defs}
    states = scan_states(defs)

    picked = defs if ids is None else [by_id[i] for i in ids if i in by_id]
    unknown_asked = [i for i in (ids or []) if i not in by_id]

    payload = {
        "schema": SCHEMA_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app": _app_version(),
        "machine": _machine_meta(),
        "items": [_item(d, states.get(d.id, STATE_UNREADABLE)) for d in picked],
    }
    try:
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        with open(dest, encoding="utf-8") as fh:
            back = json.load(fh)
    except OSError as exc:
        return Result.failure(f"写配置文件失败：{type(exc).__name__}: {exc}", path=dest).as_dict()
    got = back.get("items") or []
    if len(got) != len(payload["items"]):
        return Result.failure(
            f"配置档写后读回不一致（写入 {len(payload['items'])} 条，读回 {len(got)} 条）",
            path=dest).as_dict()
    unsure = [i["id"] for i in payload["items"] if i["state"] in _UNSURE]
    msg = f"已导出 {len(payload['items'])} 项 → {dest}"
    if unsure:
        msg += f"；其中 {len(unsure)} 项本机读不出状态（按读不出记录，未冒充任何结论）"
    if unknown_asked:
        msg += f"；点名的 {len(unknown_asked)} 个 id 本机没有对应卡片：{unknown_asked[:5]}"
    return Result(ok=True, msg=msg, extra={
        "path": dest, "count": len(payload["items"]),
        "unsure": unsure, "unknown_asked": unknown_asked}).as_dict()


def _app_version() -> str:
    try:
        from ... import __version__

        return str(__version__)
    except Exception as exc:  # noqa: BLE001 - 取不到版本号不该让一份档导不出来
        # 但**必须留痕**：静默返回空串会导出一份"app 版本不明"的档，
        # 而收到档的人看不出这是"取不到"还是"当时就是空的"（R3 抓到过这一处）。
        logger.warning("读取版本号失败，配置档的 app 字段留空: %s: %s",
                       type(exc).__name__, exc)
        return ""


def read_profile(path: str) -> dict:
    """读并校验一个配置档，返回 ``{"ok","msg","profile",...}``；**不碰系统**。"""
    if not path:
        return Result.skipped("需要一个配置文件路径").as_dict()
    if not os.path.isfile(path):
        return Result.failure(f"配置文件不存在：{path}").as_dict()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        return Result.failure(f"配置文件不是合法 JSON：{exc}").as_dict()
    except (OSError, UnicodeDecodeError) as exc:
        return Result.failure(f"读配置文件失败：{type(exc).__name__}: {exc}").as_dict()
    bad = validate(data)
    if bad:
        return Result.failure("配置档校验未通过：" + "；".join(bad)).as_dict()
    return Result(ok=True, msg=f"配置档 {len(data['items'])} 项",
                  extra={"profile": data, "count": len(data["items"])}).as_dict()


def validate(data) -> list[str]:
    """只用 stdlib 的校验，返回问题列表（空 = 通过）。"""
    if not isinstance(data, dict):
        return ["顶层不是对象"]
    problems: list[str] = []
    if data.get("schema") not in KNOWN_SCHEMAS:
        problems.append(f"schema 版本 {data.get('schema')!r} 本工具不认得"
                        f"（认得 {list(KNOWN_SCHEMAS)}）")
    items = data.get("items")
    if not isinstance(items, list):
        problems.append("缺 items 列表")
        return problems
    seen: set[str] = set()
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            problems.append(f"items[{i}] 不是对象")
            continue
        tid = it.get("id")
        if not isinstance(tid, str) or not tid:
            problems.append(f"items[{i}] 缺 id")
            continue
        if tid in seen:
            problems.append(f"id 重复：{tid}")
        seen.add(tid)
        for field in ("name", "risk", "state"):
            v = it.get(field)
            if not isinstance(v, str) or not v:
                problems.append(f"items[{i}]（{tid}）缺 {field}")
    return problems[:12] + ([f"…另有 {len(problems) - 12} 条"] if len(problems) > 12 else [])


def plan_profile(path: str) -> dict:
    """只读对照：这份档在本机每一项会怎样。**什么都不改**。

    五个桶互斥且穷尽：

    * ``same``      —— 本机状态与档里记录**逐字相同** ⇒ 应用是空转
    * ``change``    —— 状态不同 ⇒ 应用会真去改系统（高风险项在 `high_risk_change` 点名）
    * ``unknown``   —— 本机没有这张卡（朋友的机器 / 别的版本）⇒ 跳过
    * ``unsure``    —— 档里或本机有一侧读不出状态 ⇒ **不猜**，交给人看
    * ``need_admin``—— 会改系统且该卡要求管理员，而当前不是管理员 ⇒ 应用会被各卡自己拒
    """
    r = read_profile(path)
    if not r.get("ok"):
        return r
    profile = r["profile"]
    defs = all_defs()
    by_id = {d.id: d for d in defs}
    states = scan_states(defs)
    buckets: dict[str, list[dict]] = {"same": [], "change": [], "unknown": [],
                                      "unsure": [], "need_admin": []}
    from ...core.admin import is_admin

    admin = bool(is_admin())
    for it in profile["items"]:
        tid = it["id"]
        d = by_id.get(tid)
        here = states.get(tid)
        row = {"id": tid, "name": it.get("name"), "risk": it.get("risk"),
               "wanted": it.get("state"), "machine_state": here or "本机无此卡"}
        if d is None:
            buckets["unknown"].append(row)
            continue
        row["requires_admin"] = bool(d.check_admin)
        if here in _UNSURE or it.get("state") in _UNSURE:
            buckets["unsure"].append(row)
        elif here == it["state"]:
            buckets["same"].append(row)
        elif d.check_admin and not admin:
            buckets["need_admin"].append(row)
        else:
            buckets["change"].append(row)
    high = [b for b in buckets["change"] if b.get("risk") == "高风险"]
    msg = (f"会改动 {len(buckets['change'])} 项 / 已相同 {len(buckets['same'])} 项 / "
           f"本机没有 {len(buckets['unknown'])} 项 / 需管理员 {len(buckets['need_admin'])} 项 / "
           f"读不出依据 {len(buckets['unsure'])} 项")
    if high:
        msg += f"；其中高风险 {len(high)} 项"
    return Result(ok=True, msg=msg, extra={
        "buckets": buckets, "high_risk_change": high,
        "meta": profile.get("machine"), "app": profile.get("app"),
    }).as_dict()


def apply_profile(path: str, *, confirm: bool = False, force: bool = False) -> dict:
    """按配置档逐项应用。**`confirm` 不为 True 时结构性拒绝**。

    默认只动 ``change`` 桶（状态确实不同的项）；``force=True`` 时连"已相同"的也重跑
    （用于"卡片实现改过、想把状态刷实"），重跑同样走各卡自己的备份，不绕过铁律。

    单项失败**不回滚已应用项**（与 `gamesession.apply_profile` 的"部分生效"一致，ISS-067）：
    回滚需要另一套"改动后值"快照，硬造只会给出错的还原依据。
    因此 applied / failed / skipped 全部列明，让"改了一半"是**说出来**的。
    """
    if confirm is not True:
        return Result.skipped("应用配置档需要显式 confirm=True（批量写系统，未确认不执行）").as_dict()
    r = plan_profile(path)
    if not r.get("ok"):
        return r
    buckets = r["buckets"]
    defs = {d.id: d for d in all_defs()}
    todo = list(buckets["change"]) + (list(buckets["same"]) if force else [])
    applied: list[str] = []
    failed: list[dict] = []
    for row in todo:
        d = defs.get(row["id"])
        if d is None:      # 计划与执行之间卡片被改动过：不猜，如实报
            failed.append({"id": row["id"], "msg": "计划里有、执行时找不到了"})
            continue
        try:
            res = d.apply() or {}
        except Exception as exc:  # noqa: BLE001 - 一项炸不该中断整份档，但必须点名
            logger.warning("应用配置档项 %s 异常: %s", row["id"], exc)
            failed.append({"id": row["id"], "msg": f"{type(exc).__name__}: {exc}"})
            continue
        if res.get("ok") is True:
            applied.append(row["id"])
        else:
            failed.append({"id": row["id"], "msg": str(res.get("msg", ""))})
    skipped = (buckets["unknown"] + buckets["need_admin"] + buckets["unsure"]
               + ([] if force else buckets["same"]))
    partial = bool(applied) and bool(failed)
    msg = (f"已应用 {len(applied)} 项 / 失败 {len(failed)} 项 / 未动 {len(skipped)} 项"
           + ("；**已生效的项不会被自动撤销**" if partial else ""))
    return Result(ok=not failed, msg=msg, extra={
        "applied": applied, "failed": failed, "partial": partial,
        "skipped": [{"id": x["id"], "name": x.get("name"),
                     "why": x.get("machine_state") or x.get("wanted") or ""}
                    for x in skipped],
    }).as_dict()
