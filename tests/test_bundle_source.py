# -*- coding: utf-8 -*-
"""打包图单一真源的判据（ISS-203）：三方必须共用一份派生规则，且规则有牙。

旧状态是三份各自复刻的 AST 循环，其中 ``verify_cli_imports_packaged`` 用
``except ValueError: continue`` 静默跳过非法声明。这里既钉住「三方真的在调单一真源」，
也用临时树造三类非法声明验证硬校验会 ``SystemExit``（变异反证）。
"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入
import _bundle_source  # noqa: E402

CONSUMERS = (
    Path(BASE) / "build.spec",
    Path(HERE) / "verify_frozen_bundle.py",
    Path(HERE) / "verify_cli_imports_packaged.py",
)


def calls_single_source(src: str) -> bool:
    """文件里是否真的调用了 ``_bundle_source.bundle_names(...)``。"""
    tree = ast.parse(src)
    return any(isinstance(n, ast.Call)
               and isinstance(n.func, ast.Attribute)
               and n.func.attr == "bundle_names"
               and isinstance(n.func.value, ast.Name)
               and n.func.value.id == "_bundle_source"
               for n in ast.walk(tree))


class TestSingleSourceWiring(unittest.TestCase):
    def test_all_three_consumers_call_it(self):
        for p in CONSUMERS:
            with self.subTest(file=p.name):
                self.assertTrue(calls_single_source(p.read_text(encoding="utf-8")),
                                f"{p.name} 没有调用单一真源，仍在本地复刻 AST 规则")

    def test_wiring_lock_has_teeth(self):
        """反证：把调用删掉，接线锁必须转红（否则上一条恒真）。"""
        src = (Path(HERE) / "verify_frozen_bundle.py").read_text(encoding="utf-8")
        mutant = src.replace("_bundle_source.bundle_names(MODULES, REPO)",
                             "[]  # 变异：不再调用单一真源")
        self.assertNotEqual(mutant, src)
        self.assertTrue(calls_single_source(src))
        self.assertFalse(calls_single_source(mutant))

    def test_three_consumers_agree_on_real_repo(self):
        import verify_cli_imports_packaged as vcli
        import verify_frozen_bundle as vfrozen

        modules = Path(BASE) / "modules"
        from_source = _bundle_source.bundle_names(modules, Path(BASE))
        self.assertIsInstance(from_source, list)
        self.assertGreater(len(from_source), 0, "真仓必须派生出声明，否则判据空转")
        self.assertEqual(set(from_source), set(vfrozen.bundle_names()))
        self.assertEqual(set(from_source), set(vcli.derived_bundle()))
        self.assertIsInstance(vfrozen.bundle_names(), list,
                              "test_gate_honesty 的 patch 依赖 list 返回，改成 set 会假绿")


class TestDerivationIsStrict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "modules").mkdir()

    def _declare(self, folder: str, literal: str, target: str | None = None):
        d = self.root / "modules" / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "module_bundle.py").write_text(f"LAZY_IMPORTS = {literal}\n",
                                            encoding="utf-8")
        if target:
            rel = target.removeprefix("chudong_toolbox.").replace(".", os.sep) + ".py"
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# stub\n", encoding="utf-8")

    def _derive(self):
        return _bundle_source.bundle_names(self.root / "modules", self.root)

    def test_legal_tree_derives_all(self):
        """阳性：三份合法声明 + 对应模块文件都该被派生出来。"""
        for i in range(3):
            name = f"chudong_toolbox.modules.m{i}.engine"
            self._declare(f"m{i}", f"({name!r},)", name)
        self.assertEqual(len(self._derive()), 3)

    def test_illegal_prefix_raises(self):
        self._declare("a", "('modules.a.engine',)", "chudong_toolbox.modules.a.engine")
        with self.assertRaises(SystemExit):
            self._derive()

    def test_missing_module_raises(self):
        self._declare("a", "('chudong_toolbox.modules.a.ghost',)")
        with self.assertRaises(SystemExit):
            self._derive()

    def test_non_literal_raises(self):
        """专抓旧 `except ValueError: continue` 的静默跳过。"""
        self._declare("a", "SOME_OTHER_NAME")
        with self.assertRaises(SystemExit):
            self._derive()


if __name__ == "__main__":
    unittest.main(verbosity=2)
