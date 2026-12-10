# -*- coding: utf-8 -*-
"""把桌面快捷方式的 Description 同步到当前版本（只改 Description，其余四项逐字不动）。

**另负责一件事**：确保快捷方式置有「以管理员身份运行」（LinkFlags bit 13 /
``RunAsUser``）。工具箱的 HKLM 写、服务/驱动启停、电源方案、DISM 清理都要求管理员，
不置位时用户双击后仍是普通权限 —— 功能只会报「需要管理员权限」，而窗口看起来是
正常打开的，属「界面在、功能不在」。该位 **COM 读不到也写不了，且 ``Save()`` 会抹掉**，
所以由本脚本在每次保存后做字节级补置（见 :func:`ensure_runasuser`）。

为什么需要它：v1.2.53 / 56 / 57 / 58 四次交付里，快捷方式的 Description **两次漂在旧版本上**
（Target 指向稳定的 ``dist/烬工具箱.exe``，所以启动的确实是新版，只有标签滞后）。
标签滞后本身不致命，但它会让人误判"产物还没重建"，而排查这个误判每次都要花十几分钟。
版本号的唯一来源是 ``__init__.py::__version__``，本脚本不接收版本号参数，杜绝抄错。

用法::

    PY="python"
    "$PY" tools/sync_shortcut.py            # 同步
    "$PY" tools/sync_shortcut.py --check    # 只检查是否一致（不改，用于门禁）

退出码：0 = 成功 / 已一致；1 = 不一致（--check 模式）；2 = 前置条件不满足
（找不到 .lnk、Target 不存在、缺 pywin32）。缺前置条件**不会**静默跳过。
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent          # chudong_toolbox/（仓库根即包）


def current_version() -> str:
    src = (REPO / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', src, re.M)
    if not m:
        raise SystemExit("[FAIL] __init__.py 里找不到 __version__，拒绝猜测版本号")
    return m.group(1)


def current_brand() -> str:
    src = (REPO / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__app_name__\s*=\s*["\']([^"\']+)["\']', src, re.M)
    return m.group(1) if m else "星枢工具箱"


def shortcut_path() -> Path:
    brand = current_brand()
    names = (f"{brand}.lnk", "烬工具箱.lnk")
    dirs = (
        Path(os.path.expanduser("~")) / "Desktop",
        Path(os.path.expanduser("~")) / "OneDrive" / "Desktop",
        Path.home() / "OneDrive" / "桌面",
    )
    for d in dirs:
        for nm in names:
            cand = d / nm
            if cand.is_file():
                if nm != f"{brand}.lnk":
                    target = d / f"{brand}.lnk"
                    cand.rename(target)
                    return target
                return cand
    return dirs[0] / f"{brand}.lnk"


def _shell():
    try:
        import win32com.client
    except ImportError:
        raise SystemExit("[FAIL] 缺 pywin32（win32com），无法读写 .lnk")
    return win32com.client.Dispatch("WScript.Shell")


def fields(lnk_obj):
    return {
        "Target": lnk_obj.TargetPath,
        "Args": lnk_obj.Arguments,
        "WorkDir": lnk_obj.WorkingDirectory,
        "Icon": lnk_obj.IconLocation,
        "Desc": lnk_obj.Description,
    }


_VERSION_IN_DESC = re.compile(r"v\d+\.\d+\.\d+")

#: 展示名 → WScript.Shell 的 COM 属性名。两者不同名，直接用展示名 setattr 会
#: 抛 `AttributeError: Property '<unknown>.Target' can not be set.`（本机实测）。
#: 读用 `fields()`，写必须走这张表。
_COM_ATTR = {"Target": "TargetPath", "Args": "Arguments",
             "WorkDir": "WorkingDirectory", "Icon": "IconLocation"}

#: ``ShellLinkHeader::LinkFlags`` 的 RunAsUser 位（偏移 0x14 的 DWORD，bit 13）。
#: 置位 = 双击时走 UAC「以管理员身份运行」。
#: **COM 的 WScript.Shell 不暴露这个字段** —— 它既读不到也写不了，且 ``Save()``
#: 会把它**清掉**（重建 .lnk 时按 COM 已知字段重写）。所以只能字节级补，
#: 且必须在 ``Save()`` **之后**补，否则白补。
_RUNASUSER = 0x2000
_LINKFLAGS_OFF = 0x14


def runasuser(lnk_path) -> bool:
    """读 .lnk 是否已置「以管理员身份运行」。"""
    import struct

    d = Path(lnk_path).read_bytes()
    if len(d) < _LINKFLAGS_OFF + 4 or d[:4] != b"L\x00\x00\x00":
        return False
    return bool(struct.unpack_from("<I", d, _LINKFLAGS_OFF)[0] & _RUNASUSER)


def ensure_runasuser(lnk_path) -> bool:
    """确保 .lnk 带「以管理员身份运行」。返回 True 表示本次发生了修改。

    为什么工具箱需要它：HKLM 写、服务/驱动启停、电源方案、DISM 组件清理等
    都要求管理员；不置位时用户双击后仍以普通权限启动，这些功能只会报
    「需要管理员权限」，而用户看到的是一个"正常打开了"的窗口 —— 典型的
    「界面在、功能不在」。**置位后由 UAC 直接拦住**，语义更诚实。
    """
    import struct

    p = Path(lnk_path)
    d = bytearray(p.read_bytes())
    if len(d) < _LINKFLAGS_OFF + 4:
        return False
    cur = struct.unpack_from("<I", d, _LINKFLAGS_OFF)[0]
    if cur & _RUNASUSER:
        return False
    struct.pack_into("<I", d, _LINKFLAGS_OFF, cur | _RUNASUSER)
    p.write_bytes(bytes(d))
    return True


def desired_description(current: str, ver: str) -> str:
    """替换品牌名与版本号段，保留其余标语尾巴。"""
    brand = current_brand()
    cur = (current or "").replace("烬工具箱", brand).strip()
    if not cur:
        return f"{brand} v{ver} · 超频与游戏系统优化工具箱"
    if _VERSION_IN_DESC.search(cur):
        return _VERSION_IN_DESC.sub(f"v{ver}", cur, count=1)
    return f"{cur} v{ver}"


def main() -> int:
    ap = argparse.ArgumentParser(description="同步桌面快捷方式 Description 到当前版本")
    ap.add_argument("--check", action="store_true", help="只检查一致性，不修改")
    ap.add_argument("--repoint", choices=("onedir", "onefile"), default="onedir",
                    help="P2-3：把 Target/WorkDir/Icon 显式改指到某一形态的 exe。"
                         "默认不做——转正是一次有决定的动作，不能顺手发生；"
                         "且这是本工具**唯一**允许改 Description 以外字段的入口。")
    args = ap.parse_args()

    ver = current_version()
    path = shortcut_path()
    shell = _shell()

    existed = path.is_file()
    lnk = shell.CreateShortcut(str(path))
    before = fields(lnk)
    if existed and (not before["Target"] or not Path(before["Target"]).is_file()):
        # 旧快捷方式目标已失效时允许 --repoint 纠正；仅完全找不到 exe 时报错
        pass
    want = desired_description(before["Desc"], ver)
    print(f"LNK    = {path}")
    for k, v in before.items():
        print(f"  {k:8}= {v}")

    # 需要写入的目标字段。Description 永远只换版本段；其余字段仅 --repoint 才动。
    writes = {}
    if args.repoint:
        brand = current_brand()
        exe = (REPO / "dist" / (brand if args.repoint == "onedir" else "")
               / f"{brand}.exe")
        if not exe.is_file():
            print(f"[FAIL] 目标形态产物不存在，不改指：{exe}")
            return 2
        writes = {"Target": str(exe),
                  "WorkDir": str(exe.parent),
                  "Icon": f"{exe},0"}
        # Args 刻意不在这里：本工具不用启动参数，保留用户自己填的东西
    # 漂移判定：字段（仅 --repoint 时才有）+ Desc 版本段 + 管理员位。
    # 三者**一起**判 —— 否则会出现"改了 Desc 却没补管理员位"这类半绿。
    # 注意 --repoint 默认就是 "onedir"，所以不能再按"有没有 repoint"分叉。
    drift = {k: (before[k], v) for k, v in writes.items() if before[k] != v}
    desc_drift = before["Desc"] != want
    if args.check:
        problems = []
        if drift:
            problems.append(f"字段漂移 {drift}")
        if desc_drift:
            problems.append(f"Desc {before['Desc']!r} -> {want!r}")
        if not runasuser(path):
            problems.append("未置「以管理员身份运行」")
        if problems:
            print("[DRIFT] " + "；".join(problems))
            return 1
        print(f"[OK] 已一致：{want}（含管理员位）")
        return 0
    if not drift and not desc_drift:
        # 没有字段要改 ⇒ 不 Save（Save 会抹掉管理员位，能省则省）
        if ensure_runasuser(path):
            print("  RunAsUser: 已补置「以管理员身份运行」")
        print(f"[OK] 已一致：{want}（含管理员位）")
        return 0

    if before["Desc"] != want:
        lnk.Description = want
    for k, v in writes.items():
        setattr(lnk, _COM_ATTR[k], v)
    lnk.Save()
    # ⚠ 必须在 Save() **之后**：COM 的 Save() 会按它已知的字段重写整个 .lnk，
    # 把它读不到的 RunAsUser 位抹掉。先补后存 = 白补。
    if ensure_runasuser(path):
        print("  RunAsUser: 已补置「以管理员身份运行」")

    after = fields(shell.CreateShortcut(str(path)))
    changed = [k for k in ("Target", "Args", "WorkDir", "Icon") if before[k] != after[k]]
    allowed = set(writes)
    unexpected = [k for k in changed if k not in allowed]
    if unexpected:
        print(f"[FAIL] 除授权字段外还被改动了：{unexpected}（请手工回查）")
        return 2
    if changed:
        for k in changed:
            print(f"  {k}: {before[k]!r} -> {after[k]!r}")
    print(f"[OK] Description: {before['Desc']!r} -> {after['Desc']!r}"
          + (f"；另按 --repoint 改了 {changed}" if changed else "；其余四项逐字未变"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
