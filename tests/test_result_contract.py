r"""P1 契约收口的回归：`core/result.py` 与 `TweakDef` 边界校验。

约定：本文件必须在任何 `chudong_toolbox` 导入**之前** `import _env_guard`。
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401


class TestResultShape(unittest.TestCase):
    def test_as_dict_is_compatible_with_legacy_shape(self):
        """UI 与调用方全靠 `r.get("ok")`，形状一变就是全站回归。"""
        from chudong_toolbox.core.result import Result

        d = Result(ok=True, msg="已应用").as_dict()
        self.assertIs(d["ok"], True)
        self.assertEqual(d["msg"], "已应用")
        self.assertIs(d["noop"], False, "noop 必须总是输出，缺它调用方就要退回猜文案")

    def test_extra_cannot_shadow_core_keys(self):
        from chudong_toolbox.core.result import Result, ResultError

        with self.assertRaises(ResultError):
            Result(ok=True, msg="x", extra={"ok": "false"}).as_dict()

    def test_failure_requires_message(self):
        from chudong_toolbox.core.result import Result, ResultError

        with self.assertRaises(ResultError):
            Result.failure("")
        r = Result.failure("写入被拒绝").as_dict()
        self.assertFalse(r["ok"])
        self.assertFalse(r["noop"], "真失败不得被标成 noop——那正是 ISS-058 的假成功")

    def test_skipped_is_not_a_failure(self):
        from chudong_toolbox.core.result import Result

        r = Result.skipped("未应用过，无需恢复").as_dict()
        self.assertFalse(r["ok"])
        self.assertTrue(r["noop"])

    def test_noop_result_is_not_counted_as_failed(self):
        """契约层的 noop 必须能被 `summarize_results` 正确分类（与 ISS-058 对齐）。"""
        from chudong_toolbox.core.result import Result
        from chudong_toolbox.modules.tweaks import restore_all as ra

        s = ra.summarize_results([
            ("甲", Result(ok=True, msg="已还原").as_dict()),
            ("乙", Result.skipped("无备份").as_dict()),
            ("丙", Result.failure("拒绝访问").as_dict()),
        ])
        self.assertEqual(s["failed"], ["丙"])
        self.assertEqual(s["noop"], ["乙"])
        self.assertFalse(s["ok"])


class TestCoerce(unittest.TestCase):
    def _c(self, v, src="t"):
        from chudong_toolbox.core.result import coerce_result

        return coerce_result(v, src)

    def test_plain_dict_passes_through_unchanged(self):
        self.assertEqual(self._c({"ok": True}), {"ok": True})

    def test_result_instance_is_flattened(self):
        from chudong_toolbox.core.result import Result

        self.assertEqual(self._c(Result(ok=True, msg="m")),
                         {"ok": True, "msg": "m", "noop": False})

    def test_none_is_rejected_with_source(self):
        from chudong_toolbox.core.result import ResultError

        with self.assertRaises(ResultError) as cm:
            self._c(None, src="tweak[audio.latency].apply")
        self.assertIn("tweak[audio.latency].apply", str(cm.exception),
                      "报错必须点名来源，否则 75 个定义里根本找不到是哪个")

    def test_missing_ok_is_rejected(self):
        from chudong_toolbox.core.result import ResultError

        with self.assertRaises(ResultError) as cm:
            self._c({"msg": "好了"}, src="s.read")
        self.assertIn("'ok'", str(cm.exception))

    def test_string_ok_is_rejected(self):
        """`ok="false"` 在真值判断下是 True —— 这是最典型的假成功来源。"""
        from chudong_toolbox.core.result import ResultError

        with self.assertRaises(ResultError) as cm:
            self._c({"ok": "false"}, src="s.apply")
        self.assertIn("bool", str(cm.exception))

    def test_non_string_msg_is_rejected(self):
        from chudong_toolbox.core.result import ResultError

        with self.assertRaises(ResultError):
            self._c({"ok": False, "msg": 500}, src="s.restore")

    def test_checked_keeps_function_identity(self):
        """`core/tweak_panel.py` 与日志靠函数名定位问题，包装把名字弄丢会更难查。"""
        from chudong_toolbox.core.result import checked

        def my_read():
            """doc."""
            return {"ok": True}

        w = checked(my_read, "s")
        self.assertEqual(w.__name__, "my_read")
        self.assertEqual(w.__doc__, "doc.")


class TestTweakDefBoundary(unittest.TestCase):
    def _def(self, read, apply_=None, restore=None):
        from chudong_toolbox.modules.tweaks.engine import TweakDef

        return TweakDef(
            id="probe.tweak", category="probe", name="探针", desc="", risk="低风险",
            check_admin=False, read=read,
            apply=apply_ or (lambda: {"ok": True}),
            restore=restore or (lambda: {"ok": True}))

    def test_bad_read_raises_with_tweak_id(self):
        from chudong_toolbox.core.result import ResultError

        t = self._def(lambda: None)
        with self.assertRaises(ResultError) as cm:
            t.read()
        self.assertIn("probe.tweak", str(cm.exception))
        self.assertIn(".read", str(cm.exception))

    def test_read_returning_state_only_is_accepted(self):
        """`read()` 是状态探针，返回 `{"state": ...}` 不带 `ok` 是**正确**的。

        我第一版把三种回调套同一个契约，`verify_feature_smoke` 在
        `tweak[mouse_accel].read` 上报"没有 ok 键"——错的是我的假设。
        这条回归就是防止再犯。
        """
        t = self._def(lambda: {"state": "已优化"})
        self.assertEqual(t.read(), {"state": "已优化"})

    def test_read_returning_empty_dict_is_rejected(self):
        """没有 state 也没有 ok ⇒ 卡片会静默显示「未知」，属于"没有反馈的失效"。"""
        from chudong_toolbox.core.result import ResultError

        t = self._def(lambda: {})
        with self.assertRaises(ResultError) as cm:
            t.read()
        self.assertIn("probe.tweak", str(cm.exception))

    def test_read_state_must_be_a_string(self):
        from chudong_toolbox.core.result import ResultError

        t = self._def(lambda: {"state": 3})
        with self.assertRaises(ResultError):
            t.read()

    def test_apply_still_requires_ok(self):
        """探针规则只放松给 read；apply/restore 仍是结果契约，缺 ok 必须炸。"""
        from chudong_toolbox.core.result import ResultError

        t = self._def(lambda: {"state": "x"}, apply_=lambda: {"msg": "好了"})
        with self.assertRaises(ResultError) as cm:
            t.apply()
        self.assertIn(".apply", str(cm.exception))

    def test_good_read_is_untouched(self):
        t = self._def(lambda: {"ok": True, "state": "已优化"})
        self.assertEqual(t.read(), {"ok": True, "state": "已优化"})

    def test_all_registered_defs_are_wrapped(self):
        """覆盖性检查：75 个真实定义**每一个**都被包到了。

        不去调用它们（read 会真读注册表），只验包装确实发生——
        包装没生效的话这套契约就是装饰。
        """
        from chudong_toolbox.modules.audio import engine as audio
        from chudong_toolbox.modules.desktop import engine as desktop
        from chudong_toolbox.modules.peripheral import engine as peripheral
        from chudong_toolbox.modules.privacy import engine as privacy
        from chudong_toolbox.modules.tasks import engine as tasks
        from chudong_toolbox.modules.tweaks import registry_tweaks

        groups = {
            "audio": audio.TWEAKS, "desktop": desktop.TWEAKS,
            "peripheral": peripheral.TWEAKS, "privacy": privacy.TWEAKS,
            "tasks": tasks.TWEAKS, "registry": registry_tweaks.REGISTRY_TWEAKS,
        }
        total = 0
        for gname, defs in groups.items():
            self.assertTrue(defs, f"{gname} 组为空，取错了注册表")
            for t in defs:
                with self.subTest(group=gname, tid=t.id):
                    for attr in ("read", "apply", "restore"):
                        fn = getattr(t, attr)
                        self.assertTrue(hasattr(fn, "__wrapped__"),
                                        f"{gname}/{t.id}.{attr} 没被契约包装 ⇒ 边界校验是装饰")
                total += 1
        self.assertGreaterEqual(total, 60,
                                f"只扫到 {total} 个 TweakDef，注册表取少了（门禁覆盖面问题）")
        print(f"\n  [覆盖] 已验 {total} 个 TweakDef 的三个回调全部包装")


class TestReWrappingResultDict(unittest.TestCase):
    """把一份结果 dict **再包一次** Result 的链路不得撞核心键。

    真实事故形状：`nvdrs.probe_compat()` 从手写 `{"ok": ...}` 改成
    `Result(...).as_dict()` 之后，`--gpu-compat` 里那句
    `extra = {k: v for k, v in r.items() if k != "ok"}` 只滤了 `ok`，
    而 `as_dict()` 总是额外产出 `msg`/`noop` ⇒ 这两个键被塞进 extra，
    `as_dict()` 按规矩抛 `ResultError`，命令 **rc=1 且零输出**。
    当时 899 条单测全绿 —— 因为没有任何一条走这条链路，而 `verify_cli` 走，
    是它抓的。⇒ 结论：**改了返回形状，必须重跑产物面/命令面，不能只看单测。**
    """

    def test_core_keys_cover_everything_as_dict_always_emits(self) -> None:
        """`CORE_KEYS` 漏一个，过滤方就会在下一个新增字段上再撞一次。"""
        from chudong_toolbox.core.result import CORE_KEYS, Result

        emitted = Result(ok=True, msg="m", extra={"x": 1}).as_dict()
        missing = {"ok", "msg", "noop"} - set(emitted)
        self.assertEqual(set(), missing, "as_dict 少产出了核心键，形状变了要显式说")
        self.assertEqual({"ok", "msg", "noop"}, set(CORE_KEYS))

    def test_rewrap_roundtrip_does_not_raise(self) -> None:
        from chudong_toolbox.core.result import CORE_KEYS, Result

        inner = Result(ok=False, msg="读不到", extra={"compatible": False}).as_dict()
        outer = Result(ok=bool(inner["ok"]), msg=inner["msg"],
                       extra={k: v for k, v in inner.items()
                              if k not in CORE_KEYS})
        out = outer.as_dict()
        self.assertIs(False, out["ok"])
        self.assertIs(False, out["compatible"], "附加键必须原样穿过")
        self.assertNotIn("compatible", CORE_KEYS)

    def test_gpu_compat_handler_filters_by_core_keys(self) -> None:
        """静态钉消费方**用的是那个集合**，而不是又写一遍 `!= "ok"`。

        ISS-156（源码已合入，尚未进产物）起，"用那个集合"有两种合法写法：直接引
        `CORE_KEYS`，或调用 `core.result.strip_core`（集合的实现从此只在那一处）。
        这一条从"必须出现 CORE_KEYS 这个名字"改成"CORE_KEYS 或 strip_core 二者之一" ——
        放宽的是形状，不是意图：直传 `extra=r` 仍然红（由
        `tests/test_core_keys_single_source.py` 的站点判据与端到端一起守着）。
        """
        import ast
        import inspect
        import pathlib

        from chudong_toolbox.core.framework import cli as cli_mod

        path = pathlib.Path(inspect.getfile(cli_mod))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        fn = next((n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == "_cmd_gpu_compat"),
                  None)
        self.assertIsNotNone(fn, "_cmd_gpu_compat 不在了，这条判据就没了射程")
        used = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        called = {n.func.id for n in ast.walk(fn)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertTrue("CORE_KEYS" in used or "strip_core" in called,
                        "再包 Result 必须按那个集合过滤：直接引 CORE_KEYS 或走 strip_core；"
                        "自己写 != \"ok\" 会撞上 msg/noop（ISS-070 的形状）")


if __name__ == "__main__":
    unittest.main()
