"""一键恢复 幂等抽验 —— **默认 dry-run**（ISS-001 收尾）。

默认模式只调用 :func:`list_restore_items` 枚举将处理的类别，**不执行**任何
写操作，可安全纳入 ``run_all.py --quick`` / ``--all``。

真实幂等抽验（撤销全部优化并消费备份）需显式：

    JIN_ALLOW_RESTORE_ALL=1  "$PY" tests/verify_restore_all_idempotent.py

并仍被 ``LIVE_SCRIPTS`` 排除在 ``--all`` 之外（见 ``run_all.py``）。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

PASS: list[str] = []
FAIL: list[str] = []
log = lambda *a: print(*a, flush=True)


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    log(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


def _dry_run() -> int:
    from chudong_toolbox.modules.tweaks.restore_all import list_restore_items

    log("=== DRY-RUN：仅枚举一键恢复将处理的类别（不改系统）===")
    items = list_restore_items()
    names = [it["name"] for it in items]
    for it in items:
        mark = "·" if it.get("present") else "○"
        log(f"  {mark} {it['name']}: {it.get('detail', '')}")

    # 与 restore_all 实际类别对齐的关键覆盖
    expect_core = (
        "注册表优化",
        "前台窗口调度",
        "内存优化",
        "多网卡代理",
        "网络优化",
        "NVIDIA",
    )
    check("清单非空", len(items) >= 10, f"items={len(items)}")
    missing = [e for e in expect_core if e not in names]
    check("覆盖核心类别", not missing, f"missing={missing}")

    # 电源计划（B1 / ISS-063）：这一项**过去**写死"不自动恢复"，因为它确实没有
    # 全局原值记录。现在改为断言 **present 必须等于"有没有记录"** ——
    # 钉死固定值会在别的机器上假红（那边工具真的改过方案、有记录 ⇒ present=True），
    # 而"跟着记录走"才是这条能力的真契约。
    from chudong_toolbox.modules.power import powercfg as _pc
    pp = next((it for it in items if it["name"] == "电源计划"), None)
    check("电源计划在清单里", pp is not None)
    if pp is not None:
        check("电源计划 present == 是否真有原值记录（不写死）",
              bool(pp.get("present")) == bool(_pc.has_active_record()),
              f"present={pp.get('present')} has_record={_pc.has_active_record()}")
        with tempfile.TemporaryDirectory(prefix="jin_pp_gate_") as _tmp:
            _fake = Path(_tmp) / "power_plan_backup.json"
            with mock.patch.object(_pc, "ACTIVE_BACKUP_PATH", str(_fake)):
                _empty = {i["name"]: i for i in list_restore_items()}["电源计划"]
                _fake.write_text(
                    '{"original_active_guid": "aaaaaaaa-1111-2222-3333-444444444444",'
                    ' "original_active_name": "平衡"}', encoding="utf-8")
                _filled = {i["name"]: i for i in list_restore_items()}["电源计划"]
            check("电源计划 present 随记录有无翻转（空→False / 有记录→True）",
                  not bool(_empty.get("present")) and bool(_filled.get("present")),
                  f"空={_empty.get('present')} 有={_filled.get('present')}")

    log(f"\nSUMMARY dry-run pass={len(PASS)} fail={len(FAIL)}")
    return 0 if not FAIL else 2


def _live_restore() -> int:
    """真实 restore_all（需管理员 + JIN_ALLOW_RESTORE_ALL=1）。"""
    import winreg

    from chudong_toolbox.modules.network import hypomux
    from chudong_toolbox.modules.system import vbs
    from chudong_toolbox.modules.tweaks.restore_all import restore_all

    _PROXY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"

    def proxy_state() -> dict:
        out = {}
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PROXY_KEY) as k:
            for name in ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL"):
                try:
                    out[name] = winreg.QueryValueEx(k, name)[0]
                except FileNotFoundError:
                    out[name] = None
        return out

    log("=== 执行前状态（LIVE）===")
    log(f"  VBS backup_available = {vbs.status().get('backup_available')}")
    log(f"  proxy backup exists = {hypomux.has_proxy_backup()}")

    proxy_before = proxy_state()
    r = restore_all()
    log("\n=== 执行 restore_all()（LIVE）===")
    log(f"ok={r.get('ok')}")
    log("msg=" + r.get("msg", "")[:150])
    details = r.get("details", [])
    log(f"details 类别数: {len(details)}")
    for name, res in details:
        log(f"  {name}: {'OK' if res.get('ok') else '--'} {res.get('msg')[:80]}")

    names = [n for n, _ in details]
    expect = [
        "注册表优化", "前台窗口调度", "服务组", "内存优化", "音频优化", "外设调优",
        "桌面体验", "隐私保护", "计划任务", "VBS", "Windows 更新", "启动项",
        "多网卡代理", "网络优化", "NVIDIA", "电源计划", "网络适配器",
    ]
    check("覆盖全部 17 类别", not [e for e in expect if e not in names])

    vbs_res = dict(details).get("VBS", {})
    check(
        "VBS 无备份 → 无需恢复",
        vbs_res.get("ok") and "无需恢复" in vbs_res.get("msg", ""),
        vbs_res.get("msg"),
    )
    check("VBS 系统状态未被改动", vbs.status()["status_code"] == 0)

    hard_fail = [
        n for n, res in details
        if not res.get("ok")
        and "无需恢复" not in str(res.get("msg", ""))
        and "未应用过" not in str(res.get("msg", ""))
    ]
    check("ok 判定正确（无实质失败）", r.get("ok") and not hard_fail, f"hard_fail={hard_fail}")
    check("代理未被意外启动", not hypomux.get_proxy().status().get("running"))
    check("系统代理未变", proxy_state() == proxy_before)
    check(
        "无 VBS 重启副作用",
        not any(n == "VBS" and res.get("needs_restart") for n, res in details),
    )

    log(f"\nSUMMARY live pass={len(PASS)} fail={len(FAIL)}")
    return 0 if not FAIL else 2


def main() -> int:
    allow = os.environ.get("JIN_ALLOW_RESTORE_ALL", "").strip() in ("1", "true", "yes")
    if allow:
        log("⚠ JIN_ALLOW_RESTORE_ALL=1 → 真实 restore_all（撤销优化并消费备份）")
        return _live_restore()
    return _dry_run()


if __name__ == "__main__":
    sys.exit(main())
