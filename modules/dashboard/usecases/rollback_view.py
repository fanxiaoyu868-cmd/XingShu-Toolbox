"""「我的改动」精准盘点与单模块回滚用例层（纯逻辑，无 Qt）。

把 ``rollback_report.build_report()`` 的各模块备份库存与 ``audit.list_changes()``
的最近审计时间线整理为 UI 可直接渲染的结构化行，并生成单模块安全还原的确认文案。

边界：不 import PySide6 / core.ui / 任何写引擎。
"""
from __future__ import annotations

from collections.abc import Sequence

#: 支持在「我的改动」中心单模块精准还原的存储键及其说明。
#: power_plan / adapter_opt 刻意不在此表（按 restore_all.py 约定，需在对应页按项恢复）。
RESTORE_CAPABLE_STORES: dict[str, str] = {
    "tweaks": "按备份逐项还原全部注册表优化与 MSI 中断设置",
    "services": "按备份还原各服务分组的原始启动类型",
    "memory": "按备份还原内存档位设置",
    "memory_extra": "按备份还原内核内存池与 SvcHost 拆分设置",
    "power_unlock": "按备份还原隐藏电源项的 Attributes 标志",
    "network_opt": "按备份还原 TCP/AFD/NDIS/DNS 等网络栈优化",
    "vbs": "按备份还原 VBS / 内存完整性设置",
    "tasks": "重新启用被本工具禁用的计划任务",
    "peripheral_spi": "按快照还原外设 / USB 轮询设置",
}

_STATUS_LABEL: dict[str, str] = {
    "present": "有备份",
    "absent": "无备份",
    "corrupt": "备份损坏",
    "unreadable": "读不到",
    "unavailable": "模块不可用",
    "unknown_shape": "格式异常",
}


def build_store_rows(report: dict) -> list[dict]:
    """将 ``rollback_report.build_report()`` 转为结构化展示行。

    排序策略：有可恢复备份的模块排在最前，其次异常存储，最后无备份模块。
    """
    stores = report.get("stores") if isinstance(report, dict) else None
    if not isinstance(stores, list):
        return []

    rows: list[dict] = []
    for s in stores:
        if not isinstance(s, dict):
            continue
        key = str(s.get("key") or "")
        label = str(s.get("label") or key or "未知模块")
        status = str(s.get("status") or "unavailable")
        raw_entries = s.get("entries")
        entries = int(raw_entries) if isinstance(raw_entries, int) else 0
        note = str(s.get("note") or "")

        has_items = status == "present" and entries > 0
        restorable = has_items and key in RESTORE_CAPABLE_STORES
        if has_items:
            badge = f"可恢复 {entries} 条"
            order = 0
        elif status == "present":
            badge = "空备份（0 条）"
            order = 2
        elif status == "absent":
            badge = "未改动"
            order = 3
        else:
            badge = _STATUS_LABEL.get(status, status)
            order = 1

        tail = f" · {note}" if note else ""
        if has_items and not restorable:
            tail += " · 请在对应功能页单独恢复"
        display = f"[{badge}] {label}{tail}"
        rows.append({
            "key": key,
            "label": label,
            "status": status,
            "entries": entries,
            "note": note,
            "restorable": restorable,
            "action_desc": RESTORE_CAPABLE_STORES.get(key, ""),
            "display_text": display,
            "_order": order,
        })

    rows.sort(key=lambda r: (r["_order"], r["label"]))
    for r in rows:
        r.pop("_order", None)
    return rows


def format_audit_rows(entries: Sequence[dict], *, limit: int = 20) -> list[str]:
    """将最近变更审计条目格式化为只读列表行（最新在前）。"""
    if not entries or limit <= 0:
        return ["（暂无变更审计记录）"]

    lines: list[str] = []
    for item in list(entries)[-limit:][::-1]:
        if not isinstance(item, dict):
            continue
        ts = str(item.get("ts") or item.get("time") or "")[:19].replace("T", " ")
        mod = str(item.get("module") or item.get("category") or "系统")
        act = str(item.get("action") or item.get("op") or "变更")
        ok = item.get("ok")
        status = "成功" if ok is True else ("失败" if ok is False else "记录")
        msg = str(item.get("msg") or item.get("detail") or "").strip()
        if len(msg) > 80:
            msg = msg[:79] + "…"
        head = f"{ts}  [{status}] {mod} · {act}" if ts else f"[{status}] {mod} · {act}"
        lines.append(f"{head}：{msg}" if msg else head)
    return lines or ["（暂无变更审计记录）"]


def restore_confirm_text(row: dict) -> tuple[str, str]:
    """生成单模块精准还原的二次确认弹窗标题与正文。"""
    label = str(row.get("label") or row.get("key") or "所选模块")
    entries = int(row.get("entries") or 0)
    desc = str(row.get("action_desc") or "按已有备份恢复该模块设置")
    title = f"确认还原：{label}"
    body = (
        f"即将对「{label}」执行单模块还原（备份记录 {entries} 条）：\n"
        f"• {desc}\n\n"
        "此操作会修改系统配置（不影响其他模块的优化）。\n"
        "是否继续？"
    )
    return title, body
