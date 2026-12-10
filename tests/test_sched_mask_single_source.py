# -*- coding: utf-8 -*-
r"""「掩码 ↔ 逻辑处理器编号」全仓只许有一份实现（ISS-166 的扩面，S1 的地基）。

ISS-166 那一批把 `modules/sched/engine.py` 里手写的四份收成一份，并在"已知边界"里
明写：*判据只扫 engine.py，别处若长出新的掩码手写，要靠 review 或将来把 helper
提到 `core/` 后再扩面*。本文件就是那次"将来"。

**扩面当天就量到第五份**：`core/cpu_topology.py` 里
`_bit_indices()` = `[i for i in range(64) if (mask >> i) & 1]`
—— 同一件事、另一种写法、另一份实现，而且它和 engine 那份的差别正是
ISS-059 那一族最要的：`None` 与 `0` 在它手里都成空表，调用方分不出"没读到"。
它已改成调用 `core/cpu_mask.py` 的唯一实现。

三条形状（都只认"从编号构造掩码 / 从掩码还原编号"，不碰一般位移）
------------------------------------------------------------------
1. `1 << 非常量` —— 按编号置位。`1 << 16`、`1 << 30` 这类**常量**右操作数是标志位
   或字节单位（`nvdrs/_bindings.py`、`tweaks/cleanup.py` 都有），不是掩码，放过。
2. `range(64)` —— 逐位扫描。共享实现写的是 `range(MASK_BITS)`，不吃字面量。
3. 在**管掩码的文件**（正文出现 affinity / cpu_set / GroupMask 字样）里的
   `(x >> y) & 1` —— 这是把掩码拆开的另一种写法，放过去就等于给判据留了一条绕行道。

判据必须自带分母与反证：`TestCriteriaBite` 用合成源码把三种形状各喂一遍，
另外把**已经删掉的那两份真副本**（engine 的手写四份之一、cpu_topology 的
`_bit_indices`）作为反向对照喂进去 —— 它们必须红，否则说明扫描面是空的。
"""
import ast
import os
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

#: 唯一实现的所在地（它自己当然允许写位运算）
HOME = 'core/cpu_mask.py'
HELPERS = ('logicals_to_mask', 'mask_to_logicals')
#: 扫描范围与 `verify_layering` / `verify_result_contract` 同口径
SCAN_DIRS = ('core', 'modules', 'tray')
#: 出现这些字样就算"管掩码的文件"（形状③的前提）
MASK_TOKENS = ('affinity', 'cpu_set', 'cpuset', 'groupmask', 'mask')


def _rel(path: str) -> str:
    return os.path.relpath(path, REPO).replace('\\', '/')


def product_files() -> list[str]:
    out = []
    for sub in SCAN_DIRS:
        for root, dirs, files in os.walk(os.path.join(REPO, sub)):
            if '__pycache__' in root:
                dirs[:] = []
                continue
            for name in sorted(files):
                if name.endswith('.py'):
                    out.append(os.path.join(root, name))
    return sorted(out)


def _mask_ops(tree: ast.AST, rel: str) -> list[str]:
    """一份 AST、三条形状，返回违规位置列表。真扫描与合成对照共用。"""
    text = ast.unparse(tree)
    low = text.lower()
    handles_mask = any(tok in low for tok in MASK_TOKENS)
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.LShift) \
                and isinstance(node.left, ast.Constant) and node.left.value == 1:
            if not isinstance(node.right, ast.Constant):
                hits.append(f'{rel}:{node.lineno} 手写 `1 << 编号` 构造掩码')
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == 'range' \
                and len(node.args) == 1 and isinstance(node.args[0], ast.Constant) \
                and node.args[0].value == 64:
            hits.append(f'{rel}:{node.lineno} 手写 range(64) 位扫描')
        elif handles_mask and isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
            side = node.left if isinstance(node.right, ast.Constant) else node.right
            if isinstance(side, ast.BinOp) and isinstance(side.op, ast.RShift) \
                    and not isinstance(side.right, ast.Constant):
                hits.append(f'{rel}:{node.lineno} 在掩码文件里手写 `(x >> 编号) & 1`')
    return hits


def violations(src: str, rel: str = 'synthetic.py') -> list[str]:
    """扫描一段源码；`HOME`（唯一实现本体）不计违规。"""
    if rel == HOME:
        return []
    return _mask_ops(ast.parse(src), rel)


def _text(path: str) -> str:
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def defs_of(name: str) -> list[str]:
    """全产品代码里（**含嵌套与方法级**）定义了这个函数名的文件。

    不只扫模块级：把 helper 藏进一个类的方法里同样是第二份实现。
    """
    out = []
    for path in product_files():
        tree = ast.parse(_text(path))
        if any(isinstance(n, ast.FunctionDef) and n.name == name for n in ast.walk(tree)):
            out.append(_rel(path))
    return out


def local_defs_of(used: set, rel: str) -> list[str]:
    """某个文件里是否**自己定义**了这些 helper（那就是第二份实现）。"""
    tree = ast.parse(_text(os.path.join(REPO, *rel.split('/'))))
    return [n.name for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name in used]


class TestSingleSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = product_files()

    def test_全产品代码没有第二份掩码实现(self):
        problems = []
        for path in self.files:
            rel = _rel(path)
            problems += violations(_text(path), rel)
        print(f'[den] 扫 {len(self.files)} 个产品文件（{"/".join(SCAN_DIRS)}），'
              f'掩码手写 {len(problems)} 处')
        self.assertGreater(len(self.files), 200, '扫描面塌了，这个绿没有意义')
        self.assertEqual(problems, [], '掩码口径又长出新的手写副本：\n' + '\n'.join(problems))

    def test_两个helper全仓只定义一次(self):
        for name in HELPERS:
            got = defs_of(name)
            self.assertEqual(got, [HOME], f'{name} 的定义点应当只有 {HOME}，实际 {got}')

    def test_用helper的文件必须从共享模块导入(self):
        """谁用谁导入 —— 而不是"两个都得导入"（cpu_topology 只用拆位那一份）。

        先断言 `used` 非空：这条判据如果对某个文件一项都没用到也照样绿，
        它就是一张空转的清单（本仓门禁反复登记过的"注册表指向未入库文件"同族）。
        """
        for rel in ('modules/sched/engine.py', 'core/cpu_topology.py'):
            tree = ast.parse(_text(os.path.join(REPO, *rel.split('/'))))
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} & set(HELPERS)
            self.assertTrue(used, f'{rel} 一个 helper 都没用，这条断言对它没有意义')
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and 'cpu_mask' in node.module:
                    imported |= {a.name for a in node.names}
            self.assertLessEqual(used, imported,
                                 f'{rel} 用了 {sorted(used)} 却不是从 {HOME} 导入：{sorted(imported)}')
            local = local_defs_of(used, rel)
            self.assertEqual(local, [], f'{rel} 自己又定义了一份：{local}')

    def test_旧的那份bit_indices不许回来(self):
        """第五份实现（`core/cpu_topology.py` 的 `_bit_indices`）删掉了就得一直是删掉的。"""
        self.assertNotIn('core/cpu_topology.py', defs_of('_bit_indices'))
        src = _text(os.path.join(REPO, 'core', 'cpu_topology.py'))
        self.assertEqual(violations(src, 'core/cpu_topology.py'), [])


class TestCriteriaBite(unittest.TestCase):
    """反证：三种形状都要有阳性对照，两份**真副本**要被抓到。"""

    REAL_ENGINE_COPY = ('def _restore(mask):\n'
                        '    return [bit for bit in range(64) if mask & (1 << bit)]\n')
    REAL_TOPOLOGY_COPY = ('def _bit_indices(mask: int) -> list[int]:\n'
                          '    return [i for i in range(64) if (mask >> i) & 1]\n')
    FLAG_SHAPES = ('def make(x):\n'
                   '    return ctypes.sizeof(x) | (1 << 16)\n\n\n'
                   'def human(size):\n'
                   '    return size / (1 << 30)\n')

    def test_真engine旧副本必须红(self):
        got = violations(self.REAL_ENGINE_COPY, 'modules/sched/engine.py')
        self.assertTrue(got, 'engine 那份手写副本喂进去扫不到 = 判据是空的')
        self.assertIn('range(64)', ' | '.join(got))
        self.assertIn('1 << 编号', ' | '.join(got))

    def test_真cpu_topology旧副本必须红(self):
        got = violations(self.REAL_TOPOLOGY_COPY, 'core/cpu_topology.py')
        self.assertTrue(got, 'cpu_topology 那份手写副本喂进去扫不到 = 判据是空的')
        keys = ' | '.join(got)
        self.assertIn('range(64)', keys)
        self.assertIn('(x >> 编号) & 1', keys, '形状③必须也抓到它')

    def test_常量位移不是掩码必须放过(self):
        """反向对照：nvdrs 的标志位与 cleanup 的字节单位不能被报成违规。

        第一版判据如果把这两处也报红，人就学会绕过判据而不是修代码（ISS-166 里
        FILETIME `<< 32` 那次教训的同一课）。
        """
        self.assertEqual(violations(self.FLAG_SHAPES, 'modules/gpu/nvdrs/_bindings.py'), [])

    def test_唯一实现本体不计违规(self):
        src = _text(os.path.join(REPO, *HOME.split('/')))
        self.assertIn('1 << int(n)', src, '本体形状变了，豁免口径要跟着重读')
        self.assertEqual(violations(src, HOME), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
