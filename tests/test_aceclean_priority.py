# -*- coding: utf-8 -*-
"""ACE 优先级降级与隔离区还原的写前备份回归（ISS-097 / ISS-098 / ISS-099）。

这个模块是另一路会话移植进来的（RyanCleanAOE 的 Python 重写），功能形状是对的，
但两处踩了本仓已经钉死的铁律：

1. **改 HKLM 不备份**：`apply_priority_downgrade` 直接 `SetValueEx` 写
   ``IFEO\\<exe>\\PerfOptions\\CpuPriorityClass``，从不读原值；`restore_priority`
   于是只能「无条件 `DeleteValue`」——用户或别的工具**原本设过值**的那些 exe，
   被「恢复」成了「值没了」。而它无条件返回 `ok=True`，删除失败只进日志。
2. **隔离区不落原路径**：`clean_leftovers` 把文件搬到 `ace_quarantine/<时间戳>/`
   后只留下裸文件名；`restore_quarantine` 找不到映射就往 **ACE 目录根**写。
   一个原本在 `<ACE>/logs/a.log` 的文件被「还原」成 `<ACE>/a.log`——
   位置错了、还报告成功。

两条同族于台账里的 ISS-047/059：没有原值就没有恢复路径，「读不到」不许演成「没有」。
本文件把三态读取、快照先落盘、事务回滚、按原值回写、清单缺失时如实降级逐一钉住。

零真写注册表：`_ACE_PROCS` 缩到 2 个，IFEO 读写用一个「假注册表单元格」字典接管，
快照走**真实** jsonstore 但落在每用例独立的临时文件上。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(__file__, "..", "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import paths  # noqa: E402
from chudong_toolbox.modules.aceclean import engine  # noqa: E402

PROCS = ("SGuard64.exe", "SGuardSvc64.exe")
DOWN = 5                # IDLE_PRIORITY_CLASS


class IfeoCase(unittest.TestCase):
    """共享夹具：假注册表 + 独立快照文件。

    单元格语义与 `registry.probe_value` 一致：``("ok", v)`` / ``("missing", None)``
    / ``("error", None)``。写成功就把单元格改成 ``("ok", 新值)``，于是**读回**天然
    反映写入结果，不需要测试作者再维护第二份状态。
    """

    def setUp(self):
        self.cells = {}
        self.writes = []
        self.restores = []
        self.tmp = Path(tempfile.mkdtemp(prefix="ace-state-"))
        # 临时目录必须登记清理：不登记的话每跑一次套件就留下几十个空壳
        #（本机 %TEMP% 实测攒下 1656 个 ace-* / 530 个 prune-*，就是这么来的）
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patches = [
            mock.patch.object(engine, "_ACE_PROCS", PROCS),
            mock.patch.object(engine, "_state_path", return_value=str(self.tmp / "s.json")),
            mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True),
            mock.patch.object(engine, "_read_ifeo_cpu_priority", side_effect=self._read),
            mock.patch.object(engine, "_write_cpu_priority", side_effect=self._write),
            mock.patch.object(engine, "_restore_one_priority", side_effect=self._restore),
        ]
        self.state_path_p = patches[1]
        self.writes_p = patches[4]
        self.restores_p = patches[5]
        self.admin_p = patches[2]
        self.state_path_p = patches[1]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)

    def _read(self, exe):
        return self.cells.get(exe, ("missing", None))

    def _write(self, exe, value):
        self.writes.append((exe, value))
        if exe in self.fail_write:
            return False
        self.cells[exe] = ("ok", value)
        return True

    def _restore(self, exe, before):
        self.restores.append((exe, before))
        if exe in self.fail_restore:
            return False
        if before is None:
            self.cells.pop(exe, None)
        else:
            self.cells[exe] = ("ok", int(before))
        return True

    @property
    def fail_write(self):
        return getattr(self, "_fail_write", set())

    @property
    def fail_restore(self):
        return getattr(self, "_fail_restore", set())

    def snapshot(self):
        return engine._load_state().get("ifeo", {})


class ApplyCase(IfeoCase):
    def test_needs_admin(self):
        self.admin_p.stop()
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertIn("管理员", res["msg"])
        self.assertEqual(self.writes, [])

    def test_refuses_whole_batch_when_any_original_unreadable(self):
        """三态里 error 不许折成 missing：读不到就整批不写。"""
        self.cells = {PROCS[0]: ("ok", 7), PROCS[1]: ("error", None)}
        res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertIn(PROCS[1], res["msg"])
        self.assertEqual(self.writes, [], "有一个读不到就必须一条都不写")

    def test_snapshot_failure_blocks_every_write(self):
        with mock.patch.object(engine, "_save_state", return_value=False):
            res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertIn("快照", res["msg"])
        self.assertEqual(self.writes, [])

    def test_missing_recorded_as_none_and_existing_value_kept(self):
        self.cells = {PROCS[0]: ("missing", None), PROCS[1]: ("ok", 7)}
        res = engine.apply_priority_downgrade()
        self.assertTrue(res["ok"], res["msg"])
        snap = self.snapshot()
        self.assertIsNone(snap[PROCS[0]])
        self.assertEqual(snap[PROCS[1]], 7)

    def test_snapshot_is_on_disk_before_any_write(self):
        """判据是**顺序**而不是终态：写第一个之前快照就必须已经在盘上。"""
        on_disk = []

        def timed_write(exe, value):
            on_disk.append(Path(engine._state_path()).exists())
            return self._write(exe, value)

        self.writes_p.stop()
        with mock.patch.object(engine, "_write_cpu_priority", side_effect=timed_write):
            engine.apply_priority_downgrade()
        self.assertEqual(len(on_disk), len(PROCS), "夹具没被走到")
        self.assertTrue(all(on_disk), "改系统之前原值必须已经落盘")

    def test_state_path_is_lazy_and_absolute(self):
        """`_state_path` 必须**惰性**求值：导入期算路径会踩 ISS-042 那族相对路径坑。"""
        import ast

        tree = ast.parse(Path(engine.__file__).read_text(encoding="utf-8"))
        assigned_at_module_level = {
            (c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", ""))
            for node in tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
            for c in ast.walk(node.value) if isinstance(c, ast.Call)
        }
        self.assertNotIn("app_data_path", assigned_at_module_level)
        self.state_path_p.stop()
        try:
            got = engine._state_path()
        finally:
            self.state_path_p.start()
        self.assertTrue(Path(got).is_absolute(), got)
        self.assertEqual(got.replace("\\", "/"),
                         paths.app_data_path("aceclean_state.json").replace("\\", "/"))

    def test_first_write_wins_on_repeat_apply(self):
        """第二次应用时读到的是自己上次写的 5，原值 7 不许被顶掉。"""
        self.cells = {PROCS[0]: ("ok", 7)}
        engine.apply_priority_downgrade()
        self.cells = {e: ("ok", DOWN) for e in PROCS}
        engine.apply_priority_downgrade()
        self.assertEqual(self.snapshot()[PROCS[0]], 7)

    def test_writes_idle_class_for_every_proc(self):
        res = engine.apply_priority_downgrade()
        self.assertTrue(res["ok"], res["msg"])
        self.assertEqual([e for e, _ in self.writes], list(PROCS))
        self.assertEqual({v for _, v in self.writes}, {DOWN})
        self.assertIn("重启", res["msg"])

    def test_mid_batch_failure_rolls_back_what_was_written(self):
        """第二个写失败 ⇒ 第一个必须被撤销（原实现是裸循环，一半留在系统里）。"""
        self._fail_write = {PROCS[1]}
        res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertEqual([e for e, _ in self.restores], [PROCS[0]])
        self.assertEqual(res["rolled_back"], 1)
        self.assertNotIn(PROCS[0], self.cells, "回滚后系统里不该留下本工具的改动")

    def test_readback_mismatch_counts_as_written_and_rolled_back(self):
        """写函数说「动了」、读回却不是目标值：这仍是动过，必须可回滚（ISS-046）。"""
        def lying_write(exe, value):
            self.writes.append((exe, value))
            self.cells[exe] = ("ok", 3)     # 落成了一个不是目标的值
            return True

        self.writes_p.stop()
        with mock.patch.object(engine, "_write_cpu_priority", side_effect=lying_write):
            res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertEqual(len(self.restores), len(PROCS))
        self.assertEqual(self.cells, {}, "读回不符的项也必须被撤销")

    def test_rollback_failure_is_reported_not_swallowed(self):
        self._fail_write = {PROCS[1]}
        self._fail_restore = {PROCS[0]}
        res = engine.apply_priority_downgrade()
        self.assertFalse(res["ok"])
        self.assertEqual(res["rollback_failed"], [f"ifeo:{PROCS[0]}"])
        self.assertIn("回滚失败", res["msg"])

    def test_result_shape_is_flat_dict(self):
        res = engine.apply_priority_downgrade()
        for key in ("ok", "msg", "noop", "applied"):
            self.assertIn(key, res)


class RestoreCase(IfeoCase):
    def test_without_snapshot_is_noop_not_fake_success(self):
        """没改动过就「恢复」：必须是「没做」，不是「做好了」。"""
        res = engine.restore_priority()
        self.assertFalse(res["ok"])
        self.assertTrue(res["noop"])
        self.assertIn("快照", res["msg"])
        self.assertEqual(self.restores, [])

    def test_missing_original_deletes_but_recorded_value_writes_back(self):
        engine._save_state({"ifeo": {PROCS[0]: None, PROCS[1]: 7}})
        self.cells = {PROCS[0]: ("ok", DOWN), PROCS[1]: ("ok", DOWN)}
        res = engine.restore_priority()
        self.assertTrue(res["ok"], res["msg"])
        self.assertEqual(self.restores, [(PROCS[0], None), (PROCS[1], 7)])
        self.assertNotIn(PROCS[0], self.cells, "原本没有值 ⇒ 恢复就是删除")
        self.assertEqual(self.cells[PROCS[1]], ("ok", 7), "原本有 7 ⇒ 恢复必须写回 7")

    def test_failed_entry_stays_in_snapshot_for_retry(self):
        engine._save_state({"ifeo": {PROCS[0]: 7, PROCS[1]: None}})
        self._fail_restore = {PROCS[1]}
        res = engine.restore_priority()
        self.assertFalse(res["ok"])
        self.assertIn(PROCS[1], res["msg"])
        snap = self.snapshot()
        self.assertIn(PROCS[1], snap, "失败的那条下次还得能重试")
        self.assertNotIn(PROCS[0], snap)

    def test_refuses_without_admin(self):
        engine._save_state({"ifeo": {PROCS[0]: 7}})
        self.admin_p.stop()
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            res = engine.restore_priority()
        self.assertFalse(res["ok"])
        self.assertEqual(self.restores, [])


class ReaderCase(unittest.TestCase):
    def test_uses_probe_value_not_read_value(self):
        """read_value 把「读不到」折成默认值（ISS-059）；本模块只许用三态探针。"""
        import chudong_toolbox.core.registry as reg

        calls = []

        def probe(hive, key, name):
            calls.append((hive, key, name))
            return ("error", None)

        with mock.patch.object(reg, "probe_value", probe), \
                mock.patch.object(reg, "read_value",
                                  side_effect=AssertionError("不许用 read_value")):
            got = engine._read_ifeo_cpu_priority("SGuard64.exe")
        self.assertEqual(got, ("error", None))
        self.assertEqual(calls[0][1], engine._ifeo_path("SGuard64.exe"))
        self.assertEqual(calls[0][2], "CpuPriorityClass")

    def test_priority_status_separates_unreadable_from_unset(self):
        with mock.patch.object(engine, "_ACE_PROCS", PROCS), \
                mock.patch.object(engine, "_read_ifeo_cpu_priority",
                                  side_effect=lambda e: ("error", None)):
            res = engine.priority_status()
        self.assertFalse(res["ok"])
        self.assertIn("读不到", res["msg"])
        self.assertEqual(len(res["unreadable"]), len(PROCS))

    def test_primitive_registration_matches_real_code(self):
        """ALLOWED 登记的理由是「调用方先落快照再走事务」，这里核对代码真这么做。"""
        import ast

        tree = ast.parse(Path(engine.__file__).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                  and n.name == "apply_priority_downgrade")
        called = {(c.func.id if isinstance(c.func, ast.Name) else c.func.attr)
                  for c in ast.walk(fn) if isinstance(c, ast.Call)}
        for needed in ("_load_state", "_save_state", "WriteTxn", "backup", "write"):
            self.assertIn(needed, called, f"apply 必须真的调用 {needed}")


class QuarantineCase(unittest.TestCase):
    """隔离区：搬走之前必须先记下从哪儿搬的（ISS-098）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ace-q-"))
        self.src = self.tmp / "AntiCheatExpert" / "logs" / "a.log"
        self.src.parent.mkdir(parents=True, exist_ok=True)
        self.src.write_text("x", encoding="utf-8")
        self.qroot = self.tmp / "quarantine"
        self.pq = mock.patch.object(engine, "quarantine_dir", return_value=self.qroot)
        self.pq.start()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def tearDown(self):
        self.pq.stop()

    def batches(self):
        return [d for d in self.qroot.iterdir() if d.is_dir()] \
            if self.qroot.is_dir() else []

    def test_manifest_written_and_file_moved(self):
        res = engine.clean_leftovers([str(self.src)])
        self.assertTrue(res["ok"], res["msg"])
        self.assertEqual(len(self.batches()), 1)
        man = json.loads((self.batches()[0] / engine._MANIFEST_NAME)
                         .read_text(encoding="utf-8"))
        self.assertEqual(list(man.values()), [str(self.src)])
        self.assertFalse(self.src.exists())

    def test_record_failure_means_the_file_is_not_moved(self):
        """记不上原路径就**不许搬**：搬了必然还原不回。"""
        with mock.patch.object(engine, "_save_manifest", return_value=False):
            res = engine.clean_leftovers([str(self.src)])
        self.assertFalse(res["ok"])
        self.assertEqual(res["unrecorded"], [str(self.src)])
        self.assertTrue(self.src.exists(), "没记下原路径时文件必须还在原地")

    def test_restore_lands_on_original_subpath(self):
        engine.clean_leftovers([str(self.src)])
        res = engine.restore_quarantine(str(self.batches()[0]))
        self.assertTrue(res["ok"], res["msg"])
        self.assertTrue(self.src.exists(), "必须回到 logs/ 下，而不是 ACE 目录根")
        self.assertEqual(res["relocated"], 0)

    def test_missing_manifest_without_ace_dir_moves_nothing(self):
        batch = self.qroot / "20260101_000000"
        batch.mkdir(parents=True)
        (batch / "orphan.log").write_text("y", encoding="utf-8")
        with mock.patch.object(engine, "_candidate_roots", return_value=[]):
            res = engine.restore_quarantine(str(batch))
        self.assertFalse(res["ok"])
        self.assertEqual(res["restored"], 0)
        self.assertEqual(res["pending"], 1)
        self.assertTrue((batch / "orphan.log").exists())

    def test_legacy_batch_reports_relocated_and_not_ok(self):
        """老批次（没有清单）仍能还原，但落点不保证时不许报成功。"""
        batch = self.qroot / "20260101_000000"
        batch.mkdir(parents=True)
        (batch / "old.log").write_text("y", encoding="utf-8")
        ace_root = self.tmp / "AntiCheatExpert"
        with mock.patch.object(engine, "_candidate_roots",
                               return_value=[str(ace_root)]):
            res = engine.restore_quarantine(str(batch))
        self.assertEqual(res["relocated"], 1)
        self.assertFalse(res["ok"], "落点不保证时不许报成功")
        self.assertIn("原路径", res["msg"])

    def test_list_excludes_manifest_from_counts(self):
        engine.clean_leftovers([str(self.src)])
        res = engine.list_quarantine()
        self.assertTrue(res["batches"][0]["exact"])
        self.assertEqual(res["batches"][0]["count"], 1, "清单文件本身不算被隔离的残留")

    def test_manifest_name_is_not_a_cleanup_target(self):
        """不变量：清单文件名不能被 `_classify` 认成残留，否则它会被自己搬走。"""
        self.assertIsNone(engine._classify(Path(engine._MANIFEST_NAME)))

    def test_same_second_batches_merge_manifest(self):
        """批次名只到秒：两次清理撞同一秒时，清单必须是合并而不是覆盖。"""
        other = self.tmp / "b.log"
        other.write_text("y", encoding="utf-8")
        with mock.patch.object(engine, "time",
                               type("T", (), {"strftime": staticmethod(lambda f: "FIXED"),
                                               "time": staticmethod(lambda: 1)})):
            engine.clean_leftovers([str(self.src)])
            res = engine.clean_leftovers([str(other)])
        self.assertEqual(len(self.batches()), 1, "同秒应当同一个批次")
        self.assertEqual(res["moved"], [str(other)])
        man = json.loads((self.batches()[0] / engine._MANIFEST_NAME)
                         .read_text(encoding="utf-8"))
        self.assertEqual(len(man), 2)


class ProcEnumCase(unittest.TestCase):
    def test_enum_failure_is_not_reported_as_no_process(self):
        with mock.patch.object(engine, "_run", side_effect=OSError("拒绝访问")):
            res = engine.running_ace()
        self.assertFalse(res["ok"])
        self.assertEqual(res["running"], [])
        self.assertIn("进程枚举失败", res["msg"])

    def test_nonzero_exit_is_not_reported_as_no_process(self):
        """第三条「读不到」：tasklist 跑通了但**退出码非零** ⇒ stdout 常为空，
        照旧匹配就会得到"无 ACE 进程"。异常路径挡不住它（ISS-102）。"""
        r = type("R", (), {"returncode": 1, "stdout": "", "stderr": "错误：拒绝访问"})()
        with mock.patch.object(engine, "_run", return_value=r):
            res = engine.running_ace()
        self.assertFalse(res["ok"])
        self.assertEqual(res["running"], [])
        self.assertIn("退出码", res["msg"])

    def test_ok_lists_only_ace_names(self):
        out = '"SGuard64.exe","123"\r\n"chrome.exe","456"'
        r = type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()
        with mock.patch.object(engine, "_run", return_value=r):
            res = engine.running_ace()
        self.assertTrue(res["ok"])
        self.assertEqual(res["running"], ["SGuard64.exe"])


def _sync_run_task(target, on_ok, *args, on_err=None, **kwargs):
    """把面板的后台执行改成同步：测的是接线与回调，不是线程。"""
    try:
        res = target(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 模拟 TaskWorker 的失败通道
        if on_err is not None:
            on_err(f"{type(exc).__name__}: {exc}")
        return None
    on_ok(res)
    return None


class PanelHonestyCase(unittest.TestCase):
    """界面必须把引擎的「我不知道」画出来，而不是折成「没有」。"""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        from chudong_toolbox.modules.aceclean import panel as pn
        self.pn = pn

    EMPTY = {"ok": True, "msg": "", "noop": False}

    def _section(self, running_ace=None, find_ace_dirs=None, priority_status=None):
        """离屏真建 ACE 区段，三个探针与后台执行器全程打桩（**整个用例期间有效**）。

        `run_task` 必须换成同步版：否则回调要到事件循环下一轮才跑，断言读到的
        是"还没渲染"的空标签；而桩用 `with` 会在 `_do_apply_prio` 真正执行前就退出，
        于是它读真注册表（本机真有 4 个别值）⇒ 用例绿在错误的原因上。
        """
        for name, value in (
                ("running_ace", running_ace or {**self.EMPTY, "running": []}),
                ("find_ace_dirs", find_ace_dirs or {**self.EMPTY, "dirs": []}),
                ("priority_status", priority_status or {**self.EMPTY, "msg": "无",
                                                        "counts": {}}),
        ):
            mock.patch.object(engine, name, return_value=value).start()
        mock.patch.object(self.pn, "run_task", _sync_run_task).start()
        self.addCleanup(mock.patch.stopall)
        return self.pn.AceCleanSection()

    def test_status_probes_run_off_the_gui_thread(self):
        """性能判据：`_refresh_status` 不许在界面线程上直接跑探针。

        探针实测合计约 123 ms（tasklist 88.5 + 盘符枚举 18 + HKLM 读 16），
        而这个区段嵌在「系统清理」页里、构造时就会跑一遍。
        两半都要：① 调用时探针**没被同步执行**、`run_task` 被用到；
        ② 交出去的那个后台体**真会**跑三个探针 —— 少了这一半，
        "丢个空函数给 run_task" 也能骗过第一半。
        """
        for name in ("running_ace", "find_ace_dirs", "priority_status"):
            mock.patch.object(engine, name, return_value={**self.EMPTY, "running": [],
                                                          "dirs": [], "msg": "",
                                                          "counts": {}}).start()
        sec = None
        mock.patch.object(self.pn, "run_task", _sync_run_task).start()
        self.addCleanup(mock.patch.stopall)
        from chudong_toolbox.modules.aceclean.panel import AceCleanSection
        sec = AceCleanSection()
        self.addCleanup(sec.deleteLater)

        called: list[str] = []
        handed: list = []

        def record(target, on_ok, *a, **k):
            handed.append(target)
            return None

        def spy(name):
            def _f(*_a, **_k):
                called.append(name)
                return {**self.EMPTY, "running": [], "dirs": [], "msg": "", "counts": {}}
            return _f

        for name in ("running_ace", "find_ace_dirs", "priority_status"):
            mock.patch.object(engine, name, side_effect=spy(name)).start()
        mock.patch.object(self.pn, "run_task", record).start()
        sec._refresh_status()
        self.assertEqual(called, [], "探针被同步调用了 —— 界面线程会被停约 0.12 秒")
        self.assertEqual(len(handed), 1, "状态刷新没走 run_task")
        handed[0]()                     # 真跑那个后台体
        self.assertEqual(sorted(called), sorted(
            ["running_ace", "find_ace_dirs", "priority_status"]),
            f"后台体没包住全部探针：{called}")

    def test_proc_label_shows_enum_failure(self):
        bad = {"ok": False, "msg": "进程枚举失败：拒绝访问", "running": [], "noop": False}
        sec = self._section(running_ace=bad)
        self.assertIn("读不到进程表", sec._proc_label.text())

    def test_worker_failure_paints_read_unable_not_empty(self):
        """后台线程抛错时也要画「读不到」—— 三个标签一个都不许停在空/「无」上。"""
        def boom(*_a, **_k):
            raise OSError("tasklist 被策略拦截")

        mock.patch.object(engine, "running_ace", side_effect=boom).start()
        mock.patch.object(engine, "find_ace_dirs",
                          return_value={**self.EMPTY, "dirs": []}).start()
        mock.patch.object(engine, "priority_status",
                          return_value={**self.EMPTY, "msg": "无"}).start()
        mock.patch.object(self.pn, "run_task", _sync_run_task).start()
        self.addCleanup(mock.patch.stopall)
        from chudong_toolbox.modules.aceclean.panel import AceCleanSection
        sec = AceCleanSection()
        self.addCleanup(sec.deleteLater)
        self.assertIn("读不到进程表", sec._proc_label.text())
        self.assertNotIn("无 ACE 进程", sec._proc_label.text())

    def test_status_line_does_not_claim_we_set_it(self):
        """标签前缀不能替引擎把「有个值」说成「本工具降级过」。"""
        sec = self._section(priority_status={
            "ok": True, "msg": "本工具改过 0/4 个", "noop": False,
            "entries": [], "counts": {"ours": 0, "other": 4, "unset": 0,
                                      "unreadable": 0}})
        self.assertIn("优先级状态", sec._prio_label.text())
        self.assertNotIn("优先级降级：", sec._prio_label.text())

    def test_apply_confirm_names_the_values_being_overwritten(self):
        """二次确认要写出「这次会覆盖谁」—— 否则用户以为在降自己的。"""
        from chudong_toolbox.modules.aceclean import panel as pn

        st = {"ok": True, "msg": "", "noop": False,
              "counts": {"ours": 0, "other": 2, "unset": 1, "unreadable": 1},
              "entries": [{"exe": "SGuard64.exe", "cpu_priority": 1,
                           "status": "ok", "kind": "other"},
                          {"exe": "SGuardSvc64.exe", "cpu_priority": 1,
                           "status": "ok", "kind": "other"}]}
        seen = {}

        def fake_confirm(_self, _title, text, **_kw):
            seen["text"] = text
            return False          # 取消：本条只验文案，不验写入

        sec = self._section(priority_status=st)
        with mock.patch.object(pn, "confirm", fake_confirm), \
                mock.patch.object(pn, "is_admin", return_value=True):
            sec._do_apply_prio()
        self.assertIn("SGuard64.exe=1", seen["text"])
        self.assertIn("不是本工具设的", seen["text"])
        self.assertIn("写回", seen["text"])

    def test_confirm_omits_the_warning_when_nothing_is_ours_to_overwrite(self):
        from chudong_toolbox.modules.aceclean import panel as pn

        st = {"ok": True, "msg": "", "noop": False,
              "counts": {"ours": 0, "other": 0, "unset": 4, "unreadable": 0},
              "entries": []}
        seen = {}

        def fake_confirm(_self, _title, text, **_kw):
            seen["text"] = text
            return False

        sec = self._section(priority_status=st)
        with mock.patch.object(pn, "confirm", fake_confirm), \
                mock.patch.object(pn, "is_admin", return_value=True):
            sec._do_apply_prio()
        self.assertNotIn("不是本工具设的", seen["text"])


class AttributionCase(unittest.TestCase):
    """「键上有个值」不等于「本工具设过值」—— 归属只能由改动前快照证明。"""

    def _status(self, cells, snapshot=None):
        with mock.patch.object(engine, "_ACE_PROCS", PROCS), \
                mock.patch.object(engine, "_read_ifeo_cpu_priority",
                                  side_effect=lambda e: cells.get(e, ("missing", None))), \
                mock.patch.object(engine, "_load_state",
                                  return_value={"ifeo": snapshot or {}}):
            return engine.priority_status()

    def test_foreign_value_is_not_reported_as_applied(self):
        res = self._status({e: ("ok", 1) for e in PROCS})
        kinds = {x["kind"] for x in res["entries"]}
        self.assertEqual(kinds, {"other"})
        self.assertIn("不是本工具设的", res["msg"])
        self.assertNotIn("已设优先级降级", res["msg"])

    def test_snapshot_is_the_only_attribution_evidence(self):
        res = self._status({PROCS[0]: ("ok", DOWN), PROCS[1]: ("ok", DOWN)},
                           snapshot={PROCS[0]: 1})
        got = {x["exe"]: x["kind"] for x in res["entries"]}
        self.assertEqual(got[PROCS[0]], "ours")
        self.assertEqual(got[PROCS[1]], "other", "值一样不代表归属一样")

    def test_unset_and_unreadable_stay_separate(self):
        res = self._status({PROCS[0]: ("missing", None), PROCS[1]: ("error", None)})
        got = {x["kind"] for x in res["entries"]}
        self.assertEqual(got, {"unset", "unreadable"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["counts"]["unset"], 1)
        self.assertEqual(res["counts"]["unreadable"], 1)
        self.assertEqual(sum(res["counts"].values()), len(PROCS),
                         "四档计数必须正好覆盖全部进程，不能有一档漏掉")

    def test_value_five_without_snapshot_is_still_foreign(self):
        """5 恰好是本工具的目标值 —— 但没有改动记录就不许认下来（会被撤销的是别人配的）。"""
        res = self._status({e: ("ok", DOWN) for e in PROCS})
        self.assertEqual({x["kind"] for x in res["entries"]}, {"other"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
