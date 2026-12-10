# -*- coding: utf-8 -*-
"""`run_all` 那条「不许污染玩家变更时间线」的闸本身（ISS-094）。

原形状：`_player_audit_lines()` 只数行数，判定只有一句 `after > before`。
那是**单向盲区**：
* 文件被**截断**（527 → 200）—— 不报；
* 文件被**整个删掉** —— 读成 0，同样不报；
* 条数没变但**内容被原地改写** —— 根本看不出来。
而这份账本唯一的写入路径是 `log_change()` 的**一次 append 一行**，全仓没有轮询/收缩，
所以"变少 / 消失 / 改写"任何一种都等于账本被弄坏 —— 恰恰是最该红的那几种。

这里把判定拆成**纯函数** `_audit_guard(before, after)`，于是每种形状都能直接喂出来，
不必"改产品代码 + 真跑一遍套件"才能验（那是最贵也最容易漏的验法）。

最后 `TestPremiseStillHolds` 钉的是**前提**：整条判据建立在
「这份文件只追加」上。哪天审计引擎真加了清理/轮询，那两条会红 —— 那时要改的是判据
（允许合法的收缩），而不是默默让它继续骗人。
"""
import ast
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

import run_all  # noqa: E402


def state(exists=True, lines=10, sha="abc123"):
    return (exists, lines, sha if exists else "")


class TestAuditGuard(unittest.TestCase):
    def test_identical_state_is_silent(self):
        self.assertEqual(run_all._audit_guard(state(), state()), [])

    def test_no_file_on_both_sides_is_silent(self):
        """从来没用过这功能的人，机器上就没有这份文件 —— 那不是事故。"""
        empty = state(exists=False, lines=0, sha="")
        self.assertEqual(run_all._audit_guard(empty, empty), [])

    def test_growth_is_reported_with_delta(self):
        got = run_all._audit_guard(state(lines=527), state(lines=531))
        self.assertEqual(len(got), 1)
        self.assertIn("多写了 4 条", got[0])
        self.assertIn("527 → 531", got[0])

    def test_shrink_is_reported(self):
        """ISS-094 主判据：旧版只比 `after > before`，这条是瞎的。"""
        got = run_all._audit_guard(state(lines=527), state(lines=200))
        self.assertEqual(len(got), 1, "截断账本必须红，而且只报一条问题")
        self.assertIn("改小", got[0])
        self.assertIn("527 → 200", got[0])

    def test_deletion_is_reported(self):
        """删文件在旧判据下会被读成 0 行 ⇒ 0 < 527 ⇒ 安静通过。"""
        got = run_all._audit_guard(state(lines=527), state(exists=False, lines=0, sha=""))
        self.assertEqual(len(got), 1)
        self.assertIn("不见", got[0])
        self.assertIn("527", got[0])

    def test_appearance_from_nothing_is_reported(self):
        got = run_all._audit_guard(state(exists=False, lines=0, sha=""), state(lines=3))
        self.assertEqual(len(got), 1)
        self.assertIn("凭空出现", got[0])

    def test_same_count_different_bytes_is_reported(self):
        got = run_all._audit_guard(state(lines=10, sha="a" * 64),
                                   state(lines=10, sha="b" * 64))
        self.assertEqual(len(got), 1)
        self.assertIn("原地改写", got[0])

    def test_unlocatable_state_is_silent_but_not_silently_skipped(self):
        self.assertEqual(run_all._audit_guard(None, state()), [])
        self.assertEqual(run_all._audit_guard(state(), None), [])
        self.assertIn("没有参与判定", run_all._audit_note(None, state()))
        self.assertEqual(run_all._audit_note(state(), state()), "")

    def test_every_problem_names_the_timeline_and_is_actionable(self):
        """问题文案不许是空串或纯计数：得让人知道是哪个文件、下一步做什么。"""
        cases = [(state(lines=1), state(lines=2)), (state(lines=2), state(lines=1)),
                 (state(lines=2), state(exists=False, sha="")),
                 (state(exists=False, sha=""), state(lines=1)),
                 (state(lines=2, sha="a"), state(lines=2, sha="b"))]
        for before, after in cases:
            with self.subTest(before=before, after=after):
                got = run_all._audit_guard(before, after)
                self.assertEqual(len(got), 1)
                self.assertIn("时间线", got[0])
                self.assertGreater(len(got[0]), 40)


class TestAuditStateReader(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="jin_audit_guard_"))
        self.app_dir = self.dir / "烬工具箱"
        self.app_dir.mkdir()
        self.file = self.app_dir / "change_audit.jsonl"

    def reader(self):
        with mock.patch.object(run_all, "_REAL_LOCALAPPDATA", str(self.dir)):
            return run_all._player_audit_state()

    def test_missing_file_reads_as_absent_not_zero_lines(self):
        self.assertEqual(self.reader(), (False, 0, ""))

    def test_counts_lines_and_digests_bytes(self):
        body = '{"a":1}\n{"a":2}\n{"a":3}\n'.encode("utf-8")
        self.file.write_bytes(body)
        exists, lines, sha = self.reader()
        self.assertTrue(exists)
        self.assertEqual(lines, 3)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest(),
                         "哈希必须覆盖整个文件字节，否则原地改写检不出来")

    def test_growth_detected_end_to_end(self):
        self.file.write_bytes(b'{"x":1}\n')
        before = self.reader()
        with self.file.open("ab") as fh:
            fh.write(b'{"x":2}\n')
        after = self.reader()
        self.assertEqual(len(run_all._audit_guard(before, after)), 1)

    def test_truncation_detected_end_to_end(self):
        self.file.write_bytes(b'{"x":1}\n{"x":2}\n{"x":3}\n')
        before = self.reader()
        self.file.write_bytes(b'{"x":1}\n')          # 模拟整文件重写
        got = run_all._audit_guard(before, self.reader())
        self.assertEqual(len(got), 1)
        self.assertIn("改小", got[0])

    def test_in_place_rewrite_same_count_detected(self):
        self.file.write_bytes(b'{"x":1}\n{"x":2}\n')
        before = self.reader()
        self.file.write_bytes(b'{"x":9}\n{"x":8}\n')   # 条数不变、内容变了
        got = run_all._audit_guard(before, self.reader())
        self.assertIn("原地改写", got[0] if got else "")

    def test_no_localappdata_returns_none(self):
        with mock.patch.object(run_all, "_REAL_LOCALAPPDATA", ""):
            self.assertIsNone(run_all._player_audit_state())

    def test_reader_never_raises(self):
        """判据自身不许把套件带崩：任何 IO 意外都要变成 None（不参与判定）。

        先把文件真的建出来 —— 否则 `isfile()` 先返回 False，函数根本走不到 `open`，
        这条"异常被吞"的判据就只是在演一段不会执行的代码（第一版就这样假绿了）。
        """
        self.file.write_bytes(b'{"x":1}\n')
        with mock.patch.object(run_all, "_REAL_LOCALAPPDATA", str(self.dir)), \
                mock.patch("builtins.open", side_effect=OSError("locked")):
            self.assertIsNone(run_all._player_audit_state())


class TestPremiseStillHolds(unittest.TestCase):
    """整条判据的前提：玩家变更时间线**只追加**。前提塌了，判据就得跟着改。"""

    ENGINE = (Path(BASE) / "chudong_toolbox" / "modules" / "audit" / "engine.py")

    def test_audit_engine_has_no_destructive_path(self):
        tree = ast.parse(self.ENGINE.read_text(encoding="utf-8"))
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Delete):
                offenders.append(f"del @line{node.lineno}")
            elif isinstance(node, ast.Attribute) and node.attr in {
                    "unlink", "remove", "truncate", "rmtree", "replace", "rename"}:
                offenders.append(f"{node.attr} @line{node.lineno}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "write_text":
                offenders.append(f"write_text @line{node.lineno}")
        self.assertEqual(offenders, [],
                         "审计引擎出现了破坏性调用 ⇒ 「变少 / 消失 = 坏了」这条判据要重新讨论")

    def test_timeline_is_only_appended(self):
        """**时间线那个变量**只许被 append（或只读）打开。

        刻意按"打开的是哪个对象"来分：`export_changes()` 也往用户选的导出路径写 "w"，
        那是导出件、不是账本，不该被这条判据管着（第一版没分目标，误报了两处）。
        """
        tree = ast.parse(self.ENGINE.read_text(encoding="utf-8"))
        by_target: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and getattr(node.func, "id", getattr(node.func, "attr", "")) == "open"
                    and node.args):
                continue
            target = getattr(node.args[0], "id", getattr(node.args[0], "attr", "?"))
            mode = ""
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value)
            else:
                for kw in node.keywords or []:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = str(kw.value.value)
            by_target.setdefault(target, []).append(mode)
        self.assertIn("p", by_target, "没在审计引擎里找到时间线变量 p 的打开点")
        timeline_modes = by_target["p"]
        self.assertIn("a", timeline_modes, f"时间线没有 append 写入：{timeline_modes}")
        self.assertEqual([m for m in timeline_modes if m and m[0] in "wx+"], [],
                         f"时间线被非 append 模式打开：{timeline_modes}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
