"""F2 事务层的真机往返验证（写真实 HKCU 探针键，不触碰任何用户业务设置）。

单测里的 WriteTxn 全程用 mock，只能证明"控制流对"，证明不了"读回校验真的在查注册表、
回滚真的把值改回去了"。本脚本用仓库既有的探针键
``HKCU\\Software\\JinToolboxWriteProbe``（与 `verify_write_paths.py` 同一约定，写后即删）
跑三条真实路径：

1. 正常写入 → 读回一致 → 还原为"原本不存在"；
2. 三项批量写入，人为让第 3 项失败 → 前两项必须被回滚掉；
3. 缺备份时**拒绝执行写入函数**（结构性护栏在真机上同样生效）；
4. 写入成功但读回不符（ISS-046）→ 那一步的错值同样必须被真实回滚。

零用户配置改动：只在自己的探针键下活动，结束时整键删除。
"""
from __future__ import annotations


#: 审计收在内存里，**不写玩家真实目录**。`WriteTxn` 本来就留了这个注入缝
#: （单测靠它不碰生产 `change_audit.jsonl`），这两个 LIVE 门禁只是忘了用 ——
#: 于是每跑一次就往用户看的"变更时间线"里倒几条 `live_*` 垃圾（ISS-088）。
AUDIT_SEEN: list = []


def _capture_audit(category: str, action: str, detail: str, ok: bool) -> bool:
    AUDIT_SEEN.append((category, action, bool(ok)))
    return True

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]      # 包 chudong_toolbox 的父目录
sys.path.insert(0, str(BASE))

import winreg  # noqa: E402

from chudong_toolbox.core.framework.write_txn import WriteTxn  # noqa: E402
from chudong_toolbox.core.registry import HKEY_CURRENT_USER, read_value, write_value  # noqa: E402

PROBE_SUBKEY = r"Software\JinToolboxWriteProbe"
failures = 0
checks = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global failures, checks
    checks += 1
    if not cond:
        failures += 1
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def probe(name: str):
    return read_value(HKEY_CURRENT_USER, PROBE_SUBKEY, name, None)


def drop_probe_key() -> None:
    try:
        with winreg.OpenKey(HKEY_CURRENT_USER, r"Software") as parent:
            for name in list(_subkeys(parent, "JinToolboxWriteProbe")):
                winreg.DeleteKey(parent, rf"JinToolboxWriteProbe\{name}")
            winreg.DeleteKey(parent, "JinToolboxWriteProbe")
    except OSError:
        pass


def _subkeys(parent, sub):
    try:
        k = winreg.OpenKey(parent, sub)
    except OSError:
        return
    with k:
        i = 0
        while True:
            try:
                yield winreg.EnumKey(k, i)
                i += 1
            except OSError:
                return


def main() -> int:
    drop_probe_key()          # 清掉上次异常退场的残留，保证"原本不存在"前提成立

    # --- 1. 单项真实往返 ---
    txn = WriteTxn("verify", "live_single", audit=_capture_audit)
    txn.backup("v1", None)
    out = txn.write(
        "v1", lambda: write_value(HKEY_CURRENT_USER, PROBE_SUBKEY, "v1", 7, winreg.REG_DWORD),
        target="v1",
        restore=lambda: _delete_value("v1"),
        read_back=lambda: probe("v1"), expect=7,
    )
    res = txn.commit()
    check("真实写入成功且读回一致", out.ok and res.ok, res.msg)
    check("读回确实取到 7（不是自我确认）", probe("v1") == 7, f"实际 {probe('v1')!r}")
    txn2 = WriteTxn("verify", "live_single_restore", audit=_capture_audit)
    txn2.backup("v1", None)
    txn2.write("v1", lambda: _delete_value("v1"), target="v1")
    check("还原后探针值消失", txn2.commit().ok and probe("v1") is None)

    # --- 2. 三项批量，第 3 项失败 → 前两项必须回滚 ---
    def boom(*a, **k):
        return False

    txn3 = WriteTxn("verify", "live_partial_rollback", audit=_capture_audit)
    for i, name in enumerate(("a", "b", "c")):
        txn3.backup(name, None)
        txn3.write(
            name,
            (lambda n: lambda: write_value(HKEY_CURRENT_USER, PROBE_SUBKEY, n,
                                           11 + i, winreg.REG_DWORD))(name)
            if name != "c" else boom,
            target=name,
            restore=lambda n=name: _delete_value(n),
            read_back=lambda n=name: probe(n),
            expect=11 + i if name != "c" else 99,
        )
    res3 = txn3.commit()
    check("第 3 项失败使整体判失败", not res3.ok, res3.msg)
    check("失败项不计入 applied", res3.applied == 2, f"applied={res3.applied}")
    check("前两项已被真实回滚（探针键里查不到）",
          probe("a") is None and probe("b") is None,
          f"a={probe('a')!r} b={probe('b')!r}")
    check("回滚计数为 2", res3.rolled_back == 2, f"rolled_back={res3.rolled_back}")

    # --- 3. 缺备份时拒绝写入（真机上同样拦得住）---
    wrote = []
    txn4 = WriteTxn("verify", "live_no_backup_guard", audit=_capture_audit)
    out4 = txn4.write("z", lambda: wrote.append(1) or True)
    check("未备份即拒绝执行写函数", (not out4.ok) and not wrote, out4.detail)
    check("探针键下没有 z", probe("z") is None)

    # --- 4. 写成功了但读回不符（ISS-046）⇒ 那一步同样必须被真实回滚 ---
    # 期望 6 而真实写进 5：系统被动过、且停在"既非目标值也非原值"的第三态。
    # F2 早期版本把这类失败当"什么都没发生"，不回滚 ⇒ 错值永久留下。
    txn5 = WriteTxn("verify", "live_readback_mismatch", audit=_capture_audit)
    txn5.backup("m", None)
    out5 = txn5.write(
        "m", lambda: write_value(HKEY_CURRENT_USER, PROBE_SUBKEY, "m", 5, winreg.REG_DWORD),
        target="m", restore=lambda: _delete_value("m"),
        read_back=lambda: probe("m"), expect=6,
    )
    res5 = txn5.commit()
    check("读回不符判整体失败", (not out5.ok) and not res5.ok, res5.msg)
    check("读回不符不计入 applied", res5.applied == 0, f"applied={res5.applied}")
    check("错值已被真实回滚（探针里查不到 m）", probe("m") is None, f"m={probe('m')!r}")

    drop_probe_key()
    check("收尾：探针键已整键删除",
          read_value(HKEY_CURRENT_USER, r"Software", "JinToolboxWriteProbe", None) is None
          and _probe_key_gone())
    check("审计只落内存（本笔至少 4 条）且没写进玩家时间线",
          len(AUDIT_SEEN) >= 4, f"实际收到 {len(AUDIT_SEEN)} 条")
    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


def _delete_value(name: str) -> bool:
    try:
        with winreg.OpenKey(HKEY_CURRENT_USER, PROBE_SUBKEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
        return True
    except OSError:
        return True          # 本就不存在 = 已是目标状态


def _probe_key_gone() -> bool:
    try:
        winreg.OpenKey(HKEY_CURRENT_USER, PROBE_SUBKEY)
    except OSError:
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
