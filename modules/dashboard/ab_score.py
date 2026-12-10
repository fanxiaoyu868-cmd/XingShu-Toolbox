"""优化评分：A/B 前后快照 → better/worse/flat/insufficient + 撤销建议。

契约见 ``docs/compose/spec/f3-closeout-and-ab-score.md``：

* :func:`score_compare` — 只读启发式（**不做**硬件基准假象）：
  - 延迟（``ping_ms``，越低越好）：after < before-2ms → +1；after > before+2ms → −1
  - 可用内存（``avail_mb``，越高越好）：after > before+50MB → +1；after < before-50MB → −1
  - GPU 占用（``gpu_util``）：before 高 after 低**且延迟未恶化** → +1（负载下降）；
    两者接近 → 0。GPU **只贡献 0/+1**，避免「延迟更好却被 GPU 单项打成 worse」的倒挂。
  - 任一指标缺失 → 该维不计入；**全部缺失 → insufficient**
* :func:`suggest_undo` — worse 建议一键恢复 / 场景还原；其余给保持/再测建议。
* :func:`format_verdict_line` / :func:`format_result_text` — UI 文案（结论 + 建议）。

本模块纯计算，不采样、不写系统；快照字段与 ``effect_ab.capture_snapshot`` 同名。
"""
from __future__ import annotations

import math
from numbers import Real

#: 延迟：|Δ| 超过该毫秒数才计贡献（抖动噪声不判向）。
LATENCY_DEADBAND_MS = 2.0
#: 网络抖动：|Δ| 超过该毫秒数才计贡献。
JITTER_DEADBAND_MS = 1.0
#: 可用内存：|Δ| 超过该 MB 数才计贡献。
MEM_DEADBAND_MB = 50.0
#: GPU：before ≥ 该占用% 才算「高」。
GPU_HIGH_PCT = 50.0
#: GPU：after 相对 before 下降至少该百分点才算「负载下降」。
GPU_DROP_PCT = 10.0
#: GPU：|Δ| 小于该百分点视为「接近」（贡献 0）。
GPU_CLOSE_PCT = 5.0

#: verdict 取值（UI/测试按此断言，勿依赖中文文案）。
VERDICT_BETTER = "better"
VERDICT_WORSE = "worse"
VERDICT_FLAT = "flat"
VERDICT_INSUFFICIENT = "insufficient"

_VERDICT_LABEL = {
    VERDICT_BETTER: "更好",
    VERDICT_WORSE: "更差",
    VERDICT_FLAT: "持平",
    VERDICT_INSUFFICIENT: "数据不足",
}


def _num(v: object) -> float | None:
    """快照指标消毒：非法/NaN/Inf/bool → None（与 effect_ab._metric 同口径）。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            v = float(s)
        except ValueError:
            return None
    if not isinstance(v, Real):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _detail(key: str, label: str, before: float | None, after: float | None,
            contrib: float, note: str) -> dict:
    delta = None
    if before is not None and after is not None:
        delta = after - before
    return {
        "key": key,
        "label": label,
        "before": before,
        "after": after,
        "delta": delta,
        "contrib": contrib,
        "note": note,
    }


def _pair(before: dict, after: dict, key: str) -> tuple[float | None, float | None]:
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}
    return _num(b.get(key)), _num(a.get(key))


def score_compare(
    before: dict,
    after: dict,
    weights: dict[str, float] | None = None,
) -> dict:
    """比较前后快照，给出 ``{verdict, score, details[]}``。

    ``weights`` 可选：``{指标 key: 权重}``，贡献乘权重后再累加；缺省全 1。
    只读纯函数——不采样、不写盘、不抛指标异常。
    """
    details: list[dict] = []
    scored = 0  # 参与计分的维数（前后均有值）

    # --- 延迟：越低越好 ---
    b_ms, a_ms = _pair(before, after, "ping_ms")
    if b_ms is None or a_ms is None:
        details.append(_detail("ping_ms", "延迟", b_ms, a_ms, 0, "缺失"))
    else:
        scored += 1
        d = a_ms - b_ms
        if d < -LATENCY_DEADBAND_MS:
            contrib, note = 1.0, "改善"
        elif d > LATENCY_DEADBAND_MS:
            contrib, note = -1.0, "恶化"
        else:
            contrib, note = 0.0, "持平"
        details.append(_detail("ping_ms", "延迟", b_ms, a_ms, contrib, note))

    # --- 可用内存：越高越好 ---
    b_mb, a_mb = _pair(before, after, "avail_mb")
    if b_mb is None or a_mb is None:
        details.append(_detail("avail_mb", "可用内存", b_mb, a_mb, 0, "缺失"))
    else:
        scored += 1
        d = a_mb - b_mb
        if d > MEM_DEADBAND_MB:
            contrib, note = 1.0, "改善"
        elif d < -MEM_DEADBAND_MB:
            contrib, note = -1.0, "恶化"
        else:
            contrib, note = 0.0, "持平"
        details.append(_detail("avail_mb", "可用内存", b_mb, a_mb, contrib, note))

    # --- GPU 占用：负载下降且延迟未恶化 → +1；接近 → 0；其余不判向（防倒挂）---
    lat_detail = details[0]
    lat_not_worse = lat_detail["contrib"] >= 0
    b_u, a_u = _pair(before, after, "gpu_util")
    if b_u is None or a_u is None:
        details.append(_detail("gpu_util", "GPU 占用", b_u, a_u, 0, "缺失"))
    else:
        scored += 1
        drop = b_u - a_u
        if (
            b_u >= GPU_HIGH_PCT
            and drop >= GPU_DROP_PCT
            and lat_not_worse
        ):
            contrib, note = 1.0, "负载下降"
        elif abs(drop) < GPU_CLOSE_PCT:
            contrib, note = 0.0, "持平"
        else:
            contrib, note = 0.0, "不计向"
        details.append(_detail("gpu_util", "GPU 占用", b_u, a_u, contrib, note))

    # --- 网络抖动（可选第四维：前后均有值时才计入，保持三项旧契约不变）---
    b_jit, a_jit = _pair(before, after, "jitter_ms")
    if b_jit is not None and a_jit is not None:
        scored += 1
        dj = a_jit - b_jit
        if dj < -JITTER_DEADBAND_MS:
            j_contrib, j_note = 1.0, "更稳"
        elif dj > JITTER_DEADBAND_MS:
            j_contrib, j_note = -1.0, "抖动升高"
        else:
            j_contrib, j_note = 0.0, "持平"
        details.append(_detail("jitter_ms", "网络抖动", b_jit, a_jit, j_contrib, j_note))

    # 权重（未知 key 忽略；负权重视为 1，避免把「改善」算成「恶化」）
    wmap = weights if isinstance(weights, dict) else {}
    score = 0.0
    for det in details:
        w = wmap.get(det["key"])
        if not isinstance(w, Real) or isinstance(w, bool) or float(w) < 0:
            w = 1.0
        det["contrib"] = det["contrib"] * float(w)
        score += det["contrib"]

    if scored == 0:
        verdict = VERDICT_INSUFFICIENT
        score_out: int | float = 0
    else:
        # 浮点权重下保留一位；全 1 权重时给整数（文案「（+2）」）
        if all(float(wmap.get(d["key"], 1)) == 1.0 for d in details):
            score_out = int(round(score))
        else:
            score_out = round(score, 2)
        if score_out > 0:
            verdict = VERDICT_BETTER
        elif score_out < 0:
            verdict = VERDICT_WORSE
        else:
            verdict = VERDICT_FLAT

    return {"verdict": verdict, "score": score_out, "details": details}


def suggest_undo(verdict: str, scene_key: str | None = None) -> str:
    """按 verdict 给出撤销/保持建议（纯文案，不做任何系统动作）。"""
    v = (verdict or "").strip()
    if v == VERDICT_WORSE:
        if scene_key:
            return f"建议：一键恢复 / 场景还原（{scene_key}）"
        return "建议：一键恢复 / 场景还原"
    if v == VERDICT_BETTER:
        return "建议：保持"
    if v == VERDICT_FLAT:
        return "建议：保持观察或再测一轮"
    return "建议：指标不足，重新采样对比"


def format_verdict_line(result: dict, scene_key: str | None = None) -> str:
    """结论行，如 ``结论：更好（+2）· 建议：保持``。"""
    if not isinstance(result, dict):
        result = {"verdict": VERDICT_INSUFFICIENT, "score": 0}
    verdict = str(result.get("verdict") or VERDICT_INSUFFICIENT)
    label = _VERDICT_LABEL.get(verdict, verdict)
    score = result.get("score", 0)
    advice = suggest_undo(verdict, scene_key=scene_key)
    if verdict == VERDICT_INSUFFICIENT:
        return f"结论：{label} · {advice}"
    try:
        n = int(score) if float(score) == int(float(score)) else float(score)
    except (TypeError, ValueError):
        n = score
    sign = f"{n:+d}" if isinstance(n, int) else f"{n:+g}"
    return f"结论：{label}（{sign}） · {advice}"


def format_result_text(
    summary: str,
    before: dict | None,
    after: dict | None,
    scene_key: str | None = None,
) -> str:
    """A/B 结果标签完整 body：delta 摘要行 + 结论/建议行。"""
    if isinstance(before, dict) and isinstance(after, dict):
        verdict_line = format_verdict_line(
            score_compare(before, after), scene_key=scene_key
        )
        if summary:
            return f"{summary}\n{verdict_line}"
        return verdict_line
    return str(summary or "")
