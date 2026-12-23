# -*- coding: utf-8 -*-
r"""产品代码里引用的 Win32 导出名必须真的存在（S3 的交付判据 #2）。

为什么这条判据值得存在
--------------------
`ctypes` 取一个不存在的导出**不会在导入时报错**，只在你调用那一行抛 `AttributeError`；
而"那一行在没人跑过的分支里"就等于"这个错从来没发生过"——ISS-160 那个
`ctypes.c_dword`（不存在的类型名）就是这么躺了 7 周。S3 新加两个 CPU Sets API，
正是同一种形状：**名字写错了、测试全绿、真跑到那条路径才炸**。

`tests/test_cpu_topology.py::TestModuleSymbolExistence` 管的是
`ctypes.X` / `wintypes.X` / `winreg.X`（标准库模块的属性）；本文件管另一族：
**从 `WinDLL` / `ctypes.windll` 句柄上取的函数名**。两种形状互不覆盖，不是重复实现。

**这条判据上线当天就抓到一个真缺陷**（台账 ISS-171）：`modules/tweaks/cleanup.py`
把 `GetProcessMemoryInfo` 的签名声明在 `_psapi` 上、却调用在 `_kernel32` 上 ——
那个导出在 kernel32 里不存在（那边叫 `K32GetProcessMemoryInfo`），于是每次取函数都是
`AttributeError`，而调用点正好落在逐进程的 `except Exception: skipped += 1` 里
⇒ 面板的"收缩工作集"、能力 `working_set`、游戏会话三个消费方**从来没有真正生效过一次**，
且每次都报告成功。这就是本文件存在的全部理由：静态一眼能看见的东西，
运行时被一句吞异常盖住了。

扫描口径（每条都是判据的一部分，不是实现细节）
--------------------------------------------
* **句柄别名 → DLL 只在本文件里解**：`x = ctypes.WinDLL("kernel32")`、
  `x = ctypes.windll.advapi32`、`x = _kernel32()`（同文件 helper 再解一层 ——
  `modules/sched/engine.py` 就是这个形状，不解就连 engine 都整个扫不到）。
* **覆盖面用"谁创建了句柄"来锁，不用"谁像在用句柄"**。
  第一版按"名字.大写属性"反查别名，报了 175 处假问题 —— `Qt.` / `winreg.HKEY_*` /
  `QHeaderView.` 全是普通模块常量，而 `modules/dlss/games.py` 里的 `dll` 其实是一个
  `Path`（`default_dir.glob("nvngx_dlss*.dll")` 的循环变量）。用名字的形状猜句柄，
  判据会一直在错的那一层上。现在的口径是：**文件里出现 `WinDLL(` / `ctypes.windll.`
  就是创建了句柄**，这种文件必须能解出至少一个别名，否则要进点名表并写明理由。
* **点名表按文件 + 理由，且过期即报**：条目消失（那个文件不再创建句柄、或已经能解出别名）
  就红，防的是"白名单只会越来越大"。
* `getattr(句柄, "字符串")` 与**探测名单**都算引用：`cpusets_supported()` 的形状是
  `[n for n in (名字…) if getattr(k32, n, None) is None]`，名字挂在 comprehension 的
  `iter` 上而不是 getattr 的参数上 —— 只扫参数会整族漏掉探测名单里的拼写错误。
  收集范围限定在"**同一个函数体内**、同一个别名的动态 getattr 所遍历的那个字面量序列"，
  不收窄就会把 `('--format=csv,noheader', …)` 这类无关元组拖进来（第一版假红一片）。
* `argtypes` / `restype` / `value` / `raw` 是 ctypes 对象自己的字段，不是导出，
  由 `NOT_EXPORTS` 点名放行，且受**过期即报**约束（`test_放行名单没有空转条目`）。
"""
import ast
import ctypes
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

import _env_guard  # noqa: E402,F401

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCAN_DIRS = ("core", "modules", "tray")

#: ctypes 对象自己的字段 —— 不是 Win32 导出（受过期即报约束）
NOT_EXPORTS = {"argtypes", "restype", "value", "raw"}
CTOR_NAMES = {"WinDLL", "WindDLL", "OleDLL", "CDLL", "PyDLL"}
#: 判定"这个文件创建 Win32 句柄"的文本特征
HANDLE_MARKERS = ("WinDLL(", "windll.")

#: 创建了句柄、**两种形状都解不出来**的文件才需要点名：``路径 -> 为什么量不到``。
#: 过期即报，且这张表**今天必须是空的**（`test_点名表当前为空且机制双向可用` 核对）——
#: 一旦有人往里加条目，同一组对照会证明"加了就真的免检"，它不会变成越来越大的白名单。
UNRESOLVED_HANDLES: dict[str, str] = {}

_DLL_CACHE: dict[str, object | None] = {}
_OPTIONAL_VENDOR_DLLS = {"nvml", "nvapi64", "nvapi"}


def _dll(name: str):
    if name in _DLL_CACHE:
        return _DLL_CACHE[name]
    try:
        handle = ctypes.WinDLL(name)
    except OSError as exc:
        if name.lower() in _OPTIONAL_VENDOR_DLLS:
            _DLL_CACHE[name] = None
            return None
        raise SystemExit(f"[FAIL] 本机打不开 {name}.dll：{exc}")
    _DLL_CACHE[name] = handle
    return handle


def _product_files():
    out = []
    for sub in SCAN_DIRS:
        for root, dirs, files in os.walk(os.path.join(REPO, sub)):
            if "__pycache__" in root:
                dirs[:] = []
                continue
            for name in sorted(files):
                if name.endswith(".py"):
                    out.append(os.path.join(root, name))
    return sorted(out)


def _rel(path: str) -> str:
    return os.path.relpath(path, REPO).replace("\\", "/")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _tree(src: str, name: str = "synthetic.py") -> ast.AST:
    return ast.parse(src, filename=name)


def _windll_chain(node):
    """两种深度都要认：

    * `ctypes.windll.kernel32` → ("kernel32", None)（`_kernel32 = …` 这种模块级绑定）
    * `ctypes.windll.shell32.IsUserAnAdmin` → ("shell32", "IsUserAnAdmin")（内联调用）

    这条必须单独处理：本仓大量句柄是 `_kernel32 = ctypes.windll.kernel32` 这种
    **属性链而不是 Call**。第一版只认 `WinDLL(...)` 调用形式，12 个文件被误报成
    "创建了句柄却解不出别名"；第二版只认三层链，`core/registry.py` 那批两层的又漏掉 ——
    判据站在错的那一层上时，红的全是无辜的文件，而漏掉的那一半根本没人发现。
    """
    if not isinstance(node, ast.Attribute):
        return None
    inner = node.value
    if not isinstance(inner, ast.Attribute):
        return None
    if isinstance(inner.value, ast.Attribute) \
            and isinstance(inner.value.value, ast.Name) \
            and inner.value.value.id == "ctypes" and inner.value.attr in ("windll", "oledll"):
        return inner.attr, node.attr          # ctypes.windll.<dll>.<Func>
    if isinstance(inner.value, ast.Name) and inner.value.id == "ctypes" \
            and inner.attr in ("windll", "oledll"):
        return node.attr, None                # ctypes.windll.<dll>
    return None


def _dll_of_value(expr, funcs: dict, depth: int = 0):
    """`ctypes.WinDLL("kernel32")` / `ctypes.windll.advapi32` / 同文件 helper → DLL 名。"""
    chain = _windll_chain(expr)
    if chain:
        return chain[0]
    if not isinstance(expr, ast.Call) or depth > 2:
        return None
    func = expr.func
    first = expr.args[0] if expr.args else None
    if isinstance(func, ast.Attribute) and func.attr in CTOR_NAMES \
            and isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value.split(".")[0]
    chain = _windll_chain(func)
    if chain:
        return chain[0]
    if isinstance(func, ast.Name) and func.id in funcs:
        for sub in ast.walk(funcs[func.id]):
            if isinstance(sub, ast.Return) and sub.value is not None:
                got = _dll_of_value(sub.value, funcs, depth + 1)
                if got:
                    return got
    return None


def local_bindings(tree: ast.AST) -> dict[str, str]:
    """本文件里 `名字 = <WinDLL 表达式>` 的绑定（含函数内局部赋值与同文件 helper）。"""
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        dll = _dll_of_value(node.value, funcs)
        if not dll:
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                out[target.id] = dll
    return out


def inline_chains(tree: ast.AST) -> list[tuple[int, str, str]]:
    """`ctypes.windll.<dll>.<Func>` 的直接引用（含 `_SPI = ctypes.windll.user32.…` 那种）。

    没有这一族就漏掉本仓一半的 Win32 调用（`core/admin.py`、`modules/dashboard/system.py`、
    `modules/tweaks/cleanup.py` 等 12 个文件全是这个形状）。
    """
    out: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        chain = _windll_chain(node)
        if chain and chain[1] and chain[1] not in NOT_EXPORTS:
            out.append((node.lineno, chain[0], chain[1]))
    return out


def exported_names(tree: ast.AST, aliases: dict[str, str]) -> list[tuple[int, str, str]]:
    """[(行号, 别名, 引用名)]：属性形式与 `getattr(句柄, "字面量")` 形式。"""
    out: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id in aliases and node.attr not in NOT_EXPORTS:
            out.append((node.lineno, node.value.id, node.attr))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("getattr", "hasattr") and len(node.args) >= 2:
            recv, name = node.args[0], node.args[1]
            if isinstance(recv, ast.Name) and recv.id in aliases \
                    and isinstance(name, ast.Constant) and isinstance(name.value, str) \
                    and name.value not in NOT_EXPORTS:
                out.append((node.lineno, recv.id, name.value))
    return out


def probe_lists(tree: ast.AST, aliases: dict[str, str]) -> list[tuple[int, str, str]]:
    """把 `[n for n in (名字…) if getattr(k32, n, None) is None]` 这类探测名单收进射程。

    **配对范围限定在同一个函数体**：动态 getattr 的别名 ↔ 它遍历的那个字面量序列。
    跨函数收集（第一版）会把 `nvidia-smi` 的参数元组、缓存结构体字段名全当成导出名。
    """
    out: list[tuple[int, str, str]] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        aliases_here = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id in ("getattr", "hasattr") and len(node.args) >= 2 \
                    and isinstance(node.args[0], ast.Name) \
                    and node.args[0].id in aliases \
                    and not isinstance(node.args[1], ast.Constant):
                aliases_here.add(node.args[0].id)
        if not aliases_here:
            continue
        for comp in ast.walk(fn):
            if not isinstance(comp, ast.comprehension) or not isinstance(comp.target, ast.Name):
                continue
            seq = comp.iter
            if not isinstance(seq, (ast.Tuple, ast.List, ast.Set)):
                continue
            for item in seq.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str) \
                        and item.value not in NOT_EXPORTS:
                    for alias in sorted(aliases_here):
                        out.append((seq.lineno, alias, item.value))
    return out


def creates_handle(src: str) -> bool:
    return any(marker in src for marker in HANDLE_MARKERS)


def all_problems(trees: dict[str, ast.AST], sources: dict[str, str]) -> tuple[list[str], int]:
    """真代码核对：导出名存在性 + "创建句柄的文件必须能解出别名（或进点名表）"。"""
    problems: list[str] = []
    refs = 0
    for rel, tree in sorted(trees.items()):
        aliases = local_bindings(tree)
        inline = inline_chains(tree)
        if creates_handle(sources[rel]) and not aliases and not inline \
                and rel not in UNRESOLVED_HANDLES:
            problems.append(f"{rel} 创建了 Win32 句柄却两种形状都解不出别名"
                            f"（要么教判据，要么进点名表）")
        rows = exported_names(tree, aliases) + probe_lists(tree, aliases)
        for line, alias, api in rows:
            refs += 1
            dll = aliases.get(alias)
            if dll is None:
                problems.append(f"{rel}:{line} 别名 {alias} 突然解不出了")
                continue
            mod = _dll(dll)
            if mod is not None and not hasattr(mod, api):
                problems.append(f"{rel}:{line} {dll}.{api} 不存在")
        for line, dll, api in inline_chains(tree):
            refs += 1
            mod = _dll(dll)
            if mod is not None and not hasattr(mod, api):
                problems.append(f"{rel}:{line} {dll}.{api} 不存在")
    return problems, refs


class TestWin32SymbolsExist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = _product_files()
        cls.sources = {}
        cls.trees = {}
        for path in cls.paths:
            rel = _rel(path)
            cls.sources[rel] = _read(path)
            cls.trees[rel] = _tree(cls.sources[rel], rel)

    def test_真代码里每个Win32导出名都存在(self):
        problems, refs = all_problems(self.trees, self.sources)
        bound = sorted(rel for rel, t in self.trees.items() if local_bindings(t))
        print(f"[den] 扫 {len(self.trees)} 个产品文件；解出绑定的文件 {len(bound)} 个 {bound}；"
              f"受检引用 {refs} 处，问题 {len(problems)} 处")
        self.assertGreaterEqual(len(bound), 5,
                                "解出句柄绑定的文件少到这个量 = 扫描面塌了，绿没有意义")
        self.assertGreater(refs, 40, "受检引用少到这个量 = 覆盖面塌了")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_阳性对照_编出来的导出名必须被点到(self):
        tree = _tree("import ctypes\n"
                     "k32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
                     "def use_it(handle):\n"
                     "    return k32.Kernel32NoSuchFunctionAtAll(handle)\n")
        aliases = local_bindings(tree)
        self.assertEqual(aliases, {"k32": "kernel32"}, "绑定解析本身失效了")
        self.assertEqual([r[2] for r in exported_names(tree, aliases)],
                         ["Kernel32NoSuchFunctionAtAll"])
        self.assertFalse(hasattr(_dll("kernel32"), "Kernel32NoSuchFunctionAtAll"))

    def test_阳性对照_探测名单里的拼写错误必须被点到(self):
        """`cpusets_supported()` 的形状：名字挂在 comprehension 的 iter 上。"""
        tree = _tree("import ctypes\n"
                     "k32 = ctypes.WinDLL('kernel32')\n"
                     "def probe():\n"
                     "    missing = [n for n in ('GetProcessDefaultCpuSets', 'NoSuchExportXyz')\n"
                     "                 if getattr(k32, n, None) is None]\n"
                     "    return missing\n")
        aliases = local_bindings(tree)
        names = {r[2] for r in exported_names(tree, aliases) + probe_lists(tree, aliases)}
        self.assertIn("NoSuchExportXyz", names,
                      f"探测名单没进射程 ⇒ 名单里的拼写错误查不出来：{sorted(names)}")
        self.assertFalse(hasattr(_dll("kernel32"), "NoSuchExportXyz"))

    def test_对照_无关字面量与无关变量不许被当成导出名(self):
        """收窄的代价必须被看见：别的字符串元组、别的变量的属性访问都不许进射程。"""
        src = ("import ctypes\n"
               "k32 = ctypes.WinDLL('kernel32')\n"
               "ARGS = ('--format=csv,noheader', '-x')\n"
               "def probe():\n"
               "    names = ('SetProcessAffinityMask',)\n"
               "    return [n for n in names if getattr(k32, n, None) is None]\n"
               "\n\n"
               "def build_menu():\n"
               "    menu = QMenu()\n"
               "    menu.addAction('打开')\n"
               "    txn = WriteTxn('sched', 'x')\n"
               "    txn.backup(('k',), 1)\n"
               "    return menu\n")
        tree = _tree(src)
        aliases = local_bindings(tree)
        got = {r[2] for r in exported_names(tree, aliases) + probe_lists(tree, aliases)}
        self.assertNotIn("--format=csv,noheader", got)
        self.assertNotIn("SetProcessAffinityMask", got,
                         "iter 是变量名而不是字面量序列 ⇒ 不该硬凑成名单（那会假装覆盖）")
        self.assertNotIn("addAction", got)
        self.assertNotIn("backup", got)

    def test_反向对照_创建句柄却解不出别名必须报(self):
        src = ("import ctypes\n"
               "def handle():\n"
               "    return ctypes.WinDLL(name_from_config())\n"
               "def use(h):\n"
               "    return handle().SetWhatever(h)\n")
        tree = _tree(src, "synthetic.py")
        self.assertEqual(local_bindings(tree), {})
        problems, _ = all_problems({"synthetic.py": tree}, {"synthetic.py": src})
        self.assertTrue(problems, "静默跳过了：判据在覆盖面撒了谎")
        self.assertIn("synthetic.py", problems[0])

    def test_helper解一层(self):
        """本仓的真实形状：`k32 = _kernel32()`，而 `_kernel32()` 里才是 WinDLL。"""
        tree = _tree("import ctypes\n"
                     "def _kernel32():\n"
                     "    return ctypes.WinDLL('kernel32', use_last_error=True)\n"
                     "def use(h):\n"
                     "    k32 = _kernel32()\n"
                     "    return k32.GetProcessAffinityMask(h, 1, 2)\n")
        self.assertEqual(local_bindings(tree).get("k32"), "kernel32")


class TestWhitelistDoesNotRot(unittest.TestCase):
    """两张表都会烂：放行名单空转 = 白名单越来越大；点名表过期 = 假承认量不到。"""

    @classmethod
    def setUpClass(cls):
        cls.sources = {}
        cls.trees = {}
        for path in _product_files():
            rel = _rel(path)
            cls.sources[rel] = _read(path)
            cls.trees[rel] = _tree(cls.sources[rel], rel)

    def test_放行名单没有空转条目(self):
        seen = set()
        for tree in self.trees.values():
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    seen.add(node.attr)
        idle = sorted(n for n in NOT_EXPORTS if n not in seen)
        self.assertEqual(idle, [], f"NOT_EXPORTS 里有真代码从不出现的条目（删掉或说明）：{idle}")

    def test_点名表没有过期条目(self):
        stale = []
        for rel, why in UNRESOLVED_HANDLES.items():
            self.assertTrue(why, f"{rel} 的点名条目必须带理由")
            src = self.sources.get(rel)
            if src is None:
                stale.append(f"{rel} 已经不在这个仓里")
            elif not creates_handle(src):
                stale.append(f"{rel} 已经不创建句柄，该从点名表删掉")
            elif local_bindings(self.trees[rel]):
                stale.append(f"{rel} 现在解得出别名了，该从点名表删掉")
        self.assertEqual(stale, [], "\n".join(stale))


class TestCpuSetsDeclarationCentralized(unittest.TestCase):
    """CPU Sets 这对 API 的签名只许在集中声明处出现（本任务两次崩溃都来自猜签名）。"""

    NAMES = ("GetProcessDefaultCpuSets", "SetProcessDefaultCpuSets")
    ENGINE = os.path.join(REPO, "modules", "sched", "engine.py")

    def _engine(self):
        return _tree(_read(self.ENGINE), "engine.py")

    def test_签名声明只在_declare_cpusets里(self):
        hits: dict[str, int] = {}
        for fn in ast.walk(self._engine()):
            if not isinstance(fn, ast.FunctionDef):
                continue
            count = 0
            for node in ast.walk(fn):
                if isinstance(node, ast.Assign) and node.targets \
                        and isinstance(node.targets[0], ast.Attribute):
                    tgt = node.targets[0]
                    if isinstance(tgt.value, ast.Attribute) and tgt.value.attr in self.NAMES \
                            and tgt.attr in ("argtypes", "restype"):
                        count += 1
            if count:
                hits[fn.name] = count
        self.assertEqual(list(hits), ["_declare_cpusets"],
                         f"签名声明散到了别处：{hits}")
        self.assertEqual(sum(hits.values()), 4, "两个 API 各 argtypes + restype，共 4 行")

    def test_调用这对API的函数一定先探测再声明(self):
        checked = 0
        for fn in ast.walk(self._engine()):
            if not isinstance(fn, ast.FunctionDef):
                continue
            called = {n.func.attr for n in ast.walk(fn)
                      if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            used = called & set(self.NAMES)
            if not used:
                continue
            checked += 1
            names = {n.func.id for n in ast.walk(fn)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertIn("cpusets_supported", names,
                          f"{fn.name} 调了 {sorted(used)} 却没走探测闸")
            if fn.name != "cpusets_supported":
                self.assertIn("_declare_cpusets", names,
                              f"{fn.name} 调了 {sorted(used)} 却没先声明签名")
        self.assertEqual(checked, 2,
                         f"应当恰好两个函数调用这对 API（读 + 写），实际 {checked} —— "
                         f"覆盖面要重读")


if __name__ == "__main__":
    unittest.main(verbosity=2)
