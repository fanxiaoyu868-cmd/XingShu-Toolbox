# -*- coding: utf-8 -*-
r"""删除路径上的 junction 防护：判据只许有一份，且那一份必须看得见（B6）。

本仓自己为这条判据付过两次学费：

* `modules/cleanup/scanner.py` 的旧实现同时用了 `os.stat()` 与 `os.path.islink()`，
  注释里留着结论 —— "导致白名单外目录可经 TEMP 内的 junction 被扫/删穿透"；
* 2026-09-16 差距报告 B6 又指出：同一个判据在产品代码里已长成 **4 份私有实现**，
  其中 `champion/psocleaner.py` 那份写的是 `path.stat()`，
  而 `champion/graphics.py::shader_clear` 枚举子项直接删、**一道防护都没有**。

本机真 junction 实测（`probe_junction_stat.py`）：

    os.stat(link).st_file_attributes & 0x400  = False   # 解析到了**目标**
    os.lstat(link).st_file_attributes & 0x400 = True
    os.path.islink(link)                      = False   # junction 不是 symlink

⇒ 那份实现**恒返回 False**：守卫的代码在、守卫的眼睛没有。

本笔把 4 份私有实现收成 `core/fsutil.py` 里的一份（正例口径来自 scanner 那次修复），
并给 `graphics.shader_clear` 补上它原本缺的那道防护。判据分三层：

① **唯一性**（结构）：`st_file_attributes` 在全产品代码里只许出现在 `core/fsutil.py`，
   且那里必须是 `lstat`；各站点的私有名字必须**就是**那个共享函数（`is` 同一对象）。
   —— 只测"行为对"是不够的：五份各自正确的副本，第六份照样可能瞎。
② **行为**：真 junction 上 `fsutil.is_reparse_point` 为 True，目标目录与目标里的
   普通文件为 False（反向对照，防"恒真"这种把清理变成整批空转的错法）。
③ **落点**：`graphics._children_to_delete` 真跑（普通文件进清单、junction 被挡住并计数）；
   `psocleaner.clean()` 的循环里"先判链接、再删"的顺序用 AST 钉住。

⚠ 本机现实性核对（别把理论风险写成事故）：`shutil.rmtree` 在 junction 上会抛
`OSError: Cannot call rmtree on a symbolic link`（3.13 实测），所以"永久删除"那条路
被 stdlib 自己兜住了，代价是整批清理中途失败、回一句看不懂的"清理失败"。
**移入回收站那条路（`SHFileOperationW`）是否跟随 junction 本次未实测** ⇒ 不下结论。
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"

#: (模块路径, 模块内私有别名) —— 五处使用点，全部必须指向 core/fsutil 那一份。
SITES = (
    ("modules/cleanup/scanner.py", "chudong_toolbox.modules.cleanup.scanner", "_is_reparse_point"),
    ("modules/aceclean/engine.py", "chudong_toolbox.modules.aceclean.engine", "_is_reparse"),
    ("modules/tweaks/cleanup.py", "chudong_toolbox.modules.tweaks.cleanup", "_is_reparse_point"),
    ("modules/champion/psocleaner.py", "chudong_toolbox.modules.champion.psocleaner",
     "_is_reparse_point"),
    ("modules/champion/graphics.py", "chudong_toolbox.modules.champion.graphics",
     "_is_reparse_point"),
)


def _make_junction(base: Path, name: str = "j"):
    """在 `base` 内造一个真 junction。建不出来返回 (None, None, None)。"""
    if os.name != "nt":
        return None, None, None
    from chudong_toolbox.core.subproc import CMD_ENCODING, CMD_ERRORS

    target = base / "real"
    target.mkdir()
    victim = target / "keep_me.txt"
    victim.write_text("x", encoding="utf-8")
    link = base / name
    r = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
    )
    if r.returncode != 0 or not link.exists():
        return None, None, None
    return target, victim, link


def _product_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO).as_posix()
        if "__pycache__" in p.parts or rel.split("/")[0] in {"tests", "tools"}:
            continue
        yield rel, p


class ReparsePredicateUniquenessCase(unittest.TestCase):
    """① 唯一性：判据只许有一份，且那一份用 lstat。"""

    def _attr_reads(self):
        """产品代码里所有读 `st_file_attributes` 的位置（文件:行号，以及它读的是谁）。"""
        hits = []
        for rel, p in _product_files():
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"),
                                 filename=str(p))
            except SyntaxError:  # pragma: no cover - 由形状门禁负责报
                continue
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Attribute)
                        and node.attr == "st_file_attributes"):
                    continue
                call = node.value
                fn = call.func if isinstance(call, ast.Call) else None
                name = getattr(fn, "attr", None) or getattr(fn, "id", None) or "?"
                hits.append((rel, node.lineno, name))
        return hits

    def test_reparse位只许在fsutil里读一次且必须lstat(self) -> None:
        hits = self._attr_reads()
        print(f"[den] 产品代码里读 st_file_attributes 的位置 {len(hits)} 处："
              f"{[(h[0], h[2]) for h in hits]}")
        self.assertEqual([h[0] for h in hits], ["core/fsutil.py"],
                         "又有模块自己读 reparse 位了 ⇒ 判据正在长第二份/第三份副本，"
                         "而副本会漂（B6 就是这么来的）")
        self.assertEqual({h[2] for h in hits}, {"lstat"},
                         "读 reparse 位必须用 lstat：os.stat/Path.stat 会解析 junction")

    def test_五处站点必须指向同一份判据(self) -> None:
        import importlib

        from chudong_toolbox.core import fsutil

        for rel, mod_name, alias in SITES:
            with self.subTest(site=rel):
                mod = importlib.import_module(mod_name)
                fn = getattr(mod, alias, None)
                self.assertIsNotNone(fn, f"{rel} 里没有 {alias}()：接线被摘了？")
                self.assertIs(fn, fsutil.is_reparse_point,
                              f"{rel}::{alias} 不是 core/fsutil 那一份 ⇒ 私有副本复活了")
        print(f"[den] 已核对使用点 {len(SITES)} 处")


class ReparseBehaviourCase(unittest.TestCase):
    """② 行为：真 junction 上必须认得出，普通目录/文件必须认不出。"""

    def test_junction在stdlib眼里的形状(self) -> None:
        """先自证前提：`islink` 与 `os.stat` 在这台机器上确实看不见 junction。

        这条一旦变绿向相反方向（比如 Python 以后修了 `islink`），本文件其余判据的
        理由就变了 —— 那时该改的是判据说明，不是把这条删掉。
        """
        base = Path(tempfile.mkdtemp(prefix="jin_jct_shape_"))
        try:
            target, victim, link = _make_junction(base)
            if link is None:
                self.skipTest("本机建不出 junction（非 Windows 或 mklink 被拒）")
            self.assertFalse(os.path.islink(link))
            self.assertFalse(bool(os.stat(link).st_file_attributes & 0x400))
            self.assertTrue(bool(os.lstat(link).st_file_attributes & 0x400))
            self.assertTrue(target.is_dir() and victim.is_file())
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_is_reparse_point真值与反值(self) -> None:
        from chudong_toolbox.core.fsutil import is_reparse_point

        base = Path(tempfile.mkdtemp(prefix="jin_jct_behav_"))
        try:
            target, victim, link = _make_junction(base)
            if link is None:
                self.skipTest("本机建不出 junction")
            self.assertTrue(is_reparse_point(str(link)))
            self.assertTrue(is_reparse_point(link), "Path 入参也要认（两处调用方传的是 Path）")
            self.assertFalse(is_reparse_point(str(target)),
                             "把普通目录说成链接 ⇒ 清理会整批空转（恒真同样是错法）")
            self.assertFalse(is_reparse_point(str(victim)))
            self.assertTrue(is_reparse_point(base / "根本不存在"),
                            "读不到属性时必须按'是链接'处理：宁可跳过也不穿透删")
        finally:
            shutil.rmtree(base, ignore_errors=True)


class DeleteSiteCase(unittest.TestCase):
    """③ 落点：两个删除站点真的把链接挡在清单外。"""

    def test_graphics删除清单不含junction(self) -> None:
        from chudong_toolbox.modules.champion import graphics

        base = Path(tempfile.mkdtemp(prefix="jin_jct_children_"))
        try:
            target, victim, link = _make_junction(base, name="DXCacheLink")
            if link is None:
                self.skipTest("本机建不出 junction")
            (base / "plain.bin").write_text("y", encoding="utf-8")
            kept, skipped = graphics._children_to_delete(str(base))
            names = sorted(os.path.basename(k) for k in kept)
            self.assertNotIn(link.name, names,
                             "junction 进了删除清单 ⇒ 防护没起作用")
            # 目标目录 `real` 本身是 base 的普通子目录，它**应该**在清单里：
            # 被挡的是链接那一条，不是"链接指向的东西所在的目录里所有东西"。
            self.assertEqual(names, ["plain.bin", "real"],
                             f"删除清单内容与预期不符：{names}")
            self.assertEqual(skipped, 1, "junction 没被计数 ⇒ 界面说不出为什么少删了一项")
            self.assertTrue(victim.exists(), "目标目录里的文件被动过 —— 穿透了")
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_psocleaner先判链接再删(self) -> None:
        path = REPO / "modules" / "champion" / "psocleaner.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        holder = next((n for n in ast.walk(tree)
                       if isinstance(n, ast.FunctionDef) and n.name == "clean"), None)
        self.assertIsNotNone(holder, "找不到 clean()，判据没射程")

        def first_line(name: str):
            return min((c.lineno for c in ast.walk(holder)
                        if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                        and c.func.id == name), default=None)

        judge, remove = first_line("_is_reparse_point"), first_line("_remove")
        self.assertIsNotNone(judge, "clean() 里不再判 reparse ⇒ 那道防护被摘掉了")
        self.assertIsNotNone(remove, "clean() 里找不到删除调用")
        self.assertLess(judge, remove,
                        f"判链接在第 {judge} 行、删在第 {remove} 行 ⇒ 顺序倒了，先删后判等于没判")


if __name__ == "__main__":
    unittest.main()
