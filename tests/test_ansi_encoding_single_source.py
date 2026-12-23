# -*- coding: utf-8 -*-
r"""系统 ANSI 编码的口径只许有一份（底层审计第 2 批，ISS-150）。

本仓把「外部命令输出一律走 `core.subproc.CMD_ENCODING`」写成了铁律
—— 那句话的字面就在 `modules/aceclean/engine.py:64` 的注释里
（「统一编码（本仓铁律：禁止写死 utf-8/mbcs）」），全站 40 余处子进程调用都照它接。
但 2026-10-12 逐行审计 `core/` 时在同族位置查出两份私有实现：

    modules/gpu/nvdrs/_session.py:255  raw.rstrip(b"\x00").decode("gbk")            # 读
    modules/gpu/nvdrs/_session.py:327  str(value).encode("gbk", errors="replace")  # 写

读侧**注释写的是「按 ANSI 解码」，代码写的是 GBK** —— 声称与实现不一致。
本机 ACP=936 时两者逐字节相同（本文件②实测 6/6），所以它一直没暴露；
换一台 ACP 不是 936 的机器（英文 1252、或开了「使用 Unicode UTF-8 提供全球语言支持」
后的 65001），读会把驱动里的 ANSI 字节按中文码页解错，写会把解错的文本再按中文码页
塞回驱动数据库 —— 与 ISS-108 同形：同一条判据的副本会漂，漂了没人看得见。

⇒ 收成 `core/subproc.NATIVE_ANSI` 一份（Windows 用 `mbcs`，它跟随进程 ACP），读侧写侧都用它。

判据分四层：

① **唯一性（结构）**：产品代码里 `.encode()`/`.decode()` 的**字面量参数**不许出现
   ANSI 族码页名；`mbcs` 这个字面量只许出现在 `core/subproc.py`（口径本体）。
② **行为（机器相对）**：`NATIVE_ANSI` 与 `cp{GetACP()}` 对语料逐字节相同 ——
   判据跟着本机 ACP 走，不是「只在中文机上绿」。
③ **落点**：nvdrs 的 `_make_setting → _setting_to_dict` 内存往返真把中文带回来
   （不碰 NvAPI、不改驱动数据库）。
④ **门禁自证**：合成一段含 `.decode("gbk")` 的源码必须被抓、
   含 `raw.decode(enc)`（变量参数）的必须不被抓 —— 证明①既不是橡皮章也不是恒红。

已知边界（如实）：①只看「参数是不是字面量」，所以 `modules/gpu/nprofile.py:138`
（`for enc in ("utf-8-sig", "utf-16", "gbk")` 的多候选嗅探 + XML 解析校验）不被它拦 ——
那里传的是循环变量、每个候选都有回退与验证，语义上不是「写死一份 ANSI 口径」。
绕过它只要把 `gbk` 塞进单元素元组，本判据看不见；这条按「记着但不再加机制」处理。
"""
import ast
import codecs
import ctypes
import os
import sys
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = _env_guard.REPO_PATH

#: 口径本体所在文件 —— `mbcs` 这类写法只许出现在这里。
ANSI_SOURCE = "core/subproc.py"

#: ANSI 码页的写法集合：出现在 encode/decode 的参数上就等于「把这台机器的码页写死」。
ANSI_LITERALS = {"gbk", "gb2312", "gb18030", "cp936", "936", "big5"}

#: 跨平台都算「系统 ANSI」的写法，同样只许在口径本体里出现一次。
ONLY_IN_SOURCE = ANSI_LITERALS | {"mbcs", "ansi", "oem"}


def _product_files():
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO).as_posix()
        if "__pycache__" in p.parts or rel.split("/")[0] in {"tests", "tools"}:
            continue
        yield rel, p


def _encode_decode_literals(tree: ast.AST):
    """AST 里所有 `.encode(...)` / `.decode(...)` 调用上的**字面量**编码参数。

    返回 ``[(行号, 方法名, 小写字面量)]``。被解码/编码的字节在**接收方**、不在参数里，
    所以编码就是第 0 个位置参数（``b"x".decode("gbk")`` / ``"x".encode("gbk")``），
    第 1 位是 errors；显式 ``encoding=`` / ``charset=`` 一并看。
    errors 位上的值是 strict/replace 这类，不在码页名集合里，不会误伤。
    """
    hits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"encode", "decode"}):
            continue
        args = list(node.args) + [kw.value for kw in node.keywords
                                  if kw.arg in {"encoding", "charset"}]
        for a in args:
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                hits.append((node.lineno, node.func.attr, a.value.lower()))
    return hits


def scan_product_code():
    """扫全产品代码，返回 (ANSI 字面量命中, 出现在口径本体之外的命中, 扫描文件数)。"""
    bad, outside, files = [], [], 0
    for rel, p in _product_files():
        files += 1
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"),
                             filename=str(p))
        except SyntaxError:  # pragma: no cover - 语法由形状门禁负责
            continue
        for lineno, attr, lit in _encode_decode_literals(tree):
            if lit in ANSI_LITERALS:
                bad.append((rel, lineno, attr, lit))
            if lit in ONLY_IN_SOURCE and rel != ANSI_SOURCE:
                outside.append((rel, lineno, lit))
    return bad, outside, files


class AnsiLiteralUniquenessCase(unittest.TestCase):
    """① 唯一性：ANSI 码页不许以字面量形式散落到产品代码的编解码调用上。"""

    def test_产品代码不许写死ansi码页(self) -> None:
        bad, outside, files = scan_product_code()
        print(f"[den] 扫描产品代码 {files} 个 .py；ANSI 字面量命中 {len(bad)} 处 {bad}；"
              f"口径本体之外 {len(outside)} 处 {outside}")
        self.assertEqual(bad, [], "又出现写死的 ANSI 码页 ⇒ 第二份/第三份口径复活")
        self.assertEqual(outside, [], f"系统 ANSI 的写法被抄到 {ANSI_SOURCE} 之外")

    def test_口径本体在且只在那一处定义(self) -> None:
        from chudong_toolbox.core import subproc

        if os.name == "nt":
            self.assertEqual(subproc.NATIVE_ANSI, "mbcs",
                             "Windows 上口径本体应当是 mbcs（跟随进程 ACP）")

        src = (REPO / ANSI_SOURCE).read_text(encoding="utf-8")
        fn = next((n for n in ast.walk(ast.parse(src))
                   if isinstance(n, ast.FunctionDef) and n.name == "_decode_native"), None)
        self.assertIsNotNone(fn, "core/subproc.py 里找不到 _decode_native")
        fallbacks = [
            c for c in ast.walk(fn)
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
            and c.func.attr == "decode"
            and c.args and isinstance(c.args[0], ast.Name)
            and c.args[0].id == "NATIVE_ANSI"
        ]
        self.assertEqual(len(fallbacks), 1,
                         "_decode_native 的 ANSI 回退没引用 NATIVE_ANSI ⇒ 口径被就地抄了一份")


class NativeAnsiBehaviourCase(unittest.TestCase):
    """② 行为：NATIVE_ANSI 必须等于本机 ACP 的那个码页（判据跟着机器走）。"""

    @unittest.skipUnless(os.name == "nt", "GetACP 只在 Windows 上有意义")
    def test_与本机acp逐字节相同(self) -> None:
        from chudong_toolbox.core.subproc import NATIVE_ANSI

        acp = ctypes.windll.kernel32.GetACP()
        canonical = codecs.lookup(f"cp{acp}").name
        print(f"[den] 本机 GetACP={acp} canonical={canonical} NATIVE_ANSI={NATIVE_ANSI}")
        corpus = [
            r"C:\Program Files\NVIDIA Corporation\nvcplui.exe",
            "notepad.exe",
            "三角洲行动",
            "英雄联盟 - 高帧率",
            "反作弊/驱动预设 名称",
            "Emoji 不在码页里 \U0001f600",       # 越界字符：两边都必须走 replace
        ]
        for s in corpus:
            with self.subTest(sample=s[:18]):
                self.assertEqual(
                    s.encode(NATIVE_ANSI, errors="replace"),
                    s.encode(canonical, errors="replace"),
                    "mbcs 与本机 cp<ACP> 编出来的字节不一致 ⇒ 口径没跟着系统走")
                raw = s.encode(canonical, errors="replace")
                self.assertEqual(raw.decode(NATIVE_ANSI, errors="replace"),
                                 raw.decode(canonical, errors="replace"))

    def test_decode_native的ansi回退真能解出中文(self) -> None:
        """只能按 ACP 解的字节（UTF-8 解不动）必须被回退分支接住。"""
        from chudong_toolbox.core.subproc import NATIVE_ANSI, _decode_native

        try:
            raw = "三角洲行动".encode(NATIVE_ANSI)
        except UnicodeEncodeError:
            self.skipTest(f"本机 ACP ({NATIVE_ANSI}) 不支持中文编码")
        with self.assertRaises(UnicodeDecodeError):
            raw.decode("utf-8")                      # 前提：确实走不到 UTF-8 支
        self.assertEqual(_decode_native(raw), "三角洲行动")
        self.assertEqual(_decode_native(b""), "")
        self.assertEqual(_decode_native("plain ascii".encode("utf-8")), "plain ascii")


class NvdrsRoundTripCase(unittest.TestCase):
    """③ 落点：写侧与读侧共用同一口径，中文设置值在内存里能原样回来。"""

    def _roundtrip(self, value: str, stype: int):
        from chudong_toolbox.modules.gpu.nvdrs import _session

        s = _session._make_setting({"id": 0x2003, "name": "ProbeSetting",
                                    "type": stype, "value": value})
        return _session._setting_to_dict(s)["value"]

    def test_中文设置值往返(self) -> None:
        from chudong_toolbox.core.subproc import NATIVE_ANSI

        sample = "三角洲行动 - 高帧率预设"
        try:
            sample.encode(NATIVE_ANSI)
        except UnicodeEncodeError:
            self.skipTest(f"本机 ACP ({NATIVE_ANSI}) 不支持中文编码")
        for stype in (2, 3):                          # _STRING / _WSTRING
            with self.subTest(stype=stype):
                got = self._roundtrip(sample, stype)
                self.assertEqual(got, sample,
                                 f"stype={stype} 往返被改动 ⇒ 读写口径又不一致了")

    def test_路径含中文往返(self) -> None:
        from chudong_toolbox.core.subproc import NATIVE_ANSI

        sample = r"C:\Games\游戏\game.exe"
        try:
            sample.encode(NATIVE_ANSI)
        except UnicodeEncodeError:
            self.skipTest(f"本机 ACP ({NATIVE_ANSI}) 不支持中文编码")
        self.assertEqual(self._roundtrip(sample, 3), sample)

    def test_解不动的字节保留原样且不抛(self) -> None:
        """反向对照：坏字节必须走「保留原始 bytes」那条支，不能被冒充成文本。"""
        from chudong_toolbox.core.subproc import NATIVE_ANSI
        from chudong_toolbox.modules.gpu.nvdrs import _session

        raw = b"\xff\xfe\x00\x01\x81\x81"
        try:
            text = raw.decode(NATIVE_ANSI)
        except UnicodeDecodeError:
            text = None
        if text is not None:
            self.skipTest(f"本机 ACP={ctypes.windll.kernel32.GetACP()} 能把这串字节解成"
                          f"文本（{text!r}），反例在这台机器上不成立")
        s = _session._NvSetting()
        s.version = _session._make_version(_session._NvSetting)
        s.settingId = 0x2004
        s.settingType = _session._STRING
        s.binaryCurrentValueLength = len(raw)
        ctypes.memmove(s.binaryCurrentValue, raw, len(raw))
        out = _session._setting_to_dict(s)["value"]
        self.assertIsInstance(out, (bytes, bytearray),
                              f"本该保留字节，却解成了 {type(out).__name__}")


class GateProvesItselfCase(unittest.TestCase):
    """④ 门禁自证：正例必须被抓、变量参数必须不被抓、射程必须不为零。"""

    def test_合成源码里写死gbk必须被抓(self) -> None:
        tree = ast.parse('def f(raw):\n    return raw.decode("gbk")\n')
        hits = _encode_decode_literals(tree)
        self.assertEqual(hits, [(2, "decode", "gbk")],
                         "连合成的写死 gbk 都抓不到 ⇒ ①那两条断言是空的（橡皮章）")

    def test_变量参数不该被抓(self) -> None:
        tree = ast.parse(
            'def f(raw):\n'
            '    for enc in ("utf-8-sig", "utf-16", "gbk"):\n'
            '        return raw.decode(enc)\n'
        )
        self.assertEqual(_encode_decode_literals(tree), [],
                         "把候选列表里的每一个都当成写死口径会误伤嗅探逻辑（nprofile 那处）")

    def test_判据射程不为零(self) -> None:
        """正对照：扫描器压根没读到源码时①会恒绿，所以射程本身要断言。"""
        _, _, files = scan_product_code()
        self.assertGreaterEqual(files, 200, f"只扫到 {files} 个 .py，射程不足")
        rels = {rel for rel, _ in _product_files()}
        self.assertIn(ANSI_SOURCE, rels, "口径本体自己都不在扫描范围内")
        self.assertIn("modules/gpu/nvdrs/_session.py", rels,
                      "本次修复的那两处站点不在射程里 ⇒ 它再写死也没人红")


if __name__ == "__main__":
    unittest.main()
