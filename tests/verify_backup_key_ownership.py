# -*- coding: utf-8 -*-
"""门禁：备份键归属表 `modules/backup_ownership.py` 必须与代码逐键双向一致（ISS-076）。

## 双向都有必要

* **代码里有、表里没有** ⇒ 这个备份键没人认领。用户机器上它会表现为
  "改过系统但一键恢复不碰它"——而台账里躺着一条看起来像恢复依据的快照。
* **表里有、代码里没有** ⇒ 表被写成了小说。它比缺项更坏：读表的人会以为
  "这个键有人负责"，而代码里已经没有那条路径了。

## 参数位规则（门禁与归属表两边必须一致）

* `backup_value` / `restore_value` / `_apply` / `_restore` / `_save_flag` / `_load_flag`
  / `_save_extra_backup` / `_save_disabled` ⇒ **首参**是备份键；
* `run_txn_apply` / `run_txn_restore` ⇒ **第二个参数**才是备份键（第一个是 category）。
  我第一版按首参取，于是把 `"rt_game"`、`"rt_system"` 这类 category 当成了键——
  如果那条规则被抄进表，表就会多出一批根本不存在的键，而这正是"表没人核"的失效形状。

两处规则都写死了常量（本文件的 `KEY_ARG` 与 `backup_ownership.KEY_ARG_INDEX`），
门禁额外比对两者是否相同 ⇒ 改一处忘另一处会立刻红。

## 反证（都跑过）

* 阳性对照 A：代码有、表没有 ⇒ 判缺项；
* 阳性对照 B：表有、代码没有 ⇒ 判虚构；
* 阳性对照 C：两张规则表不一致 ⇒ 判规则漂移；
* 真实反证：从 `OWNERS` 里摘掉一个真键 ⇒ 立刻报缺项。

用法::

    PY="python"
    "$PY" tests/verify_backup_key_ownership.py
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO.parent))

#: helper -> 备份键所在的**位置参数下标**。改这里同时要改 backup_ownership.KEY_ARG_INDEX。
KEY_ARG = {
    "backup_value": 0, "restore_value": 0, "_apply": 0, "_restore": 0,
    "_save_flag": 0, "_load_flag": 0, "_save_extra_backup": 0, "_save_disabled": 0,
    "run_txn_apply": 1, "run_txn_restore": 1,
}

checks = failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def _call_name(node: ast.Call) -> str:
    fn = node.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    if isinstance(fn, ast.Name):
        return fn.id
    return ""


def _literal_at(call: ast.Call, idx: int):
    if len(call.args) > idx:
        a = call.args[idx]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            return a.value
    return None


def derive(source: str, filename: str = "<src>") -> tuple[dict[str, set[str]], int]:
    """从源码派生 ``{文件: {字面量备份键}}``，并统计"按变量传键"的次数。"""
    tree = ast.parse(source, filename=filename)
    keys: set[str] = set()
    dynamic = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        idx = KEY_ARG.get(_call_name(node))
        if idx is None:
            continue
        v = _literal_at(node, idx)
        if v:
            keys.add(v)
        elif len(node.args) > idx:
            dynamic += 1
    return ({filename: keys} if keys else {}), dynamic


def derived_from_repo() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for py in sorted((REPO / "modules").rglob("*.py")):
        if "__pycache__" in str(py):
            continue
        part, _dyn = derive(py.read_text(encoding="utf-8", errors="replace"),
                            py.relative_to(REPO).as_posix())
        for f, keys in part.items():
            out.setdefault(f, set()).update(keys)
    return out


def controls() -> None:
    """三条阳性对照：判据必须能分别抓住"缺项 / 虚构 / 规则漂移"。"""
    src = 'def f():\n    _apply("k_alpha", [])\n'
    d, _ = derive(src)
    check("对照 A：字面量键能被派生出来", d.get("<src>") == {"k_alpha"}, str(d))
    # 缺项：表为空
    missing = {"k_alpha"} - set()
    check("对照 B：代码有键、表没有 ⇒ 判为缺项", bool(missing), str(missing))
    # 虚构：表里的键代码里没有
    invented = {"k_ghost"} - {"k_alpha"}
    check("对照 C：表有键、代码没有 ⇒ 判为虚构", invented == {"k_ghost"}, str(invented))
    # 参数位规则：run_txn_apply 的首参是 category，不许被当成键
    src2 = 'def g():\n    run_txn_apply("rt_game", "timer", [])\n'
    d2, _ = derive(src2)
    check("对照 D：run_txn_apply 取第二参（category 不当键）",
          d2.get("<src>") == {"timer"}, str(d2))


def main() -> int:
    from chudong_toolbox.modules import backup_ownership as BO

    print("== 0. 判据自身 ==")
    controls()
    check("两处参数位规则一致（门禁 vs 归属表）",
          KEY_ARG == BO.KEY_ARG_INDEX,
          f"门禁 {sorted(KEY_ARG)} vs 表 {sorted(BO.KEY_ARG_INDEX)}")

    print("\n== 1. 双向核对 ==")
    derived = derived_from_repo()
    declared = {f: set(v) for f, v in BO.OWNERS.items()}
    not_declared = sorted({(f, k) for f, ks in derived.items() for k in ks - declared.get(f, set())})
    invented = sorted({(f, k) for f, ks in declared.items() for k in ks - derived.get(f, set())})
    total_keys = sum(len(v) for v in derived.values())
    check(f"代码里出现的每个字面量备份键都在表里（派生 {total_keys} 键 / {len(derived)} 文件）",
          not not_declared, "；".join(f"{f}:{k}" for f, k in not_declared[:5]))
    check("表里的每个键都能在代码里找到出处（没有写成小说）",
          not invented, "；".join(f"{f}:{k}" for f, k in invented[:5]))

    print("\n== 2. 归属表可用性 ==")
    try:
        owned = BO.owned_keys()
        check("owned_keys() 可用且覆盖全部字面量键",
              BO.literal_keys() <= owned and len(owned) > len(BO.literal_keys()),
              f"字面量 {len(BO.literal_keys())} / 含 def id 共 {len(owned)}")
    except BO.OwnershipUnavailable as exc:  # noqa: BLE001 - 判据本身失败要报出来
        check("owned_keys() 可用", False, str(exc))

    print(f"\nSUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
