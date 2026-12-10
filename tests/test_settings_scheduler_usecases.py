# -*- coding: utf-8 -*-
"""settings 用例层的单元判据（三期第三步"壳卡拆分"）。

**本文件最重要的断言是第一条**：整个模块在**不导入 PySide6** 的前提下跑完。
抽取的价值就在这里——面板逻辑的正确性此前只能靠 GUI 测试或人读；抽到用例层
后，规则（总开关要管理员、引擎异常折成结果、占位行、UserRole 载荷）都能纯单测。

其余用例钉住"抽取前后逐点一致"的行为：文案、分支、返回值形状。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入（同时完成 hooks 接线）

#: 在导入用例层**之前**记录 Qt 是否已在进程里（其它测试可能已经拉起来过）
_QT_BEFORE = [m for m in sys.modules if m.startswith("PySide6")]

from chudong_toolbox.modules.settings.usecases import scheduler_jobs as uc  # noqa: E402


class TestNoQt(unittest.TestCase):
    def test_usecase_layer_has_no_qt_import_nodes(self):
        """静态层：源码里的**导入节点**不得指向 Qt（判据看 AST，不看字样——
        docstring 里写"本模块不 import PySide6"是合法文字，第一版按字样扫假红）。"""
        import ast

        src = open(uc.__file__, encoding="utf-8").read()
        banned = ("PySide6", "core.ui", "shiboken")
        for node in ast.walk(ast.parse(src)):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            for m in mods:
                self.assertFalse(
                    any(m == b or m.endswith("." + b) or m.startswith(b + ".")
                        for b in banned),
                    f"用例层导入了 Qt 相关模块：{m}")

    def test_importing_usecase_layer_pulls_no_qt_in_a_clean_process(self):
        """运行时层：**干净子进程**里导入用例层，进程不得多出任何 PySide6 模块。

        为什么必须开子进程：全量跑时别的测试早已把 Qt 拉进本进程，同进程里
        "现在没有 Qt"这种断言只能测到执行顺序（第一版就红在这——假红）。
        子进程还继承 `_env_guard` 设的数据目录环境变量，不碰真实用户目录。
        """
        import subprocess

        code = (
            "import sys, importlib\n"
            "importlib.import_module("
            "'chudong_toolbox.modules.settings.usecases.scheduler_jobs')\n"
            "bad = sorted(m for m in sys.modules if m.startswith('PySide6'))\n"
            "print('QT_LEAK=' + ','.join(bad))\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              cwd=BASE, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stderr[-600:])
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("QT_LEAK=")]
        self.assertTrue(line, f"子进程没有报告结果：{proc.stdout[-300:]}")
        self.assertEqual(line[0], "QT_LEAK=",
                         f"导入用例层把 Qt 拉进来了：{line[0]}")


class TestRowFormatting(unittest.TestCase):
    def test_row_text_matches_old_format(self):
        """文本格式与抽取前逐字一致：`✓ 名称 @ HH:MM [每天] id=xxx`。"""
        j = {"enabled": True, "once": False, "scene_name": "电竞档",
             "scene": "esports", "at": "21:30", "id": "j1"}
        self.assertEqual(uc.format_job_row(j), "✓ 电竞档 @ 21:30 [每天] id=j1")
        j2 = dict(j, enabled=False, once=True, scene_name="")
        self.assertEqual(uc.format_job_row(j2), "✗ esports @ 21:30 [一次] id=j1")

    def test_empty_list_gets_placeholder(self):
        self.assertEqual(uc.format_job_rows([]), [uc.PLACEHOLDER_EMPTY])
        self.assertEqual(uc.format_job_rows(None), [uc.PLACEHOLDER_EMPTY])

    def test_list_items_carry_id_payload(self):
        """列表项载荷：作业项带 id，占位项的 id 是 None（面板据此不写 UserRole）。"""
        items = uc.list_items([{"enabled": True, "scene": "esports", "at": "08:00", "id": "j9"}])
        self.assertEqual(items[0]["id"], "j9")
        self.assertEqual(uc.list_items([])[0], {"text": uc.PLACEHOLDER_EMPTY, "id": None})


class TestMasterSwitchRule(unittest.TestCase):
    def test_on_without_admin_is_refused_with_warning(self):
        rule = uc.master_switch_rule(True, admin=False)
        self.assertFalse(rule["on"])
        self.assertEqual(rule["warn_title"], "需要管理员")
        self.assertIn("总开关未保存", rule["warn_body"])

    def test_on_with_admin_passes_silently(self):
        rule = uc.master_switch_rule(True, admin=True)
        self.assertTrue(rule["on"])
        self.assertEqual(rule["warn_title"], "")

    def test_off_never_needs_admin(self):
        rule = uc.master_switch_rule(False, admin=False)
        self.assertFalse(rule["on"])
        self.assertEqual(rule["warn_title"], "")


class TestEngineWrapping(unittest.TestCase):
    """引擎调用：异常折成结果（extra.exception=True），不抛给面板。"""

    def test_add_job_folds_exception_without_raw_text(self):
        """异常折进结果，但只回显类型——原文可能带路径/用户名（R-02 同族）。"""
        with mock.patch.object(uc, "_engine", side_effect=RuntimeError("boom")):
            r = uc.add_job("esports", "08:00", True)
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("exception"))
        self.assertIn("RuntimeError", r["msg"])
        self.assertNotIn("boom", r["msg"])

    def test_all_ops_hide_raw_exception(self):
        """add/remove/enable/disable 四处的 msg 都不得带原文。"""
        secret = "C:\\Users\\someone\\secret"
        cases = (
            (uc.add_job, ("esports", "08:00", True)),
            (uc.remove_job, ("j1",)),
            (uc.enable_job, ("j1",)),
            (uc.disable_job, ("j1",)),
        )
        for fn, args in cases:
            with self.subTest(op=fn.__name__):
                with mock.patch.object(uc, "_engine", side_effect=OSError(secret)):
                    r = fn(*args)
                self.assertTrue(r.get("exception"))
                self.assertNotIn(secret, r["msg"])
                self.assertIn("OSError", r["msg"])

    def test_add_job_passes_normalized_args(self):
        eng = mock.Mock()
        eng.add_job.return_value = {"ok": True, "msg": "已添加"}
        with mock.patch.object(uc, "_engine", return_value=eng):
            r = uc.add_job(None, "08:00", False)      # scene 为 None ⇒ 交给引擎成空串
        self.assertTrue(r["ok"])
        eng.add_job.assert_called_once_with("", at="08:00", once=False)

    def test_remove_job_folds_exception(self):
        with mock.patch.object(uc, "_engine", side_effect=OSError("disk")):
            r = uc.remove_job("j1")
        self.assertTrue(r.get("exception"))

    def test_enable_disable_return_plain_success(self):
        eng = mock.Mock()
        with mock.patch.object(uc, "_engine", return_value=eng):
            self.assertTrue(uc.enable_job("j1")["ok"])
            self.assertTrue(uc.disable_job("j1")["ok"])
        eng.enable_job.assert_called_once_with("j1")
        eng.disable_job.assert_called_once_with("j1")


class TestLoadState(unittest.TestCase):
    def test_state_carries_enabled_jobs_items(self):
        eng = mock.Mock()
        eng.is_enabled.return_value = True
        eng.list_jobs.return_value = [{"enabled": True, "scene": "esports",
                                       "at": "08:00", "id": "j1"}]
        with mock.patch.object(uc, "_engine", return_value=eng):
            st = uc.load_state()
        self.assertTrue(st["ok"])
        self.assertTrue(st["enabled"])
        self.assertEqual(st["error"], "")
        self.assertEqual(len(st["items"]), 1)

    def test_read_failure_is_flagged_not_silent(self):
        """读不到 ≠ 没有：失败仍返回可用形状，但 error 字段如实带出（ISS-059 口径）。"""
        with mock.patch.object(uc, "_engine", side_effect=PermissionError("denied")):
            st = uc.load_state()
        self.assertTrue(st["ok"])
        self.assertEqual(st["items"], [{"text": uc.PLACEHOLDER_EMPTY, "id": None}])
        self.assertIn("PermissionError", st["error"])
        self.assertNotIn("denied", st["error"])


class TestPanelWiring(unittest.TestCase):
    """面板侧只做静态核对（不建窗）：六个方法都改走用例层，且不再直接取引擎。"""

    def test_panel_delegates_to_usecases(self):
        import ast

        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "modules", "settings")
        src = "\n".join(
            open(os.path.join(root, fn), encoding="utf-8").read()
            for fn in ("panel.py", "ui_extra.py")
        )
        tree = ast.parse(src)
        names = {n.name for n in ast.walk(tree)
                 if isinstance(n, ast.FunctionDef)}
        for fn in ("_refresh_scheduler_list", "_sched_save_master_switch",
                   "_sched_add_job", "_sched_remove_job",
                   "_sched_enable_job", "_sched_disable_job"):
            self.assertIn(fn, names)
        for fn in ("_refresh_scheduler_list", "_sched_save_master_switch",
                   "_sched_add_job", "_sched_remove_job",
                   "_sched_enable_job", "_sched_disable_job"):
            seg = src.split(f"def {fn}")[1].split("\n    def ")[0]
            self.assertIn("scheduler_jobs", seg, f"{fn} 没有走用例层")
            self.assertNotIn("from ..scheduler import engine", seg,
                             f"{fn} 仍在直接取引擎")


if __name__ == "__main__":
    unittest.main()
