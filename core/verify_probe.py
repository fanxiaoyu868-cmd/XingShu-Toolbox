"""双层真伪核验引擎（多键注册表全量比对 + 运行时 API/服务实测）。

放在 base 层（`core/`）：只依赖 `.registry` 与 `.log`，不向上导入 `core.framework`
或 `modules`，保证分层门禁零违规。

返回契约向下兼容既有 ``{"state": str}`` 口径，并附带结构化 ``"verify"`` 详情：
- ``status``: ``"verified_live"`` / ``"reboot_pending"`` / ``"partial"`` / ``"default"`` / ``"error"``
- ``tone``: ``"ok"`` / ``"warn"`` / ``"danger"`` / ``"neutral"``
- ``badge``: 面向界面胶囊展示的中文状态词
- ``matched`` / ``total``: 命中期望值的注册表/项目总数
- ``requires_reboot``: 是否需重启或注销后才被内核/系统完全采纳
- ``runtime_note``: 运行时 API / 服务 / 命令实测说明（无则空串）
- ``items``: 逐项明细 ``[{"path", "expected", "actual", "matched"}]``，供 UI 抽屉展开核对真伪。
"""
from __future__ import annotations

from typing import Callable, Iterable

from .log import get_logger
from .registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, probe_value

logger = get_logger()

_MISSING_MARKER = "<未设置>"
_ERROR_MARKER = "<读取受限>"


def hive_label(hive: int) -> str:
    """将 winreg 根键常量转为可读缩写。"""
    if hive == HKEY_CURRENT_USER:
        return "HKCU"
    if hive == HKEY_LOCAL_MACHINE:
        return "HKLM"
    return "REG"


def format_reg_path(hive: int, subkey: str, name: str) -> str:
    """格式化注册表路径供界面查验抽屉显示。"""
    val_name = name if name else "(默认)"
    return f"{hive_label(hive)}\\{subkey}\\{val_name}"


def _format_val(val: object) -> str:
    if val is None:
        return _MISSING_MARKER
    if isinstance(val, int) and val >= 0xFFFF:
        return f"{val} (0x{val:X})"
    if val == "":
        return '"" (空)'
    return str(val)


def _values_equal(actual: object, expected: object) -> bool:
    if actual is None:
        return False
    if isinstance(expected, bool):
        return bool(actual) is expected
    if isinstance(expected, int) and not isinstance(actual, bool):
        if isinstance(actual, int):
            return actual == expected
        try:
            return int(str(actual).strip(), 0) == expected
        except (TypeError, ValueError):
            return False
    return str(actual) == str(expected)


def _unpack_entry(entry: tuple) -> tuple[int, str, str, object]:
    """兼容 5 元组 ``(alias, hive, subkey, name, want)`` 与 4 元组 ``(hive, subkey, name, want)``。"""
    if len(entry) == 5:
        _alias, hive, subkey, name, want = entry
        return hive, subkey, name, want
    if len(entry) == 4:
        hive, subkey, name, want = entry
        return hive, subkey, name, want
    raise ValueError(f"无法识别的注册表条目长度: {len(entry)}")


def _resolve_status(
    matched: int,
    total: int,
    errors: int,
    *,
    requires_reboot: bool,
    live_ok: bool | None,
) -> tuple[str, str, str, str]:
    """返回 ``(legacy_state_text, status, tone, badge)``。"""
    if total == 0:
        return "未知（无核验项）", "error", "danger", "无核验项"
    if errors > 0 and matched == 0:
        return "未知（读取受限）", "error", "danger", "读取受限"
    if matched == total:
        if requires_reboot:
            if live_ok is True:
                return "已核验生效", "verified_live", "ok", "已核验生效"
            return "已写入·待重启", "reboot_pending", "warn", "已写入·待重启"
        if live_ok is False:
            return "已写入·待刷新", "partial", "warn", "写入待刷新"
        return "已核验生效", "verified_live", "ok", "已核验生效"
    if matched > 0:
        return f"部分生效 ({matched}/{total})", "partial", "warn", f"部分生效 ({matched}/{total})"
    return "系统默认 / 未启用", "default", "neutral", "未应用(默认)"


def verify_reg_entries(
    entries: Iterable[tuple],
    *,
    requires_reboot: bool = False,
    runtime_probe: Callable[[], tuple[bool | None, str] | dict] | None = None,
    state_text: str = "",
) -> dict:
    """对一组注册表目标执行全量逐键核验，并可选附加运行时 API/服务实测。"""
    items: list[dict] = []
    matched = 0
    errors = 0
    for raw in entries:
        hive, subkey, name, want = _unpack_entry(raw)
        status, actual = probe_value(hive, subkey, name)
        if status == "error":
            errors += 1
            actual_str = _ERROR_MARKER
            ok = False
        elif status == "missing":
            actual_str = _MISSING_MARKER
            ok = False
        else:
            ok = _values_equal(actual, want)
            actual_str = _format_val(actual)
        if ok:
            matched += 1
        items.append({
            "path": format_reg_path(hive, subkey, name),
            "expected": _format_val(want),
            "actual": actual_str,
            "matched": ok,
        })

    live_ok: bool | None = None
    runtime_note = ""
    if callable(runtime_probe):
        try:
            res = runtime_probe()
            if isinstance(res, dict):
                live_ok = res.get("live_ok")
                runtime_note = str(res.get("note") or "")
            elif isinstance(res, tuple) and len(res) >= 2:
                live_ok = res[0]
                runtime_note = str(res[1] or "")
        except Exception as exc:  # noqa: BLE001 - 探针异常不得遮蔽注册表读数
            logger.debug("runtime_probe failed: %s", exc)

    total = len(items)
    auto_state, v_status, tone, badge = _resolve_status(
        matched, total, errors, requires_reboot=requires_reboot, live_ok=live_ok,
    )
    return {
        "state": state_text or auto_state,
        "verify": {
            "status": v_status,
            "tone": tone,
            "badge": badge,
            "matched": matched,
            "total": total,
            "requires_reboot": bool(requires_reboot),
            "runtime_note": runtime_note,
            "items": items,
        },
    }


def attach_verify(
    base: dict,
    *,
    status: str,
    tone: str,
    badge: str,
    items: list[dict],
    runtime_note: str = "",
    requires_reboot: bool = False,
) -> dict:
    """为非纯注册表项（SPI / 服务 / bcdedit / powercfg）附加统一 verify 详情。"""
    out = dict(base or {})
    matched = sum(1 for it in items if it.get("matched"))
    out["verify"] = {
        "status": status,
        "tone": tone,
        "badge": badge,
        "matched": matched,
        "total": len(items),
        "requires_reboot": bool(requires_reboot),
        "runtime_note": runtime_note,
        "items": list(items),
    }
    return out


def summarize_verify(verify: dict | None) -> str:
    """把 verify 结构格式化成可读的核验对比正文（UI 抽屉/导出共用）。"""
    if not isinstance(verify, dict):
        return "暂无底层核验明细"
    lines: list[str] = []
    badge = verify.get("badge") or "未核验"
    matched = int(verify.get("matched") or 0)
    total = int(verify.get("total") or 0)
    lines.append(f"核验结论：{badge}（命中 {matched}/{total} 项）")
    note = (verify.get("runtime_note") or "").strip()
    if note:
        lines.append(f"实时探针：{note}")
    elif verify.get("requires_reboot"):
        lines.append("生效时机：需重启或重新登录后由 Windows 内核加载")
    for it in verify.get("items") or ():
        mark = "✓" if it.get("matched") else "✗"
        path = it.get("path") or ""
        exp = it.get("expected") or ""
        act = it.get("actual") or ""
        lines.append(f"{mark} {path}\n   期望: {exp} ｜ 实测: {act}")
    return "\n".join(lines)
