r"""系统体检与驱动盘点的**用例层**：三份渲染 + 导出驱动包的前置校验（无 Qt）。

三期第三步"壳卡拆分"第三刀。抽的是 `SettingsPanel` 里四段 ``on_done``/前置逻辑：

1. （已搬走）系统健康行文案在 :mod:`chudong_toolbox.modules.health.views` ——
   它格式化的是 ``health.summarize()`` 的输出，跟着那个对象走；
2. ``compat_text`` —— 环境能力自检的多行文本（``✓/⚠/—`` 三态标记）；
3. ``driver_row`` / ``driver_status_text`` —— 驱动盘点行（三段摘要 + 完整 tooltip）
   与状态文案（**读不到要说读不到**，不能用空列表冒充"这台机器没有第三方驱动"）；
4. ``export_precheck`` —— 导出驱动包的三条前置：没选中、目标盘剩余读不到 vs 读得到、
   以及"单个显示包实测 2.58 GiB"的规模声明（这条文案是误触代价的一部分，逐字保留）。

边界：不 import PySide6 / core.ui；不 import 任何引擎（纯渲染，输入是引擎返回的 dict）。
面板只负责建控件、把行文本填进去、把 tooltip 挂上、弹确认框。
"""
from __future__ import annotations

#: 自检三态标记（键是引擎返回的 state）。
COMPAT_MARKS = {"ok": "✓", "warn": "⚠", "na": "—"}

#: 驱动行摘要用的三段字段（顺序即显示顺序）。
ROW_FIELDS = ("published", "class_name", "provider")

_DASH = "—"


def _s(value) -> str:
    return str(value or _DASH)


def compat_text(rows) -> str:
    """环境能力自检 → 多行文本。空结果给"自检未返回结果"（不是空标签）。"""
    if not rows:
        return "自检未返回结果"
    lines = []
    for it in rows:
        tag = COMPAT_MARKS.get(str(it.get("state")), "?")
        line = f"{tag} {it.get('label')}：{it.get('value')}"
        if it.get("hint"):
            line += f" —— {it['hint']}"
        lines.append(line)
    return "\n".join(lines)


def driver_row(item: dict) -> dict:
    """驱动包一行：``{"text": 三段摘要, "tooltip": 完整信息}``。

    行内只放"认得出这是哪个包"的三段，完整信息进 tooltip——一行塞七个字段在
    真实字号下会撑出横向滚动条，反而谁都读不了（抽取前的原注释，动机保留）。
    """
    return {
        "text": "｜".join(_s(item.get(k)) for k in ROW_FIELDS),
        "tooltip": (f"发布名称 {_s(item.get('published'))}\n"
                    f"原始名称 {_s(item.get('original'))}\n"
                    f"类别 {_s(item.get('class_name'))} {_s(item.get('class_guid'))}\n"
                    f"提供方 {_s(item.get('provider'))}\n"
                    f"版本 {_s(item.get('driver_version'))}\n"
                    f"签名 {_s(item.get('signer'))}"),
    }


def driver_status_text(res: dict) -> str:
    """盘点状态文案：失败要显式前缀，msg 缺失也要有兜底。

    **读不到时必须说"读不到"**，不能显示空列表冒充"这台机器没有第三方驱动"
    （与 ISS-059 同一条纪律）。
    """
    prefix = "" if res.get("ok") else "盘点失败："
    return prefix + str(res.get("msg") or "未返回结果")


def export_precheck(item: dict | None, dest: str, free_gb) -> dict:
    """导出驱动包前置。返回 ``{"allow", "title", "body", "danger", "warn_level"}``。

    * 没选中（``item`` 不是 dict）⇒ 拒绝，文案点明不提供"全部导出"的理由；
    * 目标盘剩余读不到 ⇒ 在确认文案里如实写"读不到（不据此放行，引擎会自己再查一次）"，
      **不据此拒绝**（引擎侧还有一次真实检查，重复拒绝会把可用路径堵死）。
    """
    if not isinstance(item, dict):
        return {"allow": False, "title": "导出驱动包", "danger": False, "warn_level": "warn",
                "body": "先在列表里选中一个驱动包。本工具不提供「全部导出」——"
                        "单个显示类驱动包实测 2.58 GiB，全量不是顺手动作。"}
    published = str(item.get("published") or "")
    free_text = ("读不到（不据此放行，引擎会自己再查一次）" if free_gb is None
                 else f"{free_gb} GB")
    body = (f"将把 {published}（{item.get('class_name') or _DASH} / "
            f"{item.get('provider') or _DASH}）导出到：\n{dest}\n\n"
            f"目标盘剩余：{free_text}\n"
            f"实测单个 NVIDIA 显示包 210 个文件 / 2.58 GiB，可能需要几分钟。")
    return {"allow": True, "title": "导出驱动包", "danger": True, "warn_level": "", "body": body}
