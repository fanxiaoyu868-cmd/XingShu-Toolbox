# -*- coding: utf-8 -*-
"""反向绑核保留域（S5 路线②）的判据。

这一页的**全部风险都在"它对别人做了什么"**，所以这里零真实写入、零真实进程：
`reserve.engine` 在**模块命名空间里**被换成替身，真引擎即使被误调也调不到；
状态文件指向临时目录。

钉的是六件事：
① `plan_process` 的判定表（能摘 / 会摘空 / 本来就不在 / 读不到原值 / 没给编号）；
② **PROTECTED 是硬闸**而不是提示：名单内的进程连候选都不进，`protected` 传空一律拒绝，
   本工具自己的 pid 也排除（名单挡不住自己）；
③ **dry_run 默认 True**（判据看的是 `inspect.signature` 的默认值，不是注释）；
④ 整批共用**一个**事务：任一步失败 ⇒ 已写的进程**逆序**恢复；干净回滚后记录删掉，
   回滚失败则标 `recovery_required` 并**保留**记录；
⑤ 无读回即无写：当前值读不到的进程不写；陈旧（pid 复用）的一条都不写；
⑥ 结构约束：本文件不许长出第二份「掩码↔编号」或第二个写 API；
   自动路径（`enforce` / 场景档 / gamesession）不许引用本模块。

对照的"分母"都点名打印，不写"≥N"。
"""
import ast
import inspect
import os
import sys
import tempfile
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core.cpu_mask import logicals_to_mask  # noqa: E402
from chudong_toolbox.modules.sched import engine, reserve  # noqa: E402

RESERVE_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "reserve.py")

#: 合成拓扑：单组 8 个逻辑处理器（0-7）
UNIVERSE = list(range(8))
THREADS = [{"logical": n, "group": 0} for n in UNIVERSE]
FULL = logicals_to_mask(UNIVERSE)
PROTECTED = frozenset({"svchost.exe", "csrss.exe", "explorer.exe"})


class _FakeEngine:
    """替身：只记账，不碰 Win32。

    `masks` 是 pid→当前亲和性掩码（`None` 表示"读不到"，与 0 分明）。
    """

    MIN_PLAUSIBLE_PROCESS_COUNT = reserve.engine.MIN_PLAUSIBLE_PROCESS_COUNT

    #: 陈旧判定**不在这里重写**：`test_sched_snapshot.py::test_no_second_copy_of_the_rule_exists`
    #: 走全仓 AST 找 `def snapshot_is_stale`，写一个替身方法就等于造出第二份口径 ——
    #: 而且原来的 `return self._stale` 让"陈旧"这条测试根本没跑真规则（它只证明我会返回 True）。
    #: 现在绑回引擎那一份：要模拟 pid 复用，就把**当前创建时间**造成与快照里的不一样。
    snapshot_is_stale = staticmethod(engine.snapshot_is_stale)
    #: 键的拼法也**绑回引擎那一份**（ISS-187）。本批要验的正是"两个存储共用一种写法"：
    #: 替身里自己 `f"{pid}@{start}"` 拼一遍，等于把被测的那件事直接假设成立。
    proc_state_key = staticmethod(engine.proc_state_key)
    key_pid = staticmethod(engine.key_pid)

    def __init__(self, procs, masks, *, writable=(True, ""),
                 names=None, starts=None):
        self.procs = list(procs)
        self.masks = dict(masks)
        self._writable = writable
        self.names = dict(names or {})
        self.starts = dict(starts or {})
        #: 每一次写入都记成 (kind, pid, logicals)，kind ∈ {write, }；顺序即调用顺序
        self.calls: list[tuple] = []
        self.fail_readback: set[int] = set()
        self.fail_write: set[int] = set()
        self.save_fails = False

    # --- 只读侧 -------------------------------------------------------------
    def cpu_threads(self):
        return [dict(t) for t in THREADS]

    def list_processes(self, include_idle=False):
        return list(self.procs)

    def affinity_writable(self, threads):
        return self._writable

    def read_state(self, pid):
        return {"affinity": self.masks.get(pid)}

    def _process_name(self, pid):
        return self.names.get(pid, "")

    def _process_start_time(self, pid):
        return self.starts.get(pid)

    # --- 写入侧 -------------------------------------------------------------
    def _write_affinity(self, pid, logicals, threads):
        self.calls.append(("write", pid, tuple(logicals)))
        if pid in self.fail_write:
            return False
        if pid not in self.fail_readback:
            self.masks[pid] = logicals_to_mask(logicals)
        return True


def procs(count=24, names=("game.exe", "a.exe", "b.exe")):
    """造一批「看起来可信」的进程列表（条数必须过枚举下限，否则每件事都被拒）。

    固定的四个样本（游戏 / 两个 PROTECTED / 伪进程 pid 4）在条数不够时**不硬塞**，
    否则小样本用例会以 IndexError 收场（那是测试的错，不是被测代码的错）。
    """
    rows = [{"pid": 1000 + i, "name": names[i % len(names)]} for i in range(count)]
    for i, sample in enumerate(({"pid": 5000, "name": "game.exe"},
                                {"pid": 5001, "name": "svchost.exe"},
                                {"pid": 5002, "name": "explorer.exe"},
                                {"pid": 4, "name": "System"})):
        if i < len(rows):
            rows[i] = sample
    return rows


#: `procs()` 默认样本里被硬闸/伪进程吃掉的名字，用来算"该被动到几个进程"
CANDIDATE_COUNT = 21      # 24 个进程 − svchost − explorer − pid4（自己不在样本里）


class Case(unittest.TestCase):
    """公共装配：假引擎 + 临时状态文件。"""

    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.unlink(path)                       # 要的是"不存在"的初始状态
        self.tmp = path
        self.patches = [
            mock.patch.object(reserve, "_STATE_PATH", path),
            mock.patch.object(reserve, "_STATE_DIR", os.path.dirname(path)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def use_engine(self, masks=None, procs_=None, **kw):
        rows = procs_ if procs_ is not None else procs()
        masks = masks if masks is not None else {r["pid"]: FULL for r in rows}
        names = kw.pop("names", {r["pid"]: r["name"] for r in rows})
        starts = kw.pop("starts", {r["pid"]: 1 for r in rows})
        fake = _FakeEngine(rows, masks, names=names, starts=starts, **kw)
        p = mock.patch.object(reserve, "engine", fake)
        p.start()
        self.addCleanup(p.stop)
        self.fake = fake
        return fake


class TestPlanProcess(unittest.TestCase):
    """① 判定表 —— 纯函数，五个码逐个钉。"""

    def test_正常摘核给出摘完之后的集合(self):
        got = reserve.plan_process([6, 7], [0, 1, 2, 3, 4, 5, 6, 7])
        self.assertTrue(got.ok)
        self.assertEqual(got.code, "planned")
        self.assertEqual(got.after, (0, 1, 2, 3, 4, 5))
        self.assertEqual(got.before, tuple(UNIVERSE))

    def test_摘完只剩一个核仍然允许(self):
        """下限是 1：`MIN_WORKING_CORES` 的边界值必须被 seen 而不是猜。"""
        got = reserve.plan_process([1, 2, 3, 4, 5, 6, 7], [0, 1, 2, 3, 4, 5, 6, 7])
        self.assertTrue(got.ok)
        self.assertEqual(got.after, (0,))

    def test_摘空会被拦成_would_strand(self):
        got = reserve.plan_process([0, 1, 2, 3, 4, 5, 6, 7], [0, 1, 2, 3])
        self.assertFalse(got.ok)
        self.assertEqual(got.code, "would_strand")
        self.assertEqual(got.after, ())
        self.assertIn("下限", got.msg)

    def test_本来就不在集合里就无需写(self):
        got = reserve.plan_process([6, 7], [0, 1, 2])
        self.assertEqual((got.ok, got.code), (False, "already_out"))

    def test_读不到原值不许当成允许零个核(self):
        """ISS-059 的三态：`current` 空表来自"读不到"，不能算成"它本来就没核"。"""
        got = reserve.plan_process([6], [])
        self.assertEqual((got.ok, got.code), (False, "unknown_current"))

    def test_没给保留编号是拒绝而不是保留空集(self):
        got = reserve.plan_process([], [0, 1])
        self.assertEqual((got.ok, got.code), (False, "empty_reserved"))

    def test_输入无序与重复都归一(self):
        got = reserve.plan_process([7, 6, 6], [3, 1, 2, 0, 6])
        self.assertEqual(got.before, (0, 1, 2, 3, 6))
        self.assertEqual(got.after, (0, 1, 2, 3))
        self.assertTrue(got.ok)

    def test_保留核本来就不在任何人集合里是_already_out(self):
        """这条是上一条的正向对照：改期望之前，[3,1,2,0] 那个用例**本来就对**。"""
        got = reserve.plan_process([7, 6, 6], [3, 1, 2, 0])
        self.assertEqual((got.ok, got.code), (False, "already_out"))

    def test_判定结果是_dataclass_不是手写字面量(self):
        """结果契约棘轮 R2/R2b 数的是产品代码里的 `{"ok": ...}`；内部判定必须走 dataclass。
        这条是**防回退**：有人把它改回 dict 就会红（同 S4 的 MainGuess）。"""
        got = reserve.plan_process([0], [0, 1])
        self.assertIsInstance(got, reserve.Removal)
        with self.assertRaises(Exception):
            got.after = (1,)          # frozen：不许改完再传出去


class TestProtectedHardGate(unittest.TestCase):
    """② PROTECTED 是硬闸：名单内 / 伪进程 / 自己，都不许进候选。"""

    def test_名单内进程连候选都不进(self):
        sift = reserve.candidates(procs(), PROTECTED, self_pid=999999)
        names = {c["name"] for c in sift.candidates}
        self.assertTrue(sift.ok)
        self.assertNotIn("svchost.exe", names)
        self.assertNotIn("explorer.exe", names)
        self.assertNotIn("system", {c["name"] for c in sift.candidates})

    def test_pid小于等于4一律排除(self):
        ids = {c["pid"] for c in reserve.candidates(procs(), PROTECTED, self_pid=1).candidates}
        self.assertNotIn(4, ids)

    def test_本工具自己也被排除(self):
        """`protected` 名单挡不住"我自己" —— 名单里没有工具箱的名字。"""
        rows = procs()
        mine = rows[5]["pid"]
        sift = reserve.candidates(rows, PROTECTED, self_pid=mine)
        self.assertNotIn(mine, {c["pid"] for c in sift.candidates})
        hit = [s for s in sift.skipped if s["pid"] == mine]
        self.assertTrue(hit, "自己没被跳过 ⇒ 保留域会把工具箱自己摘出去")

    def test_名单大小写归一(self):
        rows = [{"pid": 7777, "name": "SVCHOST.EXE"}] + procs()
        sift = reserve.candidates(rows, frozenset({"svchost.exe"}), self_pid=1)
        self.assertNotIn(7777, {c["pid"] for c in sift.candidates})

    def test_枚举条数不够就整批拒绝(self):
        sift = reserve.candidates(procs(count=3), PROTECTED, self_pid=1)
        self.assertFalse(sift.ok)
        self.assertIn(str(_FakeEngine.MIN_PLAUSIBLE_PROCESS_COUNT), sift.msg)
        self.assertEqual(sift.candidates, ())

    def test_拒绝理由里带着实测条数(self):
        sift = reserve.candidates(procs(count=7), PROTECTED, self_pid=1)
        self.assertIn("7", sift.msg)


class TestPreviewGuards(Case):
    """② 另一半：预览是只读的，且每条护栏都要能被人看见。"""

    def setUp(self):
        super().setUp()
        self.fake = self.use_engine()

    def test_不给_protected_名单直接拒绝(self):
        got = reserve.preview([6, 7], protected=())
        self.assertFalse(got["ok"])
        self.assertIn("PROTECTED", got["msg"])
        self.assertEqual(self.fake.calls, [])

    def test_保留编号为空拒绝(self):
        self.assertFalse(reserve.preview([], protected=PROTECTED)["ok"])

    def test_负数编号拒绝(self):
        got = reserve.preview([-1], protected=PROTECTED)
        self.assertFalse(got["ok"])
        self.assertIn("负", got["msg"])

    def test_越界编号拒绝(self):
        got = reserve.preview([99], protected=PROTECTED)
        self.assertFalse(got["ok"])
        self.assertIn("99", got["msg"])

    def test_保留全部核拒绝(self):
        """那等于要求每个进程在空集合上运行 —— 不是"保留所有"，是"谁都别跑"。"""
        got = reserve.preview(UNIVERSE, protected=PROTECTED)
        self.assertFalse(got["ok"])
        self.assertIn("全部", got["msg"])

    def test_字符串不许冒充集合(self):
        got = reserve.preview("6,7", protected=PROTECTED)
        self.assertFalse(got["ok"])
        self.assertIn("字符串", got["msg"])

    def test_跨处理器组时拒绝并透传理由(self):
        why = "本机逻辑处理器跨 2 个处理器组"
        self.use_engine(writable=(False, why))
        got = reserve.preview([6], protected=PROTECTED)
        self.assertFalse(got["ok"])
        self.assertEqual(got["msg"], why)

    def test_拓扑读不到时拒绝而不是当成空集(self):
        got = reserve.preview([6], protected=PROTECTED, threads=[])
        self.assertFalse(got["ok"])
        self.assertIn("拓扑", got["msg"])

    def test_预览一个字节都不写(self):
        """运行时的真判据：把写函数换成"一调就炸"，而不是只看它没被调用。"""
        def boom(*a, **kw):
            raise AssertionError("preview 里发生了写入")
        self.fake._write_affinity = boom
        got = reserve.preview([6, 7], protected=PROTECTED)
        self.assertTrue(got["ok"], got["msg"])

    def test_分桶正确_跳过项带着原因(self):
        masks = {r["pid"]: FULL for r in self.fake.procs}
        pid_tight = self.fake.procs[5]["pid"]
        masks[pid_tight] = logicals_to_mask([0, 6])       # 摘掉 6,7 就只剩 0 ⇒ 仍可
        pid_strand = self.fake.procs[6]["pid"]
        masks[pid_strand] = logicals_to_mask([6, 7])      # 摘完就空 ⇒ would_strand
        pid_readless = self.fake.procs[7]["pid"]
        masks[pid_readless] = None                        # 读不到 ⇒ unknown_current
        pid_out = self.fake.procs[8]["pid"]
        masks[pid_out] = logicals_to_mask([0, 1])         # 本来就不含 6,7 ⇒ already_out
        self.use_engine(masks=masks)
        got = reserve.preview([6, 7], protected=PROTECTED)
        codes = {r["code"] for r in got["refused"]}
        self.assertIn("would_strand", codes)
        self.assertIn("unknown_current", codes)
        self.assertIn("already_out", codes)
        self.assertNotIn(pid_out, {p["pid"] for p in got["planned"]},
                         "already_out 的进程被算进了改写计划")
        self.assertTrue(all(p["after"] and 6 not in p["after"] and 7 not in p["after"]
                            for p in got["planned"]), got["planned"])
        self.assertTrue(any(s["name"] == "svchost.exe" for s in got["skipped_protected"]))

    def test_计划里的每个进程都确实少了保留核(self):
        got = reserve.preview([4, 5, 6, 7], protected=PROTECTED)
        self.assertTrue(got["planned"], got["msg"])
        for p in got["planned"]:
            self.assertEqual(set(p["after"]), set(p["before"]) - {4, 5, 6, 7}, p)
            self.assertTrue(p["after"], p)      # 不会给出"摘完就没核"的计划


class TestDryRunIsDefault(Case):
    """③ `dry_run` 默认必须是 True；`protected` 必须没有默认值。"""

    def test_dry_run_默认_true(self):
        sig = inspect.signature(reserve.apply_reserved)
        self.assertIs(sig.parameters["dry_run"].default, True,
                      "dry_run 默认被打开 ⇒ 面板一按就改全机，这条判据存在的意义就没了")

    def test_protected_没有默认值(self):
        sig = inspect.signature(reserve.apply_reserved)
        self.assertIs(sig.parameters["protected"].default,
                      inspect.Parameter.empty,
                      "protected 一旦有默认值，调用方忘了传就等于把硬闸关掉了")

    def test_不点名_dry_run_就一个进程都不写(self):
        fake = self.use_engine()
        def boom(*a, **kw):
            raise AssertionError("默认 dry_run 竟然写了")
        fake._write_affinity = boom
        got = reserve.apply_reserved([6, 7], protected=PROTECTED)
        self.assertTrue(got["ok"])
        self.assertTrue(got["noop"])
        self.assertTrue(got["dry_run"])
        self.assertEqual(fake.calls, [])


class TestApply(Case):
    """④⑤ 真写那一支：批量事务、逆序回滚、无读回即无写。"""

    def _three(self):
        rows = procs(count=24)
        pids = [rows[0]["pid"], rows[4]["pid"], rows[5]["pid"]]
        masks = {r["pid"]: FULL for r in rows}
        return rows, pids, masks

    def test_写下去的是摘完之后的集合(self):
        rows, pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)
        got = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertTrue(got["ok"], got)
        written = {}
        for _kind, pid, logicals in fake.calls:
            written[pid] = logicals
        for pid in pids:
            self.assertEqual(sorted(written[pid]), [0, 1, 2, 3, 4, 5], pid)
        # 保留域要的是"全机别的进程都不占这几个核"，所以它动的必须是**整批候选**
        self.assertEqual(got["touched"], CANDIDATE_COUNT, got["touched"])
        self.assertTrue(all(set(v) <= {0, 1, 2, 3, 4, 5} for v in written.values()),
                        "有进程的允许集合里还留着保留核")

    def test_写后读回是承重的_读不回来就整批不_ok(self):
        """把其中一个进程的读回打坏 ⇒ 整批必须判失败（而不是"写了就当成功"）。"""
        rows, pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)
        ok_run = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertTrue(ok_run["ok"], ok_run)
        self.assertEqual(len(fake.calls), CANDIDATE_COUNT, fake.calls[:2])

        fake2 = self.use_engine(masks={r["pid"]: FULL for r in rows}, procs_=rows)
        fake2.fail_readback = {pids[1]}
        bad = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["failed"], "读回不符却没有失败步 ⇒ 这条断言是空的")

    def test_一个失败就逆序回滚已写的进程(self):
        rows, pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)
        # 让**最后一个**进程读回不符 ⇒ 前面的都已写成，必须按逆序恢复
        fake.fail_readback = {pids[-1]}
        got = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertFalse(got["ok"])
        # 替身记的是 tuple（"写回原值"= 全 8 个核），拿 list 比会永远为空
        restores = [(pid, logicals) for _kind, pid, logicals in fake.calls
                    if logicals == tuple(range(8))]
        self.assertTrue(restores, "失败后没有任何进程被恢复")
        self.assertEqual([pid for pid, _ in restores][-1], pids[0],
                         "恢复顺序不是逆序（最后写的应先恢复）")

    def test_干净回滚之后不留记录(self):
        rows, pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)
        fake.fail_readback = {pids[-1]}
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertEqual(reserve.tracked_reserved(), [],
                         "系统已经回到改动前，还挂着记录就是让清单说谎（ISS-091 的动机）")

    def test_回滚失败必须留记录并标_recovery_required(self):
        rows, pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)

        class Flaky(_FakeEngine):
            """两个洞同时开：一个进程**读回不符**（整批必须失败）+ 另一个进程的
            **回滚写**失败（半套保留域留在机器上）。
            上一版只开了第二个洞 —— 那时候整批是成功的，根本不会回滚，
            这条断言测的是空气（"红的新断言多半是我自己错了"，这次又应验）。"""
            def _write_affinity(self, pid, logicals, threads):
                self.calls.append(("write", pid, tuple(logicals)))
                if tuple(logicals) == tuple(range(8)) and pid == pids[0]:
                    return False            # 回滚这一步失败 ⇒ rollback_failed
                if pid != pids[-1]:
                    self.masks[pid] = logicals_to_mask(logicals)
                return True                 # pids[-1] 写成但 masks 不动 ⇒ 读回不符

        with mock.patch.object(reserve, "engine",
                               Flaky(rows, dict(masks),
                                     names={r["pid"]: r["name"] for r in rows},
                                     starts={r["pid"]: 1 for r in rows})):
            got = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertFalse(got["ok"])
        self.assertTrue(got["rollback_failed"], got)
        phases = {e["pid"]: e["phase"] for e in reserve.tracked_reserved()}
        self.assertTrue(phases, "回滚失败却一条记录都没留")
        self.assertIn("recovery_required", set(phases.values()), phases)

    def test_快照写盘失败就一个进程都不改(self):
        rows, _pids, masks = self._three()
        fake = self.use_engine(masks=masks, procs_=rows)
        with mock.patch.object(reserve, "_save", return_value=False):
            got = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertFalse(got["ok"])
        self.assertEqual(fake.calls, [], "没落快照却改了别人的亲和性 ⇒ 无法恢复")

    def test_无可改写对象时是_skipped_不是失败(self):
        masks = {r["pid"]: logicals_to_mask([0, 1]) for r in procs(count=24)}
        self.use_engine(masks=masks)
        got = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertFalse(got["ok"])
        self.assertTrue(got["noop"])

    def test_落盘的条目带着原值与保留核(self):
        rows, pids, masks = self._three()
        self.use_engine(masks=masks, procs_=rows)
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        entry = [e for e in reserve.tracked_reserved() if e["pid"] == pids[0]][0]
        self.assertEqual(entry["before"], list(range(8)))
        self.assertEqual(entry["after"], [0, 1, 2, 3, 4, 5])
        self.assertEqual(entry["reserved"], [6, 7])
        self.assertEqual(entry["phase"], "written")
        self.assertTrue(entry["start"], "没有进程创建时间就没法分辨 pid 复用")


class TestRestore(Case):
    """恢复侧：陈旧 / 退场 / 读不到当前值，三种都不许盲写。"""

    def _applied(self, reserved=(6, 7)):
        rows = procs(count=24)
        masks = {r["pid"]: FULL for r in rows}
        fake = self.use_engine(masks=masks, procs_=rows)
        got = reserve.apply_reserved(list(reserved), protected=PROTECTED, dry_run=False)
        self.assertTrue(got["ok"], got)
        return fake, rows, masks

    def test_恢复把核加回去并清掉记录(self):
        fake, rows, _m = self._applied()
        before = len(fake.calls)
        got = reserve.restore_reserved()
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["restored"], CANDIDATE_COUNT)
        self.assertTrue(any(logicals == tuple(range(8)) for _k, _p, logicals in
                            fake.calls[before:]), "没有一次写回是原值")
        self.assertEqual(reserve.tracked_reserved(), [],
                         "已经恢复到原值还挂着记录 ⇒ 清单会说谎")

    def test_pid被复用时一条都不写(self):
        """走**真口径**：快照里记的 start 与当前读到的 start 不一致 ⇒ 真 `snapshot_is_stale`
        判陈旧。（上一版是给替身塞了个 `return True` 的假函数，测的是我自己写的桩。）"""
        fake, rows, masks = self._applied()
        self.use_engine(masks=masks, procs_=rows,
                        starts={r["pid"]: 999 for r in rows})   # 当前创建时间全变了
        got = reserve.restore_reserved()
        self.assertEqual(self.fake.calls, [], "pid 已复用还写 ⇒ 在给无辜进程改亲和性")
        self.assertTrue(any("pid" in s.get("name", "") or s for s in got["stale"]))
        self.assertFalse(got["ok"] and got.get("restored"))

    def test_进程已退出就不写(self):
        self._applied()
        self.use_engine(names={}, procs_=procs(count=24))   # 名字一律读不到 = 都不在了
        got = reserve.restore_reserved()
        self.assertEqual(self.fake.calls, [])
        self.assertTrue(got["noop"] or "已退出" in got["msg"], got)

    def test_当前值读不到的进程跳过(self):
        self._applied()
        rows = procs(count=24)
        masks = {r["pid"]: None for r in rows}              # 连"现在是什么"都读不到
        self.use_engine(masks=masks, procs_=rows)
        got = reserve.restore_reserved()
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(len(got["unreadable"]), CANDIDATE_COUNT,
                         "读不到当前值却没有逐条记为跳过 ⇒ 恢复成功是空的")
        self.assertTrue(got["noop"], "一条都没写成却报 ok ⇒ 空事务冒充恢复完成")

    def test_没有任何记录时说_noop_而不是失败(self):
        got = reserve.restore_reserved()
        self.assertFalse(got["ok"])
        self.assertTrue(got["noop"])

    def test_恢复失败时保留记录并标_restore_pending(self):
        rows = procs(count=24)
        masks = {r["pid"]: FULL for r in rows}
        self.use_engine(masks=masks, procs_=rows)
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        # 当前值要**读得到**（是摘完之后的样子），否则走的是"无基线就不写"那条
        # skipped 分支，根本到不了"写回原值失败"
        stripped = {r["pid"]: logicals_to_mask([0, 1, 2, 3, 4, 5]) for r in rows}
        self.use_engine(masks=stripped, procs_=rows)

        def fail_write(pid, logicals, threads):
            self.fake.calls.append(("write", pid, tuple(logicals)))
            return False
        self.fake._write_affinity = fail_write
        got = reserve.restore_reserved()
        self.assertFalse(got["ok"], got)
        phases = {e["phase"] for e in reserve.tracked_reserved()}
        self.assertIn("restore_pending", phases, "恢复没做成却不留痕")
        self.assertTrue(reserve.tracked_reserved(), "恢复失败却把记录删了 ⇒ 清单从此看不见它")


class TestPrune(Case):
    """清单侧：三态口径沿用引擎那一份，不另写一个数字。"""

    def _seed(self):
        rows = procs(count=24)
        masks = {r["pid"]: FULL for r in rows}
        self.use_engine(masks=masks, procs_=rows)
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        return rows

    def test_进程不在列表里就删(self):
        rows = self._seed()
        tracked = reserve.tracked_reserved()
        alive = [{"pid": 999999, "name": "nobody.exe"}] * 30     # 全部都不认识
        got = reserve.prune_dead_reserved(processes=alive)
        self.assertEqual(got["deleted"], len(tracked))
        self.assertEqual(reserve.tracked_reserved(), [])

    def test_还活着的留着(self):
        rows = self._seed()
        got = reserve.prune_dead_reserved(processes=rows)
        self.assertEqual(got["deleted"], 0)
        self.assertTrue(reserve.tracked_reserved())

    def test_枚举条数不够时一条都不删(self):
        rows = self._seed()
        got = reserve.prune_dead_reserved(processes=rows[:3])
        self.assertEqual(got["deleted"], 0)
        self.assertIn("低于可信下限", got["reason"])

    def test_写盘失败时原样保留(self):
        rows = self._seed()
        with mock.patch.object(reserve, "_save", return_value=False):
            got = reserve.prune_dead_reserved(processes=[{"pid": 1, "name": "x"}] * 30)
        self.assertEqual(got["deleted"], 0)
        self.assertIn("写盘失败", got["reason"])

    def test_用的就是引擎那个下限常量(self):
        """第二份数字迟早和第一份对不上（ISS-150 那一族）。"""
        with open(RESERVE_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("engine.MIN_PLAUSIBLE_PROCESS_COUNT", src)
        self.assertNotIn("MIN_PLAUSIBLE_PROCESS_COUNT = ", src)


class TestNoSecondImplementation(unittest.TestCase):
    """⑥ 结构约束：这一层不许长出第二份掩码实现、第二份键拼法，也不许直接碰 Win32。"""

    def _tree(self):
        with open(RESERVE_PY, encoding="utf-8") as fh:
            return ast.parse(fh.read(), filename=RESERVE_PY)

    def _bad(self, tree):
        """`ast` 里**没有** `ast.Shift` 这个节点（我第一版写了它，直接 AttributeError）：
        移位是 `BinOp`，运算符才是 `LShift`/`RShift`。判据自己写错时它会红在这里，
        而不是静默不抓 —— 这条注释是给下一个改这段的人留的。"""
        hits = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.LShift, ast.RShift)):
                hits.add("移位运算（掩码要写 core.cpu_mask）")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [str(node.module or "")] + [a.name for a in node.names])
                for m in mods:
                    head = m.split(".")[0]
                    if head in {"ctypes", "winreg"}:
                        hits.add(f"直接导入 {head}")
                    if m.endswith("cpu_mask") and not isinstance(node, ast.ImportFrom):
                        hits.add("cpu_mask 只能按名字导入，不许 import 整模块")
            if isinstance(node, ast.Attribute) and node.attr in {
                    "SetProcessAffinityMask", "SetProcessDefaultCpuSets",
                    "SetThreadSelectedCpuSets", "OpenProcess"}:
                hits.add(f"直接调用 {node.attr}")
        return hits

    def test_reserve_里没有第二份实现(self):
        self.assertEqual(self._bad(self._tree()), set(),
                         "保留域必须走 engine 的写出口与 core.cpu_mask 的换算")

    def test_判据自身有牙(self):
        bad = ast.parse("import ctypes\nx = 1 << 3\ny = k32.SetProcessAffinityMask(h, m)\n")
        got = self._bad(bad)
        self.assertEqual(len(got), 3, got)

    def test_进程级键的拼法全仓只许有一份定义(self):
        """ISS-187 的结构约束：`pid@创建时间` 的写法在**整个包里只许定义一次**。

        与 `test_sched_snapshot.py::test_no_second_copy_of_the_rule_exists` 同一族，
        只是那份钉的是**判定**、这份钉的是**表达**：两个存储两种键写法，
        迟早会有人写第二份解析（然后两份开始互相矛盾，ISS-150/156/166 那一族）。
        扫描本身也当分母用：`where` 为空说明根目录走错了，断言照样红 —— 不会静默放行。
        """
        roots = os.path.join(BASE, "chudong_toolbox")
        defs = {"proc_state_key": [], "key_pid": []}
        for dirpath, dirnames, filenames in os.walk(roots):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dirpath, fn)
                with open(path, encoding="utf-8") as fh:
                    tree = ast.parse(fh.read(), filename=path)
                for node in ast.walk(tree):
                    if isinstance(node, ast.FunctionDef) and node.name in defs:
                        defs[node.name].append(os.path.relpath(path, BASE))
        for name, where in defs.items():
            self.assertEqual(len(where), 1,
                             f"{name} 在包里定义了 {len(where)} 次：{where}")

    def test_reserve_必须调用那一份拼法而不是自己拼(self):
        """定义只有一份还不够 —— 这一层必须**调用**它，而不是自己写个 f-string。"""
        calls = {getattr(n.func, "attr", None)
                 for n in ast.walk(self._tree()) if isinstance(n, ast.Call)}
        self.assertIn("proc_state_key", calls,
                      "保留域没调 engine.proc_state_key ⇒ 它写回了自己的键形状")
        self.assertIn("key_pid", calls,
                      "保留域没调 engine.key_pid ⇒ 清单或恢复在自己解析键")

    def test_落点与能力表对齐(self):
        """`LANDING` 说的 API 必须是 engine 里真的在调的那一个，且已在能力表登记。"""
        from chudong_toolbox.modules.sched import intents
        self.assertIn(reserve.LANDING, intents.EXECUTED_LANDINGS)
        with open(os.path.join(BASE, "chudong_toolbox", "modules", "sched", "engine.py"),
                  encoding="utf-8") as fh:
            src = fh.read().lower()
        self.assertTrue(reserve.LANDING in src,
                        "能力表说这个落点接上了，执行面里却找不到它")


class TestAutoPathsStayClean(unittest.TestCase):
    """保留域**只允许显式动作**：自动路径引用它就判红。"""

    _WATCH = ("enforce.py", "presets.py", "engine.py", "planner.py")
    _OTHERS = ("modules/scenes/engine.py", "modules/gamesession/engine.py",
               "modules/gamesession/watcher.py", "modules/dashboard/panel.py")

    def _refs(self, path):
        """这个文件里有没有引用 reserve。三种写法都得算：
        `from . import reserve` / `import a.b.reserve` / `reserve.xxx`（属性调用）。"""
        try:
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
        except (OSError, SyntaxError):
            return []
        hits = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(
                    a.name == "reserve" for a in node.names):
                hits.append(node.lineno)
            elif isinstance(node, ast.Import) and any(
                    a.name.split(".")[-1] == "reserve" for a in node.names):
                hits.append(node.lineno)
            elif (isinstance(node, ast.Attribute)
                  and isinstance(node.value, ast.Name)
                  and node.value.id == "reserve"):
                hits.append(node.lineno)
        return hits

    def test_sched_内部自动路径不引用保留域(self):
        root = os.path.join(BASE, "chudong_toolbox", "modules", "sched")
        for name in self._WATCH:
            self.assertEqual(self._refs(os.path.join(root, name)), [],
                             f"{name} 引用了 reserve：保留域不进无人看管路径")

    def test_场景档与游戏会话不引用保留域(self):
        root = os.path.join(BASE, "chudong_toolbox")
        for rel in self._OTHERS:
            self.assertEqual(self._refs(os.path.join(root, rel)), [],
                             f"{rel} 引用了 reserve")

    def test_判据自身有牙(self):
        """**必须把合成样本喂给 `_refs` 本人。** 上一版在这里另写了一段 AST 遍历，
        于是 `_refs` 就算恒返回空也照样"有牙" —— 控制组没测到判据本身，等于没测
        （本仓反复登记的"恒真空转"形状，这次是我自己写的判据撞上）。"""
        src = ("from . import reserve\n"
               "import chudong_toolbox.modules.sched.reserve\n"
               "reserve.apply_reserved([1], protected=set())\n")
        fd, path = tempfile.mkstemp(suffix=".py")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(src)
            hits = self._refs(path)
        finally:
            os.unlink(path)
        self.assertEqual(len(hits), 3, hits)
        # 反向对照：不该有引用的文件必须真的扫不到，否则"红"没有信息量
        self.assertEqual(self._refs(RESERVE_PY), [],
                         "reserve 自己被算成了引用者 ⇒ 扫描口径过头")
        self.assertEqual(self._refs(os.path.join(
            BASE, "chudong_toolbox", "no_such_file.py")), [])


class TestStoreShape(Case):
    """状态文件：不与进程级/线程级快照互相覆盖，且清单字段可核对。"""

    def test_用的是自己那份状态文件而不是别人的(self):
        """三份存储各管一件事：进程级(sched_state) / 线程级(sched_thread_state) /
        保留域(sched_reserved_state)。写进别人的文件里会让两侧的清单互相打架，
        而这条只能从源码判 —— 判据跑的时候路径已经被 setUp 换成临时目录了。"""
        with open(RESERVE_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("sched_reserved_state.json", src)
        for other in ("sched_thread_state.json", "sched_state.json"):
            self.assertNotIn(other, src, f"保留域去动了 {other} 的存储")

    def test_不重复定义进程枚举下限(self):
        with open(RESERVE_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("engine.MIN_PLAUSIBLE_PROCESS_COUNT", src)
        self.assertNotIn("MIN_PLAUSIBLE_PROCESS_COUNT =", src)

    def test_pending_recovery_只报还需要人处理的(self):
        rows = procs(count=24)
        self.use_engine(masks={r["pid"]: FULL for r in rows}, procs_=rows)
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertTrue(reserve.pending_recovery())
        reserve.restore_reserved()
        self.assertEqual(reserve.pending_recovery(), [])


class TestInstanceLevelKeys(Case):
    """保留域存储的键形状（ISS-187）：**复用引擎那一份 `pid@创建时间`**，不造第三种写法。

    这批断言测的不是"键长什么样"（那个字面形状由 `test_sched_snapshot.py` 钉），
    而是**同一个 pid 的两个实例在盘上各有自己的格子**：旧形状下第二次施加会把第一次
    记的 `before` 覆盖掉，于是「解除保留域」只能回到后一次摘核之前，而不是最初的状态。
    """

    PID = 5000

    def _rows(self):
        rows = procs(count=24)
        return rows, {r["pid"]: FULL for r in rows}

    def test_施加写入的键是引擎那份拼法(self):
        rows, masks = self._rows()
        self.use_engine(masks=masks, procs_=rows,
                        starts={r["pid"]: 1000 for r in rows})
        out = reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        self.assertTrue(out["ok"], out.get("msg"))
        want = engine.proc_state_key(self.PID, 1000)
        data = reserve._load()
        self.assertIn(want, data, f"盘上没有实例级键：{sorted(data)[:3]}")
        self.assertEqual(data[want]["start"], 1000, "键与值里的 start 必须是同一个")

    def test_同pid两个实例各留一条记录(self):
        """换键要买到的东西：第二次施加不覆盖第一个实例的原值。"""
        rows, masks = self._rows()
        fake = self.use_engine(masks=masks, procs_=rows,
                               starts={r["pid"]: 1000 for r in rows})
        self.assertTrue(reserve.apply_reserved([6, 7], protected=PROTECTED,
                                               dry_run=False)["ok"])
        first = dict(reserve._load()[engine.proc_state_key(self.PID, 1000)])
        # 同一 pid 换了创建时间 = 另一个实例
        fake.starts = {r["pid"]: (2000 if r["pid"] == self.PID else 1000) for r in rows}
        fake.masks[self.PID] = FULL
        self.assertTrue(reserve.apply_reserved([4, 5], protected=PROTECTED,
                                               dry_run=False)["ok"])
        data = reserve._load()
        second = data[engine.proc_state_key(self.PID, 2000)]
        self.assertEqual(first["before"], second["before"],
                         "两条记录的 before 都写着改动前，但第一条必须属于第一个实例")
        self.assertEqual(first["reserved"], [6, 7])
        self.assertEqual(second["reserved"], [4, 5])
        self.assertNotEqual(first["start"], second["start"],
                            "两条记录靠 start 分开；batch 是秒级时间戳，同一秒内会相等，"
                            "拿它当区分依据的判据本身就不成立")

    def test_按pid恢复只写当前实例那一条(self):
        rows, masks = self._rows()
        fake = self.use_engine(masks=masks, procs_=rows,
                               starts={r["pid"]: 1000 for r in rows})
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        fake.starts = {r["pid"]: (2000 if r["pid"] == self.PID else 1000) for r in rows}
        reserve.apply_reserved([4, 5], protected=PROTECTED, dry_run=False)
        dead = engine.proc_state_key(self.PID, 1000)
        live = engine.proc_state_key(self.PID, 2000)
        fake.calls.clear()
        out = reserve.restore_reserved(pid=self.PID)
        self.assertEqual(int(out.get("restored", 0)), 1,
                         f"应当只恢复当前实例那一条：{out.get("msg")}")
        self.assertEqual(len(out.get("stale") or []), 1,
                         "另一个实例的记录必须报 pid 已被复用，而不是被写回去")
        data = reserve._load()
        self.assertNotIn(live, data, "恢复成功的记录该从清单里退掉")
        self.assertIn(dead, data, "陈旧记录不许由这次操作删除，交给清理按存活判定收")

    def test_解不出pid的键不参与恢复(self):
        """手工改过盘/写坏 ⇒ 宁可一条不写，也不凭"它大概是这个 pid"去改别人的亲和性。"""
        rows, masks = self._rows()
        fake = self.use_engine(masks=masks, procs_=rows,
                               starts={r["pid"]: 1000 for r in rows})
        reserve._save({"nonsense-key": {
            "ts": 1, "pid": self.PID, "name": "game.exe", "start": 1000,
            "before": [0, 1, 2, 3], "after": [6, 7], "phase": "written"}})
        out = reserve.restore_reserved(pid=self.PID)
        self.assertFalse(out["ok"])
        self.assertEqual([c for c in fake.calls if c[0] == "write"], [],
                         "键解不出 pid 的条目被恢复了 = 凭猜测写别人的进程")

    def test_清单从两种键都解出真实pid(self):
        self.use_engine()
        reserve._save({engine.proc_state_key(self.PID, 1000): {"ts": 2},
                       "5001": {"ts": 1}})
        rows = {int(r["pid"]): r["key_shape"] for r in reserve.tracked_reserved()}
        self.assertEqual(sorted(rows), [5000, 5001],
                         f"复合键被解成 0 时清单上会出现一个不存在的进程：{rows}")
        self.assertEqual(rows[5000], "pid@start")
        self.assertEqual(rows[5001], "pid", "能不能定到实例是另一件事，得如实标")

    def test_清单对解不出pid的键留显式标记(self):
        self.use_engine()
        reserve._save({"zzz": {"ts": 1}})
        row = reserve.tracked_reserved()[0]
        self.assertEqual(row["pid"], 0)
        self.assertTrue(row.get("key_unreadable"),
                        "只报 pid 0 是巧合，不是判定：必须有显式标记")

    def test_清理不因为键形状而删掉活进程的记录(self):
        rows, masks = self._rows()
        self.use_engine(masks=masks, procs_=rows,
                        starts={r["pid"]: 1000 for r in rows})
        reserve.apply_reserved([6, 7], protected=PROTECTED, dry_run=False)
        before = len(reserve._load())
        out = reserve.prune_dead_reserved(processes=rows)
        self.assertEqual(int(out["deleted"]), 0,
                         f"进程都还活着却删了 {out["deleted"]} 条：{out.get("reason")}")
        self.assertEqual(len(reserve._load()), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
