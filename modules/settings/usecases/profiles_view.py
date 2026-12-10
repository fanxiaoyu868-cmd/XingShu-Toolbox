r"""配置档（profiles）族的**用例层**：结果渲染 + 应用前置校验（无 Qt）。

三期第三步"壳卡拆分"第二刀。抽的是 `SettingsPanel` 里三件事：

1. **渲染**：导出/对照/应用三份结果的列表行（此前混在 ``on_done`` 闭包里，
   想验证"失败要写进列表且弹窗"只能起窗口点按钮）；
2. **前置校验**：没对照过就不许应用——这条产品规则此前长在 ``_apply_profile``
   开头，现在是一条可单测的函数（``apply_precheck``）；
3. **确认文案**：应用前那段"将改动 N 项、其中高风险 M 项、不动的项各多少"，
   是用户唯一能看到的改动规模声明，逐字可测。

边界：不 import PySide6 / core.ui；不 import profiles 引擎（纯渲染，不需要）；
返回形状与原先逐字一致（行文本、键序、省略号规则）。
"""
from __future__ import annotations

#: 对照结果的桶顺序与标签（键序即显示顺序，别调）。
_PLAN_BUCKETS: tuple[tuple[str, str], ...] = (
    ("change", "会改动"),
    ("same", "已相同"),
    ("unknown", "本机没有这张卡"),
    ("need_admin", "需管理员"),
    ("unsure", "读不出依据"),
)

#: 每行最多列几个名字（超出加省略号；与抽取前一致）。
_NAME_LIMIT = 12

#: 应用结果的桶顺序与标签。
_APPLY_BUCKETS: tuple[tuple[str, str], ...] = (
    ("applied", "已应用"),
    ("failed", "失败"),
    ("skipped", "未动"),
)


def _names(rows: list) -> str:
    return "、".join(f"{r.get('name') or r.get('id')}" for r in rows[:_NAME_LIMIT]) + \
        ("…" if len(rows) > _NAME_LIMIT else "")


def export_rows(res: dict) -> list[str]:
    """导出结果 → 列表行（msg 恒有，unsure/unknown_asked 仅在存在时追加）。"""
    rows = [str(res.get("msg") or "导出未返回结果")]
    if res.get("unsure"):
        rows.append(f"其中 {len(res['unsure'])} 项本机读不出状态（照实记录）")
    if res.get("unknown_asked"):
        rows.append(f"点名的 {len(res['unknown_asked'])} 个 id 本机没有对应卡片")
    return rows


def plan_rows(res: dict) -> list[str]:
    """对照结果 → 列表行。失败时给单行「对照失败：…」（面板据此重置状态）。"""
    if not res.get("ok"):
        return ["对照失败：" + str(res.get("msg") or "未返回结果")]
    rows = [str(res.get("msg") or "")]
    buckets = res.get("buckets") or {}
    for key, label in _PLAN_BUCKETS:
        items = buckets.get(key) or []
        if not items:
            continue
        rows.append(f"{label} {len(items)} 项：" + _names(items))
    high = res.get("high_risk_change") or []
    if high:
        rows.append("⚠ 高风险且会改动：" +
                    "、".join(str(r.get("name") or r.get("id")) for r in high))
    meta = res.get("meta") or {}
    if meta:
        rows.append(f"来源机器：{meta.get('hostname', '—')} / 版本 {meta.get('app_version', '—')}")
    return rows


def apply_precheck(path: str, plan: dict | None) -> dict:
    """应用前置校验。返回 ``{"allow", "title", "body", "danger", "warn_level"}``。

    三条规则（与抽取前逐字一致，**含提示级别**——抽取前面板两条拒绝里
    第一条是 ``level="warn"``、第二条是默认级别，这个差别原样保留）：
    * 没对照过（无路径或无对照结果）⇒ 拒绝，文案点明"没看过差异就批量写系统"；
    * 对照结果里没有「会改动」的桶 ⇒ 拒绝，提示无需应用；
    * 其余 ⇒ 放行（``body`` 是确认框正文，含改动规模与"不回滚已应用项"的声明）。
    """
    if not path or not plan:
        return {"allow": False, "title": "应用配置档", "danger": False, "warn_level": "warn",
                "body": "请先「对照配置档」——没看过差异就批量写系统，"
                        "等于让用户替不可见的改动负责。"}
    buckets = plan.get("buckets") or {}
    change = buckets.get("change") or []
    if not change:
        return {"allow": False, "title": "应用配置档", "danger": False, "warn_level": "",
                "body": "对照结果里没有任何「会改动」的项，无需应用。"}
    high = plan.get("high_risk_change") or []
    body = (f"将按配置档改动 {len(change)} 项系统设置（其中高风险 {len(high)} 项）。\n"
            f"不动的项：已相同 {len(buckets.get('same') or [])} / "
            f"本机没有 {len(buckets.get('unknown') or [])} / "
            f"需管理员 {len(buckets.get('need_admin') or [])} / "
            f"读不出依据 {len(buckets.get('unsure') or [])}。\n\n"
            f"单项失败**不会回滚已应用项**（会逐项列明）。")
    return {"allow": True, "title": "应用配置档", "danger": True, "body": body}


def apply_rows(res: dict) -> list[str]:
    """应用结果 → 列表行（msg 恒有；三个桶只在非空时出现）。"""
    rows = [str(res.get("msg") or "应用未返回结果")]
    for key, label in _APPLY_BUCKETS:
        items = res.get(key) or []
        if items:
            rows.append(f"{label} {len(items)} 项")
    return rows
