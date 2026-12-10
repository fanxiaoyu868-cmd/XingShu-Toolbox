# -*- coding: utf-8 -*-
"""LIVE 门禁：电源方案「导出 → 删除 → 重建」完整往返（ISS-065 欠的那一段）。

这条脚本补的是什么
------------------
ISS-065 已经把 `powercfg /EXPORT` 的字节行为核过（rc=0 / 有文件 / 缺目录 rc=1），
但**完整往返没有真跑过**——它要在真机上删建电源方案，属 LIVE 级。
于是"原方案被删后从 .pow 重建"这条恢复分支
（`modules/power/powercfg.py::restore_recorded_active()` 里 `alive is False` 那一支）
一直只有 mock 证据。

安全性设计（这是本脚本能存在的前提）
----------------------------------
1. **绝不碰用户原有的方案**。全程只在 `/DUPLICATESCHEME` 出来的临时副本上删建；
   结束时显式切回原激活方案，任何失败路径都走 `finally` 收尾。
2. **不写用户的备份文件**。`ACTIVE_BACKUP_PATH` 只在内存里指到临时 json，
   真实的 `%LOCALAPPDATA%\\烬工具箱\\power_plan_backup.json` 全程不被读也不被写。
3. **两道显式开关**：既要 `run_all --live`（本脚本登记在 `LIVE_SCRIPTS`，`--all` 不碰它），
   又要环境变量 ``JIN_ALLOW_POW_ROUNDTRIP=1``。少一个就 SKIP，不猜用户意图。
4. **收尾后逐条比对初始状态**：激活 GUID 与方案清单（排序后）必须与开始前完全一致，
   不一致就报红——这是"没把玩家机器改坏"的唯一硬证据。

两条用残骸换来的事实（写死在这里免得再猜）
------------------------------------------
* 删除方案的开关是 **`/DELETE`**——依据是 `powercfg /?` 自己那行
  `/DELETE, /D  删除电源方案。`。第一版写 `/DELETE-SCHEME`、第二版写 `/DELETESCHEME`，
  两次都 rc=1「参数无效」⇒ 要删的删不掉，**残骸真的留在了玩家机器上**（实测方案数 6→7）。
  复制方案确实是 `/DUPLICATESCHEME`，**两者不同族：类比推理在这里是错的**。
* 新方案的 GUID **不靠解析返回文案**：msg 里的 GUID 是截断的（`3a115ece…`），
  拿它去收尾等于没收尾。这里改用"调用前后方案列表求差集"，
  差集就是本次真正造出来的东西——顺带还能抓到"报告成功却没造出任何东西"那种形状。

激活这一步在本机的定性
----------------------
本机存在组策略覆盖：`/SETACTIVE` 对新导入的方案回
「对于此电源方案或电源设置，存在多个组策略覆盖设置。」（rc=1，与 ISS-066 记的同一限制）
⇒ 只要 powercfg 带回了**非空原因**，这一步记 **SKIP（环境受限）**而不是 FAIL；
但失败却**报不出原因**属代码缺陷（正是 ISS-074 修的那一层），记 FAIL。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_pow_roundtrip_live.py", "真实导出/删除/重建电源方案（powercfg 写盘）")

BASE = HERE.parent
sys.path.insert(0, str(BASE.parent))

from chudong_toolbox.modules.power import powercfg as pc   # noqa: E402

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


def _snapshot() -> tuple[str, list[str]]:
    active = (pc.get_active_guid() or "").lower()
    guids = sorted(str(s.get("guid", "")).lower() for s in pc.list_schemes())
    return active, guids


def _new_guids(before: list[str], after: list[str]) -> list[str]:
    return [g for g in after if g not in before]


def _delete(guid: str):
    """删除方案。开关名从 powercfg 自己的 /? 读来：是 `/DELETE`。"""
    return pc._run(["/DELETE", guid])


def main() -> int:
    if os.environ.get("JIN_ALLOW_POW_ROUNDTRIP") != "1":
        skip("电源方案完整往返", "未设 JIN_ALLOW_POW_ROUNDTRIP=1 —— 本脚本会真实删建电源方案")
        print(f"\nSUMMARY pass=0 fail=0 skip={skips}")
        return 0

    tmpdir = tempfile.mkdtemp(prefix="jin-pow-live-")
    pow_path = os.path.join(tmpdir, "dup.pow")
    backup_path = os.path.join(tmpdir, "power_plan_backup.json")
    created: list[str] = []
    original_active, list_before = _snapshot()

    print("== 0. 初始状态 ==")
    check("读到当前激活方案且方案列表非空", bool(original_active) and len(list_before) > 0,
          f"active={original_active} 方案数={len(list_before)}")
    if not original_active:
        print("SUMMARY pass=0 fail=1（读不到激活方案，不做任何删建）")
        return 1

    try:
        print("== 1. 复制出一个临时方案（不碰原有方案） ==")
        dup_ret = pc.duplicate_scheme(original_active)
        _a, after_dup = _snapshot()
        created += _new_guids(list_before, after_dup)     # 记账用差集，不信返回文案
        check("/DUPLICATESCHEME 确实造出一个新方案",
              bool(dup_ret) and len(created) == 1,
              f"返回={dup_ret} 差集={created}")
        if not created:
            print("SUMMARY fail=1（无法创建临时方案，后续步骤跳过）")
            return 1
        dup = created[0]

        print("== 2. 导出成 .pow ==")
        ok_exp = pc.export_scheme(dup, pow_path)
        size = os.path.getsize(pow_path) if os.path.isfile(pow_path) else 0
        check("export_scheme 判据为真且文件非空", ok_exp and size > 0, f"{size} 字节")
        check("导出路径为绝对路径（ISS-056 那一族）", os.path.isabs(pow_path), pow_path)

        print("== 3. 删掉源方案（此刻 .pow 是唯一恢复依据） ==")
        del_rc = _delete(dup)
        check("/DELETE 返回 0", del_rc.returncode == 0,
              f"rc={del_rc.returncode} err={(del_rc.stderr or '').strip()[:100]}")
        check("_scheme_exists 判 False（不是 None『查不了』冒充『已删除』）",
              pc._scheme_exists(dup) is False, str(pc._scheme_exists(dup)))

        print("== 4. 真实恢复分支：restore_recorded_active 从 .pow 重建 ==")
        with open(backup_path, "w", encoding="utf-8") as fh:
            json.dump({"original_active_guid": dup,
                       "original_active_name": "烬工具箱LIVE往返临时方案",
                       "original_pow_path": pow_path}, fh, ensure_ascii=False)
        pc.ACTIVE_BACKUP_PATH = backup_path       # 只改内存里的路径，用户那份不动
        _a, before_import = _snapshot()
        res = pc.restore_recorded_active()
        _a, after_import = _snapshot()
        made = _new_guids(before_import, after_import)
        created += made
        rebuilt = made[0] if made else ""
        msg = str(res.get("msg", ""))
        check("重建真的产出了一个方案（按列表差集，不按文案）", len(made) == 1,
              f"差集={made}")
        if rebuilt:
            check("重建的方案可被枚举到", pc._scheme_exists(rebuilt) is True, rebuilt[:13])

        if res.get("ok"):
            check("重建并激活成功，且激活的正是重建方案",
                  (pc.get_active_guid() or "").lower() == rebuilt.lower(),
                  f"active={pc.get_active_guid()} rebuilt={rebuilt}")
        else:
            # 失败允许，但必须有 powercfg 的原文可报（ISS-074 修的就是"失败无声"那一层）
            if rebuilt and msg.strip():
                skip("激活重建方案",
                     f"本机策略/权限受限，原因已带回：{msg[:160]}")
                kept = False
                if os.path.isfile(backup_path):
                    with open(backup_path, encoding="utf-8") as fh:
                        kept = bool(json.load(fh).get("original_active_guid"))
                check("失败后记录被保留（可重试，不被消费）", kept, "记录仍在磁盘上")
                check("msg 说清 GUID 变了（旧记录不会指向新方案）", "GUID" in msg, msg[:160])
            else:
                check("激活失败却报不出原因（代码缺陷，不是环境限制）", False,
                      f"rebuilt={rebuilt} msg={msg[:200]}")

        print("== 5. 收尾：切回用户原方案 ==")
        back_ok = pc.set_active(original_active, record_original=False)
        check("切回原激活方案成功", back_ok, f"active={pc.get_active_guid()}")
    finally:
        for g in dict.fromkeys(created):          # 任何异常路径都把自己造的删干净
            if pc._scheme_exists(g) is True:
                _delete(g)
        for f in (pow_path, backup_path):
            if os.path.isfile(f):
                os.remove(f)
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass

    print("== 6. 最终状态必须与开始时一致 ==")
    final_active, final_list = _snapshot()
    check("激活方案回到原值", final_active == original_active,
          f"开始={original_active} 结束={final_active}")
    check("方案清单逐条一致（没多出没少掉 = 无残骸）", final_list == list_before,
          f"开始 {len(list_before)} 条 / 结束 {len(final_list)} 条 "
          f"差={sorted(set(final_list) ^ set(list_before))}")
    check("临时目录已清空", not os.path.isdir(tmpdir), tmpdir)

    print(f"\n共 {checks} 项判定 + {skips} 项环境受限")
    print(f"SUMMARY pass={checks - failures} fail={failures} skip={skips}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
