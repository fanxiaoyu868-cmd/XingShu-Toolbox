# -*- coding: utf-8 -*-
"""`core/cpu_topology` 的 P/E 判据方向与「组视图完整性」回归（ISS-087）。

这个模块 233 行、喂着**首页总览**与**电源方案**两块界面，此前**没有任何测试**——
所以它把 P/E 判据方向写反了也没人发现：`is_e_core = efficiency > min(全部)`
把「数值大的核」标成能效核，而微软文档的原话是

    CPU Sets with higher numerical values of this field have home processors
    that are faster but less power-efficient than ones with lower values
    （SYSTEM_CPU_SET_INFORMATION.CpuSet.EfficiencyClass）

⇒ **数值大 = 性能核**。在 Intel 12 代及以后的混合架构机器上，电源页显示的
`(P n / E m)` 两个数因此是对调的。本机是 AMD（EfficiencyClass 全 0），
这个方向**在本机测不出来**，所以判据方向由合成拓扑钉（下面的 1–4 条），
真机部分只钉"两个模块对同一台机器不能给出矛盾答案"。
"""
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

from chudong_toolbox.core import cpu_topology  # noqa: E402
from chudong_toolbox.core.cpu_topology import (  # noqa: E402
    classify_cores, get_cpu_topology, summarize_topology)
from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402


def cores_of(eff: list[int]) -> list[dict]:
    """手写几颗核（不调用被测代码生成，否则测试在测自己）。"""
    return [{"index": i, "efficiency": e, "smt": False, "logical": [i], "group_count": 1}
            for i, e in enumerate(eff)]


class TestClassifyDirection(unittest.TestCase):
    def test_higher_class_is_the_performance_core(self):
        """文档口径：数值大 = 更快 = 性能核。这条就是 ISS-087 的正面断言。"""
        cores = cores_of(eff=[255, 255, 166, 166, 166])
        classify_cores(cores, "Intel")
        self.assertEqual([c["is_e_core"] for c in cores],
                         [False, False, True, True, True],
                         "把数值大的那档标成了能效核 = 判据方向反了")

    def test_three_classes_only_the_top_is_performance(self):
        cores = cores_of(eff=[255, 166, 64])
        classify_cores(cores, "Intel")
        self.assertEqual([c["is_e_core"] for c in cores], [False, True, True])

    def test_single_class_is_not_hybrid(self):
        cores = cores_of(eff=[0, 0, 0])
        classify_cores(cores, "Intel")
        self.assertFalse(any(c["is_e_core"] for c in cores))

    def test_amd_never_gets_invented_e_cores(self):
        """AMD 的 EfficiencyClass 全 0（本机实测）；万一某台机器给了多档，
        也不许据此给 AMD 编 P/E——那是 CPPC 首选核，不是能效核。"""
        cores = cores_of(eff=[255, 166])
        classify_cores(cores, "AMD")
        self.assertFalse(any(c["is_e_core"] for c in cores))

    def test_empty_and_unknown_vendor(self):
        self.assertEqual(classify_cores([], "Intel"), [])
        cores = cores_of(eff=[200, 100])
        classify_cores(cores, "Unknown")           # 认不出厂商时仍按数值分档（沿用既有口径）
        self.assertEqual([c["is_e_core"] for c in cores], [False, True])


class TestSummarizeGroups(unittest.TestCase):
    """`groups` / `partial_group_view` 用合成拓扑钉：本机单组，测不出"是不是推出来的"。"""

    def test_single_group_view_is_complete(self):
        out = summarize_topology(cores_of(eff=[0, 0]), "AMD")
        self.assertEqual(out["groups"], 1)
        self.assertFalse(out["partial_group_view"])

    def test_group_count_above_one_marks_the_view_partial(self):
        cores = cores_of(eff=[0, 0])
        for c in cores:
            c["group_count"] = 2
        out = summarize_topology(cores, "AMD")
        self.assertEqual(out["groups"], 2, "groups 又写死成 1 了")
        self.assertTrue(out["partial_group_view"],
                        "跨组时 mask/logical 只覆盖第一组，必须标成不完整而不是给个偏小数")

    def test_missing_group_count_defaults_to_one(self):
        cores = [{"index": 0, "efficiency": 0, "logical": [0]}]
        out = summarize_topology(cores, "Intel")
        self.assertEqual(out["groups"], 1)
        self.assertFalse(out["partial_group_view"])

    def test_zero_group_count_does_not_crash(self):
        cores = [{"index": 0, "efficiency": 0, "logical": [0], "group_count": 0}]
        self.assertEqual(summarize_topology(cores, "Intel")["groups"], 1)


class TestRealMachineShape(unittest.TestCase):
    def setUp(self):
        self.topo = get_cpu_topology(force=True)

    def test_result_keys_and_internal_consistency(self):
        for key in ("vendor", "physical_cores", "logical_threads", "groups",
                    "partial_group_view", "cores"):
            self.assertIn(key, self.topo)
        self.assertEqual(self.topo["physical_cores"], len(self.topo["cores"]))
        self.assertEqual(self.topo["logical_threads"],
                         sum(len(c["logical"]) for c in self.topo["cores"]))
        self.assertGreaterEqual(self.topo["groups"], 1)
        self.assertIn(self.topo["partial_group_view"], (True, False, None))
        # groups 不再写死 1：它必须等于核里带出来的最大 GroupCount
        counts = [c.get("group_count", 1) for c in self.topo["cores"]]
        self.assertEqual(self.topo["groups"], max(counts or [1]))

    def test_two_modules_must_not_disagree_about_this_machine(self):
        """同一个事实只允许一个答案。

        `core/cpu_topology`（GetLogicalProcessorInformationEx）与
        `modules/sched/engine`（GetSystemCpuSetInformation）是两套 API，
        但**能效等级的集合**必须一致，且「sched 认为该整体绑到哪一档」
        必须与「cpu_topology 认为哪一档不是能效核」是同一批核。
        两处判据只要有一处再被写反，这条就红。
        """
        core_classes = {c["efficiency"] for c in self.topo["cores"]}
        p_classes = {c["efficiency"] for c in self.topo["cores"] if not c["is_e_core"]}
        threads = sched_engine.cpu_threads()
        sched_classes = set(sched_engine.efficiency_classes(threads))
        self.assertEqual(core_classes, sched_classes,
                         f"两套 API 报出不同的能效等级：{core_classes} vs {sched_classes}")
        label, members = sched_engine.preferred_group(threads, ccds=[])
        if len(sched_classes) > 1:
            self.assertIn("性能核", label)
            top = max(sched_classes)
            self.assertEqual(p_classes, {top},
                             "cpu_topology 的非 E 档与 sched 的最高档不是同一档")
        else:
            self.assertEqual(p_classes, sched_classes)
        self.assertTrue(members, "preferred_group 在本机交出了空集合")


def _write_at(buf, offset: int, value) -> None:
    """往 ctypes 缓冲区的指定偏移写一个 c_* 值（合成拓扑夹具用）。"""
    import ctypes
    ctypes.memmove(ctypes.byref(buf, offset), ctypes.byref(value), ctypes.sizeof(value))


class TestLegacyFallback(unittest.TestCase):
    """ISS-160：`_legacy_topology()` 从 2026-08-23（`60ee1cb`）起一次都没成功跑过。

    它写的是 `ctypes.c_dword`（ctypes 里没有这个符号）⇒ 进函数即 AttributeError；
    而且即便改对名字，原先声明的结构体步长是 16，本机**实测条目是 32 字节**
    （用 Ex 路径的地面真值反推：mask 在 +0、relationship 在 +8，逐条掩码与 Ex 全等）。
    主路径（Ex）在本机永远成功，所以这条回退从没被执行过 —— 与 ISS-106 的
    「写在没人跑过的分支里」同一种失效形状。
    """

    def test_本机legacy必须与Ex地面真值逐条相等(self):
        """这条才是真正钉住布局的断言（不是解析函数里的自检）。"""
        ex = cpu_topology.get_cpu_topology(force=True)
        lt = cpu_topology._legacy_topology()
        self.assertEqual(lt["physical_cores"], ex["physical_cores"],
                         f"legacy 报 {lt['physical_cores']} 核，Ex 报 {ex['physical_cores']} 核")
        self.assertEqual(lt["logical_threads"], ex["logical_threads"])
        self.assertEqual(sorted(c["mask"] for c in lt["cores"]),
                         sorted(c["mask"] for c in ex["cores"]),
                         "每核掩码对不上 = 条目布局错了")
        self.assertEqual(sorted(i for c in lt["cores"] for i in c["logical"]),
                         sorted(i for c in ex["cores"] for i in c["logical"]))
        self.assertEqual(lt["vendor"], ex["vendor"])

    def test_两条路径的core字典形状必须一致(self):
        """缺键不会 KeyError（消费方都用 .get），但"加字段只补一条路径"必须被抓住。"""
        ex = cpu_topology.get_cpu_topology(force=True)
        lt = cpu_topology._legacy_topology()
        self.assertTrue(ex["cores"], "Ex 在本机没给出核，这条判据就空转了")
        self.assertEqual({frozenset(c) for c in lt["cores"]},
                         {frozenset(c) for c in ex["cores"]},
                         "legacy 与 Ex 的核字段集合不同形")

    def test_Ex失败时确实落到legacy而不是抛(self):
        """接线判据：回退不是摆设。`get_cpu_topology` 在 Ex 失败时必须交出 legacy 结果。"""
        import ctypes
        from ctypes import wintypes
        from unittest import mock
        real = cpu_topology._kernel32

        class _ExBroken:
            def GetLogicalProcessorInformationEx(self, rel, buf, plen):
                # 把出参写成一个"看着合理"的长度，逼生产走进 `if not ok` 那一档；
                # 写不动（byref 对象不接受 cast）就留 0，那会落到"没给出大小"那一档，
                # 两档都应当回退到 legacy —— 本断言对两条都成立。
                try:
                    ctypes.cast(plen, ctypes.POINTER(wintypes.DWORD))[0] = 4096
                except (TypeError, ValueError):
                    pass
                return 0

            def __getattr__(self, name):
                return getattr(real, name)

        with mock.patch.object(cpu_topology, "_kernel32", _ExBroken()):
            out = cpu_topology.get_cpu_topology(force=True)
        self.assertEqual(out["partial_group_view"], None, "走的是旧 API ⇒ 应报"
                         "「无从判断」而不是 False")
        self.assertGreater(out["physical_cores"], 0,
                           "回退分支交出 0 核 ⇒ 要么没跑起来，要么解析失败")

    def test_合成缓冲按实测布局解析(self):
        """阳性对照（布局的正反两面都喂给同一个解析函数）。"""
        import ctypes
        entry = cpu_topology._LEGACY_ENTRY_BYTES
        buf = ctypes.create_string_buffer(entry * 3)
        for i, (mask, rel) in enumerate(((0b11, 0), (0xFFFFFFFF, 2), (0b1100, 0))):
            off = i * entry
            _write_at(buf, off, ctypes.c_ulonglong(mask))
            _write_at(buf, off + cpu_topology._LEGACY_RELATION_OFFSET, ctypes.c_ulong(rel))
        self.assertEqual(cpu_topology._parse_legacy_records(buf, entry * 3),
                         [(0b11, 0), (0xFFFFFFFF, 2), (0b1100, 0)])

    def test_布局不合时返回None而不是编一个核数(self):
        import ctypes
        entry = cpu_topology._LEGACY_ENTRY_BYTES
        self.assertIsNone(cpu_topology._parse_legacy_records(
            ctypes.create_string_buffer(entry * 2 + 8), entry * 2 + 8))
        self.assertIsNone(cpu_topology._parse_legacy_records(
            ctypes.create_string_buffer(entry), 0))
        # relationship 大到不像枚举 ⇒ 判"布局不合"（这条自检的射程见函数 docstring，
        # 真正兜住核数的是上面那条与 Ex 的逐条比对）
        bad = ctypes.create_string_buffer(entry)
        _write_at(bad, cpu_topology._LEGACY_RELATION_OFFSET, ctypes.c_ulong(0x1234))
        self.assertIsNone(cpu_topology._parse_legacy_records(bad, entry))

    def test_读不出时如实报0核并留告警(self):
        from unittest import mock
        with mock.patch.object(cpu_topology, "logger") as lg:
            out = cpu_topology._legacy_empty("AMD", "缓冲区切不出整数条")
        self.assertEqual((out["physical_cores"], out["logical_threads"], out["cores"]),
                         (0, 0, []))
        self.assertIsNone(out["partial_group_view"])
        self.assertTrue(lg.warning.called, "读不出却不留痕 = 用户看到 0 核还以为是真的")


class TestModuleSymbolExistence(unittest.TestCase):
    """产品代码里 `ctypes.X` / `wintypes.X` / `winreg.X` 的属性名必须真的存在。

    ISS-106 给 PySide6 的 `from X import name` 形状配过一条判据
    （`tests/test_qt_import_symbols.py`）；本条管的是**另一种形状**：`模块.属性`
    的直接引用 —— 它只在运行到那一行才炸，所以「写在没人跑过的分支里」就等于
    「从来没被执行过」。ISS-160 那个 `ctypes.c_dword` 正是在这种分支里躺了 7 周。
    两份判据各管一种形状，不是重复实现（自检都要求打印分母 + 阳性对照）。
    """

    MODULES = {"ctypes": "ctypes", "wintypes": "ctypes.wintypes", "winreg": "winreg"}

    def _refs(self, src: str, rel: str):
        import ast
        for node in ast.walk(ast.parse(src, filename=str(rel))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and node.value.id in self.MODULES:
                yield rel, node.lineno, node.value.id, node.attr

    def _exists(self, alias: str, name: str) -> bool:
        import importlib
        mod = importlib.import_module(self.MODULES[alias])
        return hasattr(mod, name)

    def _scan_repo(self):
        from pathlib import Path
        repo = Path(__file__).resolve().parent.parent
        refs, missing = 0, []
        files = 0
        for p in sorted(repo.rglob("*.py")):
            rel = p.relative_to(repo)
            if "__pycache__" in rel.parts or rel.parts[0] in {"tests", "tools"}:
                continue
            files += 1
            for f, line, alias, name in self._refs(
                    p.read_text(encoding="utf-8", errors="replace"), str(rel)):
                refs += 1
                if not self._exists(alias, name):
                    missing.append(f"{f}:{line} {alias}.{name}")
        return files, refs, missing

    def test_产品代码里的win模块属性名全都存在(self):
        files, refs, missing = self._scan_repo()
        print(f"[den] 扫 {files} 个产品文件，解出 {refs} 处属性引用")
        self.assertGreaterEqual(refs, 800, f"只解出 {refs} 处 = 扫描器失明了")
        self.assertEqual(missing, [], "这些名字在对应模块里不存在，运行到就抛：\n  "
                                      + "\n  ".join(missing))

    def test_判据自己能抓出c_dword这种名字(self):
        """阳性对照：故意喂当年那个出事了的写法。"""
        probe = "x = ctypes.c_dword\n"
        refs = list(self._refs(probe, "probe.py"))
        self.assertEqual(len(refs), 1, "解析没跑起来")
        self.assertFalse(self._exists("ctypes", refs[0][3]),
                         "ctypes.c_dword 居然被判据当成存在")
        # 反向对照：真存在的名字不许被误报
        self.assertTrue(self._exists("ctypes", "c_ulong"))


if __name__ == "__main__":
    unittest.main()
