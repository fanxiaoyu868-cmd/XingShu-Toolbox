r"""ISS-149 回归：配置边界的对象所有权（出去的是副本、进来的也是副本）。

三条缝隙对应三组断言：
① `get_config()` 只拷一级容器 ⇒ 二层结构（`import_config` 能从文件带进来）仍共享；
② `set_config(key, value)` 把调用方那个对象**按引用**存进 `_cache` ⇒ 调用方之后再改它，
   内存配置无声变化，下一次 `set_config(别的键)` 会把改过的内容写上磁盘；
③ 旧 docstring 说"浅拷贝，原地改会污染缓存"，既比实现悲观（一级其实拷过）又把责任
   推给调用方 ⇒ 文档与实现各说各话，下一次改动谁都说不清哪个是真的。
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何项目导入（ISS-038）

from chudong_toolbox.core import config as cfg_mod  # noqa: E402

CONFIG_PY = os.path.join(BASE, "chudong_toolbox", "core", "config.py")

NESTED = {
    "theme_mode": "dark",
    "scene_rules": [{"name": "电竞", "keys": ["power", "net"]}],
    "maps": {"outer": {"inner": 1}},
}


class _CfgBase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="jin_cfg_iso_")
        self.path = os.path.join(self.dir, "config.json")
        patches = [
            mock.patch.object(cfg_mod, "_config_path", return_value=Path(self.path)),
            mock.patch.object(cfg_mod, "_cache", None),
            mock.patch.object(cfg_mod, "_pruned_keys_done", True),   # 不回写，免噪声
            mock.patch.object(cfg_mod, "_FLUSH_SUPPRESSED", True),   # 不剪僵尸键（ISS-062/063）
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

    def seed(self, data: dict) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)


class TestOutboundIsolation(_CfgBase):
    def test_second_level_mutation_does_not_leak(self):
        self.seed(NESTED)
        first = cfg_mod.get_config()
        first["scene_rules"][0]["keys"].append("injected")
        first["maps"]["outer"]["inner"] = 99
        again = cfg_mod.get_config()
        self.assertEqual(again["scene_rules"][0]["keys"], ["power", "net"],
                         "二层 list[dict] 仍是共享对象")
        self.assertEqual(again["maps"]["outer"]["inner"], 1)

    def test_pollution_reaches_disk_via_next_write(self):
        """污染真正的危害是"上磁盘"，所以判据必须走到那一步，不能只看文件当下没变。

        第一版这条只断言"改完 get_config 的返回值后磁盘没变" —— 反证时它**两档变异都不红**，
        因为没有第二次写盘去把脏值带出去；那是一条没有牙的断言（本仓的老规矩：
        新写的判据第一次没红，先怀疑它是空的）。现在按真实危害链补：改脏 → 再 set 别的键 →
        检查磁盘上那个**没被人写过的键**。
        """
        self.seed(NESTED)
        cfg = cfg_mod.get_config()
        cfg["scene_rules"].append({"name": "幽灵", "keys": []})
        cfg["maps"]["outer"]["inner"] = 777
        self.assertTrue(cfg_mod.set_config("theme_mode", "light"),
                        "第二次写盘应当成功")
        on_disk = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(on_disk["scene_rules"], NESTED["scene_rules"],
                         "无人写过 scene_rules，磁盘却被上一次读取的脏副本带了出去")
        self.assertEqual(on_disk["maps"], {"outer": {"inner": 1}})
        self.assertEqual(on_disk["theme_mode"], "light")

    def test_two_calls_do_not_share_any_container(self):
        self.seed(NESTED)
        a = cfg_mod.get_config()
        b = cfg_mod.get_config()
        self.assertIsNot(a, b)
        self.assertIsNot(a["scene_rules"], b["scene_rules"])
        self.assertIsNot(a["scene_rules"][0], b["scene_rules"][0])
        self.assertIsNot(a["maps"]["outer"], b["maps"]["outer"])


class TestInboundIsolation(_CfgBase):
    def test_mutating_value_after_set_config_does_not_change_cache(self):
        """这是活路径的形状：调用方手里的 list 之后被改，配置不能跟着变。"""
        rules = [{"name": "电竞", "on": True}]
        self.assertTrue(cfg_mod.set_config("scene_rules", rules))
        rules[0]["on"] = False
        rules.append({"name": "被塞进来的", "on": True})
        self.assertEqual(cfg_mod.get_config()["scene_rules"],
                         [{"name": "电竞", "on": True}],
                         "缓存被调用方的对象污染了")

    def test_next_set_config_does_not_write_stale_mutation(self):
        rules = [{"name": "电竞", "on": True}]
        cfg_mod.set_config("scene_rules", rules)
        rules.clear()                       # 调用方之后把自己那份清空
        cfg_mod.set_config("theme_mode", "light")   # 下一次写盘
        on_disk = json.loads(Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(on_disk["scene_rules"], [{"name": "电竞", "on": True}],
                         "无人写过 scene_rules，磁盘内容却跟着调用方的对象变了")
        self.assertEqual(on_disk["theme_mode"], "light")


class TestDocAndShapeAgree(_CfgBase):
    def test_docstring_claims_the_deep_copy(self):
        """只钉"文档必须声明这是深拷贝"这一条正向断言。

        刻意**不做**负向子串搜索（比如"docstring 里不许出现『污染缓存』字样"）——
        新文案为了说明改了什么会把旧写法引号里复述一遍，负向搜索会在合法散文上假红。
        本仓已经为这件事付过三次学费（ISS-058 的反洗钱回归、ISS-067 的 `reg_state`、
        P0-4 的门禁），判代码用 AST、判文档只做正向断言。
        行为层面的真判据在上两组：`TestOutboundIsolation` / `TestInboundIsolation`。
        """
        doc = cfg_mod.get_config.__doc__ or ""
        self.assertIn("深拷贝", doc,
                      "get_config 的 docstring 没说明它给的是深拷贝 —— 边界保证要写出来才用得上")

    def test_single_boundary_helper_used_both_ways(self):
        tree = ast.parse(Path(CONFIG_PY).read_text(encoding="utf-8"))
        defs = [n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_copy_cfg"]
        self.assertEqual(len(defs), 1, "_copy_cfg 必须只有一份定义")
        # get_config 与 set_config 都必须经过这道拷贝，否则对象所有权又漏一个方向
        for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)]:
            if fn.name in ("get_config", "set_config"):
                calls = [ast.unparse(c) for c in ast.walk(fn) if isinstance(c, ast.Call)]
                self.assertTrue(any(c.startswith("_copy_cfg(") for c in calls),
                                f"{fn.name} 不再经过 _copy_cfg：对象所有权边界被打穿了")


class TestExistingGettersUnchanged(_CfgBase):
    def test_favorites_roundtrip_still_works(self):
        self.seed({"favorites": ["首页总览", "设置"]})
        self.assertEqual(cfg_mod.get_favorites(), ["首页总览", "设置"])
        src = ["首页总览"]
        cfg_mod.set_favorites(src)
        src.append("不该出现")
        self.assertEqual(cfg_mod.get_favorites(), ["首页总览"])

    def test_string_list_normalizes_old_shape(self):
        self.seed({"favorites": "首页总览"})   # 旧格式：字符串而不是列表
        self.assertEqual(cfg_mod.get_favorites(), [])


if __name__ == "__main__":
    unittest.main()
