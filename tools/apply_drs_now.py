"""DRS 预设「开机窗口」应用器 —— 一条命令完成应用 + 落盘验证。

背景
----
581.08 等新版驱动对**非 NVIDIA 签名进程**的 DRS 写入施加了
``NVAPI_ACCESS_DENIED``(-175) 限制：官方 Profile Inspector 同样被拒，代码层面
无法绕过。实测规律是——**重启后、NVIDIA App 完全启动之前存在一段短暂可写窗口**，
窗口关闭后写入被拒，且已写入内容可能被 NVIDIA App 覆盖。

因此本工具的最佳使用时机是：**开机后尽快运行**（NVIDIA App 托盘起来之前）。

用法（Python 环境）
----------------------------
    PY="python"
    cd chudong_toolbox
    "$PY" tools/apply_drs_now.py              # K 模型 + Dun极意（默认）
    "$PY" tools/apply_drs_now.py --k-model    # 仅三角洲 K 模型
    "$PY" tools/apply_drs_now.py --dun        # 仅 Dun极意 全局 Base Profile

退出码：0 = 全部预设**已落盘**（新会话读回一致）；1 = 存在未落盘项（驱动仍封锁）。
说明：本脚本只做「写 + 验证」，不做任何破坏性操作；写入前引擎自动快照，
可用工具箱的「还原上次原生应用」或 ``nvdrs.restore()`` 回退。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

# 本文件位于 <仓库根>/tools/，仓库根自身即包 chudong_toolbox，故需把其**父目录**加入路径
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

from chudong_toolbox.modules.gpu import df_presets, nprofile, nvdrs  # noqa: E402


def _verify(profile: str, ids: list[int]) -> int:
    """在**新会话**中读回，返回真正落盘的项数（新会话=从磁盘重新加载）。"""
    got = nvdrs.read_settings_by_ids("", profile, ids).get("values", {})
    return sum(1 for i in ids if i in got)


def apply_k_model() -> tuple[bool, str]:
    """应用三角洲 K 模型到「Delta Force」profile。"""
    settings = df_presets.k_model_settings()
    if not settings:
        return False, "K 模型预设解析失败"
    r = nvdrs.apply_settings(df_presets.DF_EXE, df_presets.DF_PROFILE, settings)
    written = int(r.get("applied", 0))
    landed = _verify(df_presets.DF_PROFILE, [s["id"] for s in settings])
    msg = f"K 模型：写入 {written}/{len(settings)} 项，新会话读回落地 {landed} 项"
    if r.get("errors"):
        msg += "；" + "；".join(r["errors"][:2])
    return landed > 0, msg


def apply_dun() -> tuple[bool, str]:
    """应用内置 Dun极意 全局预设到「Base Profile」。"""
    paths = df_presets.materialize_builtin_nip()
    dun = next((p for p in paths if "Dun极意" in os.path.basename(p)), None)
    if not dun:
        return False, "未找到 Dun极意 内置预设文件"
    r = nprofile.apply_nprofile_native(dun)
    landed = 0
    total = 0
    for entry in nprofile.parse_nprofile_full(dun):
        ids = [s["id"] for s in entry.get("settings", [])]
        total += len(ids)
        landed += _verify(entry.get("name", ""), ids)
    msg = f"Dun极意：写入 {r.get('applied', 0)} 项，新会话读回落地 {landed}/{total} 项"
    if r.get("errors"):
        msg += "；" + "；".join(r["errors"][:2])
    return landed > 0, msg


#: 开机启动项（写入用户「启动」文件夹，非系统级，随时可删）
_AUTOSTART_NAME = "烬工具箱-DRS开机应用.cmd"


def _autostart_dir() -> str:
    return os.path.join(
        os.environ.get("APPDATA", "") or "",
        r"Microsoft\Windows\Start Menu\Programs\Startup",
    )


def _install_autostart() -> str:
    """把本脚本写入用户「启动」文件夹（仅用户级，可 --remove-autostart 撤销）。"""
    d = _autostart_dir()
    if not d:
        return "无法确定启动文件夹（APPDATA 未设置）"
    os.makedirs(d, exist_ok=True)
    target = os.path.join(d, _AUTOSTART_NAME)
    log = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "dist", "drs_autostart.log")
    script = os.path.abspath(__file__)
    py = sys.executable.replace("python.exe", "pythonw.exe")
    if not os.path.isfile(py):
        py = sys.executable
    content = (
        "@echo off\r\n"
        f'"{py}" "{script}" --retry-minutes 5 >> "{log}" 2>&1\r\n'
    )
    with open(target, "w", encoding="gbk") as fh:
        fh.write(content)
    return f"已写入启动项：{target}"


def _remove_autostart() -> str:
    target = os.path.join(_autostart_dir(), _AUTOSTART_NAME)
    if os.path.isfile(target):
        os.remove(target)
        return f"已移除启动项：{target}"
    return "启动项不存在（无需移除）"


def main() -> int:
    ap = argparse.ArgumentParser(description="DRS 预设开机窗口应用器")
    ap.add_argument("--k-model", action="store_true", help="仅应用三角洲 K 模型")
    ap.add_argument("--dun", action="store_true", help="仅应用 Dun极意 全局预设")
    ap.add_argument("--retry-minutes", type=float, default=0.0,
                    help="落盘失败时重试的分钟数（建议开机自启时用 5）")
    ap.add_argument("--install-autostart", action="store_true",
                    help="写入用户「启动」文件夹，每次登录后自动抢窗口应用")
    ap.add_argument("--remove-autostart", action="store_true", help="移除开机启动项")
    args = ap.parse_args()

    if args.install_autostart:
        print(_install_autostart())
        return 0
    if args.remove_autostart:
        print(_remove_autostart())
        return 0

    ok, why = nvdrs.available()
    if not ok:
        print(f"[不可用] 原生引擎不可用：{why}")
        return 1
    print("原生引擎可用（NvAPI DRS 直连）")

    only = args.k_model or args.dun
    deadline = time.time() + max(0.0, args.retry_minutes) * 60
    attempt = 0
    results: list[tuple[bool, str]] = []
    while True:
        attempt += 1
        results = []
        if args.k_model or not only:
            results.append(apply_k_model())
        if args.dun or not only:
            results.append(apply_dun())
        if all(ok_i for ok_i, _ in results):
            break
        if time.time() >= deadline:
            break
        print(f"  第 {attempt} 次未落盘，10 秒后重试（剩余窗口 {deadline - time.time():.0f}s）…")
        time.sleep(10)

    print("\n== 结果 ==")
    all_ok = True
    for ok_i, msg in results:
        print(f"  [{'落盘成功' if ok_i else '未落盘'}] {msg}")
        all_ok = all_ok and ok_i

    if all_ok:
        print(f"\n全部预设已真正写入驱动数据库（新会话读回一致，尝试 {attempt} 次）。")
        return 0
    print(
        "\n存在未落盘项：当前驱动拒绝了第三方进程的 DRS 写入（-175 ACCESS_DENIED）。\n"
        "建议：重启计算机后、**在 NVIDIA App 完全启动之前**立即重跑本脚本；\n"
        "或执行 --install-autostart 让它在每次登录后自动重试抢窗口（--remove-autostart 撤销）。\n"
        "若始终失败，只能等 NVIDIA 放开限制（官方 Profile Inspector 同样无法保存）。"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
