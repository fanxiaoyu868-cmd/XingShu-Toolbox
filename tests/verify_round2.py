"""第二轮修复验证（H-1 结构 / H-2 逻辑 / M-1 实测）。

- M-1：QoS 批量创建/移除实测（计时 + 全清零，安全往返）；
- H-2：restore_all 非管理员守卫、_noop 归一化、五个 TWEAKS 引用与总数、
       「无需恢复」不污染整体 ok（纯逻辑，不实际执行恢复——完整执行会撤销
       用户现有优化且清除备份基线，须由用户在可回滚环境人工验证）；
- H-1：_cleanup_on_exit 存在性与幂等守卫（真实退出链路由 exit_proxy_test.py 覆盖）。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # chudong_toolbox 目录
PKG_ROOT = ROOT.parent  # 包根（含 chudong_toolbox 包）
from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_round2.py", "真实创建/移除系统 QoS 策略等级联操作")

sys.path.insert(0, str(PKG_ROOT))

PASS, FAIL = [], []


def check(name, fn):
    t0 = time.time()
    try:
        r = fn()
        PASS.append((name, f"{time.time() - t0:.1f}s", str(r)[:160]))
        print(f"[PASS] {name} -> {str(r)[:160]}", flush=True)
    except Exception as exc:  # noqa: BLE001
        FAIL.append((name, f"{type(exc).__name__}: {exc}"))
        print(f"[FAIL] {name} -> {type(exc).__name__}: {exc}", flush=True)


# ---------- M-1：QoS 批量化实测 ----------
def t_qos():
    from chudong_toolbox.modules.network import qos_policy as q

    t0 = time.time()
    r = q.apply_game_qos("fps")
    t_apply = time.time() - t0
    listed = len(q.list_qos_policies())
    t1 = time.time()
    rr = q.remove_game_qos()
    t_remove = time.time() - t1
    left = len(q.list_qos_policies())
    assert r.get("ok") and len(r.get("created", [])) == 29, f"apply: {r.get('msg')} created={len(r.get('created', []))}"
    assert not r.get("failed"), r.get("failed")
    assert listed == 29, listed
    assert rr.get("ok") and left == 0, f"remove: {rr.get('msg')} left={left}"
    # 旧实现 apply≈58s；断言批量化后显著快于 30s
    assert t_apply < 30, f"apply too slow: {t_apply:.1f}s"
    return (f"apply={t_apply:.1f}s(旧58s) created=29 remove={t_remove:.1f}s(旧58s) "
            f"left=0 batched_ok")


# ---------- H-2：restore_all 逻辑 ----------
def t_guard():
    import chudong_toolbox.modules.tweaks.restore_all as ra

    ra.is_admin = lambda: False  # 模拟非管理员
    r = ra.restore_all()
    assert r.get("ok") is False and "管理员" in r.get("msg", ""), r
    return "非管理员守卫生效（预检返回提示，不产生失败噪音）"


def t_noop():
    import chudong_toolbox.modules.tweaks.restore_all as ra

    cases = [
        ({"ok": False, "msg": "尚未应用过内存优化，无需恢复"}, True),
        ({"ok": False, "msg": "没有找到本工具创建的备份，未改动任何注册表值。"}, True),
        ({"ok": False, "msg": "恢复 X 失败：拒绝访问"}, False),
        ({"ok": True, "msg": "已恢复"}, False),
    ]
    for r, expect in cases:
        got = ra._noop(r)
        assert got == expect, f"{r} -> {got} != {expect}"
    return f"_noop 归一化 {len(cases)} 用例全对（无需恢复不计失败）"


def t_defs_coverage():
    from chudong_toolbox.modules.audio import engine as ae
    from chudong_toolbox.modules.desktop import engine as de
    from chudong_toolbox.modules.peripheral import engine as pe
    from chudong_toolbox.modules.privacy import engine as pr
    from chudong_toolbox.modules.tasks import engine as te
    from chudong_toolbox.modules.tweaks import registry_tweaks as rt

    counts = {
        "注册表": len(rt.REGISTRY_TWEAKS),
        "音频": len(ae.TWEAKS), "外设": len(pe.TWEAKS),
        "桌面": len(de.TWEAKS), "隐私": len(pr.TWEAKS), "任务": len(te.TWEAKS),
    }
    total = sum(counts.values())
    assert total == 28 + 7 + 12 + 12 + 15 + 16, counts
    return f"覆盖 TweakDef 总数={total} {counts}"


def t_noop_not_fail():
    """模拟整体判定：无需恢复类不进入 failed 列表。"""
    import chudong_toolbox.modules.tweaks.restore_all as ra

    results = [
        ("内存优化", {"ok": False, "msg": "尚未应用过内存优化，无需恢复"}),
        ("Windows 更新", {"ok": True, "msg": "无需恢复（未暂停过）"}),
        ("网络优化", {"ok": False, "msg": "失败：拒绝访问"}),
    ]
    failed = [n for n, r in results if not r.get("ok") and not ra._noop(r)]
    noop = [n for n, r in results if ra._noop(r)]
    assert failed == ["网络优化"], failed
    assert noop == ["内存优化"], noop
    return f"failed={failed} noop={noop}（判定正确）"


# ---------- H-1：钩子存在性 + 崩溃残留分支（v1.2.31 加强） ----------
def t_exit_hook():
    import inspect

    from chudong_toolbox.core import app as app_mod

    src = inspect.getsource(app_mod.MainWindow.__init__)
    assert "aboutToQuit.connect(self._cleanup_on_exit)" in src, "hook not wired in __init__"
    method = app_mod.MainWindow._cleanup_on_exit
    body = inspect.getsource(method)
    assert "hypomux" in body and "_exit_cleaned" in body, "cleanup body incomplete"
    # v1.2.31：仅检查 running 是不够的——上次崩溃（进程不在但磁盘有备份）
    # 同样会留下指向死端口的系统代理，必须走残留还原分支（HKCU，无需管理员）。
    assert "has_proxy_backup" in body and "restore_system_proxy" in body, \
        "cleanup body 缺少崩溃残留代理还原分支"
    return "aboutToQuit 钩子已接线：_cleanup_on_exit 幂等 + 运行态/残留态双分支"


for name, fn in [
    ("M-1 QoS 批量创建/移除实测", t_qos),
    ("H-2 非管理员守卫", t_guard),
    ("H-2 _noop 归一化", t_noop),
    ("H-2 TWEAKS 覆盖总数", t_defs_coverage),
    ("H-2 整体失败判定", t_noop_not_fail),
    ("H-1 aboutToQuit 钩子", t_exit_hook),
]:
    check(name, fn)

print(f"SUMMARY pass={len(PASS)} fail={len(FAIL)}", flush=True)
sys.exit(0 if not FAIL else 2)