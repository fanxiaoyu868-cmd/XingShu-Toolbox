"""回滚库存报告（P5-③）：**只读**回答"这台机器上到底攒了多少恢复依据"。

为什么需要它
------------
界面只会说"一键恢复"，但用户真正想知道的是**能不能回去**。本工具的备份散在
十多个模块各自的 JSON 里（`tweaks_backup.json` / `power_plan_backup.json` /
`adapter_opt_backup.json` …），此前没有任何地方把它们对出来过。
`restore_all.list_restore_items()` 也不是答案——它列的是**类别清单**，
绝大多数项写死 `present=True`，与"磁盘上究竟有没有备份"无关。

三条纪律
--------
* **绝不写**：不建目录、不落文件、不消费任何备份。
* **路径不抄第二份**：每个存储都去**宿主模块**读它自己的路径常量，
  抄一份字面量就意味着两份真相（改一边忘另一边的老毛病，见 ISS-056/057）。
* **读不到就说读不到**：模块 import 失败、属性改名、文件损坏，
  都如实记成 `unavailable` 并带上原因，**绝不当成"0 条备份"**——
  后者会让用户以为"没改过系统"，而事实可能是"报告没读到"。
"""
from __future__ import annotations

import importlib
import json
import os

from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

#: 本包在**完整点路**中的位置（`chudong_toolbox.modules`）。宿主模块一律按这个根去解析：
#: 写死 `"modules.tweaks.engine"` 在冻结产物里是错的（包根是 `chudong_toolbox.modules`），
#: 我第一版就是这么写的，12 个存储全部报 unavailable（ModuleNotFoundError: No module named 'modules'）。
#: 报告在这种情况下**如实报覆盖面塌了**而不是报"0 条备份"——这条行为已被上面的实测验证。
_PKG_ROOT = (__package__ or "chudong_toolbox.modules").rsplit(".", 1)[0]

#: ``报告键`` -> (宿主模块（相对 :data:`_PKG_ROOT`）, 模块里的路径属性, 给人看的名字)
_STORES: tuple[tuple[str, str, str, str], ...] = (
    ("tweaks", "tweaks.engine", "_BACKUP_PATH", "注册表优化项"),
    ("services", "tweaks.services", "_BACKUP_PATH", "服务开关"),
    ("memory", "tweaks.memory", "_BACKUP_FILE", "内存档位"),
    ("memory_extra", "tweaks.memory", "_EXTRA_BACKUP_FILE", "内存附加项"),
    ("power_plan", "power.powercfg", "ACTIVE_BACKUP_PATH", "激活电源方案"),
    ("power_unlock", "power.unlock", "_BACKUP_PATH", "电源方案属性解锁"),
    ("network_opt", "network.optimizer", "_NET_BACKUP_PATH", "网络优化/DNS"),
    ("adapter_opt", "network.adapter_opt", "_SNAPSHOT_PATH", "网卡属性"),
    ("vbs", "system.vbs", "_BACKUP_PATH", "VBS / 内存完整性"),
    ("tasks", "tasks.engine", "_BACKUP_PATH", "计划任务禁用状态"),
    ("peripheral_spi", "peripheral.engine", "_SPI_BACKUP_PATH", "USB 轮询/外设"),
)


#: 只有这一个存储的键属于"备份键 = tweak_id / 声明字面量"体系，因此只有它能做归属判定。
#: 其余存储的键是服务名、适配器名、任务名等另一套命名——拿 tweak 的归属表去问它们，
#: 得到的会是**一批假孤儿**（这正是 ISS-076 里我犯过的错的镜像版本）。
_OWNERSHIP_STORES = frozenset({"tweaks"})


def _ownership_for(keys) -> dict:
    """这批备份键有没有代码负责。三态，**没有"默认全有主"**。"""
    try:
        from ..backup_ownership import unowned_or_unknown
    except Exception as exc:  # noqa: BLE001 - 归属模块缺席也要如实报，不当成"没有孤儿"
        logger.warning("归属表不可用：%s: %s", type(exc).__name__, exc)
        return {"checked": False, "unowned": None, "note": f"归属表读不到：{exc}"}
    unowned, note = unowned_or_unknown(keys)
    return {"checked": unowned is not None, "unowned": unowned, "note": note}


def _describe(key: str, module_path: str, attr: str, label: str) -> dict:
    entry: dict = {"key": key, "label": label, "path": None, "status": "unavailable",
                   "entries": None, "bytes": None, "mtime": None, "note": "",
                   "ownership": None}
    try:
        mod = importlib.import_module(f"{_PKG_ROOT}.{module_path}")
    except Exception as exc:  # noqa: BLE001 - 单个模块炸掉不该让整个报告失败
        # 必须留日志：一个静默的 import 失败会让报告"覆盖面看起来完整"，
        # 而这正是本模块最不该有的失效形状（R3 门禁当场把它抓到过，117 > 116）。
        logger.warning("回滚报告读不到存储 %s：%s: %s", key, type(exc).__name__, exc)
        entry["note"] = f"模块导入失败：{type(exc).__name__}: {exc}"
        return entry
    path = getattr(mod, attr, None)
    if not path:
        # 属性被改名/删掉：这属于**报告自己的覆盖面塌了**，必须点名而不是当"没有备份"
        entry["note"] = f"{_PKG_ROOT}.{module_path}.{attr} 不存在（报告覆盖面与代码脱钩，需更新 _STORES）"
        return entry
    entry["path"] = str(path)
    if not os.path.isfile(path):
        entry["status"] = "absent"      # 真的没用过这个功能：不是错误
        entry["entries"] = 0
        entry["note"] = "尚无备份文件（该功能从未用过，或备份已被清理）"
        return entry
    try:
        st = os.stat(path)
        entry["bytes"] = st.st_size
        entry["mtime"] = int(st.st_mtime)
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        entry["status"] = "corrupt"
        entry["note"] = f"JSON 解析失败：{exc}"
        return entry
    except OSError as exc:
        entry["status"] = "unreadable"
        entry["note"] = f"读取失败：{type(exc).__name__}: {exc}"
        return entry
    entry["status"] = "present"
    if isinstance(data, dict):
        entry["entries"] = len(data)
        # tweaks 那份是 {tweak_id: {别名: 快照}}，多报一层"有几条真能回滚"
        if key == "tweaks":
            entry["note"] = _tweaks_note(data)
        if key in _OWNERSHIP_STORES and data:
            entry["ownership"] = _ownership_for(list(data))
    elif isinstance(data, list):
        entry["entries"] = len(data)
    else:
        entry["entries"] = None
        entry["status"] = "unknown_shape"
        entry["note"] = f"顶层不是 dict/list（实际 {type(data).__name__}），未计数"
    return entry


def _tweaks_note(data: dict) -> str:
    """`value=None` 的条目意思是"改动前该值不存在" ⇒ 回滚 = 删除，而不是写回某个值。

    这个区分必须报出来：用户看到 20 条备份会以为能"恢复成原来的值"，
    而其中一部分的真相是"原来根本没有这个值"。
    """
    restore_by_delete = 0
    total_alias = 0
    for blob in data.values():
        if not isinstance(blob, dict):
            continue
        for snap in blob.values():
            total_alias += 1
            if isinstance(snap, dict) and snap.get("value") is None:
                restore_by_delete += 1
            elif snap is None:
                restore_by_delete += 1
    if not total_alias:
        return ""
    return f"{total_alias} 个值位，其中 {restore_by_delete} 个的原始状态是「不存在」（回滚=删除）"


def build_report() -> dict:
    """只读汇总所有备份存储。返回 ``{"ok","msg","stores","summary"}``。

    ``ok`` 的含义要精确：它回答的是"**这份报告可信吗**"，不是"你的系统能回滚吗"。
    只要有存储读不到（unavailable / corrupt / unknown_shape），``ok=False``——
    一份自己覆盖面塌了的报告不能冒充全面。
    """
    stores = [_describe(*row) for row in _STORES]
    counted = [s for s in stores if s["status"] in ("present", "absent")]
    broken = [s for s in stores if s["status"] not in ("present", "absent")]
    total_entries = sum(int(s["entries"] or 0) for s in counted)
    # "文件存在"与"里面有可回滚的东西"是两件事：本机实测 `memory_backup.json`
    # 是 2 字节的 {} —— 状态 present 但 0 条。把它算进"有备份的功能"就是虚报覆盖面。
    with_backup = [s["label"] for s in counted
                   if s["status"] == "present" and (s["entries"] or 0) > 0]
    for s in counted:
        if s["status"] == "present" and not (s["entries"] or 0):
            s["note"] = "文件存在但是空的（0 条）——不算有备份"

    msg = (f"读到 {len(counted)}/{len(stores)} 个备份存储，累计 {total_entries} 条；"
           f"有备份的功能：{('、'.join(with_backup)) or '无'}")
    if broken:
        msg += f"；{len(broken)} 个存储读不到：{'、'.join(s['key'] for s in broken)}"

    # 归属判定：三态。"有孤儿键"是**关于用户系统的事实**（报告依然可信，ok 不动，
    # 但必须写在 msg 里）；"判不了"才是**报告自己的覆盖面缺口**（ok=False）。
    owned_stores = [s for s in stores if s.get("ownership")]
    unowned: list[str] = []
    ownership_unknown = ""
    for s in owned_stores:
        ow = s["ownership"]
        if not ow.get("checked"):
            ownership_unknown = str(ow.get("note") or "归属表不可用")
        elif ow.get("unowned"):
            unowned.extend(f"{s['key']}:{k}" for k in ow["unowned"])
    if owned_stores and not ownership_unknown:
        if unowned:
            msg += (f"；⚠ 无主备份键 {len(unowned)} 个（系统改过、但没有任何代码负责把它恢复）："
                    + "、".join(unowned[:8]) + ("…" if len(unowned) > 8 else ""))
        else:
            msg += f"；{sum(int(s['entries'] or 0) for s in owned_stores)} 个备份键全部有代码认领"
    elif ownership_unknown:
        msg += f"；归属判定不可用：{ownership_unknown}"

    return Result(ok=not broken and not ownership_unknown, msg=msg, extra={
        "stores": stores,
        "summary": {
            "stores_total": len(stores),
            "stores_readable": len(counted),
            "stores_broken": len(broken),
            "stores_with_backup": len(with_backup),
            "entries_total": total_entries,
            "ownership_checked": bool(owned_stores) and not ownership_unknown,
            "ownership_note": ownership_unknown or (owned_stores[0]["ownership"]["note"]
                                                     if owned_stores else ""),
            "unowned_keys": unowned or None,
        },
    }).as_dict()


def format_summary(report: dict) -> str:
    """把 :func:`build_report` 的结果格式化为首页可读的多行摘要（纯函数，无 Qt 依赖）。"""
    if not isinstance(report, dict):
        return "备份盘点返回格式异常"
    stores = report.get("stores") or []
    summary = report.get("summary") or {}
    readable = summary.get("stores_readable", 0)
    total = summary.get("stores_total", len(stores))
    entries_total = summary.get("entries_total", 0)
    with_backup = summary.get("stores_with_backup", 0)
    lines = [
        f"已应用优化盘点：共扫描 {readable}/{total} 个备份存储，"
        f"{with_backup} 个模块有可恢复备份（合计 {entries_total} 条）"
    ]
    active = [
        s for s in stores
        if s.get("status") == "present" and int(s.get("entries") or 0) > 0
    ]
    if active:
        for s in active:
            note = f"（{s['note']}）" if s.get("note") else ""
            lines.append(f"  · {s.get('label') or s.get('key')}：{s.get('entries')} 条{note}")
        lines.append("提示：如需全部撤销，请前往「设置 → 备份与调度 → 一键恢复」。")
    else:
        lines.append("  · 当前无待恢复的模块备份（系统处于未修改或已恢复状态）。")
    broken = [s for s in stores if s.get("status") not in ("present", "absent")]
    if broken:
        names = "、".join(str(s.get("label") or s.get("key") or "?") for s in broken)
        lines.append(f"  ⚠ 以下备份存储读取异常：{names}")
    return "\n".join(lines)
