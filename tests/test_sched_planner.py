# -*- coding: utf-8 -*-
r"""只读门面 `modules/sched/planner.py` 与命令 `--sched-plan` 的判据（S6 第一步）。

这条命令是 S1/S2 那个纯计算层的**第一个产品调用者** —— 此前编译器只有单测在跑，
"算得对"与"用户拿得到"是两件事（ISS-172 记的就是这种中间态）。

判据按三条主轴排：

1. **零写入是结构事实，不是承诺**。门面整条路径不许出现任何写入 API —— 用 AST 扫调用名，
   并配**阳性对照**（喂一段真含写入的源码必须被点到）。运行时那一面也用打桩兜一遍：
   把 `presets.save_preset` / `engine._write_cpu_sets` 换成"一调就炸"的桩，
   `plan()` 必须照样跑完。
2. **不静默改变用户要的东西**。拼错的开关 ⇒ 拒，而不是"当成没勾"；给了 `--flags`
   又给预设名 ⇒ 拒，不猜优先级；`--max-cores` 不是整数 ⇒ 在 CLI 层拒，
   而门面对 `bool` / 负数分别抛 `TypeError` / `ValueError`（`True` 是 1、
   会静默变成"只要一个核"）。
3. **读侧口径只有一份**。预设的载入判定（同机 / 换机不可移植 / 自洽重放）
   **必须走 `presets.resolve()`**，门面里不许长第二份 —— 由一条"resolve 必须被调用到"的
   判据钉住；掩码必须来自 `core.cpu_mask`（全仓唯一实现），不许门面自己 `1 << n`。
"""
import ast
import os
import re
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401

from chudong_toolbox.core.framework import cli as cli_mod  # noqa: E402
from chudong_toolbox.modules.sched import compiler as C  # noqa: E402
from chudong_toolbox.modules.sched import engine as se  # noqa: E402
from chudong_toolbox.modules.sched import planner as P  # noqa: E402
from chudong_toolbox.modules.sched import presets as pr  # noqa: E402

PLANNER_PY = os.path.join(BASE, "chudong_toolbox", "modules", "sched", "planner.py")

#: 任何"会改动系统状态"的名字。写在这里而不是靠"看起来像写函数"的启发式：
#: 启发式会漏（`pr.set_rule` 不含 write/save 任何一个词，但它在写盘）。
WRITE_NAMES = {
    "save_preset", "delete_preset", "set_rule", "delete_rule", "migrate_to_intents",
    "apply", "apply_compiled", "pin_main_thread", "restore", "restore_thread",
    "save_json", "save_json_safe", "makedirs", "write_value", "delete_value",
    "write_selected_cpu_sets", "write_ideal_processor", "trim_working_sets",
}
WRITE_PREFIX = re.compile(r"^Set[A-Z]")


def _src(path=PLANNER_PY):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def write_hits(source: str) -> list[str]:
    """源码里所有"改动状态"的调用点。"""
    tree = ast.parse(source)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else (
            f.id if isinstance(f, ast.Name) else "")
        if name in WRITE_NAMES or WRITE_PREFIX.match(name or ""):
            hits.append(name)
    return hits


def _fake_threads(n=8, group=0):
    """合成拓扑：够 plan() 走完，且**不碰真机器**。"""
    out = []
    for i in range(n):
        out.append({"logical": i, "group": group, "core": i // 2,
                    "cpu_set_id": 256 + i, "efficiency": 0})
    return out


class TestZeroWriteSurface(unittest.TestCase):
    def test_门面源码里没有任何写入调用(self):
        self.assertEqual(write_hits(_src()), [],
                         "只读门面里出现了写入调用 —— 这条命令的定义就是零写入")

    def test_阳性对照_含写入的源码必须被点到(self):
        sample = ("k32.SetProcessAffinityMask(h, m)\n"
                  "pr.save_preset('x')\n"
                  "pr.set_rule('a.exe', 'p')\n"
                  "os.makedirs('/tmp/x')\n")
        got = write_hits(sample)
        self.assertEqual(sorted(got), sorted(
            ["SetProcessAffinityMask", "save_preset", "set_rule", "makedirs"]),
            f"检查器漏了东西：{got}")

    def test_反向对照_读取类名字不该被误报(self):
        self.assertEqual(write_hits("x = cpu_threads()\ny = list_presets()\n"
                                    "z = logicals_to_mask(n)\n"), [])

    def test_运行时也不许碰写入原语(self):
        """结构判据之外的第二道：真跑一遍，写入原语一被调用就炸。"""
        booms = {}
        for name in ("_write_cpu_sets", "_write_affinity", "_write_priority"):
            booms[name] = getattr(se, name)

        def _boom(*_a, **_kw):
            raise AssertionError("只读门面调了写入原语")

        with mock.patch.object(se, "cpu_threads", return_value=_fake_threads(8)), \
                mock.patch.object(se, "_write_cpu_sets", _boom), \
                mock.patch.object(se, "_write_affinity", _boom), \
                mock.patch.object(se, "_write_priority", _boom), \
                mock.patch.object(pr, "save_preset", _boom), \
                mock.patch.object(pr, "set_rule", _boom):
            got = P.plan(name="每物理核只留一个线程")
        self.assertTrue(got["ok"], got["msg"])
        del booms

    def test_门面不导入Qt与PySide6(self):
        tree = ast.parse(_src())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        self.assertFalse([n for n in names if "PySide6" in n or "Qt" in n],
                         f"无头命令行面被拖进了 Qt：{sorted(names)}")


class TestPlanBehaviour(unittest.TestCase):
    def setUp(self):
        self.threads = _fake_threads(8)
        patch = mock.patch.object(se, "cpu_threads", return_value=self.threads)
        patch.start()
        self.addCleanup(patch.stop)

    def test_内置意图给出偶数核与掩码(self):
        got = P.plan(name="每物理核只留一个线程")
        self.assertTrue(got["ok"], got["msg"])
        self.assertEqual(got["logicals"], [0, 2, 4, 6])
        self.assertEqual(got["mask"], 0b01010101)
        self.assertEqual(got["mask_hex"], "0x55")
        self.assertEqual(got["cpu_set_ids"], [256, 258, 260, 262])
        self.assertFalse(got["soft"])
        self.assertEqual(got["source"], "内置")

    def test_清单模式不碰任何进程(self):
        got = P.plan()
        self.assertTrue(got["ok"])
        self.assertEqual(got["source"], "清单")
        self.assertEqual([i["name"] for i in got["items"]][:len(P.BUILTIN_INTENTS)],
                         [it.name for it in P.BUILTIN_INTENTS])
        self.assertGreaterEqual(got["count"], len(P.BUILTIN_INTENTS))

    def test_临时开关路径(self):
        got = P.plan(flags_text="drop_smt_sibling")
        self.assertTrue(got["ok"], got["msg"])
        self.assertEqual(got["source"], "临时")
        self.assertEqual(got["flags"], ["drop_smt_sibling"])
        self.assertEqual(got["logicals"], [0, 2, 4, 6])

    def test_拼错的开关必须拒而不是当成没勾(self):
        got = P.plan(flags_text="drop_smt_sibiling")
        self.assertFalse(got["ok"])
        self.assertIn("drop_smt_sibiling", got["msg"])
        self.assertNotIn("logicals", got, "拒绝时不许还带着一份结果")

    def test_中文逗号与顿号也能拆(self):
        for text in ("drop_smt_sibling，avoid_lead_core", "drop_smt_sibling、avoid_lead_core",
                     "drop_smt_sibling avoid_lead_core"):
            got = P.plan(flags_text=text)
            self.assertTrue(got["ok"], (text, got["msg"]))
            self.assertEqual(got["logicals"], [2, 4, 6], f"{text} 应同时去掉 SMT 兄弟与首核")

    def test_同时给预设名与开关时拒绝二选一(self):
        got = P.plan(name="每物理核只留一个线程", flags_text="avoid_lead_core")
        self.assertFalse(got["ok"])
        self.assertIn("两件事", got["msg"])

    def test_不存在的名字要把两个池子都列出来(self):
        got = P.plan(name="没这个东西")
        self.assertFalse(got["ok"])
        self.assertIn("内置", got["msg"])
        self.assertIn("已存预设", got["msg"])

    def test_max_cores的类型与符号(self):
        with self.assertRaises(TypeError):
            P.plan(flags_text="drop_smt_sibling", max_cores=True)
        with self.assertRaises(ValueError):
            P.plan(flags_text="drop_smt_sibling", max_cores=-1)

    def test_上限真的削减集合(self):
        got = P.plan(flags_text="drop_smt_sibling", max_cores=2)
        self.assertTrue(got["ok"], got["msg"])
        self.assertEqual(got["logicals"], [0, 2])

    def test_软绑开关会被如实报出来(self):
        got = P.plan(flags_text="soft_cpuset")
        self.assertTrue(got["ok"], got["msg"])
        self.assertTrue(got["soft"], "编译产物说软绑、门面粉饰成硬掩码 = 读数与事实不符")

    def test_主线程要求只说不做(self):
        got = P.plan(flags_text="pin_main_thread")
        self.assertTrue(got["ok"], got["msg"])
        self.assertTrue(got["main_thread"])
        self.assertIn("不打开任何进程", got.get("note", ""))

    def test_掩码来自唯一实现而不是门面自己位移(self):
        src = _src()
        self.assertIn("logicals_to_mask", src)
        tree = ast.parse(src)
        shifts = [n for n in ast.walk(tree) if isinstance(n, ast.BinOp)
                  and isinstance(n.op, ast.LShift)]
        self.assertEqual(shifts, [], "门面里手写位移就是在抄第二份掩码口径（ISS-166 同族）")


class TestPresetPathIsSingleSource(unittest.TestCase):
    def test_预设必须走resolve那一份载入判定(self):
        """门面里不许长第二份"同机 / 换机不可移植 / 自洽重放"逻辑。"""
        calls = []

        def fake_resolve(name, threads):
            calls.append(name)
            return {"ok": True, "msg": "方案「p」可用（2 个核心）", "noop": False,
                    "extra": {"logicals": [1, 3], "priority": 1, "io": None,
                              "memory": None, "recompiled": False}}

        listed = [{"name": "p", "fp": {}, "logicals": [1, 3]}]
        with mock.patch.object(pr, "list_presets", return_value=listed), \
                mock.patch.object(pr, "resolve", side_effect=fake_resolve), \
                mock.patch.object(pr, "intent_of", return_value=None):
            got = P.plan(name="p")
        self.assertEqual(calls, ["p"], "预设没走 presets.resolve —— 门面自己又写了一份判定")
        self.assertTrue(got["ok"], got["msg"])
        self.assertEqual(got["logicals"], [1, 3])
        self.assertEqual(got["priority"], 1, "resolve 给的档位必须原样带出去")
        self.assertEqual(got["source"], "预设")

    def test_预设被拒时把拒绝理由原样带出而不是粉饰成可用(self):
        with mock.patch.object(pr, "list_presets", return_value=[{"name": "p"}]), \
                mock.patch.object(pr, "intent_of", return_value=None), \
                mock.patch.object(pr, "resolve", return_value={
                    "ok": False, "msg": "拒绝载入「p」：换机器了，这条钉的是编号",
                    "extra": {}}):
            got = P.plan(name="p")
        self.assertFalse(got["ok"])
        self.assertIn("钉的是编号", got["msg"])
        self.assertNotIn("logicals", got)

    def test_清单里预设要说明它有没有意图(self):
        entry = {"name": "p", "logicals": [0, 1]}
        with mock.patch.object(pr, "list_presets", return_value=[entry]), \
                mock.patch.object(pr, "intent_of", return_value=None):
            rows = P.available()
        mine = [r for r in rows if r["source"] == "预设"]
        self.assertEqual(len(mine), 1)
        self.assertFalse(mine[0]["has_intent"],
                         "没有意图的旧预设必须被标出来，否则清单上看着像可移植")


class TestResultShape(unittest.TestCase):
    def test_返回体是平铺的而不是嵌套extra(self):
        """CLI 的 `_result_of` 用 `strip_core`：payload 必须在顶层。

        嵌套会产出 `extra.extra` —— 同一个包在不同层被解释成两种形状（ISS-156 那一族），
        而且 `--json` 的消费方（脚本与 verify_cli 的解包检查）会拿到一个空壳。
        """
        with mock.patch.object(se, "cpu_threads", return_value=_fake_threads(8)):
            for kwargs in ({}, {"name": "每物理核只留一个线程"},
                           {"flags_text": "drop_smt_sibling"},
                           {"flags_text": "拼错"}):
                got = P.plan(**kwargs)
                self.assertNotIn("extra", got, f"{kwargs} 把 payload 嵌进了 extra")
        self.assertTrue(all(k in got for k in ("ok", "msg")), got)

    def test_CLI的_result_of能吃这份平铺结果(self):
        with mock.patch.object(se, "cpu_threads", return_value=_fake_threads(8)):
            got = P.plan(name="每物理核只留一个线程")
        res = cli_mod._result_of(got)
        self.assertTrue(res.ok)
        self.assertEqual(res.extra.get("mask_hex"), "0x55")
        self.assertNotIn("extra", res.extra)


class TestCLIWiring(unittest.TestCase):
    def test_命令在分派表与帮助文本里同时出现(self):
        self.assertIn("--sched-plan", cli_mod.CLI_COMMANDS)
        self.assertIn("--sched-plan", cli_mod._HELP)

    def test_hooks键已登记(self):
        from chudong_toolbox.modules import runtime_bindings as rb
        self.assertIn("cli.sched.planner", rb.BINDINGS)
        self.assertIs(rb.BINDINGS["cli.sched.planner"](), P,
                      "键指向的不是这个门面：门面改了名而接线没跟上")

    def test_max_cores非整数时CLI层拒绝(self):
        code = cli_mod._cmd_sched_plan(["--sched-plan", "--max-cores", "八"])
        self.assertEqual(code, 1, "参数错必须以失败退出，不能 0 然后打一行说明")

    def test_命令行跑通并打印依据(self):
        with mock.patch.object(se, "cpu_threads", return_value=_fake_threads(8)):
            code = cli_mod._cmd_sched_plan(["--sched-plan", "每物理核只留一个线程"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
