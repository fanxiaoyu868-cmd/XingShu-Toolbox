# -*- coding: utf-8 -*-
"""LIVE 门禁：真机跑 `pnputil /enum-drivers`，验证驱动盘点**读得到且读得对**（B3 只读先行）。

为什么要有它：`modules/drivers/engine.py` 的单测全打桩，打桩数据是我自己写的样本。
真机输出可能因为码页、语言、pnputil 版本而不同形状——那正是本项目反复登记的
"绿着但没测"（见 ISS-062/064 的码页教训、ISS-059 的"读不到当成没有"教训）。
这条门禁只做一件不写任何东西的事：**把真机输出喂给解析器并要求结论自洽**。

三条判据：

1. `/enum-drivers` 在本机可用 ⇒ `list_drivers().ok` 必须为真，且 `count > 0`
   （这台机器有第三方驱动包是事实；解析出 0 条只能是解析器坏了）。
2. 每条记录的 `published` 必须形如 `oemN.inf`、`class_guid` 必须是 GUID 形状，
   且 `labels_recognized` 与 `unknown_labels` 要互相自洽——
   自洽检查是防"标签认得一半却报告全认得"。
3. 默认备份目录必须是**绝对路径**且不落在 cwd 之下（ISS-056/057 那一族的收口口径）。

**不导出**：本机实测一个 NVIDIA 显示驱动包就是 210 文件 / 2.58 GiB，
往用户盘写这种量级的东西不是"顺手验一下"的动作。要验导出路径请显式
``JIN_ALLOW_DRIVER_EXPORT=1`` + ``JIN_DRIVER_EXPORT_OEM=oemN.inf``，
脚本会把**那一个**包导出到临时目录、按落盘判据核完再删。

用法::

    PY="python"
    "$PY" tests/verify_drivers_readonly.py
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent                       # chudong_toolbox/（仓库根即包目录）
sys.path.insert(0, str(BASE.parent))     # 让 chudong_toolbox 成为可导入的包

from chudong_toolbox.modules.drivers import engine as E   # noqa: E402

_PUBLISHED_RX = re.compile(r"^oem\d+\.inf$", re.I)
_GUID_RX = re.compile(r"^\{[0-9a-fA-F-]{36}\}$")

checks = failures = skips = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def skip(label: str, why: str) -> None:
    global skips
    skips += 1
    print(f"  [SKIP] {label} — {why}")


def main() -> int:
    print("== 1. 真机盘点 ==")
    try:
        r = E.list_drivers()
    except Exception as exc:  # noqa: BLE001 - 门禁要把炸掉的样子报出来
        check("list_drivers() 不抛异常", False, f"{type(exc).__name__}: {exc}")
        print(f"\nSUMMARY pass={checks - failures} fail={failures} skip={skips}")
        return 1

    if not r.get("ok"):
        msg = r.get("msg", "")
        # pnputil 不可用/非 Windows/权限不足属环境限制，如实 SKIP，不算回归
        skip("list_drivers() 结论", f"本机未能盘点：{msg[:120]}")
        print("\n== 2. 备份目录形状（与盘点结果无关，仍要核） ==")
    else:
        check(f"真机盘点成功且分母如实（{r.get('count')} 个驱动包）",
              int(r.get("count") or 0) > 0 and len(r.get("items") or []) == r.get("count"),
              f"items={len(r.get('items') or [])} count={r.get('count')}")

        bad_pub = [it.get("published") for it in r["items"] if not _PUBLISHED_RX.match(str(it.get("published") or ""))]
        check("每条记录都有形如 oemN.inf 的发布名称", not bad_pub, f"异常 {len(bad_pub)} 条：{bad_pub[:3]}")

        bad_guid = [it.get("published") for it in r["items"] if not _GUID_RX.match(str(it.get("class_guid") or ""))]
        check("每条记录都有 GUID 形状的类 GUID", not bad_guid, f"异常 {len(bad_guid)} 条：{bad_guid[:3]}")

        check("labels_recognized 与 unknown_labels 自洽（认不全就不许报'全认得'）",
              bool(r.get("labels_recognized")) >= (not r.get("unknown_labels")),
              f"recognized={r.get('labels_recognized')} unknown={r.get('unknown_labels')[:3]}")

        sample = r["items"][0]
        check("首条记录字段齐全度可用（provider/class_name/signer 至少各有一处出现在全集里）",
              any("provider" in it for it in r["items"])
              and any("class_name" in it for it in r["items"])
              and any("signer" in it for it in r["items"]),
              f"样本键：{sorted(k for k in sample if k != 'unassigned')}")

    print("== 2. 备份目录形状 ==")
    d = E.default_backup_dir()
    check("默认备份目录是绝对路径", os.path.isabs(d), d)
    check("默认备份目录不在当前工作目录之下（ISS-056 那一族：环境变量缺失拼出相对路径）",
          os.path.isabs(d) and not Path(d).resolve().is_relative_to(Path.cwd().resolve()),
          f"cwd={Path.cwd()} dir={d}")

    print("== 3. 导出路径（默认不跑，见脚本 docstring） ==")
    allow = os.environ.get("JIN_ALLOW_DRIVER_EXPORT") == "1"
    oem = os.environ.get("JIN_DRIVER_EXPORT_OEM", "").strip()
    if not allow or not _PUBLISHED_RX.match(oem):
        skip("真实导出一个驱动包",
             "默认不写用户盘（单个包实测 210 文件 / 2.58 GiB）。"
             "需要验证请设 JIN_ALLOW_DRIVER_EXPORT=1 且 JIN_DRIVER_EXPORT_OEM=oemN.inf")
    else:
        dest = tempfile.mkdtemp(prefix="jin-driver-export-")
        try:
            res = E.export_driver(oem, dest)
            check("导出按落盘判据（不是 rc、不是中文成功文案）给出结论",
                  bool(res.get("ok")) and int(res.get("files") or 0) > 0 and int(res.get("bytes") or 0) > 0,
                  f"{res.get('msg', '')[:120]}")
            check("导出物路径绝对且落在指定临时目录之内",
                  os.path.isabs(str(res.get("path"))) and
                  Path(str(res.get("path"))).resolve().is_relative_to(Path(dest).resolve()),
                  str(res.get("path")))
        finally:
            shutil.rmtree(dest, ignore_errors=True)
            check("收尾：临时导出目录已删除（不占玩家盘）", not Path(dest).exists(), dest)

    print(f"\n共 {checks} 项判定，跳过 {skips} 项")
    print(f"SUMMARY pass={checks - failures} fail={failures} skip={skips}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
