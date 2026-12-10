r"""系统健康结果的**用户文案**（无 Qt）。

搬自 `modules/settings/usecases/system_views.py`：这一版把"系统健康"从设置页并进
首页诊断卡之后，格式化的是 `health.summarize()` 的输出，所以文案跟着**那个对象**走，
不再跟着某一张卡走（谁渲染它，谁就该从 `modules.health` 取，而不是从 settings 借）。
ISS-140 的教训原文保留在下面：形状异常宁可说"读不到"，也不把内部结构端给用户。
"""
from __future__ import annotations


#: 探测层的机器码 → 给用户看的说法。数据里仍存 ``unavailable``（CLI/测试按它判定），
#: 只有渲染这一层翻译 —— 用户不该在界面上读到 ``unavailable`` 这种内部词。
_HEALTH_VALUE_WORDS = {"unavailable": "读不到"}


def value_text(v: object) -> str:
    """把探测值收成"能给人看的一串字"，**任何容器都不许原样进界面**。

    2026-10-09 真跑产物时先看到 `{'value': ` 漏进文案（引擎侧已修），写这条全称
    判据时又发现渲染层自己也会漏：`value` 若不是标量，f-string 会打出 Python repr。
    所以形状异常时宁可说"读不到（形状异常）"，也不把内部结构端给用户。
    """
    if v is None:
        return "读不到"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, dict):
        # CIM 包装：{"value": ..., "CimType": n}
        if "value" in v:
            return value_text(v["value"])
        return "读不到（形状异常）"
    if isinstance(v, list):
        return value_text(v[0]) if len(v) == 1 else "读不到（形状异常）"
    if isinstance(v, (int, float, str)):
        text = str(v).strip()
        return _HEALTH_VALUE_WORDS.get(text, text or "读不到")
    return "读不到（形状异常）"


def health_rows(res: dict) -> list[str]:
    """系统健康结果 → 列表行。``score`` 存在时补一行“健康分：N/100”。"""
    rows: list[str] = []
    for it in res.get("items", []):
        mark = "✓" if it.get("ok") else "!"
        line = f"[{mark}] {it.get('label', '')}：{value_text(it.get('value'))}"
        hint = it.get("hint") or ""
        if hint:
            line += f"（{hint}）"
        rows.append(line)
    score = res.get("score")
    if score is not None:
        rows.append(f"健康分：{score}/100")
    return rows
