# -*- coding: utf-8 -*-
"""产品代码里每一个 `from PySide6.X import name` 都必须真的存在（v1.2.77 教训）。

起因不是猜的，是**跑出来的**：v1.2.77 给首页 sparkline 加字形探测时写了

    from PySide6.QtCore import QChar          # ← PySide6 6.11 没有这个符号
    fm.inFontQChar(QChar(c))                   # ← QFontMetrics 上也没这个方法

结果 `QChar` 那行在**运行到才抛** `ImportError`，而它恰好排在
`self._net_mon.set_value(f"{ms} ms")` **之前** ⇒ 网络延迟瓦片永远停在 "—"，
traceback 只出现在后台回调里，界面上一个字都不说。
915 项单测全绿、`walk_pages` 全绿、出包校验全绿 —— 因为它写在函数体里，
没人调过那条分支，导入语句就从来没被执行过。

⇒ 补上这条结构判据：**不需要真调用**，把产品代码里所有 PySide6 符号引用静态解一遍，
逐个 `hasattr` 到对应模块上。这类"纯层测不到、只有运行到才炸"的错，
按本仓既有口径（"测不到的错让门禁扫源码"）就该由源码判据兜住。

判据的两个自我要求：
* **打印分母**：解出了多少个符号引用。为 0 时"全绿"等于没跑。
* **阳性对照**：故意解一个不存在的名（`QtWidgets.QApplicationThatDoesNotExist`），
  必须被本判据自己的解析函数抓到 —— 否则判据可能是空转。
"""
import ast
import importlib
import os
import sys
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"


def _product_py_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO)
        if "__pycache__" in rel.parts or rel.parts[0] in {"tests", "tools"}:
            continue
        yield rel, p


def _qt_symbol_refs(src: str, rel: str):
    """产出 (文件, 行号, 模块名, 符号名)。"""
    tree = ast.parse(src, filename=str(rel))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if node.module.split(".")[0] != "PySide6":
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            yield str(rel), node.lineno, node.module, alias.name


class QtSymbolExistenceCase(unittest.TestCase):
    _cache: dict[str, object] = {}

    def _resolve(self, module: str, name: str):
        mod = self._cache.get(module)
        if mod is None:
            try:
                mod = importlib.import_module(module)
            except Exception as exc:  # noqa: BLE001 - 模块本身导不进来也是问题
                self.fail(f"{module} 导入失败：{type(exc).__name__}: {exc}")
            self._cache[module] = mod
        return getattr(mod, name, None)

    def test_产品代码引用的每个PySide6符号都必须存在(self) -> None:
        checked = 0
        missing = []
        for rel, p in _product_py_files():
            for f, line, module, name in _qt_symbol_refs(
                p.read_text(encoding="utf-8", errors="replace"), rel
            ):
                checked += 1
                if self._resolve(module, name) is None:
                    missing.append(f"{f}:{line}  from {module} import {name}")
        print(f"[den] 解出 PySide6 符号引用 {checked} 处 / 产品文件若干")
        self.assertGreater(checked, 200, f"只解出 {checked} 处引用，判据大概失明了")
        self.assertEqual(missing, [], "这些符号在 PySide6 里不存在，运行到就是 ImportError：\n  "
                                      + "\n  ".join(missing))

    def test_判据自己能抓出不存在的符号(self) -> None:
        """阳性对照：解析与校验这条链本身必须有效。"""
        probe = "from PySide6.QtWidgets import QApplicationNonexistentSymbol\n"
        refs = list(_qt_symbol_refs(probe, Path("probe.py")))
        self.assertEqual(len(refs), 1, f"探针解出 {len(refs)} 条，解析没跑起来")
        _f, _line, module, name = refs[0]
        self.assertIsNone(self._resolve(module, name),
                          "不存在的符号居然被解出来了 —— 校验是空的")


if __name__ == "__main__":
    unittest.main()
