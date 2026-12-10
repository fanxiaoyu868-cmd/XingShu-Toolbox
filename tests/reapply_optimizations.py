"""重新应用抽验撤销的优化（按抽验前快照清单）。

应用后各模块会重新写入备份，之后仍可一键恢复默认。

覆盖清单（来自抽验快照；快照输出截断，仅含每类前 N 项明确记录）：
- 注册表 6 项 / 音频 2 项 / 外设 6 项 / 桌面 6 项 / 隐私 6 项 / 服务组全部分组（按 SERVICE_GROUPS，当前 6 组）
未覆盖：快照截断未记录的 26 项（注册表 14 / 外设 4 / 桌面 2 / 隐私 6），
        如有需要请补充清单或直接在工具箱 UI 中勾选。
"""
import sys
from pathlib import Path

from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("reapply_optimizations.py", "按抽验快照清单真实把优化写回系统")

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

from chudong_toolbox.core.admin import is_admin  # noqa: E402

log = lambda *a: print(*a, flush=True)

REG_TARGETS = ["禁用全屏优化", "关闭 Xbox Game Bar 录制", "启用 Windows 游戏模式",
               "启用硬件加速 GPU 调度", "启用大系统缓存", "关闭内存压缩"]
AUDIO_TARGETS = ["音频独占模式优先", "禁用通信音量降低"]
PERIPH_TARGETS = ["提升鼠标精度", "优化键盘响应", "禁用鼠标指针轨迹",
                  "禁用自动跳转到默认按钮", "禁用触控反馈", "优化 USB 数据队列"]
DESKTOP_TARGETS = ["显示隐藏文件", "显示文件扩展名", "移除缩略图悬停延迟",
                   "禁用低磁盘空间警报", "禁用 Windows 提示", "禁用建议应用"]
PRIVACY_TARGETS = ["禁用广告 ID", "关闭 Cortana", "阻止许可证遥测", "禁用兼容性遥测",
                   "禁用设置/应用同步", "关闭云推荐内容"]


def apply_defs(label, defs, targets):
    ok = fail = 0
    found = {d.name: d for d in defs}
    for name in targets:
        d = found.get(name)
        if not d:
            log(f"  [缺失] {label}/{name}")
            fail += 1
            continue
        try:
            r = d.apply()
            if r.get("ok"):
                ok += 1
                log(f"  [OK] {label}/{name} -> {r.get('msg', '')[:40]}")
            else:
                fail += 1
                log(f"  [FAIL] {label}/{name}: {r.get('msg', '')[:60]}")
        except Exception as exc:  # noqa: BLE001
            fail += 1
            log(f"  [ERR] {label}/{name}: {exc}")
    return ok, fail


def main():
    if not is_admin():
        log("需要管理员权限（HKLM 项）")
        sys.exit(2)
    log(f"is_admin={is_admin()}")
    total_ok = total_fail = 0

    from chudong_toolbox.modules.tweaks import registry_tweaks
    from chudong_toolbox.modules.audio import engine as ae
    from chudong_toolbox.modules.peripheral import engine as pe
    from chudong_toolbox.modules.desktop import engine as de
    from chudong_toolbox.modules.privacy import engine as pr
    from chudong_toolbox.modules.tweaks import services

    log("\n=== 注册表优化（6 项） ===")
    ok, fail = apply_defs("注册表", registry_tweaks.REGISTRY_TWEAKS, REG_TARGETS)
    total_ok += ok; total_fail += fail

    log("\n=== 音频优化（2 项） ===")
    ok, fail = apply_defs("音频", ae.TWEAKS, AUDIO_TARGETS)
    total_ok += ok; total_fail += fail

    log("\n=== 外设调优（6 项） ===")
    ok, fail = apply_defs("外设", pe.TWEAKS, PERIPH_TARGETS)
    total_ok += ok; total_fail += fail

    log("\n=== 桌面体验（6 项） ===")
    ok, fail = apply_defs("桌面", de.TWEAKS, DESKTOP_TARGETS)
    total_ok += ok; total_fail += fail

    log("\n=== 隐私保护（6 项） ===")
    ok, fail = apply_defs("隐私", pr.TWEAKS, PRIVACY_TARGETS)
    total_ok += ok; total_fail += fail

    log("\n=== 服务组（全部分组） ===")
    for name in services.SERVICE_GROUPS:
        try:
            r = services.apply_group(name)
            if r.get("ok"):
                total_ok += 1
                log(f"  [OK] 服务组/{name} -> {r.get('msg')}")
            else:
                total_fail += 1
                log(f"  [FAIL] 服务组/{name}: {r.get('msg')}")
        except Exception as exc:  # noqa: BLE001
            total_fail += 1
            log(f"  [ERR] 服务组/{name}: {exc}")

    log(f"\nSUMMARY ok={total_ok} fail={total_fail}")
    log("（另有 26 项因快照截断未复现：注册表14/外设4/桌面2/隐私6，可在 UI 补充勾选）")
    sys.exit(0 if total_fail == 0 else 2)


if __name__ == "__main__":
    main()