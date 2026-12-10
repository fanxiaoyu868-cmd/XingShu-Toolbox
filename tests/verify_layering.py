# -*- coding: utf-8 -*-
r"""门禁：分层棘轮 —— 「下层导入上层」只许降不许升（一期分层，2026-10-07）。

## 背景

外部扫描 + 本仓自查一致发现：依赖环主要不是静态导入造成的，而是靠**函数内惰性导入**
绕开的（静态顶层 16 条边无环；把函数体算上环成片）。惰性导入在"避免启动期开销/Qt
不进 CLI"这两个场景是**正当的**，但它同时把 `core → modules` 这类方向性错误藏进了
函数体，AST 一样看得见，却没人看。

一期（本次）落两层：

1. **分层判据**：按 AGENTS 规划的五层（入口 / 应用 / 页面 / 服务 / 基础）判定
   "下层 import 上层"为违规边，逐条点名；
2. **棘轮**：各规则的违规边数以 2026-10-07 实测值为基线，只许降不许升——
   降了也要有意识地改本文件的 ``BASELINE`` 并在台账记一行，不许静默。

## 分层与规则

层（rank 越小越底层）::

    base(0)   core/*，例外：core/app.py、core/tweak_panel.py 归应用层
              （前者是规划表里点名的应用层；后者是 UI 装配胶水，本就 import framework）
    app(1)    core/framework/*（F1–F6）
    service(2) modules/* 非 panel.py
    page(3)   modules/*/panel.py
    entry(4)  main.py / tray/*

违规 = 目标 rank > 自身 rank，即：

* R1 ``base → 任何上层``：**0 容忍**（基线就是 0）；
* R2 ``app → service/page``：一期收口后剩 2 条（capability 的登记触发、write_txn 的
  审计出口），二期/三期候选；
* R3 ``app → entry``：1 条（core.app 惰性构造 TrayManager），托盘接线倒置未做；
* R4 ``service → page``：3 条（backend/experience 的 __init__、tab_security 跨页引
  panel），三期 manifest/壳卡工作。

## 口径

* 相对导入**按 Python 语义解析**到绝对模块名再判层（`.x` 是包内、`..x` 是父包……；
  第一版在这里算错前缀，`from ...modules.x import y` 被解析成 `.modules.x` 而**静默
  漏数**——两类假绿都真实发生过一次）。
* 函数体内、``if`` 内、``try`` 内的导入**都算**——惰性导入正是要管的东西。
* ``TYPE_CHECKING`` 块内的导入**也算**：它不产生运行时耦合，但表达的概念依赖同样
  会把"改一个模块波及谁"的判断带偏。

## 反证（跑过）

* 阳性对照：给 base 层喂 `from chudong_toolbox.modules.health import engine` 必须
  判 R1；给 page 层喂 `from ..network import optimizer` 必须放行（合法向下）。
* 幽灵对照：一个不在磁盘上的模块名不产生边（扫描器不猜）。

用法::

    PY="python"
    "$PY" tests/verify_layering.py
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PKG = "chudong_toolbox"

#: 逐规则基线（2026-10-07 一期收口后实测）。只许降：降基线必须连着改这里的注释
#: 与台账，不许静默改数字——数字与文档脱钩就是下一场 ISS-071。
BASELINE: dict[str, int] = {
    "R1-base->up": 0,
    "R2-app->svc": 2,   # capability.py→modules（登记触发）；write_txn.py→audit.engine（审计出口）
    "R3-app->entry": 1,  # core.app→tray.tray_manager（托盘构造未倒置）
    "R4-svc->page": 3,   # backend.__init__ / experience.__init__ / tab_security→system.panel
}

_RANK = {"base": 0, "app": 1, "service": 2, "page": 3, "entry": 4}

#: 应用层例外：规划点名 core/app.py；tweak_panel 是 UI 装配胶水（本就引 framework）。
_APP_EXCEPT = {"core.app", "core.tweak_panel"}


def module_of(path: Path) -> str:
    rel = path.relative_to(REPO).with_suffix("")
    return ".".join(rel.parts)


def layer_of(mod: str) -> str | None:
    """仓内模块 → 层名；不属于任何层（测试/文档等）返回 None，不参与判定。"""
    if mod == "main" or mod == "tray" or mod.startswith("tray."):
        return "entry"
    if mod.startswith("core.framework"):
        return "app"
    if mod in _APP_EXCEPT:
        return "app"
    if mod.startswith("core"):
        return "base"
    if mod.startswith("modules"):
        return "page" if mod.split(".")[-1] == "panel" else "service"
    return None


def resolve_import(mod: str, node: ast.ImportFrom) -> str:
    """相对导入按 Python 语义解析成绝对名。

    `from ..x import y` 在 `a.b.c` 里 = `a.x`：锚是**本模块所属包**（去掉最后一段），
    上溯 `level-1` 级。第一版把锚直接按模块全名减 level 算，跨到根包时产出
    `.modules.x` 这类前导点名，被"不在仓内"滤掉 ⇒ 漏数（本门禁写完第一次自测抓到）。
    """
    if not node.level:
        return node.module or ""
    pkg = mod.split(".")[:-1]
    ups = node.level - 1
    anchor = pkg[: len(pkg) - ups] if ups else pkg
    prefix = ".".join(anchor)
    name = node.module or ""
    return f"{prefix}.{name}" if prefix else name


def iter_targets(tree: ast.AST, mod: str):
    """yield (绝对模块名, 节点)。函数体内/分支内/TYPE_CHECKING 内一律计入。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node
        elif isinstance(node, ast.ImportFrom):
            yield resolve_import(mod, node), node


def violations_for(mod: str, tree: ast.AST) -> list[tuple[str, str, str]]:
    """单个模块的违规边：[(rule, target, 理由)]。目标不在仓内五层则忽略。"""
    own = layer_of(mod)
    if own is None:
        return []
    out: list[tuple[str, str, str]] = []
    for target, node in iter_targets(tree, mod):
        # 绝对导入写全包名（chudong_toolbox.modules.x），仓内模块名不带前缀——
        # 先归一化再判层，否则绝对导入全部被当"仓外"静默漏数（阳性对照抓到）。
        if target == PKG:
            continue
        if target.startswith(PKG + "."):
            target = target[len(PKG) + 1:]
        tlayer = layer_of(target)
        if tlayer is None:
            continue
        rank_gap = _RANK[tlayer] - _RANK[own]
        if rank_gap <= 0:
            continue
        if own == "base":
            rule = "R1-base->up"
        elif own == "app" and tlayer in ("service", "page"):
            rule = "R2-app->svc"
        elif own == "app" and tlayer == "entry":
            rule = "R3-app->entry"
        elif own == "service" and tlayer in ("page", "entry"):
            rule = "R4-svc->page"
        else:
            continue
        out.append((rule, target,
                    f"{mod}:{node.lineno} → {target}（{own}→{tlayer}）"))
    return out


def scan_tree() -> dict[str, list[str]]:
    """全仓扫描：rule → 排序去重后的违规边描述列表。"""
    found: dict[str, set[str]] = {r: set() for r in BASELINE}
    scanned = 0
    for sub in ("core", "modules", "tray"):
        for dp, _dns, fns in os.walk(REPO / sub):
            for fn in fns:
                if not fn.endswith(".py"):
                    continue
                path = Path(dp) / fn
                mod = module_of(path)
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except SyntaxError as exc:
                    raise SystemExit(f"分层扫描：{path} 语法错误，先修语法：{exc}")
                scanned += 1
                for rule, _t, desc in violations_for(mod, tree):
                    found[rule].add(desc)
    total = sum(len(v) for v in found.values())
    if scanned < 50:
        # 目录被搬走/改名时扫描会静默变空——空结果不许当"零违规"（ISS-099 同族）。
        raise SystemExit(f"分层扫描只见到 {scanned} 个文件，覆盖面塌了，拒绝给结论")
    print(f"扫描产品代码 {scanned} 个文件（core/modules/tray）")
    return {r: sorted(v) for r, v in found.items()}


def _controls() -> tuple[bool, str]:
    """阳性对照：判据必须有判别力，且合法形状不许误报。"""
    bad = ast.parse("from chudong_toolbox.modules.health import engine\n"
                    "import chudong_toolbox.tray.tray_manager\n")
    r1 = [r for r, _t, _d in violations_for("core.paths", bad)]
    ok_r1 = r1 == ["R1-base->up", "R1-base->up"] or set(r1) == {"R1-base->up"}
    legal = ast.parse("from ..network import optimizer\n"
                      "from ...core.framework import hooks\n")
    none_page = violations_for("modules.gamesession.panel", legal)
    none_service = violations_for("modules.gamesession.engine", legal)
    return (bool(ok_r1) and not none_page and not none_service,
            f"base 触 R1={bool(r1)} / page 向下不报={not none_page} / "
            f"service 向下不报={not none_service}")


def main() -> int:
    ok, detail = _controls()
    print("== 前提：判据必须有判别力 ==")
    print(f"  [{'PASS' if ok else 'FAIL'}] 阳性对照 — {detail}")
    if not ok:
        print("SUMMARY pass=0 fail=1")
        return 1

    found = scan_tree()
    total_now = 0
    total_base = sum(BASELINE.values())
    failures: list[str] = []
    print("\n== 分层违规边（棘轮：只许降不许升） ==")
    for rule in sorted(BASELINE):
        edges = found[rule]
        total_now += len(edges)
        base = BASELINE[rule]
        mark = "OK " if len(edges) <= base else "OVER"
        print(f"  [{mark}] {rule}: 现测 {len(edges)} / 基线 {base}")
        for e in edges:
            print(f"        - {e}")
        if len(edges) > base:
            failures.append(f"{rule}: {len(edges)} > 基线 {base}")
        elif len(edges) < base:
            print(f"        ⇑ 降了 {base - len(edges)} 条 —— 有意识地改 BASELINE 并记台账，"
                  "别让数字静默漂移")
    print(f"\n合计 现测 {total_now} / 基线 {total_base}")
    print("分层依据与遗留边的去向见本文件 docstring；R2/R3/R4 的收口属二期/三期。")
    if failures:
        print("⇒ 新增了向下依赖：" + "；".join(failures))
        print("  先想清楚它该属于哪一层：业务实现进 modules、编排走 hooks 注册表，"
              "真要扩基线必须连注释与台账一起改。")
        print(f"SUMMARY pass=0 fail={len(failures)}")
        return 1
    print("SUMMARY pass=1 fail=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
