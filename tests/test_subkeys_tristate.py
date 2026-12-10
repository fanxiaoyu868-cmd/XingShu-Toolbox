# -*- coding: utf-8 -*-
r"""子键枚举必须能分清「没这个键 / 不让看 / 真的没有子键」（底层审计第 3 批，ISS-153）。

`core/registry.list_subkeys()` 把三种事实折成同一个 `[]`。本机实测（2026-10-12，全程只读）：

    SYSTEM\\...\\Tcpip\\Parameters\\Interfaces  -> 87 条
    SYSTEM\\...\\JinToolboxNoSuchKey2026        -> []，winerror=2（文件未找到）
    SECURITY                                    -> []，winerror=5（拒绝访问）

危害不在"难看"，而在这个形状：

    ok = True
    for guid in list_subkeys(HKLM, _TCPIP_IFACES):   # 读不到 ⇒ 循环体一次都不执行
        ok &= write_value(...)
    return ok                                        # ⇒ 返回 True

`modules/network/optimizer.py::tcp_tweak` 正是这么写的，而它的返回值同时喂三张脸：
网络面板的「TCP 低延迟优化」按钮、`gamesession` 进游戏自动应用、以及
`tweaks/restore_all.py:132` 的**一键恢复**。读不到接口列表时这三处都会报
「已应用 / 已恢复」，而系统一个字节都没被碰 —— 与 ISS-026/058/059/069 同一族，
只是这次洞开在"枚举"这一半（ISS-059 当年只补了"值"那一半，即 `probe_value`）。

判据三层 + 一把棘轮：

① **原语三态**（真机，只读）：`enumerate_subkeys` 必须把三种事实分开；
   `list_subkeys` 的旧宽松语义同时被钉住（它有历史调用方，不许悄悄改形状）。
② **落点**：枚举不 ok 时 `tcp_tweak(True/False)` 必须返回 False 且
   **一个 write/restore 调用都不发**（"拒报成功"要看见它拒 —— 拒绝型判据必须被看见在拒绝）。
   全程打桩，绝不真写注册表：本机 UAC 是关的（EnableLUA=0），造不出标准用户上下文，
   真机的 winerror=5 分支只能靠 ① 的 SECURITY 实测 + 这里的打桩证明。
③ **唯一性**：枚举实现只许在 `core/registry.py` 里有一份（`list_subkeys` 必须是
   `enumerate_subkeys(...)[1]` 的薄壳，不得自己再写 while/EnumKey 循环）。
④ **棘轮**：产品代码里"直接 for 遍历 `list_subkeys`"的站点数基线 2、只许减不许增，
   点名 `optimizer.tcp_tweak` / `tcp_tweak_status` 两处必须已经改用三态原语。
"""
import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"

_IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
_NO_SUCH = r"SYSTEM\CurrentControlSet\Services\JinToolboxNoSuchKey2026"
_DENIED = r"SECURITY"

#: ④ 的基线：截至本笔仍直接遍历 list_subkeys 的站点（只许减）。
LEGACY_LOOP_BASELINE = {
    "modules/gpu/gpu_registry.py",
    "modules/services/panel.py",
}
#: 必须已经改用三态原语的站点（防回退）。
MUST_USE_TRISTATE = {
    "modules/network/optimizer.py",
}


def _product_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO).as_posix()
        if "__pycache__" in p.parts or rel.split("/")[0] in {"tests", "tools"}:
            continue
        yield rel, p


def _loops_over_list_subkeys(tree):
    """返回所有「以 list_subkeys(...) 为可迭代对象的 for 语句」的行号。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.For):
            for call in ast.walk(node.iter):
                if isinstance(call, ast.Call) and (
                        getattr(call.func, "id", "") == "list_subkeys"
                        or getattr(call.func, "attr", "") == "list_subkeys"):
                    out.append(node.lineno)
                    break
    return out


class TriStatePrimitiveCase(unittest.TestCase):
    """① 原语：三种事实必须给出三个不同答案（全程只读）。"""

    def test_真机三态可区分(self) -> None:
        from chudong_toolbox.core.registry import enumerate_subkeys, HKEY_LOCAL_MACHINE

        st_missing, names_missing = enumerate_subkeys(HKEY_LOCAL_MACHINE, _NO_SUCH)
        st_denied, names_denied = enumerate_subkeys(HKEY_LOCAL_MACHINE, _DENIED)
        print(f"[den] missing=({_missing_desc(st_missing)},{len(names_missing)}) "
              f"denied=({_missing_desc(st_denied)},{len(names_denied)})")
        self.assertEqual(st_missing, "missing", "键不存在必须判 missing")
        self.assertEqual(st_denied, "error",
                         "拒绝访问必须判 error —— 把它当成『没有子键』就是本条的起点")
        self.assertEqual(names_denied, [], "失败时不得交出半截清单")

    def test_真的空目录必须与失败区分(self) -> None:
        """正向对照：能打开、但一个子键都没有 ⇒ `("ok", [])`，不是 error/missing。

        不在真注册表上找一个"恰好空"的键（那种键换台机器就不空了，判据会随机器漂），
        而是打桩 winreg 直接构造这个形状 —— 这一条也是"区分"的另一半：
        少了它，`_patched` 那几条拒报成功的断言可以由"永远返回 error"来满足。
        """
        import winreg as _wr

        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        boom = OSError()
        boom.winerror = 259            # ERROR_NO_MORE_ITEMS
        with mock.patch.object(_wr, "OpenKey", return_value=_FakeKey()), \
             mock.patch.object(_wr, "EnumKey", side_effect=boom):
            from chudong_toolbox.core.registry import HKEY_LOCAL_MACHINE, enumerate_subkeys
            st, names = enumerate_subkeys(HKEY_LOCAL_MACHINE, "任意键")
        self.assertEqual((st, names), ("ok", []),
                         "能打开但无子键必须判 ok —— 全判 error 会让上面所有拒报成功的断言变成空转")

    def test_枚举中途失败不得交出半截清单(self) -> None:
        """`EnumKey` 走到一半报错时，半截清单比没有清单更危险：调用方会把它当全体。

        真机上这个分支很难稳定复现（要靠键在枚举过程中被人删），所以用打桩构造：
        前两项成功、第三项抛 winerror=5。
        """
        import winreg as _wr

        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        mid = OSError()
        mid.winerror = 5                      # 拒绝访问，不是"没有更多"
        with mock.patch.object(_wr, "OpenKey", return_value=_FakeKey()), \
             mock.patch.object(_wr, "EnumKey",
                               side_effect=["A", "B", mid]):
            from chudong_toolbox.core.registry import HKEY_LOCAL_MACHINE, enumerate_subkeys
            st, names = enumerate_subkeys(HKEY_LOCAL_MACHINE, "任意键")
        self.assertEqual(st, "error", f"中途失败必须判 error，实得 {st}")
        self.assertEqual(names, [], f"不得交出半截清单：{names}")

    def test_真能读的键必须给出ok与非空清单(self) -> None:
        from chudong_toolbox.core.registry import HKEY_LOCAL_MACHINE, enumerate_subkeys

        st, names = enumerate_subkeys(HKEY_LOCAL_MACHINE, _IFACES)
        if st != "ok":
            self.skipTest(f"本机读不到接口列表（{st}），这条正向对照依赖权限")
        print(f"[den] Interfaces 枚举 ok，子键 {len(names)} 个")
        self.assertGreater(len(names), 0, "有网卡的机器上不该是空")

    def test_旧宽松语义未被悄悄改变(self) -> None:
        """`list_subkeys` 的历史调用方依赖"失败也给列表"，这里钉住它仍是薄壳。"""
        from chudong_toolbox.core.registry import HKEY_LOCAL_MACHINE, list_subkeys

        self.assertEqual(list_subkeys(HKEY_LOCAL_MACHINE, _NO_SUCH), [])
        self.assertEqual(list_subkeys(HKEY_LOCAL_MACHINE, _DENIED), [])


def _missing_desc(st):
    return st


class FalseSuccessSiteCase(unittest.TestCase):
    """② 落点：读不到时 tcp_tweak 必须拒报成功，且一个写入都不发。"""

    def _patched(self, status, guids=(), *, enable=True):
        from chudong_toolbox.modules.network import optimizer as opt

        writes, restores, backups = [], [], []

        def fake_write(key, sub, name, value, vtype=1):
            writes.append((sub, name, value))
            return True

        def fake_restore(key, sub, name):
            restores.append(name)
            return True

        def fake_backup(key, sub, name):
            backups.append(name)

        with mock.patch.object(opt, "enumerate_subkeys",
                               return_value=(status, list(guids))), \
             mock.patch.object(opt, "write_value", side_effect=fake_write), \
             mock.patch.object(opt, "_restore_net_value", side_effect=fake_restore), \
             mock.patch.object(opt, "_backup_registry_value", side_effect=fake_backup):
            return opt.tcp_tweak(enable), writes, restores, backups

    def test_应用时读不到必须返回False且零写入(self) -> None:
        for status in ("error", "missing"):
            with self.subTest(status=status):
                ok, writes, restores, backups = self._patched(status, (), enable=True)
                self.assertFalse(ok, f"{status} 时 tcp_tweak(True) 仍报成功 = 本条起点")
                self.assertEqual(writes, [], "读不到却还在写")
                self.assertEqual(backups, [], "读不到却还在建备份（会留下无主快照）")

    def test_回切时读不到必须返回False且零还原(self) -> None:
        """restore_all 走的就是 enable=False 这一支 —— 假成功的第三张脸。"""
        for status in ("error", "missing"):
            with self.subTest(status=status):
                ok, writes, restores, backups = self._patched(status, (), enable=False)
                self.assertFalse(ok)
                self.assertEqual(restores, [])

    def test_正向对照_读到接口列表时确实逐项写(self) -> None:
        guids = ["{AAAA}", "{BBBB}"]
        ok, writes, restores, backups = self._patched("ok", guids, enable=True)
        self.assertTrue(ok, "正常路径必须还是成功 —— 否则上面两条断言是空心的")
        self.assertEqual(len(writes), 6, f"两块网卡应各写 3 个值，实得 {len(writes)}")
        self.assertEqual(len(backups), 6, "写前必须逐项备份")

    def test_正向对照_空目录但枚举成功时仍算成功(self) -> None:
        """区分点就在这：ok + [] 是"这台机器真没有接口键值可写"，不该被拒。"""
        ok, writes, restores, backups = self._patched("ok", (), enable=True)
        self.assertTrue(ok)
        self.assertEqual(writes, [])

    def test_状态函数读不到时打警告不静默(self) -> None:
        from chudong_toolbox.modules.network import optimizer as opt

        with mock.patch.object(opt, "enumerate_subkeys", return_value=("error", [])), \
             self.assertLogs(opt.logger, level="WARNING") as cm:
            self.assertFalse(opt.tcp_tweak_status())
        self.assertTrue(any("接口列表" in m for m in cm.output),
                        f"状态函数沉默了：{cm.output}")


class SingleImplementationCase(unittest.TestCase):
    """③④ 唯一性与棘轮：枚举只许有一份实现，旧宽松站点的数量只许减。"""

    def _parse(self):
        loops, enum_impls, files = {}, 0, 0
        for rel, p in _product_files():
            files += 1
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:  # pragma: no cover
                continue
            ls = _loops_over_list_subkeys(tree)
            if ls:
                loops[rel] = ls
            if rel == "core/registry.py":
                for fn in ast.walk(tree):
                    if isinstance(fn, ast.FunctionDef) and fn.name == "list_subkeys":
                        body = ast.dump(fn)
                        if "EnumKey" in body or "While" in body:
                            enum_impls += 1
        return loops, enum_impls, files

    def test_枚举实现全仓只有一份(self) -> None:
        _, enum_impls, files = self._parse()
        print(f"[den] 扫 {files} 个产品 .py；core/registry.py 里自己写枚举循环的 "
              f"list_subkeys 实现 {enum_impls} 份（须 0）")
        self.assertEqual(enum_impls, 0,
                         "list_subkeys 又自己写了一遍 while/EnumKey ⇒ 两份口径会长回来")

    def test_直接遍历宽松口的站点只许减少(self) -> None:
        loops, _, files = self._parse()
        sites = set(loops)
        print(f"[den] 扫 {files} 个文件；仍在直接 for 遍历 list_subkeys 的文件 "
              f"{sorted(sites)}（基线 {sorted(LEGACY_LOOP_BASELINE)}）")
        self.assertFalse(sites - LEGACY_LOOP_BASELINE,
                         f"新增了宽松站点：{sorted(sites - LEGACY_LOOP_BASELINE)} —— "
                         "读不到就会报成功的那个形状又长了一处")
        for rel in MUST_USE_TRISTATE:
            self.assertNotIn(rel, sites,
                             f"{rel} 退回宽松口了：假成功的那条路又通了")
        self.assertEqual(sites, LEGACY_LOOP_BASELINE,
                         "站点清单与基线不符（改对了就该同步缩小基线，别留着当免检区）")

    def test_判据射程自证(self) -> None:
        """正对照：合成的宽松遍历必须被扫描器抓到。"""
        tree = ast.parse(
            "def f(k, s):\n"
            "    ok = True\n"
            "    for g in list_subkeys(k, s):\n"
            "        ok &= write(k, g)\n"
            "    return ok\n"
        )
        self.assertEqual(_loops_over_list_subkeys(tree), [3],
                         "扫描器看不见 for 遍历 ⇒ ④ 那条棘轮是恒绿的假判据")


if __name__ == "__main__":
    unittest.main()
