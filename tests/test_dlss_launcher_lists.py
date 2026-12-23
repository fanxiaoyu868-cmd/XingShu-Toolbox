# -*- coding: utf-8 -*-
"""启动器注册表清单必须**被接线**（同族三例：`_WEGAME_SUBDIR` / `_REG_EA` / `_ADMIN_STATES`）。

起因：本轮"零引用扫描"（AST 口径）在 1059 个产品公开符号里挑出 16 个全仓零引用，
逐个复核后发现它们**不是同一类东西**，混在一起删会出事：

* `_WEGAME_SUBDIR`（aceclean）—— 常量在，使用处却把 `("WeGame","Plugins")` **又写了一遍**
  字面量。删常量等于把"只有一份事实"这条收益一起删掉 ⇒ 改为让使用点引用它。
* `_ADMIN_STATES` / `_CONN_STATES`（network.optimizer）—— 是**被否决的旧设计**：
  它们含 `disabled`/`disconnected`，而活代码 `list_adapters()` 用的是"正向白名单"
  （只放 enabled/connected）。留着会让人以为那两组宽名单才是对的 ⇒ 删。
* `_REG_EA`（dlss.games）—— **不是死代码，是没接线的功能**：`_REG_STEAM` /
  `_REG_EPIC` / `_REG_UBI` 三组都被 `_reg_install_path()` 消费，只有 EA/Origin 这组
  从来没被调用过 ⇒ EA 游戏库从未进入 DLSS 扫描。

前两类由人判断，第三类必须由**门禁**判断：以后再加一个启动器清单，忘了接线时
不能再靠"看起来像死代码"混过去 —— 那正好是把一个缺失功能删掉的错误方向。
所以这里断言「`modules/dlss/games.py` 里每个 `_REG_*` 都必须被 Load 引用」，
并给已知未接线的 `_REG_EA` 一条**过期即失败**的具名豁免（与 `verify_*` 的
allowlist 同一套纪律：写了不生效等于免罪符）。
"""
import ast
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

GAMES_PY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "modules", "dlss", "games.py",
)

#: 已定义但**尚未接线**的启动器清单。每条必须在源码里仍然零引用，
#: 一旦有人把它接上（功能真正生效），本表条目就过期 —— 过期即失败。
UNWIRED: dict[str, str] = {
    "_REG_EA": "EA/Origin 库从未被 _reg_install_path() 消费。本机没装 Origin，"
               "注册表里该读哪个值名（InstallPath / InstallDir / 每游戏子键）"
               "无法确立，凭空接一条路径就是把猜测写进扫描范围（同「没有 AMD "
               "机器就不写版本门槛」那条纪律）。要接请先在一台装过 Origin 的机器上实测。",
}


def reg_lists(tree: ast.AST) -> dict[str, ast.stmt]:
    """模块级、名字以 `_REG_` 开头的赋值（启动器注册表清单）。"""
    out: dict[str, ast.stmt] = {}
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        for t in targets:
            if isinstance(t, ast.Name) and t.id.startswith("_REG_"):
                out[t.id] = node
    return out


def loaded_names(tree: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
            and isinstance(n.ctx, ast.Load)}


def unwired(regs: dict[str, ast.stmt], used: set[str]) -> list[str]:
    """定义了却从没被 Load 引用过的启动器清单名。"""
    return sorted(name for name in regs if name not in used)


class TestLauncherListsWired(unittest.TestCase):
    def setUp(self) -> None:
        with open(GAMES_PY, encoding="utf-8") as fh:
            self.tree = ast.parse(fh.read(), GAMES_PY)
        self.regs = reg_lists(self.tree)
        self.used = loaded_names(self.tree)

    def test_分母_确实扫到启动器清单(self) -> None:
        # 没有分母的"零违规"可能只是解析器瞎了
        self.assertGreaterEqual(len(self.regs), 4,
                                f"只扫到 {sorted(self.regs)}，判据没射程")
        for name in ("_REG_STEAM", "_REG_EPIC", "_REG_UBI"):
            self.assertIn(name, self.regs)

    def test_除具名豁免外全部已接线(self) -> None:
        dead = unwired(self.regs, self.used)
        unknown = [d for d in dead if d not in UNWIRED]
        self.assertEqual([], unknown,
                         "新增未接线的启动器清单：忘把它传给 _reg_install_path() ⇒ "
                         "对应游戏库永远不会被扫描（这不是死代码，是缺功能）")

    def test_豁免条目必须仍然成立(self) -> None:
        for name, why in UNWIRED.items():
            self.assertIn(name, self.regs, f"豁免对象 {name} 已不在源码里：{why}")
            self.assertIn(name, unwired(self.regs, self.used),
                          f"{name} 已接线，豁免条目该删掉（过期即失败）：{why}")

    def test_已接线的三个清单确实进了扫描路径(self) -> None:
        # 只断言"名字被 Load"太弱：`x = _REG_STEAM` 也算。要断言它出现在
        # 对 _reg_install_path 的调用实参里。
        called: set[str] = set()
        for node in ast.walk(self.tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_reg_install_path"):
                for arg in node.args:
                    if isinstance(arg, ast.Name):
                        called.add(arg.id)
        for name in ("_REG_STEAM", "_REG_EPIC", "_REG_UBI"):
            self.assertIn(name, called, f"{name} 没出现在任何 _reg_install_path() 调用里")


class TestCheckerHasTeeth(unittest.TestCase):
    """正向对照：合成一份"定义了但没接线"的源码，判据必须报出来。"""

    SRC_LIVE = (
        "_REG_A = ('x',)\n"
        "_REG_B = ('y',)\n"
        "def f():\n"
        "    return _reg_install_path(_REG_A)\n"
    )
    SRC_DEAD = (
        "_REG_A = ('x',)\n"
        "_REG_B = ('y',)\n"
        "def f():\n"
        "    return _reg_install_path(_REG_A)\n"
        "def g():\n"
        "    return len(_REG_B)\n"
    )

    def test_未接线必须被抓到(self) -> None:
        tree = ast.parse(self.SRC_LIVE)
        self.assertEqual(["_REG_B"], unwired(reg_lists(tree), loaded_names(tree)))

    def test_接线后必须归零(self) -> None:
        tree = ast.parse(self.SRC_DEAD)
        self.assertEqual([], unwired(reg_lists(tree), loaded_names(tree)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
