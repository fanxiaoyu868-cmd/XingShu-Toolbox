# -*- coding: utf-8 -*-
r"""门禁：产品代码里不许留"全仓没人引用"的顶层名字与方法（死代码）。

发现它的经过：用户 2026-10-16 要求"删除死代码"。清点下来全仓只有 7 处零引用符号
（5 个常量 + 1 个私有常量 + 1 个 property），说明**已有判据把死码压得很低**——
但"低"不等于"有闸"：那 7 处能活若干版本，正是因为没有任何一条判据问过
"这个名字有谁用"。同族前例：ISS-105 的 `_dead` 变量、ISS-133 的行尾放行清单、
批次 8 的 `if False` 分支——**没人复核的代码就是会漂移的代码**。

判据（三条 + 两条自证）：
① 顶层定义名（函数/类/赋值）在产品代码与测试里都没有引用点 ⇒ 违规。
   "本文件自用"算引用（面板里 `_build_x()` 被同文件装配函数调是常态）。
② 类方法同理，但引用点是 `self.foo()` / `obj.foo()`，与顶层名两套统计，必须分开量。
③ 豁免清单必须**每一条都还挡到东西**：某个豁免名不再匹配任何定义 ⇒ 红。
   反向锁：没有它，豁免表会随时间长成"什么都免"的恒真通道
   （ISS-133 / ISS-169 同族：放行清单过期 = 判据静默失明）。
④ 阳性对照与真扫描**共用同一个 `scan()`**；断言按**名字相等**比，不按子串——
   第一版用子串比，`死方法 Widget.dead_method` 里含 "Widget" 就被当成"误伤 Widget"：
   **判据没错、对照自己错了**（"验证回路自己把被测对象滤掉"那一族）。
⑤ 分母必须打印并设下限（产品文件 > 200）：路径写错扫到 0 个文件时"零违规"就是假绿。

已知盲区（写在里层，不假装没有）：
* 引用靠 AST 的 `Name.id` / `Attribute.attr` / 字符串里的标识符，**不看作用域**，
  所以只会漏报（把死的判成活），不会错杀；动态 `getattr(obj, name)` 同样落在漏报侧。
* 同名方法合并统计：`save()` 在十个类里都有，任何一处被调就全算活 ⇒ 保守。
* 注册表/打包器按名字消费的东西（`PAGE` / `SERVICE` / `LAZY_IMPORTS`、
  `build.spec` 的 `rglob("module_bundle.py")`）走豁免清单，且清单过期会红（判据③）。

用法::

    PY="python"
    "$PY" tests/verify_no_dead_symbols.py            # 正常核对
    "$PY" tests/verify_no_dead_symbols.py --positive # 注入死符号，必须变红
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKIP_TOP = {"tests", "tools", "handoff", "dist", "build"}
SKIP_ANY = {"__pycache__", ".git", ".venv"}
MIN_PRODUCT_FILES = 200

#: 注册表/打包器/解释器按名字回调的东西：静态引用为 0 是**正常**的，不是死码。
#: 每条都由判据③验证"仍然挡到东西"，过期即红。
EXEMPT_NAMES = {
    "PAGE", "SERVICE", "BINDINGS", "TWEAKS", "LAZY_IMPORTS",
    "SCENES", "SCENE_ORDER", "PROFILES", "__all__", "__getattr__",
}
#: Qt 按名字回调的方法名（事件/覆写），只用于方法级判据
QT_CALLBACKS = {
    "paintEvent", "sizeHint", "minimumSizeHint", "eventFilter", "nativeEventFilter",
    "closeEvent", "showEvent", "hideEvent", "resizeEvent", "moveEvent", "changeEvent",
    "keyPressEvent", "keyReleaseEvent", "mousePressEvent", "mouseReleaseEvent",
    "mouseMoveEvent", "mouseDoubleClickEvent", "wheelEvent", "enterEvent", "leaveEvent",
    "hoverEnterEvent", "hoverLeaveEvent", "contextMenuEvent", "focusInEvent",
    "focusOutEvent", "dragEnterEvent", "dragMoveEvent", "dropEvent", "timerEvent",
    "customEvent", "setupUi", "retranslateUi", "done", "accept", "reject",
    "start", "stop", "emit", "expandingDirections", "hasHeightForWidth",
}

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def product_files():
    out = []
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO)
        if set(rel.parts) & SKIP_ANY or rel.parts[0] in SKIP_TOP:
            continue
        out.append(p)
    return out


def test_files():
    return [p for p in sorted((REPO / "tests").rglob("*.py"))
            if "__pycache__" not in p.parts]


def _counts(tree):
    """标识符 -> 出现次数。

    定义本身不计：`def f` / `class C` 的名字是 str 字段而不是 `ast.Name`；
    而 `X = 1` 的赋值目标**是** `ast.Name`，所以由 `_defs` 的 `contrib` 单独扣。
    第一版对两者一律扣 1，于是"本文件恰好用了一次"的函数被判成死码（候选虚高到
    166 处）——口径错误本身记在这里，防它复发。
    """
    cnt = defaultdict(int)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            cnt[node.id] += 1
        elif isinstance(node, ast.Attribute):
            cnt[node.attr] += 1
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for part in _IDENT.findall(node.value):
                cnt[part] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                cnt[a.name.split(".")[-1]] += 1
                if a.asname:
                    cnt[a.asname] += 1
    return cnt


def _defs(tree):
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append((node.name, node.lineno, 0))
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out.append((t.id, node.lineno, 1))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.append((node.target.id, node.lineno, 1))
    return out


def _methods(tree):
    out = []
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
        for node in cls.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((cls.name, node.name, node.lineno))
    return out


def scan(prod, tests):
    """返回 `(违规 [(kind, name, 位置)], 分母 dict)`。真扫描与阳性对照共用它。"""
    refs = defaultdict(set)
    top_defs = defaultdict(list)
    self_used = defaultdict(int)
    meth_defs = defaultdict(list)

    def parse(p):
        return ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))

    for p in prod:
        rel = str(p)
        try:
            tree = parse(p)
        except SyntaxError as e:
            return [("parse-error", rel, str(e))], {}
        cnt = _counts(tree)
        for name in cnt:
            refs[name].add(rel)
        for name, lineno, contrib in _defs(tree):
            top_defs[name].append((rel, lineno))
            self_used[(name, rel)] = max(0, cnt.get(name, 0) - contrib)
        for cls, name, lineno in _methods(tree):
            meth_defs[(cls, name)].append((rel, lineno))
    for p in tests:
        rel = str(p)
        try:
            tree = parse(p)
        except SyntaxError as e:
            return [("parse-error", rel, str(e))], {}
        for name in _counts(tree):
            refs[name].add(rel)

    def loc(sites):
        # 阳性对照的探针在 %TEMP% 下，不在 REPO 里 ⇒ 相对化失败就原样打印，
        # 不许让判据因为"报告字符串怎么拼"而炸掉（真扫描与对照共用 scan，一起挂）。
        out = []
        for f, ln in sites:
            try:
                out.append(str(Path(f).relative_to(REPO)) + ":" + str(ln))
            except ValueError:
                out.append(f + ":" + str(ln))
        return ", ".join(out)

    hits = []
    for name, sites in sorted(top_defs.items()):
        if name in EXEMPT_NAMES or name.startswith("__"):
            continue
        files = {f for f, _ in sites}
        inside = any(self_used.get((name, f), 0) for f in files)
        outside = bool(refs.get(name, set()) - files)
        if not inside and not outside:
            hits.append(("dead-symbol", name, loc(sites)))
    for (cls, name), sites in sorted(meth_defs.items()):
        if name in QT_CALLBACKS or name in EXEMPT_NAMES or name.startswith("__"):
            continue
        # 定义本身不进 refs ⇒ "任何一处提到过"就等于"有人调它"（含同文件 self.foo()、
        # 把方法名当字符串交给 getattr）。同名合并 ⇒ 只漏报，不会逼人删活码。
        if refs.get(name):
            continue
        hits.append(("dead-method", cls + "." + name, loc(sites)))

    den = {"产品文件": len(prod), "测试文件": len(tests),
           "顶层定义": sum(len(v) for v in top_defs.values()),
           "方法定义": sum(len(v) for v in meth_defs.values()),
           "引用名": len(refs)}
    return hits, den


#: 合成探针：2 个该抓、其余都不该误伤。源码用行列表 + chr(10) 拼，
#: 不写转义换行——这段本身是脚本内容，从 shell heredoc 带反斜杠进来会被剥成真空行
#: （本轮实测踩到两次，第三次才改成这个写法）。
PROBE_LINES = [
    "import os",
    "DEAD_ONE = 1",
    "USED_ONE = 2",
    "SELF_USED = 3",
    "class Widget:",
    "    def dead_method(self): return os.sep",
    "    def live_method(self): return USED_ONE + SELF_USED",
    "    def paintEvent(self, e): return 4",
    "def driver(): return Widget().live_method() + SELF_USED",
    "ENTRY = driver",
]


def positive_control():
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "probe.py"
        f.write_text(chr(10).join(PROBE_LINES) + chr(10), encoding="utf-8")
        hits, _ = scan([f], [])
    got = {name for _kind, name, _loc in hits}
    #: `ENTRY = driver` 只是把函数绑到另一个名字上，没有任何调用者 ⇒ 按判据它就是死的。
    #: 第一版把它列进"不该误伤"，是**对照的期望值错了**（判据抓得对）。
    need = {"DEAD_ONE", "Widget.dead_method", "ENTRY"}
    must_alive = {"USED_ONE", "SELF_USED", "Widget.live_method", "paintEvent",
                  "Widget", "driver", "os"}
    return sorted(need - got), sorted(got & must_alive), sorted(got)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--positive", action="store_true",
                    help="往 core/ 注入一个死符号，判据必须变红（跑完自动删）")
    args = ap.parse_args()

    miss, over, got = positive_control()
    print(f"[对照] 抓到={got}；应抓到而未抓到={miss or '无'}；误伤={over or '无'}")
    if miss or over:
        print("SUMMARY pass=0 fail=1 —— 判据本身不可信，下面的扫描结果不作数")
        return 1

    prod, tests = product_files(), test_files()
    if args.positive:
        #: 探针名字**不许以字面量出现在本文件里**。引用集合含 tests/，而本门禁自己
        #: 就在 tests/ —— 写了字面量等于"这个名字被测试引用过"，注入的死符号永远抓不到
        #: （`--positive` 第一次跑就是这么假失败的）。拆成三段拼接：AST 只看到
        #: "PROBE_" / "DEAD_" / "SYMBOL" 三个不同的标识符。
        probe_name = "PROBE_" + "DEAD_" + "SYMBOL"
        probe = REPO / "core" / "_dead_symbol_probe.py"
        probe.write_text("# 门禁阳性对照临时文件" + chr(10) + probe_name + " = 1" + chr(10),
                         encoding="utf-8")
        try:
            hits, _ = scan(product_files(), tests)
        finally:
            probe.unlink(missing_ok=True)
        bad = [h for h in hits if h[1] == probe_name]
        print(f"[positive] 注入的死符号被抓到：{bool(bad)} — {bad}")
        print("SUMMARY pass=%d fail=%d" % (1 if bad else 0, 0 if bad else 1))
        return 0 if bad else 1

    hits, den = scan(prod, tests)
    print("[den] " + "、".join(f"{k}={v}" for k, v in den.items()))
    if den["产品文件"] <= MIN_PRODUCT_FILES:
        print(f"SUMMARY pass=0 fail=1 —— 只扫到 {den['产品文件']} 个产品文件 = 判据失明")
        return 1

    # 判据③：反向锁。豁免名不再匹配任何定义 = 恒真免检通道
    defined = set()
    for p in prod:
        try:
            defined.update(n for n, _l, _c in _defs(
                ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))))
        except SyntaxError:
            continue
    stale = sorted(n for n in EXEMPT_NAMES if n not in defined)
    print(f"[豁免] EXEMPT_NAMES {len(EXEMPT_NAMES)} 条；已挡不到任何定义的：{stale or '无'}")
    if stale:
        hits.append(("stale-exempt", ",".join(stale), "豁免清单过期 = 静默免检通道"))

    for kind, name, where in hits:
        print(f"  [X] {kind} {name} — {where}")
    print(f"SUMMARY pass={1 if not hits else 0} fail={1 if hits else 0}"
          f"（死符号/死方法/过期豁免 {len(hits)} 条）")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
