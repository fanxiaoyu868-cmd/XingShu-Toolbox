r"""ISS-148 回归：配置的原子写只剩一份实现（`core/jsonstore.save_json`）。

背景：`core/config.py` 里曾各有一份"定名 `.tmp` + `os.replace`"的私有实现（`_write_config`、
`reset_config`、`import_config` 共三处），而公共原语比它们多两样东西：
① 临时文件是 `mkstemp` 随机名（定名会让两个写者写同一个 `.tmp` 再各自 replace）；
② 写完 `fsync`（jsonstore 的 docstring 明写它存在的理由就是"别把备份写成半截 JSON"）。
本文件把"只剩一份实现"钉成结构判据，并钉住三份副本各自缺失的那两样。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何项目导入（ISS-038）

from chudong_toolbox.core import config as cfg_mod  # noqa: E402
from chudong_toolbox.core import jsonstore  # noqa: E402

CONFIG_PY = os.path.join(BASE, "chudong_toolbox", "core", "config.py")


def read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def read_json(path: str):
    return json.loads(read_bytes(path).decode("utf-8"))


class TestOnlyOneWriter(unittest.TestCase):
    """结构判据：config.py 不得再自己拼临时文件或调 os.replace。"""

    @classmethod
    def setUpClass(cls) -> None:
        with open(CONFIG_PY, encoding="utf-8") as f:
            cls.src = f.read()
        cls.tree = ast.parse(cls.src)

    def _calls(self, dotted: str) -> list:
        out = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == dotted:
                out.append(node)
        return out

    def test_no_os_replace_left(self):
        self.assertEqual(self._calls("os.replace"), [],
                         "config.py 里又出现自制的 os.replace ⇒ 原子写长出第二份实现")

    def test_no_fixed_temp_filename_pattern(self):
        self.assertNotIn('.tmp"', self.src,
                         "定名 .tmp 回来了：并发写者会共用同一个临时文件")
        self.assertNotIn("with_name(", self.src)

    def test_uses_the_shared_primitive(self):
        self.assertEqual(len(self._calls("save_json")), 1,
                         "应当只由 _write_config 一处调用公共原语（三份副本收口成一份）")
        self.assertIn("from .jsonstore import save_json", self.src)


class TestWriterBehavior(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="jin_cfgw_")
        self.path = os.path.join(self.dir, "config.json")
        self._p = mock.patch.object(cfg_mod, "_config_path", return_value=__import__(
            "pathlib").Path(self.path))
        self._p.start()
        self.addCleanup(self._p.stop)

    def test_writes_utf8_json_with_real_values(self):
        self.assertTrue(cfg_mod._write_config({"theme": "暗色", "n": 1}))
        raw = read_bytes(self.path)
        self.assertNotIn(b"\\u", raw, "中文不该被转义成 \\uXXXX")
        self.assertEqual(json.loads(raw.decode("utf-8")), {"theme": "暗色", "n": 1})

    def test_fsync_actually_called(self):
        """收敛到公共原语的**实质收益**：配置也进 fsync 了。

        没有这条断言，"改成走 jsonstore" 可以静默退化成"换一份同样不 fsync 的实现"。
        """
        with mock.patch("os.fsync") as fsync:
            self.assertTrue(cfg_mod._write_config({"a": 1}))
        self.assertGreaterEqual(fsync.call_count, 1,
                                "配置写入必须落稳（fsync），这正是原私有实现缺的那一样")

    def test_temp_file_is_unnamed_and_cleaned(self):
        seen = {}
        real_mkstemp = tempfile.mkstemp

        def spy(*a, **kw):
            fd, tmp = real_mkstemp(*a, **kw)
            seen.setdefault("tmp", []).append(os.path.basename(tmp))
            return fd, tmp

        with mock.patch.object(jsonstore.tempfile, "mkstemp", side_effect=spy):
            self.assertTrue(cfg_mod._write_config({"a": 1}))
        self.assertEqual(len(seen["tmp"]), 1)
        self.assertTrue(seen["tmp"][0].startswith(".tmp-"),
                        f"临时文件应当是随机名，实际 {seen['tmp'][0]!r}")
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [],
                         "不得留下定名 .tmp")
        self.assertEqual(os.listdir(self.dir), ["config.json"])

    def test_falls_back_to_direct_write_when_atomic_fails(self):
        """重定向目录 / 同步盘让 replace 失败时，退回直接写（原语义，不许丢）。"""
        warned = []
        with mock.patch.object(cfg_mod, "logger", mock.Mock(
                warning=lambda *a: warned.append(" ".join(str(i) for i in a)))), \
                mock.patch.object(cfg_mod, "save_json",
                                  side_effect=OSError("replace denied")):
            self.assertTrue(cfg_mod._write_config({"a": 2}))
        self.assertEqual(read_json(self.path), {"a": 2})
        self.assertTrue(any("退回直接写" in w for w in warned), warned)

    def test_returns_false_when_both_paths_fail(self):
        """两条路都不成 ⇒ False（这正是 ISS-105「设置没落盘也别说已保存」的依据）。"""
        blocked = os.path.join(self.dir, "blocked")
        os.makedirs(blocked)
        with mock.patch.object(cfg_mod, "_config_path", return_value=__import__(
                "pathlib").Path(blocked)), \
                mock.patch.object(cfg_mod, "save_json", side_effect=OSError("nope")), \
                mock.patch.object(cfg_mod, "logger", mock.Mock(warning=lambda *a: None)):
            self.assertFalse(cfg_mod._write_config({"a": 3}))

    def test_reset_reports_failure_without_leaking_internals(self):
        with mock.patch.object(cfg_mod, "_write_config", return_value=False):
            r = cfg_mod.reset_config()
        self.assertIn("ok", r)
        self.assertFalse(r["ok"])
        self.assertIn("配置没能写进磁盘", r["msg"])

    def test_import_rejects_non_dict_and_reports_failure(self):
        src = os.path.join(self.dir, "in.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump([1, 2], f)
        self.assertFalse(cfg_mod.import_config(src)["ok"])
        with open(src, "w", encoding="utf-8") as f:
            json.dump({"theme": "亮色"}, f)
        with mock.patch.object(cfg_mod, "_write_config", return_value=False):
            r = cfg_mod.import_config(src)
        self.assertFalse(r["ok"])
        self.assertIn("配置没能写进磁盘", r["msg"])


if __name__ == "__main__":
    unittest.main()
