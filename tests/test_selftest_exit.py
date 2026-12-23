r"""ISS-143 回归：无头自检的**退出**不许依赖 stdio 存在。

背景（实测，不是推测）：同一个 onedir 产物、同一份 env（`QT_QPA_PLATFORM=offscreen`
`CHUDONG_SELFTEST=1`），三种启动方式的结局不同 ——

    stdout/stderr 重定向到文件  -> rc=0，1.8~2.0 s，摘要打到了文件
    继承父进程 stdio            -> 20~25 s 不退出，必须 kill
    DETACHED_PROCESS（无句柄）  -> 同上，不退出

而两种挂起的场景里 `jin.log` **都有** `SELFTEST summary: built=14 failed=0` 这一行
⇒ 代码走到了收尾分支，死在它后面那三句 stdio 操作上：windowed 打包下
`sys.stdout` / `sys.stderr` 可能是 `None`，`print(..., file=sys.stderr)` 直接抛
`RuntimeError: lost sys.stdout`，于是排在最后的 `os._exit()` 永不执行。

⇒ 「自检进程永远不死 + 退出码丢失」是产品缺陷，不是打包怪癖。`tools/build.py` 用
`capture_output=True` 恰好给了管道，所以交付门禁一直是绿的 —— 又一个「门禁绿不等于
门禁量了」（同 ISS-138/139）。

判据分两层：纯函数层钉"两条流都不可用时仍然给出退出码"，AST 层钉"退出不再排在
未受保护的 stdio 写之后"；再加一条**真起 Qt 子进程**的端到端证明（旧实现下它必然超时）。
"""
from __future__ import annotations

import ast
import io
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # chudong_toolbox/
PARENT = os.path.dirname(REPO)                                       # sys.path 里的那一层
assert os.path.isfile(os.path.join(REPO, "__init__.py")) and os.path.isabs(PARENT), (REPO, PARENT)

sys.path.insert(0, PARENT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（ISS-038）

from chudong_toolbox.core.framework import bootstrap  # noqa: E402


class TestEmitSelftestSummary(unittest.TestCase):
    """纯函数层：摘要发射绝不能拦住退出码。"""

    def test_writes_summary_to_stderr_and_returns_zero(self):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", out):
            code = bootstrap._emit_selftest_summary([0, 1, 2], [])
        self.assertEqual(code, 0)
        line = err.getvalue()
        self.assertIn("built=3", line)
        self.assertIn("failed=0", line)
        # 字段名过去叫 pages= 而打印的其实是失败页列表（R-4）；现在必须名实相符。
        self.assertIn("failed_pages=[]", line)
        self.assertNotIn("pages=[", line.replace("failed_pages=[", ""))

    def test_no_streams_at_all_still_returns_exit_code(self):
        """ISS-143 的正身：两条流都是 None（windowed 且未重定向）也必须给出退出码。

        旧实现在这里抛 RuntimeError ⇒ 后面的 os._exit 永不执行。这条断言就是那条
        「退出码不再由 stdio 决定」的理由本身。
        """
        with mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdout", None):
            code = bootstrap._emit_selftest_summary(list(range(14)), [])
        self.assertEqual(code, 0)

    def test_write_that_raises_does_not_escape(self):
        """流存在但写的时候炸（管道被关闭 / 编码错误）同样不许把异常抛回调用方。"""

        class Boom(io.StringIO):
            def write(self, _s):  # noqa: D102
                raise RuntimeError("lost sys.stdout")

        with mock.patch.object(sys, "stderr", Boom()), mock.patch.object(sys, "stdout", None):
            code = bootstrap._emit_selftest_summary([0], [1, 2])
        self.assertEqual(code, 1)

    def test_failed_pages_yield_code_one_and_are_named(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err), mock.patch.object(sys, "stdout", None):
            code = bootstrap._emit_selftest_summary([0, 1], [2, 5])
        self.assertEqual(code, 1)
        self.assertIn("failed=2", err.getvalue())
        self.assertIn("failed_pages=[2, 5]", err.getvalue())


class TestSelftestExitShape(unittest.TestCase):
    """结构层：os._exit 的实参必须来自那个"打不出去就算了"的发射函数。"""

    @classmethod
    def _selftest_nodes(cls):
        path = os.path.join(REPO, "core", "framework", "bootstrap.py")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)
        outer = next(n for n in tree.body
                     if isinstance(n, ast.FunctionDef) and n.name == "_selftest")
        inner = next((n for n in outer.body
                      if isinstance(n, ast.FunctionDef) and n.name == "_step"), outer)
        return src, inner

    def test_exit_call_uses_the_guarded_emitter(self):
        _src, node = self._selftest_nodes()
        exits = [n for n in ast.walk(node)
                 if isinstance(n, ast.Call) and ast.unparse(n.func) == "os._exit"]
        self.assertEqual(len(exits), 1, "自检收尾必须只有一个 os._exit 出口")
        arg = exits[0].args[0]
        self.assertIsInstance(arg, ast.Call,
                              "os._exit 的退出码必须由发射函数返回，不能先打印再取变量")
        self.assertEqual(ast.unparse(arg.func), "_emit_selftest_summary")

    def test_no_unguarded_stdio_statement_before_exit(self):
        """退出之前不许再出现裸 print(...) 或裸 sys.stdout/sys.stderr.flush()。

        这三句是原缺陷的全部来源；把它们钉成结构判据，是为了防止日后"顺手加一行日志"
        又把退出码押回 stdio 上 —— 那会是同一个 bug 的第三种形状。
        """
        _src, node = self._selftest_nodes()
        bad = []
        for n in ast.walk(node):
            if not isinstance(n, ast.Call):
                continue
            name = ast.unparse(n.func)
            if name == "print":
                bad.append(f"{n.lineno}: print")
            elif name in ("sys.stdout.flush", "sys.stderr.flush"):
                bad.append(f"{n.lineno}: {name}")
        self.assertEqual(bad, [], f"退出路径上又出现未受保护的 stdio 操作：{bad}")


class TestSelftestExitsWithoutStdio(unittest.TestCase):
    """端到端：真 Qt 子进程、两条流都置 None —— 旧实现永不退出，新实现必须退出。"""

    # 父目录经**环境变量**传入：把含反斜杠的中文路径 .format() 进子进程源码里，
    # 转义层数一多就会拼出一条语法错误的字符串（本仓踩过多次，宁可不玩字符串模板）。
    CHILD = r'''
import importlib.util, os, sys
repo = os.environ["JIN_TEST_REPO"]
if os.path.basename(repo) == "chudong_toolbox":
    sys.path.insert(0, os.environ["JIN_TEST_PARENT"])
else:
    spec = importlib.util.spec_from_file_location(
        "chudong_toolbox",
        os.path.join(repo, "__init__.py"),
        submodule_search_locations=[repo],
    )
    pkg = importlib.util.module_from_spec(spec)
    sys.modules["chudong_toolbox"] = pkg
    spec.loader.exec_module(pkg)
sys.stdout = None
sys.stderr = None
from PySide6.QtWidgets import QApplication
from chudong_toolbox.core.app import MainWindow
from chudong_toolbox.core.framework import bootstrap
app = QApplication([])
w = MainWindow()
w.show()
bootstrap._selftest(w)
sys.exit(app.exec())
'''

    def test_process_exits_with_zero_when_streams_are_none(self):
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["JIN_TEST_PARENT"] = PARENT
        env["JIN_TEST_REPO"] = REPO
        t0 = time.perf_counter()
        try:
            r = subprocess.run([sys.executable, "-c", self.CHILD], env=env,
                               capture_output=True, timeout=60, cwd=REPO)
        except subprocess.TimeoutExpired:
            self.fail("子进程 60 s 没退出 —— 正是 ISS-143 的形状：退出被 stdio 写拦住")
        spent = time.perf_counter() - t0
        self.assertEqual(r.returncode, 0,
                         f"自检应 0 退出；rc={r.returncode} stderr={r.stderr[:200]!r}")
        self.assertLess(spent, 50, "退出耗时接近超时上限，说明不是在走正常出口")


if __name__ == "__main__":
    unittest.main()
