# -*- coding: utf-8 -*-
r"""CLI 操作数取值与新鲜度判定的读法（底层审计第 5 批，ISS-157 + ISS-158）。

**ISS-157**：`_has()` 的注释（`core/framework/cli.py`）早就立了规矩 ——
「同时认 `--x` 与 `--x=v`：`_opt` 认后者，分派若只认前者……等于给用户两套语法」。
可这条规矩在**取操作数**这一层只管到三个站点（`--export-audit`、`--op-dry-run`、
`--audit-tail` 走 `_opt`），另外两个站点各自手写了一遍
`next((a for a in argv[1:] if not a.startswith("-")), …)`。产物 v1.2.88 实测（2026-10-13）：

    $ 烬工具箱.exe --timer read --json
    {"available": true, "coarsest_ms": 15.625, "current_ms": 1.0, …}      # read 的形状
    $ 烬工具箱.exe --timer=read --json
    {"advice": {"caveat": …                                            # **静默跑成 auto**
    $ 烬工具箱.exe --profile-export=D:\x.json --json
    {"ok": false, "noop": true, "msg": "导出需要一个明确的目标路径"}      # 路径被吃掉

`--timer=read` 是三者里最坏的：用户要 `read`，拿到的是 `auto`，rc=0、零提示。
另外 `_opt` 单独用也有个洞 —— `--export-audit --json` 会把 `--json` 当成目标路径，
命令会往 cwd 写一个叫 `--json` 的文件。⇒ 收成一处 `_operand()`，五种写法都走它。

**ISS-158**：`assess_freshness()` 的 `behind` 是 `git rev-list --count 产物HEAD..源码HEAD`。
旧实现 `if behind is None or behind <= 0:` 把**算出来是 0** 和**根本没算出来**混成同一条
文案「算不出落后次数」。而 `behind == 0 且 两个 head 不同` 是可以确定的事实：
源码 HEAD 是产物 HEAD 的祖先 ⇒ **产物比源码新**（源码被回退/checkout 过）。
把自己算出来的数说成"我不知道"，与 ISS-074（把真实原因丢掉、文案替它编猜测）、
ISS-059（把"读不到"说成"没有"）是同一族。顺带：这个函数 docstring 自称
「**纯函数，便于单测**」，而全仓此前**一条测试都没有**引用它 —— 这条也一并补上。

判据三层：① 纯函数（`_operand` / `assess_freshness` 逐档）；② 端到端经 `cli.dispatch`
+ 假提供方，钉"用户要的那个模式真的被送到引擎"；③ 唯一性 —— `cli.py` 里不许再有
`next(… not a.startswith("-") …)` 这种手写的操作数扫描，且五个取操作数的命令必须都走 `_operand`。
"""
import ast
import io
import json
import os
import re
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
CLI_REL = "core/framework/cli.py"

#: 五个"自己带操作数"的命令；每个都必须经 _operand 取值。
OPERAND_COMMANDS = ("--timer", "--profile-export", "--profile-plan",
                    "--export-audit", "--audit-tail", "--op-dry-run")


class OperandPureCase(unittest.TestCase):
    """① `_operand` 的两种写法 + 不吞下一个开关。"""

    def setUp(self):
        from chudong_toolbox.core.framework import cli
        self.cli = cli

    def test_两种写法取到同一个值(self) -> None:
        for name, want in (("--timer", "read"), ("--audit-tail", "50"),
                           ("--op-dry-run", "power.unlock_hidden_settings")):
            with self.subTest(name=name):
                spaced = self.cli._operand([name, want, "--json"], name)
                glued = self.cli._operand([f"{name}={want}", "--json"], name)
                self.assertEqual(spaced, want)
                self.assertEqual(glued, want, "等号写法没取到值 = _has 承诺的两套语法少了一套")

    def test_值看着像开关时不吞它(self) -> None:
        """`--export-audit --json` 不能被读成"导出到一个叫 --json 的文件"。"""
        self.assertEqual(self.cli._operand(["--export-audit", "--json"], "--export-audit"), "")
        self.assertEqual(self.cli._operand(["--export-audit"], "--export-audit"), "")
        self.assertEqual(self.cli._operand(["--export-audit", "--json"], "--export-audit",
                                           default=""), "")
        # 反向对照：正常路径必须取到，否则这条判据可以由"永远返回 default"糊过去
        self.assertEqual(
            self.cli._operand(["--export-audit", r"D:\a\b.json"], "--export-audit"),
            r"D:\a\b.json")


class OperandEndToEndCase(unittest.TestCase):
    """② 经 dispatch 的端到端：用户要的模式必须真的送到引擎。"""

    def _run(self, argv, providers):
        from chudong_toolbox.core.framework import cli, hooks
        with mock.patch.dict(hooks._PROVIDERS, providers):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.dispatch(argv)
        return rc, buf.getvalue().strip()

    def test_timer_等号形式必须跑read而非静默auto(self) -> None:
        seen = []

        class Te:
            @staticmethod
            def read_current():
                seen.append("read_current")
                return {"available": True, "current_ms": 0.5,
                        "coarsest_ms": 15.625, "finest_ms": 0.5, "reg_enabled": 1}

            @staticmethod
            def measure(rounds=3):
                seen.append("measure")
                return {"msg": "m", "median_ms": 1.0}

            @staticmethod
            def recommend(*a, **k):
                seen.append("recommend")
                return {"current_ms": 1.0, "suggested_ms": 1.0, "presets": [1.0],
                        "caveat": "c"}

        prov = {"cli.tweaks.rt.timer_engine": lambda: Te}
        rc_glued, out_glued = self._run(["x", "--timer=read", "--json"], prov)
        self.assertEqual(seen, ["read_current"],
                         f"--timer=read 实际调了 {seen} —— 静默换成别的模式就是本条起点")
        d = json.loads(out_glued)
        self.assertIn("available", d, f"等号形式没拿到 read 的形状：{sorted(d)}")
        self.assertNotIn("advice", d)
        self.assertEqual(rc_glued, 0)
        seen.clear()
        self._run(["x", "--timer", "read", "--json"], prov)
        self.assertEqual(seen, ["read_current"], "空格写法被改坏了")

    def test_profile_export_两种写法都把路径交给引擎(self) -> None:
        got = []

        class Prof:
            @staticmethod
            def export_profile(path):
                got.append(("export", path))
                return {"ok": True, "msg": "已导出", "count": 1, "path": path}

            @staticmethod
            def plan_profile(path):
                got.append(("plan", path))
                return {"ok": True, "msg": "已对照", "buckets": {}}

        prov = {"cli.profiles.engine": lambda: Prof}
        for argv in (["x", "--profile-export=D:\\tmp\\p.json", "--json"],
                     ["x", "--profile-export", r"D:\tmp\p.json", "--json"]):
            got.clear()
            self._run(argv, prov)
            self.assertEqual(got, [("export", "D:\\tmp\\p.json" if "=" in argv[1]
                                    else r"D:\tmp\p.json")],
                             f"{argv[1]!r} 没把路径送到引擎：{got}")
        got.clear()
        self._run(["x", "--profile-plan=D:\\tmp\\p.json", "--json"], prov)
        self.assertEqual([g[0] for g in got], ["plan"], "--profile-plan= 走错动词")

    def test_export_audit_不把下一个开关当路径(self) -> None:
        called = []

        class Audit:
            @staticmethod
            def export_changes(dest, fmt=None):
                called.append(dest)
                return {"ok": True, "msg": "", "count": 0}

        rc, out = self._run(["x", "--export-audit", "--json"],
                            {"cli.audit.engine": lambda: Audit})
        self.assertEqual(called, [], f"把 --json 当成导出目标了：{called}")
        self.assertEqual(rc, 1, "缺路径必须报失败，不能悄悄成功")

    def test_audit_tail_数字与开关相邻时不误吞(self) -> None:
        seen = []

        class Audit:
            @staticmethod
            def list_changes(limit=20):
                seen.append(limit)
                return []

            @staticmethod
            def format_line(it):
                return str(it)

        self._run(["x", "--audit-tail", "7", "--json"], {"cli.audit.engine": lambda: Audit})
        self.assertEqual(seen, [7], "数字没送到")
        seen.clear()
        self._run(["x", "--audit-tail", "--json"], {"cli.audit.engine": lambda: Audit})
        self.assertEqual(seen, [20], "把 --json 当数字/吞掉默认值")


def _hand_rolled_operand_scans(source: str):
    """`next(<genexp> … not a.startswith("-") …), default)` —— 手写的操作数扫描。"""
    out = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "next" and node.args
                and isinstance(node.args[0], ast.GeneratorExp)):
            continue
        gen = node.args[0]
        txt = ast.unparse(gen)
        if "startswith" in txt and "not " in txt:
            out.append((node.lineno, txt[:60]))
    return out


class SingleImplementationCase(unittest.TestCase):
    """③ 唯一性：取值只许经 `_operand`，不许再有各写一遍的扫描。"""

    def test_cli里没有手写的操作数扫描(self) -> None:
        src = (REPO / CLI_REL).read_text(encoding="utf-8")
        hits = _hand_rolled_operand_scans(src)
        n_operand = src.count("_operand(")
        print(f"[den] 手写 next(... startswith ...) 扫描 {len(hits)} 处 {hits}；"
              f"_operand 调用 {n_operand} 处")
        self.assertEqual(hits, [],
                         "又有人手写一遍操作数取值 —— 两种写法只认一种就是这么来的")
        self.assertGreaterEqual(n_operand, len(OPERAND_COMMANDS),
                                f"_operand 站点只剩 {n_operand} 处，少于命令数")

    def test_阳性对照_旧写法必须被抓(self) -> None:
        old = ('def _cmd_timer(argv):\n'
               '    sub = next((a for a in argv[1:] if not a.startswith("-")), "auto")\n'
               '    return sub\n')
        self.assertEqual([h[0] for h in _hand_rolled_operand_scans(old)], [2],
                         "抓不到改前的形状 ⇒ ③ 是恒绿的假判据")
        good = ('def _cmd_timer(argv):\n'
                '    sub = _operand(argv, "--timer", "auto")\n'
                '    return sub\n')
        self.assertEqual(_hand_rolled_operand_scans(good), [], "合法写法被误伤")
        # wants_cli 里的 `a.startswith("--")` 是判断"是不是 CLI"，不是取操作数，不该被抓
        self.assertEqual(_hand_rolled_operand_scans(
            'def w(args):\n    return any(a.startswith("--") for a in args)\n'), [])


class FreshnessCase(unittest.TestCase):
    """①+② `assess_freshness`：behind 的三档不许混成一条文案（ISS-158）。"""

    def setUp(self):
        from chudong_toolbox.core.framework.cli import assess_freshness
        self.f = assess_freshness

    def _v(self, behind, built="abc1234", head="def5678", **info):
        base = {"git_head": built}
        base.update(info)
        return self.f(base, head, behind)

    def test_相等是fresh_缺失是unknown(self) -> None:
        self.assertEqual(self.f(None, "x", 0)["verdict"], "unknown")
        self.assertEqual(self.f({"git_head": "a"}, "", 1)["verdict"], "unknown")
        self.assertEqual(self._v(0, built="a", head="a")["verdict"], "fresh")
        self.assertEqual(self._v(None, dirty=True)["verdict"], "unknown",
                         "构建时有未提交改动 ⇒ 不许说'与源码同在'")

    def test_落后正数是behind并带上次数(self) -> None:
        got = self._v(3)
        self.assertEqual(got["verdict"], "behind")
        self.assertIn("3 次", got["detail"])

    def test_算不出与算出0必须是两句话(self) -> None:
        """改前这两档共用一条"算不出落后次数"——把已知的事说成不知道。"""
        unknown = self._v(None)
        ahead = self._v(0)
        self.assertEqual(unknown["verdict"], "behind")
        self.assertIn("算不出", unknown["detail"])
        self.assertEqual(ahead["verdict"], "ahead",
                         "behind==0 且两个 head 不同 ⇒ 源码是产物的祖先，即产物比源码新")
        self.assertNotIn("算不出", ahead["detail"],
                         "自己算出来的 0 不许写成「算不出」")
        self.assertIn("比源码", ahead["detail"])

    def test_verdict枚举与docstring一致(self) -> None:
        """枚举漂移检查：docstring 里列出的取值必须就是代码会产出的那些。"""
        src = (REPO / CLI_REL).read_text(encoding="utf-8")
        m = re.search(r"``verdict`` ∈ ([a-z /]+)[。\.]", src)
        self.assertIsNotNone(m, "docstring 里那句 verdict 枚举不见了，这条判据要改口径")
        documented = set(m.group(1).split())
        produced = {self._v(b)["verdict"] for b in (None, 0, 5)} | {
            self.f(None, "x", 0)["verdict"],
            self._v(5, built="a", head="a")["verdict"],
            self._v(5, dirty=True)["verdict"],
        }
        print(f"[den] docstring 声明 {sorted(documented)}；代码实际产出 {sorted(produced)}")
        self.assertEqual(produced - documented, set(),
                         "代码产出的 verdict 没在 docstring 里声明 ⇒ 消费方按旧枚举写会漏一档")


if __name__ == "__main__":
    unittest.main()
