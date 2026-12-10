# -*- coding: utf-8 -*-
r"""`get_logger()` 在受限环境下不许把启动掀掉（底层审计第 7 批，ISS-161）。

`core/log.py` 原先长这样：

    _LOG_DIR.mkdir(parents=True, exist_ok=True)      # ← 在 try **之外**
    ...
    try:
        fh = RotatingFileHandler(..., delay=True)    # ← delay=True：构造期不碰磁盘
    except OSError:
        # Fallback to stderr if the file cannot be created (e.g. restricted env).
        sh = logging.StreamHandler()

注释承诺的是"文件建不出来就退回 stderr"，但**真正会失败的那一步（mkdir）在 try 外面**，
而 try 里那句 `RotatingFileHandler(delay=True)` 因为 `delay=True` 构造期根本不打开文件，
几乎不会抛。本机实测（打桩 `Path.mkdir` 抛 PermissionError）：

    [probe] mkdir 失败 ⇒ 直接抛出 PermissionError: [Errno 13] Permission denied

而 `get_logger()` 是**模块级**调用的——产品代码里 72 个文件写着 `logger = get_logger()`，
`core/log.py` 自己又是几乎所有模块的第一层依赖 ⇒ AppData 不可写 / 磁盘满 / 目录权限被改
的机器上，表现不是"日志退化成 stderr"，是**导入期就崩、应用起不来**。
同族的洞本仓已经修过两次：ISS-143（windowed 下 `sys.stdout/stderr` 可能是 `None`，
所以"往 stderr 退"这条退路本身也要能失败）、ISS-059（降级要留痕，不许静默）。

判据三层：
① **行为**：三种受限形态（mkdir 失败 / 流全 None / handler 构造失败）都必须
   "拿到一个 logger、外抛不发生"，并各自挂上预期类型的 handler；
② **位置**（AST）：`_LOG_DIR.mkdir(...)` 必须位于 `get_logger` 里某个 `try` 的 body 内，
   而不是它的兄弟语句 —— 这条是"兜底装在了不会失败的地方"这个形状的机器版；
   阳性对照用同一份解析函数跑合成源码（把 mkdir 挪出 try 必须红）；
③ **暴露面**：模块级 `logger = get_logger()` 的产品文件数必须 ≥ 一个下限——
   这不是成绩，是 ① ② 的**覆盖率前提**：哪天大家改成函数内取 logger，本判据的保护
   面就缩了，得让人看见数字。
"""
import ast
import logging
import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"
LOG_PY = REPO / "core" / "log.py"

from chudong_toolbox.core import log as L  # noqa: E402


def _mkdir_outside_get_logger(src: str) -> list[str]:
    """判据②的解析：返回问题清单（空 = mkdir 在 try 的 body 里且不会外抛）。

    真文件与合成对照共用这一个函数（ISS-154 的教训：对照另写一份解析等于没做对照）。
    "在 try 里"必须沿父链判定：只把 `fn.body` 逐项 walk 下去会把 try 内部的 mkdir 也算成
    顶层语句（我第一版就红在这里 —— 判据把自己的真文件报成违规）。
    """
    tree = ast.parse(src)
    fn = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "get_logger":
            fn = node
    if fn is None:
        return ["找不到 get_logger（判据的定位对象已不存在）"]

    parent: dict = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            parent[ch] = node

    def is_mkdir(node: ast.AST) -> bool:
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "mkdir"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "_LOG_DIR")

    def guarded(node: ast.AST) -> bool:
        child, cur = node, parent.get(node)
        while cur is not None and cur is not fn:
            if isinstance(cur, ast.Try) and any(child is x for x in cur.body):
                return True
            child, cur = cur, parent.get(cur)
        return False

    calls = [n for n in ast.walk(fn) if is_mkdir(n)]
    if not calls:
        return ["get_logger 里已经没有 _LOG_DIR.mkdir(...) —— 目录创建被挪到别处，"
                "本判据的定位对象变了，需要重新评估而不是默认放行"]
    issues = []
    for n in calls:
        if not guarded(n):
            issues.append(f"第 {n.lineno} 行的 _LOG_DIR.mkdir(...) 不在任何 try 的 body 内"
                          "⇒ 失败时直接外抛，注释里那句 fallback 永远轮不到")
    return issues


@contextmanager
def _fresh_logger():
    """临时接管那个进程级单例 logger，退出时把 handler 与缓存都还原。

    不还原会毒到同套件里的其它判据（`verify_log`/日志可见性相关测试读的是 jin.log）。
    """
    real = logging.getLogger("jin")
    saved_handlers = list(real.handlers)
    saved_level = real.level
    saved_propagate = real.propagate
    saved_cache = L._logger
    real.handlers.clear()
    L._logger = None
    try:
        yield real
    finally:
        for h in list(real.handlers):
            real.removeHandler(h)
        for h in saved_handlers:
            real.addHandler(h)
        real.setLevel(saved_level)
        real.propagate = saved_propagate
        L._logger = saved_cache


class TestBootstrapNeverRaises(unittest.TestCase):
    """判据①：三种受限形态都要交出 logger，而不是把异常抛给导入链。"""

    def test_mkdir失败时降级到可用流且不抛(self):
        with _fresh_logger() as real:
            with mock.patch.object(Path, "mkdir",
                                   side_effect=OSError(13, "Permission denied")):
                lg = L.get_logger()          # 改前：PermissionError 直接出来
            kinds = [type(h).__name__ for h in lg.handlers]
            self.assertEqual(kinds, ["StreamHandler"], f"实际 handlers={kinds}")
            self.assertIs(lg, real)

    def test_两条流都不存在时用NullHandler而不是抛(self):
        """ISS-143 同源：windowed 打包下 sys.stderr / sys.stdout 都可能是 None。"""
        with _fresh_logger():
            with mock.patch.object(Path, "mkdir", side_effect=OSError(28, "No space left")), \
                    mock.patch.object(sys, "stderr", None), \
                    mock.patch.object(sys, "stdout", None):
                lg = L.get_logger()
            self.assertEqual([type(h).__name__ for h in lg.handlers], ["NullHandler"])
            lg.error("这一句必须安静地失败而不是抛")   # 不许把异常甩回业务

    def test_handler构造失败同样走降级(self):
        with _fresh_logger():
            with mock.patch.object(L, "RotatingFileHandler",
                                   side_effect=OSError(13, "denied")):
                lg = L.get_logger()
            self.assertEqual([type(h).__name__ for h in lg.handlers], ["StreamHandler"])

    def test_降级必须留痕不许静默(self):
        """ISS-059 口径：降级本身是一次"读不到"，得进日志（不然没人知道文件没落成）。"""
        import io
        from contextlib import redirect_stderr
        with _fresh_logger():
            buf = io.StringIO()
            with mock.patch.object(Path, "mkdir", side_effect=OSError(13, "denied")), \
                    mock.patch.object(sys, "stderr", buf):
                lg = L.get_logger()
                self.assertEqual([type(h).__name__ for h in lg.handlers], ["StreamHandler"])
            text = buf.getvalue()
        self.assertIn("日志文件不可用", text, f"降级没留痕：{text!r}")
        self.assertIn("PermissionError", text, "留下的痕迹要能定位原因")

    def test_正常路径只有一个handler且级别来自配置(self):
        with _fresh_logger():
            lg = L.get_logger()
            kinds = [type(h).__name__ for h in lg.handlers]
            self.assertEqual(kinds, ["RotatingFileHandler"], f"实际 handlers={kinds}")
            again = L.get_logger()
            self.assertIs(again, lg, "二次调用不得返回另一个 logger")
            self.assertEqual(len(lg.handlers), 1, "重复挂 handler ⇒ 每条日志写两份（ISS-056）")

    def test_还原后全局状态没被测试污染(self):
        """自证夹具：跑过降级分支之后，进程级 logger 的 handler 数量必须回到原样。"""
        real = logging.getLogger("jin")
        before = [type(h).__name__ for h in real.handlers]
        with _fresh_logger():
            import io
            from contextlib import redirect_stderr
            with mock.patch.object(Path, "mkdir", side_effect=OSError(13, "denied")), \
                    mock.patch.object(sys, "stderr", io.StringIO()):
                L.get_logger()
        self.assertEqual([type(h).__name__ for h in real.handlers], before,
                         "夹具漏还原：后面的测试会看到替身 handler")


class TestGuardPlacement(unittest.TestCase):
    """判据②③：兜底装在真正的失败点上，而那个点确实暴露在导入期。"""

    def test_mkdir必须在try里(self):
        issues = _mkdir_outside_get_logger(LOG_PY.read_text(encoding="utf-8"))
        self.assertEqual(issues, [], "；".join(issues))

    def test_阳性对照挪出try必须红(self):
        src = LOG_PY.read_text(encoding="utf-8")
        mut = src.replace(
            "        _LOG_DIR.mkdir(parents=True, exist_ok=True)\n"
            "        handler: logging.Handler = RotatingFileHandler(",
            "        handler: logging.Handler = RotatingFileHandler(")
        mut = mut.replace(
            "    task_filter = _TaskIdFilter()\n    try:",
            "    task_filter = _TaskIdFilter()\n"
            "    _LOG_DIR.mkdir(parents=True, exist_ok=True)\n    try:")
        self.assertNotEqual(mut, src, "变异没落地，谈不上红")
        ast.parse(mut)                    # 变异本身必须是合法代码，否则测的是语法错
        self.assertEqual(_mkdir_outside_get_logger(src), [], "真文件应当是干净的")
        self.assertTrue(_mkdir_outside_get_logger(mut),
                        "挪出 try 后判据仍然绿 = 判据没牙")

    def test_模块级调用面是本判据的前提(self):
        files = []
        for p in sorted(REPO.rglob("*.py")):
            rel = p.relative_to(REPO)
            if "__pycache__" in rel.parts or rel.parts[0] in {"tests", "tools"}:
                continue
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            for stmt in tree.body:
                if isinstance(stmt, ast.Assign) and ast.unparse(stmt).startswith(
                        "logger = get_logger()"):
                    files.append(str(rel))
                    break
        print(f"[den] 模块级 `logger = get_logger()` 的产品文件 {len(files)} 个")
        self.assertGreaterEqual(len(files), 60,
                                "导入期暴露面缩水到看不见 ⇒ 本判据的保护面需要重新评估")
        self.assertIn(os.path.join("core", "cpu_topology.py"), files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
