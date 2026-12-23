# -*- coding: utf-8 -*-
"""门禁：无头 CLI 懒导入的模块，必须真的会被 PyInstaller 收进产物（ISS-077）。

## 为什么需要它

`core/framework/cli.py` 里每条命令都是在**函数体内** `from ...modules.X import Y`，
这样 CLI 才不会把 Qt 拖进来（`verify_cli` 死守这条）。但同一个写法让
PyInstaller 的静态分析**看不见这些模块名**：源码态一切正常，冻结版首次执行该命令时
`ModuleNotFoundError` —— 而产物只有在真跑那条命令时才暴露，正是 ISS-042 那一族
（"开发态全绿、打包版启动即炸"）的 CLI 版本。

`build.spec` 已经派生了几组名字，覆盖面是这样的：

* `modules/*/manifest.py` —— 由 `NAV_LAYOUT` 派生（`_manifest_hiddenimports`）
* `modules/**/{panel,engine}.py` —— 由磁盘遍历派生（`_panel_engine_hiddenimports`）
* `modules/capabilities.py` 与一批手写的点路名字

⇒ **不叫 `panel.py` / `engine.py` 的懒导入模块没有任何机制保证被收进来**。
今天新增的 `modules/tweaks/rollback_report.py` 就正好落在这个缝里
（`--rollback-report` 是它的唯一入口）。这条门禁把"有没有人负责收它"变成机器判据。

## 判据

对 `cli.py` 里每一个懒导入目标（解析到真实文件或包）：它必须出现在
「spec 里的字面量名 ∪ manifest 派生名 ∪ panel/engine 派生名」里，否则失败。

派生规则在这里**重新实现了一遍**（不去 exec `build.spec`：那会拉起整个 PyInstaller）。
漂移风险由 `build.spec` 自己的硬校验兜住——它会核对"派生数量与磁盘一致"，
所以两边任一处改名都会有一侧报错，而不是静默漏收。

## 反证（跑过）

* 阳性对照：喂一个不存在的目标名（`chudong_toolbox.modules.__ghost__.engine2`）
  必须被判"未覆盖"；喂 `modules/drivers/engine.py` 必须被判"已覆盖"（派生规则命中）。
* 真实反证：把 `rollback_report` 那行手抄名从 spec 里摘掉 ⇒ 门禁当场报它未覆盖。

用法::

    PY="python"
    "$PY" tests/verify_cli_imports_packaged.py
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent                       # 仓库根即包目录 chudong_toolbox/
PKG_ROOT = "chudong_toolbox"            # 冻结产物内的包名固定为 chudong_toolbox
CLI = REPO / "core" / "framework" / "cli.py"
SPEC = REPO / "build.spec"
REGISTRY = REPO / "core" / "framework" / "registry.py"
MODULES = REPO / "modules"

#: cli.py 自己的包路径（相对导入的基准）。
_CLI_PKG = "chudong_toolbox.core.framework"


def _resolve(level: int, module: str | None, names: list[str]) -> list[str]:
    """把 `from ...modules.x import y` 解析成候选绝对模块名。"""
    parts = _CLI_PKG.split(".")
    up = parts[:len(parts) - (level - 1)] if level > 1 else parts
    base = ".".join(up)
    dotted = f"{base}.{module}" if module else base
    out = [dotted]
    for n in names:
        out.append(f"{dotted}.{n}")       # 子模块（也可能是包里的名字，由磁盘判）
    return out


def _is_type_checking_block(node) -> bool:
    """``if TYPE_CHECKING:`` 守卫块（运行期不执行，不构成打包义务）。"""
    if not isinstance(node, ast.If):
        return False
    t = node.test
    return (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or \
        (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")


def _walk_lazy_imports(tree, pkg_prefix: str) -> set[str]:
    """函数/类体内的懒导入 → 绝对模块名（相对导入按 ``pkg_prefix`` 归一化）。

    ``pkg_prefix`` **不含** ``chudong_toolbox.`` 前缀（level 归一化在相对路径上
    数层，带前缀会拼出双根）。``from x import y`` 会同时产出 ``x`` 与 ``x.y``
    两个候选，由磁盘判真伪。``if TYPE_CHECKING:`` 块内的导入不算——运行期不执行。
    """
    top = {n.lineno for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))}
    guarded: set[int] = set()
    for n in ast.walk(tree):
        if _is_type_checking_block(n):
            for sub in ast.walk(n):
                if hasattr(sub, "lineno"):
                    guarded.add(sub.lineno)
    out: set[str] = set()
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Import, ast.ImportFrom)):
            continue
        if n.lineno in top or n.lineno in guarded:
            continue
        cands: list[str] = []
        if isinstance(n, ast.Import):
            cands = [a.name for a in n.names]
        elif n.level == 0:
            if n.module:
                cands = [n.module] + [f"{n.module}.{a.name}" for a in n.names]
        else:
            parts = pkg_prefix.split(".")
            up = parts[:len(parts) - (n.level - 1)] if n.level > 1 else parts
            base = f"{PKG_ROOT}." + ".".join(up)      # 相对名必须补全包根（否则过不了前缀过滤）
            cands = [base if not n.module else f"{base}.{n.module}"]
            cands += [f"{c}.{a.name}" for c in list(cands) for a in n.names]
        for c in cands:
            if c.startswith(f"{PKG_ROOT}.modules."):
                rel = c.removeprefix(f"{PKG_ROOT}.").replace(".", os.sep)
                if (REPO / (rel + ".py")).is_file() or (REPO / rel / "__init__.py").is_file():
                    out.add(c)
    return out


def _module_py_files():
    return sorted(MODULES.rglob("*.py"))


def lazy_targets() -> list[str]:
    """**全 modules 源码**里函数/类体内的懒导入目标 ∪ runtime_bindings 计算名。

    四期 P4（2026-10-08）把扫描范围从 cli.py 扩到全部面板与引擎：面板里的
    ``from ..tweaks import services``、``from .usecases import panel_view`` 这类
    函数内导入同样依赖打包机制负责——只扫 cli.py 的目标集合是**假全覆盖**
    （本仓实测：扩围后暴露 13 处未覆盖，含第八刀自己引入的 5 个 usecases 引用）。

    cli.py 本体的懒导入在一期分层后收口成 hooks 注册表，字面量搬进了
    `modules/runtime_bindings.py` 的 `_mod("modules.x.y")` 实参——**必须连它一起扫**，
    否则目标集合变空、"全部被覆盖"就成了空判（从没红过的断言与"没测"不可区分）。"""
    found: set[str] = set()
    tree = ast.parse(CLI.read_text(encoding="utf-8"))
    found |= _walk_lazy_imports(tree, _CLI_PKG)
    for py in _module_py_files():
        # ⚠ 不能用 as_posix()：Windows 上它给出 "modules/cleanup"，后续按 "." 切
        # 分的 level 归一化会拿到带斜杠的"一段"（v1.2.77 同族：错误静默传播）。
        rel_pkg = ".".join(py.relative_to(REPO).parts[:-1])
        found |= _walk_lazy_imports(ast.parse(py.read_text(encoding="utf-8")), rel_pkg)
    # runtime_bindings 的登记表：`_mod("modules.x.y")` 的字符串实参就是计算名。
    BINDINGS = REPO / "modules" / "runtime_bindings.py"
    if BINDINGS.is_file():
        btree = ast.parse(BINDINGS.read_text(encoding="utf-8"))
        for node in ast.walk(btree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "_mod" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                found.add(f"{PKG_ROOT}.{node.args[0].value}")
    return sorted(found)


def spec_literals() -> set[str]:
    """build.spec 里出现的全部字符串字面量（手抄 hiddenimports 与派生前缀都在里面）。"""
    tree = ast.parse(SPEC.read_text(encoding="utf-8"))
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str)}


def derived_panel_engine() -> set[str]:
    """复刻 `_panel_engine_hiddenimports`：modules 下所有 panel.py / engine.py。"""
    out = set()
    for py in MODULES.rglob("*.py"):
        if py.name in ("panel.py", "engine.py"):
            rel = py.relative_to(REPO).with_suffix("")
            out.add(PKG_ROOT + "." + ".".join(rel.parts))
    return out


def derived_manifest() -> set[str]:
    """复刻 `_manifest_hiddenimports`：NAV_LAYOUT 里每个页面 id 的 manifest。"""
    tree = ast.parse(REGISTRY.read_text(encoding="utf-8"))
    ids: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "NAV_LAYOUT" for t in targets):
                for _group, page_ids in ast.literal_eval(node.value):
                    ids.extend(page_ids)
    return {f"{PKG_ROOT}.modules.{i}.manifest" for i in ids}


def derived_bindings() -> set[str]:
    """复刻 `build.spec::_bindings_hiddenimports`：runtime_bindings 里 _mod(...) 的计算名。

    一期分层（2026-10-07）后 lifecycle/cli 的模块名搬进了 runtime_bindings 的
    字符串实参，spec 侧已按同一 AST 规则派生 hiddenimports——这里复刻同一条规则，
    让"spec 是否真的负责收集"有机器判据（与 manifest/panel-engine 两组同风格）。
    """
    out: set[str] = set()
    src = REPO / "modules" / "runtime_bindings.py"
    if src.is_file():
        for node in ast.walk(ast.parse(src.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "_mod" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                out.add(f"{PKG_ROOT}.{node.args[0].value}")
    return out


def derived_bundle() -> set[str]:
    """各模块 module_bundle.py 的自声明 —— 单一真源 ``tests/_bundle_source.py``。

    ISS-203：旧实现在这里「复刻」了 spec 的 AST 规则，却用
    ``except ValueError: continue`` **静默跳过**非法声明 —— 三份规则里最松的一份，
    于是「非法前缀 / 不存在的模块 / 非字面量」两边结论可能不一致。现在与 spec、
    ``verify_frozen_bundle.py`` 共用同一实现，非法声明一律 ``SystemExit``。
    """
    import _bundle_source  # noqa: PLC0415  tests/ 同目录，直接可导入

    return set(_bundle_source.bundle_names(MODULES, REPO))


def bundle_dead_entries(targets: set[str]) -> list[str]:
    """bundle 里声明了却没有任何懒导入点引用的名字 = 死条目（声明不许当注释用）。"""
    return sorted(derived_bundle() - targets)


def covered_universe() -> set[str]:
    """被"负责收集"覆盖到的模块名集合（派生名 + spec 里出现过的点路名 + 包前缀）。"""
    universe = (derived_panel_engine() | derived_manifest() | derived_bindings()
                | derived_bundle())
    lits = spec_literals()
    for name in lits:
        if name.startswith(f"{PKG_ROOT}."):
            universe.add(name)
    return universe


def is_covered(target: str, universe: set[str]) -> bool:
    """覆盖 = 目标自己在集合里，或它由某个被收录的东西**必然带上**。

    两条推导都成立而非可选：

    * 父包被收录成整包（`chudong_toolbox.modules.tweaks.rt` 这类显式点路名）⇒ 子模块跟着进；
    * 反过来，导入 `from ...modules.tweaks import rollback_report` 时解释器**一定**要先导入
      `modules.tweaks` 这个包 ⇒ 只要子模块被负责收集，包这一侧就不是漏洞，别报假警。
    """
    if target in universe:
        return True
    parts = target.split(".")
    for i in range(len(parts) - 1, 2, -1):
        pkg = ".".join(parts[:i])
        if pkg in universe and any(u.startswith(pkg + ".") and u != pkg for u in universe):
            return True
    prefix = target + "."
    if any(u.startswith(prefix) for u in universe):
        return True
    return False


def uncrossed(targets, universe) -> list[str]:
    return [t for t in targets if not is_covered(t, universe)]


# --- 阳性对照：判据本身必须有判别力 ------------------------------------------

def _controls() -> tuple[bool, str]:
    universe = derived_panel_engine() | derived_manifest()
    hit = is_covered(f"{PKG_ROOT}.modules.drivers.engine", universe)
    ghost = not is_covered(f"{PKG_ROOT}.modules.__ghost__.thing", universe)
    # 一个"存在但没人收"的形状：随便挑一个非 panel/engine 的业务模块名
    sample = f"{PKG_ROOT}.modules.tweaks.rollback_report"
    sensitive = sample not in (derived_panel_engine() | derived_manifest())
    return (hit and ghost and sensitive,
            f"派生命中={hit} / 幽灵判未覆盖={ghost} / 非 panel·engine 不被派生={sensitive}")


def main() -> int:
    print("== 前提：判据必须有判别力 ==")
    ok, detail = _controls()
    print(f"  [{'PASS' if ok else 'FAIL'}] 阳性对照 — {detail}")
    if not ok:
        print("SUMMARY pass=0 fail=1")
        return 1

    targets = lazy_targets()
    target_set = set(targets)
    print(f"\n== 全 modules 懒导入目标 {len(targets)} 个，逐个核对是否被打包机制负责 ==")
    universe = covered_universe()
    missing = uncrossed(targets, universe)
    shown = 0
    for t in targets:
        if is_covered(t, universe):
            continue
        shown += 1
        if shown <= 40:
            print(f"  [MISS] {t}")
    covered_n = len(targets) - len(missing)
    print(f"\n共 {len(targets)} 个目标：已覆盖 {covered_n}，未覆盖 {len(missing)} 个"
          + "".join(f"\n  - {m}" for m in missing))
    if missing:
        print("⇒ 这些模块在源码里能被调到，但没有任何机制保证它们进产物；"
              "在所在模块的 module_bundle.py 里点名认领（四期 P4 机制），"
              "或按命名规则改名（panel.py/engine.py 自动派生）")

    # bundle 卫生：声明的名字必须真实存在于磁盘，且必须真的有人懒导入它。
    bad_bundle: list[str] = []
    for name in sorted(derived_bundle()):
        rel = name.removeprefix(f"{PKG_ROOT}.").replace(".", os.sep)
        if not ((REPO / (rel + ".py")).is_file() or (REPO / rel / "__init__.py").is_file()):
            bad_bundle.append(f"{name}（磁盘上不存在）")
    dead = bundle_dead_entries(target_set)
    if bad_bundle:
        print(f"\n== module_bundle 卫生：{len(bad_bundle)} 条坏声明 ==")
        for x in bad_bundle:
            print(f"  ✗ {x}")
        missing = list(missing) + bad_bundle
    if dead:
        print(f"\n== module_bundle 死条目（声明了却无人懒导入）{len(dead)} 条 ==")
        for x in dead:
            print(f"  ✗ {x}")
        missing = list(missing) + [f"死条目 {x}" for x in dead]
    print(f"SUMMARY pass={1 if not missing else 0} fail={len(missing) or (0 if not missing else 1)}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
