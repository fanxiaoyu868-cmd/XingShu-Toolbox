# -*- coding: utf-8 -*-
"""服务型声明的单元判据（三期 manifest 统一，2026-10-08）。

门禁（`verify_service_manifest.py`）在**真仓库**上做字段级双向核对；这里钉四件
它不适合做的事：

1. **判据函数本身**用合成输入逐条测（门禁里那几例阳性对照只证明"有判别力"，
   证明不了每一条字段各自的边界）；
2. **数据基元**：非法 backup_kind / 自指编排必须在构造期抛（声明层的护栏）；
3. **并存契约**：14 个页面模块同时有 PAGE 与 SERVICE，两个声明都在且互不干扰；
4. **删文件的限定名口径**（ISS-169）：真删除仍被抓、`list.remove` / `widget.move` 不再被抓，
   以及"当前仓库上收紧不改变任何模块判定"的等价性（分母 32）。

不重复门禁的扫描逻辑——同一个判据跑两遍是浪费，两边都测同一段代码才是浪费。
"""
from __future__ import annotations

import importlib
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

from chudong_toolbox.core.framework.descriptor import (  # noqa: E402
    BACKUP_KINDS,
    ServiceDescriptor,
)

_PAGES = ("dashboard", "dlss", "power", "network", "tweaks", "cleanup", "settings")
#: color / sched / feedback / revkit 并入中心页签，不单列 PAGE
_PAGE_MODULES_CARRY_BOTH = _PAGES


def service_title_violations(cls) -> list[str]:
    """反向锁本体（ISS-189）：`ServiceDescriptor` 不许再携带人类可读名。"""
    import dataclasses

    names = {f.name for f in dataclasses.fields(cls)}
    return [] if "title" not in names else [f"{cls.__name__} 又有了 title 字段"]


def page_name_violations(pairs, expected=7) -> list[str]:
    """正向锁本体：``pairs`` 是 ``[(模块名, PAGE.title 或 None)]``。

    为什么必须有这条：只跑反向锁的话，"顺手把 `PAGE.title` 也删掉"会让它以前两处都
    "没有 title"的姿态**通过** —— 而 `PAGE.title` 是 14 个页面导航名的唯一来源（ISS-196 后）。
    分母 `expected` 写死在被测面之外，不许从产品侧现算（自指分母是登记过的老形状）。
    """
    out = []
    named = [(m, t) for m, t in pairs if t is not None]
    if len(named) != expected:
        out.append(f"带名字的页面数 {len(named)} ≠ {expected}")
    for m, t in named:
        if not t.strip():
            out.append(f"{m} 的 PAGE.title 是空白")
    return out


class TestDescriptorGuards(unittest.TestCase):
    """声明层护栏：坏声明必须在构造期抛，而不是等门禁来抓。"""

    def test_unknown_backup_kind_raises(self):
        with self.assertRaises(ValueError):
            ServiceDescriptor(id="x", backup_kind="cloud")
        self.assertEqual(set(BACKUP_KINDS), {"disk", "module", "none"})

    def test_self_orchestration_raises(self):
        with self.assertRaises(ValueError):
            ServiceDescriptor(id="x", orchestrates=("x",))

    def test_empty_id_raises(self):
        with self.assertRaises(ValueError):
            ServiceDescriptor(id="")


class TestCheckFunction(unittest.TestCase):
    """判据函数 check() 的逐条单元测试（合成输入，不碰真仓库）。"""

    def setUp(self):
        import verify_service_manifest as V  # 与本文件同目录

        self.V = V

    def _facts(self, text: str) -> dict:
        return self.V.facts("synthetic", files=[], extra_texts={"t": text})

    def test_write_declared_and_present_passes(self):
        f = self._facts("from ...core.registry import write_value\nwrite_value(0,'a','b',1,4)\n")
        d = ServiceDescriptor(id="synthetic", writes_system=True,
                              requires_admin=False)
        # 有写原语但声明不需要管理员 → 引用了 is_admin 才是事实
        self.assertEqual(self.V.check(d, f), [])

    def test_write_present_but_not_declared_fails(self):
        f = self._facts("import winreg\nwinreg.SetValueEx(k, 'v', 0, 4, 1)\n")
        d = ServiceDescriptor(id="synthetic")
        self.assertTrue(self.V.check(d, f), "漏声明必须被抓")

    def test_admin_flag_is_double_checked_for_writers(self):
        f = self._facts("from ...core.registry import write_value\n"
                        "from ...core.admin import is_admin\n")
        d = ServiceDescriptor(id="synthetic", writes_system=True,
                              requires_admin=False)
        self.assertTrue(self.V.check(d, f), "写系统模块声称不需要管理员却没有事实依据")

    def test_backup_primitives_cover_run_txn_family(self):
        """peripheral 经 rt/_common 的 run_txn_apply 落备份——判据必须认它。"""
        f = self._facts("from ..tweaks.rt._common import run_txn_apply\nrun_txn_apply('x','y',[])\n")
        self.assertIn("run_txn_apply", f["backup"])

    def test_backup_kind_none_but_primitives_present_fails(self):
        f = self._facts("from ...core.backup_store import save_backup\nsave_backup('p', {})\n")
        d = ServiceDescriptor(id="synthetic", backup_kind="none")
        self.assertTrue(self.V.check(d, f))

    def test_module_backup_kind_requires_notes(self):
        d = ServiceDescriptor(id="synthetic", backup_kind="module")
        self.assertTrue(self.V.check(d, self._facts("x = 1\n")),
                        "自建凭据必须在 notes 里写清落点")
        d2 = ServiceDescriptor(id="synthetic", backup_kind="module",
                               notes="快照落 snapshot_dir")
        self.assertEqual(self.V.check(d2, self._facts("x = 1\n")), [])

    def test_external_command_alias_import_is_caught(self):
        f = self._facts("import subprocess as _s\n")
        self.assertTrue(f["ext"])
        d = ServiceDescriptor(id="synthetic", uses_external_commands=False)
        self.assertTrue(self.V.check(d, f))


class TestRealDeclarations(unittest.TestCase):
    """真仓库的完整性与并存契约（字段核对属门禁，这里只钉形状）。"""

    def _module_dirs(self):
        import verify_service_manifest as V

        return V._module_dirs()

    def test_every_module_has_a_service_declaration(self):
        import verify_service_manifest as V

        dirs = self._module_dirs()
        self.assertGreaterEqual(len(dirs), 20, "分母塌了，判据没意义")
        missing = [m for m in dirs if V._load_service(m) is None]
        self.assertEqual(missing, [], f"这些模块没有 SERVICE 声明：{missing}")

    def test_ids_unique_and_match_directory(self):
        import verify_service_manifest as V

        seen = {}
        for m in self._module_dirs():
            d = V._load_service(m)
            if d is None:
                continue
            self.assertEqual(d.id, m)
            self.assertNotIn(d.id, seen, f"id 重复：{d.id}")
            seen[d.id] = m

    def test_page_modules_carry_both_declarations(self):
        """14 个页面模块：PAGE 与 SERVICE 并存，互不干扰。"""
        for mid in _PAGE_MODULES_CARRY_BOTH:
            with self.subTest(module=mid):
                mod = importlib.import_module(f"chudong_toolbox.modules.{mid}.manifest")
                self.assertTrue(hasattr(mod, "PAGE"), f"{mid} 少了 PAGE")
                self.assertTrue(hasattr(mod, "SERVICE"), f"{mid} 少了 SERVICE")

    def test_服务型声明不带_title_而界面名只有_PAGE_title_一处(self):
        """ISS-189 的收口形状：`ServiceDescriptor` 不再携带人类可读名。

        两条断言都要，缺一条就还能悄悄退回原样：

        * **字段本身不许回来**（`dataclasses.fields` 里不能有 `title`）—— 只核 manifest
          的写法抓不到"同时把 dataclass 字段加回来"这种改法；
        * **活着的名字必须仍然非空**，且 PAGE 声明数要等于 15 —— 否则"把界面名也一起删了"
          这种形状会让上面那条断言以"两边都没有 title"的方式**通过**。
        """
        import dataclasses

        import verify_service_manifest as V
        from chudong_toolbox.core.framework.descriptor import PageDescriptor, ServiceDescriptor

        self.assertEqual(service_title_violations(ServiceDescriptor), [],
                         "ISS-189：SERVICE 又带回名字字段了")
        self.assertIn("title", {f.name for f in dataclasses.fields(PageDescriptor)},
                      "PAGE.title 是界面名的唯一来源，不许一起删掉")

        pairs = []
        for m in self._module_dirs():
            d = V._load_service(m)
            if d is not None:
                self.assertFalse(hasattr(d, "title"), f"{m} 的 SERVICE 实例仍带 title")
            mod = importlib.import_module(f"chudong_toolbox.modules.{m}.manifest")
            pg = getattr(mod, "PAGE", None)
            pairs.append((m, pg.title if pg is not None else None))
        self.assertEqual(page_name_violations(pairs), [],
                         "界面名这一面出问题（空白 / 数量不是 14）")

    def test_manifest_does_not_import_panel(self):
        """懒加载契约：manifest 里不许出现 panel / PySide6 导入。"""
        import verify_service_manifest as V

        for m in self._module_dirs():
            self.assertEqual(V.check_manifest_contract(m), [], f"{m} 的 manifest 违反契约")


class TestFileEvidence(unittest.TestCase):
    """删文件取证的**限定名**口径（ISS-169）。双向都要有牙。

    收紧一个取证口径最便宜的死法是"把假阳性换成假阴性"：`pool.remove(lead)` 不再
    被报成删文件了，但如果 `entry.unlink()`（真的是删文件）也一起看不见，
    门禁就从"错得响"变成"错得静"。所以这个类同时钉三个方向：
    真删除仍被抓 / 歧义名不再被抓 / **只写歧义名却声明删文件仍然要红**。
    """

    def setUp(self):
        import verify_service_manifest as V

        self.V = V

    def _facts(self, text: str) -> dict:
        return self.V.facts("synthetic", files=[], extra_texts={"t": text})

    def test_qualified_deletes_are_evidence(self):
        for src, want in (
            ("import os\nos.remove(p)\n", "remove"),
            ("import shutil\nshutil.rmtree(d)\n", "rmtree"),
            ("import shutil\nshutil.move(a, b)\n", "move"),
            ("from pathlib import Path\nPath(p).unlink()\n", "unlink"),
            ("import os as _os\n_os.remove(p)\n", "remove"),          # 别名导入
            ("from shutil import rmtree\nrmtree(d)\n", "rmtree"),      # 裸名但来自 shutil
        ):
            with self.subTest(src=src.strip()):
                self.assertIn(want, self._facts(src)["file"],
                              f"真删除必须算证据：{src!r}")

    def test_ambiguous_names_are_not_evidence_but_stay_visible(self):
        f = self._facts("pool.remove(lead)\nself.move(0, 0)\nwidget.move(x, y)\n"
                        "seen.remove(k)\n")
        self.assertEqual(f["file"], set(), "列表/集合方法与 Qt 控件的 move 不是删文件")
        self.assertEqual(f["file_ambiguous"], {"remove", "move"},
                         "放过要留痕：不留痕的话，下一个人只会以为这些名字没出现过")

    def test_method_on_unknown_receiver_is_not_evidence(self):
        """`self._state.remove(k)` 这种链根是 `self` —— 与磁盘无关。"""
        f = self._facts("class A:\n    def m(self):\n        self._pool.remove(1)\n")
        self.assertEqual(f["file"], set())

    def test_unambiguous_names_count_on_any_receiver(self):
        """收紧**不许**把"接收者类型推不出来"变成漏报：`unlink` / `rmtree` 这些名字
        在 Python 与 Windows API 里只有一个含义，本仓真实存在 `entry.unlink()`
        （`modules/tweaks/cleanup.py`、`modules/champion/psocleaner.py`）。"""
        for src in ("for entry in items:\n    entry.unlink()\n",
                    "item.unlink()\n",
                    "queue.rmtree(x)\n"):
            with self.subTest(src=src.strip()):
                self.assertTrue(self._facts(src)["file"],
                                f"非歧义名不该因为推不出接收者而消失：{src!r}")

    def test_overclaim_on_ambiguous_only_fails(self):
        f = self._facts("pool.remove(lead)\n")
        d = ServiceDescriptor(id="synthetic", deletes_files=True)
        bad = self.V.check(d, f)
        self.assertTrue(bad, "只写了列表方法就声明删文件 ⇒ 必须红（这正是把人推向说谎的那道闸）")
        self.assertIn("歧义名", bad[0], "报错文案要说出为什么不算，否则作者只会去乱改声明")

    def test_undeclared_real_delete_fails(self):
        f = self._facts("import os\nos.remove(p)\n")
        d = ServiceDescriptor(id="synthetic", deletes_files=False)
        self.assertTrue(self.V.check(d, f), "真删文件却没声明，也要红")


class TestTighteningChangesNothingOnRealRepo(unittest.TestCase):
    """口径收紧在**当前仓库**上不改变任何模块的判定结果 —— 这条要钉住。

    不钉的后果：以后有人发现某个模块因为"名字歧义"被标成删文件系统（或反过来），
    就说不清是代码变了还是口径变了。等价性证明是逐模块算「旧口径的名字集合」与
    「新口径的限定名集合」的布尔一致。
    """

    def test_module_booleans_are_equivalent(self):
        import ast

        import verify_service_manifest as V

        flipped = []
        for mid in V._module_dirs():
            old, new = set(), set()
            for p in V._py_files(mid):
                tree = ast.parse(p.read_text(encoding="utf-8"))
                old |= V._names(tree) & V.FILE_PRIMITIVES
                new |= V._file_evidence(tree)[0]
            if bool(old) != bool(new):
                flipped.append((mid, sorted(old), sorted(new)))
        self.assertGreaterEqual(len(V._module_dirs()), 20, "分母塌了，等价性没意义")
        self.assertEqual(flipped, [], f"这些模块的删文件判定因为口径收紧而翻转：{flipped}")


if __name__ == "__main__":
    unittest.main()
