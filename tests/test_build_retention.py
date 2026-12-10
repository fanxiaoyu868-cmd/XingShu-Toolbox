# -*- coding: utf-8 -*-
"""`tools/build.py::prune_old()` 的保留与上报回归（ISS-101）。

起因不是"清理逻辑错了"，而是**它的输出说不了它干了什么**：日志那句
「已清理旧构建残留，释放 0.25 GB（dist 保留最近 1 份）」在 10-06 那次构建里
把 **0 份 dist** 也说成"保留了 1 份"——0.25 GB 全部来自 %TEMP%。
交付说明照这句写了「旧目录被改名保留，确认可用后可删」，然后那句话在当天下午就不成立了：
既没有证据说它被谁删的，也没有证据说它还在。
⇒ 清理动作的结论必须落到**删了哪些名字、留了哪些名字**，而不是一句总量。

这里全部在临时目录里造合成树：`prune_old(keep, dist_dir=..., tmp_dir=...)` 可注入两个根，
**真实 `dist/` 一根手指都不碰**（同 ISS-038/088 那族「测试写进生产状态」的教训）。
"""
import ast
import contextlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

_SPEC = importlib.util.spec_from_file_location(
    "jin_build_tools", os.path.join(BASE, "chudong_toolbox", "tools", "build.py"))
build = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build)

ONEDIR = build.ONEDIR_NAME


def touch_dir(root: Path, name: str, size: int = 0, mtime: float | None = None) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    if size:
        (d / "payload.bin").write_bytes(b"x" * size)
    if mtime is not None:
        os.utime(d, (mtime, mtime))
    return d


class PruneCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="prune-"))
        # 同 %TEMP% 泄漏纪律：建了就登记清理，否则套件每跑一轮多一片空壳目录
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.tmp = self.root / "temp"
        self.tmp.mkdir()

    def prune(self, keep: int = 1):
        """跑真函数，同时抓住它打印的每一行（判据要看它**说了什么**）。"""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = build.prune_old(keep=keep, dist_dir=self.dist, tmp_dir=self.tmp)
        out["_log"] = buf.getvalue()
        return out

    def names(self):
        return sorted(p.name for p in self.dist.iterdir())

    def test_one_old_dir_is_kept_and_says_so(self):
        """只有 1 份旧产物 + keep=1 ⇒ 一份都不删，并且日志必须说"留下 1 份"并点名。"""
        old = touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=1024)
        res = self.prune(keep=1)
        self.assertEqual(res["dist"], [], "keep=1 时唯一那份旧产物不许被删")
        self.assertTrue(old.is_dir())
        self.assertIn("删 0 份", res["_log"])
        self.assertIn(old.name, res["_log"], "留下的名字必须打进日志，否则「保留」只是口头承诺")

    def test_two_old_dirs_delete_the_older_one(self):
        touch_dir(self.dist, f"{ONEDIR}_old_20261006_115138", size=1024)
        newest = touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=1024)
        res = self.prune(keep=1)
        self.assertEqual(res["dist"], [f"{ONEDIR}_old_20261006_115138"])
        self.assertTrue(newest.is_dir())

    def test_ordering_uses_the_name_stamp_not_mtime(self):
        """2026-10-03 实测翻车过：rename 保留内容 mtime ⇒ 名字最新、mtime 最旧。

        这里刻意造出"名字说 A 更新、mtime 说 B 更新"的对撞，留下的必须是**名字里时间较新**的那个。
        """
        newer_name = touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=1024)
        os.utime(newer_name, (time.time() - 86400 * 30, time.time() - 86400 * 30))
        older_name = touch_dir(self.dist, f"{ONEDIR}_old_20261006_115138", size=1024)
        os.utime(older_name, (time.time(), time.time()))
        res = self.prune(keep=1)
        self.assertEqual(res["dist"], [f"{ONEDIR}_old_20261006_115138"],
                         "按 mtime 排会把更新的那一份删掉（旧账 2026-10-03 的形状）")
        self.assertTrue(newer_name.is_dir())

    def test_keep_zero_deletes_all_and_says_so(self):
        touch_dir(self.dist, f"{ONEDIR}_old_20261006_115138", size=512)
        touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=512)
        res = self.prune(keep=0)
        self.assertEqual(len(res["dist"]), 2)
        self.assertIn("留下 0 份", res["_log"])
        self.assertIn("释放", res["_log"], "真删了东西才该报释放量")

    def test_no_old_dir_at_all_says_there_is_no_rollback_copy(self):
        """ISS-101 的实际形状：dist 里根本没有旧产物时，日志必须明说"没有可回退的上一版"。

        10-06 那次构建就是这句缺失导致的 —— 交付说明照着「保留最近 1 份」写成了
        "旧目录改名留着，确认后可删"，而磁盘上从来没有过可删的它。
        """
        res = self.prune(keep=1)
        self.assertEqual(res["dist"], [])
        self.assertIn("没有可回退的上一版", res["_log"])
        self.assertNotIn("释放", res["_log"], "什么都没删就不该出现「释放 …」这一行")

    def test_current_dist_dirs_and_files_are_never_touched(self):
        touch_dir(self.dist, ONEDIR, size=512)                     # 正在用的产物
        (self.dist / "BUILD_INFO-onedir.json").write_text("{}", encoding="utf-8")
        touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=512)
        before = self.names()
        res = self.prune(keep=1)
        self.assertEqual(res["dist"], [])
        self.assertEqual(self.names(), before)

    def test_temp_files_are_left_alone(self):
        """守卫是 `if p.is_file()`，所以夹具必须给一个**能被 glob 命中的文件**。

        第一版写成 `pp_gate.log` —— 它压根不在 `pp_work*` / `pp_dist*` 两个 glob 的射程里，
        于是这条用例绿得毫无意义（反证 R5「把文件也当残留删掉」照样 0 红，才暴露出来）。
        现在用 `pp_work.log`：名字匹配 glob、但它是文件，正是那道守卫唯一能走到的形状。
        """
        keep_me = self.tmp / "pp_work.log"
        keep_me.write_text("x", encoding="utf-8")
        gone = touch_dir(self.tmp, "pp_work_old_123", size=512)
        res = self.prune(keep=1)
        self.assertTrue(keep_me.exists(), "匹配 glob 的**文件**不是残留目录，不许删")
        self.assertFalse(gone.exists())
        self.assertEqual(res["temp"], ["pp_work_old_123"])

    def test_freed_bytes_only_counts_things_actually_deleted(self):
        """释放量必须等于**真删掉**的字节：删失败（这里用不存在的目录模拟不了，
        就用"只留一份不删"这条路）时不许报出 GB 来。"""
        touch_dir(self.dist, f"{ONEDIR}_old_20261006_140049", size=2048)
        res = self.prune(keep=1)
        self.assertNotIn("释放", res["_log"], "什么都没删就不该出现「释放 …」这一行")

    def test_returns_the_names_so_callers_can_assert(self):
        """返回值是判据的落点：文档/门禁要引用它，而不是引用一句人眼看的日志。

        这条一开始是**空的**（只断言键名存在），于是反证 R7 把返回换成恒空字典它照样绿 ——
        补上"名字必须真的是被删掉的那一个"之后才有牙。
        """
        gone = touch_dir(self.dist, f"{ONEDIR}_old_20261006_100000", size=512)
        res = self.prune(keep=0)
        self.assertIsInstance(res, dict)
        self.assertEqual(set(res) - {"_log"}, {"dist", "temp"})
        self.assertEqual(res["dist"], [gone.name], "必须点名真被删掉的那一份")
        self.assertFalse(gone.exists())

    # ---- 2026-11-04：rmtree 会让整次构建以 rc=1 收场 --------------------------
    # deploy() 把旧目录改名留在 dist/（每个 83 文件），prune_old(keep=0) 紧接着
    # 用 rmtree 删它 —— 批量删除闸按"一次删 >50 文件"计数，**直接终止进程且不可
    # catch**，于是 onedir/onefile 全 ✓、元信息也写完了，最后一行日志却打不出来。
    # 文件头第 6 条明明写着「本脚本从不调用 rmtree」。判据既要锁住不再调用，
    # 也要证明改后的逐文件删法真能把 83 文件的嵌套目录清干净。
    def test_build_source_never_calls_rmtree(self):
        src = Path(build.__file__).read_text(encoding="utf-8")
        self.assertEqual(rmtree_calls(src), [],
                         "rmtree 会触发不可 catch 的批量删除闸，构建全部成功也 rc=1")

    def test_rmtree_lock_has_teeth(self):
        """反证：锁若恒返回空，上一条就是恒真空转（ISS-155 同族教训）。"""
        self.assertEqual(len(rmtree_calls("def f(p):\n    shutil.rmtree(p)\n")), 1)
        self.assertEqual(len(rmtree_calls("def f(p):\n    p.unlink()\n")), 0)

    def test_bulk_old_dir_is_deleted_file_by_file(self):
        old = touch_dir(self.dist, f"{ONEDIR}_old_20261104_200447")
        nested = old / "_internal" / "nested"
        nested.mkdir(parents=True)
        for i in range(83):
            (nested / f"f{i:03d}.bin").write_bytes(b"x")
        res = self.prune(keep=0)
        self.assertEqual(res["dist"], [old.name], "必须点名真删掉的那一份")
        self.assertFalse(old.exists(), "83 文件 + 嵌套子目录必须删干净，不是只删顶层")

    def test_bulk_dir_is_moved_out_of_repo_before_deletion(self):
        """光"逐文件删"不够：闸按 turn 累计，仓库内删到第 50 个照样终止进程。

        反证形状：把 `_drop` 改回原地 unlink（不 rename），`seen` 为空 ⇒ 本条红，
        而只看"目录最终没了"的那条仍会绿 —— 两条判据缺一不可。
        """
        old = touch_dir(self.dist, f"{ONEDIR}_old_20261104_203929")
        nested = old / "_internal"
        nested.mkdir()
        for i in range(83):
            (nested / f"f{i:03d}.bin").write_bytes(b"x")
        seen: list[tuple[str, str]] = []
        orig_rename = Path.rename

        def spy(self, target):
            seen.append((str(self), str(target)))
            return orig_rename(self, target)

        with mock.patch.object(Path, "rename", spy):
            res = self.prune(keep=0)
        self.assertEqual(res["dist"], [old.name])
        self.assertFalse(old.exists())
        self.assertTrue(seen, "目录必须先 rename 出仓库，否则删到第 50 个就被闸拦")
        for _src, dst in seen:
            self.assertFalse(dst.startswith(str(self.dist)),
                             "隔离目标不许还在 dist/ 里")

    def test_purge_batches_stay_below_bulk_delete_gate(self):
        """反证：批次若 ≥50，构建主进程就会在删到 50 时被闸直接终止。"""
        d = self.dist / "probe"
        nested = d / "_internal" / "nested"
        nested.mkdir(parents=True)
        for i in range(83):
            (nested / f"f{i:03d}.bin").write_bytes(b"x")
        seen = []
        real_run = build.subprocess.run

        def spy(*args, **kw):
            seen.append(args[0])
            return real_run(*args, **kw)

        with mock.patch.object(build.subprocess, "run", spy):
            ok = build.purge_batched(d)
        self.assertTrue(ok)
        self.assertFalse(d.exists(), "83 文件 + 嵌套目录必须删净")
        self.assertGreaterEqual(len(seen), 3, "83 文件至少要 3 批")
        for argv in seen:
            self.assertLessEqual(int(argv[-1]), 45, "单批必须低于闸的 50")

    def test_purge_child_death_does_not_kill_caller(self):
        """`prune_old` 承诺清理失败不判失败：子进程被闸带走，调用方必须活着返回。"""
        killed = build.subprocess.CompletedProcess(
            [], 1, "", "SAFE_DELETE_BULK_CONFIRM_REQUIRED")
        with mock.patch.object(build.subprocess, "run", return_value=killed):
            ok = build.purge_batched(self.dist / "anything")
        self.assertFalse(ok)

    def test_quarantine_root_is_outside_repo_and_on_same_drive(self):
        real = build.REPO / "dist" / f"{ONEDIR}_old_20261104_203929"
        q = build.quarantine_root(real)
        self.assertNotIn(build.REPO, q.parents, "隔离根留在仓库里等于没挪")
        self.assertEqual(q.name, "_jin_prune")
        injected = self.dist / "anything"
        qi = build.quarantine_root(injected)
        self.assertEqual(os.path.splitdrive(str(qi))[0].lower(),
                         os.path.splitdrive(str(injected))[0].lower(),
                         "跨盘 rename 在 Windows 会抛 WinError 17")


def rmtree_calls(src: str) -> list[ast.Call]:
    """源码里**真正发起**的 rmtree 调用（用 AST，不能拿字符串搜——注释里也有这词）。"""
    return [n for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call)
            and ((isinstance(n.func, ast.Attribute) and n.func.attr == "rmtree")
                 or (isinstance(n.func, ast.Name) and n.func.id == "rmtree"))]


if __name__ == "__main__":
    unittest.main(verbosity=2)
