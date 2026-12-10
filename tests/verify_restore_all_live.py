"""一键恢复 + 退出代理 真实抽验（用户授权执行）。

流程：
1. 前置快照：各模块当前「已优化/已自定义」状态（供对比恢复效果）；
2. 启动 HypoMux 代理（验证「一键恢复中的代理停止」路径）；
3. 真实执行 restore_all()（撤销全部优化、消费备份——用户已授权）；
4. 核验返回结构/类别覆盖/ok 判定/代理停止/系统代理还原；
5. 执行后抽查：确认优化项确实回到系统默认。

安全兜底：全程 try/finally，确保代理最终停止、系统代理处于合理状态。
"""
import sys
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # chudong_toolbox 目录
PKG_ROOT = ROOT.parent  # 包根（含 chudong_toolbox 包）
from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_restore_all_live.py", "真实执行 restore_all：撤销用户全部优化并消费备份")

sys.path.insert(0, str(PKG_ROOT))

PASS, FAIL = [], []
log = lambda *a: print(*a, flush=True)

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


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    log(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


# ---------- 1. 前置快照 ----------
def snapshot(label):
    from chudong_toolbox.modules.tweaks import registry_tweaks
    from chudong_toolbox.modules.audio import engine as ae
    from chudong_toolbox.modules.peripheral import engine as pe
    from chudong_toolbox.modules.desktop import engine as de
    from chudong_toolbox.modules.privacy import engine as pr
    from chudong_toolbox.modules.tweaks import services

    log(f"\n=== 前置快照 [{label}] ===")
    for name, defs in [("注册表", registry_tweaks.REGISTRY_TWEAKS), ("音频", ae.TWEAKS),
                       ("外设", pe.TWEAKS), ("桌面", de.TWEAKS), ("隐私", pr.TWEAKS)]:
        opt = [d.name for d in defs if "已优化" in str(d.read().get("state", ""))
               or "已自定义" in str(d.read().get("state", "")) or "已禁用" in str(d.read().get("state", ""))
               or "已启用" in str(d.read().get("state", ""))]
        log(f"  {name}: 非默认 {len(opt)} 项 -> {opt[:6]}{'...' if len(opt) > 6 else ''}")
    g = services.get_group_states()
    log(f"  服务组: " + "; ".join(f"{k}={v['state']}" for k, v in g.items()))
    return True


# ---------- 3. 核验返回结构 ----------
def verify_result(r):
    log("\n=== 一键恢复返回结构 ===")
    log(f"ok={r.get('ok')} msg={r.get('msg')[:200]}")
    details = r.get("details", [])
    log(f"details 类别数: {len(details)}")
    for name, res in details:
        log(f"  {name}: {'OK' if res.get('ok') else '--'} {res.get('msg')[:90]}")
    names = [n for n, _ in details]
    expect = ["注册表优化", "前台窗口调度", "服务组", "内存优化", "音频优化", "外设调优",
              "桌面体验", "隐私保护", "计划任务", "VBS", "Windows 更新", "启动项",
              "多网卡代理", "网络优化", "NVIDIA", "电源计划", "网络适配器"]
    missing = [e for e in expect if e not in names]
    check("覆盖全部 17 类别", not missing, f"missing={missing}")
    check("ok 判定符合失败项", r.get("ok") == all(res.get("ok") for _, res in details if _ not in ("电源计划", "网络适配器")), "")
    return r


def main():
    snapshot("执行前")

    from chudong_toolbox.modules.network import hypomux
    from chudong_toolbox.modules.tweaks.restore_all import restore_all

    proxy = hypomux.get_proxy()
    proxy_before = proxy_state()
    try:
        # ---------- 2. 启动代理 ----------
        sr = proxy.start()
        log(f"\n=== 启动代理: ok={sr.get('ok')} {sr.get('msg')}")
        check("代理已启动", proxy.status().get("running") and sr.get("ok"))
        proxy_during = proxy_state()
        log(f"代理启动后系统代理: {proxy_during}")
        check("系统代理已被本工具指向", proxy_during.get("ProxyEnable") == 1)

        # ---------- 3. 真实执行一键恢复 ----------
        log("\n=== 执行 restore_all() ===")
        t0 = time.time()
        r = restore_all()
        log(f"耗时 {time.time() - t0:.1f}s")
        verify_result(r)

        # ---------- 4. 代理停止核验 ----------
        check("代理已被一键恢复停止", not proxy.status().get("running"))
        proxy_after = proxy_state()
        check("系统代理已还原", proxy_after == proxy_before, f"\n before={proxy_before}\n after ={proxy_after}")
        check("代理备份已清理", not hypomux.has_proxy_backup())

        # ---------- 5. 执行后抽查（确认真还原） ----------
        log("\n=== 执行后抽查 ===")
        from chudong_toolbox.modules.tweaks import registry_tweaks
        from chudong_toolbox.modules.audio import engine as ae
        from chudong_toolbox.modules.tweaks import services

        for d in registry_tweaks.REGISTRY_TWEAKS:
            if d.name in ("关闭鼠标加速", "启用大系统缓存", "禁用全屏优化"):
                log(f"  注册表[{d.name}] = {d.read().get('state')}")
                check(f"注册表 {d.name} 已回默认/非优化",
                      "已优化" not in str(d.read().get("state", "")), d.read().get("state"))
        for d in ae.TWEAKS:
            if d.name == "禁用音频增强":
                log(f"  音频[{d.name}] = {d.read().get('state')}")
        g = services.get_group_states()
        log(f"  服务组: " + "; ".join(f"{k}={v['state']}" for k, v in g.items()))
        for k, v in g.items():
            check(f"服务组[{k}] 已回启用/部分", v["state"] not in ("已禁用",),
                  f"state={v['state']}")
    finally:
        # 兜底：确保代理停止、系统代理恢复
        try:
            if proxy.status().get("running"):
                proxy.stop()
            elif hypomux.has_proxy_backup():
                hypomux.restore_system_proxy()
        except Exception as e:  # noqa: BLE001
            log(f"finally 清理异常: {e}")

    log(f"\nSUMMARY pass={len(PASS)} fail={len(FAIL)}")
    sys.exit(0 if not FAIL else 2)


if __name__ == "__main__":
    main()