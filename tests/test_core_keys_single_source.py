# -*- coding: utf-8 -*-
r"""核心键的过滤集合只许有一份，而且那份必须真的被用上（底层审计第 4 批，ISS-156）。

台账 ISS-070 已经为这件事付过一次钱：`--timer measure --json` 把带 `ok`/`msg` 的原 dict
直接塞进 `Result(extra=...)`，`as_dict()` 按"extra 不得覆盖核心键"抛 `ResultError`
⇒ CLI `rc=1`、stdout 全空。**当时的修法是"在出事那一处加过滤"** —— 于是"哪些键算核心键"
这件事在仓里长成了三份：

    core/result.py:44        CORE_KEYS = frozenset({"ok", "msg", "noop"})   # 正品
    core/framework/cli.py:88 _CORE_KEYS = ("ok", "msg", "noop")             # 私有副本
    core/framework/cli.py:360 ... if k not in CORE_KEYS                      # 又用正品

而 `cli.py` 里还有四处 `extra=<整个 dict>` **一点过滤都没有**
（`--status`、`--timer read` 两个分支、`--timer advice`）—— 它们今天不炸，
只是因为 `read_current()` / `recommend()` / `_status_payload()` 此刻恰好不返回核心键。

⇒ 真正的风险不是"现在坏了"，是**本模块给 `Result` 加第四个核心键的那天**：
正品会跟着变，抄的那两份不会，四处没过滤的更是原地挨撞。

判据三层：

① **唯一性**（AST）：产品代码里除了 `core/result.py`，不许再有"核心键集合"的私有副本
   （任何模块级集合/元组/列表，字面量里同时含 `ok` 与 `msg` 即算）；
   `strip_core` 也只许定义在那一份里。
② **站点**（AST）：`cli.py` 里每一处 `Result(...)` 的 `extra=` 实参，要么是字面量 dict
   （自己构造、不可能带核心键），要么必须是 `strip_core(...)` 的返回值。
③ **行为 + 漂移演练**：
   * 阳性对照：`Result(extra={"ok":...})` 必须真抛（证明"没过滤"的后果不是编的）；
   * **把核心键加到第四个**去演练漂移：正品改了，每个站点都必须跟着改 ——
     这是本条判据真正要钉的东西，而不是"现在能不能跑"；
   * 端到端：给 `--timer read` / `--timer advice` 打一个**故意返回核心键**的假引擎，
     命令必须仍然 `rc=0` 且 JSON 可解析（改前这两条会当场炸在 ResultError 上）。
"""
import ast
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"
RESULT_SRC = "core/result.py"
CLI_REL = "core/framework/cli.py"


def _product_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO).as_posix()
        if "__pycache__" in p.parts or rel.split("/")[0] in {"tests", "tools"}:
            continue
        yield rel, p


def _str_container(node):
    """节点是不是"字符串常量的集合/元组/列表"，返回其中的字符串集合。"""
    if isinstance(node, ast.Call):        # frozenset({...}) / set([...])
        args = node.args
        if not args:
            return set()
        node = args[0]
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        return {e.value for e in node.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    if isinstance(node, ast.Dict):
        return {k.value for k in node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return set()


def private_core_sets(tree, rel):
    """模块级赋值里"看起来就是核心键集合"的私有副本（core/result.py 自己不算）。"""
    if rel == RESULT_SRC:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, val = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, val = [node.target], node.value
        else:
            continue                       # import / def / if / expr 等一律不看
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        got = _str_container(val)
        if {"ok", "msg"} <= got:
            out.append((names, sorted(got), getattr(node, "lineno", 0)))
    return out


def _extra_sites(source: str):
    """源码里每个 `Result(...)` 的 `extra=` 实参形状：`(行号, 类别)`。

    纯函数：真文件与合成对照共用一份（ISS-154 的教训 —— 对照另写一份解析，
    弄瞎扫描器时对照照样绿）。
    """
    tree = ast.parse(source)
    rows = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "Result"):
            continue
        for kw in node.keywords:
            if kw.arg != "extra":
                continue
            a = kw.value
            kind = ("literal" if isinstance(a, ast.Dict) else
                    "strip_core" if isinstance(a, ast.Call)
                    and getattr(a.func, "id", "") == "strip_core" else
                    f"RAW:{type(a).__name__}")
            rows.append((node.lineno, kind))
    return rows


class SingleSetCase(unittest.TestCase):
    """① 唯一性：核心键集合只许有一份。"""

    def test_产品代码里没有私有核心键集合(self) -> None:
        hits, files = [], 0
        for rel, p in _product_files():
            files += 1
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:  # pragma: no cover
                continue
            hits += [(rel, *h) for h in private_core_sets(tree, rel)]
        print(f"[den] 扫 {files} 个产品 .py；私有核心键集合 {len(hits)} 处 {hits}")
        self.assertEqual(hits, [],
                         "又有人抄了一份核心键集合 —— 正品改了它不会跟着改（ISS-070 的成因）")

    def test_strip_core只定义在一处(self) -> None:
        defs, files = [], 0
        for rel, p in _product_files():
            files += 1
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:  # pragma: no cover
                continue
            defs += [(rel, n.lineno) for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef) and n.name == "strip_core"]
        print(f"[den] 扫 {files} 个文件；strip_core 定义 {defs}")
        self.assertEqual([d[0] for d in defs], [RESULT_SRC],
                         "strip_core 的定义不该有第二处（两份过滤实现就是漂移的起点）")

    def test_判据射程与私有副本对照(self) -> None:
        """正/负对照：私有副本必须被认出来，无关的字符串集合不得被误认。"""
        bad = ast.parse('X = ("ok", "msg", "noop")\nY = {"ok", "msg"}\n')
        self.assertEqual(len(private_core_sets(bad, "some/where.py")), 2)
        good = ast.parse('ROUTES = ("read", "scan")\nFLAGS = {"ok"}\n')
        self.assertEqual(private_core_sets(good, "some/where.py"), [],
                         "只含 ok 的普通集合被误伤 ⇒ 这条判据会天天假红")
        self.assertEqual(private_core_sets(bad, RESULT_SRC), [],
                         "core/result.py 自己那份是正品，不该被算成副本")


class ExtraSiteCase(unittest.TestCase):
    """② 站点：extra= 要么是自己的字面量，要么必须过 strip_core。"""

    def _sites(self):
        return _extra_sites((REPO / CLI_REL).read_text(encoding="utf-8"))

    def test_cli每个Result站点的extra都合规(self) -> None:
        rows = self._sites()
        print(f"[den] cli.py 里 Result(extra=...) 共 {len(rows)} 处：{rows}")
        self.assertGreaterEqual(len(rows), 10, f"只找到 {len(rows)} 处，射程塌了")
        self.assertGreaterEqual(sum(1 for _l, k in rows if k == "strip_core"), 5,
                                "过 strip_core 的站点少于 5 处 —— 那四处直传又回去了")
        bad = [r for r in rows if r[1] not in ("literal", "strip_core")]
        self.assertEqual(bad, [],
                         f"这些 extra 直接把整个 dict 交出去：{bad} —— 带核心键就撞 ResultError")

    def test_分类器自己认得出直传(self) -> None:
        """正/负对照：合成一处直传必须被叫成 RAW，两种合法写法不许被误报。"""
        src = (
            "from x import Result, strip_core\n"
            "a = Result(ok=True, extra=r)\n"                 # 直传：必须被抓
            "b = Result(ok=True, extra=strip_core(r))\n"     # 合规
            "c = Result(ok=True, extra={'count': 1})\n"      # 合规（自造字面量）
        )
        kinds = _extra_sites(src)
        print(f"[den] 合成站点分类：{kinds}")
        self.assertEqual([k for _l, k in kinds], ["RAW:Name", "strip_core", "literal"],
                         "分类器分不清直传与合规写法 ⇒ ②那条判据没有牙")


class BehaviourCase(unittest.TestCase):
    """③ 行为与漂移演练。"""

    def test_strip_core精确剥掉核心键(self) -> None:
        from chudong_toolbox.core.result import strip_core

        self.assertEqual(strip_core(None), {})
        self.assertEqual(strip_core({}), {})
        self.assertEqual(
            strip_core({"ok": True, "msg": "x", "noop": False, "n": 1, "items": [1]}),
            {"n": 1, "items": [1]})
        d = {"ok": True, "keep": 2}
        out = strip_core(d)
        self.assertIsNot(out, d, "必须返回新 dict，不许原地改调用方的对象")
        self.assertIn("ok", d, "原对象不得被动过（ISS-147/149 的同一族）")

    def test_阳性对照_没过核心键的extra必须真抛(self) -> None:
        """没这条对照，"站点必须过滤"可以由一个永远返回空的 strip_core 糊过去。"""
        from chudong_toolbox.core.result import Result, ResultError

        with self.assertRaises(ResultError):
            Result(ok=True, extra={"ok": False}).as_dict()

    def test_漂移演练_加第四个核心键时每个站点都跟着变(self) -> None:
        """本条判据真正要钉的东西：结果契约加键那天，过滤集合会不会漏改。

        做法是往正品里临时加一个哨兵键，然后要求：
        * `strip_core` 把它剥掉（它读的是正品 ⇒ 必然跟着变）；
        * `cli._result_of()` 也把它剥掉 —— 私有副本在这里就会露出来。
        """
        from chudong_toolbox.core import result as R
        from chudong_toolbox.core.framework import cli

        sentinel = "___sentinel_core___"
        with mock.patch.object(R, "CORE_KEYS", R.CORE_KEYS | {sentinel}):
            self.assertEqual(
                R.strip_core({"ok": 1, sentinel: "leak", "n": 2}), {"n": 2},
                "strip_core 没读正品 ⇒ 它抄了另一份集合")
            got = cli._result_of({"ok": True, "msg": "m", sentinel: "leak",
                                  "rows": []}).as_dict()
            self.assertNotIn(sentinel, got,
                             f"CLI 的站点没跟着变（{sorted(got)}）⇒ 私有副本又漂了，"
                             "这正是 ISS-070 复发的路径")
            self.assertEqual(got["rows"], [])
            self.assertTrue(got["ok"])

    def test_端到端_假引擎返回核心键时命令仍然rc0(self) -> None:
        """给 `--timer read` / `--timer advice` 换一个**故意返回核心键**的假引擎。

        改前这两条当场抛 `ResultError`（`extra=r` 里带着 ok/msg/noop），表现就是
        ISS-070 记录的 `rc=1、stdout 全空`；改后必须 rc=0、JSON 可解析，
        引擎带来的 msg/noop 被剥掉、载荷原样留下。
        """
        from chudong_toolbox.core.framework import cli, hooks

        class _FakeTe:
            @staticmethod
            def read_current():
                return {"available": True, "current_ms": 0.5,
                        "coarsest_ms": 15.625, "finest_ms": 0.5, "reg_enabled": 1,
                        "ok": True, "msg": "引擎自己带的核心键", "noop": True}

            @staticmethod
            def recommend(*a, **k):
                return {"current_ms": 0.5, "suggested_ms": 0.5, "presets": [0.5, 1.0],
                        "caveat": "演练用", "ok": False, "msg": "引擎自己带的核心键"}

            @staticmethod
            def unavailable():
                return {"available": False, "ok": False, "msg": "读不到"}

        key = "cli.tweaks.rt.timer_engine"
        cases = {
            "read": {"ok": True, "current_ms": 0.5},
            "advice": {"ok": True, "suggested_ms": 0.5},
        }
        with mock.patch.dict(hooks._PROVIDERS, {key: lambda: _FakeTe}):
            for sub, want in cases.items():
                with self.subTest(cmd=sub):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = cli.dispatch(["烬工具箱.exe", "--timer", sub, "--json"])
                    txt = buf.getvalue().strip()
                    self.assertEqual(rc, 0, f"rc={rc}，输出={txt[:160]!r}")
                    d = json.loads(txt)
                    self.assertTrue(d["ok"], f"引擎自带的 ok 把结果盖掉了：{d}")
                    for k, v in want.items():
                        if k == "ok":
                            continue
                        self.assertEqual(d.get(k), v, "载荷没落到输出里")
                    # 引擎带来的 msg/noop 必须被剥掉：留下来就是撞 ResultError 的那份数据
                    self.assertEqual(d["msg"], "", f"核心键没被剥掉：{sorted(d)}")
                    self.assertIs(d["noop"], False)


if __name__ == "__main__":
    unittest.main()
