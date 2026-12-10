# -*- coding: utf-8 -*-
r"""编译产物 → 真实应用的判据（S3 后半：`apply_compiled` 与 CPU Sets 那第五种改动）。

沿用 S0 立下的夹具纪律：**假系统必须会真的变**。桩只记「被调用过」的话，
一个不读回的实现也能过关 —— 那正是 ISS-164 藏了很久的原因（见
`tests/test_sched_restore_txn.py` 的 docstring）。所以这里每个写桩都改 `cur`，
读桩读的是 `cur`。

四条形状各占一组断言：
① `compiled.soft` 决定写哪一种（掩码 vs CPU Set），两条路都逐项读回；
② **读不到原值就不动手**（老 Windows 没有这对导出 ⇒ `read_cpu_sets` 给 None ⇒ 整笔拒），
   这条与 `affinity_writable` 的第二条理由是同一个规矩在第五种改动上的落地；
③ 快照必须带上第五项，恢复才覆盖得到它 —— 恢复不覆盖的改动 = 用户撤不回来的改动；
④ 互斥：同一次调用既给编号又给标识 ⇒ 拒（"两个都写、后写覆盖先写"会让回读比对
   看着一致而语义被偷换）。
"""
import ast
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.audit import engine as au  # noqa: E402
from chudong_toolbox.modules.sched import compiler as C  # noqa: E402
from chudong_toolbox.modules.sched import engine as se  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENGINE_PY = os.path.join(REPO, "modules", "sched", "engine.py")
PID = 7777

THREADS = [{"logical": i, "group": 0, "core": i // 2, "cpu_set_id": 256 + i,
            "efficiency": 0, "thread_index": i % 2} for i in range(8)]
ORIG = {"affinity": 0x0F, "priority": 0x20, "io": 2, "memory": 5,
        "cpusets": [], "error": ""}


def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class Fake:
    """会变的假系统：写成功就改 `cur`；`fail_field` 指名某一项"接口成功但不改状态"。"""

    def __init__(self, snapshot=None, current=None, cpusets_ok=True):
        self.state = {str(PID): dict(snapshot)} if snapshot else {}
        self.cur = dict(current if current else ORIG)
        self.cur.setdefault("cpusets", [])
        self.writes = []
        self.fail_field = None
        self.cpusets_ok = cpusets_ok

    # ---- 盘上的那份改动前快照 ----------------------------------------------
    def load(self):
        return {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.state.items()}

    def save(self, data):
        # 整份重写（与真实现一致）：用 update() 的话 forget() 的删除永远表现不出来
        self.state = {k: (dict(v) if isinstance(v, dict) else v) for k, v in data.items()}
        return True

    # ---- 五项读写 ----------------------------------------------------------
    def read_state(self, pid):
        # 真实现里 read_state 的 cpusets 就是**转调 read_cpu_sets** 得来的，
        # 桩必须照同样的组成来拼：直接抄 cur 里的值会让"读不到原值"这一档
        # 在桩里永远不成立（第一版就这样把拒绝路径测成了写入路径）。
        out = dict(self.cur)
        out["cpusets"] = self.read_cpu_sets(pid)
        return out

    def read_cpu_sets(self, pid):
        if not self.cpusets_ok:
            return None
        return list(self.cur.get("cpusets") or [])

    def w_affinity(self, pid, logicals, threads):
        mask = se.logicals_to_mask(logicals)
        self.writes.append(("affinity", mask))
        if self.fail_field != "affinity":
            self.cur["affinity"] = mask
        return True

    def r_affinity(self, pid, mask):
        """`_restore_affinity(pid, mask)` 只有两个参数（掩码，不是编号）。"""
        self.writes.append(("affinity", mask))
        if self.fail_field != "affinity":
            self.cur["affinity"] = mask
        return True

    def w_cpusets(self, pid, ids):
        want = [] if ids is None else sorted({int(i) for i in ids})
        self.writes.append(("cpusets", want))
        if self.fail_field != "cpusets":
            self.cur["cpusets"] = want
        return True

    def w(self, key):
        def inner(pid, value):
            self.writes.append((key, value))
            if self.fail_field != key:
                self.cur[key] = value
            return True
        return inner

    def patches(self):
        return (
            mock.patch.object(au, "log_change", return_value=True),
            mock.patch.object(se, "_load_state", side_effect=self.load),
            mock.patch.object(se, "_save_state", side_effect=self.save),
            mock.patch.object(se, "_process_name", return_value="game.exe"),
            mock.patch.object(se, "_process_start_time", side_effect=lambda pid: 2000),
            mock.patch.object(se, "cpu_threads", return_value=[dict(t) for t in THREADS]),
            mock.patch.object(se, "read_state", side_effect=self.read_state),
            mock.patch.object(se, "read_cpu_sets", side_effect=self.read_cpu_sets),
            mock.patch.object(se, "_write_affinity", side_effect=self.w_affinity),
            mock.patch.object(se, "_restore_affinity", side_effect=self.r_affinity),
            mock.patch.object(se, "_write_cpu_sets", side_effect=self.w_cpusets),
            mock.patch.object(se, "_write_priority", side_effect=self.w("priority")),
            mock.patch.object(se, "_write_io", side_effect=self.w("io")),
            mock.patch.object(se, "_write_memory", side_effect=self.w("memory")),
        )

    def run(self, fn, *args, **kw):
        import contextlib
        with contextlib.ExitStack() as stack:
            for p in self.patches():
                stack.enter_context(p)
            return fn(*args, **kw)


HARD = C.Compiled(ok=True, logicals=(0, 1, 2, 3), cpu_set_ids=(256, 257, 258, 259),
                  mask=0b1111, group=0, soft=False)
SOFT = C.Compiled(ok=True, logicals=(0, 1, 2, 3), cpu_set_ids=(256, 257, 258, 259),
                  mask=0b1111, group=0, soft=True)
SNAP_FULL = {"ts": 1, "name": "game.exe", "start": 2000, "affinity": 0x0F,
             "priority": 0x20, "io": 2, "memory": 5, "cpusets": [260, 261]}
CUR_AFTER = {"affinity": 0xFF, "priority": 0x80, "io": 4, "memory": 1, "cpusets": [256, 257]}


class TestDispatch(unittest.TestCase):
    def test_硬掩码产物只写亲和性(self):
        fake = Fake(SNAP_FULL, CUR_AFTER)
        out = fake.run(se.apply_compiled, PID, HARD, priority=128)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual([k for k, _ in fake.writes], ["affinity", "priority"],
                         f"不该碰 CPU Sets：{fake.writes}")

    def test_软绑产物只写CPU_Set集合(self):
        fake = Fake(SNAP_FULL, CUR_AFTER)
        out = fake.run(se.apply_compiled, PID, SOFT, io=1)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual([k for k, _ in fake.writes], ["io", "cpusets"],
                         "第五项排在原有四项之后")
        self.assertEqual(fake.cur["cpusets"], [256, 257, 258, 259])

    def test_产物不可用时零写入(self):
        bad = C.Compiled(ok=False, code=C.CODE_EXECUTOR_MISSING,
                         reasons=("这些开关还没有执行面",))
        fake = Fake(SNAP_FULL, CUR_AFTER)
        out = fake.run(se.apply_compiled, PID, bad)
        self.assertFalse(out["ok"])
        self.assertEqual(fake.writes, [], "被拒的应用不许留下半个写入")
        self.assertIn(C.CODE_EXECUTOR_MISSING, out["msg"], "拒绝的理由要带上编译码")

    def test_空集合产物一律拒(self):
        for compiled in (C.Compiled(ok=True, logicals=(), soft=False),
                         C.Compiled(ok=True, logicals=(0, 1), cpu_set_ids=(), soft=True)):
            with self.subTest(soft=compiled.soft):
                fake = Fake(SNAP_FULL, CUR_AFTER)
                out = fake.run(se.apply_compiled, PID, compiled)
                self.assertFalse(out["ok"])
                self.assertEqual(fake.writes, [])

    def test_互斥的两个来源必须拒(self):
        """直接调 `apply()` 时也可能两个都给 —— 那不能"后写覆盖先写"。"""
        fake = Fake(SNAP_FULL, CUR_AFTER)
        out = fake.run(se.apply, PID, logicals=[0, 1], cpusets=[256])
        self.assertFalse(out["ok"])
        self.assertEqual(fake.writes, [])
        self.assertIn("二选一", out["msg"])


class TestRefuseWithoutOriginal(unittest.TestCase):
    def test_读不到原值时整笔拒且零写入(self):
        """老 Windows 没有这对导出 ⇒ 软绑不可恢复 ⇒ 不许动。"""
        fake = Fake(SNAP_FULL, CUR_AFTER, cpusets_ok=False)
        out = fake.run(se.apply_compiled, PID, SOFT)
        self.assertFalse(out["ok"], out["msg"])
        self.assertEqual([k for k, _ in fake.writes], [])
        self.assertIn("读不到", out["msg"])
        key = se.proc_state_key(PID, 2000)
        self.assertIn(key, fake.state,
                      "拒了就不该把原来的快照弄丢（键从 pid 升到 pid@start 是**搬动**，不是丢弃）")
        self.assertEqual(fake.state[key], SNAP_FULL, "惰性迁移只许改键，不许改任何一个字段")

    def test_接口说成功但状态没变必须被读回抓到(self):
        fake = Fake(SNAP_FULL, CUR_AFTER)
        fake.fail_field = "cpusets"
        out = fake.run(se.apply_compiled, PID, SOFT)
        self.assertFalse(out["ok"], "桩不改状态而结果报成功 = 第五种改动没接进读回")
        self.assertIn("未落盘", out["msg"])
        # 快照必须留着（可重试），且回滚要把这一项再写一次（写过就在回滚之列）
        key = se.proc_state_key(PID, 2000)
        self.assertIn(key, fake.state, "恢复失败之后快照还在，下次还能重试")
        self.assertEqual(fake.state[key], SNAP_FULL, "回滚路径不许顺手改快照内容")
        self.assertEqual([k for k, _ in fake.writes], ["cpusets", "cpusets"],
                         "失败项也写过一次，回滚必须把它写回恢复前的当前值")


class TestSnapshotAndRestore(unittest.TestCase):
    def test_快照记下第五项原值(self):
        fake = Fake()
        fake.run(se.apply_compiled, PID, SOFT)
        key = se.proc_state_key(PID, 2000)
        self.assertIn(key, fake.state,
                      "新写的快照必须落在实例级键上（ISS-172），旧形状只保留读路径")
        entry = fake.state[key]
        self.assertEqual(entry["cpusets"], [], "改动前是「未设置」，恢复要能回到未设置")

    def test_恢复把软绑写回原集合(self):
        fake = Fake(SNAP_FULL, CUR_AFTER)
        out = fake.run(se.restore, PID)
        self.assertTrue(out["ok"], out["msg"])
        self.assertIn(("cpusets", [260, 261]), fake.writes,
                      f"恢复必须覆盖第五项：{fake.writes}")
        self.assertEqual(fake.cur["cpusets"], [260, 261])
        self.assertNotIn(str(PID), fake.state, "全恢复成功才允许把快照忘掉")

    def test_恢复把未设置回成清除(self):
        snap = dict(SNAP_FULL, cpusets=[])
        fake = Fake(snap, CUR_AFTER)
        out = fake.run(se.restore, PID)
        self.assertTrue(out["ok"], out["msg"])
        self.assertIn(("cpusets", []), fake.writes, "[] 是「清掉软绑」，不是「没有原值」")
        self.assertEqual(fake.cur["cpusets"], [])

    def test_旧快照没有第五项时不凭空写清除(self):
        """v1.2.89 之前存的快照没有 cpusets 键 ⇒ 恢复不许"顺手清一次"（那是新写）。"""
        snap = {k: v for k, v in SNAP_FULL.items() if k != "cpusets"}
        fake = Fake(snap, CUR_AFTER)
        out = fake.run(se.restore, PID)
        self.assertTrue(out["ok"], out["msg"])
        self.assertNotIn("cpusets", [k for k, _ in fake.writes])


class TestCriteriaBite(unittest.TestCase):
    """反证：CPU Sets 那一步真的带着读回与期望值，且摘掉就会被自己的判据抓到。"""

    def _cpusets_step(self, src):
        tree = ast.parse(src)
        apply_fn = next(n for n in tree.body
                        if isinstance(n, ast.FunctionDef) and n.name == "apply")
        for call in ast.walk(apply_fn):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) \
                    and call.func.attr == "write":
                labels = [a.value for a in call.args if isinstance(a, ast.Constant)]
                if "CPU Set 集合" in labels:
                    return {k.arg for k in call.keywords}
        return None

    def test_真文件那一步带读回与期望(self):
        kw = self._cpusets_step(_text(ENGINE_PY))
        self.assertIsNotNone(kw, "apply() 里已经没有 CPU Set 那一步了？")
        self.assertEqual(kw, {"target", "restore", "read_back", "expect"},
                         f"那一步的护栏不全：{kw}")

    def test_摘掉read_back必须红(self):
        src = _text(ENGINE_PY)
        mut = src.replace("                  read_back=lambda: read_cpu_sets(pid),\n", "")
        self.assertNotEqual(mut, src, "变异没落地（锚点字符串要跟着实现更新）")
        kw = self._cpusets_step(mut)
        self.assertIsNotNone(kw, "变异之后那一步整体消失了 ⇒ 抽取函数在抓别的东西")
        self.assertNotIn("read_back", kw, "摘掉读回而判据仍在 ⇒ 上面那条断言是空的")


if __name__ == "__main__":
    unittest.main(verbosity=2)
