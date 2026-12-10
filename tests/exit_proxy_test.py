"""H-1 实测：启动 HypoMux（写系统代理）→ 托盘退出（quit_from_tray）→ 验证代理自动还原。

quit_from_tray 是绕过 closeEvent 的退出路径（QApplication.quit()），
正是 H-1 修复（aboutToQuit 钩子）所覆盖的场景。

本机注意：CCSwitch 等代理管理软件会并发管控系统代理（曾观测到 hypomux 写入
9666 后毫秒级被改回 10801），故断言只校验 ProxyEnable 状态与前后一致性，
不校验 ProxyServer 的瞬时值。
内置 15s 硬超时兜底，确保脚本永不挂起。
"""
import os
import sys
import time
from pathlib import Path

from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("exit_proxy_test.py", "真实启停系统代理并起 Qt 窗口")

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

import winreg  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from chudong_toolbox.core.app import MainWindow  # noqa: E402
from chudong_toolbox.core.theme import apply  # noqa: E402

_PROXY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
_BACKUP_FILE = os.path.join(
    os.environ.get("LOCALAPPDATA", ""), "烬工具箱", "hypomux_proxy_backup.json"
)


def proxy_state() -> dict:
    out = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PROXY_KEY) as k:
        for name in ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL"):
            try:
                out[name] = winreg.QueryValueEx(k, name)[0]
            except FileNotFoundError:
                out[name] = None
    return out


def log(*a):
    print(*a, flush=True)


# 过期备份清理：上一轮被强杀的测试可能留下旧备份（其"原值"已不代表当前状态），
# 恢复时会错误地把代理还原到过期状态。测试前删除，保证本轮备份为新鲜原值。
if os.path.isfile(_BACKUP_FILE):
    os.remove(_BACKUP_FILE)
    log("[H1] stale backup removed")

app = QApplication([])
apply(app)
window = MainWindow()
window.show()

results = {}

# 硬超时兜底：无论如何 15s 后强退（退出码 3 表示超时）
QTimer.singleShot(15000, lambda: os._exit(3))


def _step1_start_proxy():
    from chudong_toolbox.modules.network import hypomux

    # 关键顺序：先采集原始状态，再启动代理（上一版在 start 之后采集，
    # 拿到的是「hypomux 写入 + 代理管理软件回写」后的混合状态，判定失真）
    results["before"] = proxy_state()
    log(f"[H1] before: {results['before']}")
    r = hypomux.get_proxy().start()
    results["start"] = r
    log(f"[H1] start: ok={r.get('ok')} msg={r.get('msg')}")
    QTimer.singleShot(1500, _step2_quit)


def _step2_quit():
    results["during"] = proxy_state()
    log(f"[H1] during: {results['during']}")
    # 托盘退出路径：绕过 closeEvent，直接 QApplication.quit()
    window.quit_from_tray()


QTimer.singleShot(1200, _step1_start_proxy)
t0 = time.time()
rc = app.exec()
results["elapsed"] = time.time() - t0

# quit() 返回后立即核对（aboutToQuit 钩子应已在 exec 返回前执行）
results["after"] = proxy_state()
log(f"[H1] after: {results['after']}")
log(f"[H1] rc={rc} elapsed={results['elapsed']:.1f}s")

start = results.get("start", {})
ok = (
    start.get("ok")
    and results.get("during", {}).get("ProxyEnable") == 1
    and results.get("after") == results.get("before")
    and rc == 0
)
log("H1_RESULT:", "PASS" if ok else "FAIL")
log("CLEAN_EXIT")
os._exit(0 if ok else 2)