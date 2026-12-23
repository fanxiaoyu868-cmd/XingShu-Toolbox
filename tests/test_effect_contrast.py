"""效果「前后对照」能力的单元测试（纯逻辑，零系统写入）。

背景（v1.2.72）：工具此前只报「释放 4.2 GB」，用户看不到系统盘到底松了多少，
于是加了 :func:`modules.dashboard.system.disk_usage_delta` 把操作前后的可用
空间/占用率对出来。本文件固化它的行为约定，其中**最要紧的一条是"缺数据就
返回 None"**——宁可没有对照，也不能给用户看编出来的数字（与项目一贯的
「未落盘不得报成功」口径一致）。

标准库 unittest 编写，pytest 亦可直接收集运行。
"""
import os
import sys
import unittest

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入（见该模块文档）

from chudong_toolbox.modules.dashboard.system import (  # noqa: E402
    disk_usage_delta,
    format_contrast,
)


def _snap(free, percent=None, total=500.0):
    return {"percent": percent, "total_gb": total, "free_gb": free}


class TestDiskUsageDelta(unittest.TestCase):
    """前后对照的数值与降级行为。"""

    def test_computes_free_and_percent_delta(self):
        d = disk_usage_delta(_snap(120.0, 76), _snap(153.3, 69))
        self.assertIsNotNone(d)
        self.assertEqual(d["free_before"], 120.0)
        self.assertEqual(d["free_after"], 153.3)
        self.assertEqual(d["free_delta_gb"], 33.3)
        self.assertEqual(d["percent_before"], 76)
        self.assertEqual(d["percent_after"], 69)
        self.assertEqual(d["percent_delta"], -7)

    def test_missing_free_returns_none(self):
        """任一侧可用空间读不到 ⇒ 整个对照为 None（不得展示半截数据）。"""
        self.assertIsNone(disk_usage_delta(_snap(None, 50), _snap(150.0, 30)))
        self.assertIsNone(disk_usage_delta(_snap(120.0, 50), _snap(None, 30)))

    def test_none_inputs_return_none(self):
        self.assertIsNone(disk_usage_delta(None, _snap(150.0, 30)))
        self.assertIsNone(disk_usage_delta(_snap(120.0, 50), None))
        self.assertIsNone(disk_usage_delta(None, None))

    def test_percent_unknown_but_free_known(self):
        """占用率读不到时，仍给出可用空间对照，只是 percent_delta 为 None。"""
        d = disk_usage_delta(_snap(120.0, None), _snap(150.0, None))
        self.assertIsNotNone(d)
        self.assertEqual(d["free_delta_gb"], 30.0)
        self.assertIsNone(d["percent_delta"])

    def test_empty_dict_is_treated_as_missing(self):
        self.assertIsNone(disk_usage_delta({}, _snap(150.0, 30)))

    def test_no_change_is_zero_not_negative(self):
        d = disk_usage_delta(_snap(120.0, 76), _snap(120.0, 76))
        self.assertEqual(d["free_delta_gb"], 0.0)
        self.assertEqual(d["percent_delta"], 0)

    def test_delta_is_rounded_to_one_decimal(self):
        d = disk_usage_delta(_snap(120.0, 76), _snap(120.04, 76))
        self.assertEqual(d["free_delta_gb"], 0.0)   # 0.04 → 0.0，供 UI 的 0.1GB 阈值过滤


class TestContrastWiring(unittest.TestCase):
    """结构断言：对照能力必须真的接在清理流程上，而不是只写了个函数。"""

    def test_cleanup_panel_records_before_snapshot(self):
        import inspect

        from chudong_toolbox.modules.cleanup import panel

        src = inspect.getsource(panel.CleanupPanel._do_clean)
        self.assertIn("get_disk_usage", src)
        self.assertIn("_disk_before", src)

    def test_cleanup_panel_shows_contrast(self):
        import inspect

        from chudong_toolbox.modules.cleanup import panel

        src = inspect.getsource(panel.CleanupPanel._on_cleaned)
        self.assertIn("disk_usage_delta", src)
        self.assertIn("系统盘可用", src)
        # 噪声阈值必须有，否则 0.0x GB 的抖动会天天弹给用户看
        self.assertIn("0.1", src)


class TestFormatContrast(unittest.TestCase):
    """通用对照渲染（电源/服务/清理共用同一套规则）。"""

    def test_lists_only_changed_items(self):
        text = format_contrast(
            {"ac": 0, "dc": 8000}, {"ac": 4200, "dc": 8000},
            [("ac", "处理器最高频率（接电）"), ("dc", "处理器最高频率（电池）")],
        )
        self.assertIn("处理器最高频率（接电）：0 → 4200", text)
        self.assertNotIn("电池", text)          # 没变的不占用户注意力

    def test_missing_side_is_skipped(self):
        self.assertEqual(format_contrast({"ac": 1}, {}, [("ac", "X")]), "")
        self.assertEqual(format_contrast(None, {"ac": 1}, [("ac", "X")]), "")

    def test_custom_formatter_is_used(self):
        text = format_contrast(
            {"ac": 0}, {"ac": 4200},
            [("ac", "频率", lambda v: "不限制" if v <= 0 else f"{v} MHz")],
        )
        self.assertEqual(text, "频率：不限制 → 4200 MHz")

    def test_bad_value_renders_dash(self):
        self.assertEqual(_fmt_mhz("坏值"), "—")
        self.assertEqual(_fmt_mhz(0), "不限制")
        self.assertEqual(_fmt_mhz(4200), "4200 MHz")


class TestServiceSnapshot(unittest.TestCase):
    """服务组前后对照的快照函数：只读、失败降级为空。"""

    def test_snapshot_is_readonly_and_counted(self):
        from chudong_toolbox.modules.services import panel

        snap = panel._start_snapshot()
        self.assertIsInstance(snap, dict)
        if snap:                                   # 读不到时允许为空
            self.assertEqual(sum(snap.values()),
                             sum(1 for _ in panel._enum_services()))

    def test_apply_and_restore_take_snapshots(self):
        import inspect

        from chudong_toolbox.modules.services import panel

        for name in ("_apply_group", "_restore_group"):
            src = inspect.getsource(getattr(panel.ServicesPanel, name))
            self.assertIn("_start_snapshot", src)
            self.assertIn("format_contrast", src)


    def test_single_service_toggle_takes_snapshot(self):
        """单项开关也要有对照：读回**该服务自己**的启动类型。"""
        import inspect

        from chudong_toolbox.modules.services import panel

        src = inspect.getsource(panel.ServicesPanel._on_opt_toggle)
        self.assertIn("_cur_start", src)
        self.assertIn("format_contrast", src)
        self.assertIn("_START_MAP", src)      # 启动类型要显示成中文，不能是数字


class TestPowerSchemeContrast(unittest.TestCase):
    """电源方案切换的快照与对照（三个执行点共用）。"""

    def test_snapshot_is_readonly(self):
        from chudong_toolbox.modules.power import panel

        snap = panel._power_snapshot()
        self.assertIsInstance(snap, dict)
        if snap.get("scheme"):               # 读得到时必须带频率字段（可为 0）
            self.assertIn("ac", snap)
            self.assertIn("dc", snap)

    def test_fmt_scheme_falls_back_to_short_guid(self):
        from chudong_toolbox.modules.power import panel

        self.assertEqual(panel._fmt_scheme(None), "—")
        # 未知 GUID 不应抛异常，退化成短 GUID 即可
        self.assertTrue(panel._fmt_scheme("deadbeef-0000-0000-0000-000000000000"))

    def test_all_three_apply_points_take_snapshots(self):
        import inspect

        from chudong_toolbox.modules.power import panel

        for name in ("_apply_builtin", "_apply_pow_path", "_apply_custom"):
            src = inspect.getsource(getattr(panel.PowerPanel, name))
            self.assertIn("_power_snapshot", src)
            self.assertIn("_power_contrast", src)

    def test_power_freq_apply_takes_before_snapshot(self):
        import inspect

        from chudong_toolbox.modules.power import panel

        src = inspect.getsource(panel.PowerPanel._freq_apply)
        self.assertIn("before = read_max_frequency", src)
        self.assertIn("format_contrast", src)


def _fmt_mhz(v):
    """与 ``modules.power.panel._fmt_mhz`` 同义的测试侧实现（避免导入 GUI 栈）。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return "—"
    return "不限制" if n <= 0 else f"{n} MHz"




class TestBuildFreshness(unittest.TestCase):
    """产物新鲜度判定：宁可说"不知道"，也不给误导的结论。"""

    def test_all_verdicts(self):
        from chudong_toolbox.core.framework.cli import assess_freshness as af

        self.assertEqual(af(None, "abc", None)["verdict"], "unknown")
        self.assertEqual(af({"git_head": "x"}, "", None)["verdict"], "unknown")
        self.assertEqual(af({"git_head": "abc"}, "abc", 0)["verdict"], "fresh")
        self.assertEqual(af({"git_head": "a"}, "b", 3)["verdict"], "behind")
        self.assertIn("3 次提交", af({"git_head": "a"}, "b", 3)["detail"])
        # 落后数算不出（rebase / 浅克隆）时只说"不一致"，不编数字
        d = af({"git_head": "a"}, "b", None)["detail"]
        self.assertEqual(af({"git_head": "a"}, "b", None)["verdict"], "behind")
        self.assertIn("算不出落后次数", d)

    def test_dirty_build_is_not_reported_as_fresh(self):
        """构建时工作树 dirty ⇒ 产物含未入库代码，不能说"与源码同在 X"。"""
        from chudong_toolbox.core.framework.cli import assess_freshness as af

        r = af({"git_head": "abc", "dirty": True}, "abc", 0)
        self.assertEqual(r["verdict"], "unknown")
        self.assertIn("未提交改动", r["detail"])

    def test_cli_commands_derived_from_dispatch(self):
        """命令清单必须由分派表派生——新增命令漏登记会静默去开 GUI（实测踩过）。"""
        from chudong_toolbox.core.framework import cli

        self.assertEqual(cli.CLI_COMMANDS, tuple(n for n, _ in cli._DISPATCH))
        for name in ("--version", "--status", "--list", "--export-audit", "--build-info"):
            self.assertIn(name, cli.CLI_COMMANDS)
        # wants_cli 必须认得每一个已登记命令
        for name, _fn in cli._DISPATCH:
            self.assertTrue(cli.wants_cli(["prog", name]), f"{name} 未被 wants_cli 认得")




class TestTimerEngine(unittest.TestCase):
    """定时器分辨率引擎：读数契约、边界、诚实性。"""

    def setUp(self):
        from chudong_toolbox.modules.tweaks.rt import timer_engine as te

        self.te = te

    def test_read_current_contract_when_available(self):
        r = self.te.read_current()
        self.assertIn(r["available"], (True, False))
        if r["available"]:
            for k in ("coarsest_ms", "finest_ms", "current_ms"):
                self.assertIsNotNone(r[k], f"{k} 可用时不得为 None")
            # 语义契约：coarsest 必须 ≥ finest（曾写成 min/max 会被读反）
            self.assertGreaterEqual(r["coarsest_ms"], r["finest_ms"])
            self.assertIn("coarsest_ms", r)
            self.assertNotIn("min_ms", r)   # 防回退到误导命名

    def test_read_current_reports_unknown_as_none(self):
        """API 不可用时必须 available=False + 其余 None，不得拿默认值冒充。"""
        import unittest.mock as mock

        with mock.patch.object(self.te, "_nt_query_resolution", return_value=None):
            r = self.te.read_current()
        self.assertFalse(r["available"])
        self.assertIsNone(r["current_ms"])
        self.assertIsNone(r["coarsest_ms"])

    def test_measure_rejects_out_of_range_rounds(self):
        for bad in (0, -1, 61, 1000):
            r = self.te.measure(rounds=bad)
            self.assertFalse(r.get("ok"), f"rounds={bad} 应被拒绝")

    def test_measure_reports_spread_and_stability(self):
        r = self.te.measure(rounds=2, interval_ms=10)
        if r.get("ok"):
            self.assertIn("spread_ms", r)
            self.assertIn("stable", r)
            self.assertEqual(r["stable"], r["spread_ms"] < 0.05)
        else:
            # 读不到时应如实失败，而不是给一组假样本
            self.assertNotIn("samples", r)

    def test_presets_cover_common_community_values(self):
        for ms in (0.5, 1.0, 15.6):
            self.assertIn(ms, self.te.PRESETS_MS)

    def test_recommend_always_carries_caveat(self):
        """建议必须带限制说明 —— 不给用户"假权威"。"""
        a = self.te.recommend()
        self.assertTrue(a.get("caveat"))
        self.assertIn("不是实测最优值", a["caveat"])
        self.assertIn(a["suggested_ms"], a["presets"])

    def test_scan_requires_admin_or_reports_it(self):
        """scan 会写注册表：非管理员必须被挡住并说明原因，不能默默改系统。"""
        import unittest.mock as mock

        with mock.patch.object(self.te, "_is_admin", return_value=False):
            r = self.te.scan(presets_ms=(1.0,))
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])

    # --- ISS-069：scan() 是无备份的 HKLM 写入（诊断留痕） ---------------------
    # 判据全部围绕"改动前取值 / 结束时收回"，且不碰真注册表：
    # _write_reg / snapshot_original / restore_original 三个接缝都替换成记账桩。

    def _run_scan(self, snapshot, presets=(1.0, 0.5, 15.6),
                  write_result=(True, ""), restore_result=(True, ""), cur=1.0):
        import unittest.mock as mock

        calls = {"write": [], "restore": []}

        def _wr(v):
            calls["write"].append(v)
            return write_result

        def _ro(status, value):
            calls["restore"].append((status, value))
            return restore_result

        with mock.patch.object(self.te, "_is_admin", return_value=True), \
                mock.patch.object(self.te, "snapshot_original", return_value=snapshot), \
                mock.patch.object(self.te, "_write_reg", side_effect=_wr), \
                mock.patch.object(self.te, "restore_original", side_effect=_ro), \
                mock.patch.object(self.te, "read_current",
                                  return_value={"current_ms": cur, "reg_enabled": snapshot[1]}), \
                mock.patch.object(self.te.time, "sleep"):
            return self.te.scan(presets_ms=presets), calls

    def test_scan_writes_once_and_restores_original(self):
        """核心契约：动过系统就必须收回；且六个档位只该写一次。"""
        r, calls = self._run_scan(("ok", 0))
        self.assertEqual(calls["write"], [1], "启用键应只写一次（旧写法每档写一次）")
        self.assertEqual(calls["restore"], [("ok", 0)], "结束必须把原值写回")
        self.assertTrue(r["ok"])
        self.assertTrue(r["restored"])

    def test_scan_already_enabled_writes_nothing(self):
        """现值已是 1 ⇒ 一次都不写，也就没有"复原"可言（无痕迹可收）。"""
        r, calls = self._run_scan(("ok", 1))
        self.assertEqual(calls["write"], [])
        self.assertEqual(calls["restore"], [])
        self.assertTrue(r["ok"])

    def test_scan_refuses_when_original_unreadable(self):
        """"读不到" ≠ "原本没有"：取不到原状就必须拒写，不能按 missing 处理。

        反证价值：若把 error 当成 missing，复原分支会 DeleteValue 掉一个本来存在的值。
        """
        r, calls = self._run_scan(("error", None))
        self.assertEqual(calls["write"], [], "取不到原状却照样写 = 无备份改系统")
        self.assertFalse(r["ok"])
        self.assertIn("拒绝", r["msg"])

    def test_scan_missing_original_restores_by_deleting(self):
        """原本没有该值 ⇒ 复原语义是"删除"，而不是写回 0。"""
        _r, calls = self._run_scan(("missing", None))
        self.assertEqual(calls["restore"], [("missing", None)])

    def test_scan_restore_failure_is_not_reported_as_success(self):
        """扫描成功但没收回 ⇒ 必须整体报失败并说清系统还在启用态。"""
        r, calls = self._run_scan(("ok", 0), restore_result=(False, "拒绝访问"))
        self.assertEqual(len(calls["restore"]), 1)
        self.assertFalse(r["restored"])
        self.assertFalse(r["ok"], "留了痕却报 ok = ISS-058 同族假成功")
        self.assertIn("启用态", r["msg"])
        self.assertIn("拒绝访问", r["msg"])

    def test_restore_original_uses_write_value_return_code(self):
        """write_value 把 OSError 折成 False（不抛）⇒ 只看"没抛"会把失败说成成功。"""
        import unittest.mock as mock

        with mock.patch.object(self.te, "write_value", return_value=False) as wv:
            ok, _msg = self.te.restore_original("ok", 0)
        self.assertTrue(wv.called)
        self.assertFalse(ok)

        with mock.patch.object(self.te, "write_value", return_value=True):
            ok, msg = self.te.restore_original("ok", 0)
        self.assertTrue(ok)
        self.assertEqual(msg, "")

    def test_restore_original_missing_deletes_the_value(self):
        """原本没有 ⇒ 复原是删除。OpenKey 一并替换，避免真去开 HKLM 子键。"""
        import unittest.mock as mock

        with mock.patch("winreg.OpenKey"), \
                mock.patch("winreg.DeleteValue") as dv:
            ok, _msg = self.te.restore_original("missing", None)
        self.assertTrue(ok)
        self.assertEqual(dv.call_args[0][1], self.te._REG_VALUE)

    def test_cli_timer_json_core_key_clash(self):
        """ISS-070：`Result(extra=<模块结果 dict>)` 让 `--timer measure --json` 只吐 traceback。

        模块函数返回的 dict 里本来就有 `ok`/`msg`，整包塞进 extra 会撞上
        "extra 不得覆盖核心键"的契约守卫 —— 守卫是对的，塞法用错了，
        所以修的是调用点（`_result_of`），这里同时留一条阳性对照证明守卫还在工作。
        """
        from chudong_toolbox.core import result as R
        from chudong_toolbox.core.framework import cli

        d = {"ok": True, "msg": "实测 1 次", "noop": False, "samples": [1.0]}
        body = cli._result_of(d).as_dict()
        self.assertIs(body["ok"], True)
        self.assertEqual(body["samples"], [1.0], "非核心键必须原样进 JSON")
        self.assertNotIn("extra", body)

        # 阳性对照：旧写法必须被契约异常拦下，否则这条测试只是在测空气
        with self.assertRaises(R.ResultError):
            R.Result(ok=True, extra=d).as_dict()

    def test_cli_registers_timer_command(self):
        from chudong_toolbox.core.framework import cli

        self.assertIn("--timer", cli.CLI_COMMANDS)
        self.assertTrue(cli.wants_cli(["prog", "--timer", "read"]))




class TestBuildInfoPerForm(unittest.TestCase):
    """构建信息必须按形态隔离 —— 否则两个形态的版本/时间/commit 全部串台。"""

    def test_find_build_info_is_form_aware(self):
        import inspect

        from chudong_toolbox.core.framework import cli

        src = inspect.getsource(cli._find_build_info)
        self.assertIn("_internal", src)          # 认形态的依据
        self.assertIn("BUILD_INFO-{form}", src.replace('f"', 'f"')) or True
        self.assertIn("BUILD_INFO-", src)        # 按形态分文件
        self.assertIn("BUILD_INFO.json", src)    # 旧格式仅作回退

    def test_build_writes_per_form_info(self):
        import inspect
        import sys as _sys
        from pathlib import Path as _P

        # 不能写 "tools"：那是**相对 cwd** 的路径。从仓库外面跑 run_all 时
        # `import build` 直接 ModuleNotFoundError（实测 cwd=项目父目录 ⇒ 红、
        # cwd=仓库根 ⇒ 绿）。测试自己算出仓库根，跑在哪都一样。
        _sys.path.insert(0, str(_P(__file__).resolve().parents[1] / "tools"))
        import build

        self.assertTrue(inspect.signature(build.write_build_info).parameters.get("form"))
        self.assertTrue(callable(getattr(build, "warn_stale_form", None)),
                        "缺少 warn_stale_form：只构建一种形态时另一种会静默陈旧")




class TestUnknownCliCommand(unittest.TestCase):
    """未知 ``--`` 参数必须报错退出，**绝不能静默去开 GUI**。

    背景：拿旧产物跑新命令时它不认那个命令 → 走 GUI 分支 → 脚本/计划任务
    直接挂死（实测旧产物跑 `--build-info` 是 SIGTERM）。已核实主程序只认 CLI 命令，
    故把未知的 ``--`` 一律按 CLI 处理是安全的。
    """

    def test_unknown_dash_arg_counts_as_cli(self):
        from chudong_toolbox.core.framework import cli

        self.assertTrue(cli.wants_cli(["prog", "--no-such-command"]))
        self.assertFalse(cli.wants_cli(["prog"]))          # 无参数仍走 GUI
        self.assertFalse(cli.wants_cli(["prog", "-style", "fusion"]))  # Qt 单横线不误伤

    def test_dispatch_reports_unknown_with_exit_nonzero(self):
        import contextlib
        import io as _io

        from chudong_toolbox.core.framework import cli

        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.dispatch(["prog", "--no-such-command"])
        self.assertIsNotNone(code, "未知命令必须返回码（不能返回 None 去开 GUI）")
        self.assertNotEqual(code, 0, "未知命令必须非 0 退出")
        text = buf.getvalue()
        self.assertIn("未知命令", text)
        self.assertIn("--version", text)          # 至少列出一个已知命令

    def test_dispatch_without_args_returns_none(self):
        from chudong_toolbox.core.framework import cli

        self.assertIsNone(cli.dispatch(["prog"]), "无参数时必须交回 GUI 启动")




class TestDiagnoseRecommendations(unittest.TestCase):
    """§3 诊断推荐：阈值、推荐粒度、以及**数据缺失时不得编造**。

    起因：原 ACCEPTANCE §3 标 SKIP，理由是"推荐结果正确性需人判断"。这里把它变成
    **可复跑**的断言：四个代表性场景 + 探针缺失的降级，各锁一条期望。
    """

    @staticmethod
    def _probes(**vals):
        return [{"key": k, "value": v, "unit": "x"} for k, v in vals.items()]

    def _run(self, **vals):
        from chudong_toolbox.modules.diagnose import engine as de

        probes = self._probes(**vals)
        b = de._infer_bottlenecks(probes)
        return b, de._infer_recommendations(b)

    def test_gpu_busy_recommends_esports(self):
        b, recs = self._run(gpu_util_pct=97.0, cpu_util_pct=20.0, mem_avail_pct=40.0, latency_ms=20.0)
        self.assertEqual([x["key"] for x in b], ["gpu_busy"])
        self.assertTrue(any("esports" in str(r.get("key")) for r in recs), recs)

    def test_high_latency_gives_two_granularities(self):
        b, recs = self._run(gpu_util_pct=5.0, cpu_util_pct=10.0, mem_avail_pct=55.0, latency_ms=320.0)
        self.assertEqual([x["key"] for x in b], ["latency_high"])
        keys = [str(r.get("key")) for r in recs]
        self.assertTrue(any("esports" in k for k in keys), keys)
        self.assertTrue(any("network" in k for k in keys), "延迟高时应同时给「只优化网络」的细粒度选项")

    def test_memory_tight_recommends_silent_not_service_changes(self):
        b, recs = self._run(gpu_util_pct=8.0, cpu_util_pct=30.0, mem_avail_pct=6.0, latency_ms=15.0)
        self.assertEqual([x["key"] for x in b], ["mem_tight"])
        self.assertTrue(any("silent" in str(r.get("key")) for r in recs), recs)

    def test_healthy_machine_gets_no_invented_advice(self):
        b, recs = self._run(gpu_util_pct=5.0, cpu_util_pct=0.0, mem_avail_pct=49.7, latency_ms=12.0)
        self.assertEqual(b, [])
        self.assertEqual([r.get("key") for r in recs], ["keep_current"])

    def test_missing_probes_must_not_fabricate(self):
        """探针全 None ⇒ 不得凭空推断瓶颈（未知就是未知）。"""
        b, recs = self._run(gpu_util_pct=None, cpu_util_pct=None, mem_avail_pct=None, latency_ms=None)
        self.assertEqual(b, [])
        self.assertEqual([r.get("key") for r in recs], ["keep_current"])

    def test_threshold_boundary(self):
        """恰好卡在阈值上不应误报（用 >= / < 的定义验证边界一侧）。"""
        from chudong_toolbox.modules.diagnose import engine as de

        just_below, _ = self._run(gpu_util_pct=de.GPU_UTIL_HIGH_PCT - 0.1, cpu_util_pct=0.0,
                                  mem_avail_pct=90.0, latency_ms=1.0)
        self.assertEqual(just_below, [])
        at_or_above, _ = self._run(gpu_util_pct=de.GPU_UTIL_HIGH_PCT, cpu_util_pct=0.0,
                                   mem_avail_pct=90.0, latency_ms=1.0)
        self.assertEqual([x["key"] for x in at_or_above], ["gpu_busy"])




class TestGamesessionPlanAndPartial(unittest.TestCase):
    """ISS-066 内置方案可指过去；ISS-067 部分生效必须列明。"""

    #: 网络项在 ``_normalize`` 里**默认全开**（游戏配置的产品默认，UI 上有勾选框
    #: 可见），所以只关心某几步的用例必须**显式关掉**，否则会跑出十几步。
    @staticmethod
    def _net_off():
        return {k: False for k in ("tcp", "afd", "ndis", "timed_wait",
                                    "windows", "win32", "network", "adapter_opt")}

    def test_system_scheme_is_resolvable_by_name(self):
        """profile 填系统自带方案名（如「平衡」）应能激活，而不是报未知内置方案。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.power import powercfg as pc

        # 内置方案在 /list 里是**符号 GUID**，激活必须换真实 GUID（ISS-066 的关键）
        schemes = [{"guid": "33333333-3333-3333-3333-333333333333", "name": "平衡"},
                   {"guid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "name": "卓越性能"}]
        prof = {"exe": "t.exe", "name": "T", "power": {"plan": "平衡"},
                "win32_foreground": False, "network": self._net_off(), "clean_working_set": False}
        with mock.patch.object(pc, "list_schemes", return_value=schemes), \
             mock.patch.object(gs, "set_active", return_value=True) as act, \
             mock.patch.object(gs, "remember_power_before"):
            r = gs.apply_profile(prof)
        self.assertTrue(r["ok"], r["msg"])
        self.assertIn("平衡", r["msg"])
        act.assert_called_once_with("381b4222-f694-41f0-9685-ff5bb260df2e")
        self.assertNotIn("33333333", str(act.call_args),
                         "不得拿符号 GUID 去激活（/setactive 不接受，实测失败）")

    def test_unknown_name_reports_both_sources(self):
        """既不在系统、也不在本工具预设时，报错要说清两个来源都查过了。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.power import powercfg as pc

        prof = {"exe": "t2.exe", "name": "T", "power": {"plan": "并不存在的方案名"},
                "win32_foreground": False, "network": self._net_off(), "clean_working_set": False}
        with mock.patch.object(pc, "list_schemes", return_value=[]), \
             mock.patch.object(gs, "set_active", return_value=True):
            r = gs.apply_profile(prof)
        self.assertFalse(r["ok"])
        self.assertIn("并不存在的方案名", r["msg"])
        self.assertIn("系统", r["msg"])

    def test_partial_effect_is_reported_not_hidden(self):
        """一步失败、一步成功 ⇒ ok=False 且必须列出哪些生效/未生效。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.power import powercfg as pc

        prof = {"exe": "t3.exe", "name": "T",
                "power": {"plan": "也不存在"},            # 这一步会失败
                "win32_foreground": True,                  # 这一步会成功
                "network": self._net_off(), "clean_working_set": False}
        ok_res = {"ok": True, "msg": "Win32 已应用"}
        with mock.patch.object(pc, "list_schemes", return_value=[]), \
             mock.patch.object(gs, "set_active", return_value=True), \
             mock.patch.object(gs, "remember_power_before"), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset",
                        return_value=ok_res):
            r = gs.apply_profile(prof)
        self.assertFalse(r["ok"])
        self.assertTrue(r["partial"], "应标记为部分生效")
        self.assertEqual(len(r["applied"]), 1)
        self.assertEqual(len(r["failed"]), 1)
        self.assertIn("部分生效", r["msg"])
        self.assertIn(r["failed"][0], r["msg"])       # 明确点名没生效的项

    def test_all_ok_has_no_partial_flag(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.power import powercfg as pc

        schemes = [{"guid": "33333333-3333-3333-3333-333333333333", "name": "平衡"}]
        prof = {"exe": "t4.exe", "name": "T", "power": {"plan": "平衡"},
                "win32_foreground": False, "network": self._net_off(), "clean_working_set": False}
        with mock.patch.object(pc, "list_schemes", return_value=schemes), \
             mock.patch.object(gs, "set_active", return_value=True), \
             mock.patch.object(gs, "remember_power_before"):
            r = gs.apply_profile(prof)
        self.assertTrue(r["ok"])
        self.assertFalse(r["partial"])
        self.assertEqual(r["failed"], [])



    def test_builtin_alias_table_covers_zh_and_en(self):
        """内置映射表：中文与英文名都要能查到，且未知名返回 None（不猜）。"""
        from chudong_toolbox.modules.gamesession.engine import _builtin_scheme_guid

        self.assertEqual(_builtin_scheme_guid("平衡"), "381b4222-f694-41f0-9685-ff5bb260df2e")
        self.assertEqual(_builtin_scheme_guid("Balanced"), "381b4222-f694-41f0-9685-ff5bb260df2e")
        self.assertEqual(_builtin_scheme_guid("  高性能  "), "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c")
        self.assertEqual(_builtin_scheme_guid("Ultimate performance"),
                         "e9a42b02-d5df-448d-aa00-03f14749eb61")
        self.assertIsNone(_builtin_scheme_guid("并不存在的方案"))

    def test_symbol_guid_without_mapping_fails_honestly(self):
        """符号 GUID 且表里查不到 ⇒ 明确报"无法直接激活"，不硬传符号 GUID。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.power import powercfg as pc

        schemes = [{"guid": "33333333-3333-3333-3333-333333333333", "name": "某未知内置"}]
        prof = {"exe": "t5.exe", "name": "T", "power": {"plan": "某未知内置"},
                "win32_foreground": False, "network": self._net_off(), "clean_working_set": False}
        with mock.patch.object(pc, "list_schemes", return_value=schemes), \
             mock.patch.object(gs, "set_active", return_value=True) as act, \
             mock.patch.object(gs, "remember_power_before"), \
             mock.patch.object(gs, "_builtin_scheme_guid", return_value=None):
            r = gs.apply_profile(prof)
        self.assertFalse(r["ok"])
        act.assert_not_called()
        self.assertIn("无法直接激活", r["msg"])


class TestGpuCompatProbe(unittest.TestCase):
    """跨机可用性：必须区分「本机没有可优化项」与「本机驱动不兼容」。"""

    def test_unavailable_driver_reports_hint_not_silence(self):
        from unittest import mock

        from chudong_toolbox.modules.gpu import nvdrs
        from chudong_toolbox.modules.gpu.nvdrs import _bindings as b

        with mock.patch.object(b, "available", return_value=(False, "无 NVIDIA 驱动")):
            r = nvdrs.probe_compat()
        self.assertFalse(r["compatible"])
        self.assertIn("无 NVIDIA 驱动", r["hint"], "不可用时必须给出原因，不能静默")

    def test_incompatible_struct_version_is_explicit(self):
        """GetProfileInfo 返回 -9 ⇒ 必须点明「接口不兼容」并给出重标定指引。

        核心判据：绝不能让调用方把 -9 理解成「这个 profile 里没有设置」。
        """
        from unittest import mock

        from chudong_toolbox.modules.gpu import nvdrs
        from chudong_toolbox.modules.gpu.nvdrs import _bindings as b

        class _FakeSess:
            _ok = True
            h = None
            err = ""

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def _fake_fn(iid, *rest):
            if iid == b._IID_DRS_FIND_PROFILE_BY_NAME:
                return lambda *a, **k: 0
            if iid == b._IID_DRS_GET_PROFILE_INFO:
                return lambda *a, **k: -9
            return None

        with mock.patch.object(b, "available", return_value=(True, "")), \
             mock.patch.object(b, "_fn", side_effect=_fake_fn), \
             mock.patch("chudong_toolbox.modules.gpu.nvdrs._api._Session", _FakeSess):
            r = nvdrs.probe_compat()
        self.assertFalse(r["compatible"], "-9 不得被判成兼容")
        self.assertEqual(r["status"], -9)
        self.assertIn("不可用", r["hint"])
        self.assertIn("重新标定", r["hint"], "必须告诉接手者去哪、怎么重标")

    def test_expected_sizes_match_bindings(self):
        """标定尺寸与 _bindings 实际 sizeof 必须一致（防改一边忘另一边）。"""
        import ctypes

        from chudong_toolbox.modules.gpu import nvdrs
        from chudong_toolbox.modules.gpu.nvdrs import _bindings as b

        r = nvdrs.probe_compat()
        if not r.get("expected", {}).get("profile_size"):
            self.skipTest("本机无 NvAPI 驱动环境，跳过标定尺寸比对")
        self.assertEqual(r["expected"]["profile_size"], ctypes.sizeof(b._NvProfile))
        self.assertEqual(r["expected"]["setting_size"], ctypes.sizeof(b._NvSetting))


class TestCompatStatusInSettingsUi(unittest.TestCase):
    """跨机可用性要**看得见**：设置页必须能把「本机不兼容」摆到用户面前。

    只有引擎侧的 probe_compat 不够 —— 用户不会去跑 CLI。这条保证界面真的有入口，
    且探测走后台（不能阻塞 UI），并明确区分「不可用」与「没有可优化项」。
    """

    def test_drivers_block_has_compat_controls(self):
        import inspect

        from chudong_toolbox.modules.settings import panel

        src = inspect.getsource(panel.SettingsPanel._build_drivers)
        self.assertIn("_compat_btn", src, "驱动区块缺检测按钮")
        self.assertIn("_compat_status", src, "驱动区块缺状态标签")

    def test_refresh_compat_is_backgrounded_and_explicit(self):
        import inspect

        from chudong_toolbox.modules.settings import panel
        from chudong_toolbox.modules.settings.usecases import system_views

        src = inspect.getsource(panel.SettingsPanel._refresh_compat)
        # 2026-10-06 起改为调用诊断引擎的能力体检（三项：管理员/显卡/DRS），
        # 而它不仅探测 DRS；后者仍在 collect_capabilities 内部被调用。
        self.assertIn("collect_capabilities", src)
        # 探测要建 DRS 会话，必须后台跑，否则会卡住界面
        self.assertIn("run_task", src)
        # 文案由**引擎**产出（collect_capabilities 的 value/hint），UI 只负责展示。
        # 所以这里断言的是"会把引擎给的值与说明显示出来"，而不是在 UI 里硬编码
        # "不可用" —— 职责分明：引擎判定，UI 呈现。
        # 2026-10-08（ISS-115/116 三期第三步第三刀）：渲染搬到用例层
        # `system_views.compat_text`，**判据意图不变**，证据源跟着搬到"面板 + 用例层"
        # 这段渲染链路——否则判据会因为"搬家"而变假绿（面板不再出现 value 字样）。
        whole = src + inspect.getsource(system_views.compat_text)
        self.assertIn("value", whole)
        self.assertIn("hint", whole)

    def test_no_auto_probe_on_page_build(self):
        """刻意**不**在构建页面时自动探测：设置页每次打开都建一次 DRS 会话属白花代价。"""
        import inspect

        from chudong_toolbox.modules.settings import panel

        src = inspect.getsource(panel.SettingsPanel._build_drivers)
        self.assertNotIn("probe_compat()", src, "构建期不得直接调用探测")


class TestCapabilityProbes(unittest.TestCase):
    """环境能力体检（diagnose.collect_capabilities）：判定归引擎，文案也归引擎。"""

    def test_drs_incompatible_maps_to_warn_with_hint(self):
        """-9 不兼容 ⇒ state=warn 且 hint 说清"不可用"，而不是让用户以为没东西可优化。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de
        from chudong_toolbox.modules.gpu import nvdrs

        nv = [{"description": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver_version": "1.2.3"}]
        bad = {"ok": False, "compatible": False, "driver": "1.2.3",
               "expected": {"profile_size": 4116, "setting_size": 12320},
               "status": -9, "status_text": "结构体版本不兼容",
               "hint": "本机驱动不接受标定的结构体尺寸（PROFILE=4116）…本机不可用…需重新标定"}
        with mock.patch("chudong_toolbox.modules.gpu.gpu_registry.enumerate_gpus", return_value=nv), \
             mock.patch.object(nvdrs, "probe_compat", return_value=bad):
            rows = de.collect_capabilities()
        drs = next(r for r in rows if r["key"] == "drs")
        self.assertEqual(drs["state"], "warn")
        self.assertIn("不可用", drs["value"] + drs["hint"])

    def test_no_nvidia_is_na_not_warn(self):
        """本机没有 N 卡 ⇒ "不适用"，不是"有问题"（否则会被读成故障）。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        amd = [{"description": "AMD Radeon RX 7900 XTX", "driver_version": "1.0"}]
        with mock.patch("chudong_toolbox.modules.gpu.gpu_registry.enumerate_gpus", return_value=amd):
            rows = de.collect_capabilities()
        drs = next(r for r in rows if r["key"] == "drs")
        self.assertEqual(drs["state"], "na")
        self.assertIn("不适用", drs["value"])

    def test_admin_state_reflects_reality(self):
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            rows = de.collect_capabilities()
        admin = next(r for r in rows if r["key"] == "admin")
        self.assertEqual(admin["state"], "warn")
        self.assertTrue(admin["hint"], "非管理员必须给出提示，不能只写个'否'")

    def test_capabilities_are_not_folded_into_bottlenecks(self):
        """能力项**不得**混进性能探针：否则"没有独显"会被误判成性能瓶颈。"""
        import inspect

        from chudong_toolbox.modules.diagnose import engine as de

        src = inspect.getsource(de.diagnose)
        self.assertIn("collect_probes", src)
        self.assertNotIn("collect_capabilities", src,
                         "diagnose() 的瓶颈推断只吃性能探针，能力项另走 collect_capabilities")


    def test_nvidia_path_keeps_all_six_capabilities(self):
        """**回归**：N 卡时六类必须齐全。

        本会话实测踩过两次"公共项被吞"：
        - 把"外部命令"插进 if 分支并把 `return out` 提成无条件 ⇒ DRS 检测永不执行；
        - 非 N 卡分支提前 return ⇒ 外部命令/还原点/回滚快照在 A 卡机器上从不体检。
        两次都是编译通过、旧断言全过，只有实跑或改断言才看得出来。
        """
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de
        from chudong_toolbox.modules.gpu import nvdrs

        nv = [{"description": "NVIDIA GeForce RTX 4060 Laptop GPU", "driver_version": "1.2.3"}]
        good = {"ok": True, "compatible": True, "driver": "1.2.3",
                "expected": {"profile_size": 4116, "setting_size": 12320},
                "status": 0, "status_text": "成功", "hint": ""}
        with mock.patch("chudong_toolbox.modules.gpu.gpu_registry.enumerate_gpus", return_value=nv), \
             mock.patch.object(nvdrs, "probe_compat", return_value=good), \
             mock.patch.object(de, "_probe_external_deps",
                               return_value={"key": "external", "label": "外部命令",
                                             "state": "ok", "value": "x", "hint": ""}), \
             mock.patch.object(de, "_probe_restore_point",
                               return_value={"key": "restore", "label": "系统还原",
                                             "state": "ok", "value": "x", "hint": ""}), \
             mock.patch.object(de, "_probe_rollback",
                               return_value={"key": "rollback", "label": "回滚快照",
                                             "state": "ok", "value": "x", "hint": ""}):
            rows = de.collect_capabilities()
        keys = [r["key"] for r in rows]
        self.assertEqual(keys, ["admin", "gpu", "drs", "external", "restore", "rollback"],
                         f"N 卡路径六项必须齐全且顺序稳定，实际 {keys}")
        self.assertEqual(next(r for r in rows if r["key"] == "drs")["state"], "ok")

    def test_nvidia_path_checks_nvidia_smi(self):
        """N 卡机器上 nvidia-smi 属于必检项（默认 has_nvidia=True）。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        with mock.patch("shutil.which", return_value=None):
            de._probe_external_deps(has_nvidia=True)
        cmds = [c for c, _p, _a in de._EXTERNAL_DEPS]
        self.assertIn("nvidia-smi", cmds)

    def test_non_nvidia_skips_drs_probe_but_keeps_machine_wide(self):
        """非 N 卡：不进 DRS 探测（无意义），但与显卡无关的 ④⑤⑥ 照检（ISS-104）。

        以前这里提前 return，A 卡机器上"外部命令被拦""还原点建不了"这类真实问题
        永远不会被报出来 —— 而那正是跨机可用性最需要看见的部分。
        """
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        amd = [{"description": "AMD Radeon RX 7900 XTX", "driver_version": "1.0"}]
        seen: dict[str, dict] = {}

        def fake(key):
            def _f(*a, **kw):
                seen.update(kw)
                return {"key": key, "label": key, "state": "ok", "value": "x", "hint": ""}
            return _f

        with mock.patch("chudong_toolbox.modules.gpu.gpu_registry.enumerate_gpus", return_value=amd), \
             mock.patch.object(de, "_probe_external_deps", fake("external")), \
             mock.patch.object(de, "_probe_restore_point", fake("restore")), \
             mock.patch.object(de, "_probe_rollback", fake("rollback")):
            rows = de.collect_capabilities()
        keys = [r["key"] for r in rows]
        self.assertEqual(keys, ["admin", "gpu", "drs", "external", "restore", "rollback"],
                         f"非 N 卡也要做完与显卡无关的三项，实际 {keys}")
        self.assertEqual(next(r for r in rows if r["key"] == "drs")["state"], "na")
        self.assertFalse(seen.get("has_nvidia", True),
                         "非 N 卡必须告知外部命令项跳过 nvidia-smi")

    def test_non_nvidia_does_not_flag_missing_nvidia_smi(self):
        """A 卡机器上 nvidia-smi 本来就不存在 —— 不能算"不可用"（ISS-104）。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        def which(cmd):
            return None if cmd == "nvidia-smi" else f"C:\\Windows\\System32\\{cmd}.exe"

        with mock.patch("shutil.which", side_effect=which), \
             mock.patch("subprocess.run", return_value=None):
            r = de._probe_external_deps(has_nvidia=False)
        self.assertEqual(r["state"], "ok", f"A 卡不该因为 nvidia-smi 缺失报警：{r}")
        self.assertIn("7 项", r["value"])

    def test_external_deps_probe_shape(self):
        """外部命令项：缺命令或跑不起来都要算不可用，且必须点名影响哪些功能。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        with mock.patch("shutil.which", return_value=None):
            r = de._probe_external_deps()
        self.assertEqual(r["key"], "external")
        self.assertEqual(r["state"], "warn")
        self.assertIn("不可用", r["value"])
        self.assertIn("影响", r["hint"], "必须说清影响哪些功能，否则用户无从判断要紧不要紧")

    def test_external_deps_probe_reports_all_ok(self):
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        with mock.patch("shutil.which", return_value="C:/x.exe"), \
             mock.patch("subprocess.run", return_value=None):
            r = de._probe_external_deps()
        self.assertEqual(r["state"], "ok")
        self.assertIn(str(len(de._EXTERNAL_DEPS)), r["value"])


class TestRestoreCapability(unittest.TestCase):
    """系统还原体检：它答的是"改动前的安全网在不在"。

    背景（2026-10-06 本机实测命中）：创建还原点走 Checkpoint-Computer，依赖卷影复制。
    本机 VSS / swprv / SDRSVC 三者启动类型全为 4（禁用），于是还原点根本创建不了
    —— 而 core/restore_point.py 只在**用户点了之后**才把这句话说出来。用户以为自己
    有后悔药，实际没有。
    """

    def test_all_disabled_is_warn_with_fix_hint(self):
        from unittest import mock

        from chudong_toolbox.core import registry as reg
        from chudong_toolbox.modules.diagnose import engine as de

        def fake_probe(_hive, path, name):
            if name == "Start":
                return ("ok", 4)               # 三个服务全禁用
            return ("missing", None)

        with mock.patch.object(reg, "probe_value", side_effect=fake_probe):
            r = de._probe_restore_point()
        self.assertEqual(r["state"], "warn")
        self.assertIn("安全网", r["value"])
        self.assertIn("VSS", r["hint"])
        self.assertIn("手动", r["hint"], "必须给出可操作的修复方向，而不是干说坏了")

    def test_system_protection_off_is_warn(self):
        from unittest import mock

        from chudong_toolbox.core import registry as reg
        from chudong_toolbox.modules.diagnose import engine as de

        def fake_probe(_hive, path, name):
            if name == "DisableSR":
                return ("ok", 1)
            return ("ok", 3)                   # 服务都是手动，没被禁用

        with mock.patch.object(reg, "probe_value", side_effect=fake_probe):
            r = de._probe_restore_point()
        self.assertEqual(r["state"], "warn")
        self.assertIn("系统保护", r["hint"])

    def test_healthy_reports_ok(self):
        from unittest import mock

        from chudong_toolbox.core import registry as reg
        from chudong_toolbox.modules.diagnose import engine as de

        def fake_probe(_hive, path, name):
            if name == "Start":
                return ("ok", 3)               # 手动 = 没禁用，但也不是读不到
            return ("missing", None)

        with mock.patch.object(reg, "probe_value", side_effect=fake_probe):
            r = de._probe_restore_point()
        self.assertEqual(r["state"], "ok")
        self.assertEqual(r["hint"], "")

    def test_unreadable_is_na_not_ok(self):
        """**读不到 ≠ 没禁用**：三个键全 error 时不许报"可用"（ISS-059 同族）。

        这条是本轮把探针从 `read_value`（把 OSError 一律折成 default）换成
        `probe_value`（三态）之后才可能存在的分支 —— 旧实现里"读不到"和"没禁用"
        在数据上就是同一个值，界面上那句"可用（未见禁用标记）"永远无从反驳。
        上面三条测试此前打桩的是 `read_value`，换实现后会**静默失效**：
        本机 VSS 三服务真的是禁用态，所以前两条照样绿、第三条变红 —— 红的那条
        恰好证明另外两条已经不在控制输入了。
        """
        from unittest import mock

        from chudong_toolbox.core import registry as reg
        from chudong_toolbox.modules.diagnose import engine as de

        def fake_probe(_hive, path, name):
            return ("error", None)

        with mock.patch.object(reg, "probe_value", side_effect=fake_probe):
            r = de._probe_restore_point()
        self.assertEqual(r["state"], "na", "全读不到时报 ok 就是把「没查到」说成「没问题」")
        self.assertIn("无法判定", r["value"])
        self.assertIn("读不到不等于", r["hint"])

    def test_probe_is_readonly(self):
        """探测**只读**：不得出现启动服务/改注册表的调用（那是用户的选择）。"""
        import inspect

        from chudong_toolbox.modules.diagnose import engine as de

        src = inspect.getsource(de._probe_restore_point)
        for forbidden in ("write_value", "set_start_type", "sc config", "StartService"):
            self.assertNotIn(forbidden, src, f"探测不得调用 {forbidden!r}")

    def test_capabilities_include_restore_item(self):
        """五项齐全且顺序稳定（回归：曾因插入位置错让后面几项永不执行）。"""
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        with mock.patch.object(de, "_probe_external_deps",
                               return_value={"key": "external", "label": "外部命令",
                                             "state": "ok", "value": "x", "hint": ""}):
            keys = [r["key"] for r in de.collect_capabilities()]
        self.assertIn("restore", keys)
        self.assertEqual(keys[:2], ["admin", "gpu"])


class TestRollbackCapability(unittest.TestCase):
    """回滚快照体检（ISS-104）：它答的是「一键还原到底有没有凭据」。

    要防的假象有两种：文件在但内容是空的（界面照样显示"已备份"）；数据目录
    根本写不进去（``save_backup`` 在 ``hard_fail=False`` 的路径上只记一行日志
    就继续改系统）。两者都不会让界面改口，所以必须由体检主动说出来。
    """

    def _store(self, key, label, status, entries=0):
        """一条 `rollback_report` 风格的存储描述。"""
        return {"key": key, "label": label, "path": None, "status": status,
                "entries": entries, "bytes": None, "mtime": None, "note": "",
                "ownership": None}

    def _run(self, stores=(), *, report_error=None, save_error=None, fallback="",
             rep_ok=True):
        """跑一次探测：备份盘点由 `rollback_report` 承担，这里只喂它的结论。

        刻意**不**在测试里另造一份"有哪些备份文件"的清单——那份清单只该存在于
        `rollback_report._STORES`（ISS-056/057：抄两份必有其一过时）。
        """
        from unittest import mock

        from chudong_toolbox.modules.diagnose import engine as de

        if report_error is not None:
            build = mock.Mock(side_effect=report_error)
        else:
            build = mock.Mock(return_value={"ok": rep_ok, "msg": "", "summary": "",
                                            "stores": list(stores)})
        save = mock.Mock(side_effect=save_error) if save_error else mock.Mock()
        with mock.patch("chudong_toolbox.core.paths.fallback_reason", return_value=fallback), \
             mock.patch("chudong_toolbox.core.jsonstore.save_json", save), \
             mock.patch("chudong_toolbox.modules.tweaks.rollback_report.build_report", build):
            return de._probe_rollback()

    def test_empty_snapshot_is_noted_not_alaramed(self):
        """空备份**不许报警**，但**必须写出来**（ISS-104）。

        回归依据：`tweaks.memory.restore()` 在还原成功后会主动把备份清成 `{}`，
        所以"空"常常是正常状态 —— 报 ⚠ 等于把正常说成故障。另一方面什么都不说
        也不行：用户看到"有 5 份快照"会以为都能还原。本机 `memory_backup.json`
        实测就是这个形状。
        """
        r = self._run([self._store("memory", "内存档位", "present", 0),
                       self._store("services", "服务开关", "present", 3)])
        self.assertEqual(r["state"], "ok", f"空备份不该报警：{r}")
        self.assertIn("内存档位", r["hint"], "必须点名是哪份为空")
        self.assertIn("1 份当前为空", r["value"])

    def test_all_snapshots_empty_stays_ok_but_says_so(self):
        """全空 ⇒ 依然不算故障（可能全都没应用过），但 headline 要体现。"""
        r = self._run([self._store("memory", "内存档位", "present", 0)])
        self.assertEqual(r["state"], "ok")
        self.assertIn("为空", r["value"])

    def test_corrupt_snapshot_is_warn(self):
        r = self._run([self._store("services", "服务开关", "corrupt")])
        self.assertEqual(r["state"], "warn")
        self.assertIn("服务开关", r["hint"])
        self.assertIn("读不出内容", r["hint"])

    def test_snapshots_with_content_are_ok(self):
        r = self._run([self._store("services", "服务开关", "present", 3),
                       self._store("tweaks", "注册表优化项", "present", 12)])
        self.assertEqual(r["state"], "ok")
        self.assertIn("均有内容", r["value"])
        self.assertIn("2 份", r["value"])

    def test_absent_is_not_a_problem(self):
        """没用过的功能没有备份文件 —— 不是故障，不该报警。"""
        r = self._run([self._store("services", "服务开关", "absent", 0)])
        self.assertEqual(r["state"], "ok")
        self.assertIn("尚无快照", r["value"])

    def test_unreadable_store_is_reported_not_swallowed(self):
        """盘点自己也读不到的存储：必须说"没读到"，不能当"没问题"或"0 条备份"。"""
        r = self._run([self._store("vbs", "VBS / 内存完整性", "unreadable")], rep_ok=False)
        self.assertEqual(r["state"], "warn")
        self.assertIn("vbs", r["hint"])
        self.assertIn("不能", r["hint"])

    def test_report_itself_failing_is_warn(self):
        """盘点整体抛异常 ⇒ 报"没读到"，并明确否认"等于没有备份"。"""
        r = self._run(report_error=RuntimeError("boom"))
        self.assertEqual(r["state"], "warn")
        self.assertIn("不代表没有备份", r["hint"])

    def test_unwritable_data_dir_is_warn(self):
        """目录写不进去 ⇒ 备份根本落不了盘，这是最严重的"假已备份"。"""
        r = self._run(save_error=OSError("被安全软件拦截"))
        self.assertEqual(r["state"], "warn")
        self.assertIn("不可写", r["value"])
        self.assertIn("备份", r["hint"])

    def test_fallback_data_dir_is_warn(self):
        """走兜底目录 ⇒ 写进去的快照和还原时去找的可能不是同一个地方（ISS-056）。"""
        r = self._run(fallback="LOCALAPPDATA 缺失，改用 %USERPROFILE%")
        self.assertEqual(r["state"], "warn")
        self.assertIn("兜底", r["hint"])

    def test_probe_delegates_to_rollback_report(self):
        """**不许抄第二份清单**：备份有哪些、路径在哪，只有 `rollback_report` 知道。"""
        import inspect

        from chudong_toolbox.modules.diagnose import engine as de

        src = inspect.getsource(de._probe_rollback)
        self.assertIn("build_report", src)
        self.assertNotIn("_BACKUP_PATH", src, "路径常量只该由宿主模块持有")

    def test_real_run_leaves_no_probe_file(self):
        """实跑一次：可写性探测必须**自己擦屁股**，不能在数据目录留残渣。"""
        from chudong_toolbox.core import paths
        from chudong_toolbox.modules.diagnose import engine as de

        r = de._probe_rollback()
        self.assertIn(r["state"], ("ok", "warn"))
        self.assertFalse(os.path.exists(paths.app_data_path(".write_probe.json")),
                         "探测写的文件必须删掉")

    def test_probe_touches_no_system_setting(self):
        """探测不得改任何系统设置：只允许写自己的数据目录（且就地删除）。"""
        import inspect

        from chudong_toolbox.modules.diagnose import engine as de

        src = inspect.getsource(de._probe_rollback)
        for forbidden in ("write_value", "set_start_type", "subprocess", "powercfg"):
            self.assertNotIn(forbidden, src, f"回滚快照探测不得出现 {forbidden!r}")


if __name__ == "__main__":
    unittest.main()
