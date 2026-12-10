"""全站真伪核验汇总引擎（只读：多键注册表 + 运行时 API / 服务实时对照）。

脱离 Qt，可供首页「全站验真报告」弹窗、诊断与命令行复用。
"""
from __future__ import annotations

from ...core.result import Result


def _iter_all_tweak_groups():
    from ..audio import engine as audio_engine
    from ..desktop import engine as desktop_engine
    from ..peripheral import engine as peripheral_engine
    from ..privacy import engine as privacy_engine
    from ..tweaks import registry_tweaks

    return (
        ("系统核心微调", registry_tweaks.REGISTRY_TWEAKS),
        ("音频调优", audio_engine.TWEAKS),
        ("外设调优", peripheral_engine.TWEAKS),
        ("桌面体验", desktop_engine.TWEAKS),
        ("隐私与遥测", privacy_engine.TWEAKS),
    )


def _collect_runtime_probes() -> list[dict]:
    """收集关键运行时内核/网络/电源状态作为独立交叉证据。"""
    probes: list[dict] = []

    try:
        from ..tweaks.rt.timer_engine import read_current

        tm = read_current() or {}
        cur = tm.get("current_ms")
        txt = f"{cur:.3f} ms" if isinstance(cur, (int, float)) and not isinstance(cur, bool) else "未测得"
        probes.append({
            "label": "系统内核定时器精度",
            "value": txt,
            "tone": "ok" if isinstance(cur, (int, float)) and cur <= 1.0 else "neutral",
        })
    except Exception as exc:
        probes.append({"label": "系统内核定时器精度", "value": f"读取异常: {exc}", "tone": "danger"})

    try:
        from ..network.optimizer import tcp_global_status

        tcp_enabled = bool(tcp_global_status())
        probes.append({
            "label": "Netsh TCP 全局优化态",
            "value": "已启用" if tcp_enabled else "系统默认",
            "tone": "ok" if tcp_enabled else "neutral",
        })
    except Exception as exc:
        probes.append({"label": "Netsh TCP 全局优化态", "value": f"读取异常: {exc}", "tone": "danger"})

    try:
        from ..network.hosts_opt import get_status as hosts_status

        hst = hosts_status() or {}
        parts = []
        if hst.get("optimized"):
            parts.append("游戏加速已写入")
        if hst.get("telemetry_blocked"):
            parts.append("遥测屏蔽已写入")
        probes.append({
            "label": "系统 Hosts 规则状态",
            "value": " · ".join(parts) if parts else "未应用托管条目",
            "tone": "ok" if parts else "neutral",
        })
    except Exception as exc:
        probes.append({"label": "系统 Hosts 规则状态", "value": f"读取异常: {exc}", "tone": "danger"})

    try:
        from ..power.powercfg import list_schemes

        schemes = list_schemes() or []
        active = next((s for s in schemes if s.get("active")), None)
        if active:
            name = str(active.get("name") or "未知")
            guid = str(active.get("guid") or "")
            val = f"{name} ({guid[:8]})" if guid else name
            tone = "accent"
        else:
            val, tone = "未检测到激活方案", "neutral"
        probes.append({
            "label": "当前激活电源方案",
            "value": val,
            "tone": tone,
        })
    except Exception as exc:
        probes.append({"label": "当前激活电源方案", "value": f"读取异常: {exc}", "tone": "danger"})

    return probes


def run_full_verify() -> dict:
    """执行全站只读真伪核验，返回统一 ``Result.as_dict()`` 汇总与逐项证据。"""
    from ...core.verify_probe import summarize_verify

    counts = {
        "verified_live": 0,
        "reboot_pending": 0,
        "partial": 0,
        "default": 0,
        "error": 0,
    }
    rows: list[dict] = []

    for domain, tweaks in _iter_all_tweak_groups():
        for tw in tweaks:
            try:
                res = tw.read() or {}
            except Exception as exc:
                res = {
                    "state": f"读取异常：{exc}",
                    "verify": {
                        "status": "error",
                        "tone": "danger",
                        "badge": "读取异常",
                        "matched": 0,
                        "total": 1,
                        "requires_reboot": False,
                        "runtime_note": str(exc),
                        "items": [],
                    },
                }
            vf = res.get("verify") if isinstance(res, dict) else None
            if not isinstance(vf, dict):
                st = str(res.get("state") or "未核验") if isinstance(res, dict) else "未核验"
                vf = {
                    "status": "default",
                    "tone": "neutral",
                    "badge": st,
                    "matched": 0,
                    "total": 0,
                    "requires_reboot": False,
                    "runtime_note": "",
                    "items": [],
                }
            st_key = str(vf.get("status") or "default")
            if st_key in counts:
                counts[st_key] += 1
            else:
                counts["default"] += 1
            rows.append({
                "id": tw.id,
                "domain": domain,
                "name": tw.name,
                "status": st_key,
                "tone": vf.get("tone") or "neutral",
                "badge": vf.get("badge") or res.get("state") or "未核验",
                "matched": int(vf.get("matched") or 0),
                "total": int(vf.get("total") or 0),
                "requires_reboot": bool(vf.get("requires_reboot")),
                "runtime_note": str(vf.get("runtime_note") or ""),
                "items": list(vf.get("items") or ()),
                "detail_text": summarize_verify(vf),
            })

    runtime = _collect_runtime_probes()
    total = len(rows)
    msg = (
        f"全站核验完成（{total} 项）："
        f"实时核验生效 {counts['verified_live']} 项 · "
        f"已写入待重启 {counts['reboot_pending']} 项 · "
        f"部分生效 {counts['partial']} 项 · "
        f"未应用 {counts['default']} 项 · "
        f"读取异常 {counts['error']} 项"
    )
    return Result(
        ok=True,
        msg=msg,
        extra={
            "summary": {**counts, "total": total},
            "rows": rows,
            "runtime": runtime,
        },
    ).as_dict()


def format_verify_report(report: dict) -> str:
    """格式化全站验真报告为纯文本（供剪贴板/导出核对）。"""
    if not isinstance(report, dict):
        return "核验报告数据无效"
    lines = [str(report.get("msg") or ""), ""]
    runtime = report.get("runtime") or ()
    if runtime:
        lines.append("== 运行时核心状态实测 ==")
        for rp in runtime:
            lines.append(f"  · {rp.get('label')}：{rp.get('value')}")
        lines.append("")
    lines.append("== 非默认项与待核验明细 ==")
    interesting = [r for r in (report.get("rows") or ()) if r.get("status") != "default"]
    if not interesting:
        lines.append("  （所有优化项均处于系统默认未修改状态）")
    else:
        for r in interesting:
            lines.append(f"[{r.get('domain')}] {r.get('name')} — {r.get('badge')}")
            for ln in str(r.get("detail_text") or "").splitlines():
                lines.append(f"    {ln}")
    return "\n".join(lines)
