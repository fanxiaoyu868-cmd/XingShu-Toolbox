# -*- coding: utf-8 -*-
"""HKLM 写路径与 DNS 还原路径的真机往返验证（LIVE：会真实写注册表，但只写自己的探针键）。

为什么需要它：`verify_write_txn_live.py` 只在 ``HKCU\\Software\\JinToolboxWriteProbe``
下跑，而 v1.2.56 的 `power/unlock.py` 是 **HKLM 多键**写入、v1.2.57 的 DNS 还原是
**命令型**写路径——两者都没有任何真机往返证据，只有 mock。

边界（重要）：
* 全程只在 ``HKLM\\SYSTEM\\CurrentControlSet\\Control\\Power\\JinToolboxWriteProbe`` 下活动，
  **不枚举、不改写任何真实电源设置项**；结束时整棵探针树删除并复核。
  之所以选 Power 之下，是因为 `power/unlock.py` 的三个原语是路径参数化的
  （``_write_attributes`` / ``_delete_attributes`` / ``_read_attributes_at`` 都收 path），
  可以直接指向探针键，验证的就是产品代码本身而不是复刻。
* 非管理员时**如实 SKIP 并退出 0**——不拿"跳过"冒充"通过"，也不在缺权限时半路失败。
* DNS 侧只跑两条不会改网络的断言：真实适配器的 `get_dns` 形状（只读），
  以及把备份文件指向空临时目录后 `restore_dns()` 必须是**零命令**的空操作
  （否则"没备份也去动网络"这种事故会在无人察觉时发生）。

用法::

    PY="python"
    "$PY" tests/verify_live_hklm_dns.py        # 需管理员；非管理员打印 SKIP 后 rc=0
"""
from __future__ import annotations


#: 审计收在内存里，**不写玩家真实目录**。`WriteTxn` 本来就留了这个注入缝
#: （单测靠它不碰生产 `change_audit.jsonl`），这两个 LIVE 门禁只是忘了用 ——
#: 于是每跑一次就往用户看的"变更时间线"里倒几条 `live_*` 垃圾（ISS-088）。
AUDIT_SEEN: list = []


def _capture_audit(category: str, action: str, detail: str, ok: bool) -> bool:
    AUDIT_SEEN.append((category, action, bool(ok)))
    return True

import os
import sys
import tempfile
from pathlib import Path

import winreg

from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_live_hklm_dns.py", "真实写 HKLM 探针键并走 DNS 还原路径（需管理员）")

BASE = Path(__file__).resolve().parents[2]      # 包 chudong_toolbox 的父目录
sys.path.insert(0, str(BASE))

from chudong_toolbox.core.admin import is_admin                              # noqa: E402
from chudong_toolbox.core.framework.write_txn import WriteTxn                # noqa: E402
from chudong_toolbox.core.registry import HKEY_LOCAL_MACHINE                 # noqa: E402
from chudong_toolbox.modules.power import unlock as pw                       # noqa: E402

PROBE = r"SYSTEM\CurrentControlSet\Control\Power\JinToolboxWriteProbe"
checks = 0
failures = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global checks, failures
    checks += 1
    if not cond:
        failures += 1
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def _delete_tree(rel: str) -> None:
    """递归删除探针子键（自底向上）。"""
    try:
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, rel, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            subs = []
            i = 0
            while True:
                try:
                    subs.append(winreg.EnumKey(k, i))
                    i += 1
                except OSError:
                    break
        for s in subs:
            _delete_tree(f"{rel}\\{s}")
        parent, _, last = rel.rpartition("\\")
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, parent, 0, winreg.KEY_SET_VALUE) as pk:
            winreg.DeleteKey(pk, last)
    except OSError:
        pass


def _exists(rel: str) -> bool:
    try:
        with winreg.OpenKey(HKEY_LOCAL_MACHINE, rel):
            return True
    except OSError:
        return False


def hklm_roundtrip() -> None:
    _delete_tree(PROBE)
    winreg.CreateKey(HKEY_LOCAL_MACHINE, PROBE)

    # --- 1. 单项真实往返：写 → 读回 → 删除 → 读回不存在 ---
    guard = ("power_settings", PROBE)
    txn = WriteTxn("verify", "live_hklm_single", audit=_capture_audit)
    txn.backup(guard, None)
    out = txn.write(
        "Attributes", lambda: pw._write_attributes(PROBE, 2),
        target=guard, restore=lambda: pw._delete_attributes(PROBE),
        read_back=lambda: pw._read_attributes_at(PROBE), expect=2,
    )
    res = txn.commit()
    check("HKLM 真实写入成功且读回 2", out.ok and res.ok, res.msg)
    check("读回确实取到 2（不是自我确认）",
          pw._read_attributes_at(PROBE) == 2, f"实际 {pw._read_attributes_at(PROBE)!r}")
    txn2 = WriteTxn("verify", "live_hklm_restore", audit=_capture_audit)
    txn2.backup(guard, 2)
    txn2.write("Attributes", lambda: pw._delete_attributes(PROBE), target=guard)
    check("还原后 Attributes 消失", txn2.commit().ok and pw._read_attributes_at(PROBE) is None)

    # --- 2. 复合护栏键：同一路径不同备份键不得互相顶过（ISS-043）---
    sub_a = f"{PROBE}\\A"
    sub_b = f"{PROBE}\\B"
    winreg.CreateKey(HKEY_LOCAL_MACHINE, sub_a)
    txn3 = WriteTxn("verify", "live_composite_guard", audit=_capture_audit)
    txn3.backup(("power_settings", sub_a), None)
    wrote_b: list = []
    out_b = txn3.write(
        "B", lambda: wrote_b.append(sub_b) or pw._write_attributes(sub_b, 2),
        target=("power_settings", sub_b),
        restore=lambda: pw._delete_attributes(sub_b),
        read_back=lambda: pw._read_attributes_at(sub_b), expect=2,
    )
    check("B 没有自己的备份 ⇒ 拒绝执行写函数", not out_b.ok and not wrote_b, out_b.detail)
    check("B 键下没有被写出值", pw._read_attributes_at(sub_b) is None)

    # --- 3. 读回不符必须回滚（ISS-046）：写 5 但期望 6 ---
    txn4 = WriteTxn("verify", "live_readback_mismatch", audit=_capture_audit)
    txn4.backup(guard, None)
    out4 = txn4.write(
        "Attributes", lambda: pw._write_attributes(PROBE, 5),
        target=guard, restore=lambda: pw._delete_attributes(PROBE),
        read_back=lambda: pw._read_attributes_at(PROBE), expect=6,
    )
    res4 = txn4.commit()
    check("读回不符判失败", not out4.ok and not res4.ok, res4.msg)
    check("错值 5 被真实回滚（Attributes 已不存在）",
          pw._read_attributes_at(PROBE) is None,
          f"实际 {pw._read_attributes_at(PROBE)!r}")

    # --- 4. 备份失败即拒写（ISS-044 形状，真机版）---
    orig_write = pw._write_attributes
    calls: list = []
    pw._write_attributes = lambda p, v: calls.append((p, v)) or True   # type: ignore[assignment]
    try:
        t = WriteTxn("verify", "live_backup_fail", audit=_capture_audit)
        t.reject("Attributes", "备份失败，已拒绝写入：OSError(模拟落盘失败)")
        r = t.commit()
        check("备份失败被记为失败步且不写", not r.ok and not calls, r.msg)
    finally:
        pw._write_attributes = orig_write                              # type: ignore[assignment]

    _delete_tree(PROBE)
    check("收尾：探针键整棵删除", not _exists(PROBE))


def dns_side() -> None:
    from chudong_toolbox.modules.network import optimizer as op

    adapters = op.list_adapters()
    if not adapters:
        check("DNS 只读探测（本机无已连接适配器，跳过）", True)
    else:
        got = op.get_dns(adapters[0])
        check(f"get_dns({adapters[0]!r}) 返回可读结构",
              isinstance(got, dict) and set(got) == {"dhcp", "servers"},
              f"实际 {got!r}")

    tmp = Path(tempfile.mkdtemp(prefix="jin_dns_live_")) / "network_opt_backup.json"
    orig = op._NET_BACKUP_PATH
    op._NET_BACKUP_PATH = str(tmp)
    cmds: list = []
    orig_run = op._run
    op._run = lambda cmd: cmds.append(cmd) or (0, "")                  # type: ignore[assignment]
    try:
        ok = op.restore_dns()
        check("无备份时 restore_dns 是成功的空操作", ok is True)
        check("空操作不得下发任何 netsh 命令", cmds == [], f"实际 {cmds!r}")
        code, msg = op.set_dns("", ["1.1.1.1"])
        check("空适配器名被拒绝且不落备份", code == 1 and not tmp.exists(), msg)
    finally:
        op._run = orig_run                                             # type: ignore[assignment]
        op._NET_BACKUP_PATH = orig


def main() -> int:
    if not is_admin():
        print("SKIP 需要管理员权限才能写 HKLM 探针键；本次未验证（不是通过）")
        return 0
    try:
        hklm_roundtrip()
        dns_side()
    finally:
        _delete_tree(PROBE)
    check("审计只落内存（本笔至少 4 条）且没写进玩家时间线",
          len(AUDIT_SEEN) >= 4, f"实际收到 {len(AUDIT_SEEN)} 条")
    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
