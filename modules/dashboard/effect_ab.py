"""效果可验证：优化前后 A/B 对比采样与文案（只读指标 + 本地 JSON）。

契约见 ``docs/compose/spec/effect-verify.md``：

- ``capture_snapshot()``：采一次「网络延迟 / 可用物理内存 MB / GPU 占用」
  （T112 起采集统一走 ``modules.health.engine.read_probes`` 只读快照层）
- ``save_last_compare`` / ``load_last_compare``：最近一次对比持久化到
  ``%LOCALAPPDATA%\\烬工具箱\\effect_ab.json``（原子 jsonstore）
- ``format_summary``：中文 delta 文案
- ``build_baseline_payload`` / ``build_compare_payload``：落盘 payload 构造
  （复测保留基线时刻 ``t0``）；``apply_fill_result`` / ``snap_inline``：
  GUI 回填纯函数（payload 无 ``before`` 不得清已有基线——C1）

本模块**不改系统**（不碰 DRS / 电源 / 网络写路径）；采样含 ICMP，调用方
须走 ``run_task`` 后台执行，禁止 GUI 线程直调（与 ISS-030 同类约束）。
"""
from __future__ import annotations

from ...core import paths
import math
import os
import time
from numbers import Real

from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger

logger = get_logger()

#: 与项目其他模块一致的数据目录约定。
_DATA_DIR = paths.app_data_dir()
_STORE_FILE = "effect_ab.json"


def _store_path() -> str:
    return os.path.join(_DATA_DIR, _STORE_FILE)


def _read_jitter_and_loss() -> tuple[float | None, float | None]:
    """只读采集多包网络抖动（ms）与丢包率（%）。失败返回 (None, None)。"""
    try:
        from .net_latency import ping_stats

        st = ping_stats(count=3, timeout_ms=600)
        return st.get("jitter_ms"), st.get("loss_pct")
    except Exception as exc:  # noqa: BLE001
        logger.debug("effect_ab jitter probe failed: %s", exc)
        return None, None


def _read_timer_ms() -> float | None:
    """只读读取当前系统计时器分辨率（ms），绝不写系统。"""
    try:
        from ..tweaks.rt.timer_engine import read_current

        cur = read_current()
        val = cur.get("current_ms") if isinstance(cur, dict) else None
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("effect_ab timer probe failed: %s", exc)
        return None


def capture_snapshot() -> dict:
    """采一次固定三项指标 + 可选抖动/丢包/Timer 精度；单项失败该字段为 ``None``。

    返回 ``{"ok", "ping_ms", "avail_mb", "gpu_util", "jitter_ms", "loss_pct", "timer_ms", "msg"}``。
    ``ok=True`` 表示至少采到一项有效指标。
    """
    from ..health.engine import read_probes

    snap = read_probes()
    ping_ms = snap.get("ping_ms")
    avail_mb = snap.get("avail_mb")
    gpu_util = snap.get("gpu_util")
    jitter_ms = snap.get("jitter_ms")
    loss_pct = snap.get("loss_pct")
    if jitter_ms is None and ping_ms is not None:
        jitter_ms, loss_pct = _read_jitter_and_loss()
    timer_ms = snap.get("timer_ms")
    if timer_ms is None:
        timer_ms = _read_timer_ms()
    msgs = list(snap.get("errors") or [])
    ok = (ping_ms is not None) or (avail_mb is not None) or (gpu_util is not None)
    return {
        "ok": ok,
        "ping_ms": ping_ms,
        "avail_mb": avail_mb,
        "gpu_util": gpu_util,
        "jitter_ms": jitter_ms,
        "loss_pct": loss_pct,
        "timer_ms": timer_ms,
        "msg": " · ".join(msgs) if msgs else "采样完成",
    }


def save_last_compare(payload: dict) -> bool:
    """把最近一次「基线 / 对比」payload 原子写入 ``effect_ab.json``。"""
    try:
        return bool(save_json_safe(_store_path(), payload, logger=logger))
    except Exception as exc:  # noqa: BLE001
        logger.warning("effect_ab save failed: %s", exc)
        return False


def load_last_compare() -> dict | None:
    """读最近一次对比；无文件 / 损坏 / 非 dict 时返回 ``None``。"""
    data = load_json(_store_path(), default=None)
    if not isinstance(data, dict) or not data:
        return None
    return data


def _metric(v: object, *, kind: str = "num") -> float | int | None:
    """把 store/手改 JSON 里的指标值收成安全数值；非法/非有限 → ``None``。

    损坏的 ``effect_ab.json`` 可能带字符串 / NaN / Infinity（Python ``json.load``
    接受 NaN/Infinity 扩展）。GUI 路径若直接 ``int(nan)`` / ``float("abc")``
    会抛异常打穿槽函数（无 try），故显示与填充一律先经本函数消毒。
    """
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
    if not math.isfinite(f):
        return None
    if kind == "int":
        return int(f)
    return f


def _num_or_dash(v: float | int | None) -> str:
    if v is None:
        return "—"
    if isinstance(v, float) and not v.is_integer():
        return f"{v:g}"
    return str(int(v))


def format_summary(before: dict, after: dict) -> str:
    """把前后快照渲染成一行中文 delta 文案（缺失项显示「—」）。

    示例：``延迟 28→22ms（-6）· 可用内存 +180MB · GPU 占用 62%→48%（-14）``
    指标先经 :func:`_metric` 消毒：损坏 JSON 的字符串 / NaN / Inf 不得崩 GUI。
    """
    if not isinstance(before, dict):
        before = {}
    if not isinstance(after, dict):
        after = {}
    parts: list[str] = []

    b_ms = _metric(before.get("ping_ms"), kind="int")
    a_ms = _metric(after.get("ping_ms"), kind="int")
    if b_ms is None or a_ms is None:
        parts.append(f"延迟 {_num_or_dash(b_ms)}→{_num_or_dash(a_ms)}ms")
    else:
        d = int(a_ms) - int(b_ms)
        parts.append(
            f"延迟 {b_ms}→{a_ms}ms（{'持平' if d == 0 else f'{d:+d}'}）"
        )

    b_mb = _metric(before.get("avail_mb"), kind="int")
    a_mb = _metric(after.get("avail_mb"), kind="int")
    if b_mb is None or a_mb is None:
        parts.append(f"可用内存 {_num_or_dash(b_mb)}→{_num_or_dash(a_mb)}MB")
    else:
        d = int(a_mb) - int(b_mb)
        parts.append(
            "可用内存 持平" if d == 0 else f"可用内存 {d:+d}MB"
        )

    b_u = _metric(before.get("gpu_util"))
    a_u = _metric(after.get("gpu_util"))
    if b_u is None or a_u is None:
        parts.append(f"GPU 占用 {_num_or_dash(b_u)}→{_num_or_dash(a_u)}%")
    else:
        d = float(a_u) - float(b_u)
        # 浮点用 abs(d)<0.5 判「持平」（显示层只保留整数百分比，d=0.4 显示为 0）
        parts.append(
            f"GPU 占用 {float(b_u):.0f}%→{float(a_u):.0f}%"
            + ("（持平）" if abs(d) < 0.5 else f"（{d:+.0f}）")
        )

    b_jit = _metric(before.get("jitter_ms"))
    a_jit = _metric(after.get("jitter_ms"))
    if b_jit is not None and a_jit is not None:
        dj = float(a_jit) - float(b_jit)
        parts.append(
            f"抖动 {float(b_jit):.1f}→{float(a_jit):.1f}ms"
            + ("（持平）" if abs(dj) < 0.2 else f"（{dj:+.1f}）")
        )

    b_tm = _metric(before.get("timer_ms"))
    a_tm = _metric(after.get("timer_ms"))
    if b_tm is not None and a_tm is not None:
        parts.append(f"Timer {float(b_tm):.2f}→{float(a_tm):.2f}ms")

    return " · ".join(parts)


def build_baseline_payload(snap: dict) -> dict:
    """由快照构造「记基线」落盘 payload（清空上次 after/summary）。"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "t0": now,
        "t1": None,
        "before": dict(snap),
        "after": None,
        "summary": "",
    }


def build_compare_payload(before: dict, after: dict, t0: str | None = None) -> dict:
    """由前后快照构造「复测对比」落盘 payload。

    ``t0`` 为**基线时刻**（记基线/从 store 载入时记下的时刻）；复测应传入，
    避免把基线时刻覆盖成复测时刻。缺省时回退为当前时刻（兼容旧行为）。
    """
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "t0": t0 or now,
        "t1": now,
        "before": dict(before),
        "after": dict(after),
        "summary": format_summary(before, after),
    }


def snap_inline(snap: dict) -> str:
    """单快照三项指标的内联文案（结果标签用，不含「效果对比：」前缀）。"""
    if not isinstance(snap, dict):
        return "延迟 — · 可用内存 — · GPU —"
    parts = []
    ms = _metric(snap.get("ping_ms"), kind="int")
    parts.append(f"延迟 {'—' if ms is None else f'{int(ms)}ms'}")
    mb = _metric(snap.get("avail_mb"), kind="int")
    parts.append(f"可用内存 {'—' if mb is None else f'{int(mb)}MB'}")
    u = _metric(snap.get("gpu_util"))
    parts.append(f"GPU {'—' if u is None else f'{float(u):.0f}%'}")
    return " · ".join(parts)


def apply_fill_result(
    baseline_snap: dict | None,
    payload: dict | None,
    baseline_t0: str | None = None,
) -> tuple[dict | None, str, str | None]:
    """由 store payload 推导 ``(新基线快照, 结果文案 body, 基线 t0)``。

    ``payload`` 须是 ``load_last_compare`` 的形状 ``{t0,t1,before,after,summary}``。

    C1 审查项：``payload`` 为 ``None`` / 非 dict / 缺 ``before``（例如误把裸
    snapshot 传进来）时**不得清空**已有 ``baseline_snap``——只保留现状重绘文案。
    """
    data = payload if isinstance(payload, dict) else {}
    before = data.get("before")
    after = data.get("after")
    summary = data.get("summary") or ""

    if isinstance(before, dict):
        # 消毒三项指标：损坏 JSON 的 NaN/字符串不得进入内存基线后再崩复测
        new_snap = {
            **before,
            "ping_ms": _metric(before.get("ping_ms"), kind="int"),
            "avail_mb": _metric(before.get("avail_mb"), kind="int"),
            "gpu_util": _metric(before.get("gpu_util")),
        }
        t0 = data.get("t0")
        new_t0 = t0 if isinstance(t0, str) and t0 else baseline_t0
    else:
        # 无 before：保留已有基线（C1——裸 snapshot / 空 payload 不得抹掉）
        new_snap = baseline_snap
        new_t0 = baseline_t0

    if summary and after:
        text = summary
    elif isinstance(new_snap, dict):
        text = "基线已记录 — " + snap_inline(new_snap)
    else:
        text = "未记录基线"
    return new_snap, text, new_t0
