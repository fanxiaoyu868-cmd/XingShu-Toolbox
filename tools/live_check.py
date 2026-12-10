# -*- coding: utf-8 -*-
r"""实机验证入口：安全探针 + 隔离机清单（ISS-215）。

**设计边界（先看这段）**：本工具**不代跑任何现有 LIVE 脚本**。逐一核过 8 个脚本的
写入目标后，它们全部会改用户机器的真实状态 —— 其中
``verify_pow_roundtrip_live.py`` 真实删除/重建电源方案（撞「绝不动电源计划」硬约束）、
``verify_restore_all_live.py`` 消费用户全部优化备份，其余改系统代理 / QoS 策略 /
NVIDIA DRS / HKLM / 本机进程调度。它们只能在可快照回滚的隔离机上运行。

本工具能在本机安全执行的是**工具自有 HKCU 探针键**：
``HKEY_CURRENT_USER\Software\烬工具箱\LabProbe``。只碰这一个键，写两个值、
读回比对、验证只读句柄确实拒绝写入，然后 ``finally`` 里逐值删除并删键。
不碰任何系统设置、不需要管理员、不联网。

用法::

    "$PY" tools/live_check.py --plan        # 只列计划，零写入（默认）
    "$PY" tools/live_check.py --run-probe   # 真跑自有键探针，自动清理
    "$PY" tools/live_check.py --json        # 机器可读结果
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO.parent))

from chudong_toolbox.core.result import Result  # noqa: E402

PARENT_KEY = r"Software\烬工具箱"
PROBE_KEY = r"Software\烬工具箱\LabProbe"

#: 8 个现有 LIVE 脚本 -> 为什么本机不跑。
ISOLATION_ONLY = {
    "verify_nvdrs.py": "真实写入 NVIDIA DRS 驱动设置",
    "verify_restore_all_live.py": "撤销用户全部优化并消费备份（不可逆）",
    "verify_round2.py": "创建/移除系统 QoS 策略",
    "verify_hypomux_restore.py": "启停 HypoMux 代理并改写系统代理设置",
    "verify_live_hklm_dns.py": "真写 HKLM 探针键（需管理员）",
    "verify_live_sched_color.py": "真起子进程并跑调度/色彩往返",
    "verify_live_sched_rules.py": "把调度规则下发到本机进程",
    "verify_pow_roundtrip_live.py": "真实导出/删除/重建电源方案（硬约束禁止）",
}


def registry_probe() -> dict:
    """自有 HKCU 键：写入 → 读回 → 只读句柄拒绝 → 无条件清理。"""
    import winreg

    expected = {"ProbeDword": (winreg.REG_DWORD, 42),
                "ProbeText": (winreg.REG_SZ, "jin-lab-probe")}
    checks: list[str] = []
    created_parent = False
    key = None
    try:
        try:
            with winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, PARENT_KEY,
                                  0, winreg.KEY_READ):
                pass
        except OSError:
            created_parent = True

        # F-003：探针键若已存在（可能含用户数据），一律拒绝——不写、不删。
        # 否则 finally 的 DeleteKey 会连带清掉同名键的原有内容。
        try:
            with winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, PROBE_KEY,
                                  0, winreg.KEY_READ):
                return Result(False, f"探针键已存在，拒绝执行以免误删：{PROBE_KEY}",
                              extra={"checks": checks}).as_dict()
        except OSError:
            pass

        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, PROBE_KEY,
                                 0, winreg.KEY_ALL_ACCESS)
        for name, (typ, value) in expected.items():
            winreg.SetValueEx(key, name, 0, typ, value)
        checks.append("写入 2 个值")

        for name, (typ, value) in expected.items():
            got, got_type = winreg.QueryValueEx(key, name)
            if got != value or got_type != typ:
                return Result(False, f"读回不一致：{name}={got!r}/{got_type}",
                              extra={"checks": checks}).as_dict()
        checks.append("读回逐项一致")

        with winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, PROBE_KEY,
                              0, winreg.KEY_READ) as ro:
            denied = False
            try:
                winreg.SetValueEx(ro, "ShouldNotExist", 0, winreg.REG_SZ, "x")
            except OSError:
                denied = True
        if not denied:
            return Result(False, "只读句柄竟允许写入，ACL 判定异常",
                          extra={"checks": checks}).as_dict()
        checks.append("只读句柄正确拒绝写入")
        return Result(True, "HKCU 自有键写读回/ACL 验证通过，已安排清理",
                      extra={"checks": checks, "key": PROBE_KEY}).as_dict()
    except OSError as exc:
        return Result(False, f"探针被环境拒绝：{type(exc).__name__}: {exc}",
                      extra={"checks": checks}).as_dict()
    finally:
        if key is not None:
            for name in list(expected) + ["ShouldNotExist"]:
                try:
                    winreg.DeleteValue(key, name)
                except OSError:
                    pass
            key.Close()
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, PROBE_KEY)
        except OSError:
            pass
        if created_parent:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, PARENT_KEY)
            except OSError:
                pass


def key_is_clean() -> bool:
    """探针结束后键必须不存在。"""
    import winreg
    try:
        with winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, PROBE_KEY,
                              0, winreg.KEY_READ):
            return False
    except OSError:
        return True


def plan() -> dict:
    return {"probe_key": PROBE_KEY,
            "probe_scope": "仅 HKCU 工具自有键，不碰系统设置，无需管理员",
            "isolation_only": ISOLATION_ONLY,
            "note": "隔离机清单里的脚本本工具一律不代跑；"
                    "尤其 verify_pow_roundtrip_live.py 撞电源计划硬约束"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--plan", action="store_true", help="只列计划（默认）")
    g.add_argument("--run-probe", action="store_true", help="真跑自有键探针")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.run_probe:
        r = registry_probe()
        r["cleaned"] = key_is_clean()
        if not r["cleaned"]:
            r = {**r, "ok": False, "msg": r.get("msg", "") + "；清理未彻底"}
        if args.json:
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(r.get("msg", ""))
            for c in r.get("checks", []):
                print("  - " + c)
            print(f"清理确认: {'通过' if r['cleaned'] else '失败'}")
        return 0 if r.get("ok") else 1

    p = plan()
    if args.json:
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return 0
    print(f"本机安全探针: {p['probe_key']}  ({p['probe_scope']})")
    print(f"\n隔离机专属（{len(p['isolation_only'])} 个，本工具不代跑）:")
    for name, why in p["isolation_only"].items():
        print(f"  - {name:<34} {why}")
    print(f"\n{p['note']}")
    print("零写入退出；要真跑探针请显式 --run-probe。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
