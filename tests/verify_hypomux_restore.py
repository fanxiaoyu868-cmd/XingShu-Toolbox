"""「恢复后自动退出代理」验证：restore_all._restore_hypomux 三条路径实测。

路径覆盖：
1. 未运行 + 无备份     → 无需恢复（no-op）；
2. 运行中             → stop()：代理停止 + 系统代理还原（before == after）；
3. 未运行 + 崩溃残留备份 → restore_system_proxy 按磁盘备份还原（崩溃恢复）。

均为安全操作（等价于 UI 的启动/停止按钮），不触碰其它优化项。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # chudong_toolbox 目录
PKG_ROOT = ROOT.parent  # 包根（含 chudong_toolbox 包）
from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_hypomux_restore.py", "真实启停 HypoMux 代理并改写系统代理设置")

sys.path.insert(0, str(PKG_ROOT))

import winreg  # noqa: E402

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


def backup_exists() -> bool:
    from chudong_toolbox.modules.network import hypomux

    return hypomux.has_proxy_backup()


PASS, FAIL = [], []


def check(name, fn):
    t0 = time.time()
    try:
        r = fn()
        PASS.append(name)
        print(f"[PASS] {name} ({time.time() - t0:.1f}s) -> {r}", flush=True)
    except AssertionError as exc:
        FAIL.append(name)
        print(f"[FAIL] {name} -> {exc}", flush=True)
    except Exception as exc:  # noqa: BLE001
        FAIL.append(name)
        print(f"[FAIL] {name} -> {type(exc).__name__}: {exc}", flush=True)


def t_noop():
    """路径1：未运行 + 无备份 → 无需恢复。"""
    from chudong_toolbox.modules.tweaks.restore_all import _restore_hypomux

    if backup_exists():  # 清理上一会话可能的残留，保证进入 no-op 分支
        from chudong_toolbox.modules.network import hypomux

        hypomux.restore_system_proxy()
    r = _restore_hypomux()
    assert r.get("ok") and "无需恢复" in r["msg"], r
    return r["msg"]


def t_running():
    """路径2：代理运行中 → 一键恢复自动停止并还原系统代理。"""
    from chudong_toolbox.modules.network import hypomux
    from chudong_toolbox.modules.tweaks.restore_all import _restore_hypomux

    before = proxy_state()
    proxy = hypomux.get_proxy()
    sr = proxy.start()
    assert sr.get("ok"), f"proxy start failed: {sr}"
    assert proxy.status().get("running"), "proxy should be running"
    during = proxy_state()
    assert during.get("ProxyEnable") == 1, during  # 代理已占用系统代理

    r = _restore_hypomux()
    after = proxy_state()
    assert r.get("ok"), f"restore failed: {r}"
    assert not proxy.status().get("running"), "proxy should be stopped"
    assert not backup_exists(), "backup file should be cleared"
    assert after == before, f"proxy state mismatch:\nbefore={before}\nafter ={after}"
    return f"{r['msg']}；系统代理 before==after"


def t_stale_backup():
    """路径3：崩溃残留备份（代理未运行但备份文件在）→ 按备份还原。"""
    from chudong_toolbox.modules.network import hypomux
    from chudong_toolbox.modules.tweaks.restore_all import _restore_hypomux

    before = proxy_state()
    # 模拟「上次会话设置过代理后崩溃」：直接写系统代理 + 落盘备份，
    # 但当前进程内代理未运行、内存备份为空（等价于新进程启动态）。
    assert hypomux.set_system_proxy(9666), "set_system_proxy failed"
    hypomux._proxy_backup = None  # 清内存 → 模拟新进程（恢复将走磁盘备份兜底）
    assert backup_exists(), "backup file should exist"
    mid = proxy_state()
    assert mid.get("ProxyEnable") == 1, mid

    r = _restore_hypomux()
    after = proxy_state()
    assert r.get("ok"), f"stale restore failed: {r}"
    assert "残留备份" in r["msg"], r
    assert not backup_exists(), "backup file should be cleared"
    assert after == before, f"proxy state mismatch:\nbefore={before}\nafter ={after}"
    return r["msg"]


for name, fn in [
    ("路径1 未运行+无备份 → 无需恢复", t_noop),
    ("路径2 运行中 → 自动停止+还原系统代理", t_running),
    ("路径3 崩溃残留备份 → 按备份还原", t_stale_backup),
]:
    check(name, fn)

print(f"SUMMARY pass={len(PASS)} fail={len(FAIL)}", flush=True)
sys.exit(0 if not FAIL else 2)