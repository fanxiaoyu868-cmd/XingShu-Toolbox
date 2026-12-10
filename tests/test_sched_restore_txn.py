# -*- coding: utf-8 -*-
r"""`sched` 的恢复必须走事务、掩码口径必须只有一份、规则匹配必须说到做到（S0，ISS-164~167）。

这一批四条都出自「学 FlexCore 分层」之前的地基检查（计划 S0）：四条的共同点是
**护栏装在旁边、而不是装在真正的失败点上**（与 ISS-152/159/161 同一条纪律）。

① **`engine.restore()` 原先完全绕在 F2 之外**（改前形状）：

    result = apply(pid, logicals=None, priority=…, io=…, memory=…)   # 三项走事务
    if entry.get("affinity") is not None:
        ok = _restore_affinity(pid, entry["affinity"])                # ← 事务之外
    if result.get("ok"): forget(pid)

   `restore:` 这个动作里**唯一没有写后复读的就是亲和性**，而它恰好是最容易"接口
   成功、系统没变"的一项（跨处理器组时 `SetProcessAffinityMask` 只能给出当前组的
   64 位掩码，见 `affinity_writable` 自己写的第二条理由）。

② **只改过亲和性的进程，恢复一定谎报失败**：上面那行 `apply(..., logicals=None,
   priority=None, io=None, memory=None)` 撞上 `apply` 的早退
   「没有选择任何要应用的设置」⇒ `result["ok"]` 是 False ⇒ 亲和性其实已经恢复成功，
   用户看到的是一句失败，而快照永不清除（`prune_dead` 之前一直挂着）。
   「读不到 / 没得选」被当成「做完了」的反面：这里是被当成「失败了」——同一个族。

③ **掩码↔编号在本文件里手写过四遍**（`ccd_groups`、`_write_affinity`、`apply` 的
   `expect`、`_restore_affinity`）。其中 `apply` 与 `_write_affinity` 各算一次同一个
   掩码，而 `_restore_affinity` 那份 `range(64)` 扫描没有越界检查——
   收成 :func:`logicals_to_mask` / :func:`mask_to_logicals` 一份，
   并且**新函数对越界编号抛错**：手写版本遇到 `n >= 64` 会静默产出高位被丢弃的掩码，
   "绑 70 号核"就变成"绑 6 号核"。

④ **`enforce` 的 docstring 拿 ``svc*.exe`` 当例子，而匹配只认精确相等** ⇒ 注释里的
   前提代码里没有。这里选择把它实现出来（`*` / `?`），并配一条 `rule_is_too_broad`：
   字面部分不足 3 个字符的通配键（``*.exe``）在无人看管的自动路径上直接跳过——
   绑错一个进程能逐个恢复，绑错全机每一个进程意味着逐进程回滚，而那条路上没有人当场看。

判据四层：行为面（事务 / 读回 / 回滚 / 谎报）、helper 的行为面（掩码↔编号往返与越界；
**唯一性那条判据已扩到全产品代码，见 `tests/test_sched_mask_single_source.py`** ——
本文件不再重复扫位运算，两份量同一件事的判据正是这批缺陷要治的病）、
匹配面（通配命中、PROTECTED 硬闸、过宽键被拦），
以及**备份豁免的结构前提**（`TestWriteFieldClosure`：`verify_backup_before_write` 按函数体
找备份证据，看不见「备份在外层 `restore()`、写入在内层闭包 `_write_field`」的嵌套，
所以那条 `CALLER_EXEMPT` 是必需的——而必需的豁免就得被钉住，否则它是一张空头支票）。
**反证**见 `TestCriteriaBite` 与各对照类的合成源码。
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

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

import verify_backup_before_write as G  # noqa: E402

from chudong_toolbox.modules.audit import engine as au  # noqa: E402
from chudong_toolbox.modules.sched import engine as se  # noqa: E402
from chudong_toolbox.modules.sched import enforce  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENGINE_PY = os.path.join(REPO, "modules", "sched", "engine.py")
ENFORCE_PY = os.path.join(REPO, "modules", "sched", "enforce.py")

PID = 9001


def _text(path: str) -> str:
    with open(path, encoding='utf-8') as fh:
        return fh.read()


# --------------------------------------------------- 判据①的豁免：闭包结构前提（AST）


def _call_name(node) -> str:
    if not isinstance(node, ast.Call):
        return ''
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return ''


def _closure_problems(src: str, filename: str = 'engine.py') -> list[str]:
    """检查「`_write_field` 是 restore 的闭包、只经事务触达、每步写前都 backup 过」。

    真文件与合成对照共用这一份实现（与 `test_sched_mask_single_source.py` 同一纪律）。
    它存在的理由：`verify_backup_before_write` 按**函数体**找备份证据，看不见「备份在外层、
    写入在内层」的嵌套，所以那条 `CALLER_EXEMPT` 是必需的 —— 而必需的豁免必须被钉住，
    否则它就变成一张谁都能签的空头支票（ISS-095 开那张表时的原话）。
    """
    tree = ast.parse(src)
    top = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    restore = next((n for n in top if n.name == 'restore'), None)
    if restore is None:
        return [f'{filename}: 找不到模块级 restore()']
    out: list[str] = []

    if any(n.name == '_write_field' for n in top):
        out.append(f'{filename}: `_write_field` 定义在模块级 —— 豁免的理由是「restore 的闭包、'
                   f'别处不可达」，提到模块级后任何调用方都能裸调它')
    nested = [n for n in ast.walk(restore)
              if isinstance(n, ast.FunctionDef) and n.name == '_write_field']
    if len(nested) != 1:
        out.append(f'{filename}: restore() 体内应有且仅有一个 `_write_field` 闭包'
                   f'（实际 {len(nested)} 个）')

    parent: dict[int, object] = {}
    for node in ast.walk(restore):
        for child in ast.iter_child_nodes(node):
            parent[id(child)] = node

    def in_lambda(node) -> bool:
        cur = parent.get(id(node))
        while cur is not None and cur is not restore:
            if isinstance(cur, ast.Lambda):
                return True
            cur = parent.get(id(cur))
        return False

    calls = [n for n in ast.walk(restore) if _call_name(n) == '_write_field']
    if not calls:
        out.append(f'{filename}: restore() 里已无 `_write_field` 调用（豁免条目该跟着删）')
    for n in calls:
        if not in_lambda(n):
            out.append(f'{filename}:{n.lineno} `_write_field` 不在 Lambda 内被调用 —— '
                       f'写入步必须交给事务，不能当场执行')

    backups = [n for n in ast.walk(restore) if _call_name(n) == 'backup']
    if not any(any(isinstance(a, ast.Name) and a.id == 'target' for a in n.args)
               or any(k.arg == 'target' for k in n.keywords) for n in backups):
        out.append(f'{filename}: restore() 里没有 backup(target, …) —— '
                   f'「每一步写前都备份过」这句话必须有出处')
    writes = [n for n in ast.walk(restore) if _call_name(n) == 'write']
    loose = [n for n in writes
             if not any(k.arg == 'target' and isinstance(k.value, ast.Name)
                        and k.value.id == 'target' for k in n.keywords)]
    if not writes or loose:
        out.append(f'{filename}: 有 write(...) 步没把同一个 target 交出来'
                   f'（写入与备份的键必须成对）')
    return out


# ------------------------------------------------------------- 行为面夹具（全打桩）


class _Fake:
    """一个"会变的假系统"：写成功就把 cur 改掉，读回读到的是 cur。

    旧夹具的桩只记"被调用过"，所以"写完不读回"的实现也能过关——那正是
    ISS-164 藏了这么久的原因。
    """

    def __init__(self, snapshot: dict, current: dict):
        self.state = {str(PID): dict(snapshot)}
        self.cur = dict(current)
        self.writes: list[tuple[str, object]] = []
        self.fail_field: str | None = None      # 指名某项"写不进"

    def load(self):
        return {k: dict(v) for k, v in self.state.items()}

    def save(self, data):
        self.state = {k: dict(v) for k, v in data.items()}
        return True

    def read_state(self, pid):
        return dict(self.cur)

    def w(self, key):
        def inner(pid, value):
            self.writes.append((key, value))
            if self.fail_field == key:
                return True          # 接口"成功"，但系统没变 —— 读回会抓到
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
            mock.patch.object(se, "read_state", side_effect=self.read_state),
            mock.patch.object(se, "_restore_affinity", side_effect=self.w("affinity")),
            mock.patch.object(se, "_write_priority", side_effect=self.w("priority")),
            mock.patch.object(se, "_write_io", side_effect=self.w("io")),
            mock.patch.object(se, "_write_memory", side_effect=self.w("memory")),
        )

    def restore(self):
        import contextlib
        with contextlib.ExitStack() as stack:
            for p in self.patches():
                stack.enter_context(p)
            return se.restore(PID)


SNAP_FULL = {"ts": 1, "name": "game.exe", "start": 2000,
             "affinity": 0xFF, "priority": 0x20, "io": 2, "memory": 5}
CUR_MODIFIED = {"affinity": 0x0F, "priority": 0x80, "io": 4, "memory": 1}


class TestRestoreUsesTransaction(unittest.TestCase):
    def test_全部成功时逐项写回原值并清快照(self):
        fake = _Fake(SNAP_FULL, CUR_MODIFIED)
        out = fake.restore()
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual([t for t, _ in fake.writes],
                         ["affinity", "priority", "io", "memory"])
        self.assertNotIn(str(PID), fake.state, "全部恢复成功后快照必须被消费掉")

    def test_亲和性写不进时读回必须抓到并回滚其余三项(self):
        """改前的形状：亲和性不读回 ⇒ 这一条会**报成功**。"""
        fake = _Fake(SNAP_FULL, CUR_MODIFIED)
        fake.fail_field = "affinity"
        out = fake.restore()
        self.assertFalse(out["ok"], "接口返回真值但系统没变，必须算失败")
        self.assertIn("未落盘", out["msg"])
        self.assertIn(str(PID), fake.state, "没恢复干净就不许把快照忘掉")
        # 失败那项本身也"写过一次"（接口返回真值），所以它同样在回滚之列 ——
        # 顺序必须逆序（memory → io → priority → affinity），回滚写的是恢复前的当前值
        self.assertEqual(fake.writes,
                         [("affinity", 0xFF), ("priority", 0x20), ("io", 2), ("memory", 5),
                          ("memory", 1), ("io", 4), ("priority", 0x80), ("affinity", 0x0F)],
                         "必须逆序回滚本次写入过的每一项")

    def test_只改过亲和性的进程不许再谎报恢复失败(self):
        """ISS-165：快照里只有 affinity 时，改前 `apply()` 四项全 None ⇒ 早退谎报失败。"""
        snap = dict(SNAP_FULL, priority=None, io=None, memory=None)
        fake = _Fake(snap, CUR_MODIFIED)
        out = fake.restore()
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual([t for t, _ in fake.writes], ["affinity"])
        self.assertNotIn(str(PID), fake.state)

    def test_快照里一个原值都没有时不写不清并说明原因(self):
        snap = dict(SNAP_FULL, affinity=None, priority=None, io=None, memory=None)
        fake = _Fake(snap, CUR_MODIFIED)
        out = fake.restore()
        self.assertEqual(fake.writes, [], "没有任何原值就不许凭空写")
        self.assertIn(str(PID), fake.state, "这不是「恢复完成」，不能悄悄吞掉记录")
        self.assertIn("没有记录任何原值", out["msg"])

    def test_快照属于别的进程实例时一个字都不写(self):
        fake = _Fake(dict(SNAP_FULL, start=1000, name="dead.exe"), CUR_MODIFIED)
        out = fake.restore()
        self.assertFalse(out["ok"])
        self.assertEqual(fake.writes, [])


class TestMaskHelpers(unittest.TestCase):
    def test_往返一致(self):
        for logicals in ([0, 1], [3, 5, 31], list(range(64))):
            mask = se.logicals_to_mask(logicals)
            self.assertEqual(se.mask_to_logicals(mask), sorted(set(logicals)))

    def test_越界编号必须抛而不是静默丢高位(self):
        with self.assertRaises(ValueError):
            se.logicals_to_mask([70])
        with self.assertRaises(ValueError):
            se.logicals_to_mask([-1])

    def test_None与零都给空表但含义不同由调用方判(self):
        self.assertEqual(se.mask_to_logicals(None), [])
        self.assertEqual(se.mask_to_logicals(0), [])


class TestRuleMatching(unittest.TestCase):
    def test_精确键行为不变(self):
        self.assertTrue(enforce.rule_matches("game.exe", "game.exe"))
        self.assertFalse(enforce.rule_matches("game.exe", "other.exe"))

    def test_通配键现在真的会命中(self):
        self.assertTrue(enforce.rule_matches("svc12.exe", "svc*.exe"))
        self.assertFalse(enforce.rule_matches("other.exe", "svc*.exe"))
        self.assertTrue(enforce.rule_matches("game1.exe", "game?.exe"))

    def test_过宽键被拦(self):
        self.assertTrue(enforce.rule_is_too_broad("*.exe"))
        self.assertTrue(enforce.rule_is_too_broad("s*.exe"))
        self.assertFalse(enforce.rule_is_too_broad("svc*.exe"))
        self.assertFalse(enforce.rule_is_too_broad("game.exe"), "精确键不归这里管")

    def test_plan_通配命中非保护进程但绝不碰PROTECTED(self):
        rules = [{"exe": "svc*.exe", "enabled": True, "preset": "p"}]
        procs = [{"pid": 100, "name": "svcmon.exe"},
                 {"pid": 101, "name": "svchost.exe"},       # PROTECTED
                 {"pid": 4, "name": "svcsystem.exe"}]        # pid<=4
        got = enforce.plan(rules, procs, applied=set(), self_pid=-1)
        self.assertEqual(got, [("svc*.exe", 100)],
                         f"只该命中那个普通进程：{got}")

    def test_plan_过宽通配键不产出目标(self):
        rules = [{"exe": "*.exe", "enabled": True, "preset": "p"}]
        procs = [{"pid": 100, "name": "anything.exe"}]
        self.assertEqual(enforce.plan(rules, procs, applied=set(), self_pid=-1), [])


class TestCriteriaBite(unittest.TestCase):
    """反证：判据必须能抓到退化形状，而不是恒绿。"""

    def test_恢复事务的判据能抓到不读回(self):
        src = _text(ENGINE_PY)
        fn = None
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.FunctionDef) and node.name == "restore":
                fn = node
        self.assertIsNotNone(fn, "restore 找不到了")
        self.assertTrue(any(isinstance(n, ast.keyword) and n.arg == "read_back"
                            for n in ast.walk(fn)), "restore 里已经没有 read_back？")
        # 反向对照：把读回摘掉的那份源码必须被同一条判据抓到
        mut = src.replace("                  read_back=lambda k=key: read_state(pid).get(k),\n", "")
        self.assertNotEqual(mut, src)
        fn2 = None
        for node in ast.walk(ast.parse(mut)):
            if isinstance(node, ast.FunctionDef) and node.name == "restore":
                fn2 = node
        self.assertFalse(any(isinstance(n, ast.keyword) and n.arg == "read_back"
                             for n in ast.walk(fn2)), "对照没生效（替换没落地）")

    def test_enforce_文件仍然可解析且函数齐全(self):
        tree = ast.parse(_text(ENFORCE_PY))
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        self.assertTrue({"rule_matches", "rule_is_too_broad", "plan"} <= names)


class TestWriteFieldClosure(unittest.TestCase):
    """钉住 `CALLER_EXEMPT['modules/sched/engine.py::_write_field']` 的**结构前提**。

    `verify_backup_before_write` 的逐个调用方裁决按**函数体**找备份证据，而
    `restore()` 的分发器是它体内的一个闭包：备份写在外面、写入调用写在里面，
    判据看不见这层嵌套，于是那条豁免是必需的。而"必需的豁免"正是本仓最容易腐坏的东西
    （ISS-095 那张表就是为它而开的），所以把豁免理由逐句变成断言：
    ① `_write_field` 必须是 `restore()` 的**嵌套**函数（提到模块级 ⇒ 任何地方都能裸调）；
    ② 它只能出现在 `Lambda` 里（被直接调用 = 绕开事务）；
    ③ `restore()` 体内必须有 `backup(target, …)`，且每个 `write(..., target=target)`
       用的是**同一个** target —— 否则"每步写前都备份过"这句话是空的。
    """

    def test_真文件满足豁免的全部结构前提(self):
        src = _text(ENGINE_PY)
        self.assertEqual(_closure_problems(src, 'engine.py'), [])

    def test_豁免条目与闭包必须成对存在(self):
        self.assertIn('modules/sched/engine.py::_write_field', G.CALLER_EXEMPT)

    def test_提到模块级必须红(self):
        """合成对照：结构前提①失效（模块级同名分发器 + restore 裸用它）。"""
        src = (
            'def _write_field(pid, key, value):\n'
            '    return _write_priority(pid, value)\n'
            '\n\n'
            'def restore(pid):\n'
            '    txn = WriteTxn("sched", "restore")\n'
            '    for key in ():\n'
            '        target = ("sched", pid, "restore", key)\n'
            '        txn.backup(target, 1)\n'
            '        txn.write("x", lambda: _write_field(pid, key, 1), target=target)\n'
            '    return txn.commit()\n')
        problems = _closure_problems(src, 'synthetic')
        self.assertTrue(problems, '分发器已被提到模块级，判据却仍绿 = 没牙')
        self.assertIn('模块级', ' | '.join(problems))

    def test_不经过Lambda直接调用必须红(self):
        """合成对照：结构前提②失效（写入步不是交给事务，而是当场执行）。"""
        src = (
            'def restore(pid):\n'
            '    txn = WriteTxn("sched", "restore")\n'
            '    for key in ():\n'
            '        target = ("sched", pid, "restore", key)\n'
            '        txn.backup(target, 1)\n'
            '        txn.write("x", _write_field(pid, key, 1), target=target)\n'
            '\n'
            '    def _write_field(pid, key, value):\n'
            '        return 1\n'
            '\n\n'
            '    return txn.commit()\n')
        self.assertIn('不在 Lambda 内', ' | '.join(_closure_problems(src, 'synthetic')))

    def test_删掉backup行必须红(self):
        src = _text(ENGINE_PY)
        mut = src.replace('        txn.backup(target, current.get(key))\n', '')
        self.assertNotEqual(mut, src, '变异没落地')
        problems = _closure_problems(mut, 'engine.py')
        self.assertTrue(problems, '备份被删掉而判据仍绿 = 豁免在替裸写背书')
        self.assertIn('backup', ' | '.join(problems))


if __name__ == "__main__":
    unittest.main(verbosity=2)
