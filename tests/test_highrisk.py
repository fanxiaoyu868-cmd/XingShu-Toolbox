"""高风险逻辑回归测试（v1.2.31 新增）。

覆盖「改坏就回不去」的路径，**全部使用 mock / 临时目录，零真实系统写入**：

* **E1 备份失败必须阻断系统写入**：`tweaks/memory.apply`、`set_pool_limits`、
  `set_svc_split`、`gpu_registry.set_gpu_name`、`tasks/engine._task_apply`。
  约定来源：`core/backup_store` 文档字符串 —— 改系统前先写备份的应用层必须
  `hard_fail=True`，写失败抛错且**不得继续改系统**。
* **E1 禁用失败要回滚备份**：计划任务禁用失败时，不得留下"从未禁用却被记录"
  的备份条目（否则「恢复」会误启用）。
* **E2 崩溃残留系统代理**：`hypomux.has_proxy_backup` 语义 + 退出清理结构断言
  （残留必须走 `restore_system_proxy`，且该还原走 HKCU 不需管理员）。

运行：
    python tests/test_highrisk.py
    python -m unittest discover -s tests -p "test_*.py"
"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入（见该模块文档）

from chudong_toolbox.modules.network import hypomux  # noqa: E402
from chudong_toolbox.modules.tasks import engine as tasks_engine  # noqa: E402
from chudong_toolbox.modules.tweaks import memory  # noqa: E402


class TestMemoryBackupGate(unittest.TestCase):
    """E1：内存优化在备份写失败时绝不改注册表。"""

    def setUp(self):
        self._orig_backup = memory._BACKUP_DATA
        memory._BACKUP_DATA = {}
        self.addCleanup(self._restore_backup)

    def _restore_backup(self):
        memory._BACKUP_DATA = self._orig_backup

    def test_apply_aborts_when_backup_write_fails(self):
        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "get_total_ram_gb", return_value=16), \
             mock.patch.object(memory, "_load_backup"), \
             mock.patch.object(memory, "_save_backup", side_effect=OSError("disk full")), \
             mock.patch.object(memory, "winreg") as wreg:
            # 读现值阶段：模拟键存在且为常规 DWORD
            wreg.QueryValueEx.return_value = (0, 1)
            r = memory.apply("均衡")

        self.assertFalse(r["ok"])
        self.assertIn("备份写入失败", r["msg"])
        # 关键：备份失败后不得发生任何注册表写入
        wreg.SetValueEx.assert_not_called()

    def test_set_pool_limits_aborts_when_backup_write_fails(self):
        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "_load_extra_backup", return_value={}), \
             mock.patch.object(memory, "_read_opt", return_value=None), \
             mock.patch.object(memory, "_save_extra_backup", side_effect=OSError("readonly")), \
             mock.patch.object(memory, "_set_or_delete") as writer:
            r = memory.set_pool_limits(True)

        self.assertFalse(r["ok"])
        self.assertIn("备份写入失败", r["msg"])
        writer.assert_not_called()

    def test_set_svc_split_aborts_when_backup_write_fails(self):
        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "_load_extra_backup", return_value={}), \
             mock.patch.object(memory, "_read_opt", return_value=None), \
             mock.patch.object(memory, "_save_extra_backup", side_effect=OSError("readonly")), \
             mock.patch.object(memory, "_set_or_delete") as writer:
            r = memory.set_svc_split(True)

        self.assertFalse(r["ok"])
        self.assertIn("备份写入失败", r["msg"])
        writer.assert_not_called()

    def test_svc_split_restore_write_fail_keeps_backup(self):
        """ISS-026 同型：恢复写失败必须 ok=False 且保留备份，不得先 pop。"""
        store = {"svc": 123}

        def fake_save(bk, hard_fail=True):
            store.clear()
            store.update(bk)

        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "_load_extra_backup", return_value={"svc": 123}), \
             mock.patch.object(memory, "_set_or_delete", return_value=False), \
             mock.patch.object(memory, "_save_extra_backup", side_effect=fake_save):
            r = memory.set_svc_split(False)

        self.assertFalse(r["ok"])
        self.assertIn("失败", r["msg"])
        self.assertEqual(store.get("svc"), 123)

    def test_svc_split_restore_success_consumes_backup(self):
        store = {"svc": 123}

        def fake_save(bk, hard_fail=True):
            store.clear()
            store.update(bk)

        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "_load_extra_backup", return_value={"svc": 123}), \
             mock.patch.object(memory, "_set_or_delete", return_value=True), \
             mock.patch.object(memory, "_save_extra_backup", side_effect=fake_save):
            r = memory.set_svc_split(False)

        self.assertTrue(r["ok"])
        self.assertNotIn("svc", store)

    def test_restore_without_backup_is_noop(self):
        """无备份时「恢复」必须明确告知无需恢复，且不碰注册表。"""
        with mock.patch.object(memory, "is_admin", return_value=True), \
             mock.patch.object(memory, "_load_backup"), \
             mock.patch.object(memory, "winreg") as wreg:
            r = memory.restore()
        self.assertFalse(r["ok"])
        self.assertIn("无需恢复", r["msg"])
        wreg.SetValueEx.assert_not_called()


class TestTaskBackupOrder(unittest.TestCase):
    """E1：计划任务必须先落盘备份再禁用；禁用失败要回滚备份条目。"""

    TWEAK_ID = "tasks_app_experience"

    def _common_patches(self, save_backup):
        return [
            mock.patch.object(tasks_engine, "run_elevated_if_needed", return_value=None),
            mock.patch.object(tasks_engine, "_batch_states",
                              return_value={self.TWEAK_ID: "Ready"}),
            mock.patch.object(tasks_engine, "_load_backup", return_value={}),
            mock.patch.object(tasks_engine, "_save_backup", side_effect=save_backup),
        ]

    def test_backup_failure_prevents_disable(self):
        def _raise(*_a, **_k):
            raise OSError("disk full")

        patches = self._common_patches(_raise)
        with patches[0], patches[1], patches[2], patches[3], \
             mock.patch.object(tasks_engine, "_task_change") as changer:
            r = tasks_engine._task_apply(self.TWEAK_ID)

        self.assertFalse(r["ok"])
        self.assertIn("备份写入失败", r["msg"])
        changer.assert_not_called()  # 没备份 → 绝不能禁用系统任务

    def test_disable_failure_rolls_back_backup(self):
        saved: list = []

        def fake_save(data, **kwargs):
            saved.append(dict(data))
            return True

        patches = self._common_patches(fake_save)
        with patches[0], patches[1], patches[2], patches[3], \
             mock.patch.object(tasks_engine, "_task_change",
                               return_value={"ok": False, "msg": "拒绝访问"}):
            r = tasks_engine._task_apply(self.TWEAK_ID)

        self.assertFalse(r["ok"])
        # 第一次写入了备份（含该 id），第二次回滚后应不含该 id
        self.assertIn(self.TWEAK_ID, saved[0])
        self.assertNotIn(self.TWEAK_ID, saved[-1])


class TestVerdictWording(unittest.TestCase):
    """显示层统一：失败时不得再把「已禁用 X」原样拼给用户看。

    全仓有 76 处 `return {"ok": ok, "msg": "已…"}` 的形状（逐模块改属 F2 迁移），
    面板此前直接拼成「操作失败：已禁用 XX 服务」——结论对、措辞自相矛盾。
    """

    def setUp(self):
        from chudong_toolbox.core import tweak_panel

        self.tp = tweak_panel

    def test_success_wording_untouched(self):
        self.assertEqual(self.tp.verdict_text(True, "已禁用 Cortana"), "已禁用 Cortana")

    def test_failure_declaims_leading_claim(self):
        cases = {
            "已禁用 SensorDataService 服务，重启后完整生效":
                "操作失败：未能禁用 SensorDataService 服务，重启后完整生效",
            "已应用": "操作失败：未能应用",
            "成功清理临时文件": "操作失败：未能清理临时文件",
        }
        for src, want in cases.items():
            with self.subTest(msg=src):
                self.assertEqual(self.tp.verdict_text(False, src), want)

    def test_only_leading_claim_is_rewritten(self):
        """正文里后面的「已」不许被改：可能携带真实信息（如"已写 2 项；第 3 项失败"）。"""
        src = "已移除网络节流；已跳过 1 项"
        self.assertEqual(self.tp.verdict_text(False, src),
                         "操作失败：未能移除网络节流；已跳过 1 项")

    def test_honest_failure_msg_unchanged(self):
        """F2 生成的 msg 本就如实，不该被再加工（不叠「未能」）。"""
        src = "1 项失败，已回滚 2 项：C:写入函数返回假值"
        self.assertEqual(self.tp.verdict_text(False, src), f"操作失败：{src}")

    def test_bare_prefix_not_mangled(self):
        self.assertEqual(self.tp.verdict_text(False, "已"), "操作失败：已")
        self.assertEqual(self.tp.verdict_text(False, ""), "操作失败：")

    def test_verdict_never_uses_msg_to_decide_ok(self):
        """判定与文案解耦：同一句"已应用"，ok 决定结论，措辞只是跟着变。"""
        self.assertTrue(self.tp.verdict_text(True, "已应用").startswith("已应用"))
        self.assertTrue(self.tp.verdict_text(False, "已应用").startswith("操作失败"))


class TestHypomuxResidue(unittest.TestCase):
    """E2：崩溃残留（进程未运行但磁盘有备份）的检测与还原路径。"""

    def test_has_proxy_backup_semantics(self):
        with tempfile.TemporaryDirectory(prefix="jin_hypomux_") as tmp:
            path = os.path.join(tmp, "hypomux_proxy_backup.json")
            with mock.patch.object(hypomux, "_proxy_backup_path", return_value=path):
                self.assertFalse(hypomux.has_proxy_backup())   # 无文件 → False
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write('{"ProxyEnable": 1, "ProxyServer": "127.0.0.1:12345"}')
                self.assertTrue(hypomux.has_proxy_backup())    # 有备份 → True

    def test_exit_cleanup_handles_residue(self):
        """行为断言：退出清理必须在「未运行但存在备份」时调用还原。

        原先是对 `core/app.py::_cleanup_on_exit` 源码做 grep（结构断言）。v1.2.51+ 该
        逻辑迁入 `core/framework/lifecycle.py`（F4）后，改成**真跑分支**——比 grep 更强：
        grep 只要字样在就通过，回退成「只在 running 时清理」才是要防的事，而本用例
        直接断言"未运行 + 有备份 ⇒ 一定调了 restore_system_proxy"。
        """
        from chudong_toolbox.core.framework import lifecycle
        from chudong_toolbox.modules.network import hypomux

        class _Proxy:
            def __init__(self, running):
                self._running = running
                self.stopped = False

            def status(self):
                return {"running": self._running}

            def stop(self):
                self.stopped = True
                return {"msg": "stopped"}

        # 分支 1：未运行但有备份 → 必须还原（V1.2.30 及以前的盲区）
        proxy = _Proxy(running=False)
        with mock.patch.object(hypomux, "get_proxy", return_value=proxy), \
             mock.patch.object(hypomux, "has_proxy_backup", return_value=True), \
             mock.patch.object(hypomux, "restore_system_proxy",
                               return_value=True) as restore:
            line = lifecycle.restore_hypomux_proxy()
        restore.assert_called_once()
        self.assertIn("已还原崩溃残留的系统代理", line)

        # 分支 2：正在运行 → 走 stop()，不得再去"还原残留"
        proxy = _Proxy(running=True)
        with mock.patch.object(hypomux, "get_proxy", return_value=proxy), \
             mock.patch.object(hypomux, "has_proxy_backup", return_value=True), \
             mock.patch.object(hypomux, "restore_system_proxy") as restore:
            line = lifecycle.restore_hypomux_proxy()
        self.assertTrue(proxy.stopped)
        restore.assert_not_called()
        self.assertIn("hypomux ->", line)

    def test_gamesession_exit_order_and_guard(self):
        """顺序与口径：stop → wait_idle → 仅在游戏未运行时回切（ISS-022 + ISS-034）。

        顺序错了会让 restore 与进行中的 tick 并发写系统状态；把
        `only_if_game_not_running` 改成 False 则会在游戏运行中从托盘退出时把电源
        中途切回非游戏方案。两条都在这里钉死。
        """
        from chudong_toolbox.core.framework import lifecycle
        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.gamesession import watcher as wmod

        events = []

        class _W:
            def stop(self):
                events.append("stop")

            def wait_idle(self, timeout=None):
                events.append(f"wait_idle:{timeout}")

        with mock.patch.object(wmod, "get_shared_watcher", return_value=_W()), \
             mock.patch.object(
                 gs, "restore_all_sessions",
                 side_effect=lambda **kw: (events.append(kw),
                                           {"details": [1], "msg": "m"})[1]):
            line = lifecycle.restore_game_sessions()

        self.assertEqual(events[0], "stop")
        self.assertTrue(str(events[1]).startswith("wait_idle:"),
                        f"stop 之后必须等待在途 tick 结束，实际顺序：{events}")
        self.assertEqual(events[2], {"only_if_game_not_running": True},
                         "不得无条件回切：游戏运行中退出会打断正在进行的游戏优化")
        self.assertIn("gamesession ->", line)

    def test_slot_still_delegates_to_lifecycle(self):
        """接线不断：`MainWindow._cleanup_on_exit` 必须真的调用统一回切入口，
        并且**必须把托盘那个一次性标志递下去**。

        v1.2.74 改口径：整段从「grep 源码文字」换成 AST 判据。旧写法只断言
        `lifecycle.restore_runtime_state()` 这个**带空括号**的字面串，参数一丢它
        就红 —— 但也只红在文字上；而「调用了入口却没把 restore_sched 传下去」
        这种**真会坏掉托盘菜单**的形状，旧断言反而看不见（入口调用变成
        `restore_runtime_state(restore_sched=None)` 时它当场假红，我据此发现口径得改）。
        现在断的是：入口恰好调一次、带 `restore_sched` 关键字、值取自那个旗。
        """
        app_path = os.path.join(BASE, "chudong_toolbox", "core", "app.py")
        with open(app_path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        slots = [n for n in ast.walk(tree)
                 if isinstance(n, ast.FunctionDef) and n.name == "_cleanup_on_exit"]
        self.assertEqual(len(slots), 1, "退出槽应且仅应有一处定义")
        calls = [n for n in ast.walk(slots[0])
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "restore_runtime_state"]
        self.assertEqual(len(calls), 1, "统一回切入口必须被调用恰好一次")
        self.assertIn("restore_sched", {k.arg for k in calls[0].keywords},
                      "托盘的一次性标志没递进统一回切入口 ⇒「退出并恢复调度状态」"
                      "会退化成第二个「退出程序」")
        self.assertIn("_exit_restore_sched", ast.dump(calls[0]),
                      "restore_sched 的值必须来自那个旗，不能写死")
        # 幂等保护不能被拆掉（多条退出路径：closeEvent→quit / 托盘 quit）
        self.assertIn("_exit_cleaned", ast.dump(slots[0]))

    def test_restore_all_non_admin_still_restores_proxy(self):
        """E2：非管理员整包恢复时，仍须先尝试用户级（HKCU）代理还原。"""
        from chudong_toolbox.modules.tweaks import restore_all as ra

        fake = {"ok": True, "msg": "已按残留备份还原系统代理"}
        with mock.patch.object(ra, "is_admin", return_value=False), \
             mock.patch.object(ra, "_restore_hypomux", return_value=fake) as restorer:
            r = ra.restore_all()

        restorer.assert_called_once()
        self.assertTrue(r["details"])
        self.assertEqual(r["details"][0][0], "多网卡代理")

    def test_restore_all_calls_sessions_not_running_only(self):
        """一键恢复须先按 ISS-034 口径回切 gamesession（游戏中跳过）。

        power_before / network_before 属本工具改动；此前一键恢复只提示
        「电源计划无记录」而不回收 gamesession 记录，残留游戏电源方案。
        结构断言：实现不得回退为 only_if_game_not_running=False（游戏中会
        打断优化）或完全漏调。
        """
        from chudong_toolbox.modules.tweaks import restore_all as ra

        path = os.path.join(BASE, "chudong_toolbox", "modules", "tweaks", "restore_all.py")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("restore_all_sessions", src)
        self.assertIn("only_if_game_not_running=True", src)
        # 供后续 grep 定位：list_restore_items 同步暴露「游戏会话」
        self.assertIn("游戏会话", src)


class TestDrsPersistedVerdict(unittest.TestCase):
    """DRS 写入「会话内成功但未落盘」不得被报成成功（v1.2.32 修复）。

    背景：`NvAPI_DRS_SaveSettings` 被驱动拒绝（-175）时会话销毁、内存改动
    全部丢弃；而 `applied` / `deleted` 只是**会话内**计数。历史实现里
    `champion/panel.py` 只看 `applied` 就返回 `ok=True`，并用中文错误串匹配
    判断保存失败——用户看到「已应用 K 模型」，实际毫无效果。
    """

    def test_is_persisted_only_true_when_saved(self):
        from chudong_toolbox.modules.gpu import nvdrs

        # 会话内写入成功但保存被拒 —— 唯一正确判定是「未持久化」
        self.assertFalse(nvdrs.is_persisted(
            {"ok": False, "applied": 14, "saved": False, "save_status": -175}
        ))
        self.assertTrue(nvdrs.is_persisted(
            {"ok": True, "applied": 14, "saved": True, "save_status": 0}
        ))
        # 缺字段（旧返回结构）一律按未落盘处理，避免默认成功
        self.assertFalse(nvdrs.is_persisted({"ok": True, "applied": 3}))
        # ISS-007：applied==0 时即使 saved=True 也不得视为成功
        self.assertFalse(nvdrs.is_persisted(
            {"ok": True, "applied": 0, "saved": True, "save_status": 0}
        ))

    def test_k_model_apply_reports_failure_when_not_persisted(self):
        """保存被驱动拒绝时，K 模型应用必须返回 ok=False。"""
        try:
            from chudong_toolbox.modules.champion import panel as champion_panel
        except ImportError:  # pragma: no cover - 无 PySide6 环境跳过
            self.skipTest("PySide6 不可用")

        from chudong_toolbox.modules.gpu import nvdrs

        blocked = {
            "ok": False,
            "msg": "会话内写入 14/14 项到「Delta Force」，但保存到驱动数据库被拒绝。",
            "applied": 14,
            "saved": False,
            "save_status": -175,
            "snapshot": "",
            "errors": ["保存驱动设置失败：拒绝访问 (NVAPI_ACCESS_DENIED)"],
        }
        with mock.patch.object(nvdrs, "available", return_value=(True, "")), \
             mock.patch.object(nvdrs, "apply_settings", return_value=blocked):
            # _do_apply_k_model 不触碰任何控件，可用哑 self 直接调用
            r = champion_panel.ChampionPanel._do_apply_k_model(object())

        self.assertFalse(r["ok"], "未落盘却报成功＝用户被误导")
        self.assertIn("未生效", r["msg"])


class TestAiLockStale(unittest.TestCase):
    """ISS-002/003：run 锁过期判定与 cmd_run 不抢他人锁。"""

    def test_run_lock_stale_when_pid_dead(self):
        import importlib.util
        from datetime import datetime, timedelta
        from unittest import mock

        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        path = os.path.join(root, "tools", "ai_lock.py")
        spec = importlib.util.spec_from_file_location("ai_lock_ut", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        info = {
            "ai": "Other",
            "pid": 999999,
            "since": (datetime.now() - timedelta(seconds=10)).isoformat(timespec="seconds"),
            "mode": "run",
            "why": "test",
        }
        with mock.patch.object(mod, "pid_alive", return_value=False):
            self.assertTrue(mod.is_stale(info, mod.RUN_TTL))
        with mock.patch.object(mod, "pid_alive", return_value=True):
            # 存活且未超 RUN_TTL → 不过期
            self.assertFalse(mod.is_stale(info, mod.RUN_TTL))

    def test_cmd_run_refuses_other_lock(self):
        import importlib.util
        from datetime import datetime
        from unittest import mock

        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        path = os.path.join(root, "tools", "ai_lock.py")
        spec = importlib.util.spec_from_file_location("ai_lock_ut2", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        other = {
            "ai": "agent-a",
            "pid": os.getpid(),
            "since": datetime.now().isoformat(timespec="seconds"),
            "mode": "run",
            "why": "busy",
        }
        with mock.patch.object(mod, "read_lock", return_value=other), \
             mock.patch.object(mod, "pid_alive", return_value=True), \
             mock.patch.object(mod, "write_lock") as w:
            rc = mod.cmd_run("agent-b", "test", mod.RUN_TTL, ["git", "status"])
        self.assertEqual(rc, mod.EXIT_LOCKED)
        w.assert_not_called()


class TestBuildFilterSafety(unittest.TestCase):
    """ISS-011：黑名单不得误删核心 Qt 组件（v1.2.30 白名单崩溃教训）。"""

    def test_qt_drop_excludes_core_widgets(self):
        # 从 build.spec 提取 _QT_DROP 逻辑的安全断言：核心 DLL 名不得出现在 DROP
        # ISS-024：必须 with 打开，否则句柄泄漏并在 -W default 下刷 ResourceWarning
        with open(
            os.path.join(os.path.dirname(__file__), "..", "build.spec"),
            encoding="utf-8",
        ) as fh:
            spec = fh.read()
        self.assertIn("_QT_DROP", spec)
        self.assertIn("_filter_datas", spec)
        for keep in ("qt6core", "qt6gui", "qt6widgets", "qt6svg"):
            self.assertNotIn(f'"{keep}"', spec.split("_QT_DROP")[1].split(")")[0])
        # 渲染兜底不得进黑名单（v1.2.31 教训）
        drop_body = spec.split("_QT_DROP")[1].split(")")[0]
        self.assertNotIn("opengl32sw", drop_body)
        self.assertNotIn("d3dcompiler", drop_body)

    def test_build_py_documents_fixed_temp_paths(self):
        # ISS-011：build.py 应使用文档约定的固定 TEMP 路径（或 JIN_BUILD_RANDOM_TMP 开关）
        with open(
            os.path.join(os.path.dirname(__file__), "..", "tools", "build.py"),
            encoding="utf-8",
        ) as fh:
            text = fh.read()
        self.assertIn("pp_work", text)
        self.assertIn("JIN_BUILD_RANDOM_TMP", text)


class TestRestoreIdempotentSafety(unittest.TestCase):
    """ISS-001 收尾：幂等脚本默认 dry-run，不得进 --all 的 LIVE 名单误销备份。"""

    def test_idempotent_in_safe_not_live(self):
        import run_all as ra

        self.assertIn("verify_restore_all_idempotent.py", ra.SAFE_VERIFIES)
        self.assertNotIn("verify_restore_all_idempotent.py", ra.LIVE_SCRIPTS)
        self.assertNotIn("verify_restore_all_idempotent.py", ra.STATE_CHANGING_SCRIPTS)

    def test_idempotent_script_defaults_to_dry_run(self):
        path = os.path.join(os.path.dirname(__file__), "verify_restore_all_idempotent.py")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("JIN_ALLOW_RESTORE_ALL", text)
        self.assertIn("list_restore_items", text)
        self.assertIn("def _dry_run", text)
        # 默认入口不得无条件 restore_all
        self.assertIn("def main", text)
        self.assertIn("allow", text)


class TestNetworkBackupHooks(unittest.TestCase):
    """ISS-008：网络 tweak 启用路径应调用备份钩子。"""

    def test_optimizer_has_backup_helpers(self):
        from chudong_toolbox.modules.network import optimizer

        self.assertTrue(hasattr(optimizer, "_backup_registry_value"))
        self.assertTrue(hasattr(optimizer, "_restore_net_value"))
        self.assertTrue(hasattr(optimizer, "_NET_BACKUP_PATH"))

class TestRestoreAllNoopField(unittest.TestCase):
    """ISS-058：`noop` 必须是显式字段，不得靠中文子串猜。

    用例刻意让**字段与消息文本互相矛盾**——旧实现只看文本，必然答错。
    另：本类**不调 `restore_all()`**（它没有 dry-run，会真去改系统），
    汇总逻辑抽成纯函数 `summarize_results()` 后单独测——与 ISS-055 把状态文案
    抽成 `adl_state_text()` 是同一个手法。
    """

    def _noop(self, r):
        from chudong_toolbox.modules.tweaks import restore_all as ra

        return ra._noop(r)

    def test_field_false_beats_noop_sounding_text(self):
        """字段说"不是 noop"、消息里有"未找到" ⇒ 必须算真失败。"""
        self.assertFalse(
            self._noop({"ok": False, "noop": False, "msg": "未找到 backup.json，恢复中止"}),
            "字段被消息文本盖掉了 ⇒ 真失败会被判成无需恢复")

    def test_field_true_beats_failure_sounding_text(self):
        """字段说是 noop、消息含「拒绝」⇒ 必须算无需恢复。"""
        self.assertTrue(self._noop(
            {"ok": False, "noop": True, "msg": "写入被拒绝：本工具未改动过该项"}))

    def test_missing_field_falls_back_but_warns(self):
        """过渡期兼容：缺字段仍可退回消息匹配，但必须留一条可追的告警。"""
        import logging

        from chudong_toolbox.modules.tweaks import restore_all as ra

        with self.assertLogs(ra.logger.name, level=logging.WARNING) as cap:
            got = self._noop({"ok": False, "msg": "未找到备份"})
        self.assertTrue(got, "无字段 + noop 语义文本仍应算 noop，别把旧语义一刀切掉")
        self.assertTrue(any("noop" in m for m in cap.output),
                        "靠猜就必须告警点名，否则新项永远不补字段")

    def test_summarize_counts_noop_separately_from_failed(self):
        from chudong_toolbox.modules.tweaks import restore_all as ra

        results = [
            ("甲", {"ok": True, "msg": "已还原"}),
            ("乙", {"ok": False, "noop": True, "msg": "没有找到本工具创建的备份"}),
            ("丙", {"ok": False, "noop": False, "msg": "未找到 backup.json，恢复中止"}),
        ]
        s = ra.summarize_results(results)
        self.assertIn("丙", s["failed"], "真失败必须进 failed")
        self.assertIn("乙", s["noop"], "无备份可还原应记 noop，而不是混进 failed 或 ok")
        self.assertNotIn("乙", s["failed"])
        self.assertFalse(s["ok"], "有真失败时整包不得报 ok")

    def test_summarize_all_noop_is_not_a_failure(self):
        from chudong_toolbox.modules.tweaks import restore_all as ra

        s = ra.summarize_results([
            ("电源计划", {"ok": False, "noop": True, "msg": "未记录原始激活项"}),
            ("网络适配器", {"ok": False, "noop": True, "msg": "无全局应用记录"}),
        ])
        self.assertTrue(s["ok"], "没动过系统的整包不该报失败")
        self.assertEqual(sorted(s["noop"]), ["电源计划", "网络适配器"])

    def test_noop_is_never_used_to_rewrite_a_result(self):
        """反洗钱（AST 级）：`_noop()` 只能参与**计数**，不得出现在"改写结论"的分支里。

        刻意不用字符串匹配：`elif _noop(r): noop_count += 1` 是合法计数（AugAssign），
        而 `if _noop(wr): wr = {"ok": True, ...}` 是伪造结论（Assign）。
        两者文本形状几乎一样，只有 AST 能区分——用子串判它，本身就是在犯被测的错。
        """
        import ast

        path = os.path.join(BASE, "chudong_toolbox", "modules", "tweaks", "restore_all.py")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)

        def calls_noop(node):
            return (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name) and node.func.id == "_noop")

        laundered = []
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and calls_noop(node.test):
                for sub in node.body:
                    if isinstance(sub, ast.Assign):
                        names = [getattr(t, "id", "?") for t in sub.targets]
                        laundered.append(f"line {node.lineno}: {names}")
        self.assertFalse(
            laundered,
            f"_noop 分支里出现赋值 ⇒ 用消息猜测在生产成功：{laundered}")
        self.assertIn('results.append(("Windows 更新", windows_update.restore_original()))',
                      src, "透传被拆掉了")
        self.assertIn('results.append(("Windows 更新", windows_update.restore_original()))',
                      src, "透传被拆掉了")
class TestRegStateHonesty(unittest.TestCase):
    """ISS-059：读不到 ≠ 系统默认。

    真正的谎在 `core/registry.py:29-30` —— `read_value()` 把**所有 OSError**
    一律吞成 default，于是 PermissionError（HKLM 权限不足）与"这个值不存在"
    在它返回的那一刻就无法区分，`reg_state()` 里的 `except Exception` 根本不会触发。
    所以修复必须落在 registry 层新增可区分三态的入口，而不是只改上层文案。
    """

    def test_probe_distinguishes_missing_from_denied(self):
        import errno
        from unittest import mock

        from chudong_toolbox.core import registry as R

        nf = OSError()
        nf.winerror = 2          # ERROR_FILE_NOT_FOUND（值不存在）
        dn = PermissionError()
        dn.winerror = 5          # ERROR_ACCESS_DENIED
        with mock.patch.object(R.winreg, "OpenKey", side_effect=nf):
            st, val = R.probe_value(0, r"SOFTWARE\x", "v")
        self.assertEqual(st, "missing", f"值不存在必须判为 missing，实际 {st}")
        self.assertIsNone(val)
        with mock.patch.object(R.winreg, "OpenKey", side_effect=dn):
            st2, val2 = R.probe_value(0, r"SOFTWARE\x", "v")
        self.assertEqual(st2, "error", f"权限不足不得与'不存在'同码，实际 {st2}")
        self.assertIsNone(val2)
        self.assertNotEqual(st, st2, "三态里两态合并了 ⇒ 谎还在")

    def test_probe_ok_returns_value(self):
        from unittest import mock

        from chudong_toolbox.core import registry as R

        h = mock.MagicMock()
        h.__enter__.return_value = h
        with mock.patch.object(R.winreg, "OpenKey", return_value=h), \
             mock.patch.object(R.winreg, "QueryValueEx", return_value=("1", 1)):
            st, val = R.probe_value(0, r"SOFTWARE\x", "v")
        self.assertEqual(st, "ok")
        self.assertEqual(val, "1")

    def test_read_value_semantics_unchanged(self):
        """31 处老调用者依赖"读不到就返回 default"，本次不得改它的行为。"""
        from unittest import mock

        from chudong_toolbox.core import registry as R

        dn = PermissionError()
        dn.winerror = 5
        with mock.patch.object(R.winreg, "OpenKey", side_effect=dn):
            self.assertEqual(R.read_value(0, r"SOFTWARE\x", "v", "fallback"), "fallback")

    def test_reg_state_denied_is_not_system_default(self):
        from unittest import mock

        from chudong_toolbox.core import tweaks_kit as T

        with mock.patch.object(T, "probe_value",
                               return_value=("error", None)):
            got = T.reg_state(0, r"SOFTWARE\x", "v", "1")
        self.assertNotIn("系统默认", got,
                         f"权限错误被渲染成'你还没优化'：{got!r}")
        self.assertTrue(got, "不得返回空串")

    def test_reg_state_missing_still_system_default(self):
        from unittest import mock

        from chudong_toolbox.core import tweaks_kit as T

        with mock.patch.object(T, "probe_value", return_value=("missing", None)):
            got = T.reg_state(0, r"SOFTWARE\x", "v", "1")
        self.assertEqual(got, "系统默认", "值真的不存在时，原文案是对的")

    def test_reg_state_optimized_vs_custom(self):
        from unittest import mock

        from chudong_toolbox.core import tweaks_kit as T

        with mock.patch.object(T, "probe_value", return_value=("ok", "1")):
            self.assertEqual(T.reg_state(0, r"SOFTWARE\x", "v", "1"), "已优化")
        with mock.patch.object(T, "probe_value", return_value=("ok", "9")):
            self.assertEqual(T.reg_state(0, r"SOFTWARE\x", "v", "1"), "已自定义")
class TestDefenderGuard(unittest.TestCase):
    """P0-5：Defender 相关操作「保留但加护栏」（2026-10-02 用户拍板）。

    护栏的价值全在**默认关**与**关着就不碰系统**这两点上，所以这里测的不是
    "返回了什么文案"，而是 `_ps` / 清理目标列表这些**真实副作用入口有没有被触到**。
    """

    def _st(self):
        from chudong_toolbox.modules.tweaks import system_tools as st

        return st

    def test_guard_blocks_before_any_subprocess(self):
        from unittest import mock

        st = self._st()
        with mock.patch.object(st, "defender_guard_off", return_value=True), \
             mock.patch.object(st, "_ps") as ps:
            r = st.defender_set_pause(True)
        ps.assert_not_called()
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("noop"), "被护栏拦下不是失败，也不该冒充成功")
        self.assertIn("设置", r["msg"], "必须给出可行动的开启路径，不能只说禁止")

    def test_guard_allows_when_enabled(self):
        from unittest import mock

        st = self._st()
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(st, "defender_guard_off", return_value=False), \
             mock.patch.object(st, "_ps", return_value=done) as ps:
            r = st.defender_set_pause(True)
        ps.assert_called_once()
        self.assertTrue(r["ok"])
        self.assertIn("Set-MpPreference", ps.call_args[0][0])

    def test_config_read_failure_fails_closed(self):
        """读不到配置时必须按"禁止"处理 —— 默认放行等于没有护栏。"""
        from unittest import mock

        st = self._st()
        with mock.patch("chudong_toolbox.core.config.get", side_effect=RuntimeError("boom")):
            self.assertTrue(st.defender_guard_off(), "配置异常时放行了 ⇒ 护栏是假的")

    def test_key_is_actually_read(self):
        """ISS-050 的教训：不许再出现"有默认值、无读取点"的撒谎键。"""
        import re
        from pathlib import Path

        from chudong_toolbox.core import config as C

        self.assertIn("advanced_defender", C._default_config())
        root = Path(C.__file__).resolve().parent.parent
        readers = []
        for p in root.rglob("*.py"):
            if "tests" in p.parts or p.name == "config.py":
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            if re.search(r"advanced_defender|defender_guard_off", txt):
                readers.append(str(p.relative_to(root)))
        self.assertGreaterEqual(len(readers), 3,
                                f"开关只剩默认值就是死键，读取点：{readers}")

    def test_scanner_hides_defender_target_when_guarded(self):
        from unittest import mock

        from chudong_toolbox.modules.cleanup import scanner as S

        with mock.patch("chudong_toolbox.modules.tweaks.system_tools.defender_guard_off",
                        return_value=True):
            ids = [t["id"] for t in S._candidate_targets()]
        self.assertNotIn("defender_quar", ids, "护栏关闭时连「扫给你看」都不该有")

        with mock.patch("chudong_toolbox.modules.tweaks.system_tools.defender_guard_off",
                        return_value=False):
            ids2 = [t["id"] for t in S._candidate_targets()]
        self.assertIn("defender_quar", ids2, "显式开启后必须真的能用，护栏不是删除功能")

class TestPowerPlanOriginalSnapshot(unittest.TestCase):
    """B1 / ISS-063：改激活方案前必须留下"改动前是哪个"，且恢复侧不许说谎。

    全 mock，**不执行任何真实 powercfg**：`_run` / `get_active_guid` / `list_schemes`
    全部打桩，备份文件指向临时目录。
    """

    GUID_A = "a1a1a1a1-1111-1111-1111-111111111111"   # 用户原本的方案
    GUID_B = "b2b2b2b2-2222-2222-2222-222222222222"   # 工具要切去的方案

    def setUp(self):
        from chudong_toolbox.modules.power import powercfg as pc
        self.pc = pc
        self._tmp = tempfile.TemporaryDirectory(prefix="jin_powerplan_")
        self.path = os.path.join(self._tmp.name, "power_plan_backup.json")
        self._p = mock.patch.object(pc, "ACTIVE_BACKUP_PATH", self.path)
        self._p.start()
        self.addCleanup(self._p.stop)
        self.addCleanup(self._tmp.cleanup)

    # ---------- 记录侧 ----------

    def test_first_write_wins(self):
        """首写为准：第二次改动不得把用户原值覆盖成"工具改出来的值"。"""
        pc = self.pc
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_A), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": True}]):
            self.assertEqual(pc.record_active_before(), self.GUID_A)
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_B, "name": "卓越性能",
                                              "active": True}]):
            self.assertEqual(pc.record_active_before(), self.GUID_A)  # 仍返回旧值
        self.assertTrue(pc.has_active_record())
        from chudong_toolbox.core.backup_store import load_backup
        data = load_backup(self.path)
        self.assertEqual(data["original_active_guid"], self.GUID_A)
        self.assertEqual(data["original_active_name"], "平衡")

    def test_unreadable_current_records_nothing(self):
        """读不到当前方案 ⇒ 什么都不记（不能凭空造一个"原值"）。"""
        pc = self.pc
        with mock.patch.object(pc, "get_active_guid", return_value=None):
            self.assertIsNone(pc.record_active_before())
        self.assertFalse(pc.has_active_record())
        self.assertFalse(os.path.exists(self.path))

    def test_backup_write_failure_refuses_the_switch(self):
        """E1：已知原值但备份写不进 ⇒ **拒绝**改系统，且一条 powercfg 都不发。"""
        pc = self.pc
        run = mock.Mock()
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_A), \
             mock.patch.object(pc, "list_schemes", return_value=[]), \
             mock.patch.object(pc, "save_backup", side_effect=OSError("read-only")), \
             mock.patch.object(pc, "_run", run):
            self.assertFalse(pc.set_active(self.GUID_B))
        run.assert_not_called()

    def test_unreadable_current_still_allows_the_switch(self):
        """"读不到"≠"备份失败"：这里拒会把 gamesession / scenes 的在功能停摆。

        记不到就没有全局快照 ⇒ 恢复侧必须如实报「无记录」，这条由
        :meth:`test_restore_without_record_is_honest_noop` 钉住。
        """
        pc = self.pc
        run = mock.Mock(return_value=mock.Mock(returncode=0))
        with mock.patch.object(pc, "get_active_guid", return_value=None), \
             mock.patch.object(pc, "_run", run):
            self.assertTrue(pc.set_active(self.GUID_B))
        run.assert_called_once()
        self.assertFalse(pc.has_active_record())

    # ---------- 恢复侧 ----------

    def _seed(self, guid, name="平衡"):
        from chudong_toolbox.core.backup_store import save_backup
        save_backup(self.path, {"original_active_guid": guid,
                                "original_active_name": name})

    def test_restore_without_record_is_honest_noop(self):
        r = self.pc.restore_recorded_active()
        self.assertTrue(r["ok"])
        self.assertTrue(r["noop"], "没记录不是失败，但必须是显式 noop，不许冒充已恢复")

    def test_restore_skips_and_consumes_when_already_there(self):
        """已经在原方案上就别再写一次系统；记录清掉，语义是 noop。"""
        pc = self.pc
        self._seed(self.GUID_A)
        run = mock.Mock()
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_A.upper()), \
             mock.patch.object(pc, "_run", run):
            r = pc.restore_recorded_active()
        self.assertTrue(r["noop"])
        run.assert_not_called()
        self.assertFalse(pc.has_active_record())

    def test_restore_success_consumes_record_and_does_not_re_record(self):
        """恢复走的必须是 record_original=False。

        否则会把"刚恢复到的值"当成新的原值写回去 ⇒ 自己的产物冒充历史事实，
        下一次一键恢复就永远回不到用户真正的原始方案。
        """
        pc = self.pc
        self._seed(self.GUID_A)
        seen = {}

        def fake_set_active_reason(guid, *, record_original=True):
            seen["guid"] = guid
            seen["record_original"] = record_original
            return True, ""

        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": False}]), \
             mock.patch.object(pc, "set_active_reason",
                               side_effect=fake_set_active_reason):
            r = pc.restore_recorded_active()
        self.assertTrue(r["ok"])
        self.assertFalse(r["noop"])
        self.assertEqual(seen["guid"], self.GUID_A)
        self.assertFalse(seen["record_original"], "恢复路径不得再记一次原值")
        self.assertFalse(pc.has_active_record())

    def test_restore_failure_keeps_record_for_retry(self):
        """切失败（权限不足/方案被删）必须**保留记录**，否则唯一那条恢复路径用掉了。"""
        pc = self.pc
        self._seed(self.GUID_A)
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": False}]), \
             mock.patch.object(pc, "set_active_reason",
                               return_value=(False, "模拟：策略或权限拒绝")):
            r = pc.restore_recorded_active()
        self.assertFalse(r["ok"])
        self.assertFalse(r["noop"])
        self.assertTrue(pc.has_active_record())
        self.assertIn("模拟：策略或权限拒绝", r["msg"],
                      "失败原因必须原样带出，不许再猜成「权限不足或方案已被删除」")

    def test_activation_failure_reason_is_not_dropped(self):
        """ISS-074：激活失败时 powercfg 的原文必须进 msg，且"无原因"要有显式占位。

        旧实现只回 `returncode == 0` 的布尔，stderr 整个丢掉，上层文案还替它编了一个
        猜测括号「（权限不足或方案已被删除）」——而本机真因是组策略覆盖，
        三种情况被压成一句话，用户会去提权，而提权也没用。
        """
        pc = self.pc
        self._seed(self.GUID_A)
        reason = "对于此电源方案或电源设置，存在多个组策略覆盖设置。"
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B),              mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": False}]),              mock.patch.object(pc, "_run",
                               return_value=type("R", (), {"returncode": 1, "stdout": "",
                                                            "stderr": reason})()):
            ok, got = pc.set_active_reason(self.GUID_B, record_original=False)
        self.assertFalse(ok)
        self.assertEqual(got, reason)

        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B),              mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": False}]),              mock.patch.object(pc, "set_active_reason",
                               return_value=(False, reason)):
            r = pc.restore_recorded_active()
        self.assertFalse(r["ok"])
        self.assertIn(reason, r["msg"], "原文要原样带给用户")
        self.assertNotIn("权限不足或方案已被删除", r["msg"], "猜出来的原因比没有更坏")

    def test_setactive_without_stderr_still_reports_something(self):
        """rc!=0 且 powercfg 一个字都没给 ⇒ 必须是显式占位，不能是空串。

        空串会让上层"有原因就算报到了"的判据假绿（LIVE 往返门禁正是这么分的）。
        """
        pc = self.pc
        with mock.patch.object(pc, "_run",
                               return_value=type("R", (), {"returncode": 1, "stdout": "",
                                                            "stderr": ""})()):
            ok, got = pc.set_active_reason("bbbbbbbb-2222-3333-4444-555555555555",
                                           record_original=False)
        self.assertFalse(ok)
        self.assertTrue(got.strip(), "失败却报不出原因，等于没修")

    def test_dry_run_reports_label_without_touching_system(self):
        pc = self.pc
        self._seed(self.GUID_A, name="节能")
        run = mock.Mock()
        with mock.patch.object(pc, "_run", run):
            r = pc.restore_recorded_active(dry_run=True)
        run.assert_not_called()
        self.assertTrue(r["ok"])
        self.assertIn("节能", r["msg"])
        self.assertTrue(pc.has_active_record(), "dry-run 不许消费记录")

    # ---------- .pow 内容快照（B1 的 /EXPORT 那一半） ----------

    def test_record_also_exports_pow_content(self):
        """记 GUID 的同时必须顺带导出方案**内容**，否则方案被删就救不回来。"""
        pc = self.pc
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_A), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_A, "name": "平衡",
                                              "active": True}]), \
             mock.patch.object(pc, "export_scheme", return_value=True) as exp:
            pc.record_active_before()
        exp.assert_called_once()
        self.assertEqual(exp.call_args[0][0], self.GUID_A)
        from chudong_toolbox.core.backup_store import load_backup
        self.assertTrue(load_backup(self.path).get("original_pow_path"),
                        "导出成功却不记路径 ⇒ restore 侧看不见这层依据")

    def test_export_failure_keeps_base_record_and_leaves_no_fake_path(self):
        """导出失败只掉加固层：不升级成拒写，也不许记一个不存在的路径。"""
        pc = self.pc
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_A), \
             mock.patch.object(pc, "list_schemes", return_value=[]), \
             mock.patch.object(pc, "export_scheme", return_value=False):
            guid, write_failed = pc.record_status()
        self.assertEqual(guid, self.GUID_A)
        self.assertFalse(write_failed, "加固层失败不该升级成拒写，基础记录已经立住")
        from chudong_toolbox.core.backup_store import load_backup
        self.assertFalse(load_backup(self.path).get("original_pow_path"),
                         "没导成功却记了路径 ⇒ restore 会去读一个不存在的文件")

    def test_export_scheme_judges_by_file_not_rc(self):
        """本机实测：/EXPORT 成功时 stdout 与 stderr **全空**、父目录不存在时 rc=1
        ⇒ 判据只能是"我们自己建目录 + 文件真写出且非空"，不能信输出、也不能只信 rc。

        打桩的 `_run` 必须**真的把文件写出来**才算模拟了 powercfg 的成功行为；
        否则测的是"文件不存在"这一分支，会把成功路径测成失败。
        """
        pc = self.pc
        dest = os.path.join(self._tmp.name, "nested", "deeper", "x.pow")

        def writes_ok(args):
            Path(args[1]).write_bytes(b"REGF\x01\x00\x00\x00fake")   # 真的落文件
            return mock.Mock(returncode=0, stderr="")

        with mock.patch.object(pc, "_run", side_effect=writes_ok):
            self.assertTrue(pc.export_scheme(self.GUID_A, dest))
        self.assertTrue(os.path.isdir(os.path.dirname(dest)),
                        "powercfg 不替你建父目录（实测 rc=1），mkdir 必须自己做")
        self.assertTrue(os.path.isfile(dest))

        # rc=0 但什么都没写出来 ⇒ 不能算成功（"断言载荷真落地"那一课）
        with mock.patch.object(pc, "_run",
                               return_value=mock.Mock(returncode=0, stderr="")):
            self.assertFalse(pc.export_scheme(self.GUID_A,
                                              os.path.join(self._tmp.name, "g.pow")))

        # rc=0 但写出 0 字节 ⇒ 同样不算成功
        def writes_empty(args):
            Path(args[1]).write_bytes(b"")
            return mock.Mock(returncode=0, stderr="")

        with mock.patch.object(pc, "_run", side_effect=writes_empty):
            self.assertFalse(pc.export_scheme(self.GUID_A,
                                              os.path.join(self._tmp.name, "e.pow")))

        with mock.patch.object(pc, "_run",
                               return_value=mock.Mock(returncode=1, stderr="拒绝")):
            self.assertFalse(pc.export_scheme(self.GUID_A,
                                              os.path.join(self._tmp.name, "b.pow")))
        self.assertFalse(pc.export_scheme("", dest))
        self.assertFalse(pc.export_scheme(self.GUID_A, ""))

    def _seed_with_pow(self):
        from chudong_toolbox.core.backup_store import load_backup, save_backup
        pc = self.pc
        self._seed(self.GUID_A)
        pow_path = pc.original_pow_path(self.GUID_A)
        Path(pow_path).parent.mkdir(parents=True, exist_ok=True)
        Path(pow_path).write_bytes(b"fake-pow-bytes")
        data = load_backup(self.path)
        data["original_pow_path"] = pow_path
        save_backup(self.path, data)
        return pow_path

    def test_restore_rebuilds_from_pow_when_scheme_deleted(self):
        """原方案被删 ⇒ 有 .pow 就重建并激活，且必须**明说 GUID 变了**。"""
        pc = self.pc
        self._seed_with_pow()
        new_guid = "cccccccc-3333-4444-5555-666666666666"
        calls = []

        def fake_set_active_reason(guid, *, record_original=True):
            calls.append((guid, record_original))
            return True, ""

        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_B, "name": "别的",
                                              "active": True}]), \
             mock.patch.object(pc, "import_scheme", return_value=new_guid), \
             mock.patch.object(pc, "set_active_reason",
                               side_effect=fake_set_active_reason):
            r = pc.restore_recorded_active()
        self.assertTrue(r["ok"])
        self.assertEqual(calls, [(new_guid, False)],
                         "重建后必须激活**新** GUID，且不得再记一次原值")
        self.assertIn("GUID", r["msg"],
                      "GUID 变了必须说：按 GUID 记账的旧记录（会话/场景）不会指向它")
        self.assertFalse(pc.has_active_record())

    def test_restore_without_pow_does_not_fake_a_recovery(self):
        """方案没了又没 .pow ⇒ 直说救不回来，**绝不**切个别的方案冒充恢复。"""
        pc = self.pc
        self._seed(self.GUID_A)
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes",
                               return_value=[{"guid": self.GUID_B, "name": "别的",
                                              "active": True}]), \
             mock.patch.object(pc, "set_active_reason", return_value=(True, "")) as sa:
            r = pc.restore_recorded_active()
        self.assertFalse(r["ok"])
        self.assertFalse(r["noop"])
        sa.assert_not_called()
        self.assertIn(".pow", r["msg"])
        self.assertTrue(pc.has_active_record(), "救不回来更要保留记录")

    def test_unlistable_is_not_treated_as_deleted(self):
        """列不出方案（枚举失败 / 空列表）≠"原方案被删"，不许据此去重建。"""
        pc = self.pc
        self._seed_with_pow()
        with mock.patch.object(pc, "get_active_guid", return_value=self.GUID_B), \
             mock.patch.object(pc, "list_schemes", return_value=[]), \
             mock.patch.object(pc, "import_scheme") as imp, \
             mock.patch.object(pc, "set_active_reason", return_value=(True, "")):
            r = pc.restore_recorded_active()
        self.assertTrue(r["ok"])
        imp.assert_not_called()

    def test_pow_path_is_never_relative(self):
        """`.pow` 落在用户数据目录下，路径必须是绝对路径（ISS-056 同源）。"""
        from chudong_toolbox.modules.power import powercfg as pc
        p = pc.original_pow_path("aa-bb")
        self.assertTrue(os.path.isabs(p), p)
        self.assertNotIn("..", p)

    # ---------- 与一键恢复的接线 ----------

    def test_restore_all_delegates_to_the_recorder(self):
        """restore_all 里那一行不许再是硬编码文案，必须透传恢复器的结果。"""
        import inspect

        from chudong_toolbox.modules.tweaks import restore_all as ra
        src = inspect.getsource(ra.restore_all)
        self.assertIn("restore_recorded_active", src)
        self.assertNotIn("建议手动切换回需要的计划", src)

    def test_idempotent_list_reflects_record_presence(self):
        """清单里的 present 必须跟随"有没有记录"，不能写死。"""
        from chudong_toolbox.modules.tweaks import restore_all as ra
        items = {it["name"]: it for it in ra.list_restore_items()}
        self.assertIn("电源计划", items)
        self.assertFalse(items["电源计划"]["present"], "本机此时确实没记录")
        self._seed(self.GUID_A)
        items2 = {it["name"]: it for it in ra.list_restore_items()}
        self.assertTrue(items2["电源计划"]["present"], "有了记录就必须报可恢复")



class TestGameSessionSystemScheme(unittest.TestCase):
    """`gamesession.apply_profile` 的「先认系统里已有的方案」分支（ISS-066）。

    这三个出口本轮刚从裸 dict 改走 `Result`，而**改之前没有任何测试跑过它们**——
    所以"套件全绿"当时证明不了我改的代码能执行。这里用 spy 包住
    `run_steps_blocking`，抓**步骤函数自己返回的 dict**：断言的是载荷
    （`ok` / `msg` / 有没有 `noop` / `set_active` 收到哪个 GUID），
    不是聚合之后那串给人看的中文。
    """

    NAME = "平衡"

    def _run(self, *, schemes, builtin_guid=None, active=True):
        from unittest import mock

        from chudong_toolbox.core import multistep
        from chudong_toolbox.modules.gamesession import engine as gs

        profile = gs._normalize({
            "exe": "demo.exe",
            "power_plan": self.NAME,
            "network": {k: False for k in gs.NETWORK_KEYS},
            "win32_foreground": False,
            "clean_working_set": False,
            "adapter_opt": False,
        })
        captured: dict = {}
        real = multistep.run_steps_blocking

        def spy(steps, ctrl):
            res = real(steps, ctrl)
            captured["results"] = res
            return res

        with mock.patch("chudong_toolbox.core.multistep.run_steps_blocking", side_effect=spy), \
                mock.patch.object(gs, "remember_power_before"), \
                mock.patch("chudong_toolbox.modules.gamesession.engine._builtin_scheme_guid",
                           return_value=builtin_guid), \
                mock.patch("chudong_toolbox.modules.gamesession.engine.set_active",
                           return_value=active) as m_act, \
                mock.patch("chudong_toolbox.modules.power.powercfg.list_schemes",
                           return_value=schemes):
            r = gs.apply_profile(profile, dry_run=False)
        steps = {t: res for t, res in captured.get("results", [])}
        return r, steps, m_act

    def _power_step(self, steps):
        title = f"电源·{self.NAME}"
        self.assertIn(title, steps, f"步骤清单里没有它：{list(steps)}")
        return steps[title]

    def test_system_scheme_hit_uses_the_real_guid(self):
        """命中系统方案 ⇒ 符号 GUID 换成功 ⇒ 用换出来的 GUID 激活，文案说清是「系统方案」。"""
        r, steps, m_act = self._run(
            schemes=[{"name": self.NAME, "guid": "33333333-0000-0000-0000-000000000000"}],
            builtin_guid="8b18f6a1-real-guid", active=True)
        res = self._power_step(steps)
        self.assertTrue(res["ok"], res["msg"])
        self.assertIn("已激活系统电源方案", res["msg"])
        m_act.assert_called_once_with("8b18f6a1-real-guid")
        self.assertTrue(r["ok"], r["msg"])

    def test_builtin_scheme_without_guid_refuses_and_does_not_activate(self):
        """换不到真实 GUID ⇒ 直接失败，**绝不**拿符号 GUID 去试（那会切到别的方案冒充成功）。"""
        r, steps, m_act = self._run(
            schemes=[{"name": self.NAME, "guid": "33333333-0000-0000-0000-000000000000"}],
            builtin_guid=None)
        res = self._power_step(steps)
        self.assertFalse(res["ok"], res["msg"])
        self.assertIn("真实 GUID 本机查不到", res["msg"])
        m_act.assert_not_called()
        self.assertFalse(r["ok"])

    def test_activation_failure_keeps_the_policy_reason(self):
        """激活被拒 ⇒ 文案必须带上"可能是组策略锁"这个真实原因，不能只说"失败"。"""
        r, steps, m_act = self._run(
            schemes=[{"name": self.NAME, "guid": "a1b2c3d4-0000-0000-0000-000000000000"}],
            builtin_guid="a1b2c3d4-0000-0000-0000-000000000000", active=False)
        res = self._power_step(steps)
        self.assertFalse(res["ok"])
        self.assertIn("组策略", res["msg"])
        m_act.assert_called_once()

    def test_all_three_outcomes_carry_the_noop_field(self):
        """载荷级断言：三条出口都必须走 `Result`（`as_dict()` 恒带 `noop`）。

        裸 dict 写法没有 `noop` 键 ⇒ 这条会红。也就是说**它抓的是形状而不是文案**：
        把某处改回 `return {"ok": ...}` 时，其余三条测试可能仍然是绿的。
        """
        from chudong_toolbox.core.result import coerce_result

        cases = (
            dict(schemes=[{"name": self.NAME, "guid": "33333333-x"}], builtin_guid="real"),
            dict(schemes=[{"name": self.NAME, "guid": "33333333-x"}], builtin_guid=None),
            dict(schemes=[{"name": self.NAME, "guid": "g"}], builtin_guid="g", active=False),
        )
        for kw in cases:
            _r, steps, _a = self._run(**kw)
            res = self._power_step(steps)
            self.assertIn("noop", res, f"该出口没走 Result：{res}")
            coerce_result(res, "gamesession._do_plan")


class TestPsoCleanConfirm(unittest.TestCase):
    """PSO 缓存清理必须有二次确认（AGENTS.md §4；10-04 扩门禁时发现的真实缺口）。

    不勾选「移入回收站」时走的是**永久删除**用户游戏缓存文件的路径，而原实现
    是"按钮直连清理、一次点击就没了"。这里断言三件事：
    ① 取消确认 ⇒ 引擎一次都不许被调到；
    ② 永久删除那条 ⇒ 确认框必须是 danger 且措辞说清"找不回来"；
    ③ 回收站那条 ⇒ 仍然要确认（只是不必 danger），且把模式如实传给引擎。
    """

    @classmethod
    def setUpClass(cls):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from chudong_toolbox.modules.champion import panel as cp

        self.cp = cp
        self.panel = cp.ChampionPanel()

        def sync_run_task(target, on_ok, *a, on_err=None, **k):
            on_ok(target())

        self.p_run = mock.patch.object(cp, "run_task", side_effect=sync_run_task)
        self.p_run.start()
        self.addCleanup(self.p_run.stop)
        self.p_admin = mock.patch.object(cp, "is_admin", return_value=True)
        self.p_admin.start()
        self.addCleanup(self.p_admin.stop)
        self.cleaned = []

        def fake_clean(to_recycle):
            self.cleaned.append(to_recycle)
            return {"ok": True, "msg": "已清理"}

        self.p_clean = mock.patch.object(cp.psocleaner, "clean", side_effect=fake_clean)
        self.p_clean.start()
        self.addCleanup(self.p_clean.stop)

    def test_cancelled_confirmation_cleans_nothing(self):
        with mock.patch.object(self.cp, "confirm", return_value=False):
            self.panel._clean_pso()
        self.assertEqual(self.cleaned, [], "用户取消了确认，却仍然删了文件")

    def test_permanent_delete_confirms_as_danger_and_says_so(self):
        with mock.patch.object(self.cp, "confirm", return_value=True) as cf:
            self.panel._clean_pso()          # 复选框默认勾选 ⇒ 回收站；这里先取消勾选
        self.assertEqual(self.cleaned, [True], "默认应走回收站")
        self.cleaned.clear()
        self.panel._pso_recycle.setChecked(False)
        with mock.patch.object(self.cp, "confirm", return_value=True) as cf:
            self.panel._clean_pso()
        self.assertEqual(self.cleaned, [False])
        self.assertTrue(cf.call_args.kwargs.get("danger"),
                        "永久删除必须走 danger 确认（预选取消）")
        msg = cf.call_args.args[2]
        self.assertIn("永久删除", msg)
        self.assertNotIn("回收站（", msg, "永久删除的确认框里不许还提回收站")

    def test_recycle_path_still_confirms_but_not_as_danger(self):
        self.panel._pso_recycle.setChecked(True)
        with mock.patch.object(self.cp, "confirm", return_value=True) as cf:
            self.panel._clean_pso()
        self.assertEqual(self.cleaned, [True])
        self.assertFalse(cf.call_args.kwargs.get("danger"), "移入回收站不是不可逆，不该按危险按钮渲染")
        self.assertIn("回收站", cf.call_args.args[2])

    def test_non_admin_never_reaches_confirm_or_clean(self):
        with mock.patch.object(self.cp, "is_admin", return_value=False), \
                mock.patch.object(self.cp, "confirm") as cf:
            self.panel._clean_pso()
        self.assertEqual(self.cleaned, [])
        cf.assert_not_called()


class TestCleanupTargetMustBeAbsolute(unittest.TestCase):
    """清理目标只认真值不够，必须是绝对路径（ISS-082）。

    事故形状：`_candidate_targets()` 里 `home = os.environ.get("USERPROFILE", "")`，
    变量缺失时 nuget 目标变成 `.nuget\\packages` —— 一个**相对**路径。
    它非空、`isdir()` 也可能为真（只要进程 CWD 下恰好有同名目录），
    于是界面上写着「清理 NuGet 包缓存」的那个勾选框删的是**程序自己待的目录**里的东西。
    真值守卫挡不住这一种，只有 isabs 挡得住。
    """

    def setUp(self):
        from chudong_toolbox.modules.cleanup import scanner as sc

        self.sc = sc
        self.cwd0 = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="jin-abs-target-")
        self.victim = os.path.join(self.tmp, ".nuget", "packages", "keep.txt")
        os.makedirs(os.path.dirname(self.victim), exist_ok=True)
        with open(self.victim, "w", encoding="utf-8") as fh:
            fh.write("不许被删")
        os.chdir(self.tmp)          # 模拟"运行目录里恰好有 .nuget\\packages"
        self.addCleanup(os.chdir, self.cwd0)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_helper_rejects_relative_and_empty(self):
        self.assertFalse(self.sc._is_usable_target(""))
        self.assertFalse(self.sc._is_usable_target(None))
        self.assertFalse(self.sc._is_usable_target(".nuget\\packages"))
        self.assertFalse(self.sc._is_usable_target("relative/path"))
        self.assertTrue(self.sc._is_usable_target(self.tmp))

    def test_missing_userprofile_does_not_expose_a_cwd_target(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": ""}):
            ids = [t["id"] for t in self.sc._candidate_targets()]
        self.assertNotIn("nuget", ids, "USERPROFILE 缺失时不该把 CWD 下的目录列成清理目标")

    def test_clean_refuses_a_relative_target_even_if_asked(self):
        """第二道闸：即便有人绕过 `_candidate_targets()` 直接点名，也不许删相对路径。"""
        with mock.patch.object(self.sc, "_candidate_targets",
                               return_value=[{"id": "nuget", "path": ".nuget\\packages",
                                              "label": "NuGet", "default": False, "safe": True}]):
            res = self.sc.clean(["nuget"])
        self.assertEqual(res["removed"], 0, "相对路径目标被真的删了")
        self.assertTrue(os.path.isfile(self.victim), "运行目录下的文件被误删")

    def test_absolute_target_is_not_blocked(self):
        """反向对照：绝对路径的合法目标不该被这道闸误伤（否则是"闸关得太死"）。"""
        real = os.path.join(self.tmp, ".nuget", "packages")
        with mock.patch.object(self.sc, "_candidate_targets",
                               return_value=[{"id": "nuget", "path": real,
                                              "label": "NuGet", "default": False, "safe": True}]):
            res = self.sc.clean(["nuget"])
        self.assertGreaterEqual(res["removed"], 1, res)
        self.assertFalse(os.path.isfile(self.victim))



class TestInspectorSearchPath(unittest.TestCase):
    """`find_inspector()` 只允许返回绝对路径，且不得是被 planted 在当前目录里的那个。

    两个独立的洞：① `os.environ.get("ProgramFiles", "")` 缺失时拼出相对路径，
    `isfile()` 按 CWD 解析；② `shutil.which` 在 Windows 上**先搜当前目录**，
    而双击启动时 CWD 就是工具箱自己的 exe 目录 ⇒ 旁边放一个同名 exe 就会被执行。
    本机没有杀毒（Defender 是被拆掉的），这类"未受控搜索路径"不该靠运气。
    """

    def setUp(self):
        self.cwd0 = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="jin-nip-planted-")
        planted_dir = os.path.join(self.tmp, "nvidiaProfileInspector")
        os.makedirs(planted_dir, exist_ok=True)
        self.planted = os.path.join(planted_dir, "nvidiaProfileInspector.exe")
        with open(self.planted, "w", encoding="utf-8") as fh:
            fh.write("MZ 假装是 inspector")
        self.planted_which = os.path.join(self.tmp, "nvidiaProfileInspector.exe")
        with open(self.planted_which, "w", encoding="utf-8") as fh:
            fh.write("MZ 假装是 inspector")
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.cwd0)

    def tearDown(self):
        import shutil as _sh

        _sh.rmtree(self.tmp, ignore_errors=True)

    def test_result_is_absolute_and_never_the_planted_copy(self):
        from unittest import mock

        from chudong_toolbox.modules.gpu import nprofile as np

        env = {"ProgramFiles": "", "ProgramFiles(x86)": "", "TEMP": "", "TMP": ""}
        with mock.patch.dict(os.environ, env):
            got = np.find_inspector()
        real = os.path.realpath(got) if got else ""
        cwd = os.path.realpath(self.tmp)
        self.assertFalse(real.startswith(cwd + os.sep) or real == cwd,
                         "返回了当前工作目录下被种下的同名文件：" + got)
        if got:
            self.assertTrue(os.path.isabs(got), "find_inspector 不许返回相对路径：" + got)

    def test_which_hit_under_cwd_is_rejected(self):
        """走到 `shutil.which` 那一步时，命中 CWD 里的同名 exe 必须被拒。

        先把前面的合法命中都拿掉（历史路径清空、local_appdata 指向空目录、
        ProgramFiles 清空），否则测不到这一支——本机那个历史路径是**真实存在**的，
        上一版我把断言写成"返回空串"，红的是我的期望而不是代码。
        """
        from unittest import mock

        from chudong_toolbox.modules.gpu import nprofile as np

        empty = os.path.join(self.tmp, "nothing_here")
        os.makedirs(empty, exist_ok=True)
        with mock.patch.object(np, "_INSPECTOR_EXES", []), \
                mock.patch.object(np, "local_appdata", return_value=empty), \
                mock.patch.dict(os.environ, {"ProgramFiles": "", "ProgramFiles(x86)": ""}), \
                mock.patch.object(np.shutil, "which", return_value=self.planted_which):
            got = np.find_inspector()
        self.assertEqual(got, "", "which 命中的当前目录同名文件没被拒掉")

    def test_absolute_hit_outside_cwd_is_accepted(self):
        """反向对照：CWD 之外的绝对路径命中是要放行的（否则功能被这道闸废掉）。"""
        from unittest import mock

        from chudong_toolbox.modules.gpu import nprofile as np

        elsewhere = os.path.join(tempfile.gettempdir(), "jin-nip-elsewhere.exe")
        with open(elsewhere, "w", encoding="utf-8") as fh:
            fh.write("MZ")
        self.addCleanup(lambda: os.path.exists(elsewhere) and os.remove(elsewhere))
        with mock.patch.object(np, "_INSPECTOR_EXES", [elsewhere]):
            got = np.find_inspector()
        self.assertEqual(got, elsewhere)



class TestEnvDirProgramFiles(unittest.TestCase):
    """`paths.env_dir("ProgramFiles")` 取不到变量时必须落到**系统目录**，不是家目录。

    它是 ISS-082 的配套设施：`find_inspector()` 改成走 `env_dir` 之后，
    如果 `PROGRAMFILES` 不在 `_ENV_LITERALS` 里，兜底会掉到"家目录"——
    那是个**绝对但错误**的位置，程序找不到、测试也测不出来。
    """

    def test_programfiles_falls_back_to_system_literal(self):
        from unittest import mock

        from chudong_toolbox.core import paths

        with mock.patch.dict(os.environ, {"ProgramFiles": "", "ProgramFiles(x86)": "",
                                          "USERPROFILE": ""}):
            pf = paths.env_dir("ProgramFiles")
            pf86 = paths.env_dir("ProgramFiles(x86)")
        self.assertTrue(os.path.isabs(pf), pf)
        self.assertTrue(os.path.isabs(pf86), pf86)
        self.assertEqual(os.path.normcase(pf), r"c:\program files")
        self.assertEqual(os.path.normcase(pf86), r"c:\program files (x86)")

    def test_real_env_value_still_wins(self):
        """反向对照：变量在的时候不许被字面量盖掉（否则改了安装位置就找错地方）。"""
        from unittest import mock

        from chudong_toolbox.core import paths

        with mock.patch.dict(os.environ, {"ProgramFiles": r"D:\Tools\PF"}):
            self.assertEqual(paths.env_dir("ProgramFiles"), r"D:\Tools\PF")


if __name__ == "__main__":
    unittest.main(verbosity=2)
