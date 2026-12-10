# -*- coding: utf-8 -*-
"""面板入口切 F6 管线的判据（评审补丁随附）。

本文件属于**未合并的评审补丁** `docs/patches/2026-10-09-f6-panel-switch-power-services.patch`。
基线（未应用补丁）的面板仍直调 `unlock()` / `apply_group()`，所以本文件**必须随补丁一起进出**：
单独提交会让基线必红（测试 mock 的是 `run_*`，而基线调的是旧名）。

## 钉什么

1. **切换真的发生了**：两处入口的目标由旧名换成 F6 包装器 `run_*`；
2. **调用形状对**：`admin_ok=True`（面板上方已做过管理员门）、`confirm` 可调用且返回真
   （F6 的 `requires_confirm` 描述符在 `confirm=None` 时会**拒绝执行**，漏注入等于把面板弄失效）；
3. **没有连带改坏**：`_apply_group` 仍含 `_start_snapshot` + `format_contrast`
   （`tests/test_effect_contrast.py` 的钉子）、`_unlock_apply` 仍含 `panel_view`
   （`tests/test_power_panel_usecases.py` 的钉子）；
4. **network 没被顺手动**：`_master_optimize` 段不含 `run_network_registry_operation`
   —— 它的范围与 F6 操作不一致（8+1 步 vs 5 个注册表族），本补丁刻意不切。

判据全部**不实例化 Qt 控件**（本仓面板判据的既有形态：静态源码核对 + 假 self 捕获实参）。
"""
from __future__ import annotations

import inspect
import os
import sys
import types
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入


def _segment(module_file: str, fn: str) -> str:
    """取某个面板方法的源码段（到下一个 `    def ` 为止）。"""
    with open(module_file, encoding="utf-8") as fh:
        src = fh.read()
    return src.split(f"def {fn}")[1].split("\n    def ")[0]


POWER_PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "power", "panel.py")
SERVICES_PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "services", "panel.py")
NETWORK_PANEL = os.path.join(BASE, "chudong_toolbox", "modules", "network", "panel.py")


class TestStaticSwitch(unittest.TestCase):
    """静态核对：切换点、调用形状、未连带改坏。"""

    def test_power_target_switched_to_run_wrapper(self):
        seg = _segment(POWER_PANEL, "_unlock_apply")
        self.assertIn("run_unlock_operation", seg, "power 入口没切到 F6 包装器")
        self.assertNotIn("unlock_engine.unlock,", seg, "旧的直调 unlock 还在")

    def test_power_injects_admin_and_confirm(self):
        seg = _segment(POWER_PANEL, "_unlock_apply")
        self.assertIn("admin_ok=True", seg, "没注入 admin_ok（后台线程会二次检测管理员）")
        self.assertIn("confirm=lambda: True", seg,
                      "没注入 confirm —— requires_confirm 描述符在 confirm=None 时会拒绝执行")

    def test_services_target_switched_to_run_wrapper(self):
        seg = _segment(SERVICES_PANEL, "_apply_group")
        self.assertIn("run_group_operation", seg, "services 入口没切到 F6 包装器")
        self.assertNotIn("svc_backend.apply_group(", seg, "旧的直调 apply_group 还在")

    def test_services_injects_admin_and_confirm(self):
        seg = _segment(SERVICES_PANEL, "_apply_group")
        self.assertIn("admin_ok=True", seg)
        self.assertIn("confirm=lambda: True", seg)

    def test_services_keeps_contrast_snapshot(self):
        """不连带改坏：`test_effect_contrast.py` 钉这两个名字在 `_apply_group` 里。"""
        seg = _segment(SERVICES_PANEL, "_apply_group")
        self.assertIn("_start_snapshot", seg)
        self.assertIn("format_contrast", seg)

    def test_power_keeps_usecase_layer(self):
        """不连带改坏：`test_power_panel_usecases.py` 钉 `_unlock_apply` 走用例层。"""
        self.assertIn("panel_view", _segment(POWER_PANEL, "_unlock_apply"))

    def test_network_deliberately_untouched(self):
        """network 不在本补丁范围：`master_optimize` 是 8+1 步，F6 操作只覆盖 5 个注册表族。"""
        seg = _segment(NETWORK_PANEL, "_master_optimize")
        self.assertNotIn("run_network_registry_operation", seg,
                         "network 被切了 —— 会静默缩减功能范围，违背「默认行为不变」")


class TestCallShape(unittest.TestCase):
    """假 self + mock run_task：证明**实际传出去的实参**是对的（静态核对看不到这点）。"""

    def _fake_self(self):
        return types.SimpleNamespace(
            _status=types.SimpleNamespace(setText=lambda _t: None,
                                          setWordWrap=lambda _b: None),
            _begin_op=lambda: True,
            _end_op=lambda: None,
            _unlock_scan=lambda: None,
            _refresh_groups=lambda: None,
            _on_unlock_applied=lambda _r: None,
            _on_unlock_err=lambda _e: None,
        )

    def test_power_passes_admin_ok_and_confirm(self):
        from chudong_toolbox.modules.power import panel as mod

        captured = {}

        def fake_run_task(target, on_ok, *a, on_err=None, **kw):
            captured.update(target=target, kw=kw)
            return None

        with mock.patch.object(mod, "run_task", fake_run_task), \
                mock.patch.object(mod, "is_admin", lambda: True), \
                mock.patch.object(mod, "confirm", lambda *a, **k: True):
            mod.PowerPanel._unlock_apply(self._fake_self(), False)

        self.assertIs(captured["target"], mod.unlock_engine.run_unlock_operation,
                      "传给 run_task 的不是 F6 包装器")
        self.assertIs(captured["kw"].get("admin_ok"), True)
        self.assertTrue(callable(captured["kw"].get("confirm")))
        self.assertTrue(captured["kw"]["confirm"](), "confirm 注入的必须恒为真（已确认）")

    def test_services_passes_admin_ok_and_confirm(self):
        from chudong_toolbox.modules.services import panel as mod

        captured = {}

        def fake_run_task(target, on_ok, *a, on_err=None, **kw):
            captured["target"] = target
            return None

        with mock.patch.object(mod, "run_task", fake_run_task), \
                mock.patch.object(mod, "is_admin", lambda: True), \
                mock.patch.object(mod, "_start_snapshot", lambda: {}), \
                mock.patch.object(mod.svc_backend, "run_group_operation",
                                  lambda n, **kw: captured.update(backend_kw=kw)
                                  or {"ok": True, "msg": "x"}):
            mod.ServicesPanel._apply_group(self._fake_self(), "某组")
            # run_group_operation 在 work() 内部 —— 必须把捕获到的 target 真调一次，
            # 否则只证明"run_task 被调了"，没证明"走的是 run_*"。
            captured["target"]()

        self.assertIn("backend_kw", captured, "没走到 run_group_operation")
        self.assertIs(captured["backend_kw"].get("admin_ok"), True)
        self.assertTrue(captured["backend_kw"]["confirm"]())


if __name__ == "__main__":
    unittest.main(verbosity=2)
