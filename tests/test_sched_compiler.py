# -*- coding: utf-8 -*-
r"""意图编译器的判据：六套合成拓扑 × 目录契约 × 语义集合 × 变异反证（S1）。

为什么这些分支必须**在合成拓扑上**量
------------------------------------
本机是 AMD Ryzen 7：16 物理核 ×2 SMT、**能效档只有一个值**、2 个 CCD、单处理器组。
也就是说编译器里 `top_efficiency_only`（Intel 混合架构）、`cross_group`（>64 线程的
双路 / Threadripper）、"没有 SMT"这几条分支在本机**永远走不到**。
`preferred_group()` 的 docstring 早就写过这条理由：逻辑要能脱离硬件被度量 ——
否则那些分支就是没人看过的死代码，而"没人看过的分支"正是 ISS-160
（legacy 拓扑回退从来没跑通过）那一族。

六套拓扑：本机同型 32 线程 / 无 SMT 8 线程 / Intel 混合双档 / 跨处理器组 /
单线程 / 空拓扑。三层判据：**目录契约**（每个开关答得出落点与读回）、
**语义**（每条规则产出的集合逐编号断言，不是"非空"）、**反证**（把实现改坏成
"看起来更宽松"的形状，必须与真实现给出**不同**的答案 —— 相同就说明断言没牙）。

所有断言只吃合成数据：本文件不调任何 Win32、不起进程、不写盘。
"""
import os
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.sched import compiler as C  # noqa: E402
from chudong_toolbox.modules.sched import intents as I  # noqa: E402


def threads(spec, cpu_set_base=256):
    """`spec = [(group, core, [(logical, efficiency), ...]), ...]` → 编译器吃的 dict 列表。

    `cpu_set_id` 一律给 `base + logical`（本机实测 ids 256-287 ↔ LP0-31）。
    """
    out = []
    for group, core, members in spec:
        for index, (logical, eff) in enumerate(members):
            out.append({'logical': logical, 'group': group, 'core': core,
                        'efficiency': eff, 'thread_index': index,
                        'cpu_set_id': cpu_set_base + logical})
    return out


# 本机同型：16 核 ×2 SMT，LP 交错（core c = LP c / LP c+16），2 个 CCD，单档能效，组 0
AMD32 = threads([(0, c, [(c, 0), (c + 16, 0)]) for c in range(16)])
AMD32_L3 = [sorted(list(range(8)) + list(range(16, 24))),
            sorted(list(range(8, 16)) + list(range(24, 32)))]
NO_SMT8 = threads([(0, c, [(c, 0)]) for c in range(8)])
# Intel 混合架构：4 个 P 核 ×2 SMT（eff=2，LP0-7）+ 8 个 E 核（eff=1，LP16-23）
HYBRID = threads([(0, c, [(c, 2), (c + 4, 2)]) for c in range(4)]
                 + [(0, 4 + c, [(16 + c, 1)]) for c in range(8)])
P_CORES = list(range(8))
CROSS = threads([(0, c, [(c, 0), (c + 4, 0)]) for c in range(4)]
                + [(1, c, [(c, 0), (c + 4, 0)]) for c in range(4)])
# 较大的那块 L3 不含 LP0 —— 用来走"首核本来就不在候选里"那一支
SPLIT_L3 = [[0, 1, 2, 3], [4, 5, 6, 7, 8, 9, 10, 11]]
SPLIT = threads([(0, c, [(c, 0), (c + 8, 0)]) for c in range(8)])

#: 原件绑定（见 `TestMutationsBite._compile_mutated` 的理由）
REAL_APPLY = C._apply_flag

TOPOS = {
    'amd32': C.make_view(AMD32, AMD32_L3, 'AMD'),
    'amd32_no_ids': C.make_view(AMD32, AMD32_L3, 'AMD', with_ids=False),
    'no_smt8': C.make_view(NO_SMT8, (), 'Intel'),
    'hybrid': C.make_view(HYBRID, (), 'Intel'),
    'cross': C.make_view(CROSS, (), 'AMD'),
    'single': C.make_view(threads([(0, 0, [(0, 0)])]), (), 'AMD'),
    'split_l3': C.make_view(SPLIT, SPLIT_L3, 'AMD'),
}
#: 分母打印用：本文件实际量到的拓扑套数
DEN_TOPOS = len(TOPOS)


def compile_on(topo_key, **kw) -> C.Compiled:
    return C.compile_intent(C.Intent(name='test', **kw), TOPOS[topo_key])


# ------------------------------------------------------------------------ 目录契约


class TestCatalog(unittest.TestCase):
    """目录里每个开关的四个问题都必须答得出，否则它不该进目录。"""

    EXPECTED = ('single_l3', 'top_efficiency_only', 'drop_smt_sibling', 'avoid_lead_core',
                'dual_anchor', 'soft_cpuset', 'pin_main_thread')

    def test_计划里的开关全部在册(self):
        missing = [k for k in self.EXPECTED if k not in I.FLAG_CATALOG]
        self.assertEqual(missing, [], f'模式目录缺开关：{missing}')
        print(f'[den] 目录开关 {len(I.FLAG_CATALOG)} 个，全部逐条核对')

    def test_每个开关都有语义落点前置与读回(self):
        for key, spec in I.FLAG_CATALOG.items():
            self.assertTrue(spec.label, key)
            self.assertTrue(spec.semantics, key)
            self.assertTrue(spec.requires, key)
            self.assertTrue(spec.read_back, f'{key} 填不出读回接口就不许有执行面')
            self.assertIsInstance(spec.lands, tuple, key)
            for api in spec.lands:
                self.assertTrue(api[:1].isupper() and ' ' not in api,
                                f'{key} 的落点应当是 API 名：{api!r}')
            if spec.pure_selection:
                self.assertIn(key, C.FLAG_ORDER, '纯选择开关也要在编译器的顺序表里')

    def test_目录与编译器的开关清单同源(self):
        """两份清单迟早会漂 —— 漂了就会出现"目录里有、编译器不认识"的开关。"""
        self.assertEqual(sorted(I.FLAG_CATALOG), sorted(C.FLAG_ORDER))
        self.assertTrue(C.MODE_FLAGS <= set(I.FLAG_CATALOG))
        self.assertTrue(C.ANCHOR_FLAGS <= set(I.FLAG_CATALOG))
        self.assertFalse(C.MODE_FLAGS & C.ANCHOR_FLAGS)

    def test_落点就绪判定与表一致(self):
        for key, spec in I.FLAG_CATALOG.items():
            self.assertEqual(I.landing_ready(key),
                             spec.pure_selection or all(
                                 api.lower() in I.EXECUTED_LANDINGS for api in spec.lands), key)

    def test_能力表与真实执行面双向对齐(self):
        """落点表既不许**落后**于执行面，也不许**超前**于执行面。

        这条取代原来的阶段锁常量 `EXECUTED_LANDINGS == {'setprocessaffinitymask'}`。
        那个常量就是 ISS-176 的成因：S3 把 `SetProcessDefaultCpuSets` 写进 engine 并配好读回之后
        没人回来改它 ⇒ `landing_ready('soft_cpuset')` 恒假 ⇒ 编译器把一个**可执行**的开关
        判成"缺执行面"而拒绝，而判据本身仍然是绿的（它只钉"表等于旧常量"）。
        现在两个方向都钉：
        ① 执行面里真调过的每个亲和性/CPU Set/理想处理器写入 API，都必须在表里
           （在 `EXECUTED_LANDINGS` 或在带理由的 `NOT_WIRED_LANDINGS`）—— 落后就红；
        ② 两张表里的每个名字都必须在执行面里真被调用 —— 超前（写了个不存在的 API 名）也红。
        未来的 API 名会自动进 ①，所以不需要维护一份手工名单。
        """
        import ast
        files = ['engine.py', 'threads.py']
        called = set()
        for name in files:
            path = os.path.join(BASE, 'chudong_toolbox', 'modules', 'sched', name)
            with open(path, encoding='utf-8') as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                attr = node.func.attr
                if attr.startswith('Set') and ('CpuSet' in attr or 'Affinity' in attr
                                               or 'IdealProcessor' in attr):
                    called.add(attr.lower())
        declared = set(I.EXECUTED_LANDINGS) | set(I.NOT_WIRED_LANDINGS)
        self.assertTrue(called, '一个写入 API 都没扫到 = 判据在空转')
        print(f'[den] 执行面扫到的落点 API {len(called)} 个：{sorted(called)}')
        self.assertEqual(called, declared,
                         f'执行面={sorted(called)} 表={sorted(declared)}：'
                         f'落后={sorted(called - declared)} 超前={sorted(declared - called)}')

    def test_未接上的落点必须带可核对的理由(self):
        """豁免表不是垃圾桶：每条都要能被人当场验证，否则它会变成"永久借口"。"""
        import inspect
        from chudong_toolbox.modules.sched import threads as T
        for api, why in I.NOT_WIRED_LANDINGS.items():
            self.assertTrue(why.strip(), f'{api} 的豁免没有理由')
            self.assertGreaterEqual(len(why), 30, f'{api} 的理由太短，核对不了')
        # 目前唯一的豁免是理想处理器，它的"可核对事实"就是那个默认值
        if 'setthreadidealprocessorex' in I.NOT_WIRED_LANDINGS:
            self.assertIs(
                inspect.signature(T.pin_main_thread).parameters['set_ideal'].default, False,
                'set_ideal 已经被打开，这条豁免就过期了 —— 要么把 API 挪进 EXECUTED_LANDINGS，'
                '要么保持默认关')


# ---------------------------------------------------------------------------- 语义


class TestSelection(unittest.TestCase):
    def test_无开关时是全集(self):
        got = compile_on('amd32')
        self.assertTrue(got.ok, got.reasons)
        # 规范顺序是 (group, core, logical)：**同一个物理核的两个线程相邻**，
        # 所以不是 0..31 的编号升序 —— 这条顺便把"顺序即语义"钉住
        self.assertEqual(got.logicals[:6], (0, 16, 1, 17, 2, 18))
        self.assertEqual(set(got.logicals), set(range(32)))
        self.assertEqual(got.mask, (1 << 32) - 1)
        self.assertEqual(got.group, 0)
        self.assertEqual(got.cpu_set_ids, tuple(range(256, 288)))

    def test_排除SMT兄弟每核留一个(self):
        got = compile_on('amd32', flags=('drop_smt_sibling',))
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.logicals, tuple(range(16)), '每个核留编号小的那个')
        self.assertEqual(got.mask, (1 << 16) - 1)

    def test_无SMT的机器上这条开关被拒而不是静默通过(self):
        got = compile_on('no_smt8', flags=('drop_smt_sibling',))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, C.CODE_FLAG_UNMET)
        self.assertIn('没有超线程', got.reasons[0])
        self.assertEqual(got.logicals, (), '拒绝时不许留下半个集合')

    def test_排除首核(self):
        got = compile_on('amd32', flags=('avoid_lead_core',))
        self.assertTrue(got.ok, got.reasons)
        self.assertNotIn(0, got.logicals)
        self.assertEqual(len(got.logicals), 31)
        self.assertIn('已排除拓扑首线程 LP0', got.reasons[0])

    def test_首核本来就不在候选里时如实说明(self):
        got = compile_on('split_l3', flags=('single_l3', 'avoid_lead_core'))
        self.assertTrue(got.ok, got.reasons)
        self.assertIn('本来就不在候选里', ' '.join(got.reasons))
        self.assertNotIn(0, got.logicals, 'LP0 早被 single_l3 排除，减法不该假装又减了一次')

    def test_单L3取线程最多那块(self):
        got = compile_on('amd32', flags=('single_l3',))
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(set(got.logicals), set(AMD32_L3[0]))

    def test_单L3在非AMD上必须拒(self):
        got = compile_on('no_smt8', flags=('single_l3',))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, C.CODE_FLAG_UNMET)
        self.assertIn('L3', got.reasons[0])

    def test_只取最高能效档在本机这种单档机器上必须拒(self):
        got = compile_on('amd32', flags=('top_efficiency_only',))
        self.assertFalse(got.ok)
        self.assertEqual(got.code, C.CODE_FLAG_UNMET)
        self.assertIn('一个能效档', got.reasons[0])

    def test_只取最高能效档在混合架构上取P核(self):
        got = compile_on('hybrid', flags=('top_efficiency_only',))
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(set(got.logicals), set(P_CORES))

    def test_开关书写顺序不影响结果(self):
        a = compile_on('amd32', flags=('avoid_lead_core', 'drop_smt_sibling'))
        b = compile_on('amd32', flags=('drop_smt_sibling', 'avoid_lead_core'))
        self.assertEqual(a.logicals, b.logicals)
        self.assertEqual(a.mask, b.mask)

    def test_上限截尾且舍掉的编号写进reasons(self):
        got = compile_on('amd32', flags=('drop_smt_sibling',), max_cores=4)
        self.assertEqual(got.logicals, (0, 1, 2, 3))
        joined = ' '.join(got.reasons)
        self.assertIn('按上限 4 截取', joined)
        self.assertIn('舍去', joined)
        self.assertIn('16', joined, '被舍掉的编号必须点名，不能只说"已截取"')

    def test_拓扑为空时明确拒绝(self):
        got = C.compile_intent(C.Intent(), C.TopologyView())
        self.assertEqual((got.ok, got.code), (False, C.CODE_NO_TOPOLOGY))

    def test_单线程机器上排除首核会空集合(self):
        got = compile_on('single', flags=('avoid_lead_core',))
        self.assertEqual((got.ok, got.code), (False, C.CODE_EMPTY_SELECTION))


class TestAnchors(unittest.TestCase):
    def test_副锚整核移出含其SMT兄弟(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(1, 5))
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(set(got.secondary), {5, 21}, '副锚所在的核要整体出去')
        self.assertNotIn(5, got.logicals)
        self.assertNotIn(21, got.logicals)
        self.assertIn(1, got.logicals)

    def test_主锚与副锚同核时拒绝(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(5, 21))
        self.assertEqual((got.ok, got.code), (False, C.CODE_SAME_CORE))

    def test_副锚不得是拓扑首核(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(5, 0))
        self.assertEqual((got.ok, got.code), (False, C.CODE_SECONDARY_IS_LEAD))

    def test_锚点编号不在拓扑里时拒绝(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(1, 99))
        self.assertEqual((got.ok, got.code), (False, C.CODE_BAD_ANCHOR))
        self.assertIn('实到', got.reasons[0])

    def test_锚点只给一个时拒绝(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(1,))
        self.assertEqual(got.code, C.CODE_BAD_ANCHOR)

    def test_主锚被SMT代表位舍掉时必须回来(self):
        got = compile_on('amd32', flags=('dual_anchor', 'drop_smt_sibling'), anchors=(17, 5))
        self.assertTrue(got.ok, got.reasons)
        self.assertIn(17, got.logicals, '用户点名的核不可协商')
        self.assertNotIn(1, got.logicals, '同核代表要让位给主锚（仍保持每核一个）')
        self.assertIn('顶掉同核代表', ' '.join(got.reasons))

    def test_主锚不被截尾吃掉(self):
        got = compile_on('amd32', flags=('dual_anchor',), anchors=(30, 5), max_cores=2)
        self.assertIn(30, got.logicals, '截尾是"取前 N 个"，不是把用户点名的锚点丢掉')
        self.assertIn('主锚 LP30 不参与截尾', ' '.join(got.reasons))


# ---------------------------------------------------------------- 拒绝路径（不许静默）


class TestRefusals(unittest.TestCase):
    def test_目录里没有的开关(self):
        got = compile_on('amd32', flags=('no_such_flag',))
        self.assertEqual((got.ok, got.code), (False, C.CODE_UNKNOWN_FLAG))
        self.assertIn('no_such_flag', got.reasons[0])

    def test_跨处理器组一律拒绝(self):
        got = compile_on('cross')
        self.assertEqual((got.ok, got.code), (False, C.CODE_CROSS_GROUP))
        self.assertEqual(got.logicals, (), '拒绝时不许产出半个答案')
        self.assertEqual(got.mask, 0)
        self.assertIn('组内编号', got.reasons[0])

    def test_编号不唯一的拓扑也算跨组(self):
        """同组内出现两个 LP3 是不可能的数据 —— 也不能"取后者"猜。"""
        view = C.make_view([{'logical': 0, 'group': 0, 'core': 0, 'cpu_set_id': 256},
                            {'logical': 0, 'group': 0, 'core': 1, 'cpu_set_id': 257}],
                          (), 'AMD')
        got = C.compile_intent(C.Intent(), view)
        self.assertEqual(got.code, C.CODE_CROSS_GROUP)

    def test_落点没有执行面的开关不产出结果(self):
        """这条现在是**行为对照**而不是常量：把某个已实现的落点从表里摘掉，编译器必须立刻拒绝。

        原写法是断言 `soft_cpuset` / `pin_main_thread` 恒被拒 —— 那是阶段锁，
        而 S3/S4 把执行面接上之后没人回来改它，于是它把"表忘了同步"这件事本身
        钉成了"应当拒绝"（ISS-176）。现在表对齐了，拒绝这一分支用"摘掉一项"来证明它有牙。
        """
        for key, api in (('soft_cpuset', 'setprocessdefaultcpusets'),
                         ('pin_main_thread', 'setthreadselectedcpusets')):
            with mock.patch.object(I, 'EXECUTED_LANDINGS',
                                   I.EXECUTED_LANDINGS - {api}):
                got = compile_on('amd32', flags=(key,))
            self.assertEqual((got.ok, got.code), (False, C.CODE_EXECUTOR_MISSING), key)
            self.assertIn(key, got.reasons[0])

    def test_表与执行面对齐后这两个开关是可编译的(self):
        """上一行的反面：不摘东西时，这两个开关必须**不再**被 executor_missing 拒绝。

        少了这一半，判据就只会在"表落后"时红，在"表超前"时绿 —— 而 ISS-176 恰恰是落后。
        """
        for key in ('soft_cpuset', 'pin_main_thread'):
            got = compile_on('amd32', flags=(key,))
            self.assertNotEqual(got.code, C.CODE_EXECUTOR_MISSING,
                                f'{key} 的执行面已经存在，不该还被判成缺执行面')
            self.assertTrue(I.landing_ready(key), key)

    def test_意图版本不符时不做猜测式兼容(self):
        for bad in (0, 2, 99):
            self.assertEqual(compile_on('amd32', version=bad).code, C.CODE_BAD_VERSION, bad)

    def test_编号超出64位掩码时报错而不是静默丢高位(self):
        view = C.make_view([{'logical': 70, 'group': 0, 'core': 0, 'cpu_set_id': 326}],
                           (), 'AMD')
        got = C.compile_intent(C.Intent(), view)
        self.assertEqual((got.ok, got.code), (False, C.CODE_OUT_OF_RANGE))
        self.assertIn('70', got.reasons[0])


class TestDeterminism(unittest.TestCase):
    def test_同一意图同一拓扑逐字段相同(self):
        a = compile_on('amd32', flags=('single_l3', 'drop_smt_sibling'), max_cores=6)
        b = compile_on('amd32', flags=('drop_smt_sibling', 'single_l3'), max_cores=6)
        self.assertEqual(a.as_dict(), b.as_dict())

    def test_同型号两台机器编译结果一致(self):
        """S2 的"意图自洽重编译"依赖这条：同型号机器必须给出逐编号相同的答案。"""
        other = C.make_view(threads([(0, c, [(c, 0), (c + 16, 0)]) for c in range(16)]),
                            AMD32_L3, 'AMD')
        a = C.compile_intent(C.Intent(flags=('drop_smt_sibling',)), TOPOS['amd32'])
        b = C.compile_intent(C.Intent(flags=('drop_smt_sibling',)), other)
        self.assertEqual(a.logicals, b.logicals)
        self.assertEqual(a.mask, b.mask)


class TestViewConstruction(unittest.TestCase):
    def test_缺编号字段必须炸而不是当成0号核(self):
        with self.assertRaises(KeyError):
            C.make_view([{'group': 0, 'core': 0, 'efficiency': 0}])

    def test_没有CPUSet标识时保留None而不是造一个0(self):
        view = C.make_view(AMD32, AMD32_L3, 'AMD', with_ids=False)
        self.assertIsNone(view.threads[0].cpu_set_id)
        got = C.compile_intent(C.Intent(), view)
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.cpu_set_ids, (), '给不出 id 就如实交空表，不拿 0 顶位')

    def test_视图按group_core_logical升序规范化(self):
        view = C.make_view([{'logical': 0, 'group': 1, 'core': 0, 'cpu_set_id': 9},
                            {'logical': 3, 'group': 0, 'core': 3, 'cpu_set_id': 8},
                            {'logical': 1, 'group': 0, 'core': 1, 'cpu_set_id': 7}])
        self.assertEqual([t.logical for t in view.threads], [1, 3, 0])
        self.assertEqual(view.groups, (0, 1))


class TestExplicit(unittest.TestCase):
    """`explicit`（钉死编号）只为无损接住 v0 预设而存在 —— 它的语义是"不做翻译"。"""

    def test_钉死编号是候选集的起点而不是全集(self):
        got = compile_on('amd32', explicit=(0, 1, 2, 3))
        self.assertTrue(got.ok, got.reasons)
        self.assertEqual(got.logicals, (0, 1, 2, 3))
        self.assertEqual(got.mask, 0b1111)
        self.assertIn('候选集来自钉死的编号', got.reasons[0])

    def test_钉死编号也按规范顺序排(self):
        """LP0 与它的 SMT 兄弟 LP16 都在集合里 ⇒ 相邻，不是编号升序。"""
        got = compile_on('amd32', explicit=(16, 0, 17))
        self.assertEqual(got.logicals, (0, 16, 17))

    def test_钉死编号之后开关仍然做减法(self):
        got = compile_on('amd32', flags=('avoid_lead_core',), explicit=(0, 1, 2, 3))
        self.assertEqual(got.logicals, (1, 2, 3))

    def test_编号不在本机拓扑里必须拒且不产出半个答案(self):
        got = compile_on('no_smt8', explicit=(0, 1, 99))
        self.assertEqual((got.ok, got.code), (False, C.CODE_EXPLICIT_ABSENT))
        self.assertEqual((got.logicals, got.mask), ((), 0))
        self.assertIn('99', got.reasons[0])
        self.assertIn('不做翻译', got.reasons[0],
                      '理由必须说清为什么不换一种解释 —— 这正是 v0 预设不可移植的原因')

    def test_越界编号先撞上不在拓扑里而不是撞上掩码上限(self):
        got = compile_on('amd32', explicit=(70,))
        self.assertEqual(got.code, C.CODE_EXPLICIT_ABSENT)


class TestIntentRoundtrip(unittest.TestCase):
    """S2 存盘要吃这两个函数，所以往返必须逐字段无损。"""

    FULL = dict(name='全套', flags=('single_l3', 'drop_smt_sibling'), max_cores=6,
                anchors=(21, 5), explicit=(0, 1), priority=128, io=2, memory=5,
                portable=False)

    def test_字典往返逐字段相同(self):
        it = C.Intent(**self.FULL)
        back = C.intent_from_dict(C.intent_to_dict(it))
        self.assertEqual(back, it)

    def test_过一遍JSON仍然相同(self):
        import json
        it = C.Intent(**self.FULL)
        text = json.dumps(C.intent_to_dict(it), ensure_ascii=False)
        self.assertEqual(C.intent_from_dict(json.loads(text)), it)

    def test_缺字段用默认值(self):
        self.assertEqual(C.intent_from_dict({}), C.Intent())

    def test_坏类型必须抛而不是退化成能用的意图(self):
        """`flags` 给成字符串会被静默拆成三个开关名 —— 那是把坏数据演成好答案。"""
        for bad in ({'flags': 'abc'}, {'anchors': '12'}, {'explicit': '1'}):
            with self.subTest(**{'字段': str(bad)}):
                with self.assertRaises(TypeError):
                    C.intent_from_dict(bad)
        with self.assertRaises(ValueError):
            C.intent_from_dict({'explicit': ['x']})

    def test_存档意图在存档拓扑上自洽(self):
        """S2「意图自洽重放」的正面：同意图同拓扑 ⇒ 编号逐等，才允许换机重编译。"""
        it = C.Intent(name='每核一个', flags=('drop_smt_sibling',))
        archived = C.compile_intent(it, TOPOS['amd32'])
        replay = C.compile_intent(it, TOPOS['amd32'])
        self.assertTrue(archived.ok and replay.ok)
        self.assertEqual(archived.logicals, replay.logicals)
        other = C.compile_intent(it, C.make_view(
            threads([(0, c, [(c, 0), (c + 8, 0)]) for c in range(8)]), (), 'AMD'))
        self.assertTrue(other.ok, other.reasons)
        self.assertEqual(other.logicals, tuple(range(8)),
                         '换一台 8 线程的机器上同一条意图应当重编译成 8 个核的representative')
        self.assertNotEqual(other.logicals, archived.logicals)


# ------------------------------------------------------------------ S3/S4 的前置约束


class TestFutureLandings(unittest.TestCase):
    """落点接上之后这些分支才会被产品代码走到 —— 现在就用合成落点表把它们量掉，
    这样 S3/S4 只做"把表补上 + 把写入接上"，不必再补一层判定。"""

    def test_软绑在缺CPUSet标识的机器上拒绝(self):
        with mock.patch.object(I, 'EXECUTED_LANDINGS',
                               I.EXECUTED_LANDINGS | {'setprocessdefaultcpusets'}):
            got = compile_on('amd32_no_ids', flags=('soft_cpuset',))
            self.assertEqual((got.ok, got.code), (False, C.CODE_NO_CPU_SET_ID))
            self.assertIn('cpu_set_id', ' '.join(got.reasons).lower())

    def test_落点接上后软绑不改变集合只改变写法(self):
        with mock.patch.object(I, 'EXECUTED_LANDINGS',
                               I.EXECUTED_LANDINGS | {'setprocessdefaultcpusets'}):
            plain = compile_on('amd32')
            soft = compile_on('amd32', flags=('soft_cpuset',))
            self.assertEqual(plain.logicals, soft.logicals)
            self.assertEqual(soft.cpu_set_ids, tuple(range(256, 288)))
            self.assertIn('不改变集合', ' '.join(soft.reasons))

    def test_主线程目标取主锚否则取集合首位(self):
        with mock.patch.object(I, 'EXECUTED_LANDINGS', I.EXECUTED_LANDINGS
                               | {'setthreadselectedcpusets', 'setthreadidealprocessorex'}):
            got = compile_on('amd32', flags=('pin_main_thread',))
            self.assertTrue(got.ok, got.reasons)
            self.assertEqual(got.main_thread, 0)
            anchored = compile_on('amd32', flags=('dual_anchor', 'pin_main_thread'),
                                  anchors=(1, 5))
            self.assertEqual(anchored.main_thread, 1)
            self.assertIsNone(compile_on('amd32').main_thread)
            self.assertIn('只改变写入方式', ' '.join(got.reasons))


# ------------------------------------------------------------------------ 变异反证


class TestMutationsBite(unittest.TestCase):
    """实现被改坏成"更宽松"的样子时，必须与真实现给出**不同**的答案。

    变异只在内存里做（`mock.patch` 掉一个函数），**不改磁盘上的产品代码** ——
    共享工作树里落盘一份坏实现，别人那一轮会替我判红（本仓纪律）。
    """

    def _compile_mutated(self, **kw):
        """把某个开关"演成做了其实没做"的形状：_apply_flag 直接放行。"""
        orig = REAL_APPLY          # 必须是导入时绑好的原件：打桩后再取 C._apply_flag 就是桩本身，
                                   # 变异函数会自递归（第一版死在这里，表现为 RecursionError 而不是判据红）

        def permissive(flag, pool, view, reasons):
            if flag in kw['no_op']:
                reasons.append(f'（变异：{flag} 被演成已处理）')
                return True, '', ''
            return orig(flag, pool, view, reasons)
        with mock.patch.object(C, '_apply_flag', permissive):
            return C.compile_intent(C.Intent(name='m', **kw['intent']), TOPOS[kw['topo']])

    def test_翻转SMT排除会被集合断言抓到(self):
        real = compile_on('amd32', flags=('drop_smt_sibling',))
        mut = self._compile_mutated(no_op=['drop_smt_sibling'],
                                    intent={'flags': ('drop_smt_sibling',)}, topo='amd32')
        self.assertEqual(len(real.logicals), 16)
        self.assertNotEqual(mut.logicals, real.logicals,
                            '变异后与"每核一个"的期望相同 = 那条断言是空的')
        self.assertEqual(len(mut.logicals), 32)

    def test_把前置校验改成静默放宽会被拒抓(self):
        real = compile_on('no_smt8', flags=('drop_smt_sibling',))
        mut = self._compile_mutated(no_op=['drop_smt_sibling'],
                                    intent={'flags': ('drop_smt_sibling',)}, topo='no_smt8')
        self.assertFalse(real.ok)
        self.assertTrue(mut.ok, '变异版反而成功 ⇒ 真实现那条 flag_unmet 是唯一拦路的东西')

    def test_单L3的数据自相矛盾时不许按剩下的算(self):
        """阳性对照：L3 分组里给了线程表之外的编号 ⇒ single_l3 之后集合为空 ⇒ 必须拒。"""
        view = C.make_view(AMD32, [[200, 201]], 'AMD')
        got = C.compile_intent(C.Intent(flags=('single_l3',)), view)
        self.assertEqual((got.ok, got.code), (False, C.CODE_EMPTY_SELECTION))
        self.assertIn('自相矛盾', got.reasons[0])

    def test_跨组校验是唯一的拦路者(self):
        """把"编号→组"的映射改成"全部当成组 0"（等价于摘掉跨组校验）⇒ 必须变成成功。

        这条不是在测"能不能编译成功"，而是在测**拒绝来自哪一条**：如果还有别的东西
        也在拒它，那这条判据就归功于错了。
        """
        real = compile_on('cross')
        self.assertEqual(real.code, C.CODE_CROSS_GROUP)
        with mock.patch.object(C, '_group_ambiguity', lambda view: (False, '')):
            loose = C.compile_intent(C.Intent(name='m'), TOPOS['cross'])
        self.assertTrue(loose.ok, loose.reasons)
        self.assertEqual(len(loose.logicals), 8,
                         '摘掉校验后它把两个组的 8 个编号混成一集合还报 ok —— '
                         '这正是那条校验存在的理由')

    def test_落点表清空时任何有落点的开关都必须拒(self):
        with mock.patch.object(I, 'EXECUTED_LANDINGS', frozenset()):
            hit = 0
            for key, spec in I.FLAG_CATALOG.items():
                if spec.pure_selection:
                    continue
                hit += 1
                got = compile_on('amd32', flags=(key,))
                self.assertEqual(got.code, C.CODE_EXECUTOR_MISSING, key)
            self.assertEqual(hit, 2, f'目录里有落点的开关数变了（{hit}），反证覆盖面要重读'
                               '（S3 接上 CPU Sets、S4 接上线程级之后应当各加一条）')

    def test_拒绝一律不产出半个答案(self):
        cases = [
            compile_on('cross'),
            compile_on('amd32', flags=('no_such',)),
            # 原来这里是 `amd32 + soft_cpuset`（当时表里还没接 CPU Sets，所以它必然被拒）。
            # 表对齐之后它已经能编译成功，留在"拒绝形状"里就成了一条恒真的假样本
            # —— 换成"这台拓扑没有 cpu_set_id"这个**真**的拒绝形状。
            compile_on('amd32_no_ids', flags=('soft_cpuset',)),
            compile_on('no_smt8', flags=('single_l3',)),
            compile_on('single', flags=('avoid_lead_core',)),
            compile_on('amd32', flags=('dual_anchor',), anchors=(5, 21)),
            compile_on('amd32', version=7),
        ]
        print(f'[den] 拒绝形状 {len(cases)} 条逐个核对')
        for got in cases:
            self.assertFalse(got.ok)
            self.assertEqual((got.logicals, got.mask, got.cpu_set_ids), ((), 0, ()),
                             f'拒绝时却带着集合：{got.code}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
