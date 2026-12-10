# -*- coding: utf-8 -*-
"""程序完整性自检测试：摘要棘轮必须有效，冻结态不许假称通过。

不建 QApplication、不写系统；临时目录造树，摘要用 mock 注入以隔离真实仓库。
"""
from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.path.join(HERE, ".."))
PKG_ROOT = os.path.dirname(BASE)
sys.path.insert(0, PKG_ROOT)
sys.path.insert(0, HERE)

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import integrity  # noqa: E402

CLI_PY = Path(BASE) / "core" / "framework" / "cli.py"
GEN_TOOL = Path(BASE) / "tools" / "gen_integrity.py"


class TestManifestRatchet(unittest.TestCase):
    def test_every_protected_file_has_a_digest(self):
        self.assertEqual(set(integrity.EXPECTED_SOURCE_DIGESTS),
                         set(integrity.PROTECTED_SOURCES))
        for rel, h in integrity.EXPECTED_SOURCE_DIGESTS.items():
            self.assertEqual(len(h), 64, f"{rel} 的摘要不是 sha256")

    def test_manifest_matches_disk(self):
        """核心棘轮：改了受保护文件却不重生成摘要 => 测试失败。"""
        for rel, expected in integrity.EXPECTED_SOURCE_DIGESTS.items():
            with self.subTest(file=rel):
                p = Path(BASE) / rel
                self.assertTrue(p.is_file(), f"{rel} 不存在")
                self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),
                                 expected)

    def test_gen_tool_check_agrees_with_disk(self):
        rc = subprocess.run([sys.executable, str(GEN_TOOL), "--check"],
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)


class TestVerifySources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for rel in integrity.PROTECTED_SOURCES:
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("original", encoding="utf-8")
        self.digests = {
            rel: hashlib.sha256(b"original").hexdigest()
            for rel in integrity.PROTECTED_SOURCES
        }

    def _verify(self, **kw):
        with mock.patch.object(integrity, "EXPECTED_SOURCE_DIGESTS", self.digests):
            return integrity.verify_sources(self.root, **kw)

    def test_untouched_tree_passes(self):
        r = self._verify()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "full")
        self.assertEqual(len(r["matched"]), len(integrity.PROTECTED_SOURCES))

    def test_tampered_file_is_detected(self):
        target = integrity.PROTECTED_SOURCES[0]
        (self.root / target).write_text("tampered", encoding="utf-8")
        r = self._verify()
        self.assertFalse(r["ok"])
        self.assertIn(target, r["mismatched"])

    def test_missing_file_is_a_failure_not_a_pass(self):
        missing_rel = next(iter(integrity.PROTECTED_SOURCES))
        (self.root / missing_rel).unlink()
        r = self._verify()
        self.assertFalse(r["ok"])
        expected_mode = ("unavailable" if len(integrity.PROTECTED_SOURCES) == 1
                         else "partial")
        self.assertEqual(r["mode"], expected_mode)
        self.assertIn(missing_rel, r["missing"])

    def test_all_missing_is_unavailable(self):
        with mock.patch.object(integrity, "EXPECTED_SOURCE_DIGESTS", self.digests):
            r = integrity.verify_sources(self.root / "no_such_dir")
        self.assertEqual(r["mode"], "unavailable")
        self.assertFalse(r["ok"])


class TestRuntime(unittest.TestCase):
    def test_real_repo_passes(self):
        r = integrity.verify_runtime(BASE)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["runtime_ok"])
        self.assertEqual(r["mode"], "source")

    def test_broken_runtime_modules_fail_in_frozen_mode(self):
        with mock.patch.object(integrity, "verify_sources",
                               return_value={"mode": "unavailable", "ok": False,
                                             "matched": [], "mismatched": [],
                                             "missing": list(integrity.PROTECTED_SOURCES)}), \
                mock.patch.object(integrity, "_core_modules_intact", return_value=False):
            r = integrity.verify_runtime(BASE)
        self.assertEqual(r["mode"], "frozen")
        self.assertFalse(r["runtime_ok"])
        self.assertFalse(r["ok"])

    def test_frozen_mode_does_not_claim_source_check(self):
        """冻结态读不到源码：只报运行模块校验，不许把 mode 写成 source。"""
        with mock.patch.object(integrity, "verify_sources",
                               return_value={"mode": "unavailable", "ok": False,
                                             "matched": [], "mismatched": [],
                                             "missing": list(integrity.PROTECTED_SOURCES)}):
            r = integrity.verify_runtime(BASE)
        self.assertEqual(r["mode"], "frozen")
        self.assertEqual(r["source_mode"], "unavailable")
        self.assertTrue(r["ok"])


class TestCliWiring(unittest.TestCase):
    def setUp(self):
        self.src = CLI_PY.read_text(encoding="utf-8")

    def test_command_is_registered_and_documented(self):
        self.assertIn('("--integrity", _cmd_integrity)', self.src)
        self.assertIn("--integrity [--json]", self.src)
        self.assertIn("def _cmd_integrity", self.src)
        self.assertIn("verify_runtime()", self.src)

    def test_runtime_ok_is_visible(self):
        seg = self._integrity_cmd_source()
        self.assertIn("runtime_ok", seg, "命令没展示核心模块状态")
        self.assertIn('"runtime_ok": bool(r["runtime_ok"])', seg,
                      "JSON 输出没带 runtime_ok")

    def _integrity_cmd_source(self) -> str:
        tree = ast.parse(self.src)
        fn = next((n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef)
                   and n.name == "_cmd_integrity"), None)
        self.assertIsNotNone(fn, "找不到 _cmd_integrity")
        return ast.get_source_segment(self.src, fn) or ""

    def test_wiring_lock_has_teeth(self):
        seg = self._integrity_cmd_source()
        self.assertTrue("verify_runtime()" in seg, "真实实现没接自检函数")
        mutant = seg.replace("    r = verify_runtime()", "    r = {'ok': True}")
        self.assertNotEqual(mutant, seg, "变异没生效")
        self.assertFalse("verify_runtime()" in mutant)


if __name__ == "__main__":
    unittest.main(verbosity=2)
