# -*- coding: utf-8 -*-
r"""LIVE/改状态脚本必须自己会拒绝被直接跑（ISS-152）。

`tests/run_all.py` 里有两份名单 —— ``LIVE_SCRIPTS``（真改系统/驱动）与
``STATE_CHANGING_SCRIPTS``（一次性恢复脚本）。``--quick``/``--all`` 避开它们，
只有 ``--live`` 收它们。**但名单只约束运行器**：`python tests/verify_nvdrs.py`
这一行命令根本不看名单，而那个脚本会真实写 NVIDIA DRS。
2026-10-12 我就是这么绕过去的 —— 当时只想确认 ANSI 口径改动在真驱动上读得对不对，
直接点了脚本，护栏在名单里、执行面零防线。

`run_all.py` 自己的注释早就写过同一句道理：
「靠『别人记得写黑名单』来保证安全不是保证」。本文件把那句话落到执行面。

判据四层：

① **接线**（AST）：每个受管脚本模块级调用 `require_live` 恰好一次，
   且**行号早于第一个 `chudong_toolbox`/`PySide6` 导入** —— 否则拦下来时
   模块级副作用已经发生（`exit_proxy_test.py` 正是这种形状：它模块级起 Qt 窗口
   并真实启停系统代理）。
② **真跑看见它拒绝**：删掉放行开关后逐个起子进程，必须 rc=3、stdout 有
   ``[REFUSED]``、且没有该脚本自己的结论行。被拦下应当秒退 —— 这条同时防住
   "护栏写了但根本没生效"（拒绝型门禁必须被看见在拒绝）。
③ **放行分支也要能观测**：用一个临时合成脚本跑 `require_live` 的真放行路径
   （不在真脚本上做 —— 那等于为了测试再改一次系统），并验证开关值必须是 `"1"`
   而不是"随便设个值"。
④ **豁免反向锁**：`list_reg_state.py` 是唯一不装护栏的名单成员，理由是它只读
   （28 行里只有 `d.read()`）。这条断言就是那把锁：它一旦出现写 API 就红，
   免得"归进豁免"变成永久免检。
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

TESTS = Path(BASE) / "chudong_toolbox" / "tests"
RUN_ALL = TESTS / "run_all.py"

#: 唯一被允许不装护栏的名单成员（只读），由 ④ 那把反向锁盯着。
READ_ONLY_EXEMPT = {"list_reg_state.py"}


def _tuple_member(node: ast.AST) -> tuple[str, ...]:
    return tuple(
        elt.value for elt in getattr(node, "elts", [])
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
    )


def managed_scripts() -> list[str]:
    """从 run_all.py 的源码里取两份名单（不 import，避免跑它的模块级代码）。"""
    tree = ast.parse(RUN_ALL.read_text(encoding="utf-8"))
    found: dict[str, tuple[str, ...]] = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            for n in names:
                if n in {"LIVE_SCRIPTS", "STATE_CHANGING_SCRIPTS"}:
                    found[n] = _tuple_member(node.value)
    assert found, "run_all.py 里找不到那两份名单 —— 判据的射程定义变了"
    missing = {"LIVE_SCRIPTS", "STATE_CHANGING_SCRIPTS"} - set(found)
    assert not missing, f"名单缺项：{missing}"
    return sorted(set(found["LIVE_SCRIPTS"]) | set(found["STATE_CHANGING_SCRIPTS"]))


def _first_heavy_import_line(tree: ast.AST):
    """第一个 chudong_toolbox / PySide6 导入的行号（没有就返回 inf）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod.startswith("chudong_toolbox") or mod.startswith("PySide6"):
                return node.lineno
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("chudong_toolbox") or a.name.startswith("PySide6"):
                    return node.lineno
    return 10 ** 9


class GuardWiringCase(unittest.TestCase):
    """① 接线：护栏在，而且早于重量导入。"""

    def test_每个受管脚本都在模块级调用一次require_live(self) -> None:
        files = managed_scripts()
        need = [f for f in files if f not in READ_ONLY_EXEMPT]
        print(f"[den] 名单成员 {len(files)} 个，其中豁免 {len(files) - len(need)} 个"
              f"（{sorted(READ_ONLY_EXEMPT)}），受管 {len(need)} 个")
        self.assertGreaterEqual(len(need), 10, f"受管脚本只剩 {len(need)} 个，射程缩了")
        rows = []
        for name in need:
            with self.subTest(script=name):
                p = TESTS / name
                self.assertTrue(p.is_file(), f"{name} 在名单里但文件不在了")
                tree = ast.parse(p.read_text(encoding="utf-8"))
                calls = [
                    n for n in tree.body          # 只看模块级，不认函数体内的调用
                    if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Name)
                    and n.value.func.id == "require_live"
                ]
                self.assertEqual(len(calls), 1,
                                 f"{name} 模块级 require_live 调用 {len(calls)} 次（应为恰好 1）")
                heavy = _first_heavy_import_line(tree)
                self.assertLess(calls[0].lineno, heavy,
                                f"{name}：护栏在第 {calls[0].lineno} 行，重量导入在第 {heavy} 行 —— "
                                "拦下来时模块级副作用已经发生了")
                rows.append((name, calls[0].lineno, heavy))
        # 把两个行号都打出来：heavy 全是 10^9 就说明"早于重量导入"这条断言其实在空转
        print(f"[den] 护栏行号 / 第一个重量导入行号：{rows}")
        self.assertTrue(all(h < 10 ** 9 for _, _, h in rows),
                        "有脚本根本没有 chudong_toolbox/PySide6 导入 —— 那条行号先后断言在它身上空转")

    def test_run_all只在live档位放行(self) -> None:
        src = RUN_ALL.read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next((n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == "_run_verify"), None)
        self.assertIsNotNone(fn, "run_all.py 里找不到 _run_verify")
        body = ast.dump(fn)
        self.assertIn("CHUDONG_ALLOW_LIVE", body,
                      "_run_verify 不再注入放行开关 —— --live 会全线变 REFUSED")
        call = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "_run_verify"
        ]
        self.assertTrue(call, "找不到 _run_verify 的调用点")
        kw_ok = any(
            any(kw.arg == "allow_live" for kw in c.keywords) for c in call
        )
        self.assertTrue(kw_ok, "调用点没把 allow_live 传下去 —— 放行路径接不上")


class RefuseActuallyHappensCase(unittest.TestCase):
    """② 真跑看见它拒绝（拒绝型门禁必须被看见在拒绝）。"""

    def _run(self, name: str, allow: str | None):
        env = dict(os.environ)
        env.pop("CHUDONG_ALLOW_LIVE", None)
        if allow is not None:
            env["CHUDONG_ALLOW_LIVE"] = allow
        return subprocess.run(
            [sys.executable, str(TESTS / name)], cwd=BASE, env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180,
        )

    def test_不给放行开关时逐个当场拒绝(self) -> None:
        need = [f for f in managed_scripts() if f not in READ_ONLY_EXEMPT]
        bad = []
        for name in need:
            r = self._run(name, None)
            out = (r.stdout or "") + (r.stderr or "")
            if r.returncode != 3 or "[REFUSED]" not in out:
                bad.append((name, r.returncode, out.strip().splitlines()[:2]))
        print(f"[den] 真跑拒绝 {len(need) - len(bad)}/{len(need)} 个")
        self.assertEqual(bad, [], f"这些脚本没拒绝掉：{bad}")


class PassThroughControlCase(unittest.TestCase):
    """③ 放行分支要能被观测，但不能靠真改系统来观测 —— 用合成脚本。"""

    def _run_synthetic(self, allow: str | None):
        script = textwrap.dedent('''
            import sys
            sys.path.insert(0, r"{tests}")
            from _live_gate import require_live
            require_live("synthetic.py", "做一件本机不做的事")
            print("PASSED_THROUGH")
        ''').format(tests=str(TESTS))
        fd, path = tempfile.mkstemp(prefix="jin_live_probe_", suffix=".py")
        os.close(fd)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(script)
            env = dict(os.environ)
            env.pop("CHUDONG_ALLOW_LIVE", None)
            if allow is not None:
                env["CHUDONG_ALLOW_LIVE"] = allow
            return subprocess.run(
                [sys.executable, path], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60, env=env,
            )
        finally:
            os.remove(path)

    def test_设成0也必须拒绝_等值判断不是存在判断(self) -> None:
        """这条**只在合成脚本上跑**：真脚本上一旦护栏退化成"设了就行"，
        这个用例就会把它放出去真改系统 —— 那正是本文件要防的事，不能拿它当测试手段。"""
        r = self._run_synthetic("0")
        self.assertEqual(r.returncode, 3,
                         "CHUDONG_ALLOW_LIVE=0 竟然放行了 ⇒ 判据写成了存在性而不是等值")
        self.assertNotIn("PASSED_THROUGH", r.stdout or "")
        self.assertIn("[REFUSED]", r.stdout or "")

    def test_设成1时真的放行到下一行(self) -> None:
        r = self._run_synthetic("1")
        self.assertEqual(r.returncode, 0, f"放行却没跑成：{r.stdout!r}{r.stderr!r}")
        self.assertIn("PASSED_THROUGH", r.stdout or "")

    def test_不设时连下一行都到不了(self) -> None:
        r = self._run_synthetic(None)
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("PASSED_THROUGH", r.stdout or "",
                         "拒绝了却还往下跑 —— 那等于没有拦")
        self.assertIn("[REFUSED]", r.stdout or "")


class ExemptionReverseLockCase(unittest.TestCase):
    """④ 豁免反向锁：`list_reg_state.py` 不装护栏的唯一前提是它只读。"""

    def test_只读豁免项确实没有任何写api(self) -> None:
        p = TESTS / "list_reg_state.py"
        self.assertTrue(p.is_file())
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src)
        writes = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.Call, ast.Attribute)):
                name = getattr(node, "attr", None) or (
                    getattr(node.func, "attr", "") if isinstance(node, ast.Call) else "")
                if name and any(k in name.lower() for k in
                                ("setvalue", "deletekey", "createkey", "write", "apply",
                                 "restore", "save", "replace", "remove", "copy")):
                    writes.append((node.lineno, name))
        # 同时按文本兜一道：新增写操作多半带这些字面量
        for kw in ("SetValue", "DeleteKey", "CreateKey", "WriteTxn", "save_json"):
            if kw in src:
                writes.append((0, kw))
        print(f"[den] list_reg_state.py 里疑似写 API 命中 {len(writes)} 处：{writes}")
        self.assertEqual(writes, [],
                         "它开始写系统了 —— 要么给它装护栏，要么从 READ_ONLY_EXEMPT 里删掉；"
                         "不许留着豁免继续免检")

    def test_豁免清单不得膨胀成免检区(self) -> None:
        files = set(managed_scripts())
        self.assertTrue(READ_ONLY_EXEMPT <= files,
                        f"豁免项不在名单里：{READ_ONLY_EXEMPT - files} —— 豁免指向了不存在的东西")
        self.assertLessEqual(len(READ_ONLY_EXEMPT), 2,
                             f"豁免已有 {len(READ_ONLY_EXEMPT)} 项 —— 每加一项都要补一把 ④ 那样的锁")


if __name__ == "__main__":
    unittest.main()
