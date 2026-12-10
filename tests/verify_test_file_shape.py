# -*- coding: utf-8 -*-
r"""门禁：测试文件本身的"形状"必须让测试真的跑起来（2026-10-04，ISS-072）。

起因不是产品代码，而是 `tests/test_effect_contrast.py` 这一个文件里同时存在
四个"看着有测试、实际没在测"的形状。它们是在我修 ISS-069 时**顺脚直跑该文件**
才暴露的——套件里它们是绿的，套件外它们要么不执行、要么依赖机器：

1. **同一文件里顶层类名重复**：Python 里后定义的 `class TestX` 直接**遮蔽**前一份，
   前一份的 `test_*` 方法**一条都不会被收集**（实测少 2 条），而 `Ran N tests` 里
   那个 N 看着完全正常——分母被悄悄改小，没人会发现。
2. **文件中部有 `if __name__ == "__main__": unittest.main()`**：多路 AI 各自往文件
   尾巴追加类时，容易把上一批的收尾块留在中间。`unittest.main()` 会 `sys.exit`，
   于是**直跑该文件只执行第一个块之前的类**——`test_effect_contrast.py` 的 HEAD 版本
   实测有 **9 个块**（第 209/249/324/354/384/424/486/577/610 行），文件里 48 条测试
   **直跑只执行 20 条，28 条静默不跑**。
   发现阶段（discovery）不受影响，所以只有"单跑一个文件定位问题"这条常用路径会静默缩水。
3. **`mock.patch.object(mod, "名字", ..., create=True)` 打的是不存在的属性**：
   `create=True` 把"这个模块根本没有这个名字"咽掉了。本仓真实形状是
   `_do_plan()` 内部 `from ..power.powercfg import list_schemes`（**函数内局部导入**），
   打在 `engine` 上等于什么都没换 ⇒ 测试改读**真机 powercfg**：中文 Windows 上有
   「平衡」就绿，换台机器/换语言就红。这类"绿着但没测"比红更贵。
4. **`sys.path.insert(0, "tools")` 这类相对 cwd 的路径**：从仓库根跑绿、从父目录跑红
   （实测如此）。测试的可复现性不该取决于调用者在哪个目录敲命令。

五条都是**零容忍**（当前实测均为 0），所以不设 allowlist——一旦开了口子，
第 3 条那种"顺手加个 create=True"就会回来。规则全部走 AST，不做裸子串匹配
（本项目已被"用子串猜语义"绊倒四次，见 ISS-058/061 的复盘）。

5. **解析期警告**（非法转义等）：3.13 只是 SyntaxWarning，**3.15 起是 SyntaxError**，
   届时整个文件一条测试都不收集，而 `Ran N tests` 只会少一截、不会有人报错——
   与第 1 条同族。本条是补出来的：`tests/test_paths.py:128` 的 `\J` 在这里
   被修掉之前，全仓 230 个 .py 里就它一个，而当时没有任何门禁会看它一眼
   （原第 49 行甚至写着"转义不是本门禁的事"）。

覆盖面：从 `test_*.py`（11 个）扩到 **tests/ 下全部 .py**（排除 `run_all.STATE_CHANGING_SCRIPTS`，
清单取自 run_all 不抄第二份）——`verify_*.py` 同样有顶层类、同样会被直跑，
四条形状规则对它们一样成立。

用法::

    PY="python"
    "$PY" tests/verify_test_file_shape.py
"""
from __future__ import annotations

import ast
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

def _excluded() -> set[str]:
    """排除清单**取自 `run_all.py`**，不在这里抄第二份。

    `exit_proxy_test.py` 是 STATE_CHANGING 脚本（模块级真起 Qt 窗口 + 真启停系统代理），
    它本来就不该被"直跑也安全"这类规则约束；抄一份名单的话，那边改了这边会静默失配。
    """
    try:
        import run_all                      # 与本文件同目录，已在 sys.path 上
        return set(getattr(run_all, "STATE_CHANGING_SCRIPTS", ()))
    except Exception:                       # noqa: BLE001 - 取不到名单宁可多扫不可漏扫
        return set()


#: 形状规则对**所有** tests/ 下的脚本都成立：`verify_*.py` 同样有顶层类、同样会被直跑，
#: 而且它们大多是自己 `sys.exit(main())` 收尾的。
EXCLUDED = _excluded()
TARGETS = sorted(p for p in HERE.glob("*.py") if p.name not in EXCLUDED)


def parse_with_warnings(path: Path, src: str = None) -> tuple[ast.Module | None, list[str]]:
    r"""解析并回报**编译期警告**（非法转义等）。返回 ``(树 or None, 警告列表)``。

    为什么警告也算违规：Python 3.13 里 `"\J"` 只是 SyntaxWarning，**3.15 起是 SyntaxError**，
    届时这个文件一条测试都不会被收集，而 `Ran N tests` 只是少一截、不会有人报错——
    与本门禁第 1 条（重复类遮蔽导致分母被悄悄改小）是同一族失效。
    """
    try:
        src = path.read_text(encoding="utf-8", errors="replace") if src is None else src
    except OSError as exc:
        return None, [f"读不到：{exc}"]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            print(f"[X] 解析 {path.name} 失败：{exc}")
            return None, [f"SyntaxError：{exc}"]
        msgs = [f":{w.lineno} {w.category.__name__}: {w.message}"
                for w in caught if issubclass(w.category, (SyntaxWarning, DeprecationWarning))]
    return tree, msgs


def _parse(path: Path) -> ast.Module | None:
    return parse_with_warnings(path)[0]


def dup_classes(tree: ast.Module) -> list[str]:
    """顶层同名类 = 后一份遮蔽前一份，前一份的测试静默不跑。"""
    names = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    seen, out = set(), []
    for n in names:
        if names.count(n) > 1 and n not in seen:
            seen.add(n)
            out.append(f"{n}（定义 {names.count(n)} 次）")
    return out


def dup_dict_keys(tree: ast.Module) -> list[str]:
    """同一个字典字面量里重复的常量键 —— 后一份**静默覆盖**前一份。

    与 `dup_classes` / `dup_methods` 同族，而且更隐蔽：前两处至少在 `Ran N` 上少一块，
    字典键重复则计数、结构全都"看着对"，只有那份被覆盖的值再也没生效。
    2026-10-18 我写产物核对脚本时分两批往同一个 `EXPECT` 里加了同名模块键，
    新加的断言一条没跑，是"命中数与上一版一模一样"暴露的。
    """
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
        reported = set()
        for k in keys:
            if keys.count(k) > 1 and repr(k) not in reported:
                reported.add(repr(k))
                out.append(f"第 {node.lineno} 行的字典字面量里键 {k!r} 出现 "
                           f"{keys.count(k)} 次（后一份会覆盖前一份）")
    return out


def dup_methods(tree: ast.Module) -> list[str]:
    """同一个类里同名方法定义两次 = 后一份遮蔽前一份，前一份**永远不会被执行**。

    与 `dup_classes` 同族但更隐蔽：类重复会让 `Ran N tests` 少掉一整块，容易看见；
    方法重复只少一条用例、文件照样全绿。2026-10-17 我写分页判据时正好产出一对同名
    `test_...` 方法，前一份被静默吞掉 —— 是跑变异（"目标结论没翻转"）才暴露的。
    """
    out = []
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        names = [n.name for n in cls.body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        reported = set()
        for n in names:
            if names.count(n) > 1 and n not in reported:
                reported.add(n)
                out.append(f"{cls.name}.{n}（定义 {names.count(n)} 次）")
    return out


def misplaced_main(tree: ast.Module) -> list[str]:
    """`if __name__ == "__main__"` 至多一处，且必须是**最后一条顶层语句**。"""
    tops = list(tree.body)
    idxs = [i for i, n in enumerate(tops)
            if isinstance(n, ast.If) and getattr(n.test, "left", None) is not None
            and getattr(n.test.left, "id", "") == "__name__"]
    out = []
    if len(idxs) > 1:
        out.append(f"有 {len(idxs)} 个 __main__ 块（直跑时第一个就 sys.exit）")
    elif idxs and idxs[0] != len(tops) - 1:
        out.append("__main__ 块不是最后一条顶层语句")
    return out


def inert_patches(path: Path) -> list[str]:
    """`patch.object(..., create=True)` 与相对 cwd 的 sys.path 字面量。"""
    hits = []
    for node in ast.walk(_parse(path) or ast.Module(body=[], type_ignores=[])):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        # mock.patch.object(mod, "name", ..., create=True)
        # 注意调用链是 `mock.patch.object`：func.attr 是 **object**，不是 patch
        # （第一版按 "patch" 匹配 ⇒ 阳性对照直接判漏 —— 也就是说这条规则当时是瞎的）
        if isinstance(fn, ast.Attribute) and ast.unparse(fn).endswith("patch.object") and node.args:
            if any(k.arg == "create" and getattr(k.value, "value", False) is True
                   for k in node.keywords):
                hits.append(f":{node.lineno} patch.object(create=True) —— "
                            f"属性不存在时它会**静默造一个**，等于没打桩")
        # sys.path.insert(0, "tools") / ("./x")：相对 cwd 的字面量
        if (isinstance(fn, ast.Attribute) and fn.attr == "insert"
                and isinstance(fn.value, ast.Attribute)
                and fn.value.attr == "path" and len(node.args) >= 2):
            arg = node.args[1]
            if (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    and not Path(arg.value).is_absolute()):
                hits.append(f":{node.lineno} sys.path.insert(0, {arg.value!r}) —— "
                            f"相对 cwd，换个目录跑结论就变")
    return hits


# --- 阳性对照：每条规则都必须被喂一份"已知坏形状"证明它抓得到 ------------------

CONTROL_DUP = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n" \
              "class T(unittest.TestCase):\n    def test_b(self): pass\n"
CONTROL_DUP_METHOD = (
    "import unittest\n"
    "class T(unittest.TestCase):\n"
    "    def test_a(self):\n        self.assertTrue(True)\n"
    "    def test_a(self):\n        self.assertTrue(True)\n"
    "        self.fail('这一份之后的行永不执行；前一份已被静默取代')\n")
CONTROL_CLEAN_METHOD = (
    "import unittest\n"
    "class T(unittest.TestCase):\n"
    "    def test_a(self): pass\n"
    "    def test_b(self): pass\n")
CONTROL_MAIN = ("if __name__ == '__main__':\n    unittest.main()\n"
                "class Late: pass\n")
CONTROL_CREATE = ("import unittest.mock as mock\n"
                  "mock.patch.object(m, 'x', create=True)\n")
CONTROL_PATH = "import sys\nsys.path.insert(0, 'tools')\n"
CONTROL_ESCAPE = r'X = "非法转义 \J 应当被回报"' + "\n"
CONTROL_DUP_KEY = (
    "EXPECT = {\n"
    "    'mod.a': {'consts': {'旧'}},\n"
    "    'mod.b': {'consts': set()},\n"
    "    'mod.a': {'consts': {'新'}},\n"
    "}\n")
# 干净对照：不同键、以及**不同字面量里的同名键**都不许误报
CONTROL_CLEAN_KEY = ("EXPECT = {'mod.a': 1, 'mod.b': 2}\n"
                     "OTHER = {'mod.a': 3}\n")


def _control_ok() -> tuple[bool, list[str]]:
    notes = []
    d = dup_classes(ast.parse(CONTROL_DUP))
    notes.append(f"重复类对照抓到 {len(d)} 条（须 1）")
    ok_d = len(d) == 1
    dm = dup_methods(ast.parse(CONTROL_DUP_METHOD))
    # 双向：坏形状必须抓到（1 条），而"两份不同名"的普通类必须不误报（0 条）
    dm_clean = dup_methods(ast.parse(CONTROL_CLEAN_METHOD))
    notes.append(f"重复方法对照抓到 {len(dm)} 条（须 1）、干净对照 {len(dm_clean)} 条（须 0）")
    ok_dm = len(dm) == 1 and not dm_clean
    dk = dup_dict_keys(ast.parse(CONTROL_DUP_KEY))
    dk_clean = dup_dict_keys(ast.parse(CONTROL_CLEAN_KEY))
    notes.append(f"重复字典键对照抓到 {len(dk)} 条（须 1）、干净对照 {len(dk_clean)} 条（须 0）")
    ok_dk = len(dk) == 1 and not dk_clean
    m = misplaced_main(ast.parse(CONTROL_MAIN))
    notes.append(f"错位 __main__ 对照抓到 {len(m)} 条（须 ≥1）")
    ok_m = len(m) >= 1
    tmp = HERE / "_shape_control_probe.py"
    ok_c = ok_p = False
    try:
        tmp.write_text(CONTROL_CREATE, encoding="utf-8")
        ok_c = any("create=True" in h for h in inert_patches(tmp))
        tmp.write_text(CONTROL_PATH, encoding="utf-8")
        ok_p = any("sys.path.insert" in h for h in inert_patches(tmp))
    finally:
        tmp.unlink(missing_ok=True)
    notes.append(f"create=True 对照={'抓到' if ok_c else '漏'} / 相对 path 对照={'抓到' if ok_p else '漏'}")
    _t, esc = parse_with_warnings(HERE / "_no_such_file.py", CONTROL_ESCAPE)
    ok_e = bool(esc)
    notes.append(f"非法转义对照={'抓到' if ok_e else '漏'}")
    return (ok_d and ok_dm and ok_dk and ok_m and ok_c and ok_p and ok_e), notes


def main() -> int:
    checks = failures = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal checks, failures
        checks += 1
        if not cond:
            failures += 1
        print(f"[{'PASS' if cond else 'FAIL'}] {msg}")

    check(bool(TARGETS), f"扫到测试文件 {len(TARGETS)} 个（分母非零）")

    dup_hits, meth_hits, key_hits, main_hits, inert_hits, warn_hits = [], [], [], [], [], []
    for p in TARGETS:
        tree, warns = parse_with_warnings(p)
        for w in warns:
            warn_hits.append(f"{p.name}{w}")
        if tree is None:
            check(False, f"{p.name} 可解析")
            continue
        for d in dup_classes(tree):
            dup_hits.append(f"{p.name}::{d}")
        for d in dup_methods(tree):
            meth_hits.append(f"{p.name}::{d}")
        for d in dup_dict_keys(tree):
            key_hits.append(f"{p.name}::{d}")
        for m in misplaced_main(tree):
            main_hits.append(f"{p.name}:{m}")
        for h in inert_patches(p):
            inert_hits.append(f"{p.name}{h}")

    check(not dup_hits, "没有「同名顶层类重复定义」（后一份会遮蔽前一份）"
          + "".join(f"\n        - {x}" for x in dup_hits[:10]))
    check(not meth_hits, "没有「同一个类里同名方法重复定义」（前一份永不执行，文件照样全绿）"
          + "".join(f"\n        - {x}" for x in meth_hits[:10]))
    check(not key_hits, "没有「同一个字典字面量里重复的常量键」（后一份静默覆盖前一份）"
          + "".join(f"\n        - {x}" for x in key_hits[:10]))
    check(not main_hits, "每个测试文件至多一个 __main__ 块且位于末尾"
          + "".join(f"\n        - {x}" for x in main_hits[:10]))
    check(not inert_hits, "没有 create=True 空打桩 / 没有相对 cwd 的 sys.path"
          + "".join(f"\n        - {x}" for x in inert_hits[:10]))

    check(not warn_hits, "解析期零警告（非法转义 / 弃用写法；3.15 起 \\J 之类会变 SyntaxError ⇒ 整个文件不收集）"
          + "".join(f"\n        - {x}" for x in warn_hits[:10]))

    ok, notes = _control_ok()
    check(ok, "阳性对照：七类坏形状各喂一份，必须都抓到 — " + "；".join(notes))

    print(f"\n共检查 {len(TARGETS)} 个 tests/ 脚本（排除 STATE_CHANGING {len(EXCLUDED)} 个）；违规 "
          f"{len(dup_hits) + len(meth_hits) + len(key_hits) + len(main_hits) + len(inert_hits) + len(warn_hits)} 处")
    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
