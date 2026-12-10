# -*- coding: utf-8 -*-
"""A4「死开关」门禁：设置页里勾的每一个开关都必须在产品代码里**真的有消费方**。

起因（2026-09-16《烬工具箱-差距评估与修复报告》A4，本次才做）：
`game_optimize_on_boot` 这个键**只写不读** —— 设置页有勾选框、`core/config.py` 有默认值、
tooltip 明明白白写着「登录后自动套用游戏模式、HAGS、关闭全屏优化等推荐优化；需管理员权限」，
但全仓没有任何一处读它去干活。⇒ 用户勾上之后**什么都不会发生**，而且界面、日志、
体检里没有任何一处会说"这条没生效"。这是"界面说的比实现强"那一族里最安静的一种
（同族 ISS-058/026/105），因为它连一次错误的成功播报都没有，只是永远沉默。

本文件两层：

① **结构层**（`BootSwitchHasConsumerCase`）：把「写入方存在而消费方不存在」这个形状
   变成机器判据。口径很关键 ——
   * 排除 `core/config.py`：那是默认表，每个键都在里面出现一次，不排除就等于
     所有键都"有消费方"（第一版自检就是这么把分母骗成 0 的）；
   * 排除 `modules/settings/panel.py` 自己：设置页里 `cfg.get("k")` 只是回填复选框，
     "自己读自己勾"不构成消费；
   * 判据打印分母（写入键数 / 扫描文件数），否则"0 个死开关"可能只是"扫了 0 个文件"。

② **行为层**（`GameOptimizeBootCase`）：真调 `lifecycle.start_game_optimize_boot`，
   钉住三件事 —— 没勾就**连线程都不该起**；勾了但非管理员要**留一条 warning 而不是一行
   都不说**；勾了且管理员要**把 17 项 id 整包交给 `apply_tweak_set`**（阳性对照）。
   消费方读的是 `applied` / `skipped` 计数，**不是 `ok`** —— `apply_tweak_set` 的 `ok`
   恒为 True（只表达"这轮跑完了"），拿它当"成功"判据就是假报成功。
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
PANEL_REL = Path("modules") / "settings" / "panel.py"
CFG_REL = Path("core") / "config.py"

#: 这三个键是"开机/启动时自动做点什么"的那一族，A4 就落在它们中间。
BOOT_KEYS = (
    "game_optimize_on_boot",
    "network_optimize_on_boot",
    "auto_apply_tweaks",
    "game_session_auto",
)


def _product_py_files():
    """产品代码里的 .py：排除 tests/、tools/、__pycache__。"""
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO)
        if "__pycache__" in rel.parts or rel.parts[0] in {"tests", "tools"}:
            continue
        yield rel, p


def _written_keys() -> set[str]:
    """设置页往配置里写的键名（AST 取字面量，不靠肉眼列清单）。"""
    tree = ast.parse((REPO / PANEL_REL).read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
        if name in {"set_config", "save"} and node.args:
            a0 = node.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                out.add(a0.value)
    return out


class BootSwitchHasConsumerCase(unittest.TestCase):
    """结构判据：写入方与消费方必须成对存在。"""

    def test_设置页写的每个键都要有面板外的消费方(self) -> None:
        written = _written_keys()
        files = list(_product_py_files())
        # 先自证扫描面：分母为 0 的"全绿"没有意义
        self.assertGreaterEqual(len(files), 150, f"产品代码只扫到 {len(files)} 个文件，判据失明")
        self.assertIn("game_optimize_on_boot", written, "设置页的写入键读不到了，AST 口径变了？")
        print(f"[den] 写入键 {len(written)} 个 / 产品文件 {len(files)} 个")

        sources = {
            rel: p.read_text(encoding="utf-8", errors="replace")
            for rel, p in files
            if rel not in (PANEL_REL, CFG_REL)
        }
        dead = [
            k for k in sorted(written)
            if not any(f'"{k}"' in s or f"'{k}'" in s for s in sources.values())
        ]
        self.assertEqual(
            dead, [],
            f"死开关（设置页能勾、产品代码无人消费）：{dead} —— "
            "要么接上消费方，要么把勾选框与默认值一起撤掉，别留沉默的假承诺",
        )

    def test_开机类开关的默认值必须是关(self) -> None:
        """开机自动改系统的事默认一律关：这是"未经用户手势不碰系统"的底线。"""
        from chudong_toolbox.core.config import _default_config

        defaults = _default_config()
        for k in BOOT_KEYS:
            with self.subTest(key=k):
                self.assertIn(k, defaults, f"{k} 不在默认表里，界面回填读的是哪来的键？")
                self.assertIs(
                    defaults[k], False,
                    f"{k} 的默认值必须是 False（开机自动改系统不许是默认行为）",
                )

    def test_bootstrap必须调用游戏优化消费方(self) -> None:
        """接线不能只存在于注释里：`bootstrap.startup` 必须真调用它。"""
        tree = ast.parse((REPO / "core" / "framework" / "bootstrap.py").read_text("utf-8"))
        calls = []
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "startup":
                for c in ast.walk(node):
                    if (isinstance(c, ast.Call)
                            and isinstance(c.func, ast.Attribute)
                            and isinstance(c.func.value, ast.Name)):
                        calls.append(f"{c.func.value.id}.{c.func.attr}")
        self.assertIn("lifecycle.start_game_optimize_boot", calls,
                      f"startup() 里的调用清单：{sorted(set(calls))}")


class GameOptimizeBootCase(unittest.TestCase):
    """行为判据：真跑消费方，钉住"勾了真会做、没勾真不做、没权限真要说"。"""

    def setUp(self) -> None:
        from chudong_toolbox.core.framework import lifecycle

        self.lifecycle = lifecycle
        #: 把 `threading.Thread` 截下来但**不真起**：消费方的判断有一半写在 `_run` 里，
        #: 真线程是 daemon，"跑没跑完"不可观测 ⇒ 断言会时强时弱。这里把 target 摘出来
        #: 由测试自己同步调用，于是每条断言都在确定的位置上。
        self.started: list[dict] = []
        fake = mock.Mock(side_effect=lambda *a, **kw: self._capture(kw))
        patcher = mock.patch("threading.Thread", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _capture(self, kw) -> object:
        self.started.append(kw)
        return mock.MagicMock()

    def _run_thread_body(self) -> None:
        self.assertEqual(len(self.started), 1, f"起线程的次数不是 1：{len(self.started)}")
        self.assertEqual(self.started[0].get("name"), "game-optimize-boot")
        self.started[0]["target"]()

    def test_没勾就连线程都不起(self) -> None:
        with mock.patch(
            "chudong_toolbox.modules.tweaks.registry_tweaks.apply_tweak_set"
        ) as apply_mock:
            self.lifecycle.start_game_optimize_boot(lambda: {"game_optimize_on_boot": False})
        self.assertEqual(self.started, [], "没勾选却起了线程")
        apply_mock.assert_not_called()

    def test_勾了但非管理员必须留一条警告(self) -> None:
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False), \
                mock.patch(
                    "chudong_toolbox.modules.tweaks.registry_tweaks.apply_tweak_set"
                ) as apply_mock, \
                mock.patch.object(self.lifecycle, "logger") as log:
            self.lifecycle.start_game_optimize_boot(lambda: {"game_optimize_on_boot": True})
            self._run_thread_body()
        apply_mock.assert_not_called()
        warns = [c for c in log.warning.call_args_list if "管理员" in c.args[0]]
        self.assertEqual(len(warns), 1, f"非管理员分支没把话说出来：{log.method_calls}")

    def test_勾了且管理员要把整包推荐项交给应用函数(self) -> None:
        from chudong_toolbox.modules.tweaks import registry_tweaks

        want_ids = [tid for tid, _ in registry_tweaks.GAME_OPT_TWEAKS]
        ret = {"ok": True, "applied": want_ids, "skipped": [], "msg": "已应用"}
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
                mock.patch(
                    "chudong_toolbox.modules.tweaks.registry_tweaks.apply_tweak_set",
                    return_value=ret,
                ) as apply_mock, \
                mock.patch.object(self.lifecycle, "logger") as log:
            self.lifecycle.start_game_optimize_boot(lambda: {"game_optimize_on_boot": True})
            self._run_thread_body()
        apply_mock.assert_called_once()
        self.assertEqual(apply_mock.call_args.args[0], want_ids,
                          "交接的 id 清单与推荐项常量表不一致（漏项/多项）")
        self.assertGreaterEqual(len(want_ids), 10, "GAME_OPT_TWEAKS 读空了，阳性对照无效")
        infos = [c for c in log.info.call_args_list if "已应用" in str(c.args)]
        self.assertEqual(len(infos), 1, f"没有把逐项计数说进日志：{log.method_calls}")

    def test_跳过项必须逐条进日志而不是被ok吞掉(self) -> None:
        """`apply_tweak_set` 的 `ok` 恒真 —— 消费方必须读 applied/skipped，不能读 ok。"""
        ret = {"ok": True, "applied": ["game_mode"],
               "skipped": [("hags", "写 HKLM 失败"), ("mpo", "权限不足")], "msg": "已应用 1 项"}
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
                mock.patch(
                    "chudong_toolbox.modules.tweaks.registry_tweaks.apply_tweak_set",
                    return_value=ret,
                ), \
                mock.patch.object(self.lifecycle, "logger") as log:
            self.lifecycle.start_game_optimize_boot(lambda: {"game_optimize_on_boot": True})
            self._run_thread_body()
        text = " ".join(str(c.args) for c in log.warning.call_args_list)
        for tid in ("hags", "mpo"):
            self.assertIn(tid, text, f"跳过项 {tid} 没在日志里点名：{text[:200]}")


if __name__ == "__main__":
    unittest.main()
