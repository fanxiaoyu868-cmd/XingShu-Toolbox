# -*- coding: utf-8 -*-
"""`verify_backup_before_write` 的调用方裁决（ISS-095：存在量词 → 全称量词）。

旧判据是 `if not any(带备份 for 调用方 in 调用方们)`：**一个原语只要有一个调用方带备份，
其余调用方全部免检**。现场量过：15 个登记原语共 40 个直接调用方，其中 6 个自身没有任何
备份证据 —— 它们今天都说得通（还原路径 / 本身也是登记原语），但那是"整组兜过去的"，
不是逐个裁决过的。真正危险的形状是：明天有人往一个已登记的原语上**新加一个裸调用**，
旧闸一声不响地绿着 —— 而 ISS-069 / ISS-072 两笔真事故就是这个形状。

这里把判定抽成纯函数 `adjudicate_primitives(parsed, allowed, exempt)`，
于是每条分支都能用**合成 AST** 直接喂出来（不必改产品代码去演），
最后一条再把真仓库跑一遍 —— 那条就是"以后谁加裸调用会当场红"的凭据。
"""
import ast
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

import verify_backup_before_write as G  # noqa: E402

REL = "modules/demo/engine.py"
PRIM_KEY = f"{REL}::_write"
ALLOWED = {PRIM_KEY: (G.KIND_PRIMITIVE, "演示用原语")}


def parsed_of(src: str):
    return [(REL, ast.parse(src))]


def bare():
    """一个裸调用方：调原语，体内没有任何备份字样。"""
    return parsed_of("def _write(k, v):\n    return k\n\n\ndef apply_thing(k):\n"
                     "    return _write(k, 1)\n")


def guarded():
    return parsed_of("def _write(k, v):\n    return k\n\n\ndef apply_thing(k):\n"
                     "    backup_value(k)\n    return _write(k, 1)\n")


class TestAdjudicate(unittest.TestCase):
    def keys(self, problems):
        return " | ".join(problems)

    def test_bare_caller_is_a_problem(self):
        got = G.adjudicate_primitives(bare(), ALLOWED, {})
        self.assertEqual(len(got), 1, got)
        self.assertIn("apply_thing", self.keys(got))
        self.assertIn("既无备份动作", self.keys(got))

    def test_caller_with_backup_evidence_passes(self):
        self.assertEqual(G.adjudicate_primitives(guarded(), ALLOWED, {}), [])

    def test_caller_that_is_itself_an_allowed_site_passes(self):
        """调用方自己也是被逐条裁决过的站点 ⇒ 判据对它递归适用，不必重复带备份。

        三层形状：`apply_thing`（带备份）→ `_write_inner`（登记原语）→ `_write`（登记原语）。
        `_write` 的直接调用方 `_write_inner` 自己没有备份动作，这是**对的** ——
        备份责任在链顶，而 `_write_inner` 自己也会被同一判据查它的调用方。
        """
        src = ("def _write(k, v):\n    return k\n\n\n"
               "def _write_inner(k):\n    return _write(k, 1)\n\n\n"
               "def apply_thing(k):\n    backup_value(k)\n    return _write_inner(k)\n")
        allowed = dict(ALLOWED)
        allowed[f"{REL}::_write_inner"] = (G.KIND_PRIMITIVE, "内层包装")
        self.assertEqual(G.adjudicate_primitives(parsed_of(src), allowed, {}), [])

    def test_exempt_caller_passes_and_consumes_its_entry(self):
        got = G.adjudicate_primitives(bare(), ALLOWED, {f"{REL}::apply_thing": "还原路径"})
        self.assertEqual(got, [])

    def test_stale_exemption_is_a_problem(self):
        got = G.adjudicate_primitives(guarded(), ALLOWED, {f"{REL}::gone": "早就删了的调用方"})
        self.assertEqual(len(got), 1, got)
        self.assertIn("过期豁免", self.keys(got))
        self.assertIn("CALLER_EXEMPT", self.keys(got))

    def test_primitive_with_no_caller_at_all_is_a_problem(self):
        """全称判据自己也会留空档：零调用方的登记原语=清单在遮蔽死代码。"""
        src = "def _write(k, v):\n    return k\n"
        got = G.adjudicate_primitives(parsed_of(src), ALLOWED, {})
        self.assertEqual(len(got), 1, got)
        self.assertIn("没有任何调用方", self.keys(got))

    def test_same_named_private_in_other_file_does_not_count_as_caller(self):
        """`_write` 这种同名私有函数不许互相顶包（find_callers 只认同文件调用方）。"""
        other = [("modules/other/engine.py", ast.parse(
            "def use_it():\n    _write(1, 2)\n"))]
        got = G.adjudicate_primitives(other + [parsed_of("def _write(k, v):\n    return k\n")[0]],
                                      ALLOWED, {})
        self.assertEqual(len(got), 1, got)
        self.assertIn("没有任何调用方", self.keys(got))

    def test_restore_paths_in_the_real_repo_are_adjudicated(self):
        """真仓库现在必须**全部**逐个裁决过 —— 这条就是"以后加裸调用会当场红"的凭据。

        旧的存在量词判据在下面这些情况下会照样绿：新增一个不带备份、也不在任何清单里的
        调用方。这条断言把量词钉成全称。
        """
        problems = G.adjudicate_primitives(G._parse_all())
        self.assertEqual(problems, [], "有调用方没被逐个裁决：\n" + "\n".join(problems))

    def test_exempt_list_entries_all_exist_in_the_repo(self):
        """`CALLER_EXEMPT` 的每一条都必须真对应一个调用方（防清单腐坏）。"""
        parsed = G._parse_all()
        for key in G.CALLER_EXEMPT:
            rel, _, name = key.partition("::")
            hits = [c for c in G.find_callers(parsed, name, rel)]
            self.assertTrue(hits, f"豁免条目 {key} 已经没有对应调用方，该删")


if __name__ == "__main__":
    unittest.main(verbosity=2)
