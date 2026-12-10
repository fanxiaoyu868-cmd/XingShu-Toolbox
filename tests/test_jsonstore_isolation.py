r"""ISS-146 / ISS-147：`core/jsonstore.py` 两条底层缺陷的回归。

- **ISS-146（活缺陷）**：`save_json_safe` 的 docstring 写「失败记日志并返回 False，不抛」，
  实现只捕 `OSError`。实测 `TypeError`（数据里有不可序列化对象）与
  `UnicodeEncodeError`（值里有落单代理字符）都会从缝隙穿出去 —— 而调用方（含 GUI 线程里的
  槽函数）是按"不抛"在写的。
- **ISS-147（埋着的雷）**：`load_json_cached` 把缓存里的对象**按引用**交出去，
  调用方就地修改会污染缓存，于是内存说"已改"而盘上没改，TTL 窗口内所有后续读取者
  都拿到被改脏的数据。当前三个读取点（gamesession / scheduler / power）都把元素
  拷进新容器、没有改顶层，所以**没有活的错误行为**；但内层 dict 对象是共享的
  （`out.append(it)`），任何后续就地改元素就会踩中 —— 修在踩中之前。

两条都要求"反证能红"：把修复拿掉，本文件的对应用例必须失败。
"""
from __future__ import annotations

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

from chudong_toolbox.core import jsonstore  # noqa: E402


class _TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="jin_jsonstore_")
        jsonstore.clear_json_cache()
        self.addCleanup(jsonstore.clear_json_cache)

    def path(self, name="a.json") -> str:
        return os.path.join(self.dir, name)

    def write_raw(self, obj, path) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)

    def read_raw(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)


class TestSaveJsonSafeNeverRaises(_TmpCase):
    def test_unserializable_object_returns_false_and_names_the_type(self):
        p = self.path()
        self.write_raw({"keep": 1}, p)
        logs = []
        ok = jsonstore.save_json_safe(p, {"x": object()}, logger=mock.Mock(
            warning=lambda *a: logs.append(" ".join(str(i) for i in a))))
        self.assertFalse(ok, "不可序列化必须返回 False 而不是抛")
        self.assertTrue(logs, "失败必须留痕，不能静默吞")
        self.assertIn("TypeError", logs[0], "日志必须写出异常类型（数据 bug ≠ 磁盘故障）")
        # 原文件不能因为一次失败的写入而被毁掉或留下半截
        self.assertEqual(self.read_raw(p), {"keep": 1})

    def test_lone_surrogate_returns_false_and_names_the_type(self):
        p = self.path("b.json")
        self.write_raw({"keep": 1}, p)
        seen = []

        class Log:
            def warning(self, *a):
                seen.append(" ".join(str(i) for i in a))

        self.assertFalse(jsonstore.save_json_safe(p, {"x": "\ud800"}, logger=Log()))
        self.assertTrue(any("UnicodeEncodeError" in s for s in seen), seen)
        self.assertEqual(self.read_raw(p), {"keep": 1})

    def test_no_temp_files_left_behind(self):
        p = self.path("c.json")
        self.write_raw({"keep": 1}, p)
        jsonstore.save_json_safe(p, {"x": object()}, logger=mock.Mock(warning=lambda *a: None))
        leftovers = [n for n in os.listdir(self.dir) if n.startswith(".tmp-")]
        self.assertEqual(leftovers, [], f"失败的写入留下了临时文件：{leftovers}")

    def test_disk_error_still_returns_false(self):
        """OSError 那条老路径行为不变（原来就能兜住），别把它改坏。

        落点选「目标是一个已存在的目录」：`os.replace(文件, 目录)` 在本机必失败。
        （第一版我拿"父目录不存在"当磁盘错误 —— 那是错的，`save_json` 会
        `os.makedirs(..., exist_ok=True)`，那次写入其实成功了，返回 True。）
        """
        blocker = os.path.join(self.dir, "blocked")
        os.makedirs(blocker)
        seen = []
        ok = jsonstore.save_json_safe(blocker, {"a": 1}, logger=mock.Mock(
            warning=lambda *a: seen.append(" ".join(str(i) for i in a))))
        self.assertFalse(ok, "目标不可替换时必须返回 False")
        self.assertTrue(seen, "磁盘错误同样要留痕")
        self.assertTrue(any(("OSError" in s) or ("WinError" in s) or ("Error" in s)
                            for s in seen), seen)

    def test_strict_save_json_still_raises(self):
        """严格版必须照旧抛 —— F2「未备份即拒写」那条链依赖它。

        没有这条断言，把 safe 版放宽成"什么都不抛"就顺手把严格版的语义也毁掉了，
        而调用方看不见。
        """
        p = self.path("strict.json")
        with self.assertRaises(TypeError):
            jsonstore.save_json(p, {"x": object()})


class TestCachedReadReturnsCopy(_TmpCase):
    def test_mutating_result_does_not_leak_into_next_read(self):
        p = self.path("d.json")
        self.write_raw({"a": 1, "nested": {"k": [1, 2]}}, p)
        first = jsonstore.load_json_cached(p)
        first["a"] = 999
        second = jsonstore.load_json_cached(p)
        self.assertEqual(second["a"], 1, "TTL 窗口内的第二次读取必须仍是盘上的值")
        self.assertIsNot(first, second, "缓存不得把同一个可变对象交给两个调用方")

    def test_inner_mutation_does_not_leak_either(self):
        """真实形状是"元素被 append 进新列表后就地改元素"（scheduler 的 `out.append(it)`）。"""
        p = self.path("e.json")
        self.write_raw([{"id": 1, "state": "on"}], p)
        got = jsonstore.load_json_cached(p)
        item = got[0]
        item["state"] = "off"
        again = jsonstore.load_json_cached(p)
        self.assertEqual(again[0]["state"], "on", "内层对象也必须独立")
        self.assertEqual(self.read_raw(p), [{"id": 1, "state": "on"}])

    def test_cache_still_short_circuits_disk_reads(self):
        """修副本不能把缓存修成摆设：TTL 内第二次不得再触盘。"""
        p = self.path("f.json")
        self.write_raw({"a": 1}, p)
        jsonstore.load_json_cached(p)
        real = jsonstore.load_json

        def counting(*a, **kw):
            calls.append(1)
            return real(*a, **kw)

        calls: list = []
        with mock.patch.object(jsonstore, "load_json", counting):
            first = jsonstore.load_json_cached(p)
            second = jsonstore.load_json_cached(p)
        self.assertEqual(calls, [], "命中缓存时不该再调 load_json")
        self.assertEqual(first, second)
        self.assertIsNot(first, second)

    def test_external_write_invalidates_by_mtime(self):
        """外部改了文件（mtime 变）⇒ 缓存必须让路，这是原有语义，不许被副本改造破坏。"""
        p = self.path("g.json")
        self.write_raw({"v": 1}, p)
        self.assertEqual(jsonstore.load_json_cached(p)["v"], 1)
        self.write_raw({"v": 2}, p)
        with mock.patch.object(jsonstore.os.path, "getmtime",
                               return_value=os.path.getmtime(p) + 5):
            self.assertEqual(jsonstore.load_json_cached(p)["v"], 2)


if __name__ == "__main__":
    unittest.main()
