# -*- coding: utf-8 -*-
r"""产品代码里不许留「条件写死的分支」，并把强调色管道的现状钉住（ISS-163 / ISS-162）。

发现它的经过：底层审计第 8 批读 `core/theme.py`，`_grad_end()` 的最后一行是

    return c.name() if False else QColor(r, g, b).name()

`if False` 那条支路**永远不会执行**——它是一次改动留下的壳：原本"颜色不合法时原样返回"
的兜底被移到了上面两行，这句却留在了那里。它不影响结果（本笔是纯删除，实测前后
`_grad_end("#4a6cff")` 都返回 `#5a7bff`），影响的是**下一个读这段代码的人**：他会以为
`c.name()` 那条路还有意义，或者以为这里曾经有过一个需要保留的分支。同族前例：
ISS-105 的 `_dead` 变量、ISS-133 的行尾放行清单——**没人执行的代码就是没人复核的代码**。

判据两层：
① **形状**（AST，全产品代码）：`If` / `IfExp` 的 `test` 不许是常量 `True` / `False`
   （`while True` 不在本判据范围——那是有意的循环，不是被遗忘的分支）；
   打印分母（扫了多少文件、抓到几处），并用合成源码做阳性对照（对照与真扫描共用
   同一个函数，ISS-154 的教训）。
② **行为**：动过的那句必须仍然算出同一个值——纯删除也要证明"删的是死码、没动活码"。
   这一层原来还兼钉「`_build_qss` 现在**只**替换两个占位符」这个事实（自定义强调色下
   `#5b78ff` / `#5a7bff` 原样留在样式表里），因为 ISS-162 当时是 open、要把现状钉成可核对的数。
   **v1.2.97 补完管道，那几条断言的方向随之翻转**（文件头留原文，不抹）：
   现在要求 13 个槽位**一个都不许留下**、语义色（`#3dd68c` 内存 / `#b06bff` GPU）必须
   仍在、默认主色下每个派生值与原手写值的差 ≤ 标定容差（逐条打印），
   以及一条**串色对照**：主色选成某个槽位的字面量时，替换必须是单遍的
   —— 链式 `str.replace` 在这种主色下会把刚写进去的颜色再换一次。
"""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"

#: 被本判据**点名允许**留在样式表里的次级强调色（ISS-162 的现状清单）
SECONDARY_ACCENTS = ("#5b78ff", "#5a7bff")

#: **判据自己的分母**：次级色槽位 → 默认主色下允许的派生漂移上限（Δ = RGB 三通道绝对差之和）。
#: 这张表**故意抄在产品代码之外**：如果判据的分母取自 `_SLOT_SPECS`，那么从表里删掉一行
#: 就等于"少检查一个颜色"而判据照样全绿 —— 自指的漏检（ISS-162 变异反证 M3 抓到的正是这个）。
#: 所以下面三条一起成立才算数：产品表与本表**键集相同**、本表每个键都不许残留在输出里、
#: 派生漂移不超过本表上限。
SECONDARY_SLOTS = {
    "#5b78ff": 2, "#5a7bff": 4, "#5a6bff": 14,
    "#333c5c": 20, "#2f3960": 11, "#272e4d": 2, "#2a4a7a": 18,
    "#e3e9ff": 3, "#e0e6ff": 3, "#dfe6ff": 4, "#d7e6fb": 11,
    "#2f3f9e": 5, "#1a4d8a": 50,
}

#: 明确**不进**管道的颜色：数据类别色，与主题主色无关。
SEMANTIC_COLORS = {
    "#3dd68c": "内存占用（数据类别色）",
    "#b06bff": "GPU（数据类别色）",
}


def _constant_branch_hits(src: str, name: str) -> list[str]:
    """AST：`If` / `IfExp` 的条件是常量布尔 ⇒ 有一支永远不会执行。"""
    hits = []
    for node in ast.walk(ast.parse(src, filename=name)):
        if isinstance(node, (ast.If, ast.IfExp)):
            t = node.test
            if isinstance(t, ast.Constant) and isinstance(t.value, bool):
                dead = "then" if t.value is False else "else"
                hits.append(f"{name}:{node.lineno} 常量条件 {t.value}（{dead} 支永不执行）")
    return hits


def _scan_product() -> tuple[int, list[str]]:
    files = 0
    hits: list[str] = []
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO)
        if "__pycache__" in rel.parts or rel.parts[0] in {"tests", "tools"}:
            continue
        files += 1
        hits += _constant_branch_hits(
            p.read_text(encoding="utf-8", errors="replace"), str(rel))
    return files, hits


class TestNoConstantConditionBranches(unittest.TestCase):
    def test_产品代码里没有写死条件的分支(self):
        files, hits = _scan_product()
        print(f"[den] 扫 {files} 个产品文件，常量条件分支 {len(hits)} 处：{hits}")
        self.assertGreaterEqual(files, 200, f"只扫到 {files} 个文件 = 判据失明了")
        self.assertEqual(hits, [], "这些分支有一支永远不会执行：\n  " + "\n  ".join(hits))

    def test_阳性对照必须被同一份解析抓到(self):
        src = "def f(x):\n    return 1 if False else 2\n"
        hits = _constant_branch_hits(src, "probe.py")
        self.assertEqual(len(hits), 1, f"合成死分支没被抓到：{hits}")
        self.assertIn("probe.py:2", hits[0])
        # 反向对照：正常条件不误伤
        self.assertEqual(_constant_branch_hits("def f(x):\n    return 1 if x else 2\n",
                                              "ok.py"), [])

    def test_while_true不在本判据范围(self):
        """有意的循环不是被遗忘的分支——判据不许把它算成违规。"""
        self.assertEqual(_constant_branch_hits("def f():\n    while True:\n        break\n",
                                              "loop.py"), [])


class TestAccentPipeline(unittest.TestCase):
    """②：动过的函数仍然算出同一个值，并把管道现状钉住。"""

    def setUp(self):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QApplication
        self.QColor = QColor
        self.app = QApplication.instance() or QApplication([])
        from chudong_toolbox.core import theme
        self.theme = theme

    def test_默认主色下派生值的漂移不超过标定容差(self):
        """每个槽位在默认主色下的派生值与原手写值的差，必须逐个钉住并打印成表。

        这批换了派生函数（逐通道 +16 → HSV 升明度降饱和），也并了几档，
        所以默认主色下的界面**不是**逐字节不变的 —— 差异必须被量出来、给上限，
        而不是写在注释里等人信。容差 = 标定时量到的值：再大就是有人在参数上
        动了没记录的手。
        """
        d = self.theme.DEFAULT_ACCENT
        rows, over = [], []
        for token, limit in SECONDARY_SLOTS.items():
            got = self.theme._derive(token, d)
            delta = sum(abs(x - y) for x, y in
                        zip(self.theme._rgb_of(token), self.theme._rgb_of(got)))
            rows.append("%s->%s Δ%d/≤%d" % (token, got, delta, limit))
            if delta > limit:
                over.append("%s Δ%d 超容差 %d" % (token, delta, limit))
        print("[den] 默认主色下派生漂移表：", "  ".join(rows))
        self.assertEqual(over, [], "这些次级色的派生值漂过头了：" + "；".join(over))

    def test_判据表与产品槽位表必须同步(self):
        """分母不能自指：产品表少一行、多一行都要红。

        变异反证 M3 抓到的形状就是"从 `_SLOT_SPECS` 里删掉一个颜色"——
        如果判据也遍历 `_SLOT_SPECS`，删掉就等于**少检查一个**，判据反而更绿。
        """
        self.assertEqual(set(SECONDARY_SLOTS), set(self.theme._SLOT_SPECS),
                         "判据表与 `_SLOT_SPECS` 不同步：判据侧多 %s ／产品侧多 %s"
                         % (sorted(set(SECONDARY_SLOTS) - set(self.theme._SLOT_SPECS)),
                            sorted(set(self.theme._SLOT_SPECS) - set(SECONDARY_SLOTS))))
        for token in SEMANTIC_COLORS:
            self.assertNotIn(token, self.theme._SLOT_SPECS,
                             f"语义色 {token} 被扫进了管道 = 数据类别色开始跟主题跑")

    def test_亮一档不再是逐通道加常数(self):
        """旧 `_grad_end()` 用 `r+16,g+16,b+16`：任何一通道接近 255 就被钳住 ⇒ 色相被推走。

        白色是最小的反例（旧实现给 `#ffffff`，新实现也必须给 `#ffffff`，但**理由不同**：
        旧的靠 min(255) 钳位，新的靠"饱和度为 0 时升明度无意义"）。
        真正抓到旧缺陷的是接近满值的青色：`#40c8ff` 旧式加 16 ⇒ `#50d8ff`（饱和度不变、
        只是变白），HSV 档 ⇒ 保持在同一色相家族里。这里钉的是**不再有 +16 这条路**。
        """
        self.assertEqual(self.theme._lighter("#ffffff").lower(), "#ffffff")
        self.assertEqual(self.theme._lighter(self.theme.DEFAULT_ACCENT).lower(), "#5978ff")
        self.assertFalse(hasattr(self.theme, "_grad_end"),
                         "旧的逐通道 +16 派生回来了：它会让亮色主色的渐变端点偏色")

    def test_三档渐变端点漂移已消失(self):
        """本判据的前身钉的是"三个值互不相等"（ISS-162 现状）。补管道之后它必须反过来。

        旧文档里那句"占位符 `#5a6bff` / 手写 hover `#5a7bff` / 派生 `#5a7cff` 三者互不相等"
        是当时的实测事实，不抹；现在同一档只有一个来源，所以断言方向翻转。
        """
        grad = self.theme._derive("#5a6bff", self.theme.DEFAULT_ACCENT)
        hover = self.theme._derive("#5b78ff", self.theme.DEFAULT_ACCENT)
        primary = self.theme._derive("#5a7bff", self.theme.DEFAULT_ACCENT)
        self.assertEqual(grad, hover)
        self.assertEqual(grad, primary)
        # 并档之后，样式表里那三个字面量都必须被替换掉（一个都不许留下）
        for tok in ("#5a6bff", "#5a7bff", "#5b78ff"):
            self.assertNotIn(tok, self.theme._build_qss(self.theme._DARK_QSS,
                                                        self.theme.DEFAULT_ACCENT).lower())

    def test_build_qss接管全部次级色槽位(self):
        """自定义主色下：判据表里 13 个槽位字面量**一个都不许留下**，语义色必须原样留着。

        取代旧的那条"次级色仍然留在样式表里"（它钉的是 ISS-162 的缺席现状）。
        遍历的是**判据自己的表**（`SECONDARY_SLOTS`）而不是产品表 —— 理由见那张表上面的注释。
        """
        for custom in ("#ff0055", "#00c853", "#ffffff", "#4a6cff"):
            for sheet in ("_DARK_QSS", "_LIGHT_QSS"):
                out = self.theme._build_qss(getattr(self.theme, sheet), custom).lower()
                left = [t for t in SECONDARY_SLOTS if t in out]
                self.assertEqual(left, [],
                                 f"{sheet} 在 {custom} 下仍有槽位没被派生接管：{left}")
                self.assertIn(custom, out)
                # 语义色不进管道（内存绿 / GPU 紫是数据类别色，与主题无关）
                for token, why in SEMANTIC_COLORS.items():
                    self.assertIn(token, out, f"{token}（{why}）被管道扫到了")

    def test_单遍替换不被派生值二次命中(self):
        """用户把主色选成某个槽位的字面量时，链式 replace 会把刚写进去的颜色再换一次。

        这条就是抓那个：主色取 `#5b78ff`（hover 槽在默认主色下的值），输出里
        `#5b78ff` 的出现次数必须**正好等于模板里主色占位符的次数** ——
        多出来 = hover 槽也被换成了主色（串色），少出来 = 主色被二次替换。
        """
        tpl = self.theme._DARK_QSS
        accent = "#5b78ff"
        out = self.theme._build_qss(tpl, accent)
        want = tpl.lower().count(self.theme._ACCENT_PLACEHOLDER)
        self.assertEqual(out.lower().count(accent), want,
                         "单遍替换失守：派生值与槽位字面量撞车后发生了二次替换")
        self.assertNotEqual(self.theme._derive("#5b78ff", accent).lower(), accent,
                            "派生值正好等于主色 ⇒ 这条对照失去了鉴别力，换一个槽位重做")

    def test_浅色与深色样式表的次级色数量一致(self):
        """两条样式表都要完整（docstring 的承诺：light 不是半成品）。"""
        for tok in SECONDARY_ACCENTS:
            self.assertIn(tok, self.theme._LIGHT_QSS.lower(),
                          "浅色样式表缺次级色 = light 是半成品")
            self.assertIn(tok, self.theme._DARK_QSS.lower())
        self.assertGreaterEqual(
            len({m.lower() for m in re.findall(r"#[0-9a-fA-F]{6}", self.theme._DARK_QSS)}), 50)
        self.assertGreaterEqual(
            len({m.lower() for m in re.findall(r"#[0-9a-fA-F]{6}", self.theme._LIGHT_QSS)}), 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
