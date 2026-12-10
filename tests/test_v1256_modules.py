"""v1.2.56 新增模块（sched / color / power.unlock）的纯逻辑单测。

约定：本文件必须在任何 `chudong_toolbox` 导入**之前** `import _env_guard`
（AGENTS §3 硬约束 9）——否则会往玩家真实 `%LOCALAPPDATA%\\烬工具箱\\` 写数据。

不碰真实系统：不写注册表、不写 Gamma Ramp、不改任何进程的调度。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.modules.color import engine as color_engine  # noqa: E402
from chudong_toolbox.modules.power import unlock as power_unlock  # noqa: E402
from chudong_toolbox.modules.sched import engine as sched_engine  # noqa: E402


# ---------------------------------------------------------------- 色彩

class TestColorRamp(unittest.TestCase):
    def test_neutral_settings_produce_identity_like_ramp(self):
        ramp = color_engine.build_gamma_ramp(color_engine.ColorSettings())
        self.assertEqual(len(ramp), 768)
        self.assertEqual(ramp[0], 0)
        self.assertEqual(ramp[255], 65535)
        self.assertTrue(all(ramp[i] <= ramp[i + 1] for i in range(255)))

    def test_ramp_is_monotonic_under_adjustments(self):
        settings = color_engine.ColorSettings(
            vibrance=70,
            channels={
                "all": color_engine.ChannelValues(brightness=10, contrast=120, gamma=110),
                "R": color_engine.ChannelValues(brightness=5, contrast=105, gamma=100),
                "G": color_engine.ChannelValues(),
                "B": color_engine.ChannelValues(brightness=-5),
            },
        )
        ramp = color_engine.build_gamma_ramp(settings)
        for channel in range(3):
            chunk = ramp[channel * 256:(channel + 1) * 256]
            self.assertTrue(all(chunk[i] <= chunk[i + 1] for i in range(255)),
                            f"通道 {channel} 非单调")

    def test_normalized_clamps_out_of_range(self):
        s = color_engine.ColorSettings(
            vibrance=999,
            channels={"all": color_engine.ChannelValues(brightness=-999, contrast=0, gamma=0)},
        ).normalized()
        self.assertEqual(s.vibrance, color_engine.VIBRANCE_MAX)
        self.assertEqual(s.channels["all"].brightness, -100)
        self.assertEqual(s.channels["all"].contrast, 1)
        self.assertEqual(s.channels["all"].gamma, 1)
        # 缺失通道自动补齐，不 KeyError
        self.assertIn("R", s.channels)

    def test_vendor_id_parsing(self):
        self.assertEqual(color_engine.parse_vendor_id(r"PCI\VEN_10DE&DEV_1234"), 0x10DE)
        self.assertEqual(color_engine.parse_vendor_id(r"PCI\VEN_1002&DEV_1"), 0x1002)
        self.assertIsNone(color_engine.parse_vendor_id("no vendor here"))

    def test_bridge_unavailable_when_path_missing(self):
        bridge = color_engine.AmdBridge(dll_path=os.path.join(tempfile.gettempdir(), "nope_xyz.dll"))
        self.assertFalse(bridge.available())
        with self.assertRaises(color_engine.ColorError):
            bridge.set_saturation(50)

    def test_bridge_rejects_out_of_range_saturation(self):
        bridge = color_engine.AmdBridge(dll_path=os.path.join(tempfile.gettempdir(), "nope_xyz.dll"))
        with self.assertRaises(ValueError):
            bridge.set_saturation(101)


# ---------------------------------------------------------------- 调度

class TestSchedEngine(unittest.TestCase):
    def test_priority_tables_sane(self):
        self.assertEqual(sched_engine.PRIORITY_CLASSES["标准"], 0x20)
        self.assertEqual(sched_engine.PRIORITY_CLASSES["高"], 0x80)
        self.assertEqual(sched_engine.PRIORITY_CLASSES["实时"], 0x100)
        self.assertEqual(sched_engine.IO_PRIORITY_LEVELS["标准"], 2)
        # 内存优先级刻意不含 0（本机实测 VERY_LOW 返回 ERROR_INVALID_PARAMETER）
        self.assertNotIn(0, sched_engine.MEMORY_PRIORITY_LEVELS.values())
        self.assertEqual(sched_engine.MEMORY_PRIORITY_LEVELS["标准"], 5)

    def test_label_of(self):
        self.assertEqual(sched_engine.label_of(sched_engine.PRIORITY_CLASSES, 32), "标准")
        self.assertEqual(sched_engine.label_of(sched_engine.PRIORITY_CLASSES, None), "—")
        self.assertEqual(sched_engine.label_of(sched_engine.PRIORITY_CLASSES, 12345), "12345")

    def test_list_processes_excludes_self(self):
        procs = sched_engine.list_processes()
        self.assertTrue(procs)
        self.assertNotIn(os.getpid(), [p["pid"] for p in procs])
        self.assertTrue(all("name" in p and "pid" in p for p in procs))

    def test_apply_without_any_setting_is_rejected(self):
        out = sched_engine.apply(os.getpid())
        self.assertFalse(out["ok"])
        self.assertIn("没有选择", out["msg"])

    def test_read_state_has_all_keys(self):
        state = sched_engine.read_state(os.getpid())
        for key in ("priority", "io", "memory", "affinity", "error"):
            self.assertIn(key, state)
        self.assertFalse(state["error"], state["error"])

    # --- 合成拓扑 ---------------------------------------------------------
    #
    # 本机是 AMD 7945HX：单处理器组、EfficiencyClass 全 0、两个 CCD。
    # ⇒ "跨组" 与 "P/E 两档" 这两条分支在真机上**永远走不到**，只能靠合成拓扑钉住。
    # （把只有合成证据这件事写清楚，比让人误以为本机验过要诚实。）

    @staticmethod
    def _threads(count: int = 4, group: int = 0, eff: int = 0, start: int = 0) -> list[dict]:
        return [{"cpu_set_id": 256 + start + i, "group": group, "logical": start + i,
                 "core": (start + i) // 2, "efficiency": eff,
                 "physical_index": (start + i) // 2, "thread_index": (start + i) % 2,
                 "is_hyperthread": (start + i) % 2 == 1} for i in range(count)]

    @staticmethod
    def _two_groups() -> list[dict]:
        return TestSchedEngine._threads(64, group=0) + TestSchedEngine._threads(64, group=1)

    # --- 跨处理器组必须被拒（ISS-085） ------------------------------------

    def test_affinity_writable_allows_single_group(self):
        ok, why = sched_engine.affinity_writable(self._threads(32))
        self.assertTrue(ok)
        self.assertEqual(why, "")

    def test_affinity_writable_refuses_cross_group(self):
        ok, why = sched_engine.affinity_writable(self._two_groups())
        self.assertFalse(ok)
        # 拒绝的理由必须把**为什么**说清（编号歧义 + 读不回），不能只说"不支持"
        self.assertIn("处理器组", why)
        self.assertIn("回读", why)

    def test_write_affinity_refuses_before_opening_the_process(self):
        from unittest import mock

        th = self._threads(4) + self._threads(4, group=1)
        with mock.patch.object(sched_engine, "_open_process",
                               side_effect=AssertionError("拒绝之后不该碰进程句柄")):
            with self.assertRaises(ValueError) as cm:
                sched_engine._write_affinity(4321, [0, 1], th)
        self.assertIn("处理器组", str(cm.exception))

    def test_write_affinity_rejects_unknown_logical(self):
        """改前形态是 `if n in by_logical` 静默跳过：点 2 个核只绑 1 个，照样"成功"。"""
        from unittest import mock

        with mock.patch.object(sched_engine, "_open_process") as op:
            with self.assertRaises(ValueError) as cm:
                sched_engine._write_affinity(4321, [0, 99], self._threads(4))
        self.assertIn("99", str(cm.exception))
        op.assert_not_called()

    # --- 分组口径（界面与一键方案都问它要） --------------------------------

    def test_efficiency_classes_groups_by_class(self):
        classes = sched_engine.efficiency_classes(
            self._threads(4, eff=255) + self._threads(8, eff=166, start=4))
        self.assertEqual(sorted(classes), [166, 255])
        self.assertEqual(classes[255], [0, 1, 2, 3])
        self.assertEqual(classes[166], list(range(4, 12)))

    def test_preferred_group_prefers_ccd_and_sorts_members(self):
        """叫哪个 CCD 由**枚举顺序**决定，组内逻辑处理器编号一律排序。

        （第一版我把这条写反了：以为 label 跟着编号最小的那组走。红下来才看清
        代码说的是"第 0 个被枚举到的 CCD"——两种口径都合理，但只有一种是真的，
        测试必须钉住真的那个。）
        """
        label, members = sched_engine.preferred_group(
            self._threads(8), ccds=[[4, 5, 6, 7], [0, 1, 2, 3]])
        self.assertEqual(label, "CCD 0")
        self.assertEqual(members, [4, 5, 6, 7])       # 组内排序，不照抄传入顺序

    def test_preferred_group_skips_leading_empty_ccd(self):
        label, members = sched_engine.preferred_group(self._threads(4), ccds=[[], [2, 3]])
        self.assertEqual(label, "CCD 1")
        self.assertEqual(members, [2, 3])

    def test_preferred_group_uses_top_efficiency_class_when_no_ccd(self):
        th = self._threads(4, eff=255) + self._threads(8, eff=166, start=4)
        label, members = sched_engine.preferred_group(th, ccds=[])
        self.assertIn("性能核", label)
        self.assertIn("255", label)                   # 名字里带原始等级号，不让人猜
        self.assertEqual(members, [0, 1, 2, 3])

    def test_preferred_group_single_class_returns_everything(self):
        label, members = sched_engine.preferred_group(self._threads(6), ccds=[])
        self.assertEqual(label, "全部核心")
        self.assertEqual(len(members), 6)


# ---------------------------------------------------------------- 电源解锁

class TestPowerUnlockModel(unittest.TestCase):
    def _node(self, attributes):
        return power_unlock.PowerSettingNode("sg", "st", "别名", "名称", attributes)

    def test_hidden_only_when_bit0_set(self):
        self.assertTrue(self._node(1).hidden)
        self.assertTrue(self._node(3).hidden)
        self.assertFalse(self._node(2).hidden)
        self.assertFalse(self._node(0).hidden)
        self.assertFalse(self._node(None).hidden)

    def test_clear_mode_targets_only_hidden(self):
        self.assertEqual(self._node(1).target(False), 0)
        self.assertEqual(self._node(3).target(False), 2)
        self.assertIsNone(self._node(2).target(False))
        self.assertIsNone(self._node(None).target(False))
        self.assertIsNone(self._node(0).target(False))

    def test_force_mode_targets_everything_not_visible(self):
        self.assertEqual(self._node(1).target(True), 2)
        self.assertEqual(self._node(0).target(True), 2)
        self.assertEqual(self._node(None).target(True), 2)
        self.assertIsNone(self._node(2).target(True))

    def test_key_path_uses_root(self):
        self.assertTrue(self._node(1).key_path.startswith(power_unlock.POWER_SETTINGS_ROOT))

    def test_resolve_name_passthrough_for_plain_text(self):
        self.assertEqual(power_unlock.resolve_name("处理器电源管理"), "处理器电源管理")
        self.assertEqual(power_unlock.resolve_name(""), "")

    def test_scan_is_read_only_and_shape(self):
        """scan 只读：不得改动备份文件，且必须给出改动面统计。"""
        before = power_unlock.backup_count()
        out = power_unlock.scan()
        self.assertTrue(out["ok"])
        for key in ("total", "hidden", "visible", "missing", "other",
                    "clear_targets", "force_targets"):
            self.assertIn(key, out)
        self.assertEqual(out["clear_targets"], out["hidden"])
        self.assertGreaterEqual(out["force_targets"], out["clear_targets"])
        self.assertEqual(power_unlock.backup_count(), before, "scan 不该动备份")

    def test_restore_without_backup_refuses(self):
        """没有备份时必须拒绝，而不是用猜测值硬写。"""
        if power_unlock.has_backup():
            self.skipTest("本机已有真实解锁备份，跳过（避免误清用户数据）")
        out = power_unlock.restore()
        self.assertFalse(out["ok"])
        self.assertIn("没有解锁备份", out["msg"])


class TestSchedSnapshotCoversEveryKnob(unittest.TestCase):
    """回归：只改优先级 / I/O / 内存时也必须落「改动前快照」。

    `apply()` 原先只在 `logicals is not None` 时才写 `sched_state.json`，而
    `restore(pid)` 完全依赖那份快照 ⇒ 用户不勾 CPU 亲和性、只把游戏进程调成「高」
    优先级，进程确实被改过了，点「恢复」却得到「没有该进程的改动前快照」，
    本工具再也恢复不了它（只能等进程自己退出）。
    """

    PID = 4321
    ORIGINAL = {"affinity": 0x0F, "priority": 0x20, "io": 2, "memory": 5}

    def _apply(self, threads=None, **kw):
        from unittest import mock

        from chudong_toolbox.modules.audit import engine as au

        cur = dict(self.ORIGINAL)
        state: dict = {}
        writes: list = []

        def make(field, tag):
            def w(pid, value):
                writes.append((tag, value))
                cur[field] = value
                return True
            return w

        def w_affinity(pid, logicals, threads):
            mask = 0
            for lg in logicals:
                mask |= 1 << lg
            writes.append(("affinity", mask))
            cur["affinity"] = mask
            return True

        threads = threads or [{"logical": i, "ccx": 0, "ccd": 0, "group": 0} for i in range(4)]

        # `_load_state` 必须返回**副本**：若返回 state 本身，apply() 里的
        # `data.setdefault(...)` 与 save() 里的 `state.clear()` 作用在同一对象上，
        # 测试会在自己的夹具里把快照抹掉（第一版就栽在这，误报成产品缺陷）。
        def load():
            return {k: (dict(v) if isinstance(v, dict) else v) for k, v in state.items()}

        def save(data):
            state.update({k: (dict(v) if isinstance(v, dict) else v)
                          for k, v in data.items()})
            return True

        # ISS-211：必须把 `_process_start_time` 也 mock 掉。`proc_state_key()` 会读真实
        # 进程创建时间，能读到就用 `pid@start` 复合键；本机恰好存在同号 PID 时，下面
        # 按纯 pid 取快照的断言会全红，且随机器上跑了什么进程而飘（实测 PID 4321）。
        with mock.patch.object(au, "log_change", return_value=True), \
                mock.patch.object(sched_engine, "read_state", side_effect=lambda pid: dict(cur)), \
                mock.patch.object(sched_engine, "_load_state", side_effect=load), \
                mock.patch.object(sched_engine, "_save_state", side_effect=save), \
                mock.patch.object(sched_engine, "_process_name", return_value="game.exe"), \
                mock.patch.object(sched_engine, "_process_start_time", return_value=None), \
                mock.patch.object(sched_engine, "cpu_threads", return_value=threads), \
                mock.patch.object(sched_engine, "_write_affinity", side_effect=w_affinity), \
                mock.patch.object(sched_engine, "_write_priority", side_effect=make("priority", "priority")), \
                mock.patch.object(sched_engine, "_write_io", side_effect=make("io", "io")), \
                mock.patch.object(sched_engine, "_write_memory", side_effect=make("memory", "memory")):
            out = sched_engine.apply(self.PID, **kw)
        return out, dict(state), writes, cur

    def test_priority_only_still_writes_the_before_snapshot(self):
        out, state, writes, _ = self._apply(priority=0x80)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(writes, [("priority", 0x80)])
        entry = state.get(str(self.PID))
        self.assertIsNotNone(entry, "只改优先级时没落改动前快照 ⇒ restore 无从恢复")
        self.assertEqual(entry["priority"], self.ORIGINAL["priority"])

    def test_io_and_memory_only_snapshot_too(self):
        for kw in ({"io": 0}, {"memory": 1}):
            with self.subTest(**kw):
                out, state, _, _ = self._apply(**kw)
                self.assertTrue(out["ok"], out["msg"])
                self.assertIn(str(self.PID), state)

    def test_affinity_path_unchanged(self):
        """防"修过头"：亲和性路径本来就会落快照，且存的是原掩码。"""
        out, state, writes, _ = self._apply(logicals=[0, 1])
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(state[str(self.PID)]["affinity"], self.ORIGINAL["affinity"])
        self.assertIn(("affinity", 0b0011), writes)

    def test_cross_group_apply_refuses_before_the_snapshot(self):
        """守卫必须在**落快照之前**：否则台账里多出一条"本工具改过"的记录，
        而它什么都没改，用户点「恢复」会去还原一个从没被改过的进程。

        把 `affinity_writable` 的检查挪到 `_save_state` 之后，这条立刻红。
        """
        th = TestSchedEngine._two_groups()
        out, state, writes, cur = self._apply(threads=th, logicals=[0, 1])
        self.assertFalse(out["ok"])
        self.assertIn("处理器组", out["msg"])
        self.assertEqual(writes, [], "被拒的这笔仍然动了写接口")
        self.assertEqual(state, {}, "被拒的这笔落了改动前快照")
        self.assertEqual(cur["affinity"], self.ORIGINAL["affinity"])

    def test_restore_uses_that_snapshot(self):
        from unittest import mock

        _, state, _, _ = self._apply(priority=0x80)
        self.assertIn(str(self.PID), state)
        restored: list = []
        cur = dict(self.ORIGINAL, priority=0x80)

        def w(field):
            def inner(pid, value):
                restored.append((field, value))
                cur[field] = value
                return True
            return inner

        with mock.patch.object(sched_engine, "_load_state",
                               side_effect=lambda: {k: dict(v) for k, v in state.items()}), \
                mock.patch.object(sched_engine, "_save_state",
                                  side_effect=lambda d: state.update(d) or True), \
                mock.patch.object(sched_engine, "read_state", side_effect=lambda pid: dict(cur)), \
                mock.patch.object(sched_engine, "_write_priority", new=w("priority")), \
                mock.patch.object(sched_engine, "_write_io", new=w("io")), \
                mock.patch.object(sched_engine, "_write_memory", new=w("memory")), \
                mock.patch.object(sched_engine, "_restore_affinity",
                                  side_effect=lambda pid, m: restored.append(("affinity", m)) or True), \
                mock.patch.object(sched_engine, "_process_name", return_value="game.exe"), \
                mock.patch.object(sched_engine, "_process_start_time", return_value=None):
            r = sched_engine.restore(self.PID)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual([v for f, v in restored if f == "priority"],
                         [self.ORIGINAL["priority"]], "恢复必须写回快照里的原优先级")


class TestColorApplyRefusesWithoutBackup(unittest.TestCase):
    """ISS-048：没有落盘的原始曲线就不许改 Gamma Ramp（与 restore() 的规矩对齐）。

    `read_original()` 被驱动拒绝、或 `_save_state()` 落盘失败时，快照里不会有那台设备；
    而 `restore()` 对没有快照的设备是明确拒写的 ⇒ 应用侧若照样写，用户就得到一台
    "被改过且再也恢复不了"的显示器（传全 0 会让屏幕全黑，所以更不能靠猜默认值兜底）。
    """

    DEVICES = ["\\\\.\\DISPLAY1", "\\\\.\\DISPLAY2"]

    def _apply(self, known):
        from unittest import mock

        state = {"devices": {d: "AAAA" for d in known}}
        written: list = []
        with mock.patch.object(color_engine, "active_devices", return_value=list(self.DEVICES)), \
                mock.patch.object(color_engine, "_load_state", return_value=state), \
                mock.patch.object(color_engine, "snapshot_original",
                                  return_value={"saved": len(known), "total": len(known)}), \
                mock.patch.object(color_engine, "_write_ramp",
                                  side_effect=lambda d, v: written.append(d) or True):
            out = color_engine.apply(color_engine.ColorSettings())
        return out, written

    def test_all_devices_backed_up_are_applied(self):
        out, written = self._apply(self.DEVICES)
        self.assertTrue(out["ok"], out["msg"])
        self.assertEqual(written, self.DEVICES)

    def test_device_without_snapshot_is_skipped_not_written(self):
        out, written = self._apply([self.DEVICES[0]])
        self.assertEqual(written, [self.DEVICES[0]], "没快照的设备被写了 ⇒ 无法恢复")
        self.assertTrue(out["ok"])
        self.assertIn("取不到原始曲线", out["msg"])
        self.assertIn("已拒绝改动", out["msg"])

    def test_no_snapshot_at_all_fails_loudly(self):
        out, written = self._apply([])
        self.assertEqual(written, [])
        self.assertFalse(out["ok"])
        self.assertIn("取不到原始曲线", out["msg"],
                      "全军覆没时不能只报笼统的「拒绝写入」，那会把原因指向驱动/HDR")


class TestBridgeStaticVerification(unittest.TestCase):
    """桥的静态校验与版本握手：不加载第三方二进制也能判断"这是不是那个桥"。

    动因：`AmdBridge.available()` 原先只看文件在不在，页面却写「桥已就绪」——
    指错文件（x86 版、改名的无关 DLL）也说就绪，直到用户点"应用"才在 WinDLL 那步炸。
    """

    def _own_extension_module(self):
        """拿一个本机一定存在的真 PE（Python 自己的 .pyd）做正向夹具。

        不能把第三方桥 DLL 塞进仓库当夹具，而 `_ctypes.pyd` 每次跑测试都在，
        它的导出 `PyInit__ctypes` 是确定的 ⇒ 解析器"能不能读出真东西"有实证。
        """
        import _ctypes

        return _ctypes.__file__

    def test_pe_exports_reads_a_real_pe(self):
        path = self._own_extension_module()
        info = color_engine.pe_exports(path)
        self.assertIsNotNone(info, f"解析真实 PE 失败：{path}")
        self.assertEqual(info["machine"], 0x8664, "CPython 的扩展模块应是 x64")
        self.assertIn("PyInit__ctypes", info["names"], info["names"][:8])

    def test_pe_exports_rejects_junk(self):
        import os
        import tempfile

        for label, blob in (("空文件", b""), ("垃圾字节", os.urandom(4096)),
                            ("MZ 但后面全废", b"MZ" + bytes(4090))):
            with self.subTest(label):
                fd, path = tempfile.mkstemp(suffix=".dll")
                os.close(fd)
                try:
                    with open(path, "wb") as fh:
                        fh.write(blob)
                    self.assertIsNone(color_engine.pe_exports(path))
                finally:
                    os.unlink(path)

    def test_verify_bridge_missing_file(self):
        r = color_engine.verify_bridge(r"D:\__不存在__\amd_color_bridge.dll")
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "未找到文件")

    def test_verify_bridge_rejects_valid_but_wrong_pe(self):
        """真 PE 但不是那个桥 ⇒ 必须点名缺哪些符号，不能因为"能解析"就放行。"""
        r = color_engine.verify_bridge(self._own_extension_module())
        self.assertFalse(r["ok"], "任何能解析的 DLL 都被认成桥 ⇒ 校验等于没做")
        self.assertIn("缺少导出符号", r["reason"])
        for sym in color_engine.BRIDGE_REQUIRED_EXPORTS:
            self.assertIn(sym, r["reason"])

    def test_verify_bridge_decision_table(self):
        """符号/架构分支：用假解析结果驱动判定逻辑本身。"""
        from unittest import mock

        req = color_engine.BRIDGE_REQUIRED_EXPORTS
        cases = [
            ({"machine": 0x8664, "pe32": True, "names": sorted(req)},
             True, "四个必需符号齐备", False),
            ({"machine": 0x8664, "pe32": True,
              "names": sorted(req) + [color_engine.BRIDGE_VERSION_EXPORT]},
             True, "含版本查询符号", True),
            ({"machine": 0x14C, "pe32": False, "names": sorted(req)},
             False, "架构不是 x64", False),
            ({"machine": 0x8664, "pe32": True, "names": ["AdlColor_Initialize"]},
             False, "缺少导出符号", False),
        ]
        import os

        # 判定逻辑用假解析结果驱动，路径只要"文件确实存在"就够——拿测试文件自己。
        fake = __file__
        for info, want_ok, want_in, want_ver in cases:
            with self.subTest(names=info["names"][:2]):
                with mock.patch.object(color_engine, "pe_exports", return_value=info):
                    r = color_engine.verify_bridge(fake)
                self.assertIs(r["ok"], want_ok, r)
                self.assertIn(want_in, r["reason"], r)
                self.assertIs(r["has_version"], want_ver, r)

    def _bridge_at(self, path):
        return color_engine.AmdBridge(dll_path=path)

    def test_handshake_records_and_gates(self):
        class VerDll:
            def __init__(self, version):
                self.AdlColor_GetApiVersion = lambda: version

        class BoomDll:
            def __init__(self):
                def boom():
                    raise OSError("符号调不动")
                self.AdlColor_GetApiVersion = boom

        b = self._bridge_at(r"D:\x.dll")
        b._handshake(VerDll(3))
        self.assertEqual(b.api_version, 3)

        b2 = self._bridge_at(r"D:\x.dll")
        b2._dll = object()
        with self.assertRaises(color_engine.ColorError):
            b2._handshake(VerDll(-1))
        self.assertIsNone(b2._dll, "握手失败却留着已加载的句柄 ⇒ 后续调用会带病写驱动")

        b3 = self._bridge_at(r"D:\x.dll")
        b3._dll = object()
        with self.assertRaises(color_engine.ColorError):
            b3._handshake(BoomDll())
        self.assertIsNone(b3._dll)

    def test_handshake_optional_on_old_bridge(self):
        """旧桥没这个符号：可用，但不做握手，api_version 保持 None。"""
        class OldDll:
            pass

        b = self._bridge_at(r"D:\x.dll")
        b._handshake(OldDll())
        self.assertIsNone(b.api_version)

    def test_load_refuses_nonconforming_file_before_win_dll(self):
        """静态校验不过 ⇒ 根本不该走到 WinDLL（那会执行第三方 DllMain）。"""
        from unittest import mock

        b = self._bridge_at(r"D:\x.dll")
        with mock.patch.object(b, "available", return_value=True), \
                mock.patch.object(b, "check", return_value={
                    "ok": False, "reason": "缺少导出符号：AdlColor_Shutdown",
                    "exports": [], "has_version": False}), \
                mock.patch.object(color_engine.ctypes, "WinDLL",
                                  side_effect=AssertionError("不该被调用")):
            with self.assertRaises(color_engine.ColorError) as cm:
                b._load()
        self.assertIn("不合规", str(cm.exception))
        self.assertIn("缺少导出符号", str(cm.exception))

    def test_real_bridge_if_available(self):
        """手上有真桥时（JIN_TEST_BRIDGE_DLL 指路）跑一次实证；否则跳过。

        本机是 NVIDIA、没有 AMD 适配器，**ADL 驱动写入这一环在任何地方都没验证过**；
        这条只验证"文件是不是那个桥"，不加载、不初始化。
        """
        import os

        path = os.environ.get("JIN_TEST_BRIDGE_DLL", "")
        if not path or not os.path.isfile(path):
            self.skipTest("未设 JIN_TEST_BRIDGE_DLL，跳过真桥实证")
        r = color_engine.verify_bridge(path)
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["has_version"], f"真桥应带版本符号：{r}")
        self.assertEqual(r["exports"], sorted([
            "AdlColor_GetApiVersion", "AdlColor_GetLastError", "AdlColor_Initialize",
            "AdlColor_SetSaturation", "AdlColor_Shutdown"]))


class TestAdlStateText(unittest.TestCase):
    """AMD 区状态文案：桥校验结果不得被"有没有 AMD 适配器"短路。

    v1.2.64 把分级文案加好了，但 `if not amd_active` 排在最前 ⇒ NVIDIA 机器上永远
    只显示"不适用"，新文案根本没机会出现，验收清单第 11 节「指错文件必须被拒」
    在非 AMD 机器上做不出来。这条回归钉住两行各自独立。
    """

    def _text(self, st):
        from chudong_toolbox.modules.color.panel import adl_state_text

        return adl_state_text(st)

    def test_bad_bridge_is_visible_without_amd(self):
        t = self._text({
            "amd_active": False, "bridge_available": True, "bridge_path": "C:\\x\\wrong.dll",
            "bridge_check": {"ok": False, "reason": "缺少导出符号：AdlColor_Shutdown",
                             "exports": [], "has_version": False},
        })
        self.assertIn("没有活动的 AMD 显示适配器", t)
        self.assertIn("不是本工具期望的桥", t, "桥校验结论被适配器分支短路了")
        self.assertIn("缺少导出符号：AdlColor_Shutdown", t, "要说清缺哪个，不能只说不合规")

    def test_good_bridge_is_visible_without_amd(self):
        t = self._text({
            "amd_active": False, "bridge_available": True, "bridge_path": "C:\\x\\bridge.dll",
            "bridge_check": {"ok": True, "reason": "四个必需符号齐备，含版本查询符号",
                             "exports": [], "has_version": True},
        })
        self.assertIn("桥已就绪（四个必需符号齐备，含版本查询符号）", t)
        self.assertIn("饱和度写入不可用", t, "适配器缺失也要说清，不能让人以为点了会生效")

    def test_missing_file_wording(self):
        t = self._text({
            "amd_active": True, "bridge_available": False, "bridge_path": "C:\\x\\none.dll",
            "bridge_check": {"ok": False, "reason": "未找到文件", "exports": [], "has_version": False},
        })
        self.assertIn("桥不可用（未找到文件）", t)
        self.assertIn("检测到活动 AMD 显示适配器", t)

    def test_never_says_ready_when_check_failed(self):
        """反证式的总闸：任何 ok=False 的组合都不得出现"桥已就绪"。"""
        for st in (
            {"amd_active": True, "bridge_available": True,
             "bridge_check": {"ok": False, "reason": "架构不是 x64（PE machine=0x014c）"}},
            {"amd_active": False, "bridge_available": True,
             "bridge_check": {"ok": False, "reason": "不是可解析的 PE 文件"}},
            {"amd_active": True, "bridge_available": False,
             "bridge_check": {"ok": False, "reason": "未找到文件"}},
        ):
            with self.subTest(reason=st["bridge_check"]["reason"]):
                self.assertNotIn("桥已就绪", self._text(st))


class TestStatusWiresBridgeCheck(unittest.TestCase):
    """生产端接缝：`engine.status()` 必须把 `bridge_check` 透出来。

    只测 `adl_state_text` 会留一个洞：哪天 `status()` 里那一行被删，纯函数测试喂的是
    手搓字典照样全绿，面板却静默退化成「未找到文件」——指错文件也看不出来。
    这里用 `JIN_COLOR_BRIDGE`（`_resolve_path` 的第一优先级，不碰 config）指一个
    本机一定存在的**非桥** x64 DLL，把整条链路钉住。这也是验收 A③ 的可执行版本。
    """

    def _shell32(self) -> str:
        import sys

        if sys.platform != "win32":
            self.skipTest("色彩引擎的桥路径解析只在 Windows 上有意义")
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                            "System32", "shell32.dll")
        if not os.path.isfile(path):
            self.skipTest(f"夹具缺失：{path}")
        return path

    def test_status_exposes_bridge_check(self):
        from unittest import mock

        path = self._shell32()
        with mock.patch.dict(os.environ, {"JIN_COLOR_BRIDGE": path}):
            st = color_engine.status()
        self.assertIn("bridge_check", st, "status() 不再透出校验结果 ⇒ 面板会静默显示「未找到文件」")
        chk = st["bridge_check"]
        self.assertFalse(chk["ok"], "shell32.dll 不是桥，绝不能被判就绪")
        self.assertIn("缺少导出符号", chk["reason"])
        self.assertEqual(st["bridge_path"], path)

    def test_panel_text_on_wrong_bridge(self):
        """端到端（验收 A③ 的可执行版）：指错文件 ⇒ 面板文案必须带上"缺哪个符号"。

        反证教训：第一版只断言文案含「不是本工具期望的桥」——摘掉 `status()` 里的
        `bridge_check` 后 `chk` 退化成空 dict，那半句照样在（后面跟着 `（None）`），
        测试全绿却什么都没钉住。所以必须连**原因**一起断言。
        """
        from unittest import mock

        from chudong_toolbox.modules.color.panel import adl_state_text

        with mock.patch.dict(os.environ, {"JIN_COLOR_BRIDGE": self._shell32()}):
            st = color_engine.status()
            t = adl_state_text(st)
        self.assertIn("不是本工具期望的桥", t, "桥校验结论被适配器分支短路了")
        self.assertNotIn("桥已就绪", t)
        self.assertIn("缺少导出符号：AdlColor_", t, "原因没透出来 ⇒ 状态行等于没说")
        self.assertNotIn("（None）", t, "reason 缺失说明上游 bridge_check 没接上")
        self.assertIn("AMD 显示适配器", t, "适配器那一行不能因为桥的结论而消失")


if __name__ == "__main__":
    unittest.main()
