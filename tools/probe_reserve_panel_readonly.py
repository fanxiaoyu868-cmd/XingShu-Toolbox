# -*- coding: utf-8 -*-
"""保留域只读路径的**真数据**探针（v1.2.94 接线时补的一层，之后常驻可复跑）。

为什么面板判据之外还要这个
------------------------
`tests/test_corex_panel.py::TestReservedDomain` 那 13 条用的是假执行器（`_FakeReserve`）。
假执行器证明"面板把参数照那样传下去"，它证明不了三件事：

1. 真 `reserve.preview` 在这台机器的**真进程表**上跑不跑通（会不会全撞
   `unknown_current`、会不会因拓扑口径对不上而整条拒绝 —— 那在假数据上是绿）；
2. **PROTECTED 硬闸在真数据上挡没挡住系统进程**（名单传错在假数据上看不出来）；
3. 这条预览路径**是否真的一步都不写**（预览若偷偷写亲和性，用户点一下就把机器改了）。

所以这里跑真东西：真 `QApplication` + 真 `CorexPanel` + 真 `planner` + 真 `reserve`
+ 真进程枚举，只走读侧；同时把**所有写口换成"一调用就抛"**：
`engine._write_affinity` / `engine.apply` / `engine.apply_compiled` /
`reserve.apply_reserved` / `reserve.restore_reserved` / `reserve._save` /
`threads.pin_main_thread`。探针结束时"写口调用 0 次"就是结论本身，不是附带说明。

⚠ 平台插件前提（同 `tools/walk_pages.py`）：本机 `offscreen` 的 `QFontDatabase.families()`
返回**空**，量出来的几何与文字全是替身 ⇒ 要看真界面请用 `QT_QPA_PLATFORM=windows`。
本探针不量几何（几何归 `verify_ui_geometry`），它量的是数据与接线，所以两个平台都能跑，
但开头会打 `fonts=<族数>` 自证用的是哪一套。

⚠ 退出码一律经 :func:`_finish` 走 `os._exit`：离屏 Qt 在拆除阶段会 `0xC0000409`
fast-fail（ISS-151），把真实退出码盖成"像崩了"。

用法::

    PY="python"
    "$PY" tools/probe_reserve_panel_readonly.py
    QT_QPA_PLATFORM=windows "$PY" tools/probe_reserve_panel_readonly.py   # 连字体一起真

退出码：0 = 全部判定通过且零写入；1 = 有判定没过或出现了写入调用；
2 = 探测器自证失败（本机一个可编译成"真子集"的方案都没有 ⇒ 本次扫描不可信）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent            # chudong_toolbox/
sys.path.insert(0, str(REPO.parent))                      # 让 chudong_toolbox 可导入

#: 写口清单：任何一个被调用都意味着"只读路径偷偷写了"。
#: 名字必须与产品代码里的真实符号逐字一致，取不到就当自证失败（退出码 2），
#: 因为"桩没装上"和"确实没写"在结果里长得一模一样 —— 这正是门禁假绿的形状。
WRITE_SURFACES = [
    ("engine", "_write_affinity"),
    ("engine", "apply"),
    ("engine", "apply_compiled"),
    ("reserve", "apply_reserved"),
    ("reserve", "restore_reserved"),
    ("reserve", "_save"),
    ("threads", "pin_main_thread"),
]

_pass = 0
_fail = 0
_write_calls: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global _pass, _fail
    if cond:
        _pass += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        _fail += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def _boom(what: str):
    def inner(*_a, **_kw):
        _write_calls.append(what)
        raise AssertionError(f"只读探针里出现了写入调用：{what}")
    return inner


def _finish(code: int) -> "NoReturn":  # noqa: F821 - 只做标注，不引 typing 成本
    print(f"SUMMARY pass={_pass} fail={_fail} write_calls={len(_write_calls)}")
    sys.stdout.flush()
    os._exit(code)


def main() -> int:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase

    import chudong_toolbox.modules.corex.panel as cp
    from chudong_toolbox.modules.sched import engine, enforce, planner, reserve, threads

    app = QApplication([])
    fonts = len(QFontDatabase.families())
    print(f"平台 {os.environ.get('QT_QPA_PLATFORM', '(默认)')} fonts={fonts}"
          f"{'  ← offscreen 字体库为空，本次读数不含字形量测' if fonts == 0 else ''}")

    # ① 装桩：取不到真实符号就自证失败，别把"桩没装上"演成"没写入"
    missing = [(m, n) for m, n in WRITE_SURFACES if not hasattr(
        {'engine': engine, 'reserve': reserve, 'threads': threads}[m], n)]
    if missing:
        print(f"  [X] 自证失败：写口清单里有产品代码不存在的名字 {missing}"
              f" -> 分不清『没写』与『桩没装上』，本次扫描不可信")
        return 2
    originals = {(m, n): getattr({'engine': engine, 'reserve': reserve,
                                  'threads': threads}[m], n)
                 for m, n in WRITE_SURFACES}
    for (m, n) in WRITE_SURFACES:
        setattr({'engine': engine, 'reserve': reserve, 'threads': threads}[m],
                n, _boom(f"{m}.{n}"))

    # ② run_task 换成同步执行：只改执行时机，被测函数本体一行没动
    def sync_run(target, on_ok, *a, **kw):
        kw.pop("on_err", None)
        on_ok(target(*a, **kw))
        return None
    real_run = cp.run_task
    cp.run_task = sync_run

    try:
        panel = cp.CorexPanel()
        check("面板构造期间零写入", not _write_calls, str(_write_calls))

        universe = {int(t["logical"]) for t in engine.cpu_threads()}
        if not universe:
            print("  [X] 自证失败：读不到本机逻辑处理器拓扑 -> 没有可判定的对象")
            return 2

        # ③ 方案下拉里挑一个能编译成**真子集**的（全核那份必然被"覆盖全集"拒绝，
        #    拿它当被测面会让断言恒真）
        picked = None
        for idx in range(panel._target.count()):
            name = str(panel._target.itemData(idx) or "")
            r = planner.plan(name=name)
            got = [int(n) for n in (r.get("logicals") or [])]
            if r.get("ok") and got and set(got) < universe:
                picked = (idx, name, got)
                break
        if picked is None:
            print(f"  [X] 自证失败：{panel._target.count()} 个方案里没有一份编译成拓扑真子集"
                  f" -> 本探针在这台机器上没有可判定的输入")
            return 2
        idx, name, got = picked
        check("有一份方案编译出拓扑的真子集", True,
              f"选中 [{panel._target.itemText(idx)}] → {len(got)} 个核，本机 {len(universe)} 个")

        # ④ 走**用户那条路径**：选方案 → 预览编译 → 预览保留域
        panel._target.setCurrentIndex(idx)
        panel._on_preview()
        plan = panel._plan
        check("预览编译给出可用产物", bool(plan.get("ok")), str(plan.get("msg", ""))[:70])
        check("产物核与挑中的那份逐字一致",
              [int(n) for n in (plan.get("logicals") or [])] == got, str(plan.get("logicals")))

        panel._on_reserve_preview()
        rp = panel._reserve_plan
        check("面板把计划存进 `_reserve_plan`（施加时只认这一份）",
              isinstance(rp, dict) and bool(rp), f"键 {sorted(rp)}")
        check("保留的核 == 编译产物那份（界面不另算第二遍）",
              list(rp.get("reserved") or []) == got, f"{rp.get('reserved')} vs {got}")
        planned = list(rp.get("planned") or [])
        refused = list(rp.get("refused") or [])
        guarded = list(rp.get("skipped_protected") or [])
        check("真执行器在真进程表上跑通", bool(rp.get("ok")), str(rp.get("msg", ""))[:80])
        print(f"      分母：候选 {len(planned) + len(refused)} 个进程 = 会改写 {len(planned)}"
              f" + 跳过 {len(refused)}；PROTECTED 挡掉 {len(guarded)}")
        check("候选非空（空 = 枚举没跑通，绿灯无意义）",
              len(planned) + len(refused) > 0, f"{len(planned) + len(refused)} 个")
        check("PROTECTED 硬闸在真数据上挡住了进程", len(guarded) > 0,
              f"{len(guarded)} 个，样本 {[str(g.get('name')) for g in guarded[:5]]}")
        protected_low = {str(x).lower() for x in enforce.PROTECTED}
        leak = sorted({str(p.get("name")).lower() for p in planned} & protected_low)
        check("计划里没有保护名单上的进程", not leak, str(leak))
        check("每条计划都带着改动前的真值（回滚有依据）",
              all(p.get("before") for p in planned),
              f"缺 before {sum(1 for p in planned if not p.get('before'))} 条")
        print(f"      跳过原因分布：would_strand "
              f"{sum(1 for p in refused if p.get('code') == 'would_strand')} 个、"
              f"unknown_current {sum(1 for p in refused if p.get('code') == 'unknown_current')} 个")

        text = panel._preview.toPlainText()
        check("预览框追加了「保留域计划」那一段（用户看得见才算接上）",
              "—— 保留域计划 ——" in text, f"框内 {len(text)} 字")
        tail = text.split("—— 保留域计划 ——")[-1]
        check("那一段写的就是这份核", str(got) in tail, repr(tail[:60]))

        # ⑤ 两个写按钮在**没先算计划**的新面板上必须一步都不写
        fresh = cp.CorexPanel()
        admin = cp.is_admin()
        print(f"      is_admin={admin} —— 管理员闸是真开着的，所以下面那条拒绝**只能**"
              f"来自『没先算计划』那道闸（否则两个原因混在一起，绿灯说明不了任何事）")
        fresh._on_reserve_apply()
        refused_by_plan = "预览编译" in str(fresh._status.text())
        check("没先算计划时「施加保留域」不写", not _write_calls, str(_write_calls))
        check("拒绝的理由就是那道计划闸本身（不是碰巧被别的闸挡下）",
              refused_by_plan if admin else True,
              f"状态行 {str(fresh._status.text())[:60]!r}"
              + ("" if admin else "（本机非管理员，本条只核零写入）"))
        fresh._on_reserve_release()
        check("没有在册记录时「解除保留域」不写", not _write_calls, str(_write_calls))
    finally:
        cp.run_task = real_run
        for (m, n), v in originals.items():
            setattr({'engine': engine, 'reserve': reserve, 'threads': threads}[m], n, v)

    check("整条只读路径零写入", not _write_calls, f"写口被调用 {_write_calls}")
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    _finish(main())
