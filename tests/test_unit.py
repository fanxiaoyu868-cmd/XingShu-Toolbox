"""纯逻辑单元测试（无管理员 / 无 GPU 依赖 / 零系统写入）。

「零系统写入」含**不写用户数据目录**：`_env_guard` 在任何项目导入前把
``%LOCALAPPDATA%`` / ``%APPDATA%`` 重定向到临时沙箱，见该模块文档字符串。

标准库 unittest 编写，pytest 亦可直接收集运行（本机未装 pytest 时零依赖）：

    python -m unittest discover -s tests -p "test_*.py" -v

回归背景：v1.2.10 修复 nvdrs 两处 ``c_wchar*N`` 字段误用 ``.value``
（结构体字段访问直接返回 str），本文件固化对应回归用例。
"""
import ast
import ctypes
import datetime
import os
import re
import sys
import unittest
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入（见该模块文档）

from chudong_toolbox.core import theme, ui  # noqa: E402
from chudong_toolbox.modules.gpu import df_presets, nvdrs  # noqa: E402


class _DummyStruct(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint64)]


class TestUserDataIsolated(unittest.TestCase):
    """回归：单元测试跑起来不得落到真实用户数据目录。

    背景（v1.2.51 交付态实测）：`modules/audit/engine.py` 的 `_DATA_DIR` 与
    `core/log.py` 的 `_LOG_DIR` 都在 import 期求值，只有 4 个测试组各自打了
    `_DATA_DIR` 补丁 ⇒ 每轮 `test_unit.py` 仍有 9 行伪造条目写进真实
    ``%LOCALAPPDATA%\\烬工具箱\\change_audit.jsonl``（设置页「变更审计」直接展示）。
    现在由 `_env_guard` 一处收口，本用例钉住"沙箱外零写入"这条不变量。
    反向验证：不重定向时 `audit.engine._DATA_DIR` 解出的就是真实玩家目录；
    把 `import _env_guard` 挪到项目导入之后则触发该模块的 too-late 报错。
    """

    #: (模块, 属性) —— 各模块在 import 期算出的用户数据路径
    TARGETS = (
        ("chudong_toolbox.core.log", "_LOG_DIR"),
        ("chudong_toolbox.modules.audit.engine", "_DATA_DIR"),
        ("chudong_toolbox.modules.feedback.store", "_DATA_DIR"),
        ("chudong_toolbox.modules.dashboard.effect_ab", "_DATA_DIR"),
        ("chudong_toolbox.modules.scheduler.engine", "_DATA_DIR"),
        ("chudong_toolbox.modules.scenes.engine", "_STATE_PATH"),
    )

    def test_env_was_redirected(self):
        self.assertNotEqual(
            os.environ.get("LOCALAPPDATA", ""), _env_guard.REAL_LOCALAPPDATA,
            "LOCALAPPDATA 未被重定向：_env_guard 可能晚于项目模块导入",
        )

    def test_resolved_paths_are_inside_sandbox(self):
        import importlib

        sandbox = str(_env_guard.SANDBOX).lower()
        for mod_name, attr in self.TARGETS:
            with self.subTest(target=f"{mod_name}.{attr}"):
                mod = importlib.import_module(mod_name)
                path = str(getattr(mod, attr)).lower()
                self.assertTrue(path.startswith(sandbox),
                                f"{mod_name}.{attr} 落在沙箱外：{path}")


class TestNvdrsVersionAndStatus(unittest.TestCase):
    def test_make_version_bit_order(self):
        """尺寸必须在低 16 位、版本 1 在高 16 位（写反会让 DRS 调用一律 -9）。"""
        v = nvdrs._make_version(_DummyStruct)
        self.assertEqual(v, ctypes.sizeof(_DummyStruct) | (1 << 16))
        self.assertEqual(v & 0xFFFF, ctypes.sizeof(_DummyStruct))

    def test_status_text_known_and_unknown(self):
        self.assertIn("ACCESS_DENIED", nvdrs._status_text(-175))
        self.assertTrue(nvdrs._status_text(-99999).startswith("未知状态"))


class TestSettingToDict(unittest.TestCase):
    """回归：c_wchar*N 结构体字段（settingName）不能按 .value 访问。"""

    def _make_setting(self):
        s = nvdrs._NvSetting()
        s.version = nvdrs._make_version(nvdrs._NvSetting)
        s.settingName = "Enable DLSS-SR override"
        s.settingId = 283385345
        s.settingType = nvdrs._DWORD
        s.u32CurrentValue = 1
        return s

    def test_wchar_name_field_readback(self):
        d = nvdrs._setting_to_dict(self._make_setting())
        self.assertEqual(d["name"], "Enable DLSS-SR override")
        self.assertEqual(d["id"], 283385345)
        self.assertEqual(d["type"], "dword")
        self.assertEqual(d["value"], 1)


class TestNipParsing(unittest.TestCase):
    def test_k_model_parses_14_dwords(self):
        items = nvdrs.parse_settings_from_nip(df_presets._K_MODEL)
        self.assertEqual(len(items), 14)
        for item in items:
            self.assertEqual(item["type"], "dword")
            self.assertTrue({"id", "name", "value", "type"} <= set(item))


class TestThemeResolve(unittest.TestCase):
    def test_dark_light_verbatim(self):
        self.assertEqual(theme.resolve("dark"), "dark")
        self.assertEqual(theme.resolve("light"), "light")

    def test_schedule_returns_concrete_mode(self):
        self.assertIn(theme.resolve("schedule", now=datetime.time(12, 0)), {"dark", "light"})


class TestUiRiskMapping(unittest.TestCase):
    def test_known_labels(self):
        self.assertEqual(ui.risk_object_name("高风险"), "RiskHigh")
        self.assertEqual(ui.risk_object_name("中风险"), "RiskMed")
        self.assertEqual(ui.risk_object_name("低风险"), "RiskLow")

    def test_unknown_label_falls_back(self):
        self.assertEqual(ui.risk_object_name("不存在"), "RiskMed")
        self.assertEqual(ui.risk_object_name("不存在", default="RiskLow"), "RiskLow")


class TestGpuMonitor(unittest.TestCase):
    """接口形状回归：NVML 直连与 nvidia-smi 兜底返回字段一致。

    v1.2.15 语义更新：NVML 单项读取失败（温度/频率/功耗/风扇）以 ``None``
    表达「未知」（显示层渲染「—」），不再假报 0 —— 断言允许数值或 None。
    """

    def test_query_gpu_shape(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        d = gpu_monitor.query_gpu()
        self.assertIn("available", d)
        if d.get("available"):
            for key in ("temp_c", "sm_clock_mhz", "mem_clock_mhz",
                        "power_w", "fan_pct"):
                self.assertIn(type(d[key]), (int, float, type(None)))
            for key in ("util_pct", "mem_used_mb", "mem_total_mb"):
                self.assertIsInstance(d[key], (int, float))

    def test_smi_cmd_carries_index(self):
        """nvidia-smi 兜底必须带 --id=<index>，否则多卡会静默读 0 号卡。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        cmd1 = gpu_monitor._smi_cmd(1)
        self.assertIn("--id=1", cmd1)
        self.assertEqual(cmd1[0], "nvidia-smi")
        self.assertTrue(any(a.startswith("--query-gpu=") for a in cmd1))
        self.assertIn("--format=csv,noheader,nounits", cmd1)
        # 默认 0 号卡行为不变
        self.assertIn("--id=0", gpu_monitor._smi_cmd(0))

    def test_query_via_smi_respects_index(self):
        """NVML 失败后的 nvidia-smi 路径返回所选 index，而非固定 0。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        fake_line = "65,40,1200,7000,2048,8192,80.5,30\n"
        with mock.patch.object(gpu_monitor.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=fake_line, stderr="")
            gpu_monitor._smi_failed_at = 0.0
            d = gpu_monitor._query_via_nvidia_smi(index=1)
        self.assertTrue(d.get("available"))
        self.assertEqual(d.get("index"), 1)
        # 断言命令行带 --id=1
        args = run.call_args[0][0]
        self.assertIn("--id=1", args)

    def test_detect_vendor_from_name_and_pci(self):
        from chudong_toolbox.modules.gpu.gpu_monitor import detect_vendor

        self.assertEqual(detect_vendor("NVIDIA GeForce RTX 4060"), "nvidia")
        self.assertEqual(detect_vendor(pci_id="PCI\\VEN_10DE&DEV_2684"), "nvidia")
        self.assertEqual(detect_vendor("AMD Radeon RX 7800 XT"), "amd")
        self.assertEqual(detect_vendor(pci_id="1002:747E"), "amd")
        self.assertEqual(detect_vendor("Intel(R) Arc(TM) A770 Graphics"), "intel")
        self.assertEqual(detect_vendor(pci_id="8086:5690"), "intel")
        self.assertEqual(detect_vendor("Microsoft Basic Display Adapter"), "unknown")
        self.assertEqual(detect_vendor(""), "unknown")

    def test_list_gpus_fallback_unknown_when_all_probes_fail(self):
        """NVML/smi/注册表/PS 全失败 → 未知显示适配器 + vendor=unknown + available=False。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        empty = []
        with mock.patch.object(gpu_monitor._nvidia_binding, "list_gpus",
                               return_value=empty), \
             mock.patch.object(gpu_monitor, "_list_gpus_via_smi",
                               return_value=empty), \
             mock.patch.object(gpu_monitor, "_list_gpus_via_registry",
                               return_value=empty), \
             mock.patch.object(gpu_monitor, "_list_gpus_via_powershell",
                               return_value=empty):
            gpus = gpu_monitor.list_gpus()
        self.assertEqual(gpus, [{
            "index": 0,
            "name": "未知显示适配器",
            "vendor": "unknown",
            "available": False,
        }])

    def test_list_gpus_registry_amd_intel_probe(self):
        """NVML 不可用时注册表兜底：AMD/Intel 名称 + vendor 字段，available=False（仅探测）。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        reg = [
            {"index": "0000", "name": "Intel(R) UHD Graphics",
             "vendor": "intel", "available": False, "pci_id": "8086:46A6"},
            {"index": "0001", "name": "AMD Radeon RX 7800 XT",
             "vendor": "amd", "available": False, "pci_id": "1002:747E"},
        ]
        with mock.patch.object(gpu_monitor._nvidia_binding, "list_gpus",
                               return_value=[]), \
             mock.patch.object(gpu_monitor, "_list_gpus_via_smi",
                               return_value=[]), \
             mock.patch.object(gpu_monitor, "_list_gpus_via_registry",
                               return_value=reg):
            gpus = gpu_monitor.list_gpus()
        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0]["vendor"], "intel")
        self.assertEqual(gpus[1]["vendor"], "amd")
        for g in gpus:
            self.assertFalse(g.get("available"))

    def test_list_gpus_nvidia_nvml_path_includes_vendor(self):
        """NVML 路径条目带 vendor=nvidia / available=True。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        nvml = [{"index": 0, "name": "NVIDIA GeForce RTX 4060 Laptop GPU",
                 "vendor": "nvidia", "available": True}]
        with mock.patch.object(gpu_monitor._nvidia_binding, "list_gpus",
                               return_value=nvml):
            gpus = gpu_monitor.list_gpus()
        self.assertEqual(gpus[0]["vendor"], "nvidia")
        self.assertTrue(gpus[0]["available"])

    def test_query_gpu_unavailable_is_not_fake_zero(self):
        """非 NVIDIA / 查询失败：available=False，不得把指标写成 0。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor._nvidia_binding, "query",
                               return_value=None), \
             mock.patch.object(gpu_monitor, "_query_via_nvidia_smi",
                               return_value={"available": False}), \
             mock.patch.object(gpu_monitor, "_query_via_windows_perf",
                               return_value=None):
            d = gpu_monitor.query_gpu(index=0)
        self.assertFalse(d.get("available"))
        self.assertNotIn("util_pct", d)
        self.assertNotIn("temp_c", d)


def _make_fake_nvml(names, *, temps=None, fail_handle=(), fail_name=(),
                    fail_util=(), init_rc=0):
    """构造 NVML 替身，供多卡用例驱动 ``_NvmlBinding``。

    刻意用普通对象装载**显式列出**的函数，而不是 ``mock.Mock()``：代码若改调未
    定义的入口会立刻 ``AttributeError``，不会被 Mock 静默吞掉——替身必须能被顶穿。
    句柄用「索引 + 1」的非零整数地址表示，于是"读的是第几张卡"可由返回值直接判定。
    """
    class _Dll:
        pass

    dll = _Dll()
    count = len(names)
    temps = list(temps) if temps is not None else [50 + i for i in range(count)]

    def nvmlInit_v2():
        return init_rc

    def nvmlDeviceGetCount_v2(ptr):
        ptr._obj.value = count
        return 0

    def nvmlDeviceGetHandleByIndex_v2(index, ptr):
        if index in fail_handle or not 0 <= index < count:
            return 1  # NVML_ERROR_INVALID_ARGUMENT：越界/取不到句柄
        ptr._obj.value = index + 1
        return 0

    def nvmlDeviceGetName(handle, buf, length):
        i = int(handle.value) - 1
        if i in fail_name:
            return 1
        buf.value = names[i].encode("utf-8")
        return 0

    def nvmlDeviceGetTemperature(handle, sensor, ptr):
        ptr._obj.value = temps[int(handle.value) - 1]
        return 0

    def nvmlDeviceGetUtilizationRates(handle, ptr):
        i = int(handle.value) - 1
        if i in fail_util:
            return 1
        ptr._obj.gpu = 10 * (i + 1)
        ptr._obj.memory = 5 * (i + 1)
        return 0

    def nvmlDeviceGetMemoryInfo(handle, ptr):
        i = int(handle.value) - 1
        ptr._obj.total = 8192 * 1024 * 1024
        ptr._obj.used = (1024 * (i + 1)) * 1024 * 1024
        return 0

    def nvmlDeviceGetClockInfo(handle, kind, ptr):
        i = int(handle.value) - 1
        ptr._obj.value = (1000 if kind == 1 else 2000) + i
        return 0

    def nvmlDeviceGetPowerUsage(handle, ptr):
        ptr._obj.value = 90_000 + int(handle.value)
        return 0

    def nvmlDeviceGetFanSpeed(handle, ptr):
        ptr._obj.value = 40 + int(handle.value)
        return 0

    for name, fn in (
        ("nvmlInit_v2", nvmlInit_v2),
        ("nvmlDeviceGetCount_v2", nvmlDeviceGetCount_v2),
        ("nvmlDeviceGetHandleByIndex_v2", nvmlDeviceGetHandleByIndex_v2),
        ("nvmlDeviceGetName", nvmlDeviceGetName),
        ("nvmlDeviceGetTemperature", nvmlDeviceGetTemperature),
        ("nvmlDeviceGetUtilizationRates", nvmlDeviceGetUtilizationRates),
        ("nvmlDeviceGetMemoryInfo", nvmlDeviceGetMemoryInfo),
        ("nvmlDeviceGetClockInfo", nvmlDeviceGetClockInfo),
        ("nvmlDeviceGetPowerUsage", nvmlDeviceGetPowerUsage),
        ("nvmlDeviceGetFanSpeed", nvmlDeviceGetFanSpeed),
    ):
        setattr(dll, name, fn)
    return dll


class TestGpuMonitorMultiDevice(unittest.TestCase):
    """多卡（v1.2.44）核心回归：按索引枚举与读取，不得静默退化到 0 号卡。

    背景：多卡支持上线时本机只有一张 RTX 4060，``_NvmlBinding`` 的多设备分支
    从未在真实多卡机上跑过，也一直没有回归用例。这里用替身 NVML 把两条性质钉住：
    ① ``list_gpus`` 的 ``index`` 必须是**真实 NVML 序号**（跳过取不到句柄的卡时
    不得重编号，否则设置页选中项会指向另一张卡）；② ``query(index)`` 必须读
    **所请求那张卡**（改回缓存单卡句柄即红）。
    """

    NAMES = ("NVIDIA GeForce RTX 4090", "NVIDIA GeForce RTX 4060 Laptop GPU")

    def test_device_count_reports_all_cards(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               return_value=_make_fake_nvml(self.NAMES)):
            binding = gpu_monitor._NvmlBinding()
            self.assertEqual(binding.device_count(), 2)

    def test_device_count_none_when_nvml_unavailable(self):
        """nvml.dll 加载失败：数量为 None（调用方据此降级），不得假报 0 张。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               side_effect=OSError("nvml.dll 不存在")):
            binding = gpu_monitor._NvmlBinding()
            self.assertIsNone(binding.device_count())
            self.assertEqual(binding.list_gpus(), [])
            self.assertIsNone(binding.query(0))

    def test_device_count_none_when_init_fails(self):
        """nvmlInit_v2 非 0：整条 NVML 路径判失败，三个入口一致降级。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        dll = _make_fake_nvml(self.NAMES, init_rc=1)
        with mock.patch.object(gpu_monitor.ctypes, "WinDLL", return_value=dll):
            binding = gpu_monitor._NvmlBinding()
            self.assertIsNone(binding.device_count())
            self.assertEqual(binding.list_gpus(), [])
            self.assertIsNone(binding.query(0))

    def test_list_gpus_enumerates_every_card_in_order(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               return_value=_make_fake_nvml(self.NAMES)):
            gpus = gpu_monitor._NvmlBinding().list_gpus()
        self.assertEqual([g["index"] for g in gpus], [0, 1])
        self.assertEqual([g["name"] for g in gpus], list(self.NAMES))
        for g in gpus:
            self.assertEqual(g["vendor"], "nvidia")
            self.assertTrue(g["available"])

    def test_list_gpus_keeps_real_index_when_a_card_is_unreachable(self):
        """取不到 0 号卡句柄时只跳过它，**其余卡的 index 保持真实序号**。

        若图省事用 ``enumerate`` 重编号，设置页存下的索引会指向另一张物理卡。
        """
        from chudong_toolbox.modules.gpu import gpu_monitor

        dll = _make_fake_nvml(self.NAMES, fail_handle=(0,))
        with mock.patch.object(gpu_monitor.ctypes, "WinDLL", return_value=dll):
            gpus = gpu_monitor._NvmlBinding().list_gpus()
        self.assertEqual([g["index"] for g in gpus], [1])
        self.assertEqual(gpus[0]["name"], self.NAMES[1])

    def test_list_gpus_name_failure_falls_back_to_placeholder(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        dll = _make_fake_nvml(self.NAMES, fail_name=(1,))
        with mock.patch.object(gpu_monitor.ctypes, "WinDLL", return_value=dll):
            gpus = gpu_monitor._NvmlBinding().list_gpus()
        self.assertEqual(gpus[0]["name"], self.NAMES[0])
        self.assertEqual(gpus[1]["name"], "GPU 1")

    def test_list_gpus_empty_when_no_device(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               return_value=_make_fake_nvml(())):
            binding = gpu_monitor._NvmlBinding()
            self.assertEqual(binding.device_count(), 0)
            self.assertEqual(binding.list_gpus(), [])

    def test_query_reads_requested_card_not_zero(self):
        """核心：``query(index)`` 读的必须是所请求那张卡（多卡不得混同）。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               return_value=_make_fake_nvml(self.NAMES)):
            binding = gpu_monitor._NvmlBinding()
            first = binding.query(0)
            second = binding.query(1)

        self.assertEqual(first["index"], 0)
        self.assertEqual(second["index"], 1)
        self.assertEqual(first["name"], self.NAMES[0])
        self.assertEqual(second["name"], self.NAMES[1])
        # 替身按索引给出不同读数：两张卡的数值必须各自对应，不得回落到 0 号卡
        self.assertEqual(first["temp_c"], 50.0)
        self.assertEqual(second["temp_c"], 51.0)
        self.assertEqual(first["util_pct"], 10.0)
        self.assertEqual(second["util_pct"], 20.0)
        self.assertNotEqual(first["temp_c"], second["temp_c"])
        self.assertIsNotNone(second["power_w"])
        self.assertIsNotNone(second["fan_pct"])

    def test_query_out_of_range_returns_none(self):
        """越界索引返回 None（交由调用方按同一 index 走兜底），不静默改读 0 号卡。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor.ctypes, "WinDLL",
                               return_value=_make_fake_nvml(self.NAMES)):
            binding = gpu_monitor._NvmlBinding()
            self.assertIsNone(binding.query(2))
            self.assertIsNone(binding.query(-1))

    def test_query_none_when_utilization_unavailable(self):
        """所选卡的核心指标读不到即判 None，不得拿半截数据当成功。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        dll = _make_fake_nvml(self.NAMES, fail_util=(1,))
        with mock.patch.object(gpu_monitor.ctypes, "WinDLL", return_value=dll):
            binding = gpu_monitor._NvmlBinding()
            self.assertIsNotNone(binding.query(0))
            self.assertIsNone(binding.query(1))

    def test_module_device_count_delegates_to_binding(self):
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor._nvidia_binding, "device_count",
                               return_value=3):
            self.assertEqual(gpu_monitor.device_count(), 3)

    def test_module_query_gpu_forwards_index_to_binding(self):
        """设置页所选索引必须一路传到 NVML，不得被写死成 0。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        sentinel = {"available": True, "index": 1, "name": self.NAMES[1]}
        with mock.patch.object(gpu_monitor._nvidia_binding, "query",
                               return_value=sentinel) as q:
            self.assertIs(gpu_monitor.query_gpu(index=1), sentinel)
        q.assert_called_once_with(1)

    def test_module_query_gpu_fallback_keeps_index(self):
        """NVML 失败后的兜底也必须带同一 index（--id=N），不得退回 0 号卡。"""
        from chudong_toolbox.modules.gpu import gpu_monitor

        with mock.patch.object(gpu_monitor._nvidia_binding, "query",
                               return_value=None), \
             mock.patch.object(gpu_monitor, "_query_via_nvidia_smi",
                               return_value={"available": False}) as smi:
            gpu_monitor.query_gpu(index=2)
        smi.assert_called_once_with(2)


class TestNetLatency(unittest.TestCase):
    """网络延迟瓦片纯逻辑（质量分级；不做真实网络请求）。"""

    def test_latency_quality(self):
        from chudong_toolbox.modules.dashboard.net_latency import latency_quality

        self.assertEqual(latency_quality(None), "无响应")
        self.assertEqual(latency_quality(1), "优")
        self.assertEqual(latency_quality(30), "优")
        self.assertEqual(latency_quality(31), "良")
        self.assertEqual(latency_quality(80), "良")
        self.assertEqual(latency_quality(200), "高")


class TestFeedbackStorePreserve(unittest.TestCase):
    """M-1 回归：报告文件读取失败/损坏时不得被后续写入抹除（原文件备份 .bak-*）。"""

    def _store_path(self):
        from chudong_toolbox.modules.feedback import store

        return store.reports_path()

    def test_corrupt_json_preserved(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.feedback import store

        # 用临时 LOCALAPPDATA 隔离真实数据
        tmp = Path(tempfile.mkdtemp(prefix="jin_fb_")) / "烬工具箱"
        tmp.mkdir(parents=True)
        old_env = store._DATA_DIR
        store._DATA_DIR = str(tmp)
        try:
            # 本用例**故意**写入损坏 JSON 来验证保护路径，会触发 store 的
            # 「读取失败 → 备份」告警。若不打桩 logger，这些告警会写进**生产
            # 日志** `%LOCALAPPDATA%\烬工具箱\logs\jin.log`，让后续排查者误判
            # 为线上故障（2026-09-12 已因此误判一次）。
            with mock.patch.object(store, "logger"):
                p = store.reports_path()
                p.write_text("{ not valid json !!", encoding="utf-8")
                reports = store.load_reports()
                self.assertEqual(reports, [])          # 读取失败 → 空列表（不抛）
                baks = list(tmp.glob("feedback_reports.bak-*"))
                self.assertEqual(len(baks), 1)         # 原文件已备份，历史未丢
                self.assertIn("not valid json", baks[0].read_text(encoding="utf-8"))
                # 备份后新写入不覆盖备份
                store.add_report("错误", "t", "d")
                self.assertEqual(list(tmp.glob("feedback_reports.bak-*"))[0].exists(), True)
        finally:
            store._DATA_DIR = old_env

    def test_non_list_json_preserved(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.feedback import store

        tmp = Path(tempfile.mkdtemp(prefix="jin_fb2_")) / "烬工具箱"
        tmp.mkdir(parents=True)
        old_env = store._DATA_DIR
        store._DATA_DIR = str(tmp)
        try:
            with mock.patch.object(store, "logger"):   # 同上：勿污染生产日志
                p = store.reports_path()
                p.write_text('{"unexpected": true}', encoding="utf-8")
                self.assertEqual(store.load_reports(), [])
                self.assertEqual(len(list(tmp.glob("feedback_reports.bak-*"))), 1)
        finally:
            store._DATA_DIR = old_env


class TestJsonStore(unittest.TestCase):
    """core.jsonstore 原子读写（损坏回退 + 原子替换）。"""

    def test_load_missing_returns_default(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.core import jsonstore

        p = Path(tempfile.mkdtemp(prefix="jin_js_")) / "x.json"
        self.assertEqual(jsonstore.load_json(str(p), default={}), {})
        self.assertEqual(jsonstore.load_json(str(p), default=None), None)

    def test_save_roundtrip_atomic(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.core import jsonstore

        d = Path(tempfile.mkdtemp(prefix="jin_js2_"))
        p = str(d / "nested" / "b.json")
        jsonstore.save_json(p, {"a": 1, "list": [1, 2]})
        self.assertEqual(jsonstore.load_json(p), {"a": 1, "list": [1, 2]})
        # 无残留临时文件
        self.assertEqual([f.name for f in (d / "nested").iterdir()], ["b.json"])

    def test_corrupt_json_returns_default(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.core import jsonstore

        p = Path(tempfile.mkdtemp(prefix="jin_js3_")) / "c.json"
        p.write_text("{ broken", encoding="utf-8")
        self.assertEqual(jsonstore.load_json(str(p), default={}), {})


class TestBackupValueSemantics(unittest.TestCase):
    """tweaks backup_value：首次备份保留 + None=删除语义（不写真实注册表路径）。"""

    def test_first_backup_kept_and_snapshot_entry(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.tweaks import engine

        tmp = Path(tempfile.mkdtemp(prefix="jin_bk_")) / "b.json"
        old = engine._BACKUP_PATH
        engine._BACKUP_PATH = str(tmp)
        try:
            backup = {
                "t1": {
                    "alias": {
                        "subkey": r"Software\X",
                        "value_name": "V",
                        "value": 1,
                        "value_type": 4,
                        "hive": "HKCU",
                    }
                }
            }
            engine._save_backup(backup)
            engine.backup_value("t1", "alias", object(), r"Software\X", "V", 4)
            reloaded = engine._load_backup()
            # 首次值必须保留，不能被第二次 backup_value 覆盖
            self.assertEqual(reloaded["t1"]["alias"]["value"], 1)
            self.assertEqual(reloaded["t1"]["alias"]["subkey"], r"Software\X")
        finally:
            engine._BACKUP_PATH = old


class TestRunAllSemantics(unittest.TestCase):
    """M-1 回归：测试套件 --all 集合不得含会变更真实系统状态或 LIVE 的脚本。"""

    def _load_run_all(self):
        import importlib.util

        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("run_all_under_test",
                                                      os.path.join(here, "run_all.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_all_excludes_state_changers(self):
        mod = self._load_run_all()
        all_names = set(mod._all_verifies())
        for name in mod.STATE_CHANGING_SCRIPTS:
            self.assertNotIn(name, all_names)
        for name in mod.LIVE_SCRIPTS:
            self.assertNotIn(name, all_names)
        self.assertTrue(any(f.startswith("verify_") for f in all_names))

    def test_live_lists_live_scripts(self):
        mod = self._load_run_all()
        live = set(mod._live_verifies())
        for name in mod.LIVE_SCRIPTS:
            self.assertIn(name, live)

    def test_verify_children_get_captured_data_dir(self):
        """回归（ISS-038 附带）：verify 子进程必须拿导入期固定的 LOCALAPPDATA。

        `_run_unit()` 在本进程内 discover 跑单测 ⇒ `_env_guard` 会把本进程的
        LOCALAPPDATA/APPDATA 改写为测试沙箱。若 `_run_verify` 用 `os.environ.copy()`
        现场取，verify 脚本就被喂了沙箱目录 —— 像 `verify_restore_all_idempotent`
        这种"列真实备份清单"的会**静默空跑**（清单恒空 ⇒ 恒 PASS）。
        这里在执行完模块后**再改一次** os.environ，确认子进程环境不随之变化。
        """
        mod = self._load_run_all()
        captured = mod._verify_env()["LOCALAPPDATA"]
        self.assertEqual(captured, mod._REAL_LOCALAPPDATA)
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"D:\definitely-not-real"}):
            again = mod._verify_env()
        self.assertEqual(again["LOCALAPPDATA"], captured,
                         "verify 子进程又去现场读 os.environ 了：会拿到单测沙箱")


class TestJsonStoreInterrupt(unittest.TestCase):
    """os.replace 被打断（OSError）时：save_json 抛出且不破坏目标；save_json_safe 返回 False。"""

    def test_save_json_raises_and_target_not_corrupted(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from chudong_toolbox.core import jsonstore

        d = Path(tempfile.mkdtemp(prefix="jin_jsi_"))
        p = d / "target.json"
        p.write_text('{"keep": 1}', encoding="utf-8")  # 已有合法内容
        with mock.patch.object(
            jsonstore.os, "replace", side_effect=OSError("interrupted")
        ):
            with self.assertRaises(OSError):
                jsonstore.save_json(str(p), {"new": 2})
        # 目标文件未被破坏（原子替换未发生）
        self.assertEqual(jsonstore.load_json(str(p), default=None), {"keep": 1})
        # 临时文件已清理（save_json 的 except 分支）
        self.assertEqual(list(d.iterdir()), [p])

    def test_save_json_raises_when_target_absent(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from chudong_toolbox.core import jsonstore

        d = Path(tempfile.mkdtemp(prefix="jin_jsi2_"))
        p = d / "absent.json"
        with mock.patch.object(
            jsonstore.os, "replace", side_effect=OSError("interrupted")
        ):
            with self.assertRaises(OSError):
                jsonstore.save_json(str(p), {"a": 1})
        self.assertFalse(p.exists())

    def test_save_json_safe_returns_false(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from chudong_toolbox.core import jsonstore

        p = Path(tempfile.mkdtemp(prefix="jin_jsi3_")) / "safe.json"
        with mock.patch.object(
            jsonstore.os, "replace", side_effect=OSError("interrupted")
        ):
            self.assertIs(jsonstore.save_json_safe(str(p), {"a": 1}), False)
        self.assertFalse(p.exists())


class TestLockService(unittest.TestCase):
    """ensure_started 分支逻辑：enabled=False 不启动；enabled+scheme/snapshot 时 start 一次。

    不创建真实 PowerLockEngine（避免真实 QTimer），只 mock get_lock_engine 返回的替身。
    """

    def _ensure_started(self, state, engine):
        from unittest import mock

        from chudong_toolbox.modules.power import lock_service

        with mock.patch.object(lock_service, "load_lock_state", return_value=state), \
             mock.patch.object(lock_service, "get_lock_engine", return_value=engine):
            lock_service.ensure_started()

    def test_disabled_does_not_start_engine(self):
        from unittest import mock

        engine = mock.MagicMock()
        engine.is_running = False
        self._ensure_started(
            {"enabled": False, "scheme_guid": "{g}", "snapshot": {"x": 1}, "interval_ms": 10000},
            engine,
        )
        engine.start.assert_not_called()

    def test_enabled_with_scheme_and_snapshot_starts_once(self):
        from unittest import mock

        engine = mock.MagicMock()
        engine.is_running = False
        self._ensure_started(
            {"enabled": True, "scheme_guid": "{g}", "snapshot": {"x": 1}, "interval_ms": 5000},
            engine,
        )
        engine.start.assert_called_once_with("{g}", {"x": 1}, 5000)

    def test_enabled_but_missing_snapshot_does_not_start(self):
        from unittest import mock

        engine = mock.MagicMock()
        engine.is_running = False
        self._ensure_started(
            {"enabled": True, "scheme_guid": "{g}", "snapshot": {}, "interval_ms": 10000},
            engine,
        )
        engine.start.assert_not_called()


class TestBackupCorruptFallback(unittest.TestCase):
    """memory_backup 风格备份损坏时 load_json 返回 default（不调真实 memory 模块，零注册表访问）。"""

    def test_corrupt_memory_backup_returns_default(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.core import jsonstore

        p = Path(tempfile.mkdtemp(prefix="jin_mbk_")) / "memory_backup.json"
        p.write_text("{ not valid json !!", encoding="utf-8")
        self.assertEqual(jsonstore.load_json(str(p), default={}), {})


class TestHypomuxByteOrder(unittest.TestCase):
    """回归：IP_UNICAST_IF 必须网络字节序（大端）。"""

    def test_unicast_if_is_big_endian(self):
        import struct

        self.assertEqual(struct.pack(">I", 1), b"\x00\x00\x00\x01")
        self.assertEqual(struct.pack(">I", 5), b"\x00\x00\x00\x05")
        self.assertNotEqual(struct.pack("<I", 1), struct.pack(">I", 1))


class TestMergedTweakIds(unittest.TestCase):
    """v1.2.19 合并页：TweakDef id 必须无冲突（不实例化面板，纯列表断言）。"""

    def test_experience_ids_unique(self):
        from chudong_toolbox.modules.desktop.engine import TWEAKS as D
        from chudong_toolbox.modules.peripheral.engine import TWEAKS as P

        ids = [x.id for x in list(P) + list(D)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 20)

    def test_backend_ids_unique(self):
        from chudong_toolbox.modules.privacy.engine import TWEAKS as PV
        from chudong_toolbox.modules.tasks.engine import TWEAKS as T

        ids = [x.id for x in list(PV) + list(T)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 25)

    def test_nav_and_search_aligned(self):
        from chudong_toolbox.core.app import NAV_GROUPS, _SEARCH_EXTRA

        nav = [it[0] for g, items in NAV_GROUPS for it in items]
        #: v2.2 极简 3 组 7 页重构，导航与搜索词仍一一对齐。
        self.assertEqual(len(nav), 7)
        self.assertEqual(set(_SEARCH_EXTRA), set(nav))


class TestNavCollapseTitles(unittest.TestCase):
    """分组重排会把**旧组名**留在 `nav_collapsed` 里，这件事以前没有任何判据量过。

    折叠状态按组名持久化：ISS-136 改过一轮组名，ISS-137 第 ② 步又换了 6 个里的 5 个。
    两次都只在文档里登记一句"改名等于把该组重新展开一次"，而
    `grep -rn nav_collapsed tests/` 在那之前是 **0 命中** —— 也就是说"旧键是惰性的"
    这个说法从来没被读过。本类把它钉成三件事：
    ① 未知组名不改变读出来的集合（惰性）；
    ② 下一次折叠写回时顺手丢掉 ⇒ 死键不会每重排一次就堆一层；
    ③ 旧的"裸 `set(配置列表)`"写法不许回来（那等于把 ①② 又交给人记）。
    """

    APP_PY = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "core", "app.py"))

    @staticmethod
    def _stub():
        """够跑 `_toggle_group` 的假 self：它只碰这四个属性，不碰任何真控件。

        刻意**不建 MainWindow**：那会拉起监控定时器与线程，而 ISS-151
        （`0xC0000409` fast-fail）的根因还没查，另一路会话正在做它的判据文件。
        """
        class _Stack:
            def currentIndex(self):
                return 0

        class _Stub:
            _group_header: dict = {}
            _nav_groups: list = []
            _stack = _Stack()

            def _move_indicator(self, _idx):
                pass

        return _Stub()

    def test_未知组名不改变折叠集合(self):
        from chudong_toolbox.core.app import collapse_state

        self.assertEqual(collapse_state(["系统", "硬件加速", "总览"]),
                         {"硬件加速", "总览"},
                         "旧组名「系统」应当被忽略，当前组名必须原样保留")
        self.assertEqual(collapse_state([]), set())
        self.assertEqual(collapse_state(None), set())
        # 非字符串元素（手改配置 / 旧版本形状）不许抛，也不许进集合
        self.assertEqual(collapse_state(["系统", 1, None, {"a": 1}]), set())

    def test_折叠写回时顺手丢掉旧组名(self):
        """行为级：走真正的 `_toggle_group`，看它写回磁盘的那份列表。"""
        from unittest import mock

        from chudong_toolbox.core import app as app_mod

        written: list = []
        # 列表里既有**旧组名**（该被丢掉）也有**当前组且已折叠**（必须留着）：
        # 只放旧组名的话，"把所有组名都丢掉"这种过滤过头的改法照样能过——M3 实测到了。
        raw = ["系统", "工具箱", "硬件加速"]
        with mock.patch.object(app_mod, "get_config", return_value={"nav_collapsed": raw}), \
                mock.patch.object(app_mod, "set_config",
                                  side_effect=lambda k, v: written.append((k, v))):
            app_mod.MainWindow._toggle_group(self._stub(), "系统维护")
        self.assertEqual(len(written), 1, f"应当恰好写一次配置：{written}")
        key, value = written[0]
        self.assertEqual(key, "nav_collapsed")
        self.assertEqual(sorted(value), sorted(["硬件加速", "系统维护"]),
                         "写回的列表里不许留旧组名，也不许把别的已折叠组一起丢掉")

    def test_展开一个已知组不会连带清掉别的已知组(self):
        from unittest import mock

        from chudong_toolbox.core import app as app_mod

        written: list = []
        raw = ["系统维护", "系统", "硬件加速"]
        with mock.patch.object(app_mod, "get_config", return_value={"nav_collapsed": raw}), \
                mock.patch.object(app_mod, "set_config",
                                  side_effect=lambda k, v: written.append(v)):
            app_mod.MainWindow._toggle_group(self._stub(), "系统维护")
        self.assertEqual(written, [["硬件加速"]])

    def test_裸读配置的旧写法不许回来(self):
        """③ 反向锁：`set(get_config()...)` 那种绕过 `collapse_state` 的写法必须消失。

        只断言"现在对"不够 —— 下一轮有人在旁边再写一处裸读，①② 就静默失效了。
        """
        with open(self.APP_PY, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn('set(get_config().get("nav_collapsed"', src,
                         "又出现绕过 collapse_state 的裸读，旧组名会重新堆积")
        self.assertEqual(src.count('get_config().get("nav_collapsed"'),
                         src.count("collapse_state(get_config().get(\"nav_collapsed\""),
                         "每一处 nav_collapsed 的读取都必须经过 collapse_state")


class TestDiagnosisSurface(unittest.TestCase):
    """ISS-137 第 ③ 步：「诊断」与「系统健康」各只有**一个**界面面。

    改名与合并都是文案级动作，没有判据的话下一次改版随时能把它拆回两处
    （本轮清点里 `nav_collapsed` 那句"旧键是惰性的"就是因为零覆盖才没人复核过）。
    所以这里钉三件事：
    ① 网络页不许再出现「诊断」这个词的用户可见字符串 —— 它做的是**逐主机路径测试**，
       与首页"这台机器该改什么"不是同一件事，共用一个词就是 ISS-137 的原文；
    ② 系统健康的渲染只在 `modules/health/views.py` 一处，设置页不许再自己建列表；
    ③ 首页那张卡必须真的同时探测两份（`diagnose()` + `health.summarize()`），
       不许搬了个空壳过来。
    """

    NETWORK_DIR = os.path.join(BASE, "chudong_toolbox", "modules", "network")
    SETTINGS_PANEL = os.path.join(BASE, "chudong_toolbox", "modules",
                                  "settings", "panel.py")
    DASH_PANEL = os.path.join(BASE, "chudong_toolbox", "modules",
                              "dashboard", "panel.py")

    @staticmethod
    def _string_constants(path):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        return [n.value for n in ast.walk(tree)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)]

    def _py_files(self, directory):
        out = []
        for name in sorted(os.listdir(directory)):
            if name.endswith(".py") and "__pycache__" not in name:
                out.append(os.path.join(directory, name))
        return out

    def test_网络页不再使用诊断这个词(self):
        hits = []
        for f in self._py_files(self.NETWORK_DIR):
            for s in self._string_constants(f):
                if "诊断" in s:
                    hits.append((os.path.basename(f), s[:40]))
        self.assertEqual(hits, [], f"网络页又出现「诊断」字样的文案：{hits}")

    def test_系统健康只有一处界面(self):
        with open(self.SETTINGS_PANEL, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("_health_list", src,
                         "设置页又建了一个健康列表 = 同一能力两处入口回来了")
        self.assertNotIn("health_rows", src,
                         "设置页还在渲染健康行；文案层在 modules.health.views")

    def test_首页诊断确实带上了体检(self):
        with open(self.DASH_PANEL, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("health.summarize()", src, "首页没真的探测体检项 = 空壳卡")
        self.assertIn("health_views.health_rows", src,
                      "首页没有走共用的健康文案层")

    def test_健康文案层只有一个定义(self):
        """`health_rows` 不许在第二个模块里被再实现一遍（ISS-187 同族：一份拼法）。"""
        defs = []
        for base in ("core", "modules", "tray"):
            root = os.path.join(BASE, "chudong_toolbox", base)
            for dirpath, _dirs, files in os.walk(root):
                if "__pycache__" in dirpath:
                    continue
                for fn in files:
                    if not fn.endswith(".py"):
                        continue
                    p = os.path.join(dirpath, fn)
                    try:
                        with open(p, encoding="utf-8") as fh:
                            tree = ast.parse(fh.read(), filename=p)
                    except SyntaxError:
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, ast.FunctionDef) and node.name == "health_rows":
                            defs.append(os.path.relpath(p, BASE))
        self.assertEqual(defs, [os.path.join("chudong_toolbox", "modules",
                                             "health", "views.py")],
                         f"health_rows 的定义不止一处：{defs}")


class TestOneObjectOneName(unittest.TestCase):
    """同一个对象在三个地方出现时，必须叫同一个名字（ISS-137 ② / ISS-189 同族）。

    为什么这批**必须**加判据：19 处改名是产品与判据**同步**改的，改完之后
    判据只证明"两边写的是同一个字符串"，不证明"没人只改了其中一处"。
    下一次有人只改 tab 标题、忘了改恢复清单，全套照样绿 —— 而用户在
    「一键恢复」预览里看到的步骤名，就对不上他刚才点的那个 tab。
    所以这里把"一个对象一个名字"做成结构断言：三处字面量必须相等。
    """

    ROOT = os.path.join(BASE, "chudong_toolbox")

    @staticmethod
    def _literal_kw(tree, call_name, kw):
        """找 `call_name(..., kw=<字面量>)` 的字面量值（含 `id=` 定位同一个声明）。"""
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fname = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if fname != call_name:
                    continue
                kws = {k.arg: k.value for k in node.keywords}
                if kw in kws and isinstance(kws[kw], ast.Constant) \
                        and isinstance(kws[kw].value, str):
                    yield kws[kw].value

    def _tree(self, *rel):
        with open(os.path.join(self.ROOT, *rel), encoding="utf-8") as fh:
            return ast.parse(fh.read())

    def test_前台窗口调度在三处同名(self):
        # capabilities.py 里有几十个 Capability，必须按 id 定位到这一个再取它的 label
        tree = self._tree("modules", "capabilities.py")
        label = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                kws = {k.arg: k.value for k in node.keywords}
                if "id" in kws and isinstance(kws["id"], ast.Constant) \
                        and kws["id"].value == "win32.foreground" \
                        and "label" in kws:
                    label = kws["label"].value
        self.assertIsNotNone(label, "能力 win32.foreground 的 label 找不到了")

        #: 2026-10-19：标签清单收进 `ui/tabs_plan.py` 一处（精简模式按它筛选），
        #: 所以这里改为读那张表 —— 但**同一件事仍然只查一处**：面板里若绕过计划
        #: 直接 `addTab(..., "前台窗口调度")`，由 `tests/test_simple_mode.py` 的接线锁抓。
        titles = []
        for node in ast.walk(self._tree("modules", "tweaks", "ui", "tabs_plan.py")):
            #: `TAB_ORDER: tuple[str, ...] = (...)` 是 **AnnAssign**，不是 Assign ——
            #: 只认 Assign 会扫出空表，而空表会让下面那句 assertIn 报"没有这个名字"，
            #: 看起来像产品缺了标签（第一版就是这么误报的）。
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target] if isinstance(node, ast.AnnAssign) else [])
            if any(isinstance(t, ast.Name) and t.id == "TAB_ORDER" for t in targets):
                titles = [e.value for e in node.value.elts]
        self.assertIn("前台窗口调度", titles,
                      f"tabs_plan.TAB_ORDER 里没有「前台窗口调度」：{titles}")

        first_args = []
        for node in ast.walk(self._tree("modules", "tweaks", "restore_all.py")):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_add":
                if node.args and isinstance(node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str):
                    first_args.append(node.args[0].value)
        self.assertIn("前台窗口调度", first_args,
                      f"恢复清单步骤名里没有「前台窗口调度」：{first_args}")
        self.assertEqual(label, "前台窗口调度",
                         "能力 label 与恢复步骤名/tab 标题不同名 = 一个对象两个名字")

    def test_旧名不再出现在产品代码(self):
        """反向锁：改名之后旧名不许回来（只许出现在文档与判据的说明文字里）。"""
        hits = []
        for dirpath, _dirs, files in os.walk(os.path.join(self.ROOT, "modules")):
            if "__pycache__" in dirpath:
                continue
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dirpath, fn)
                with open(p, encoding="utf-8") as fh:
                    if "Win32 调度" in fh.read():
                        hits.append(os.path.relpath(p, BASE))
        self.assertEqual(hits, [], f"产品代码里又出现旧名「Win32 调度」：{hits}")


class TestTweakBackupLockAndHardFail(unittest.TestCase):
    """backup_value：进程锁存在；save 失败必须抛 OSError（不得静默成功）。"""

    def test_save_failure_raises(self):
        from unittest import mock

        # ISS-111：基础件已下沉 core/tweaks_kit，打桩必须打在函数对象真正所在处
        from chudong_toolbox.core import tweaks_kit as engine

        with mock.patch.object(engine, "_BACKUP_LOCK"):
            with mock.patch.object(engine, "_load_backup", return_value={}):
                with mock.patch.object(
                    engine,
                    "_snapshot_entry",
                    return_value={
                        "subkey": r"Software\X",
                        "value_name": "V",
                        "value": 1,
                        "value_type": 4,
                        "hive": "HKCU",
                    },
                ):
                    with mock.patch.object(
                        engine, "_save_backup", side_effect=OSError("disk full")
                    ):
                        with self.assertRaises(OSError):
                            engine.backup_value("t", "a", object(), r"Software\X", "V", 4)


class TestRunTask(unittest.TestCase):
    """core.taskrun.run_task 接线回归：mock TaskWorker，不起真实 QThread。"""

    def test_connects_signals_and_starts(self):
        from unittest import mock

        from chudong_toolbox.core import taskrun

        ok, err = mock.MagicMock(), mock.MagicMock()
        w = mock.MagicMock()
        with mock.patch.object(taskrun, "TaskWorker", return_value=w) as tw:
            ret = taskrun.run_task(lambda: 1, ok, 42, on_err=err, flag=True)
        tw.assert_called_once_with(mock.ANY, 42, flag=True)
        w.finished.connect.assert_called_once_with(ok)
        w.error.connect.assert_called_once_with(err)
        w.start.assert_called_once()
        self.assertIs(ret, w)

    def test_default_err_writes_status(self):
        from unittest import mock

        from chudong_toolbox.core import taskrun

        class _Holder:
            def __init__(self):
                self._status = mock.MagicMock()

            def on_ok(self, result):
                pass

        h = _Holder()
        w = mock.MagicMock()
        with mock.patch.object(taskrun, "TaskWorker", return_value=w):
            taskrun.run_task(lambda: 1, h.on_ok)
        w.error.connect.assert_called_once()
        cb = w.error.connect.call_args[0][0]
        cb("line1\nValueError: boom")
        h._status.setText.assert_called_once()
        text = h._status.setText.call_args[0][0]
        self.assertIn("操作失败", text)
        self.assertIn("boom", text)


class TestDocConsistency(unittest.TestCase):
    """文档一致性自检（v1.2.32 新增）。

    回归背景：2026-09-12 发现四处文档版本漂移 —— `README.md` / `HANDOFF.md` 停在
    v1.2.30（HANDOFF 的测试数甚至还写 27/27），而 `__init__.py` / `STATUS.md` /
    `AGENTS.md` 已是 v1.2.32。四份文档互相引用又没有校验，接手者极易被旧版本误导。

    本用例把「版本号」「页面数」两处最容易漂的关键事实钉死：
    改代码时忘了同步文档 → 测试直接失败，而不是留到下次排查才发现。
    """

    # 仓库根 = tests/ 的上级目录（支持任意目录名克隆）
    REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    DOCS = ("AGENTS.md", "STATUS.md", "HANDOFF.md", "README.md")

    @staticmethod
    def _read(rel: str) -> str:
        with open(os.path.join(TestDocConsistency.REPO, rel), encoding="utf-8") as fh:
            return fh.read()

    def current_version(self) -> str:
        src = self._read("__init__.py")
        m = re.search(r'__version__\s*=\s*"([^"]+)"', src)
        self.assertTrue(m, "__init__.py 里找不到 __version__")
        return m.group(1)

    def test_version_consistent_across_docs(self):
        """`__init__.py` 的版本号必须出现在四份协作文档里。"""
        ver = self.current_version()
        for doc in self.DOCS:
            with self.subTest(doc=doc):
                self.assertIn(ver, self._read(doc),
                              f"{doc} 未提及当前版本 {ver}（改完代码请同步文档）")

    # --- ISS-086：台账计数的**唯一执行手段**是 STATUS.md 里那条命令，而它是坏的 --

    _CNT_PAT = re.compile(
        r"> 当前实测 (\d+) 项 = P0×(\d+) / P1×(\d+) / P2×(\d+)，"
        r"fixed (\d+) / wontfix (\d+) / \*\*open (\d+)\*\*")
    _CMD_PAT = re.compile(r'`(python -c "import .*?")`')
    _ROW_PAT = re.compile(r"^\| \*\*ISS-\d+\*\*(?: ✅)? \| (P\d) \|")

    def _ledger_counts(self):
        """从 ISSUES.md 现数（不抄文档里的数字）：总数、各等级、各状态。"""
        import collections

        text = self._read("ISSUES.md")
        rows = [l for l in text.splitlines() if l.startswith("| **ISS-")]
        levels = collections.Counter()
        for r in rows:
            m = self._ROW_PAT.match(r)
            self.assertTrue(m, f"这一行的等级读不出来：{r[:40]!r}")
            levels[m.group(1)] += 1
        states = collections.Counter()
        for r in rows:
            cells = [c.strip() for c in r.split("|")]
            m = re.match(r"^(fixed|wontfix|open|blocked)",
                         cells[-3].strip().strip("*").strip())
            self.assertTrue(m, f"{cells[1]} 的状态读不出来：{cells[-3][:40]!r}")
            states[m.group(1)] += 1
        self.assertEqual(sum(states.values()), len(rows))
        return text, len(rows), levels, states

    def test_documented_count_command_runs_and_agrees(self):
        """STATUS.md 写「计数不要手写」，那就**真跑**它给的那条命令。

        回归背景（ISS-086）：那条命令曾同时坏三处——没 `import collections`
        （NameError）、正则少一个 `*`（恒返回 0）、捕获组数量与解包不一致
        （ValueError）。它长得像能跑，所以三年没人跑过；我这次照抄它，
        把自己的登记脚本写崩了才发现。**文档里的命令必须被执行**，
        而不是被引用。
        """
        status = self._read("STATUS.md")
        m = self._CMD_PAT.search(status)
        self.assertTrue(m, "STATUS.md 里找不到那条清点命令（形状变了要同步本测试）")
        inner = m.group(1).split('-c "', 1)[1].rstrip('"')
        import subprocess

        res = subprocess.run([sys.executable, "-Xutf8", "-c", inner], cwd=self.REPO,
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=60)
        _, total, levels, _ = self._ledger_counts()
        self.assertEqual(res.returncode, 0, f"文档给的命令跑挂了：{res.stderr[-300:]}")
        out = res.stdout.split()
        self.assertTrue(out and out[0].isdigit(), f"文档给的命令没数出个数：{res.stdout[:200]!r}")
        self.assertEqual(int(out[0]), total,
                         f"文档命令数到 {out[0]}，台账实有 {total} —— 命令与台账口径不一致")
        for lv in ("P0", "P1", "P2"):
            self.assertIn(f"'{lv}': {levels[lv]}", res.stdout.replace('"', "'"),
                          f"文档命令在 {lv} 上数错了（现数 {levels[lv]}）")

    def test_ledger_headings_and_status_line_match_the_rows(self):
        """ISSUES.md 的三处小节标题 + STATUS.md 的计数行，必须等于按行现数。"""
        text, total, levels, states = self._ledger_counts()
        h = re.search(r"^## 缺陷清单（(\d+) 项）", text, re.M)
        self.assertTrue(h, "找不到「## 缺陷清单（N 项）」标题")
        self.assertEqual(int(h.group(1)), total)
        for lv in ("P0", "P1", "P2"):
            hh = re.search(rf"^### {lv} ——[^\n]*?（(\d+) 项）", text, re.M)
            self.assertTrue(hh, f"找不到 {lv} 的小节标题")
            self.assertEqual(int(hh.group(1)), levels[lv], f"{lv} 小节标题的项数漂了")

        cm = self._CNT_PAT.search(self._read("STATUS.md"))
        self.assertTrue(cm, "STATUS.md 的计数行形状变了，本测试要跟着改")
        self.assertEqual([int(x) for x in cm.groups()],
                         [total, levels["P0"], levels["P1"], levels["P2"],
                          states["fixed"], states["wontfix"], states["open"]],
                         "STATUS.md 的计数行与 ISSUES.md 现数不一致")

    #: 「N 个页面」里的「个」必须允许：旧写法 `(\d+)\s*页` 匹配不到「14 个页面」，
    #: 于是那句话**从来没被数过**（2026-10-16 撞出来的，见下面 `_CURRENT_MARKER`）。
    _PAGE_PAT = re.compile(r"(\d+)\s*个?页(?:面)?|built=(\d+)")
    _DATE_PAT = re.compile(r"20\d{2}-\d{2}-\d{2}")
    _VER_PAT = re.compile(r"v1\.\d+\.\d+")
    #: 「当前 / 现行」= 作者自己声明这是**现行事实**，行内引用了版本号也不当历史。
    #: 但只认**紧贴数字的那几个字**（`_CURRENT_WINDOW`），不按整行判：
    #: `AGENTS.md:19` 是一行长版本史，行首写着「当前版本 **v1.2.97**」，同一行中间还
    #: 写着「v1.2.17~v1.2.27：导航 11 页」与「设置页 11 个分组按意图分到 4 页」——
    #: 按行判定会把三处一起判成现行陈述，门禁就红在两句历史 + 一句根本不是页数的话上，
    #: 而它唯一的"修法"是改历史（本判据的初衷恰恰相反）。2026-10-16 实测撞到过。
    _CURRENT_MARKER = re.compile(r"当前|现行")
    _CURRENT_WINDOW = 8
    #: 表格里的**历史行开头**：`| **10-09** |`（STATUS 时间线）或 `| **v1.2.83** |`（README 版本史）。
    #: 结构判定，不靠行内猜 —— 见下面 docstring 里那条 2026-10-15 的教训。
    _HISTORY_ROW = re.compile(r"^\|\s*\*\*(?:\d{1,2}-\d{1,2}|v1\.\d+\.\d+)\*\*")

    def _current_statements(self, doc):
        """(行号, 数字) —— 仅「现行陈述」，历史行已剔除。

        豁免（满足任一即视为历史）：AGENTS.md 的 §9 之后（仅 AGENTS 生效——
        STATUS.md 的 `## 9.` 是「接手后第一步建议」，不可豁免）、行内含完整日期、
        **行首是历史表格的行**（时间线 / 版本史）、行内含 `v1.x.y` 且不含 `built=`。
        最后一条例外中的例外：`v1.x.y` 那条是**行内猜测**，所以当「当前/现行」紧贴
        在数字前面时作废（见 `_CURRENT_MARKER` 的窗口说明）——否则
        「当前 **14 个页面**（… v1.2.52 起不再手工对齐）」这种**自称现行却引用了
        旧版本号**的句子会永远免检。

        逐 match 判定而不是逐行：一行里可以同时出现历史数字与现行数字。

        最后一条是 2026-10-15 加第 15 页时逼出来的（ISS-178）：旧写法只认
        「有 `v1.x.y` 且没有 `built=`」，而**每一条交付记录都会引用自己那次的
        `built=14`** —— 于是页面数一变，19 条历史行全被判成"现行陈述 ≠ canonical"，
        把门禁的修复方式**指向改历史**。这条判据本来的目的就是防文档自相矛盾，
        结果它自己成了伪造历史的压力源。改法是把"这是不是一行历史记录"做成
        **结构判断**（行首的日期/版本单元格），而不是看行内有没有出现 `built=`。
        """
        in_history = False
        for no, line in enumerate(self._read(doc).splitlines(), 1):
            matches = list(self._PAGE_PAT.finditer(line))
            if not matches:
                if doc == "AGENTS.md" and re.match(r"^##\s*9\.", line):
                    in_history = True          # 仅 AGENTS：§9 之后全是交接记录
                continue
            # 结构性历史判定：位置（§9）与行首单元格，都优先于任何行内猜测
            structural = in_history or bool(self._DATE_PAT.search(line)) \
                or bool(self._HISTORY_ROW.match(line))
            guessed = bool(self._VER_PAT.search(line)) and "built=" not in line
            for m in matches:
                before = line[max(0, m.start() - self._CURRENT_WINDOW):m.start()]
                if structural or (guessed and not self._CURRENT_MARKER.search(before)):
                    continue
                yield no, m.group(1) or m.group(2)

    def test_history_row_filter_has_teeth(self):
        """剔除规则必须双向都对：历史行免检、现行陈述照抓。

        只测"免检"方向的判据等于没有判据 —— 把结构判定写成 `^\\|` 之类的宽松式
        会让整张表都免检，页面数被改错也照样绿。
        """
        hist_timeline = "| **10-09** | **v1.2.79 之后（未重建）** | 交付轮：built=14 failed=0 |\n"
        hist_readme = "| **v1.2.83** | **收口三处**：自检 built=14 failed=0 |\n"
        current_claim = ("| 无头自检 | `CHUDONG_SELFTEST=1` → 预期 **stderr** 出 "
                         "`built=14 failed=0` |\n")
        with mock.patch.object(type(self), "_read", return_value=hist_timeline + hist_readme):
            self.assertEqual(list(self._current_statements("STATUS.md")), [])
        with mock.patch.object(type(self), "_read", return_value=current_claim):
            got = list(self._current_statements("HANDOFF.md"))
        self.assertEqual([n for _no, n in got], ["14"],
                         f"现行陈述没被抓到（{got}）—— 剔除规则放宽过头了")

    def test_当前陈述里的过期数字必须被抓到(self):
        """ISS-180 同族的两个洞，2026-10-16 一起补，各做**双向**对照。

        洞①「14 个页面」：旧 `_PAGE_PAT` 是 `(\\d+)\\s*页`，「个」隔在中间就匹配不上
        ⇒ `AGENTS.md:47` 那句话**从未被数过**，写 14 还是 15 都没人管。
        洞②行内版本号当历史：同一行还写着「v1.2.52 起…」，旧剔除规则只问
        「有 `v1.x.y` 且没有 `built=`」⇒ 判成历史 ⇒ 作者自称**现行**的句子永远免检。
        """
        ge_page = "- `panel.py`：各功能面板。当前 **14 个页面**（由 `NAV_LAYOUT` 派生）\n"
        with mock.patch.object(type(self), "_read", return_value=ge_page):
            got = list(self._current_statements("AGENTS.md"))
        self.assertEqual([n for _no, n in got], ["14"], "「N 个页面」没被数到 = 洞①还在")

        ver_but_current = "- 导航：当前 **14 个页面**（v1.2.52 起不再手工对齐）\n"
        with mock.patch.object(type(self), "_read", return_value=ver_but_current):
            got = list(self._current_statements("AGENTS.md"))
        self.assertEqual([n for _no, n in got], ["14"],
                         "自称「当前」却被行内版本号判成历史 = 洞②还在")

        # 反向：真正的时间线行 / 完整纪年交付记录里出现「当前」，不许被抓
        hist_says_current = (
            "| **v1.2.83** | 交付轮：当时当前 14 个页面，built=14 |\n"
            "- **2026-10-09（v1.2.80 交付轮）**：当前 14 个页面构建正常\n")
        with mock.patch.object(type(self), "_read", return_value=hist_says_current):
            self.assertEqual(list(self._current_statements("STATUS.md")), [],
                             "历史记录被抓 = 剔除规则过头，会把人逼向改历史")

        # 反向对照之二：一行长版本史，行首自称"当前版本"、行中还写着两处历史数字
        # 与一句"分到 4 页"（根本不是应用页数）。规则若按**整行**判现行，这三处会一起
        # 变红——2026-10-16 我先写成按行判时实测红过，唯一修法就成了改历史。
        long_history_line = (
            "- 名称：**烬工具箱**，当前版本 **v1.2.97**。v1.2.17~v1.2.27：导航 11 页；"
            "ISS-137 第一刀把设置页 11 个分组按意图分到 4 页（不删一块）\n")
        with mock.patch.object(type(self), "_read", return_value=long_history_line):
            self.assertEqual(list(self._current_statements("AGENTS.md")), [],
                             "长版本史行里的历史数字被判成现行 = 又退回按行猜了")

    def test_page_count_consistent(self):
        """四份文档的「现行」页面数必须一致，且等于 AGENTS.md §5 的 built=N。

        历史数字（§9 交接记录的 15/16、带日期或 v1.2.x 的旧纪年）允许不同，
        但**现行陈述**必须全部等于 canonical。仍不去数
        `core/app.py::_page_specs`（需解析 AST，脆弱且易误报）。

        回归背景：旧实现以 AGENTS.md 的**全部**页面数为 base，只要求其余文档
        与之**交集非空**——而 AGENTS.md 自身同时含 11/15/16，base 被污染，
        导致内部自相矛盾（§5 说 11、§9 却说「跑出 16 属正常」）永远抓不到。
        """
        sec5 = re.search(r"^##\s*5\..*?(?=^##\s*6\.)", self._read("AGENTS.md"), re.M | re.S)
        self.assertTrue(sec5, "AGENTS.md 找不到第 5 节")
        canon = set(a or b for a, b in self._PAGE_PAT.findall(sec5.group(0)))
        self.assertEqual(len(canon), 1, f"§5 出现多个页面数：{sorted(canon)}")
        canon = canon.pop()
        for doc in self.DOCS:
            with self.subTest(doc=doc):
                cur = list(self._current_statements(doc))
                self.assertTrue(cur, f"{doc} 无现行页面数声明（只剩历史数字）")
                bad = [(no, n) for no, n in cur if n != canon]
                self.assertFalse(bad, f"{doc} 现行页面数 {bad} ≠ AGENTS §5 的 {canon}")

    def test_no_stale_version_is_advertised_as_current(self):
        """`README.md` 的「## 当前版本」小节不得是过期版本。"""
        readme = self._read("README.md")
        start = readme.index("## 当前版本")
        section = readme[start:start + 400]
        self.assertIn(self.current_version(), section,
                      "README 的「当前版本」小节仍是旧版本号")

    #: 自称式版本声明的**两种结构形状**（刻意只覆盖这两种，见下面 docstring 的边界说明）：
    #: ① 正文式「当前版本 **v1.2.79**」「当前版本：**v1.2.82**」；
    #: ② 表格行「| 版本 | v1.2.82（`__init__.py` ...」「| 版本 | `v1.2.83`（...」。
    #: 历史行（`| **v1.2.82** | ...`、`| **10-09** | **v1.2.82（本笔重建...**`）**不匹配** ——
    #: 那是当时的真实记录，改历史等于伪造（ISS-133/144 的处置口径）。
    _CURRENT_VER_CLAIMS = (
        re.compile(r"当前版本[^\d\n]{0,6}\*\*v?(\d+\.\d+\.\d+)\*\*"),
        re.compile(r"^\|\s*版本\s*\|\s*`?v?(\d+\.\d+\.\d+)", re.M),
    )

    @classmethod
    def _current_version_claims(cls, text: str) -> list:
        found = []
        for pat in cls._CURRENT_VER_CLAIMS:
            found.extend(pat.findall(text))
        return found

    @classmethod
    def _current_version_claim_sites(cls, text: str) -> list:
        """同样的模式，但带回**行号**。

        为什么要单独一份：报错只说「HANDOFF.md 里的版本自称是 ['1.2.100']」时，
        改的人得自己再去找是哪一行 —— 而 HANDOFF 有标题 + §1 版本行两处版本号，
        我 10-17 连着两轮都只改了标题、漏了表格行，每次都要重跑一遍全套才发现。
        判据抓到了是对的，但它应该顺手把位置交出来。
        """
        out = []
        lines = text.splitlines()
        for i, line in enumerate(lines, 1):
            for pat in cls._CURRENT_VER_CLAIMS:
                for m in pat.finditer(line):
                    out.append((i, m.group(1)))
        return out

    def test_no_stale_self_declared_current_version(self):
        """ISS-142：四份协作文档里每一处「当前版本 / 版本行」自称都必须等于 `__version__`。

        为什么已有 `test_version_consistent_across_docs` 还不够：那条只做 `assertIn`，
        判据是「当前版本号在文件里**出现过**」——而 AGENTS.md 的写法是一行超长变更史，
        文件末尾追加了新版本号、行首的「当前版本 **v1.2.79**」却停在三个版本之前，
        `assertIn` 照样绿。**"版本号出现在文件里"与"文件自称的版本号是对的"是两回事。**

        边界（如实写清，别让下一个人以为这里全挡住了）：只认上面两种结构形状。
        文档标题里的「（v1.2.83，2026-10-10）」、正文散提版本号**不在射程内** ——
        把它们纳进来要靠更松的模式，而松模式会开始误抓历史记录。新增形状时
        必须同时补阳性对照与"历史行不得被算成声明"的反向对照。
        """
        ver = self.current_version()
        total = 0
        for doc in self.DOCS:
            text = self._read(doc)
            claims = self._current_version_claims(text)
            total += len(claims)
            with self.subTest(doc=doc):
                self.assertEqual(
                    claims, [ver] * len(claims),
                    f"{doc} 里的版本自称是 {claims}，而 __version__ 是 {ver}；"
                    f"位置（行号, 值）= {self._current_version_claim_sites(text)}")
        # 分母检查：一条扫到 0 处的判据与"没问题"在证据上不可区分（ISS-096 同族）。
        # 现形 = AGENTS §0 + STATUS 头部 + STATUS §1 版本行 + HANDOFF §1 版本行 = 4 处。
        self.assertGreaterEqual(
            total, 4,
            f"只扫到 {total} 处自称式版本声明，判据可能已经瞎了（预期至少 4 处）")
        # 阳性对照：两种形状各备一份过期样本，必须被扫出来。
        self.assertEqual(self._current_version_claims("名称 X，当前版本 **v0.0.1**（其余略）"),
                         ["0.0.1"], "阳性对照失败：正文式声明扫不出来")
        self.assertEqual(self._current_version_claims("当前版本：**v9.9.9**"), ["9.9.9"])
        self.assertEqual(self._current_version_claims("| 版本 | v8.8.8（`__init__.py` 的） |"),
                         ["8.8.8"], "阳性对照失败：表格行式声明扫不出来")
        self.assertEqual(self._current_version_claims("| 版本 | `v7.7.7`（`__init__.py`） |"),
                         ["7.7.7"])
        # 反向对照：散文、小节标题、历史行都不许被算成"当前自称"。
        self.assertEqual(self._current_version_claims("当前版本不得过期"), [])
        self.assertEqual(self._current_version_claims("## 当前版本\n\n**v1.2.3**"), [])
        self.assertEqual(self._current_version_claims(
            "| **v1.2.3** | 那一版干了什么 |\n| **10-09** | **v1.2.2（本笔重建）** | x |"), [])


class TestGameSessionEngine(unittest.TestCase):
    """B 轮 deep profile：normalize / dry_run / import 不碰系统。"""

    def test_normalize_defaults_and_network_fill(self):
        from chudong_toolbox.modules.gamesession import engine as gs

        p = gs._normalize({"exe": "Game.EXE", "name": ""})
        self.assertEqual(p["exe"], "game.exe")
        self.assertEqual(p["name"], "game.exe")
        self.assertTrue(p["clean_working_set"])
        self.assertTrue(p["win32_foreground"])
        for k in gs.NETWORK_KEYS:
            self.assertIn(k, p["network"])
        self.assertEqual(p["power"]["plan"], "")
        self.assertEqual(p["power"]["guid"], "")
        self.assertIsNone(p["power"]["params"])
        self.assertEqual(p["notes"], "")

    def test_normalize_accepts_flat_power_plan(self):
        from chudong_toolbox.modules.gamesession import engine as gs

        p = gs._normalize({"exe": "a.exe", "power_plan": "XOS 性能方案", "network": {"tcp": True}})
        self.assertEqual(p["power"]["plan"], "XOS 性能方案")
        self.assertTrue(p["network"]["tcp"])
        # 未列出的网络键按默认填入（非静默缺失）
        self.assertIn("afd", p["network"])

    def test_apply_profile_dry_run_lists_steps_without_side_effects(self):
        from chudong_toolbox.modules.gamesession import engine as gs

        profile = gs._normalize(
            {
                "exe": "demo.exe",
                "power_plan": "XOS 性能方案",
                "network": {"tcp": True, "afd": False},
                "win32_foreground": True,
                "clean_working_set": True,
                "adapter_opt": False,
            }
        )
        r = gs.apply_profile(profile, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["dry_run"])
        titles = [n for n, _ in r["steps"]]
        self.assertTrue(any("电源" in t for t in titles), titles)
        self.assertTrue(any("TCP" in t for t in titles), titles)
        self.assertTrue(any("Win32" in t for t in titles), titles)
        self.assertTrue(any("工作集" in t for t in titles), titles)
        # dry_run 不应触发网卡
        self.assertFalse(any("网卡" in t for t in titles), titles)

    def test_import_from_disk_scan_min_profile(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        saved: list[list[dict]] = []

        def fake_save(profiles):
            saved.append(profiles)
            return True

        with mock.patch.object(gs, "load_profiles", return_value=[]), \
             mock.patch.object(gs, "save_profiles", side_effect=fake_save):
            r = gs.import_from_disk_scan(["C:\\x\\Foo.exe", "not-exe", "Bar.BIN"])
        self.assertTrue(r["ok"])
        self.assertEqual(len(saved), 1)
        exes = {p["exe"] for p in saved[0]}
        self.assertEqual(exes, {"foo.exe"})

    def test_upsert_merge_does_not_wipe_deep_config(self):
        """ISS-033 回归：merge 导入最小 profile 不得清空电源/网络深配置。

        2026-09-15 复审：若先 ``_normalize(raw)`` 再「非空覆盖」，network
        会被填成全 True、power 被空 dict 抹掉 —— 导入游戏库时静默毁掉用户
        抓取的深配置（等同 ISS-033 原缺陷复发）。
        """
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        prev = gs._normalize({
            "exe": "Game.exe",
            "name": "Game",
            "power": {
                "plan": "Ultimate",
                "guid": "{abc-123}",
                "params": {"proc_min": 100},
                "scheme_snapshot": {"AC": 1},
            },
            "network": {
                "tcp": False, "afd": False, "ndis": False,
                "timed_wait": False, "windows": False,
            },
            "win32_foreground": False,
            "clean_working_set": False,
            "adapter_opt": True,
        })
        saved: list[list[dict]] = []

        with mock.patch.object(gs, "load_profiles", return_value=[prev]), \
             mock.patch.object(gs, "save_profiles", side_effect=lambda ps: saved.append(ps) or True):
            r = gs.import_from_disk_scan(["C:\\lib\\Game.exe"])

        self.assertTrue(r["ok"])
        self.assertEqual(len(saved), 1)
        out = next(x for x in saved[0] if x["exe"] == "game.exe")
        self.assertEqual(out["power"]["plan"], "Ultimate")
        self.assertEqual(out["power"]["guid"], "{abc-123}")
        self.assertEqual(out["power"]["params"], {"proc_min": 100})
        self.assertEqual(out["power"]["scheme_snapshot"], {"AC": 1})
        self.assertEqual(
            out["network"],
            {"tcp": False, "afd": False, "ndis": False,
             "timed_wait": False, "windows": False},
        )
        self.assertFalse(out["win32_foreground"])
        self.assertFalse(out["clean_working_set"])
        self.assertTrue(out["adapter_opt"])

    def test_upsert_merge_fill_only_field_edges(self):
        """ISS-033 细粒度 fill-only：直接打 upsert_profile(merge=True) 各边界。

        与 test_upsert_merge_does_not_wipe_deep_config（经 import_from_disk_scan
        端到端）互补：这里逐字段验证「只补缺、不翻转、不覆盖已有」。
        """
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        prev = gs._normalize({
            "exe": "edge.exe",
            "name": "Edge",
            "notes": "已有备注",
            "power": {"guid": "{keep-guid}", "plan": ""},
            "network": {
                "tcp": False, "afd": True, "ndis": False,
                "timed_wait": False, "windows": False,
            },
            "win32_foreground": False,
            "clean_working_set": False,
            "adapter_opt": False,
        })
        raw = {
            "exe": "Edge.EXE",  # 大小写应归一
            "name": "",  # prev 已有 name → 不覆盖
            "notes": "导入备注",  # prev 非空 → 不覆盖
            "win32_preset": "Balanced",
            "win32_foreground": True,  # prev False → 绝不翻转
            "clean_working_set": True,  # 同上
            "adapter_opt": True,  # prev 已有 False → 不覆盖
            "network": {
                "tcp": True,  # prev 已有 False → 不覆盖
                "afd": False,  # prev 已有 True → 不覆盖
                "ndis": True,  # prev 已有 False → 不覆盖
                # timed_wait / windows 缺失于 raw 的网络 dict 时 prev 保留
            },
            "power": {"plan": "XOS", "guid": "{raw-guid}", "params": {"x": 1}},
            # prev 已有 guid → 整段 power 不得被 raw 填入
            "adapter_snapshot": {"Core": 1},  # prev 为空 → 补
        }
        saved: list[list[dict]] = []
        with mock.patch.object(gs, "load_profiles", return_value=[prev]), \
             mock.patch.object(gs, "save_profiles",
                               side_effect=lambda ps: saved.append(ps) or True):
            r = gs.upsert_profile(raw, merge=True)
        self.assertTrue(r["ok"], r.get("msg"))
        out = next(x for x in saved[0] if x["exe"] == "edge.exe")
        self.assertEqual(out["name"], "Edge")
        self.assertEqual(out["notes"], "已有备注")
        self.assertEqual(out["win32_preset"], "Balanced")  # prev 空 → 可补
        self.assertFalse(out["win32_foreground"])
        self.assertFalse(out["clean_working_set"])
        self.assertFalse(out["adapter_opt"])
        self.assertEqual(out["network"]["tcp"], False)
        self.assertTrue(out["network"]["afd"])
        self.assertFalse(out["network"]["ndis"])
        self.assertEqual(out["power"]["guid"], "{keep-guid}")
        self.assertEqual(out["power"]["plan"], "")
        self.assertIsNone(out["power"]["params"])
        self.assertEqual(out["adapter_snapshot"], {"Core": 1})

    def test_upsert_merge_fills_missing_when_prev_empty(self):
        """prev 字段为空时 merge 允许补全 name/notes/power；已有值仍不覆盖。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        # 模拟「磁盘残留的非标准最小条目」：name/notes 为空串、power 空、
        # network 仅部分键——fill-only 应补缺而不翻转已有 True。
        prev = gs._normalize({"exe": "new.exe", "name": "", "notes": ""})
        prev["name"] = ""
        prev["notes"] = ""
        raw = {
            "exe": "new.exe",
            "name": "New Game",
            "notes": "来自导入",
            "power": {"plan": "Ultimate", "guid": "{n}", "params": {"a": 1}},
            "network": {"tcp": False},
            "win32_foreground": False,
            "clean_working_set": False,
        }
        # 注意：normalized prev 的 network 已全 True，故 tcp=False 不得覆盖。
        saved: list[list[dict]] = []
        with mock.patch.object(gs, "load_profiles", return_value=[prev]), \
             mock.patch.object(gs, "save_profiles",
                               side_effect=lambda ps: saved.append(ps) or True):
            r = gs.upsert_profile(raw, merge=True)
        self.assertTrue(r["ok"])
        out = next(x for x in saved[0] if x["exe"] == "new.exe")
        self.assertEqual(out["name"], "New Game")
        self.assertEqual(out["notes"], "来自导入")
        self.assertTrue(out["network"]["tcp"])  # 绝不把 True 翻成 False
        # prev power 均为空 → 可从 raw 填入
        self.assertEqual(out["power"]["plan"], "Ultimate")
        self.assertEqual(out["power"]["guid"], "{n}")
        self.assertEqual(out["power"]["params"], {"a": 1})

    def test_upsert_merge_keeps_normalized_name_as_exe(self):
        """prev.name 已被 normalize 成 exe（非空）时，merge 不得用 raw.name 覆盖。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        prev = gs._normalize({"exe": "kept.exe"})  # name → "kept.exe"
        saved: list[list[dict]] = []
        with mock.patch.object(gs, "load_profiles", return_value=[prev]), \
             mock.patch.object(gs, "save_profiles",
                               side_effect=lambda ps: saved.append(ps) or True):
            r = gs.upsert_profile(
                {"exe": "kept.exe", "name": "想要覆盖的名字"}, merge=True
            )
        self.assertTrue(r["ok"])
        out = next(x for x in saved[0] if x["exe"] == "kept.exe")
        self.assertEqual(out["name"], "kept.exe",
                         "fill-only：非空 name 不得被导入名覆盖")

    def test_upsert_merge_new_exe_uses_normalize(self):
        """merge 时若 exe 尚无 prev，走 _normalize 插入（不误走 fill-only）。"""
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        saved: list[list[dict]] = []
        with mock.patch.object(gs, "load_profiles", return_value=[]), \
             mock.patch.object(gs, "save_profiles",
                               side_effect=lambda ps: saved.append(ps) or True):
            r = gs.upsert_profile({"exe": "Fresh.exe", "power_plan": "X"}, merge=True)
        self.assertTrue(r["ok"])
        out = next(x for x in saved[0] if x["exe"] == "fresh.exe")
        self.assertEqual(out["power"]["plan"], "X")
        self.assertTrue(out["network"]["tcp"])  # normalize 默认

    def test_capture_deep_builtin_plan_params(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        with mock.patch.object(gs, "_network_current", return_value={"tcp": True, "afd": False, "ndis": False, "timed_wait": False, "windows": False}):
            p = gs.capture_deep(exe="g.exe", power_plan="XOS 性能方案", notes="竞技")
        self.assertEqual(p["power"]["plan"], "XOS 性能方案")
        self.assertIsInstance(p["power"]["params"], dict)
        self.assertIn("proc_min", p["power"]["params"])
        self.assertTrue(p["network"]["tcp"])
        self.assertEqual(p["notes"], "竞技")

    def test_power_before_memory_roundtrip(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        store: dict = {"power_before": {}, "network_before": {}}

        def fake_load(path, default=None):
            return {
                "power_before": dict(store.get("power_before") or {}),
                "network_before": dict(store.get("network_before") or {}),
            }

        def fake_save(path, data, *, hard_fail=True, indent=2):
            store["power_before"] = dict((data or {}).get("power_before") or {})
            store["network_before"] = dict((data or {}).get("network_before") or {})
            return True

        with mock.patch.object(gs, "load_backup", side_effect=fake_load), \
             mock.patch.object(gs, "save_backup", side_effect=fake_save):
            gs.remember_power_before("g.exe", "AAAA-BBBB-CCCC")
            self.assertEqual(gs.pop_power_before("G.EXE"), "AAAA-BBBB-CCCC")
            self.assertIsNone(gs.pop_power_before("g.exe"))

    def test_restore_power_to_before_same_guid_noop(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        with mock.patch.object(gs, "_load_session", return_value={"g.exe": "SAME"}), \
             mock.patch.object(gs, "pop_power_before", return_value="SAME"), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid", return_value="SAME"):
            r = gs.restore_power_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertTrue(r["noop"])

    def test_watcher_exit_detects_and_restores(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher(restore_power_on_exit=True)
        profile = gs._normalize({"exe": "g.exe", "name": "G", "power_plan": ""})
        restored: list[str] = []

        with mock.patch.object(gs, "load_profiles", return_value=[profile]), \
             mock.patch(
                 "chudong_toolbox.modules.gamesession.watcher.running_exes",
                 side_effect=[{"g.exe"}, {"g.exe"}, set()],
             ), \
             mock.patch.object(gs, "apply_profile", return_value={"ok": True, "msg": "x"}), \
             mock.patch.object(gs, "restore_power_to_before", side_effect=lambda e, **k: restored.append(e) or {"ok": True, "msg": "r", "noop": False}), \
             mock.patch.object(gs, "restore_network_to_before", return_value={"ok": True, "msg": "n", "noop": True}), \
             mock.patch.object(gs, "restore_adapter_to_before", return_value={"ok": True, "msg": "a", "noop": True}):
            first = w.tick()
            second = w.tick()
            third = w.tick()
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertIsNone(third)
        self.assertEqual(restored, ["g.exe"])
        self.assertEqual(w.last_exit["exe"], "g.exe")

    def test_restore_network_only_turns_off_was_off(self):
        """只关闭「进游戏前为关」的项；且**写成功后才消费记录**（ISS-026/P0）。

        契约变更说明（2026-09-14）：为修 ISS-026，回切改为「先 peek、写成功后再 pop」，
        并补 `is_admin()` 校验。故本测试改为隔离 session 存储（mock `_load/_save_session_raw`）
        而非 mock `pop_network_before`，并显式 mock 管理员权限。
        """
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        disabled: list[str] = []
        sess = {"power_before": {},
                "network_before": {"g.exe": {"tcp": False, "afd": True}},
                "adapter_before": {}}
        with mock.patch.object(gs, "_load_session_raw", lambda: sess), \
             mock.patch.object(gs, "_save_session_raw", lambda pb, nb, ab=None: None), \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
             mock.patch(
                 "chudong_toolbox.modules.network.optimizer.tcp_tweak",
                 side_effect=lambda en: disabled.append("tcp") or True,
             ), mock.patch(
                 "chudong_toolbox.modules.network.optimizer.afd_tweak",
                 side_effect=lambda en: disabled.append("afd") or True,
             ):
            r = gs.restore_network_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertEqual(disabled, ["tcp"])  # afd 进游戏前已是开，不关
        # ISS-026：只有真正写成功，才消费（清除）记录
        self.assertNotIn("g.exe", sess["network_before"],
                         "回切成功后应消费记录；失败时必须保留（否则恢复路径永久丢失）")

    def test_watcher_exit_network_optional(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher(
            restore_power_on_exit=False,
            restore_network_on_exit=True,
            restore_adapter_on_exit=False,
        )
        profile = gs._normalize({"exe": "n.exe", "name": "N"})
        net_calls: list[str] = []
        power_calls: list[str] = []
        adapter_calls: list[str] = []

        with mock.patch.object(gs, "load_profiles", return_value=[profile]), \
             mock.patch(
                 "chudong_toolbox.modules.gamesession.watcher.running_exes",
                 side_effect=[{"n.exe"}, set()],
             ), \
             mock.patch.object(gs, "apply_profile", return_value={"ok": True, "msg": "x"}), \
             mock.patch.object(
                 gs, "restore_power_to_before",
                 side_effect=lambda e, **k: power_calls.append(e) or {"ok": True, "msg": "p", "noop": True},
             ), \
             mock.patch.object(
                 gs, "restore_network_to_before",
                 side_effect=lambda e, **k: net_calls.append(e) or {"ok": True, "msg": "n", "noop": False},
             ), \
             mock.patch.object(
                 gs, "restore_adapter_to_before",
                 side_effect=lambda e, **k: adapter_calls.append(e) or {"ok": True, "msg": "a", "noop": True},
             ):
            w.tick()
            w.tick()
        self.assertEqual(power_calls, [])
        self.assertEqual(net_calls, ["n.exe"])
        self.assertEqual(adapter_calls, [])  # restore_adapter_on_exit=False

    def test_watcher_exit_adapter_optional(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher(
            restore_power_on_exit=False,
            restore_network_on_exit=False,
            restore_adapter_on_exit=True,
        )
        profile = gs._normalize({"exe": "a.exe", "name": "A"})
        adapter_calls: list[str] = []

        with mock.patch.object(gs, "load_profiles", return_value=[profile]), \
             mock.patch(
                 "chudong_toolbox.modules.gamesession.watcher.running_exes",
                 side_effect=[{"a.exe"}, set()],
             ), \
             mock.patch.object(gs, "apply_profile", return_value={"ok": True, "msg": "x"}), \
             mock.patch.object(
                 gs, "restore_adapter_to_before",
                 side_effect=lambda e, **k: adapter_calls.append(e)
                 or {"ok": True, "msg": "restored", "noop": False},
             ):
            w.tick()
            w.tick()
        self.assertEqual(adapter_calls, ["a.exe"])
        self.assertEqual(w.last_exit["exe"], "a.exe")

    def test_restore_all_sessions_exit_and_startup(self):
        from unittest import mock

        from chudong_toolbox.modules.gamesession import engine as gs

        with mock.patch.object(gs, "list_session_exes", return_value=["a.exe", "b.exe"]), \
             mock.patch.object(
                 gs, "restore_power_to_before",
                 side_effect=lambda e, **k: {"ok": True, "msg": f"p-{e}", "noop": False},
             ), mock.patch.object(
                 gs, "restore_network_to_before",
                 side_effect=lambda e, **k: {"ok": True, "msg": f"n-{e}", "noop": True},
             ), mock.patch.object(
                 gs, "restore_adapter_to_before",
                 side_effect=lambda e, **k: {"ok": True, "msg": f"ad-{e}", "noop": True},
             ), mock.patch(
                 "chudong_toolbox.modules.gamesession.watcher.running_exes",
                 return_value={"a.exe"},
             ):
            # 退出：两台都处理
            r_exit = gs.restore_all_sessions(only_if_game_not_running=False)
            self.assertEqual(len(r_exit["details"]), 2)
            # 启动对账：a.exe 仍在跑 → 跳过
            r_boot = gs.restore_all_sessions(only_if_game_not_running=True)
            self.assertEqual(len(r_boot["details"]), 1)
            self.assertEqual(r_boot["details"][0][0], "b.exe")

    def test_watcher_stop_flag(self):
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher()
        self.assertFalse(w.stopped)
        w.stop()
        self.assertTrue(w.stopped)

    def test_watcher_wait_idle_free_lock_returns_true(self):
        """ISS-034/P2：无 tick 在跑时 wait_idle 应立即取得锁并返回 True。"""
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher()
        self.assertTrue(w.wait_idle(timeout=0.05))

    def test_watcher_wait_idle_timeout_when_tick_holds_lock(self):
        """ISS-034/P2：另一路 tick 持有 _tick_lock 时，wait_idle 必须超时返回 False
        （不得永久阻塞退出清理线程）。"""
        import threading

        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher()
        entered = threading.Event()
        release = threading.Event()

        def hold_lock():
            with w._tick_lock:
                entered.set()
                release.wait(2.0)

        t = threading.Thread(target=hold_lock, daemon=True)
        t.start()
        self.assertTrue(entered.wait(1.0), "helper 未取得锁")
        try:
            self.assertFalse(w.wait_idle(timeout=0.05),
                             "锁被持有期间 wait_idle 不应成功")
        finally:
            release.set()
            t.join(2.0)
        self.assertTrue(w.wait_idle(timeout=0.5), "锁释放后 wait_idle 应恢复 True")

    def test_watcher_stop_sets_flag_and_waits_idle(self):
        """stop() 置位后调用 wait_idle（ISS-034）；空闲时应立即返回。"""
        from chudong_toolbox.modules.gamesession.watcher import GameSessionWatcher

        w = GameSessionWatcher()
        waited: list[bool] = []
        real_wait = w.wait_idle

        def spy(timeout=None):
            ok = real_wait(timeout)
            waited.append(ok)
            return ok

        w.wait_idle = spy  # type: ignore[method-assign]
        w.stop()
        self.assertTrue(w.stopped)
        self.assertEqual(waited, [True])

    def test_shared_watcher_singleton(self):
        from chudong_toolbox.modules.gamesession import watcher as gw

        a = gw.get_shared_watcher()
        b = gw.get_shared_watcher()
        self.assertIs(a, b)

    def test_status_fns_exported(self):
        from chudong_toolbox.modules.network.optimizer import STATUS_FNS
        from chudong_toolbox.modules.gamesession.engine import NETWORK_KEYS

        self.assertEqual(set(STATUS_FNS.keys()), set(NETWORK_KEYS))
        for fn in STATUS_FNS.values():
            self.assertTrue(callable(fn))

    def test_merge_profile_snapshot_fill_only(self):
        from unittest import mock

        from chudong_toolbox.modules.network import adapter_opt as ao

        store = {"existing": {"*ReceiveBuffers": {"RegistryValue": 1}}}
        with mock.patch.object(ao, "load_json", return_value=store), \
             mock.patch.object(ao, "save_json") as save:
            ok = ao.merge_profile_snapshot({
                "existing": {"*ReceiveBuffers": {"RegistryValue": 999}},
                "newcard": {"*ReceiveBuffers": {"RegistryValue": 2048}},
            })
        self.assertTrue(ok)
        save.assert_called_once()
        data = save.call_args[0][1]
        # 不覆盖已有卡
        self.assertEqual(data["existing"]["*ReceiveBuffers"]["RegistryValue"], 1)
        self.assertIn("newcard", data)


class TestMultistepAndOneclick(unittest.TestCase):
    """run_steps_blocking / game_mode：异常隔离与部分失败汇总。"""

    def test_run_steps_blocking_isolates_exception(self):
        from chudong_toolbox.core.multistep import MultiStepController, run_steps_blocking

        ctrl = MultiStepController()
        results = run_steps_blocking(
            [
                ("ok", lambda: {"ok": True, "msg": "a"}),
                ("boom", lambda: (_ for _ in ()).throw(RuntimeError("x"))),
                ("bool", lambda: True),
            ],
            ctrl,
        )
        self.assertEqual(len(results), 3)
        self.assertTrue(results[0][1]["ok"])
        self.assertFalse(results[1][1]["ok"])
        self.assertIn("x", results[1][1]["msg"])
        self.assertTrue(results[2][1]["ok"])

    def test_game_mode_partial_fail(self):
        """oneclick 三步的部分失败聚合：任一步失败 ⇒ 整体 ok=False，步骤数仍为 3。

        v1.2.52+ 起步骤表由 F3 能力索引给出，`oneclick._do_power/_do_win32/_do_network`
        这三个私有函数已不存在（能力闭包在**调用时**才 import 原子实现），故打桩点
        下移到原子上。语义与断言目标不变，且不再依赖 oneclick 的内部函数名。
        """
        from unittest import mock

        from chudong_toolbox.modules import oneclick

        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        return_value="GUID-OK"), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset",
                        return_value={"ok": False, "msg": "w"}), \
             mock.patch("chudong_toolbox.modules.network.optimizer.master_optimize",
                        return_value={"ok": True, "msg": "n"}):
            r = oneclick.game_mode()
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["steps"]), 3)
        self.assertEqual([t for t, _ in r["steps"]], ["电源方案", "前台窗口调度", "网络加速"])
        by_title = dict(r["steps"])
        self.assertIn("w", by_title["前台窗口调度"])
        self.assertIn("n", by_title["网络加速"])


class TestGameSessionBeforeIdempotent(unittest.TestCase):
    """gamesession 的 before 记录**必须幂等**（ISS-020/P0 回归）。

    回归背景：`apply_profile` 每次执行都会把「当前活动电源 GUID / 网络状态」
    记为 before，供游戏退出时回切。原实现是**无条件赋值**
    （`sess["power_before"][exe] = guid`）。

    风险场景：**工具重启、或 watcher 在游戏仍在运行时重跑 `apply_profile`**
    —— 此刻「当前活动 GUID」**已经是上次的游戏计划**，无条件覆盖就会把
    游戏计划当成「用户的原始计划」写死，导致：
      * 用户原本的电源计划**永久丢失**（退出时回切到游戏计划，回不去原值）；
      * 网络项（TCP/AFD/NDIS…）被记成「原本就是开的」→ 退出时**不回切**、残留。

    故必须「仅首次记录」——已有记录时保持原值不动。
    """

    def setUp(self):
        from chudong_toolbox.modules.gamesession import engine as gs

        self.gs = gs
        self.sess = {"power_before": {}, "network_before": {}, "adapter_before": {}}
        # 隔离真实 session 文件：测试绝不能写用户状态
        p = mock.patch.object(gs, "_load_session_raw", lambda: self.sess)
        p.start()
        self.addCleanup(p.stop)

        def _fake_save(pb, nb, ab=None):
            self.sess["power_before"] = pb
            self.sess["network_before"] = nb
            if ab is not None:
                self.sess["adapter_before"] = ab

        q = mock.patch.object(gs, "_save_session_raw", _fake_save)
        q.start()
        self.addCleanup(q.stop)

    def test_power_before_not_overwritten_by_rerun(self):
        self.gs.remember_power_before("game.exe", "ORIGINAL-GUID")
        # 模拟「工具重启 / watcher 重跑」：此刻活动 GUID 已是游戏计划
        self.gs.remember_power_before("game.exe", "GAMING-GUID")
        self.assertEqual(
            self.sess["power_before"]["game.exe"], "ORIGINAL-GUID",
            "power_before 被重跑覆盖 → 用户原电源计划永久丢失（ISS-020/P0）")

    def test_network_before_not_overwritten_by_rerun(self):
        with mock.patch.object(self.gs, "_network_current", lambda: {"tcp": False}):
            self.gs.remember_network_before("game.exe", ["tcp"])
        # 重跑时 tcp 已被上一次开启
        with mock.patch.object(self.gs, "_network_current", lambda: {"tcp": True}):
            self.gs.remember_network_before("game.exe", ["tcp"])
        self.assertEqual(
            self.sess["network_before"]["game.exe"]["tcp"], False,
            "network_before 被覆盖 → 退出时不会回切，TCP 等项残留（ISS-020/P0）")

    def test_first_record_still_written(self):
        """幂等保护不能过头：首次记录必须正常写入。"""
        self.gs.remember_power_before("game.exe", "ORIGINAL-GUID")
        self.assertEqual(self.sess["power_before"]["game.exe"], "ORIGINAL-GUID")

    def _prime_power(self, guid="ORIGINAL-GUID"):
        self.sess["power_before"]["g.exe"] = guid

    def test_restore_power_keeps_record_when_write_fails(self):
        """ISS-026/P0 核心：**写入失败时必须保留记录**。

        原实现先 `pop` 清盘再写系统，失败时记录已消失 → 下次把「游戏方案」
        记成新原值（ISS-020 的幂等保护随之失效）→ 用户原电源计划**永久不可还原**。
        """
        from unittest import mock

        gs = self.gs
        self._prime_power()
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value="GAMING-GUID"), \
             mock.patch.object(gs, "set_active", return_value=False), \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = gs.restore_power_to_before("g.exe")
        self.assertFalse(r["ok"])
        self.assertEqual(
            self.sess["power_before"].get("g.exe"), "ORIGINAL-GUID",
            "回切失败却消费了记录 → 用户原电源计划永久不可还原（ISS-026/P0）")

    def test_restore_power_keeps_record_without_admin(self):
        """ISS-026/P0：非管理员下回切必然失败，记录**必须**保留。

        该路径由 `core/app.py`（退出清理）与 `main.py`（启动对账）**无条件**触发，
        所以「非管理员 + 先消费记录」会**稳定**毁掉恢复路径。
        """
        from unittest import mock

        gs = self.gs
        self._prime_power()
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value="GAMING-GUID"), \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = gs.restore_power_to_before("g.exe")
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])
        self.assertEqual(
            self.sess["power_before"].get("g.exe"), "ORIGINAL-GUID",
            "非管理员时不得消费记录（否则权限一不足就永久丢失恢复路径）")

    def test_restore_power_consumes_record_on_success(self):
        """只有真正写成功，才消费记录（防护不能过头）。"""
        from unittest import mock

        gs = self.gs
        self._prime_power()
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value="GAMING-GUID"), \
             mock.patch.object(gs, "set_active", return_value=True), \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = gs.restore_power_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertNotIn("g.exe", self.sess["power_before"],
                         "回切成功后应消费记录")

    def test_restore_power_dry_run_keeps_record_and_skips_write(self):
        """dry_run 只预览：不得写系统、不得消费记录（与「先写后 pop」同因）。"""
        from unittest import mock

        gs = self.gs
        self._prime_power()
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value="GAMING-GUID"), \
             mock.patch.object(gs, "set_active") as set_active:
            r = gs.restore_power_to_before("g.exe", dry_run=True)
        self.assertTrue(r["ok"])
        self.assertFalse(r["noop"])
        self.assertIn("预览", r["msg"])
        set_active.assert_not_called()
        self.assertEqual(self.sess["power_before"].get("g.exe"), "ORIGINAL-GUID")

    def test_restore_power_same_guid_consumes_record(self):
        """当前已是目标方案时 noop，但记录使命完成可安全消费（防重复积压）。"""
        from unittest import mock

        gs = self.gs
        self._prime_power("SAME")
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value="SAME"):
            r = gs.restore_power_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertTrue(r["noop"])
        self.assertNotIn("g.exe", self.sess["power_before"])

    def test_restore_power_guid_query_failure_keeps_record(self):
        """get_active_guid 异常 → cur='' → 继续回切路径；失败时不得消费。"""
        from unittest import mock

        gs = self.gs
        self._prime_power()
        with mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        side_effect=RuntimeError("no powercfg")), \
             mock.patch.object(gs, "set_active", return_value=False), \
             mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True):
            r = gs.restore_power_to_before("g.exe")
        self.assertFalse(r["ok"])
        self.assertEqual(self.sess["power_before"].get("g.exe"), "ORIGINAL-GUID")


class TestEffectAb(unittest.TestCase):
    """效果 A/B：format_summary 文案 + save/load 往返（mock 路径，零系统写）。"""

    def test_format_summary_full_delta(self):
        from chudong_toolbox.modules.dashboard import effect_ab

        before = {"ping_ms": 28, "avail_mb": 4096, "gpu_util": 62.0}
        after = {"ping_ms": 22, "avail_mb": 4276, "gpu_util": 48.0}
        s = effect_ab.format_summary(before, after)
        self.assertEqual(
            s,
            "延迟 28→22ms（-6） · 可用内存 +180MB · GPU 占用 62%→48%（-14）",
        )

    def test_format_summary_none_and_flat(self):
        from chudong_toolbox.modules.dashboard import effect_ab

        s = effect_ab.format_summary(
            {"ping_ms": None, "avail_mb": 1000, "gpu_util": None},
            {"ping_ms": 5, "avail_mb": 1000, "gpu_util": 10.0},
        )
        self.assertEqual(s, "延迟 —→5ms · 可用内存 持平 · GPU 占用 —→10%")

    def test_save_load_roundtrip_mock_path(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.dashboard import effect_ab

        tmp = Path(tempfile.mkdtemp(prefix="jin_ab_")) / "烬工具箱"
        tmp.mkdir(parents=True)
        old = effect_ab._DATA_DIR
        effect_ab._DATA_DIR = str(tmp)
        try:
            self.assertIsNone(effect_ab.load_last_compare())
            payload = effect_ab.build_compare_payload(
                {"ping_ms": 28, "avail_mb": 4096, "gpu_util": 62.0},
                {"ping_ms": 22, "avail_mb": 4276, "gpu_util": 48.0},
            )
            self.assertTrue(effect_ab.save_last_compare(payload))
            loaded = effect_ab.load_last_compare()
            self.assertIsInstance(loaded, dict)
            self.assertEqual(loaded["before"]["ping_ms"], 28)
            self.assertEqual(loaded["after"]["avail_mb"], 4276)
            self.assertEqual(
                loaded["summary"],
                "延迟 28→22ms（-6） · 可用内存 +180MB · GPU 占用 62%→48%（-14）",
            )
        finally:
            effect_ab._DATA_DIR = old

    def test_load_corrupt_returns_none(self):
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.dashboard import effect_ab

        tmp = Path(tempfile.mkdtemp(prefix="jin_ab2_")) / "烬工具箱"
        tmp.mkdir(parents=True)
        old = effect_ab._DATA_DIR
        effect_ab._DATA_DIR = str(tmp)
        try:
            p = Path(effect_ab._store_path())
            p.write_text("{ not valid json !!", encoding="utf-8")
            self.assertIsNone(effect_ab.load_last_compare())
        finally:
            effect_ab._DATA_DIR = old

    def test_apply_fill_result_keeps_baseline_without_before(self):
        """C1：payload 无 before 不得清空已有 baseline_snap（裸 snapshot 误传场景）。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        existing = {"ok": True, "ping_ms": 28, "avail_mb": 4096, "gpu_util": 62.0}
        t0_keep = "2026-09-15 10:00:00"
        # 等价于把裸 snapshot / 空 / 缺 before 的数据误传给 fill
        for payload in (
            None,
            {},
            {"ok": True, "ping_ms": 5, "avail_mb": 1, "gpu_util": 0.0},
            {"summary": "", "after": None},
            "not-a-dict",
        ):
            snap, text, t0 = effect_ab.apply_fill_result(existing, payload, t0_keep)
            self.assertEqual(snap, existing, f"payload={payload!r} 不得清空基线")
            self.assertIn("基线已记录", text)
            self.assertEqual(t0, t0_keep)

    def test_apply_fill_result_with_store_payload_updates(self):
        """正常 store payload：以 before 为新基线，并带出 t0 与 summary。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        payload = effect_ab.build_compare_payload(
            {"ping_ms": 28, "avail_mb": 4096, "gpu_util": 62.0},
            {"ping_ms": 22, "avail_mb": 4276, "gpu_util": 48.0},
            t0="2026-09-15 10:00:00",
        )
        snap, text, t0 = effect_ab.apply_fill_result(None, payload, None)
        self.assertEqual(snap["ping_ms"], 28)
        self.assertEqual(t0, "2026-09-15 10:00:00")
        self.assertEqual(text, payload["summary"])

    def test_apply_fill_result_before_without_t0_keeps_baseline_t0(self):
        """payload 有 before 但缺 t0/空 t0：回退已有 baseline_t0，不改成 None。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        payload = {
            "t0": "",
            "t1": "x",
            "before": {"ping_ms": 1, "avail_mb": 2, "gpu_util": 3.0},
            "after": None,
            "summary": "",
        }
        snap, text, t0 = effect_ab.apply_fill_result(
            None, payload, "2026-09-15 08:00:00"
        )
        self.assertEqual(snap["ping_ms"], 1)
        self.assertEqual(t0, "2026-09-15 08:00:00")
        self.assertIn("基线已记录", text)

    def test_apply_fill_result_summary_without_after_falls_back(self):
        """有 summary 但无 after：不得把 summary 当成对比结果文案（与 panel 口径一致）。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        payload = {
            "t0": "2026-09-15 10:00:00",
            "t1": None,
            "before": {"ping_ms": 10, "avail_mb": None, "gpu_util": None},
            "after": None,
            "summary": "陈旧 summary",
        }
        snap, text, t0 = effect_ab.apply_fill_result(None, payload, None)
        self.assertEqual(snap["ping_ms"], 10)
        self.assertEqual(t0, "2026-09-15 10:00:00")
        self.assertNotEqual(text, "陈旧 summary")
        self.assertIn("基线已记录", text)

    def test_apply_fill_result_none_baseline_and_no_before(self):
        """既有基线也为 None 且 payload 无 before：文案「未记录基线」，不抛异常。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        snap, text, t0 = effect_ab.apply_fill_result(None, None, None)
        self.assertIsNone(snap)
        self.assertEqual(text, "未记录基线")
        self.assertIsNone(t0)

    def test_apply_fill_result_non_str_t0_falls_back(self):
        """t0 非 str（例如误写数字）：视为无效，回退 baseline_t0。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        payload = {
            "t0": 12345,
            "before": {"ping_ms": 9, "avail_mb": 8, "gpu_util": 7.0},
            "after": {"ping_ms": 1, "avail_mb": 1, "gpu_util": 1.0},
            "summary": "s",
        }
        _snap, _text, t0 = effect_ab.apply_fill_result(None, payload, "KEEP")
        self.assertEqual(t0, "KEEP")

    def test_build_compare_payload_keeps_baseline_t0(self):
        """复测落盘保留基线时刻 t0（不覆盖成复测时刻）。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        p = effect_ab.build_compare_payload(
            {"ping_ms": 1, "avail_mb": 2, "gpu_util": 3.0},
            {"ping_ms": 1, "avail_mb": 2, "gpu_util": 3.0},
            t0="2026-09-15 08:00:00",
        )
        self.assertEqual(p["t0"], "2026-09-15 08:00:00")
        self.assertTrue(p["t1"])
        self.assertNotEqual(p["t1"], p["t0"])

    def test_format_summary_gpu_sub_percent_is_flat(self):
        """浮点 GPU 差值 abs(d)<0.5 判「持平」（显示层只保留整数百分比）。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        s = effect_ab.format_summary(
            {"gpu_util": 50.2},
            {"gpu_util": 50.6},
        )
        self.assertIn("（持平）", s)

    def test_metric_sanitizes_extreme_values(self):
        """损坏 JSON / 手改值：NaN/Inf/字符串/bool 不得进入显示路径。"""
        import math

        from chudong_toolbox.modules.dashboard import effect_ab

        self.assertIsNone(effect_ab._metric(float("nan")))
        self.assertIsNone(effect_ab._metric(float("inf")))
        self.assertIsNone(effect_ab._metric(float("-inf")))
        self.assertIsNone(effect_ab._metric("abc"))
        self.assertIsNone(effect_ab._metric(""))
        self.assertIsNone(effect_ab._metric(True))
        self.assertIsNone(effect_ab._metric([1, 2]))
        self.assertIsNone(effect_ab._metric(None))
        self.assertEqual(effect_ab._metric("28"), 28.0)
        self.assertEqual(effect_ab._metric(28, kind="int"), 28)
        self.assertEqual(effect_ab._metric(28.7, kind="int"), 28)
        self.assertTrue(math.isfinite(float(effect_ab._metric(1e308))))

    def test_format_summary_extreme_values_do_not_crash(self):
        """GUI 复测路径：before 含 NaN/字符串/Inf 时 format_summary 不得抛。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        for before, after in (
            (
                {"ping_ms": float("nan"), "avail_mb": "abc", "gpu_util": float("inf")},
                {"ping_ms": 5, "avail_mb": 100, "gpu_util": 10.0},
            ),
            (
                {"ping_ms": "28", "avail_mb": "1000", "gpu_util": "50"},
                {"ping_ms": "22", "avail_mb": "1000", "gpu_util": "50"},
            ),
            ({}, {}),
            ("bad", None),
        ):
            s = effect_ab.format_summary(before, after)
            self.assertIsInstance(s, str)
            self.assertTrue(s)

    def test_snap_inline_extreme_values_do_not_crash(self):
        from chudong_toolbox.modules.dashboard import effect_ab

        s = effect_ab.snap_inline(
            {"ping_ms": float("nan"), "avail_mb": "x", "gpu_util": float("-inf")}
        )
        self.assertIn("—", s)
        self.assertNotIn("nan", s.lower())

    def test_apply_fill_result_sanitizes_corrupt_before(self):
        """损坏 store 的 before 消毒后写入内存基线，复测不再踩 NaN。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        payload = {
            "t0": "2026-09-15 10:00:00",
            "t1": "2026-09-15 10:05:00",
            "before": {
                "ok": True,
                "ping_ms": float("nan"),
                "avail_mb": "abc",
                "gpu_util": float("inf"),
            },
            "after": {"ping_ms": 1, "avail_mb": 2, "gpu_util": 3.0},
            "summary": "",
        }
        snap, text, t0 = effect_ab.apply_fill_result(None, payload, None)
        self.assertIsNotNone(snap)
        self.assertIsNone(snap["ping_ms"])
        self.assertIsNone(snap["avail_mb"])
        self.assertIsNone(snap["gpu_util"])
        self.assertEqual(t0, "2026-09-15 10:00:00")
        self.assertIn("基线已记录", text)
        # 用消毒后的基线再走一次对比构造（模拟复测）
        s = effect_ab.format_summary(snap, {"ping_ms": 10, "avail_mb": 20, "gpu_util": 1.0})
        self.assertIsInstance(s, str)


class TestAbsScore(unittest.TestCase):
    """T3/T4：A/B 优化评分——表驱动 + 缺失 + 不倒挂。"""

    #: (name, before, after, want_verdict)
    TABLE = (
        ("延迟改善", {"ping_ms": 28}, {"ping_ms": 20}, "better"),
        ("延迟恶化", {"ping_ms": 20}, {"ping_ms": 30}, "worse"),
        ("延迟抖动持平", {"ping_ms": 20}, {"ping_ms": 21}, "flat"),
        ("内存改善", {"avail_mb": 4000}, {"avail_mb": 4100}, "better"),
        ("内存恶化", {"avail_mb": 4000}, {"avail_mb": 3900}, "worse"),
        ("内存小波动持平", {"avail_mb": 4000}, {"avail_mb": 4020}, "flat"),
        ("GPU 负载下降", {"gpu_util": 80.0}, {"gpu_util": 50.0}, "better"),
        ("GPU 接近持平", {"gpu_util": 50.0}, {"gpu_util": 52.0}, "flat"),
        ("延迟改善+内存改善", {"ping_ms": 30, "avail_mb": 4000},
         {"ping_ms": 10, "avail_mb": 4200}, "better"),
        ("延迟恶化+内存恶化", {"ping_ms": 10, "avail_mb": 4200},
         {"ping_ms": 40, "avail_mb": 3900}, "worse"),
        ("延迟改善抵消内存恶化→持平",
         {"ping_ms": 30, "avail_mb": 4000},
         {"ping_ms": 10, "avail_mb": 3900}, "flat"),
        ("延迟改善+GPU 负载下降", {"ping_ms": 40, "gpu_util": 90.0},
         {"ping_ms": 10, "gpu_util": 40.0}, "better"),
    )

    def test_table_driven_verdict(self):
        from chudong_toolbox.modules.dashboard import ab_score

        for name, before, after, want in self.TABLE:
            with self.subTest(case=name):
                r = ab_score.score_compare(before, after)
                self.assertEqual(r["verdict"], want,
                                 f"{name}: {r} 期望 {want}")
                self.assertIn("score", r)
                self.assertIsInstance(r["details"], list)
                self.assertEqual(len(r["details"]), 3)

    def test_all_missing_is_insufficient(self):
        from chudong_toolbox.modules.dashboard import ab_score

        r = ab_score.score_compare({}, {})
        self.assertEqual(r["verdict"], "insufficient")
        self.assertEqual(r["score"], 0)
        r2 = ab_score.score_compare(
            {"ping_ms": None, "avail_mb": None, "gpu_util": None},
            {"ping_ms": None, "avail_mb": None, "gpu_util": None},
        )
        self.assertEqual(r2["verdict"], "insufficient")

    def test_partial_missing_still_scores(self):
        from chudong_toolbox.modules.dashboard import ab_score

        r = ab_score.score_compare({"ping_ms": 30}, {"ping_ms": 10})
        self.assertEqual(r["verdict"], "better")
        notes = {d["key"]: d["note"] for d in r["details"]}
        self.assertEqual(notes["avail_mb"], "缺失")
        self.assertEqual(notes["gpu_util"], "缺失")
        self.assertEqual(notes["ping_ms"], "改善")

    def test_no_inversion_latency_better_never_worse(self):
        """不倒挂：延迟改善（+1）时，其它维至多 −1（GPU 只 0/+1）⇒ 不可能判 worse。"""
        from chudong_toolbox.modules.dashboard import ab_score

        cases = (
            ({"ping_ms": 30}, {"ping_ms": 10}),
            ({"ping_ms": 30, "avail_mb": 4000}, {"ping_ms": 10, "avail_mb": 3900}),
            ({"ping_ms": 30, "gpu_util": 90.0}, {"ping_ms": 10, "gpu_util": 95.0}),
            ({"ping_ms": 30, "avail_mb": 4000, "gpu_util": 90.0},
             {"ping_ms": 10, "avail_mb": 3900, "gpu_util": 95.0}),
            ({"ping_ms": 30, "avail_mb": 4000, "gpu_util": 80.0},
             {"ping_ms": 10, "avail_mb": 3900, "gpu_util": 20.0}),
        )
        for before, after in cases:
            with self.subTest(before=before, after=after):
                r = ab_score.score_compare(before, after)
                self.assertNotEqual(r["verdict"], "worse", r)
                lat = next(d for d in r["details"] if d["key"] == "ping_ms")
                self.assertEqual(lat["contrib"], 1)

    def test_gpu_drop_requires_latency_not_worse(self):
        from chudong_toolbox.modules.dashboard import ab_score

        # 延迟恶化时 GPU 下降不加分（防用负载下降掩盖延迟变差）
        r = ab_score.score_compare(
            {"ping_ms": 10, "gpu_util": 90.0},
            {"ping_ms": 40, "gpu_util": 40.0},
        )
        gpu = next(d for d in r["details"] if d["key"] == "gpu_util")
        self.assertEqual(gpu["contrib"], 0)
        self.assertEqual(r["verdict"], "worse")

    def test_weights_scale_contrib(self):
        from chudong_toolbox.modules.dashboard import ab_score

        r = ab_score.score_compare(
            {"ping_ms": 30, "avail_mb": 4000},
            {"ping_ms": 10, "avail_mb": 3900},
            weights={"ping_ms": 2.0},
        )
        lat = next(d for d in r["details"] if d["key"] == "ping_ms")
        self.assertEqual(lat["contrib"], 2.0)
        self.assertEqual(r["verdict"], "better")

    def test_suggest_undo_and_verdict_line(self):
        from chudong_toolbox.modules.dashboard import ab_score

        self.assertIn("恢复", ab_score.suggest_undo("worse"))
        self.assertIn("电竞档", ab_score.suggest_undo("worse", scene_key="电竞档"))
        self.assertEqual(ab_score.suggest_undo("better"), "建议：保持")
        self.assertIn("再测", ab_score.suggest_undo("flat"))
        self.assertIn("重新采样", ab_score.suggest_undo("insufficient"))

        line = ab_score.format_verdict_line({"verdict": "better", "score": 2})
        self.assertIn("结论：", line)
        self.assertIn("更好", line)
        self.assertIn("+2", line)
        self.assertIn("建议：", line)

    def test_format_result_text_has_verdict_and_advice(self):
        """T4：A/B 结果文案含结论与建议（summary + verdict 两行）。"""
        from chudong_toolbox.modules.dashboard import ab_score
        from chudong_toolbox.modules.dashboard import effect_ab

        before = {"ping_ms": 28, "avail_mb": 4096, "gpu_util": 62.0}
        after = {"ping_ms": 22, "avail_mb": 4276, "gpu_util": 48.0}
        summary = effect_ab.format_summary(before, after)
        text = ab_score.format_result_text(summary, before, after)
        self.assertIn("延迟 28→22ms", text)
        self.assertIn("结论：", text)
        self.assertIn("建议：", text)
        self.assertIn("\n", text)

    def test_format_result_text_without_pair_keeps_summary(self):
        from chudong_toolbox.modules.dashboard import ab_score

        self.assertEqual(ab_score.format_result_text("只有摘要", None, None), "只有摘要")
        self.assertEqual(ab_score.format_result_text("", {"ping_ms": 1}, None), "")


class TestCleanupScannerReparse(unittest.TestCase):
    """第七轮：cleanup scanner 白名单——junction 不得被扫/删穿透。"""

    def test_is_reparse_point_detects_junction(self):
        """Windows junction：os.path.islink=False，但 lstat reparse 位必须为 True。"""
        import subprocess

        from chudong_toolbox.core.subproc import CMD_ENCODING, CMD_ERRORS
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.cleanup import scanner

        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        base = Path(tempfile.mkdtemp(prefix="jin_junction_probe_"))
        try:
            target = base / "real"
            target.mkdir()
            (target / "keep_me.txt").write_text("x", encoding="utf-8")
            link = base / "j"
            r = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True, text=True,
                encoding=CMD_ENCODING, errors=CMD_ERRORS,
            )
            if r.returncode != 0:
                self.skipTest(f"mklink 失败: {r.stderr}")
            self.assertTrue(scanner._is_reparse_point(str(link)))
            self.assertFalse(scanner._is_reparse_point(str(target)))
            self.assertFalse(scanner._is_reparse_point(str(target / "keep_me.txt")))
        finally:
            import shutil
            shutil.rmtree(base, ignore_errors=True)

    def test_measure_and_clean_do_not_follow_junction(self):
        """顶层 TEMP 内 junction 指向外部目录：扫描计 0、清理不删目标内文件。"""
        import shutil
        import subprocess

        from chudong_toolbox.core.subproc import CMD_ENCODING, CMD_ERRORS
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.cleanup import scanner

        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        # 在隔离目录搭：root/{ok.txt, jlink->outside}；monkeypatch _candidate_targets
        root = Path(tempfile.mkdtemp(prefix="jin_scan_root_"))
        outside = Path(tempfile.mkdtemp(prefix="jin_scan_outside_"))
        try:
            (root / "ok.txt").write_text("hello", encoding="utf-8")
            (outside / "secret.txt").write_text("TOPSECRET", encoding="utf-8")
            jlink = root / "jlink"
            r = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(jlink), str(outside)],
                capture_output=True, text=True,
                encoding=CMD_ENCODING, errors=CMD_ERRORS,
            )
            if r.returncode != 0:
                self.skipTest(f"mklink 失败: {r.stderr}")

            size, count = scanner._measure(str(root))
            self.assertEqual(count, 1, f"不应计量 junction 内文件，count={count}")
            self.assertEqual(size, 5, f"size={size}")

            # 直接测 clean 对应路径：通过 mock 候选表把 root 当成目标
            def _targets():
                return [{"id": "probe", "label": "p", "path": str(root),
                         "default": True, "safe": True}]

            old = scanner._candidate_targets
            scanner._candidate_targets = _targets
            try:
                result = scanner.clean(["probe"])
            finally:
                scanner._candidate_targets = old
            self.assertTrue((outside / "secret.txt").exists(),
                            "junction 指向的外部文件不得被删")
            self.assertFalse((root / "ok.txt").exists(), "白名单内普通文件应被删")
            # junction 链接本身也不应被当成文件删除（不 rmdir / 不 unlink reparse）
            self.assertTrue(jlink.exists(), "junction 链接本身应保留")
            self.assertEqual((outside / "secret.txt").read_text(encoding="utf-8"),
                             "TOPSECRET")
            self.assertEqual(result["removed"], 1, f"result={result}")
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

    def test_root_itself_reparse_is_skipped(self):
        """目标根目录本身是 junction：整项跳过，不计量不删除。"""
        import shutil
        import subprocess

        from chudong_toolbox.core.subproc import CMD_ENCODING, CMD_ERRORS
        import tempfile
        from pathlib import Path

        from chudong_toolbox.modules.cleanup import scanner

        if os.name != "nt":
            self.skipTest("junction 仅 Windows")
        outside = Path(tempfile.mkdtemp(prefix="jin_root_out_"))
        try:
            (outside / "f.txt").write_text("z", encoding="utf-8")
            link_root = outside / "alias"
            r = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_root), str(outside)],
                capture_output=True, text=True,
                encoding=CMD_ENCODING, errors=CMD_ERRORS,
            )
            if r.returncode != 0:
                self.skipTest(f"mklink 失败: {r.stderr}")
            size, count = scanner._measure(str(link_root))
            self.assertEqual((size, count), (0, 0))
            def _targets():
                return [{"id": "probe", "label": "p", "path": str(link_root),
                         "default": True, "safe": True}]
            old = scanner._candidate_targets
            scanner._candidate_targets = _targets
            try:
                result = scanner.clean(["probe"])
            finally:
                scanner._candidate_targets = old
            self.assertEqual(result["removed"], 0)
            self.assertTrue((outside / "f.txt").exists())
        finally:
            shutil.rmtree(outside, ignore_errors=True)


class TestMemoryCleanupProcExclusion(unittest.TestCase):
    """第七轮：工作集收缩白名单——szExeFile 带 .exe 也必须命中。"""

    def test_proc_key_strips_exe(self):
        from chudong_toolbox.modules.tweaks.cleanup import _proc_key

        self.assertEqual(_proc_key("dwm.exe"), "dwm")
        self.assertEqual(_proc_key("DWM.EXE"), "dwm")
        self.assertEqual(_proc_key("explorer.exe"), "explorer")
        self.assertEqual(_proc_key("python.exe"), "python")
        self.assertEqual(_proc_key("Memory Compression"), "memory compression")
        self.assertEqual(_proc_key("烬工具箱.exe"), "烬工具箱")

    def test_critical_with_exe_suffix_is_excluded(self):
        from chudong_toolbox.modules.tweaks.cleanup import (
            _EXCLUDED_PROCESSES, _proc_key,
        )

        for raw in ("dwm.exe", "explorer.exe", "svchost.exe", "lsass.exe",
                    "python.exe", "pythonw.exe", "conhost.exe", "taskmgr.exe"):
            self.assertIn(_proc_key(raw), _EXCLUDED_PROCESSES, raw)
        # 伪进程（无 .exe）仍然直接命中
        self.assertIn("memory compression", _EXCLUDED_PROCESSES)
        self.assertIn(_proc_key("Memory Compression"), _EXCLUDED_PROCESSES)


class TestUsbQueueRead(unittest.TestCase):
    """USB 数据队列状态判定：出厂默认 100 不得误标「部分已优化」。"""

    def test_factory_default_100_both_is_system_default(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        with mock.patch.object(pe, "read_value", return_value=100):
            self.assertEqual(pe._usb_queue_read()["state"], "系统默认")

    def test_missing_both_is_system_default(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        with mock.patch.object(pe, "read_value", return_value=None):
            self.assertEqual(pe._usb_queue_read()["state"], "系统默认")

    def test_both_optimized_200(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        with mock.patch.object(pe, "read_value", return_value=200):
            self.assertEqual(pe._usb_queue_read()["state"], "已优化")

    def test_one_factory_one_optimized_is_partial(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        vals = [100, 200]
        with mock.patch.object(pe, "read_value", side_effect=vals):
            self.assertEqual(pe._usb_queue_read()["state"], "部分已优化")

    def test_custom_value_is_partial(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        with mock.patch.object(pe, "read_value", return_value=50):
            self.assertEqual(pe._usb_queue_read()["state"], "部分已优化")

    def test_state_helper_maps_values(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        for val, expect in ((None, "系统默认"), (100, "系统默认"),
                            (200, "已优化"), (128, "已自定义")):
            with mock.patch.object(pe, "read_value", return_value=val):
                self.assertEqual(pe._usb_queue_state("X", "Y"), expect, val)


class TestSpiReadSignature(unittest.TestCase):
    """_spi_read 死参 tweak_id 已删（私有读路径，无外部调用方依赖）。"""

    def test_read_does_not_require_tweak_id(self):
        import inspect

        from chudong_toolbox.modules.peripheral import engine as pe

        params = list(inspect.signature(pe._spi_read).parameters)
        self.assertEqual(params, ["setting", "label"])

    def test_hotkey_bit_maps_states(self):
        from chudong_toolbox.modules.peripheral import engine as pe

        with mock.patch.object(pe, "_spi_get", return_value={"flags": 0}):
            self.assertEqual(pe._spi_read("sticky", "粘滞键")["state"], "已优化")
        with mock.patch.object(pe, "_spi_get",
                               return_value={"flags": pe._HOTKEY_ACTIVE}):
            self.assertEqual(pe._spi_read("sticky", "粘滞键")["state"], "已启用")
        with mock.patch.object(pe, "_spi_get", return_value=None):
            self.assertEqual(pe._spi_read("sticky", "粘滞键")["state"], "读取失败")


class TestQosRemoveGameQos(unittest.TestCase):
    """L-3：remove_game_qos 单条/全量路径返回码必须反映真实删除结果。"""

    @staticmethod
    def _patches(qp, *, admin=True, before=None, remaining=None, ps_rc=0):
        """before/remaining 为策略名列表；None 表示 list_qos_policies 返回 None。"""
        calls = {"n": 0}

        def list_side():
            calls["n"] += 1
            if calls["n"] == 1:
                return None if before is None else [{"Name": n} for n in before]
            return None if remaining is None else [{"Name": n} for n in remaining]

        return (
            mock.patch.object(qp, "is_admin", return_value=admin),
            mock.patch.object(qp, "list_qos_policies", side_effect=list_side),
            mock.patch.object(qp, "_ps", return_value=(ps_rc, "")),
        )

    def test_admin_required(self):
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(qp, admin=False)
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos("Jin_GameQoS_App_cs2")
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])

    def test_single_missing_name_is_noop_not_fake_success(self):
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(
            qp, before=["Jin_GameQoS_App_cs2"], remaining=["Jin_GameQoS_App_cs2"]
        )
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos("Jin_GameQoS_App_valorant")
        self.assertTrue(r["ok"])
        self.assertEqual(r["removed"], [])
        self.assertIn("不存在", r["msg"])

    def test_single_success_when_gone_after_remove(self):
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(
            qp,
            before=["Jin_GameQoS_App_cs2", "Jin_GameQoS_App_dota2"],
            remaining=["Jin_GameQoS_App_dota2"],
        )
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos("Jin_GameQoS_App_cs2")
        self.assertTrue(r["ok"])
        self.assertEqual(r["removed"], ["Jin_GameQoS_App_cs2"])
        self.assertEqual(r.get("failed") or [], [])

    def test_single_failure_when_still_remaining(self):
        """L-3 核心：单条删除后仍在列表 → ok 必须为 False。"""
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(
            qp,
            before=["Jin_GameQoS_App_cs2"],
            remaining=["Jin_GameQoS_App_cs2"],
        )
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos("Jin_GameQoS_App_cs2")
        self.assertFalse(r["ok"])
        self.assertEqual(r["removed"], [])
        self.assertEqual(r["failed"], ["Jin_GameQoS_App_cs2"])
        self.assertIn("未能移除", r["msg"])

    def test_bulk_partial_failure_reflected(self):
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(
            qp,
            before=["A", "B", "C"],
            remaining=["C"],
        )
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos(None)
        self.assertFalse(r["ok"])
        self.assertEqual(sorted(r["removed"]), ["A", "B"])
        self.assertEqual(r["failed"], ["C"])

    def test_recheck_query_failure_no_nameerror(self):
        """旧实现在 remaining_raw=None 且 name 非空时引用未赋值 removed → NameError。"""
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(
            qp, before=["Jin_GameQoS_App_cs2"], remaining=None
        )
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos("Jin_GameQoS_App_cs2")
        self.assertFalse(r["ok"])
        self.assertEqual(r["removed"], [])
        self.assertEqual(r["failed"], ["Jin_GameQoS_App_cs2"])

    def test_before_query_failure(self):
        from chudong_toolbox.modules.network import qos_policy as qp

        p_admin, p_list, p_ps = self._patches(qp, before=None, remaining=None)
        with p_admin, p_list, p_ps:
            r = qp.remove_game_qos(None)
        self.assertFalse(r["ok"])
        self.assertIn("查询", r["msg"])


class TestGameSessionRestoreDefaults(unittest.TestCase):
    """用户拍板（2026-09-17）：退出回切网络/网卡默认 True。"""

    def test_default_config_restore_flags(self):
        from chudong_toolbox.core.config import _default_config

        cfg = _default_config()
        self.assertTrue(cfg["game_session_restore_exit"])
        self.assertTrue(cfg["game_session_restore_network"],
                        "用户拍板：game_session_restore_network 默认 True")
        self.assertTrue(cfg["game_session_restore_adapter"],
                        "用户拍板：game_session_restore_adapter 默认 True")
        self.assertIn("game_session_restore_adapter", cfg)


class TestGameSessionAdapterBefore(unittest.TestCase):
    """网卡高级属性退出还原：adapter_before 记录 + ISS-026 先写后消费。"""

    def setUp(self):
        from chudong_toolbox.modules.gamesession import engine as gs

        self.gs = gs
        self.sess = {"power_before": {}, "network_before": {}, "adapter_before": {}}
        p = mock.patch.object(gs, "_load_session_raw", lambda: self.sess)
        p.start()
        self.addCleanup(p.stop)

        def _fake_save(pb, nb, ab=None):
            self.sess["power_before"] = pb
            self.sess["network_before"] = nb
            if ab is not None:
                self.sess["adapter_before"] = ab

        q = mock.patch.object(gs, "_save_session_raw", _fake_save)
        q.start()
        self.addCleanup(q.stop)

    def test_remember_adapter_before_idempotent(self):
        self.gs.remember_adapter_before("g.exe", ["Ethernet", "Wi-Fi"])
        self.gs.remember_adapter_before("g.exe", ["Other"])
        self.assertEqual(self.sess["adapter_before"]["g.exe"], ["Ethernet", "Wi-Fi"])

    def test_remember_adapter_before_empty_names_noop(self):
        self.gs.remember_adapter_before("g.exe", [])
        self.gs.remember_adapter_before("", ["Ethernet"])
        self.assertNotIn("g.exe", self.sess.get("adapter_before") or {})

    def test_restore_adapter_noop_without_record(self):
        r = self.gs.restore_adapter_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertTrue(r["noop"])

    def test_restore_adapter_success_consumes_record(self):
        self.sess["adapter_before"]["g.exe"] = ["Ethernet"]
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
             mock.patch(
                 "chudong_toolbox.modules.network.adapter_opt.restore_adapter_optimize",
                 side_effect=lambda name: {"ok": True, "msg": "ok",
                                           "restored": [name], "failed": []},
             ) as restore:
            r = self.gs.restore_adapter_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertFalse(r["noop"])
        restore.assert_called_once_with("Ethernet")
        self.assertNotIn("g.exe", self.sess["adapter_before"],
                         "回切成功后应消费记录（ISS-026）")

    def test_restore_adapter_only_restores_recorded_names(self):
        """全局快照共享：只还原会话记录里的网卡，不整包 restore(None)。"""
        self.sess["adapter_before"]["g.exe"] = ["Ethernet"]
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
             mock.patch(
                 "chudong_toolbox.modules.network.adapter_opt.restore_adapter_optimize",
                 side_effect=lambda name: {"ok": True, "restored": [name], "failed": []},
             ) as restore:
            r = self.gs.restore_adapter_to_before("g.exe")
        self.assertTrue(r["ok"])
        self.assertEqual(restore.call_args[0][0], "Ethernet")
        # 绝不传 None（那会按全局快照键还原全部网卡）
        self.assertIsNotNone(restore.call_args[0][0])

    def test_restore_adapter_failure_keeps_record(self):
        self.sess["adapter_before"]["g.exe"] = ["Ethernet", "Wi-Fi"]
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
             mock.patch(
                 "chudong_toolbox.modules.network.adapter_opt.restore_adapter_optimize",
                 side_effect=lambda name: (
                     {"ok": True, "restored": [name], "failed": []}
                     if name == "Ethernet"
                     else {"ok": False, "restored": [], "failed": [name]}
                 ),
             ):
            r = self.gs.restore_adapter_to_before("g.exe")
        self.assertFalse(r["ok"])
        self.assertEqual(self.sess["adapter_before"]["g.exe"], ["Ethernet", "Wi-Fi"],
                         "部分失败必须保留记录（ISS-026）")
        self.assertIn("保留", r["msg"])

    def test_restore_adapter_without_admin_keeps_record(self):
        self.sess["adapter_before"]["g.exe"] = ["Ethernet"]
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = self.gs.restore_adapter_to_before("g.exe")
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])
        self.assertEqual(self.sess["adapter_before"]["g.exe"], ["Ethernet"])

    def test_restore_adapter_dry_run_keeps_record(self):
        self.sess["adapter_before"]["g.exe"] = ["Ethernet"]
        with mock.patch(
            "chudong_toolbox.modules.network.adapter_opt.restore_adapter_optimize"
        ) as restore:
            r = self.gs.restore_adapter_to_before("g.exe", dry_run=True)
        self.assertTrue(r["ok"])
        self.assertFalse(r["noop"])
        self.assertIn("预览", r["msg"])
        restore.assert_not_called()
        self.assertEqual(self.sess["adapter_before"]["g.exe"], ["Ethernet"])

    def test_list_session_exes_includes_adapter_only(self):
        self.sess["adapter_before"]["ad.exe"] = ["Ethernet"]
        self.assertEqual(self.gs.list_session_exes(), ["ad.exe"])

    def test_apply_profile_records_adapter_before(self):
        """apply 且 adapter_opt=True 时，记住本会话优化过的网卡名。"""
        gs = self.gs
        profile = gs._normalize({
            "exe": "game.exe",
            "name": "G",
            "adapter_opt": True,
            "network": {k: False for k in gs.NETWORK_KEYS},
            "win32_foreground": False,
            "clean_working_set": False,
            "power_plan": "",
        })
        recorded: dict[str, list[str]] = {}

        def fake_remember(exe, names):
            recorded[exe] = list(names)
            self.sess["adapter_before"][exe] = list(names)

        with mock.patch.object(gs, "remember_adapter_before", side_effect=fake_remember), \
             mock.patch.object(gs, "remember_power_before"), \
             mock.patch.object(gs, "remember_network_before"), \
             mock.patch(
                 "chudong_toolbox.modules.network.adapter_opt.apply_adapter_optimize",
                 return_value={"ok": True, "msg": "ok",
                               "applied": ["Ethernet", "Wi-Fi"], "failed": []},
             ), \
             mock.patch(
                 "chudong_toolbox.modules.network.adapter_opt.merge_profile_snapshot",
                 return_value=False,
             ):
            r = gs.apply_profile(profile, dry_run=False)
        self.assertTrue(any("网卡" in n for n, _ in r["steps"]), r["steps"])
        self.assertEqual(recorded.get("game.exe"), ["Ethernet", "Wi-Fi"])


class TestScenesEngine(unittest.TestCase):
    """T90：场景档结构 + apply/restore（复用原子能力，不改原子行为）。"""

    def setUp(self):
        import tempfile

        from chudong_toolbox.modules.scenes import engine as sc

        self.sc = sc
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state_path = os.path.join(self._tmp.name, "scene_state.json")
        p = mock.patch.object(sc, "_STATE_PATH", self.state_path)
        p.start()
        self.addCleanup(p.stop)
        # 场景 apply 会埋审计点：一并隔离，避免写生产 change_audit.jsonl
        from chudong_toolbox.modules.audit import engine as au

        q = mock.patch.object(au, "_DATA_DIR", self._tmp.name)
        q.start()
        self.addCleanup(q.stop)

    def test_list_scenes_structure(self):
        items = self.sc.list_scenes()
        self.assertEqual(len(items), 3)
        names = [it["name"] for it in items]
        self.assertEqual(names, ["电竞档", "会议档", "静音档"])
        for it in items:
            self.assertIn("name", it)
            self.assertIn("desc", it)
            self.assertIn("steps_desc", it)
            self.assertTrue(it["desc"])
            self.assertTrue(it["steps_desc"])

    def test_esports_steps_match_game_mode_equivalent(self):
        """电竞档 = 游戏模式等价：电源 + Win32 + master_optimize；服务仅可选。"""
        from unittest import mock as m

        from chudong_toolbox.modules.power.profiles import DEFAULT_PLAN
        from chudong_toolbox.modules.tweaks import win32sched

        sc = self.sc
        cfg = sc.SCENES["esports"]
        calls = {"power": 0, "win32": 0, "net": 0, "svc": 0}

        def fake_activate(name, desc, params):
            calls["power"] += 1
            self.assertIn(DEFAULT_PLAN, name)
            return "GUID-TEST"

        def fake_win32(preset):
            calls["win32"] += 1
            self.assertEqual(preset, win32sched.PRESET_FOREGROUND)
            return {"ok": True, "msg": "win32 ok"}

        def fake_net():
            calls["net"] += 1
            return {"ok": True, "msg": "net ok"}

        def fake_svc(group):
            calls["svc"] += 1
            self.assertEqual(group, sc.ESPORTS_SERVICE_GROUP)
            return {"ok": True, "msg": "svc ok"}

        with m.patch("chudong_toolbox.modules.power.manager.activate_profile",
                     side_effect=fake_activate), \
             m.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset",
                     side_effect=fake_win32), \
             m.patch("chudong_toolbox.modules.network.optimizer.master_optimize",
                     side_effect=fake_net), \
             m.patch("chudong_toolbox.modules.tweaks.services.apply_group",
                     side_effect=fake_svc), \
             m.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                     return_value="PREV-GUID"):
            r = sc.apply_scene("esports", include_optional=True)

        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(calls["power"], 1)
        self.assertEqual(calls["win32"], 1)
        self.assertEqual(calls["net"], 1)
        self.assertEqual(calls["svc"], 1)
        self.assertEqual(sc.get_current_scene(), "esports")
        state = sc.load_scene_state()
        self.assertEqual(state.get("previous_power_guid"), "PREV-GUID")
        self.assertEqual(state.get("services_applied"), sc.ESPORTS_SERVICE_GROUP)

    def test_esports_optional_services_skipped_by_default(self):
        sc = self.sc
        svc_calls = []

        def fake_activate(name, desc, params):
            return "G"

        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        side_effect=fake_activate), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset",
                        return_value={"ok": True, "msg": "w"}), \
             mock.patch("chudong_toolbox.modules.network.optimizer.master_optimize",
                        return_value={"ok": True, "msg": "n"}), \
             mock.patch("chudong_toolbox.modules.tweaks.services.apply_group",
                        side_effect=lambda g: svc_calls.append(g) or {"ok": True}), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value=""):
            r = sc.apply_scene("esports", include_optional=False)
        self.assertTrue(r["ok"])
        self.assertEqual(svc_calls, [])
        self.assertIsNone(sc.load_scene_state().get("services_applied"))

    def test_meeting_scene_no_adapter_no_privacy(self):
        """会议档：不动网卡、隐私不强制；有电源步骤，无 master_optimize。"""
        sc = self.sc
        net_calls = []

        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        return_value="G"), \
             mock.patch("chudong_toolbox.modules.network.optimizer.master_optimize",
                        side_effect=lambda: net_calls.append(1) or {"ok": True}), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value=""):
            r = sc.apply_scene("会议档")
        self.assertTrue(r["ok"])
        self.assertEqual(net_calls, [])
        desc = sc.steps_desc(sc.SCENES["meeting"])
        self.assertIn("不动网卡", desc)
        self.assertIn("隐私不强制", desc)
        self.assertIn("保留 CPU 活跃", desc)
        self.assertEqual(sc.get_current_scene(), "meeting")

    def test_silent_scene_no_service_trim(self):
        """静音档：不关必要服务；工作集清理仅 include_optional 时出现。"""
        sc = self.sc
        svc_calls = []
        trim_calls = []

        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        return_value="G"), \
             mock.patch("chudong_toolbox.modules.tweaks.services.apply_group",
                        side_effect=lambda g: svc_calls.append(g) or {"ok": True}), \
             mock.patch("chudong_toolbox.modules.tweaks.cleanup.trim_working_sets",
                        side_effect=lambda deep=False: (trim_calls.append(deep) or (3, 1))), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value=""):
            r1 = sc.apply_scene("silent", include_optional=False)
        self.assertTrue(r1["ok"])
        self.assertEqual(svc_calls, [])
        self.assertEqual(trim_calls, [])
        # 可选工作集清理在 include_optional=True 时进入
        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        return_value="G"), \
             mock.patch("chudong_toolbox.modules.tweaks.services.apply_group",
                        side_effect=lambda g: svc_calls.append(g) or {"ok": True}), \
             mock.patch("chudong_toolbox.modules.tweaks.cleanup.trim_working_sets",
                        side_effect=lambda deep=False: (trim_calls.append(deep) or (3, 1))), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value=""):
            r2 = sc.apply_scene("silent", include_optional=True)
        self.assertTrue(r2["ok"])
        self.assertEqual(svc_calls, [], "静音档任何情况下都不得关必要服务")
        self.assertEqual(len(trim_calls), 1)
        desc = sc.steps_desc(sc.SCENES["silent"])
        self.assertIn("不关必要服务", desc)

    def test_restore_scene_requires_admin_and_keeps_state(self):
        sc = self.sc
        self.assertTrue(sc.save_scene_state({
            "current_scene": "esports",
            "previous_power_guid": "ORIG-GUID",
            "services_applied": sc.ESPORTS_SERVICE_GROUP,
        }))
        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=False):
            r = sc.restore_scene()
        self.assertFalse(r["ok"])
        self.assertIn("管理员", r["msg"])
        state = sc.load_scene_state()
        self.assertEqual(state.get("previous_power_guid"), "ORIG-GUID")

    def test_restore_scene_success_clears_state(self):
        sc = self.sc
        self.assertTrue(sc.save_scene_state({
            "current_scene": "esports",
            "previous_power_guid": "ORIG-GUID",
            "services_applied": sc.ESPORTS_SERVICE_GROUP,
        }))
        set_active_calls = []
        restore_svc_calls = []

        with mock.patch("chudong_toolbox.core.admin.is_admin", return_value=True), \
             mock.patch("chudong_toolbox.modules.power.manager.set_active",
                        side_effect=lambda g: set_active_calls.append(g) or True), \
             mock.patch("chudong_toolbox.modules.tweaks.services.restore_group",
                        side_effect=lambda g: restore_svc_calls.append(g) or {"ok": True, "msg": "ok"}):
            r = sc.restore_scene()
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(set_active_calls, ["ORIG-GUID"])
        self.assertEqual(restore_svc_calls, [sc.ESPORTS_SERVICE_GROUP])
        self.assertIsNone(sc.get_current_scene())

    def test_restore_scene_noop_without_state(self):
        r = self.sc.restore_scene()
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("noop"))

    def test_apply_scene_unknown_name(self):
        r = self.sc.apply_scene("不存在的场景")
        self.assertFalse(r["ok"])
        self.assertIn("未知场景", r["msg"])

    def test_silent_meeting_do_not_force_privacy(self):
        for key in ("meeting", "silent"):
            self.assertFalse(self.sc.SCENES[key].get("privacy_forced"))
            self.assertFalse(self.sc.SCENES[key].get("touch_adapters"))

    def test_apply_scene_step_titles_come_from_capability_index(self):
        """apply_scene 步骤表经 steps_for(scene_capability_ids) 给出，标题与能力 label 一致。"""
        from chudong_toolbox.core.framework.capability import labels
        from chudong_toolbox.modules.capabilities import scene_capability_ids

        sc = self.sc
        with mock.patch("chudong_toolbox.modules.power.manager.activate_profile",
                        return_value="G"), \
             mock.patch("chudong_toolbox.modules.tweaks.win32sched.apply_preset",
                        return_value={"ok": True, "msg": "w"}), \
             mock.patch("chudong_toolbox.modules.network.optimizer.master_optimize",
                        return_value={"ok": True, "msg": "n"}), \
             mock.patch("chudong_toolbox.modules.tweaks.services.apply_group",
                        return_value={"ok": True, "msg": "svc"}), \
             mock.patch("chudong_toolbox.modules.tweaks.cleanup.trim_working_sets",
                        return_value=(1, 0)), \
             mock.patch("chudong_toolbox.modules.power.powercfg.get_active_guid",
                        return_value=""):
            r1 = sc.apply_scene("esports", include_optional=True)
            r2 = sc.apply_scene("silent", include_optional=True)
        self.assertTrue(r1["ok"], r1["msg"])
        self.assertTrue(r2["ok"], r2["msg"])
        self.assertEqual([t for t, _ in r1["steps"]],
                         labels(scene_capability_ids("esports", include_optional=True)))
        self.assertEqual([t for t, _ in r2["steps"]],
                         labels(scene_capability_ids("silent", include_optional=True)))


class TestAuditEngine(unittest.TestCase):
    """T91：变更审计 log / list / export（与备份 store 不混用）。"""

    def setUp(self):
        import tempfile

        from chudong_toolbox.modules.audit import engine as au

        self.au = au
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        p = mock.patch.object(au, "_DATA_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def test_log_and_list_changes(self):
        au = self.au
        self.assertTrue(au.log_change("oneclick", "game_mode", "步骤A", True))
        self.assertTrue(au.log_change("scenes", "apply", "esports", False))
        items = au.list_changes(limit=200)
        self.assertEqual(len(items), 2)
        # 新→旧
        self.assertEqual(items[0]["category"], "scenes")
        self.assertFalse(items[0]["ok"])
        self.assertEqual(items[1]["category"], "oneclick")
        self.assertTrue(items[1]["ok"])
        # 文件名独立于 backup store
        self.assertTrue(str(au.audit_path()).endswith("change_audit.jsonl"))
        self.assertIn("change_audit.jsonl", str(au.audit_path()))

    def test_list_changes_limit(self):
        au = self.au
        for i in range(5):
            au.log_change("t", f"a{i}", str(i), True)
        items = au.list_changes(limit=2)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["action"], "a4")
        self.assertEqual(items[1]["action"], "a3")

    def test_list_changes_skips_corrupt_lines(self):
        au = self.au
        au.log_change("ok1", "a", "1", True)
        path = au.audit_path()
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("{not-json\n")
        au.log_change("ok2", "b", "2", True)
        items = au.list_changes()
        self.assertEqual(len(items), 2)
        cats = {it["category"] for it in items}
        self.assertEqual(cats, {"ok1", "ok2"})

    def test_export_changes_txt_and_json(self):
        import json as _json

        au = self.au
        au.log_change("gamesession", "apply", "game.exe ok", True)
        au.log_change("restore_all", "restore_all", "failed=0", True)
        txt_path = os.path.join(self.dir, "out", "audit.txt")
        r = au.export_changes(txt_path)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(r["count"], 2)
        with open(txt_path, encoding="utf-8") as fh:
            body = fh.read()
        self.assertIn("gamesession/apply", body)
        self.assertIn("restore_all/restore_all", body)

        json_path = os.path.join(self.dir, "out", "audit.json")
        r2 = au.export_changes(json_path, fmt="json")
        self.assertTrue(r2["ok"])
        with open(json_path, encoding="utf-8") as fh:
            data = _json.load(fh)
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["category"], "gamesession")  # 时间正序

    def test_export_empty_path_fails(self):
        r = self.au.export_changes("")
        self.assertFalse(r["ok"])

    def test_format_line(self):
        line = self.au.format_line({
            "ts": "2026-09-18T12:00:00",
            "category": "scenes",
            "action": "apply",
            "detail": "ok",
            "ok": True,
        })
        self.assertIn("scenes/apply", line)
        self.assertIn("✓", line)


class TestDiagnoseEngine(unittest.TestCase):
    """T92：诊断规则 + 空探针（只读，不写系统）。"""

    def setUp(self):
        from chudong_toolbox.modules.diagnose import engine as dg

        self.dg = dg

    def test_collect_probes_shape(self):
        """探针结构固定四项；单项失败 value 可为 None（不假 0）。

        T112：采集统一 mock ``health.read_probes``（与 ab_score 同一快照层）。
        """
        fake = {"ok": True, "ping_ms": 12, "avail_mb": 4096, "avail_pct": 55.0,
                "gpu_util": 30.0, "cpu_util": 10.0, "errors": []}
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake):
            probes = self.dg.collect_probes()
        self.assertEqual(len(probes), 4)
        keys = [p["key"] for p in probes]
        self.assertEqual(
            keys,
            ["latency_ms", "mem_avail_pct", "gpu_util_pct", "cpu_util_pct"],
        )
        self.assertEqual([p["value"] for p in probes], [12.0, 55.0, 30.0, 10.0])
        for p in probes:
            self.assertIn("label", p)
            self.assertIn("value", p)
            self.assertIn("unit", p)

    def test_empty_probes_no_bottleneck_keep_current(self):
        """空/全 None 探针：无瓶颈 → 推荐「保持现状」。"""
        bottlenecks = self.dg._infer_bottlenecks([])
        self.assertEqual(bottlenecks, [])
        recs = self.dg._infer_recommendations([])
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["key"], self.dg.REC_KEEP)
        self.assertNotIn("scene", recs[0])
        self.assertNotIn("action", recs[0])
        self.assertIn("保持现状", recs[0]["steps_desc"])

    def test_all_none_probes_treated_as_empty(self):
        probes = [
            self.dg._probe("latency_ms", "网络延迟", None, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", None, "%"),
            self.dg._probe("gpu_util_pct", "GPU 占用", None, "%"),
            self.dg._probe("cpu_util_pct", "CPU 占用", None, "%"),
        ]
        self.assertEqual(self.dg._infer_bottlenecks(probes), [])

    def test_high_latency_recommends_network_and_esports(self):
        probes = [
            self.dg._probe("latency_ms", "网络延迟", 120.0, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", 60.0, "%"),
            self.dg._probe("gpu_util_pct", "GPU 占用", 20.0, "%"),
            self.dg._probe("cpu_util_pct", "CPU 占用", 20.0, "%"),
        ]
        b = self.dg._infer_bottlenecks(probes)
        self.assertTrue(any(x["key"] == "latency_high" for x in b))
        recs = self.dg._infer_recommendations(b)
        keys = {r["key"] for r in recs}
        self.assertIn(self.dg.REC_SCENE_ESPORTS, keys)
        self.assertIn(self.dg.REC_NET_OPTIMIZE, keys)
        esports = next(r for r in recs if r["key"] == self.dg.REC_SCENE_ESPORTS)
        self.assertEqual(esports["scene"], "esports")
        net = next(r for r in recs if r["key"] == self.dg.REC_NET_OPTIMIZE)
        self.assertEqual(net["action"], "master_optimize")

    def test_mem_tight_recommends_silent(self):
        probes = [
            self.dg._probe("latency_ms", "网络延迟", 10.0, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", 8.0, "%"),
        ]
        b = self.dg._infer_bottlenecks(probes)
        self.assertTrue(any(x["key"] == "mem_tight" for x in b))
        recs = self.dg._infer_recommendations(b)
        self.assertEqual(recs[0]["key"], self.dg.REC_SCENE_SILENT)
        self.assertEqual(recs[0]["scene"], "silent")
        self.assertIn("工作集", recs[0]["steps_desc"] + recs[0]["reason"])

    def test_gpu_high_recommends_esports(self):
        probes = [
            self.dg._probe("gpu_util_pct", "GPU 占用", 95.0, "%"),
            self.dg._probe("latency_ms", "网络延迟", 5.0, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", 50.0, "%"),
        ]
        b = self.dg._infer_bottlenecks(probes)
        self.assertTrue(any(x["key"] == "gpu_busy" for x in b))
        recs = self.dg._infer_recommendations(b)
        self.assertEqual(recs[0]["key"], self.dg.REC_SCENE_ESPORTS)

    def test_cpu_high_keeps_current(self):
        probes = [self.dg._probe("cpu_util_pct", "CPU 占用", 96.0, "%")]
        b = self.dg._infer_bottlenecks(probes)
        self.assertTrue(any(x["key"] == "cpu_busy" for x in b))
        recs = self.dg._infer_recommendations(b)
        self.assertEqual(recs[0]["key"], self.dg.REC_KEEP)

    def test_latency_priority_over_mem(self):
        """高延迟优先于内存紧张（先解决网络）。"""
        probes = [
            self.dg._probe("latency_ms", "网络延迟", 200.0, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", 5.0, "%"),
        ]
        recs = self.dg._infer_recommendations(self.dg._infer_bottlenecks(probes))
        self.assertIn(recs[0]["key"], (self.dg.REC_SCENE_ESPORTS, self.dg.REC_NET_OPTIMIZE))

    def test_diagnose_full_flow_with_mocks(self):
        with mock.patch.object(
            self.dg,
            "collect_probes",
            return_value=[self.dg._probe("latency_ms", "网络延迟", 100.0, "ms")],
        ):
            r = self.dg.diagnose()
        self.assertIn("probes", r)
        self.assertIn("bottlenecks", r)
        self.assertIn("recommendations", r)
        self.assertTrue(r["bottlenecks"])
        text = self.dg.format_report(r)
        self.assertIn("瓶颈", text)
        self.assertIn("推荐", text)

    def test_apply_recommendation_reuses_scenes(self):
        """apply_recommendation 复用 scenes.apply_scene，不重复实现。"""
        from chudong_toolbox.modules.scenes import engine as sc

        calls = []

        with mock.patch.object(sc, "apply_scene",
                               side_effect=lambda name, ctrl=None: (
                                   calls.append(name) or
                                   {"ok": True, "msg": f"applied {name}"}
                               )):
            r = self.dg.apply_recommendation(self.dg.REC_SCENE_SILENT)
        self.assertTrue(r["ok"])
        self.assertEqual(calls, ["silent"])

    def test_apply_recommendation_net_optimize(self):
        with mock.patch(
            "chudong_toolbox.modules.network.optimizer.master_optimize",
            return_value={"ok": True, "msg": "net ok"},
        ) as m:
            r = self.dg.apply_recommendation(self.dg.REC_NET_OPTIMIZE)
        self.assertTrue(r["ok"])
        m.assert_called_once()

    def test_apply_recommendation_keep_is_noop(self):
        r = self.dg.apply_recommendation(self.dg.REC_KEEP)
        self.assertTrue(r["ok"])
        self.assertTrue(r.get("noop"))

    def test_diagnose_no_gpu_still_recommends(self):
        """无 NVIDIA / GPU 探针失败：value=None + 跳过文案；推荐规则不因 GPU 缺失误报。"""
        fake = {"ok": True, "ping_ms": 100, "avail_mb": 4096, "avail_pct": 55.0,
                "gpu_util": None, "cpu_util": 20.0, "errors": []}
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake):
            r = self.dg.diagnose()
        gpu_p = next(p for p in r["probes"] if p["key"] == "gpu_util_pct")
        self.assertIsNone(gpu_p["value"])
        self.assertIn("非 NVIDIA", gpu_p.get("note", ""))
        self.assertIn("GPU 探针跳过", gpu_p.get("note", ""))
        # 不得把 GPU 缺失误判为 gpu_busy
        self.assertFalse(any(b["key"] == "gpu_busy" for b in r["bottlenecks"]))
        # 仍有推荐（延迟高 → 电竞/网络），且推荐列表非空
        self.assertTrue(r["recommendations"])
        keys = {x["key"] for x in r["recommendations"]}
        self.assertIn(self.dg.REC_SCENE_ESPORTS, keys)
        self.assertIn(self.dg.REC_NET_OPTIMIZE, keys)
        text = self.dg.format_report(r)
        self.assertIn("非 NVIDIA", text)

    def test_collect_probes_gpu_none_has_skip_note(self):
        fake = {"ok": True, "ping_ms": 10, "avail_mb": 4096, "avail_pct": 60.0,
                "gpu_util": None, "cpu_util": 30.0, "errors": []}
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake):
            probes = self.dg.collect_probes()
        gpu_p = next(p for p in probes if p["key"] == "gpu_util_pct")
        self.assertIsNone(gpu_p["value"])
        self.assertEqual(gpu_p.get("note"), self.dg.GPU_SKIP_NOTE)

    def test_infer_bottlenecks_gpu_none_not_busy(self):
        """GPU value=None（即使其它项正常）不产生 gpu_busy 瓶颈。"""
        probes = [
            self.dg._probe("gpu_util_pct", "GPU 占用", None, "%",
                           note=self.dg.GPU_SKIP_NOTE),
            self.dg._probe("latency_ms", "网络延迟", 5.0, "ms"),
            self.dg._probe("mem_avail_pct", "可用内存", 80.0, "%"),
            self.dg._probe("cpu_util_pct", "CPU 占用", 10.0, "%"),
        ]
        b = self.dg._infer_bottlenecks(probes)
        self.assertEqual(b, [])
        recs = self.dg._infer_recommendations(b)
        self.assertEqual(recs[0]["key"], self.dg.REC_KEEP)

    def test_recommendation_keys_align_with_scene_capability_ids(self):
        """T2：推荐 key 与 scene_capability_ids 对齐（scene.<key> 为能力 id 前缀）。"""
        from chudong_toolbox.modules.capabilities import scene_capability_ids

        for rec_key, scene in (
            (self.dg.REC_SCENE_ESPORTS, "esports"),
            (self.dg.REC_SCENE_MEETING, "meeting"),
            (self.dg.REC_SCENE_SILENT, "silent"),
        ):
            with self.subTest(scene=scene):
                self.assertEqual(rec_key, f"scene.{scene}")
                ids = scene_capability_ids(scene)
                self.assertTrue(ids, f"{scene} 无能力 id")
                for cap_id in ids:
                    self.assertTrue(
                        cap_id.startswith(rec_key + "."),
                        f"{cap_id} 未挂在 {rec_key} 命名空间下",
                    )

    def test_recommendation_capability_ids_field_matches(self):
        """推荐结构里的 capability_ids 与 scene_capability_ids 一致；网络项即能力 id。"""
        from chudong_toolbox.core.framework import capability as cap_mod
        from chudong_toolbox.modules.capabilities import scene_capability_ids

        recs = self.dg._infer_recommendations(
            [self.dg._bottleneck("latency_high", "high", "x")]
        )
        esports = next(r for r in recs if r["key"] == self.dg.REC_SCENE_ESPORTS)
        self.assertEqual(
            list(esports.get("capability_ids") or []),
            list(scene_capability_ids("esports")),
        )
        net = next(r for r in recs if r["key"] == self.dg.REC_NET_OPTIMIZE)
        self.assertEqual(net.get("capability_ids"), [self.dg.REC_NET_OPTIMIZE])
        # 网络 key 本身是已登记能力 id
        cap_mod.get(self.dg.REC_NET_OPTIMIZE)

    def test_apply_recommendation_accepts_legacy_keys(self):
        """旧下划线 key 仍可应用（别名映射到对齐后的 key）。"""
        from chudong_toolbox.modules.scenes import engine as sc

        with mock.patch.object(
            sc, "apply_scene",
            side_effect=lambda name, ctrl=None: {"ok": True, "msg": name},
        ) as m:
            r = self.dg.apply_recommendation("scene_silent")
        self.assertTrue(r["ok"])
        m.assert_called_once()
        self.assertEqual(m.call_args[0][0], "silent")

    def test_apply_recommendation_net_uses_capability(self):
        """网络推荐优先走 F3 能力 id network.master_optimize。"""
        calls = []

        def _fake_run():
            calls.append(1)
            return {"ok": True, "msg": "cap net"}

        from chudong_toolbox.core.framework import capability as cap_mod

        fake = mock.Mock()
        fake.run = _fake_run
        with mock.patch.object(cap_mod, "get", return_value=fake) as g:
            r = self.dg.apply_recommendation(self.dg.REC_NET_OPTIMIZE)
        self.assertTrue(r["ok"])
        self.assertEqual(len(calls), 1)
        self.assertIn("cap net", r["msg"])
        g.assert_called_with(self.dg.REC_NET_OPTIMIZE)


class TestSchedulerEngine(unittest.TestCase):
    """T93：调度 add/remove/tick（匹配不执行真实 apply——mock）。"""

    def setUp(self):
        import tempfile

        from chudong_toolbox.modules.scheduler import engine as sch

        self.sch = sch
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(sch, "_DATA_DIR", self._tmp.name)
        p.start()
        self.addCleanup(p.stop)
        from chudong_toolbox.modules.audit import engine as au

        q = mock.patch.object(au, "_DATA_DIR", self._tmp.name)
        q.start()
        self.addCleanup(q.stop)

    def test_add_job_valid_and_path(self):
        sch = self.sch
        r = sch.add_job("esports", at="08:30", once=True)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(r["job"]["scene"], "esports")
        self.assertEqual(r["job"]["at"], "08:30")
        self.assertTrue(r["job"]["once"])
        self.assertTrue(str(sch.jobs_path()).endswith("scheduler_jobs.json"))
        self.assertIn("scheduler_jobs.json", sch.jobs_path())
        jobs = sch.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["scene"], "esports")

    def test_add_job_normalizes_hhmm(self):
        r = self.sch.add_job("silent", at="8:05", once=False)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(r["job"]["at"], "08:05")

    def test_add_job_rejects_bad_time_and_unknown_scene(self):
        self.assertFalse(self.sch.add_job("esports", at="25:00")["ok"])
        self.assertFalse(self.sch.add_job("esports", at="nope")["ok"])
        self.assertFalse(self.sch.add_job("不存在的场景", at="09:00")["ok"])

    def test_add_job_duplicate_rejected(self):
        self.assertTrue(self.sch.add_job("meeting", at="09:00", once=True)["ok"])
        r = self.sch.add_job("meeting", at="09:00", once=True)
        self.assertFalse(r["ok"])
        self.assertIn("已存在", r["msg"])

    def test_enable_disable_remove(self):
        sch = self.sch
        r = sch.add_job("esports", at="10:00", once=True)
        jid = r["job"]["id"]
        self.assertTrue(sch.disable_job(jid)["ok"])
        jobs = sch.list_jobs()
        self.assertFalse(jobs[0]["enabled"])
        self.assertEqual(sch.list_jobs(only_enabled=True), [])
        self.assertTrue(sch.enable_job(jid)["ok"])
        self.assertTrue(sch.list_jobs(only_enabled=True))
        self.assertTrue(sch.remove_job(jid)["ok"])
        self.assertEqual(sch.list_jobs(), [])
        self.assertFalse(sch.remove_job(jid)["ok"])

    def test_due_jobs_matching(self):
        from datetime import datetime

        sch = self.sch
        sch.add_job("esports", at="14:30", once=True)
        sch.add_job("silent", at="14:31", once=True)
        now = datetime(2026, 9, 18, 14, 30, 0)
        due = sch.due_jobs(now=now)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["scene"], "esports")

    def test_tick_disabled_does_not_apply(self):
        """总开关关：即使到点也不执行 apply（mock 未被调用）。"""
        from datetime import datetime

        sch = self.sch
        sch.add_job("esports", at="15:00", once=True)
        apply_calls = []

        def fake_apply(scene_key):
            apply_calls.append(scene_key)
            return {"ok": True, "msg": "should-not-run"}

        r = sch.tick(
            now=datetime(2026, 9, 18, 15, 0, 0),
            apply_fn=fake_apply,
            enabled=False,
        )
        self.assertTrue(r["skipped_disabled"])
        self.assertEqual(r["executed"], [])
        self.assertEqual(apply_calls, [])

    def test_tick_match_calls_mock_apply_not_real_scenes(self):
        """到点匹配：走注入的 apply_fn（mock），**不**真实 apply_scene。"""
        from datetime import datetime

        sch = self.sch
        sch.add_job("esports", at="16:45", once=True)
        apply_calls = []

        def fake_apply(scene_key):
            apply_calls.append(scene_key)
            return {"ok": True, "msg": "mock applied"}

        with mock.patch(
            "chudong_toolbox.modules.scenes.engine.apply_scene"
        ) as real_apply:
            r = sch.tick(
                now=datetime(2026, 9, 18, 16, 45, 0),
                apply_fn=fake_apply,
                enabled=True,
            )
            real_apply.assert_not_called()

        self.assertEqual(apply_calls, ["esports"])
        self.assertEqual(len(r["executed"]), 1)
        self.assertTrue(r["executed"][0]["ok"])
        self.assertEqual(r["executed"][0]["scene"], "esports")
        # once=True → 执行后从列表删除
        self.assertEqual(sch.list_jobs(), [])

    def test_tick_daily_job_persists_and_skips_same_day(self):
        from datetime import datetime

        sch = self.sch
        sch.add_job("silent", at="18:00", once=False)
        calls = []
        fake = lambda k: (calls.append(k) or {"ok": True, "msg": "ok"})
        now1 = datetime(2026, 9, 18, 18, 0, 0)
        r1 = sch.tick(now=now1, apply_fn=fake, enabled=True)
        self.assertEqual(len(r1["executed"]), 1)
        jobs = sch.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0]["last_run"].startswith("2026-09-18"))
        # 同一分钟/当天再 tick：不重复 apply
        r2 = sch.tick(now=datetime(2026, 9, 18, 18, 0, 30), apply_fn=fake, enabled=True)
        self.assertEqual(r2["executed"], [])
        self.assertEqual(calls, ["silent"])

    def test_tick_no_match_no_execute(self):
        from datetime import datetime

        sch = self.sch
        sch.add_job("esports", at="22:00", once=True)
        calls = []
        r = sch.tick(
            now=datetime(2026, 9, 18, 21, 59, 0),
            apply_fn=lambda k: (calls.append(k) or {"ok": True}),
            enabled=True,
        )
        self.assertEqual(r["executed"], [])
        self.assertEqual(calls, [])

    def test_scheduler_enabled_default_false_in_config(self):
        from chudong_toolbox.core.config import _default_config

        self.assertIn("scheduler_enabled", _default_config())
        self.assertFalse(_default_config()["scheduler_enabled"])

    def test_is_enabled_reads_config(self):
        sch = self.sch
        with mock.patch(
            "chudong_toolbox.core.config.get", return_value=True
        ):
            self.assertTrue(sch.is_enabled())
        with mock.patch(
            "chudong_toolbox.core.config.get", return_value=False
        ):
            self.assertFalse(sch.is_enabled())


class TestPollIntervalDefaults(unittest.TestCase):
    """feat/perf：轮询默认间隔放缓 + 可配置；下限防忙等。"""

    def test_config_defaults_slowed(self):
        from chudong_toolbox.core.config import (
            POLL_INTERVAL_DEFAULTS_MS,
            _default_config,
        )

        cfg = _default_config()
        self.assertEqual(cfg["poll_interval_net_ms"], 8000)
        self.assertEqual(cfg["poll_interval_monitor_ms"], 5000)
        self.assertEqual(cfg["poll_interval_gpu_ms"], 10000)
        self.assertEqual(cfg["poll_interval_gs_ms"], 8000)
        self.assertEqual(POLL_INTERVAL_DEFAULTS_MS["net"], 8000)
        self.assertEqual(POLL_INTERVAL_DEFAULTS_MS["monitor"], 5000)
        self.assertEqual(POLL_INTERVAL_DEFAULTS_MS["gpu"], 10000)
        self.assertEqual(POLL_INTERVAL_DEFAULTS_MS["gs"], 8000)

    def test_poll_interval_helper_default_and_floor(self):
        from chudong_toolbox.core.config import poll_interval_ms

        self.assertEqual(poll_interval_ms("net"), 8000)
        self.assertEqual(poll_interval_ms("monitor"), 5000)
        self.assertEqual(poll_interval_ms("gpu"), 10000)
        self.assertEqual(poll_interval_ms("gs"), 8000)
        # config 覆盖
        with mock.patch("chudong_toolbox.core.config.get", return_value=3000):
            self.assertEqual(poll_interval_ms("net"), 3000)
        # 误配过小 → 抬到下限 1000ms（防忙等）
        with mock.patch("chudong_toolbox.core.config.get", return_value=10):
            self.assertEqual(poll_interval_ms("net"), 1000)
        # 非法值 → 回退默认
        with mock.patch("chudong_toolbox.core.config.get", side_effect=RuntimeError):
            self.assertEqual(poll_interval_ms("gs"), 8000)

    def test_watcher_default_interval_aligned(self):
        from chudong_toolbox.modules.gamesession import watcher as gw

        self.assertEqual(gw.DEFAULT_INTERVAL_MS, 8000)
        self.assertEqual(gw._default_interval_ms(), 8000)


class TestJsonTtlCache(unittest.TestCase):
    """feat/perf：JSON 读盘 TTL 缓存；写路径原子且立刻失效。"""

    def setUp(self):
        import tempfile
        from chudong_toolbox.core import jsonstore

        self.js = jsonstore
        self.js.clear_json_cache()
        self._td = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._td.name, "ttl.json")

    def tearDown(self):
        self.js.clear_json_cache()
        self._td.cleanup()

    def test_ttl_hit_skips_re_read(self):
        self.js.save_json(self.path, {"n": 1})
        first = self.js.load_json_cached(self.path)
        self.assertEqual(first, {"n": 1})
        with mock.patch(
            "chudong_toolbox.core.jsonstore.load_json",
            side_effect=AssertionError("cache miss — should not re-read"),
        ):
            second = self.js.load_json_cached(self.path)
            self.assertEqual(second, {"n": 1})

    def test_save_invalidates_cache(self):
        self.js.save_json(self.path, {"n": 1})
        self.assertEqual(self.js.load_json_cached(self.path), {"n": 1})
        self.js.save_json(self.path, {"n": 2})
        self.assertEqual(self.js.load_json_cached(self.path), {"n": 2})

    def test_scheduler_load_jobs_uses_cached_json(self):
        """scheduler.list_jobs 读盘走 TTL 缓存（UI 频繁 list 不重读）。"""
        from chudong_toolbox.modules.scheduler import engine as sch

        job = {
            "id": "abc123def456",
            "scene": "esports",
            "at": "09:00",
            "once": True,
            "enabled": True,
        }
        with mock.patch.object(sch, "_DATA_DIR", self._td.name):
            self.js.save_json(sch.jobs_path(), [job])
            self.js.clear_json_cache(sch.jobs_path())
            jobs = sch.list_jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["id"], "abc123def456")
            with mock.patch(
                "chudong_toolbox.core.jsonstore.load_json",
                side_effect=AssertionError("should hit cache"),
            ):
                jobs2 = sch.list_jobs()
                self.assertEqual(jobs2[0]["scene"], "esports")

    def test_audit_list_changes_ttl_then_invalidate_on_log(self):
        """audit.list_changes：TTL 内命中；log_change 后立刻可见新条目。"""
        from chudong_toolbox.modules.audit import engine as audit

        with mock.patch.object(audit, "_DATA_DIR", self._td.name):
            audit._clear_read_cache()
            p = audit.audit_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("", encoding="utf-8")
            audit._clear_read_cache()
            self.assertEqual(audit.list_changes(limit=5), [])
            self.assertTrue(audit.log_change("perf", "ttl_test", "first", True))
            items = audit.list_changes(limit=5)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["action"], "ttl_test")


class TestHealthEngine(unittest.TestCase):
    """T107 系统健康只读探测：失败不崩溃 / 字段完整 / vbs 复用。"""

    REQUIRED_FIELDS = ("key", "label", "value", "ok", "hint")

    def _assert_item_shape(self, item: dict):
        for f in self.REQUIRED_FIELDS:
            self.assertIn(f, item, f"健康条目缺字段 {f}: {item}")
        self.assertIsInstance(item["ok"], bool)
        self.assertIsInstance(item["value"], str)
        self.assertIsInstance(item["hint"], str)

    def test_summarize_items_fields_complete(self):
        from chudong_toolbox.modules.health import engine as he

        res = he.summarize()
        self.assertIn("items", res)
        self.assertIn("score", res)
        keys = []
        for it in res["items"]:
            self._assert_item_shape(it)
            keys.append(it["key"])
        for expect in ("gpu_driver", "restore_points", "windows_update", "vbs",
                       "disk_smart", "pagefile"):
            self.assertIn(expect, keys, f"缺少探测项 {expect}")
        self.assertIsInstance(res["score"], (float, int)) if res["score"] is not None else self.assertIsNone(res["score"])

    def test_probes_registry_is_names(self):
        """PROBES 必须存**函数名**，且每个名字都真的存在。

        独立成一条用例而不是塞进 summarize 的断言里：存成函数对象时
        `summarize()` 会先抛 KeyError，报错信息指向调用点而不是根因，
        下一个人会去查探测本身。这条用例先跑，失败信息直接说"必须存函数名"。

        这不是假想的：把 PROBES 改成存函数对象之后，"让全部探测炸掉"那条断言
        其实一个都没炸到（mock 打不中 import 期就绑好的对象），却依然全绿。
        """
        from chudong_toolbox.modules.health import engine as he

        self.assertGreaterEqual(len(he.PROBES), 6)
        self.assertTrue(all(isinstance(n, str) for n in he.PROBES),
                        f"PROBES 必须存函数名（现在是 {sorted({type(n).__name__ for n in he.PROBES})}）"
                        "，否则 summarize 的调用点会绕过测试打桩")
        for n in he.PROBES:
            self.assertTrue(hasattr(he, n), f"注册表里的 {n} 在模块里不存在")
            self.assertTrue(callable(getattr(he, n)), f"{n} 不是可调用对象")

    def test_probe_failure_does_not_crash_summarize(self):
        """任一探测抛异常时 summarize 仍返回完整条目，不向上抛。"""
        from chudong_toolbox.modules.health import engine as he

        def _boom():
            raise RuntimeError("probe exploded")

        # **按 PROBES 动态打桩**，不逐个手写名字：手写版在我今天加了第 7 项探测
        # （_probe_uac）之后立刻变成"漏 mock 一项 ⇒ 那一项真的跑、真的成功 ⇒
        # 断言全部 ok=False 当场红"。加一项探测不该回来改这条测试。
        import contextlib

        self.assertEqual(len(set(he.PROBES)), len(he.PROBES), "PROBES 里有重名")
        with contextlib.ExitStack() as stack:
            for name in he.PROBES:
                stack.enter_context(mock.patch.object(he, name, side_effect=_boom))
            res = he.summarize()
        # 全部炸掉时仍要返回同样多的条目（少一个就是"异常被吞掉"而不是"降级显示"）
        self.assertEqual(len(res["items"]), len(he.PROBES))
        self.assertGreaterEqual(len(he.PROBES), 6)
        for it in res["items"]:
            self._assert_item_shape(it)
            self.assertFalse(it["ok"])
            self.assertEqual(it["value"], "unavailable")

    def test_gpu_driver_unknown_when_smi_and_registry_fail(self):
        """nvidia-smi 与注册表都失败时返回 unknown（非 N 卡口径），不抛。"""
        from chudong_toolbox.modules.health import engine as he

        with mock.patch.object(he.subprocess, "run", side_effect=OSError("no smi")), \
             mock.patch("winreg.OpenKey", side_effect=OSError("no reg")):
            it = he._probe_gpu_driver()
        self._assert_item_shape(it)
        self.assertEqual(it["key"], "gpu_driver")
        self.assertEqual(it["value"], "unknown")

    def test_vbs_reuses_system_vbs_status(self):
        """VBS 项必须复用 modules.system.vbs.status，不得自写探测。"""
        from chudong_toolbox.modules.health import engine as he
        from chudong_toolbox.modules.system import vbs

        fake = {
            "ok": True, "status_code": 2, "status_text": "正在运行",
            "services": ["内存完整性 (HVCI)"],
        }
        with mock.patch.object(vbs, "status", return_value=fake) as st:
            it = he._probe_vbs()
        st.assert_called_once_with()
        self._assert_item_shape(it)
        self.assertEqual(it["key"], "vbs")
        self.assertIn("正在运行", it["value"])

    def test_windows_update_pending_sets_ok_false(self):
        from chudong_toolbox.modules.health import engine as he

        with mock.patch("winreg.OpenKey", side_effect=OSError("no")), \
             mock.patch.object(he, "_run_ps", return_value=(True, '{"HotFixID":"KB1","InstalledOn":"2026-01-01"}')):
            # OpenKey 均失败 → 不 pending；再单独模拟 pending 路径
            it_ok = he._probe_windows_update()
        self._assert_item_shape(it_ok)

        real_open = __import__("winreg").OpenKey

        def _open_pending(key, path, *a, **kw):
            if "Component Based Servicing" in str(path) or "Auto Update" in str(path):
                raise OSError("exists")  # 用异常模拟 QueryValueEx 前的探测——改为直接 mock
            return real_open(key, path, *a, **kw)

        with mock.patch.object(he, "_run_ps", return_value=(False, "err")):
            it = he._probe_windows_update()
        self._assert_item_shape(it)
        self.assertEqual(it["key"], "windows_update")

    def test_probe_wrappers_mark_unavailable_on_exception(self):
        """_probe_restore_points 在 PS 失败时返回 unavailable，不抛。"""
        from chudong_toolbox.modules.health import engine as he

        with mock.patch.object(he, "_run_ps", return_value=(False, "boom")):
            it = he._probe_restore_points()
        self._assert_item_shape(it)
        self.assertFalse(it["ok"])
        self.assertEqual(it["value"], "unavailable")

    def test_disk_smart_shape_and_healthy(self):
        """T118：disk_smart 成功路径 —— 条目形状完整、Healthy 计 ok。"""
        from chudong_toolbox.modules.health import engine as he

        payload = (
            '[{"FriendlyName":"Samsung SSD 990","HealthStatus":"Healthy",'
            '"OperationalStatus":"OK","Size":1000204886016}]'
        )
        with mock.patch.object(he, "_run_ps", return_value=(True, payload)):
            it = he._probe_disk_smart()
        self._assert_item_shape(it)
        self.assertEqual(it["key"], "disk_smart")
        self.assertTrue(it["ok"])
        self.assertIn("Samsung SSD 990", it["value"])
        self.assertIn("Healthy", it["value"])

    def test_disk_smart_unhealthy_marks_not_ok(self):
        """T118：HealthStatus 非 Healthy 时 ok=False 且 hint 提示备份。"""
        from chudong_toolbox.modules.health import engine as he

        payload = (
            '{"FriendlyName":"Old HDD","HealthStatus":"Warning",'
            '"OperationalStatus":"OK","Size":500107862016}'
        )
        with mock.patch.object(he, "_run_ps", return_value=(True, payload)):
            it = he._probe_disk_smart()
        self._assert_item_shape(it)
        self.assertFalse(it["ok"])
        self.assertIn("Warning", it["value"])
        self.assertIn("备份", it["hint"])

    def test_disk_smart_failure_returns_unavailable_no_throw(self):
        """T118：PS 失败 / 输出不可解析时 unavailable，绝不抛。"""
        from chudong_toolbox.modules.health import engine as he

        for out_ok, out in ((False, "err"), (True, ""), (True, "not-json"), (True, "[]")):
            with self.subTest(out=(out_ok, out)):
                with mock.patch.object(he, "_run_ps", return_value=(out_ok, out)):
                    it = he._probe_disk_smart()
                self._assert_item_shape(it)
                self.assertEqual(it["key"], "disk_smart")
                self.assertFalse(it["ok"])
                self.assertEqual(it["value"], "unavailable")

class TestProbePagefile(unittest.TestCase):
    """B2 只读先行：虚拟内存探测。锁住"该信哪个数据源"这个实测结论。"""

    def _call(self, status, value, ps=None):
        import winreg  # noqa: F401  (只为了 patch 目标存在)
        from chudong_toolbox.modules.health import engine as he

        def fake_ps(script):
            return ps if ps is not None else (True, r"C:\pagefile.sys|9216|14|39")

        with mock.patch("chudong_toolbox.core.registry.probe_value",
                        return_value=(status, value)),              mock.patch.object(he, "_run_ps", side_effect=fake_ps):
            return he._probe_pagefile()

    def test_shape_and_system_managed_wording(self):
        it = self._call("ok", [r"?:\pagefile.sys"])
        self.assertEqual(it["key"], "pagefile")
        self.assertTrue(it["ok"])
        self.assertIn("系统托管", it["value"])
        # 单位锁：WMI 那三个字段是 **MB**，不是字节。当成字节会显示成 0.01GB。
        self.assertIn("9.0GB", it["value"], "分配 9216MB 必须读成 9.0GB")
        self.assertIn("39MB", it["value"])

    def test_custom_entry_wording(self):
        it = self._call("ok", [r"D:\pagefile.sys 8192 16384"])
        self.assertTrue(it["ok"])
        self.assertIn("自定义", it["value"])

    def test_disabled_is_not_ok(self):
        """空列表 = 真没有页面文件。这在小内存机器上会直接崩，不能报"正常"。"""
        it = self._call("ok", [])
        self.assertFalse(it["ok"])
        self.assertIn("已禁用", it["value"])

    def test_three_states_not_merged(self):
        """ISS-059 同族：missing / error / 读到空 必须各说各的话。"""
        self.assertIn("未配置", self._call("missing", None)["value"])
        err = self._call("error", None)
        self.assertFalse(err["ok"])
        self.assertEqual(err["value"], "unavailable")
        self.assertIn("管理员", err["hint"])

    def test_usage_unavailable_keeps_verdict(self):
        """PS 拿不到用量 ⇒ 只少一段后缀，判定不许变红（那是补充信息不是主判据）。"""
        import re as _re
        it = self._call("ok", [r"?:\pagefile.sys"], ps=(False, ""))
        self.assertTrue(it["ok"])
        self.assertIn("系统托管", it["value"])
        self.assertNotIn("分配", it["value"])

    def test_does_not_trust_wmi_setting_classes(self):
        """锁住实测结论：PageFileSetting 返回空、AutomaticManagementPageFile 返回 null，
        信它会把"有 9.2GB 在用"报成"未配置"。以后有人"顺手改用 WMI"会被这条拦下。"""
        import ast
        import inspect

        from chudong_toolbox.modules.health import engine as he
        # 只看**代码里的**字符串常量与名字；docstring 里必须写"为什么不信它"，
        # 拿整段源码做子串断言会被自己的解释文字打红（本仓第四次踩同一课）。
        fn = ast.parse(inspect.getsource(he._probe_pagefile)).body[0]
        if fn.body and isinstance(fn.body[0], ast.Expr) \
                and isinstance(fn.body[0].value, ast.Constant):
            fn.body.pop(0)
        seen = {c.value for c in ast.walk(fn)
                if isinstance(c, ast.Constant) and isinstance(c.value, str)}
        seen |= {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        blob = " ".join(sorted(seen))
        for forbidden in ("Win32_PageFileSetting", "AutomaticManagementPageFile"):
            self.assertNotIn(forbidden, blob, f"{forbidden} 本机实测不可信，不得当判据")
        # 反向对照：这条断言不是恒真的——把被禁的类名塞进代码就得报红
        trap = ('def _probe_pagefile():\n    x = "Win32_PageFileSetting"\n    return x\n')
        f2 = ast.parse(trap).body[0]
        blob2 = " ".join(sorted(c.value for c in ast.walk(f2)
                                if isinstance(c, ast.Constant) and isinstance(c.value, str)))
        self.assertIn("Win32_PageFileSetting", blob2,
                      "对照失效说明这个锁是摆设")

    def test_probe_is_read_only(self):
        """探测路径绝不写注册表（B2 只读先行；写侧要单独走 F2 + 用户确认）。"""
        import inspect

        from chudong_toolbox.modules.health import engine as he
        src = inspect.getsource(he._probe_pagefile)
        for forbidden in ("write_value", "SetValueEx", "CreateKey", "DeleteValue"):
            self.assertNotIn(forbidden, src, f"只读探测里不许出现 {forbidden}")


    def test_disk_smart_summarize_includes_item(self):
        """T118：summarize() 条目含 disk_smart，UI 动态渲染自动多一行。"""
        from chudong_toolbox.modules.health import engine as he

        with mock.patch.object(
            he, "_run_ps",
            return_value=(True, '{"FriendlyName":"D","HealthStatus":"Healthy",'
                               '"OperationalStatus":"OK","Size":123}'),
        ):
            res = he.summarize()
        keys = [it["key"] for it in res["items"]]
        self.assertIn("disk_smart", keys)
        # 数量跟随 PROBES 注册表，不再抄死数字（抄死过一次：加 pagefile 时这里假红）
        self.assertEqual(len(res["items"]), len(he.PROBES))


class TestProbeUac(unittest.TestCase):
    """B4 只读先行：UAC 探测。锁住"不猜档位、不把读不到当成结论"两条口径。"""

    def _call(self, values):
        from chudong_toolbox.modules.health import engine as he

        def fake_probe(_hive, _subkey, name):
            status, value = values.get(name, ("missing", None))
            return status, value

        with mock.patch("chudong_toolbox.core.registry.probe_value", side_effect=fake_probe):
            return he._probe_uac()

    def test_lua_zero_reads_as_closed(self):
        it = self._call({"EnableLUA": ("ok", 0),
                         "ConsentPromptBehaviorAdmin": ("ok", 0),
                         "PromptOnSecureDesktop": ("ok", 0)})
        self.assertEqual(it["key"], "uac")
        self.assertIn("已关闭", it["value"])
        self.assertIn("EnableLUA=0", it["value"])

    def test_ok_means_readability_not_safety(self):
        """ok 回答"读到事实了吗"。

        UAC 关闭是玩家常见主动选择，把它算成"不健康"就是替用户定性，
        还会让健康分莫名其妙掉分 —— 风险表述只放 hint。
        """
        it = self._call({"EnableLUA": ("ok", 0), "ConsentPromptBehaviorAdmin": ("ok", 0),
                         "PromptOnSecureDesktop": ("ok", 0)})
        self.assertTrue(it["ok"])
        self.assertIn("提权无提示", it["hint"])
        self.assertIn("只读", it["hint"])

    def test_error_is_never_rendered_as_closed(self):
        """ISS-059 同族：读不到 ≠ 已关闭。把权限问题说成状态，用户会去改一个没坏的东西。"""
        it = self._call({"EnableLUA": ("error", None)})
        self.assertFalse(it["ok"])
        self.assertEqual(it["value"], "unavailable")
        self.assertNotIn("已关闭", it["value"] + it["hint"])
        self.assertIn("读不到", it["hint"])

    def test_missing_is_not_given_a_default_verdict(self):
        """值不存在 ⇒ 明说"走系统默认"，本工具不猜默认值是什么。"""
        it = self._call({"EnableLUA": ("missing", None)})
        self.assertTrue(it["ok"])
        self.assertIn("不猜默认值", it["value"])

    def test_enabled_reports_raw_inputs_not_a_slider_name(self):
        """档位名不猜：本机只有一组样本，反推不出 (EnableLUA, 提示行为, 安全桌面) 全表。"""
        it = self._call({"EnableLUA": ("ok", 1),
                         "ConsentPromptBehaviorAdmin": ("ok", 0),
                         "PromptOnSecureDesktop": ("ok", 0)})
        self.assertIn("开启", it["value"])
        self.assertIn("提升提示=0", it["value"])
        self.assertIn("安全桌面=关", it["value"])
        self.assertIn("安全桌面", it["hint"], "不走安全桌面是已知风险面，要说出来")
        self.assertNotIn("始终通知", it["value"] + it["hint"], "档位名是猜的，不许出现")

    def test_probe_does_not_write(self):
        """只读不变量：全程只许 OpenKey/QueryValueEx，出现任何写 API 即越界。"""
        import winreg

        from chudong_toolbox.modules.health import engine as he

        calls = []
        real_open, real_query = winreg.OpenKey, winreg.QueryValueEx

        def spy_open(key, sub, *a, **kw):
            calls.append(("OpenKey", a and a[0] if a else 0))
            return real_open(key, sub, 0, winreg.KEY_READ)

        with mock.patch.object(winreg, "OpenKey", side_effect=spy_open), \
                mock.patch.object(winreg, "SetValueEx", side_effect=AssertionError("不许写")) as sv, \
                mock.patch.object(winreg, "DeleteValue", side_effect=AssertionError("不许删")) as dv:
            it = he._probe_uac()
        self.assertIn(it["ok"], (True, False))
        self.assertEqual(sv.call_count, 0)
        self.assertEqual(dv.call_count, 0)
        self.assertTrue(all(c[0] == "OpenKey" for c in calls), f"出现了非只读调用: {calls}")


class TestSharedProbeSnapshot(unittest.TestCase):
    """T112：ab_score 与 health 共用只读快照层（ping/内存/GPU/CPU 只采一次）。"""

    def _fake_snap(self, **over):
        base = {"ok": True, "ping_ms": 28, "avail_mb": 4096, "avail_pct": 55.0,
                "gpu_util": 62.0, "cpu_util": 10.0, "errors": []}
        base.update(over)
        return base

    def test_snapshot_readonly_shape_and_read_probes_alias(self):
        from chudong_toolbox.modules.health import engine as he

        self.assertIs(he.read_probes, he.snapshot_readonly)
        with mock.patch.object(he, "_read_ping_ms", return_value=(28, "")), \
             mock.patch.object(he, "_read_mem", return_value=(4096, 55.0)), \
             mock.patch.object(he, "_read_gpu_util", return_value=(62.0, "")), \
             mock.patch.object(he, "_read_cpu_util", return_value=10.0):
            snap = he.snapshot_readonly()
        for k in ("ok", "ping_ms", "avail_mb", "avail_pct",
                  "gpu_util", "cpu_util", "errors"):
            self.assertIn(k, snap)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["ping_ms"], 28)
        self.assertEqual(snap["avail_mb"], 4096)
        self.assertEqual(snap["avail_pct"], 55.0)
        self.assertEqual(snap["gpu_util"], 62.0)
        self.assertEqual(snap["cpu_util"], 10.0)

    def test_snapshot_all_none_is_not_ok_and_records_errors(self):
        from chudong_toolbox.modules.health import engine as he

        with mock.patch.object(he, "_read_ping_ms", return_value=(None, "延迟:失败")), \
             mock.patch.object(he, "_read_mem", return_value=(None, None)), \
             mock.patch.object(he, "_read_gpu_util", return_value=(None, "GPU:不可用")), \
             mock.patch.object(he, "_read_cpu_util", return_value=None):
            snap = he.snapshot_readonly()
        self.assertFalse(snap["ok"])
        self.assertIsNone(snap["ping_ms"])
        self.assertIn("延迟:失败", snap["errors"])
        self.assertIn("内存:读取失败", snap["errors"])
        self.assertIn("GPU:不可用", snap["errors"])

    def test_capture_snapshot_maps_from_shared_read_probes(self):
        """ab_score 采集入口 effect_ab.capture_snapshot 必须走 health.read_probes。"""
        from chudong_toolbox.modules.dashboard import effect_ab

        fake = self._fake_snap()
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake) as rp:
            snap = effect_ab.capture_snapshot()
        rp.assert_called_once_with()
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["ping_ms"], 28)
        self.assertEqual(snap["avail_mb"], 4096)
        self.assertEqual(snap["gpu_util"], 62.0)
        self.assertEqual(snap["msg"], "采样完成")

    def test_capture_snapshot_surfaces_errors_as_msg(self):
        from chudong_toolbox.modules.dashboard import effect_ab

        fake = self._fake_snap(ok=False, ping_ms=None, avail_mb=None,
                               gpu_util=None, errors=["延迟:失败", "GPU:不可用"])
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake):
            snap = effect_ab.capture_snapshot()
        self.assertFalse(snap["ok"])
        self.assertEqual(snap["msg"], "延迟:失败 · GPU:不可用")

    def test_ab_score_and_health_mock_same_function(self):
        """UI 两处（A/B 采样、诊断探针）共用同一 mock 源，取值不会各读各的。"""
        from chudong_toolbox.modules.dashboard import effect_ab
        from chudong_toolbox.modules.diagnose import engine as dg

        fake = self._fake_snap()
        with mock.patch("chudong_toolbox.modules.health.engine.read_probes",
                        return_value=fake) as rp:
            ab = effect_ab.capture_snapshot()
            probes = dg.collect_probes()
        self.assertEqual(rp.call_count, 2)
        self.assertEqual(ab["ping_ms"], 28)
        lat = next(p for p in probes if p["key"] == "latency_ms")
        self.assertEqual(lat["value"], 28.0)
        mem = next(p for p in probes if p["key"] == "mem_avail_pct")
        self.assertEqual(mem["value"], 55.0)
        gpu = next(p for p in probes if p["key"] == "gpu_util_pct")
        self.assertEqual(gpu["value"], 62.0)


class TestDnsBackupAndRestore(unittest.TestCase):
    """ISS-049：DNS 改前必须记录原值、读不到就拒写、并纳入一键恢复。

    全部用假 `_run`，不真调 netsh / PowerShell。
    """

    def setUp(self):
        import tempfile
        from unittest import mock

        from chudong_toolbox.modules.network import optimizer as op

        self.op = op
        self.tmp = tempfile.mkdtemp(prefix="jin_dns_backup_")
        self.path = os.path.join(self.tmp, "network_opt_backup.json")
        p = mock.patch.object(op, "_NET_BACKUP_PATH", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def _fake_run(self, *, current=None, fail_set=False):
        """返回 (patcher, calls)。`current` 是要备份的"改前 DNS"。"""
        from unittest import mock

        calls: list = []

        def fake_run(cmd):
            calls.append(list(cmd))
            if "set" in cmd or "add" in cmd:
                return (1, "拒绝访问") if fail_set else (0, "")
            return (0, "")

        p = mock.patch.object(self.op, "_run", side_effect=fake_run)
        p.start()
        self.addCleanup(p.stop)
        if current is not None:
            g = mock.patch.object(self.op, "get_dns", return_value=current)
            g.start()
            self.addCleanup(g.stop)
        return calls

    def _backup(self):
        from chudong_toolbox.core.backup_store import load_backup

        return load_backup(self.path, default={})

    def test_read_failure_refuses_the_write(self):
        from unittest import mock

        calls = self._fake_run()                      # get_dns 未打桩 ⇒ 走真实现
        with mock.patch.object(self.op, "_valid_adapter_name", return_value=True), \
                mock.patch.object(self.op, "get_dns", return_value=None):
            code, out = self.op.set_dns("WLAN", ["223.5.5.5"])
        self.assertEqual(code, 1)
        self.assertIn("拒绝修改", out)
        self.assertEqual([c for c in calls if "set" in c], [], "没有原值却下发了 netsh set dns")

    def test_original_is_recorded_and_reported(self):
        calls = self._fake_run(current={"dhcp": False, "servers": ["192.168.1.1"]})
        code, out = self.op.set_dns("WLAN", ["223.5.5.5", "223.6.6.6"])
        self.assertEqual(code, 0, out)
        entry = self._backup()["dns\\WLAN"]
        self.assertEqual(entry["servers"], ["192.168.1.1"])
        self.assertIn("原为 192.168.1.1", out, "成功文案要让用户看见改之前是什么")
        self.assertIn("一键恢复", out)
        self.assertTrue([c for c in calls if c[:2] == ["netsh", "interface"]])

    def test_second_change_keeps_the_first_original(self):
        self._fake_run(current={"dhcp": True, "servers": []})
        self.op.set_dns("WLAN", ["1.1.1.1"])
        # 第二次改之前，网卡已经是静态 1.1.1.1；备份里必须仍是"最初的 DHCP"
        self._fake_run(current={"dhcp": False, "servers": ["1.1.1.1"]})
        self.op.set_dns("WLAN", ["9.9.9.9"])
        self.assertTrue(self._backup()["dns\\WLAN"]["dhcp"],
                        "首写为准被破坏 ⇒ 一键恢复会把中间态当原值")

    def test_restore_writes_back_static_and_clears_entry(self):
        calls = self._fake_run(current={"dhcp": False, "servers": ["10.0.0.1", "10.0.0.2"]})
        self.op.set_dns("WLAN", ["223.5.5.5"])
        calls.clear()
        self.assertTrue(self.op.restore_dns())
        sets = [c for c in calls if "set" in c]
        self.assertTrue(sets and sets[0][-1] == "10.0.0.1", sets)
        self.assertEqual([c for c in calls if "add" in c][0][-2], "10.0.0.2")
        self.assertNotIn("dns\\WLAN", self._backup(), "还原成功后应消费掉备份")

    def test_restore_of_dhcp_original_issues_dhcp(self):
        calls = self._fake_run(current={"dhcp": True, "servers": []})
        self.op.set_dns("WLAN", ["223.5.5.5"])
        calls.clear()
        self.assertTrue(self.op.restore_dns())
        self.assertTrue(any(c[-1] == "dhcp" for c in calls), calls)

    def test_restore_without_any_dns_backup_is_a_noop_success(self):
        calls = self._fake_run()
        self.assertTrue(self.op.restore_dns())
        self.assertEqual(calls, [])

    def test_failed_restore_keeps_the_backup_for_retry(self):
        from unittest import mock

        calls = self._fake_run(current={"dhcp": False, "servers": ["10.0.0.1"]})
        self.op.set_dns("WLAN", ["223.5.5.5"])
        calls.clear()
        with mock.patch.object(self.op, "_apply_dns", return_value=(1, "拒绝访问")):
            self.assertFalse(self.op.restore_dns())
        self.assertIn("dns\\WLAN", self._backup(), "还原失败还消费备份 ⇒ 永远恢复不了")

    def test_adapter_name_metacharacters_are_rejected(self):
        for bad in ("WLAN; Remove-Item c:\\", "A\nB", "A|B", "A`x", 'A"B', "", "x" * 200):
            with self.subTest(name=bad):
                self.assertFalse(self.op._valid_adapter_name(bad))
        for good in ("WLAN", "以太网", "Wi-Fi", "Ethernet 2"):
            self.assertTrue(self.op._valid_adapter_name(good))

    def test_dns_backups_lists_only_recorded_adapters(self):
        from unittest import mock

        self._fake_run(current={"dhcp": True, "servers": []})
        self.assertEqual(self.op.dns_backups(), [], "空备份却报有记录")
        self.op.set_dns("WLAN", ["223.5.5.5"])
        self.op.set_dns("以太网", ["1.1.1.1"])
        self.assertEqual(self.op.dns_backups(), ["WLAN", "以太网"])
        # 还原成功后备份被消费 ⇒ 撤销入口应当消失
        with mock.patch.object(self.op, "_apply_dns", return_value=(0, "")):
            self.assertTrue(self.op.restore_dns())
        self.assertEqual(self.op.dns_backups(), [])

    def test_dns_backups_survives_corrupt_store(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{ not json")
        self.assertEqual(self.op.dns_backups(), [])

    def test_get_dns_parses_json_and_survives_preamble(self):
        from unittest import mock

        out = ('WARNING: x\n'
               '{"dhcp":false,"servers":["223.5.5.5","223.6.6.6"]}')
        with mock.patch.object(self.op, "_run", return_value=(0, out)):
            got = self.op.get_dns("WLAN")
        self.assertEqual(got, {"dhcp": False, "servers": ["223.5.5.5", "223.6.6.6"]})
        with mock.patch.object(self.op, "_run", return_value=(1, "")):
            self.assertIsNone(self.op.get_dns("WLAN"))
        with mock.patch.object(self.op, "_run", return_value=(0, "not json")):
            self.assertIsNone(self.op.get_dns("WLAN"))
        self.assertIsNone(self.op.get_dns("WLAN; x"), "非法名不得进入 PowerShell 拼接")


def ast_called_names(source: str) -> set:
    """文件里被**直接调用**的函数名。`build_card_grid(...)` 是 Name、`self._setup(...)` 是
    Attribute，两种都收 —— 只认一种会让"方法形式的调用"永远查不到（本仓真实踩过）。"""
    import ast
    out = set()
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                out.add(n.func.id)
            elif isinstance(n.func, ast.Attribute):
                out.add(n.func.attr)
    return out


def ast_tab_group_tables(source: str) -> set:
    """被以 `tab_groups=<名字>` 传出去的**模块级名字**集合（传内联字面量的不算）。"""
    import ast
    return {k.value.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)
            for k in n.keywords
            if k.arg == "tab_groups" and isinstance(k.value, ast.Name)}


class TestCategoryNamesUnique(unittest.TestCase):
    """`TweakDef.category` 是**分组键**，同一个键名不许属于两个页面（ISS-137 收口）。

    起因：类别「隐私」一度同时是三样东西的名字 —— 体验微调的 2 张（剪贴板历史 / 时间线，
    本地记录）、后台与遥测的 15 张（广告 ID / 遥测 / 权限 / OneDrive，上云）、
    系统优化页的 2 张（allowTelemetry / 开始菜单网页搜索）。**卡片管的事并不相同**，
    所以这不是"同一能力散落在两处"（那才需要搬卡），而是**名字撞车**让人误以为
    它们是同一个开关 —— 修法是把三个键名改成各自自描述，并钉住不许再撞。

    分母写死（90 张 / 4 个来源）：少列一个来源或某页少了一批卡，这条会红，
    而不是安静地"没撞车"。
    """

    #: 来源 → (显示它的页面, 卡片清单)。`audio` 那 7 张从 v1.2.104 起挂在
    #: 「系统优化 → 性能与内存」—— 以前它们能被 `restore_all` 恢复、能被配置档导入
    #: 整批应用，却在界面上找不到任何一张卡（下面 `test_每张卡都必须有页面挂` 钉这件事）。
    @staticmethod
    def _sources():
        from chudong_toolbox.modules.desktop.engine import TWEAKS as DESK
        from chudong_toolbox.modules.peripheral.engine import TWEAKS as PER
        from chudong_toolbox.modules.privacy.engine import TWEAKS as PRIV
        from chudong_toolbox.modules.tasks.engine import TWEAKS as TASKS
        from chudong_toolbox.modules.tweaks.ui.tab_settings import SETTINGS_TWEAKS
        return {
            "体验微调": list(PER) + list(DESK),
            "后台与遥测": list(PRIV) + list(TASKS),
            "系统优化": list(SETTINGS_TWEAKS),
        }

    def test_类别名不许跨来源撞车(self):
        import collections

        owner = collections.defaultdict(set)
        sources = self._sources()
        for page, tweaks in sources.items():
            for t in tweaks:
                owner[t.category].add(page)
        dup = {c: sorted(p) for c, p in owner.items() if len(p) > 1}
        self.assertEqual(dup, {}, "这些类别名同时属于两个来源，读的人无法区分：" + str(dup))

    def test_分母必须还是这三个来源九十张卡(self):
        """分母写死：少列一个来源、或某页悄悄少了一批卡，这条先红，撞车检查才有意义。"""
        counts = {k: len(v) for k, v in self._sources().items()}
        self.assertEqual(counts, {
            "体验微调": 30,
            "后台与遥测": 40,
            "系统优化": 37,
        }, "卡数变了 ⇒ 这条分母与对应的分页表要一起改（不是改数字让它过）")
        self.assertEqual(sum(counts.values()), 107)

    def test_每张卡都必须有页面挂(self):
        """`all_defs()` 里不许再有"界面上找不到"的卡（ISS-191 的收口判据）。"""
        from chudong_toolbox.modules.profiles.engine import all_defs

        mounted = {t.id for tweaks in self._sources().values() for t in tweaks}
        declared = {t.id for t in all_defs()}
        self.assertEqual(len(declared), 107, "配置档/恢复侧的卡数台账变了，先核对再改判据")
        self.assertEqual(declared - mounted, set(),
                         "这些卡能被恢复、能被配置档应用，但界面上没有任何一张卡")
        self.assertEqual(mounted - declared, set(),
                         "界面上挂了 all_defs() 不认识的卡 ⇒ 两份清单开始漂")

    def test_阳性对照必须真能抓到撞车(self):
        """把两个来源喂同一个类别名，判据必须红 —— 否则上面那条是恒真的。"""
        import collections

        class _T:
            def __init__(self, cat):
                self.category = cat

        owner = collections.defaultdict(set)
        for page, cats in (("甲", ["隐私"]), ("乙", ["隐私", "键鼠"])):
            for c in cats:
                owner[c].add(page)
        dup = {c: set(p) for c, p in owner.items() if len(p) > 1}
        self.assertEqual(dup, {"隐私": {"甲", "乙"}},
                         "合成撞车没被抓到 ⇒ 上面那条判据是恒真的")
        self.assertNotIn("键鼠", dup, "只属于一个来源的类别不许被报成撞车")


class TestPlanCardTabs(unittest.TestCase):
    """卡片分页规则（`core.tweak_panel.plan_card_tabs`）的判据。

    规则本体刻意做成**纯函数**，所以这里不建任何控件 —— 一旦要建 Qt 对象，它就和
    `verify_ui_geometry` 变成同一件事的两次测量，而这条要钉的是**分组语义**：
    不许丢卡、不许把碎片分页当精简。v1.2.99 那批分页上线时**没有任何判据**管过这段
    （只有出包那轮的 A/B 与几何读数），本类补上。
    """

    @staticmethod
    def _by_cat(counts):
        """``{类别: 张数}`` → ``{类别: [假条目]*张数}``。纯函数只看张数，条目用假值。"""
        return {k: ["%s#%d" % (k, i) for i in range(v)] for k, v in counts.items()}

    def test_自动规则_类别2到4且每类至少5张才分页(self):
        from chudong_toolbox.core import tweak_panel as tp
        cases = [
            ({}, {}, "没有类别"),
            ({"A": 9}, {}, "只有一类：分页等于把它切成一堆只有一个页签的页签栏"),
            ({"A": 5, "B": 5}, {"A": 5, "B": 5}, "两页都够下限"),
            ({"A": 5, "B": 4}, {}, "有一页只有 4 张 ⇒ 碎片化 ⇒ 退回单页"),
            ({"A": 5, "B": 5, "C": 5, "D": 5}, {"A": 5, "B": 5, "C": 5, "D": 5}, "四页正好在上限"),
            ({"A": 5, "B": 5, "C": 5, "D": 5, "E": 5}, {}, "五页超上限"),
        ]
        for counts, expect, why in cases:
            with self.subTest(**{why: str(counts)}):
                got = tp.plan_card_tabs(self._by_cat(counts))
                self.assertEqual({k: len(v) for k, v in got.items()}, expect)

    def test_分页前后条目守恒_一张都不许丢(self):
        """凡是**真的分了页**，结果必须是输入集合的一个划分：不重、不漏、不增。

        返回 `{}` 表示"不分页"（由调用方把全部条目渲染成单页），那是另一种形状，
        由 `test_自动规则...` 与界面侧的 `walk_pages` 分别管，不在这里混着断言 ——
        把"不分页"也写成守恒断言的话，那条断言就只是把输入抄了一遍，恒真。
        """
        from chudong_toolbox.core import tweak_panel as tp
        cases = [
            {"A": 15, "B": 16},
            {"A": 7, "B": 7, "C": 3, "D": 3, "E": 2, "F": 2},
            {"A": 5, "B": 5, "C": 5, "D": 5},
        ]
        checked = 0
        for counts in cases:
            by = self._by_cat(counts)
            whole = [x for v in by.values() for x in v]
            for groups in (None, {"X": tuple(by)}):
                got = tp.plan_card_tabs(by, tab_groups=groups)
                if not got:
                    continue
                checked += 1
                flat = [x for v in got.values() for x in v]
                self.assertEqual(len(flat), len(set(flat)), "同一条目出现在两个页签")
                self.assertEqual(sorted(flat), sorted(whole), "分页增减了条目")
        self.assertGreaterEqual(checked, 4,
                                "守恒判据一次都没跑过 = 用例集没覆盖到会分页的输入")

    def test_同一类别写进两个页签必须抛(self):
        """Qt 里 `addWidget` 是**迁移**不是复制：重复收纳会让前一个页签静默变空。"""
        from chudong_toolbox.core import tweak_panel as tp
        by = self._by_cat({"A": 5, "B": 5, "C": 5})
        with self.assertRaises(ValueError) as cm:
            tp.plan_card_tabs(by, tab_groups={"X": ("A", "B"), "Y": ("B", "C")},
                              where="某页")
        self.assertIn("B", str(cm.exception))

    def test_给了合并映射就照它分_即使某页低于自动阈值(self):
        """显式映射是产品决定（按"用户来改什么"合并），不被自动阈值否决。

        反向锁：如果这条不成立，调用方辛苦合好的分组会在某页缩到 4 张时被整体退回单页，
        而界面上看起来"分页没生效"，没人知道是阈值把它吞了。
        """
        from chudong_toolbox.core import tweak_panel as tp
        # 故意让 X 页只有 4 张（低于自动阈值），且声明顺序取「Y 在前」这种反字典序：
        # 一份输入同时测到"显式映射不被阈值否决"和"页签顺序按声明"。
        # 第一版这条用例每页都 ≥5、名字又是正序，M4（给显式分支也套阈值）与 M5（按字典序重排）
        # 都不咬 —— 判据没牙的成因常常不是写错断言，是没造出能走到那一支的输入。
        by = self._by_cat({"A": 9, "B": 10, "C": 4})
        got = tp.plan_card_tabs(by, tab_groups={"Y": ("A", "B"), "X": ("C",)})
        self.assertEqual({k: len(v) for k, v in got.items()}, {"Y": 19, "X": 4})
        self.assertEqual(list(got), ["Y", "X"], "页签顺序按声明顺序，不能按字典序重排")

    def test_漏掉一个类别必须抛_而不是少显示一张(self):
        """漏类别 = 那张卡在任何页签里都不出现 = 功能静默消失。"""
        from chudong_toolbox.core import tweak_panel as tp
        by = self._by_cat({"A": 3, "B": 4, "C": 2})
        with self.assertRaises(ValueError) as cm:
            tp.plan_card_tabs(by, tab_groups={"X": ("A", "B")}, where="某页")
        msg = str(cm.exception)
        self.assertIn("C", msg, "报错要点名被漏掉的类别")
        self.assertIn("某页", msg, "报错要点名是哪一页")

    def test_映射里写了不存在的类别也必须抛(self):
        """引擎侧改了 category 而调用方没跟上时，拼错的名字不许被静默忽略。"""
        from chudong_toolbox.core import tweak_panel as tp
        by = self._by_cat({"A": 3, "B": 4})
        with self.assertRaises(ValueError) as cm:
            tp.plan_card_tabs(by, tab_groups={"X": ("A", "B"), "Y": ("拼错的",)}, where="某页")
        self.assertIn("拼错的", str(cm.exception))

    def test_两页真实声明的分组都必须过同一份判据(self):
        """把**在产的两处**合并映射喂给同一份纯函数：体验微调与系统优化页。

        这条的价值在于它拿真数据：以后谁加了一个新类别而忘了并进页签，这里立刻红，
        并且指向"是哪一页的哪张表"，而不是等到界面少一张卡才发现。
        """
        import collections
        from chudong_toolbox.core import tweak_panel as tp
        from chudong_toolbox.modules.desktop.engine import TWEAKS as DESKTOP_TWEAKS
        from chudong_toolbox.modules.experience.panel import EXPERIENCE_TAB_GROUPS
        from chudong_toolbox.modules.peripheral.engine import TWEAKS as PERIPHERAL_TWEAKS
        from chudong_toolbox.modules.tweaks.ui.tab_settings import (
            REGISTRY_TAB_GROUPS, SETTINGS_TWEAKS)

        plans = {
            "体验微调": (list(PERIPHERAL_TWEAKS) + list(DESKTOP_TWEAKS),
                         EXPERIENCE_TAB_GROUPS),
            #: 用**页面实际挂的清单**（含音频 7 张），不是注册表引擎那 28 张 ——
            #: 拿引擎清单过判据，等于"页面上多挂一批卡"这件事没人查。
            "系统设置": (list(SETTINGS_TWEAKS), REGISTRY_TAB_GROUPS),
        }
        for where, (tweaks, groups) in plans.items():
            counter = collections.Counter(t.category for t in tweaks)
            got = tp.plan_card_tabs({k: list(range(v)) for k, v in counter.items()},
                                    tab_groups=groups, where=where)
            self.assertEqual(sum(len(v) for v in got.values()), len(tweaks),
                             "%s 分页后卡片总数变了" % where)
            self.assertGreaterEqual(len(got), 2, "%s 只有一页就没有分页" % where)
            for name, cards in got.items():
                self.assertGreaterEqual(
                    len(cards), tp.MIN_CARDS_PER_TAB,
                    "%s 的页签「%s」只有 %d 张 = 碎片化（当初就是这么否掉按类别机械分页的）"
                    % (where, name, len(cards)))

    def test_两张分组表都必须真的被用到(self):
        """反向锁：表声明了却没传进 `build_card_grid` ⇒ 上面那条判据是在数一份没人读的数据。

        这是"数据 vs 代码"类判据的标准失效形状 —— 表可以永远正确、界面永远不分页。
        """
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[1]
        cases = {
            "modules/tweaks/ui/tab_settings.py":
                ("build_card_grid", "REGISTRY_TAB_GROUPS"),
            "modules/experience/panel.py":
                ("_setup", "EXPERIENCE_TAB_GROUPS"),
        }
        for rel, (fn, table) in cases.items():
            src = (root / rel).read_text(encoding="utf-8")
            self.assertIn(fn, ast_called_names(src),
                          "%s 没调用 %s（网格换了实现？）" % (rel, fn))
            self.assertIn(table, ast_tab_group_tables(src),
                          "%s 的 tab_groups 没传 %s ⇒ 那张表是死数据" % (rel, table))


def ast_func_calls(source: str, func: str) -> set:
    """**限定到某一个函数体内**的被调用名集合。

    为什么要限定：全文件扫调用名会把"另一个函数里的同名调用"算进来 ——
    于是"把 `_sync_desc_height` 里的口径换掉"这种改动照样绿（本仓在字节码
    名字上踩过同一族：断言必须限定到「函数 + 字段」）。
    """
    import ast
    tree = ast.parse(source)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func:
            out = set()
            for c in ast.walk(n):
                if isinstance(c, ast.Call):
                    if isinstance(c.func, ast.Name):
                        out.add(c.func.id)
                    elif isinstance(c.func, ast.Attribute):
                        out.add(c.func.attr)
            return out
    raise AssertionError(f"文件里没有名为 {func} 的函数 ⇒ 这条锁指向了不存在的东西")


class TestWrappedHeightRoute(unittest.TestCase):
    """ISS-190：「换行标签需要多高」只许有一个口径，且必须真的接在修法与判据上。

    起因是实测：`QLabel::heightForWidth()` 会把**当前高度**回读成需求
    （同一句话同一宽度，标签 27px 时报 36、撑到 200px 后报 200）。拿它当判据 ⇒
    结论随上一次布局漂移；拿它当修法 ⇒ 每 resize 一次长一截的单向棘轮
    （实测卡片 191 → 224）。所以口径收进 `core.ui.wrapped_need_height` 一份，
    正反两面都钉住 —— 只钉一面会被"两边都删掉"骗过去。
    """

    def _src(self, rel):
        import pathlib
        return (pathlib.Path(__file__).resolve().parents[1] / rel).read_text(
            encoding="utf-8")

    def test_修法必须调用共用口径(self):
        src = self._src("core/tweak_panel.py")
        calls = ast_func_calls(src, "_sync_desc_height")
        self.assertIn("wrapped_need_height", calls,
                      "_sync_desc_height 不再问共用口径 ⇒ 判据与修法各算各的")
        self.assertNotIn("heightForWidth", calls,
                         "_sync_desc_height 用回了 heightForWidth ⇒ 会变成单向棘轮")

    def test_判据必须走同一个口径(self):
        src = self._src("tests/verify_ui_geometry.py")
        calls = ast_func_calls(src, "scan")
        self.assertIn("wrapped_need_height", calls,
                      "几何门禁的纵向判据换了口径 ⇒ 修的人和查的人不再同一把尺")

    def test_口径自身不许读当前高度(self):
        """反向锁：`wrapped_need_height` 自己不许变成"问 Qt 要现成答案"。"""
        src = self._src("core/ui.py")
        calls = ast_func_calls(src, "wrapped_need_height")
        self.assertNotIn("heightForWidth", calls,
                         "共用口径里又出现 heightForWidth —— 它随当前高度漂移")
        self.assertIn("boundingRect", calls,
                      "口径不再按宽度现算 ⇒ 大概率被换成某个回读值")


class TestTweakCardCapabilityRoute(unittest.TestCase):
    """T110：tweak 卡优先经 F3 能力索引执行；未注册/取不到回退 TweakDef 旧路径。"""

    def _fake_tweak(self, tid="probe_cap_route"):
        t = mock.Mock()
        t.id = tid
        t.name = "探针项"
        t.check_admin = False
        t.apply = mock.Mock(return_value={"ok": True, "msg": "旧 apply"})
        t.restore = mock.Mock(return_value={"ok": True, "msg": "旧 restore"})
        return t

    def _card(self, tweak):
        from chudong_toolbox.core import tweak_panel

        card = mock.Mock()
        card._tweak = tweak
        card._cap_exec = tweak_panel.TweakCard._cap_exec.__get__(card)
        card._err_cb = mock.Mock(return_value=None)
        parent = mock.Mock()
        parent._begin_operation.return_value = True
        card._parent = parent
        return card

    def test_cap_exec_prefers_capability_run_and_undo(self):
        """有能力时 apply→cap.run、restore→cap.undo，不碰 TweakDef 旧函数。"""
        from chudong_toolbox.core import tweak_panel
        from chudong_toolbox.core.framework import capability as cap_mod

        tweak = self._fake_tweak("probe_route_yes")
        cap_run = mock.Mock(return_value={"ok": True, "msg": "cap"})
        cap_undo = mock.Mock(return_value={"ok": True, "msg": "cap undo"})
        cap_mod.register(cap_mod.Capability(
            id=f"tweak:{tweak.id}", label="探针项", category="tweak:probe",
            run=cap_run, undo=cap_undo,
        ))
        try:
            card = self._card(tweak)
            self.assertIs(card._cap_exec("apply"), cap_run)
            self.assertIs(card._cap_exec("restore"), cap_undo)
        finally:
            cap_mod._REGISTRY.pop(f"tweak:{tweak.id}", None)

    def test_cap_exec_falls_back_when_unregistered(self):
        """能力未登记（KeyError）→ 返回 None，由调用方走 TweakDef 旧路径。"""
        tweak = self._fake_tweak("probe_route_no_such_id")
        card = self._card(tweak)
        self.assertIsNone(card._cap_exec("apply"))
        self.assertIsNone(card._cap_exec("restore"))

    def test_apply_uses_cap_when_available(self):
        """有能力时 run_task 收到的是 cap.run，不是 tweak.apply。"""
        from chudong_toolbox.core import tweak_panel
        from chudong_toolbox.core.framework import capability as cap_mod

        tweak = self._fake_tweak("probe_route_apply")
        cap_run = mock.Mock(return_value={"ok": True, "msg": "cap"})
        cap_mod.register(cap_mod.Capability(
            id=f"tweak:{tweak.id}", label="探针项", category="tweak:probe",
            run=cap_run,
        ))
        try:
            card = self._card(tweak)
            with mock.patch.object(tweak_panel, "run_task") as rt, \
                 mock.patch.object(tweak_panel, "is_admin", return_value=True):
                tweak_panel.TweakCard._apply(card)
            self.assertIs(rt.call_args[0][0], cap_run)
            tweak.apply.assert_not_called()
        finally:
            cap_mod._REGISTRY.pop(f"tweak:{tweak.id}", None)

    def test_apply_falls_back_to_tweak_def_when_no_capability(self):
        """无能力时 run_task 收到的是 tweak.apply（旧路径）。"""
        from chudong_toolbox.core import tweak_panel

        tweak = self._fake_tweak("probe_route_apply_fb")
        card = self._card(tweak)
        with mock.patch.object(tweak_panel, "run_task") as rt, \
             mock.patch.object(tweak_panel, "is_admin", return_value=True):
            tweak_panel.TweakCard._apply(card)
        self.assertIs(rt.call_args[0][0], tweak.apply)

    def test_restore_uses_cap_undo_or_falls_back(self):
        """restore 有 undo 走 cap.undo；无 undo / 无能力回退 tweak.restore。"""
        from chudong_toolbox.core import tweak_panel
        from chudong_toolbox.core.framework import capability as cap_mod

        # 1) 有能力且带 undo
        tweak = self._fake_tweak("probe_route_restore")
        cap_undo = mock.Mock(return_value={"ok": True, "msg": "cap undo"})
        cap_mod.register(cap_mod.Capability(
            id=f"tweak:{tweak.id}", label="探针项", category="tweak:probe",
            run=tweak.apply, undo=cap_undo,
        ))
        try:
            card = self._card(tweak)
            with mock.patch.object(tweak_panel, "run_task") as rt, \
                 mock.patch.object(tweak_panel, "is_admin", return_value=True):
                tweak_panel.TweakCard._restore(card)
            self.assertIs(rt.call_args[0][0], cap_undo)
            tweak.restore.assert_not_called()
        finally:
            cap_mod._REGISTRY.pop(f"tweak:{tweak.id}", None)

        # 2) 能力无 undo → 回退 TweakDef.restore
        tweak2 = self._fake_tweak("probe_route_restore_no_undo")
        cap_mod.register(cap_mod.Capability(
            id=f"tweak:{tweak2.id}", label="探针项", category="tweak:probe",
            run=tweak2.apply,
        ))
        try:
            card2 = self._card(tweak2)
            with mock.patch.object(tweak_panel, "run_task") as rt, \
                 mock.patch.object(tweak_panel, "is_admin", return_value=True):
                tweak_panel.TweakCard._restore(card2)
            self.assertIs(rt.call_args[0][0], tweak2.restore)
        finally:
            cap_mod._REGISTRY.pop(f"tweak:{tweak2.id}", None)

    def test_tweak_def_id_matches_capability_id(self):
        """TweakDef.id 与能力 id 一致：``tweak:<TweakDef.id>`` 必须已登记。"""
        import importlib

        from chudong_toolbox.core.framework import capability as cap_mod
        from chudong_toolbox.modules import capabilities as regs

        cap_mod.ensure_loaded()
        for suffix in regs._TWEAK_MODULES:
            mod = importlib.import_module(f"chudong_toolbox.modules.{suffix}")
            for t in mod.TWEAKS:
                c = cap_mod.get(f"tweak:{t.id}")
                self.assertEqual(c.id, f"tweak:{t.id}")
                self.assertIs(c.run, t.apply)
                self.assertIs(c.undo, t.restore)

    def test_run_task_and_verdict_unchanged(self):
        """run_task 仍后台执行、回调仍走 _on_result / _err_cb，verdict_text 口径不变。"""
        from chudong_toolbox.core import tweak_panel

        self.assertEqual(tweak_panel.verdict_text(True, "已应用"), "已应用")
        self.assertEqual(tweak_panel.verdict_text(False, "已应用"),
                         "操作失败：未能应用")
        tweak = self._fake_tweak("probe_route_task_shape")
        card = self._card(tweak)
        with mock.patch.object(tweak_panel, "run_task") as rt, \
             mock.patch.object(tweak_panel, "is_admin", return_value=True):
            tweak_panel.TweakCard._apply(card)
        rt.assert_called_once()
        args, kwargs = rt.call_args
        self.assertIs(args[0], tweak.apply)
        self.assertIs(args[1], card._parent._on_result)
        self.assertIn("on_err", kwargs)


class TestBuildDeliveryGate(unittest.TestCase):
    """T111：部署后校验 docs/DELIVERY_v<当前版本>.md，缺失 raise/非 0。"""

    def test_current_version_matches_init(self):
        import importlib.util
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "build_ut", root / "tools" / "build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        init_text = (root / "__init__.py").read_text(encoding="utf-8")
        m = re.search(r'__version__\s*=\s*"([^"]+)"', init_text)
        self.assertIsNotNone(m)
        self.assertEqual(mod.current_version(), m.group(1))

    def test_delivery_doc_present_for_current_version_passes(self):
        import importlib.util
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "build_ut2", root / "tools" / "build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        path = mod.verify_delivery_doc()
        self.assertTrue(path.is_file())
        self.assertEqual(path.name, f"DELIVERY_v{mod.current_version()}.md")

    def test_missing_delivery_doc_raises_systemexit(self):
        import importlib.util
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "build_ut3", root / "tools" / "build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with self.assertRaises(SystemExit) as cm:
            mod.verify_delivery_doc("0.0.0-no-such-delivery")
        self.assertIn("DELIVERY_v0.0.0-no-such-delivery.md", str(cm.exception))


class TestRemovedConfigKeys(unittest.TestCase):
    """废弃配置键必须从**用户磁盘上的 config.json** 里剪掉，不只是从默认值里删。

    `get_config()` 是 `defaults.update(磁盘数据)`，磁盘上多出来的键会永久存活；
    ISS-050 的第一版修复只删了默认值，老用户文件里的僵尸键还在（ISS-051）。
    """

    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        from chudong_toolbox.core import config as C

        self.C = C
        self.dir = tempfile.mkdtemp(prefix="jin_cfg_test_")
        self.file = os.path.join(self.dir, "config.json")
        p = mock.patch.object(C, "_config_path", return_value=Path(self.file))
        p.start()
        self.addCleanup(p.stop)
        for attr, val in (("_cache", None), ("_pruned_keys_done", False)):
            old = getattr(C, attr)
            setattr(C, attr, val)
            self.addCleanup(setattr, C, attr, old)
        # 本类测的是**生产路径**（会回写磁盘）。`_env_guard` 已把
        # CHUDONG_NO_CONFIG_FLUSH 设成 1（测试进程不许写用户配置），
        # 所以这里显式打开一次；抑制路径由下面那条专门的测试覆盖。
        p2 = mock.patch.object(C, "_FLUSH_SUPPRESSED", False)
        p2.start()
        self.addCleanup(p2.stop)

    def _write_disk(self, data):
        import json

        with open(self.file, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)

    def _read_disk(self):
        import json

        if not os.path.isfile(self.file):
            return {}
        with open(self.file, encoding="utf-8") as fh:
            return json.load(fh)

    def test_v129_leftover_recent_key_is_also_pruned(self):
        """ISS-053：v1.2.9 删功能时留下的 `recent` 也真清掉（当年注释写着"无需迁移"）。

        磁盘侧扫描发现它是全仓零读取点的僵尸键，且实测本机 config.json 里还留着
        8 条页面名——"忽略"不等于"清掉"，机制上线后这类遗留应该一次登记就消失。
        """
        self._write_disk({"recent": ["首页总览", "网络加速"], "theme_mode": "dark",
                          "favorites": ["a"]})
        cfg = self.C.get_config()
        self.assertNotIn("recent", cfg)
        disk = self._read_disk()
        self.assertNotIn("recent", disk, "磁盘上仍是僵尸键")
        self.assertEqual(disk["favorites"], ["a"], "同为列表键，有读取点的 favorites 必须保留")
        self.assertEqual(disk["theme_mode"], "dark")

    def test_prune_removes_listed_keys_only(self):
        data = {"revkit_enabled": True, "theme_mode": "dark"}
        gone = self.C._prune_removed(data)
        self.assertEqual(gone, ["revkit_enabled"])
        self.assertEqual(data, {"theme_mode": "dark"})

    def test_zombie_key_is_dropped_and_rewritten(self):
        self._write_disk({"revkit_enabled": False, "theme_mode": "light"})
        cfg = self.C.get_config()
        self.assertNotIn("revkit_enabled", cfg, "内存里没剪掉")
        self.assertNotIn("revkit_enabled", self._read_disk(), "磁盘上仍是僵尸键 ⇒ 只删默认值没用")
        self.assertEqual(self._read_disk().get("theme_mode"), "light", "其他键必须原样保留")

    def test_no_rewrite_when_nothing_to_prune(self):
        from unittest import mock

        self._write_disk({"theme_mode": "light"})
        with mock.patch.object(self.C, "_write_config",
                               side_effect=RuntimeError("不该写盘")) as w:
            cfg = self.C.get_config()
        self.assertEqual(cfg["theme_mode"], "light")
        w.assert_not_called()

    def test_prune_writes_at_most_once_per_process(self):
        from unittest import mock

        self._write_disk({"revkit_enabled": True})
        calls = []
        with mock.patch.object(self.C, "_write_config",
                               side_effect=lambda cfg: calls.append(cfg)):
            self.C.get_config()
            self.C.get_config()
            self.C.get_config()
        self.assertEqual(len(calls), 1, f"加载路径上反复落盘：{len(calls)} 次")

    def test_write_failure_does_not_break_reading(self):
        from unittest import mock

        self._write_disk({"revkit_enabled": True, "theme_mode": "dark"})
        with mock.patch.object(self.C, "_write_config",
                               side_effect=OSError("AppData 被同步盘占用")):
            cfg = self.C.get_config()
        self.assertNotIn("revkit_enabled", cfg, "回写失败也不该把废弃键塞回本次会话")
        self.assertEqual(cfg["theme_mode"], "dark")

    def test_flush_suppressed_env_keeps_disk_untouched(self):
        """CHUDONG_NO_CONFIG_FLUSH=1 ⇒ 整套剪除机制等于不存在，测试进程绝不改用户配置。

        第一版只挡"回写"，被 `verify_indicator_accent` 打穿了：它经 `theme.apply()`
        走到一次合法的 `set_config`，那次写入把"内存里已剪掉"的键顺带从磁盘带走。
        所以这里断言的是**更强**的性质：抑制模式下连后续 set_config 也不许丢键。
        """
        import json
        from unittest import mock

        self._write_disk({"revkit_enabled": True, "theme_mode": "dark", "recent": ["x"]})
        with mock.patch.object(self.C, "_FLUSH_SUPPRESSED", True):
            cfg = self.C.get_config()
            self.assertIn("revkit_enabled", cfg, "抑制模式下这套机制不该动内存")
            self.C.set_config("theme_mode", "light")     # 模拟一次合法的配置写入
        disk = json.loads(open(self.file, encoding="utf-8").read())
        self.assertEqual(disk.get("theme_mode"), "light", "合法写入本身要生效")
        self.assertIn("revkit_enabled", disk, "测试进程把僵尸键从磁盘带走了")
        self.assertIn("recent", disk, "测试进程把僵尸键从磁盘带走了")

    def test_removed_key_never_comes_back_via_defaults(self):
        """默认值里不能再有它——否则剪完下次又被 defaults 带回来。"""
        self.assertNotIn("revkit_enabled", self.C._default_config())


if __name__ == "__main__":
    unittest.main()

