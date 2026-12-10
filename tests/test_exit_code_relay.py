# -*- coding: utf-8 -*-
r"""退出码接力不许自己成为崩点（底层审计第 3 批，ISS-154）。

`tests/verify_ui_geometry.py` 在 offscreen 平台上量不到字体（量的会是替身字形），
所以它会带 `QT_QPA_PLATFORM=windows` 重新 exec 自己，再用子进程的退出码结束：

    os._exit(r.returncode)          # 改前

本机实测 `os._exit` 的可接受范围是 C `int`（`-2**31 … 2**31-1`）：

    os._exit(2147483647)  -> 正常
    os._exit(2147483648)  -> OverflowError: Python int too large to convert to C int
    os._exit(3221226505)  -> 同上        # = 0xC0000409，Qt 拆除阶段 fast-fail 的码

而 Windows 上 Python 把子进程的无符号退出码**原样**交回，所以一旦子进程以 NTSTATUS
结束（`0xC0000409` = 3221226505 > `INT_MAX`），这一行自己就炸。

现场形状（2026-10-12，`run_all --quick` 满套件上下文，单独跑 5 次不复现）：

    [PASS] 侧栏导航…  /  [PASS] 灵敏度对照…
    SUMMARY pass=7 fail=0
    stderr: File "…/tests/verify_ui_geometry.py", line 267, in main
    stderr:     os._exit(r.returncode)
    stderr: OverflowError: Python int too large to convert to C int
    [FAIL] verify_ui_geometry.py (exit=1)

⇒ **七条判据全绿、结论已经打在 stdout 上，交付门禁却因为一句接力崩成红的。**
这与 ISS-143 是同一族（结论对，死在收尾的接力上），也与 ISS-081 同源
（Qt 拆除阶段 fast-fail），但洞开在第三个位置：把别人的退出码交给自己。

判据三层：
① 纯函数：折进 C int 范围，且**非零永远不许变成零**（崩了绝不能变成 PASS）；
② 端到端：真起子进程调 `os._exit(_relay_code(0xC0000409))`，看见它接住了、
   且没有 traceback —— 拒绝型/修复型判据都要看见它真的生效；
③ 唯一性棘轮：全仓（tests/ + tools/ + core/ + modules/）不许再有
   `os._exit(<某对象的 .returncode>)` 这种裸接力 —— 只能经一个归一化函数走。
"""
import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"

C_INT_MIN = -(2 ** 31)
C_INT_MAX = 2 ** 31 - 1
NTSTATUS_FASTFAIL = 3221226505          # 0xC0000409，实测现场值


class RelayPureCase(unittest.TestCase):
    """① 纯函数：范围、非零守恒、以及那个真实出现过的值。"""

    def setUp(self):
        import verify_ui_geometry as g
        self.f = g._relay_code

    def test_bool不是合法退出码(self) -> None:
        """`True == 1` 在 Python 里成立，所以只比数值抓不到"把 bool 当码传下去"。"""
        got = self.f(True)
        self.assertIsInstance(got, int)
        self.assertNotIsInstance(got, bool,
                                 "bool 混进了退出码 —— 归一化函数必须把它按「不是整数」处理")

    def test_现场那个值必须被折进范围且仍为非零(self) -> None:
        got = self.f(NTSTATUS_FASTFAIL)
        print(f"[den] _relay_code(3221226505 = 0xC0000409) -> {got}")
        self.assertLessEqual(got, C_INT_MAX)
        self.assertGreaterEqual(got, C_INT_MIN)
        self.assertNotEqual(got, 0, "崩了绝不能变成 PASS")

    def test_边界表(self) -> None:
        cases = [
            (0, 0), (1, 1), (127, 127), (255, 255), (-1, -1),
            (C_INT_MAX, C_INT_MAX),                       # 范围内原样
            (C_INT_MAX + 1, 1),                           # 折出来是 0 ⇒ 必须顶成 1
            (NTSTATUS_FASTFAIL, NTSTATUS_FASTFAIL & C_INT_MAX),
            (0xFFFFFFFF, C_INT_MAX),                      # 4294967295 -> 2147483647
            (True, 1), (None, 1), ("x", 1),               # 不是整数就按失败处理
        ]
        for code, want in cases:
            with self.subTest(code=code):
                self.assertEqual(self.f(code), want)

    def test_不变量_任何输入都在范围内且非零守恒(self) -> None:
        import random
        rnd = random.Random(20261012)
        pool = [0, 1, -1, C_INT_MAX, C_INT_MIN, C_INT_MAX + 1,
                *[rnd.randrange(-(2 ** 33), 2 ** 33) for _ in range(500)],
                *[rnd.randrange(2 ** 32, 2 ** 34) for _ in range(200)]]
        bad = [c for c in pool
               if not (C_INT_MIN <= self.f(c) <= C_INT_MAX) or (c != 0 and self.f(c) == 0)]
        print(f"[den] 试了 {len(pool)} 个值（含 700 个随机越界样本），破坏不变量的 {len(bad)} 个 {bad[:5]}")
        self.assertEqual(bad, [])


class RelayEndToEndCase(unittest.TestCase):
    """② 端到端：真把 0xC0000409 交出去，看进程是不是活着把码带出来了。"""

    def _spawn(self, code: int):
        script = (
            "import sys, os\n"
            f'sys.path.insert(0, r"{REPO / "tests"}")\n'
            "import verify_ui_geometry as g\n"
            f"sys.stderr.write('BEFORE_EXIT\\n')\n"
            f"os._exit(g._relay_code({code}))\n"
        )
        return subprocess.run([sys.executable, "-c", script],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)

    def test_交出越界码不再把自己炸了(self) -> None:
        r = self._spawn(NTSTATUS_FASTFAIL)
        want = NTSTATUS_FASTFAIL & C_INT_MAX
        print(f"[den] 子进程 rc={r.returncode}（期望 {want}）stderr={r.stderr.strip()[:40]!r}")
        self.assertEqual(r.returncode, want,
                         "接力后的码不是期望值 —— 要么被截错了，要么又走回裸 os._exit")
        self.assertNotIn("OverflowError", r.stderr or "",
                         f"还是崩在接力上：{r.stderr[:200]}")
        self.assertIn("BEFORE_EXIT", r.stderr or "")

    def test_对照_裸传确实会炸(self) -> None:
        """没有这条对照，上面那条可以靠"永远返回 1"糊过去。"""
        script = (
            "import os\n"
            "try:\n"
            f"    os._exit({NTSTATUS_FASTFAIL})\n"
            "except OverflowError as e:\n"
            "    print('OVERFLOW', e)\n"
            "    raise SystemExit(99)\n"
        )
        r = subprocess.run([sys.executable, "-c", script],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        self.assertIn("OVERFLOW", r.stdout or "",
                      "os._exit 竟然接得住这个码 —— 本条判据的前提变了，该改判据说明")


def _bare_relay_sites(source: str):
    """一段源码里所有 `os._exit(<裸的子进程退出码>)` 的行号。

    口径：参数子树里出现 `.returncode` **且没有被 relay 归一化函数包住**才算裸接力。
    已知边界（如实）：`code = r.returncode; os._exit(code)` 这种经变量中转的写法看不见 ——
    而那正是修复后的正确形状，把它也报了就会天天假红；要堵死它得做数据流分析，不值。

    纯函数：全仓扫描与阳性对照**共用这一份**，否则"扫描器被弄瞎"只会让扫描恒绿、
    对照却照旧通过（本文件反证 N5 实测到就是这个形状）。
    """
    hits = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return hits
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_exit"
                and getattr(node.func.value, "id", "") == "os"):
            continue
        for arg in node.args:
            if not any(isinstance(c, ast.Attribute) and c.attr == "returncode"
                       for c in ast.walk(arg)):
                continue
            wrapped = any(
                isinstance(c, ast.Call)
                and (getattr(c.func, "id", "").startswith("_relay")
                     or getattr(c.func, "attr", "").startswith("relay"))
                for c in ast.walk(arg))
            if not wrapped:
                hits.append(node.lineno)
                break
    return hits


class NoBareRelayCase(unittest.TestCase):
    """③ 棘轮：不许再有"把子进程退出码裸交给 os._exit"的站点。"""

    def _scan(self):
        hits, files = [], 0
        for rel, p in self._py_files():
            files += 1
            for lineno in _bare_relay_sites(p.read_text(encoding="utf-8", errors="replace")):
                hits.append((rel, lineno))
        return hits, files

    @staticmethod
    def _py_files():
        for sub in ("tests", "tools", "core", "modules", "tray"):
            for p in sorted((REPO / sub).rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                yield p.relative_to(REPO).as_posix(), p

    def test_全仓没有裸接力(self) -> None:
        hits, files = self._scan()
        print(f"[den] 扫 {files} 个 .py；os._exit(*.returncode) 裸接力站点 {len(hits)} 处 {hits}")
        self.assertGreaterEqual(files, 300,
                                f"只扫到 {files} 个文件 —— 射程塌了，下面的断言就是空转")
        self.assertEqual(hits, [],
                         "又有人把子进程退出码裸交给 os._exit —— Windows 上这会 OverflowError 崩掉门禁")

    def test_扫描器自己看得见靶子(self) -> None:
        """阳性对照必须走**同一个**扫描函数。"""
        src = ("import os\nimport subprocess\n"
               "r = subprocess.run(['x'])\nos._exit(r.returncode)\n")
        self.assertEqual(_bare_relay_sites(src), [4],
                         "合成裸接力都看不见 ⇒ ③ 是恒绿的假判据")
        # 反向对照：经归一化函数走的写法不该被误报
        good = ("import os\nimport subprocess\nr = subprocess.run(['x'])\n"
                "os._exit(_relay_code(r.returncode))\n")
        self.assertEqual(_bare_relay_sites(good), [],
                         "把正常写法也报了 —— 这条棘轮会天天假红")


if __name__ == "__main__":
    unittest.main()
