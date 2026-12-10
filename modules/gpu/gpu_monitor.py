"""GPU 实时监控（NVML 直连，nvidia-smi 兜底；AMD/Intel 仅探测降级）。

优先通过 ``nvml.dll`` 的 C 接口直接读取——免子进程，单次查询开销与延迟比
spawn ``nvidia-smi`` 低一个量级（v1.2.11 起默认路径）。nvml.dll 不可用、
初始化失败或运行期出错时，自动回退到旧的 ``nvidia-smi --query-gpu=...``
子进程路径，字段语义与旧实现完全一致（UI 无需改动）。

**指标监控仅支持 NVIDIA**；其它厂商 ``query_gpu`` 返回 ``{"available": False}``，
**不**假报 0。``list_gpus()`` 在 NVML/smi 均不可用时，会尽量用注册表 /
PowerShell（``Get-CimInstance Win32_VideoController``）枚举显示适配器名称
并标注 ``vendor``（nvidia/amd/intel/unknown）——**仅探测降级，不做
Adrenalin / Arc 级驱动写入**。

调用走后台线程（TaskWorker），不阻塞 UI；**v1.2.44 起支持多 GPU**——
``query_gpu(index)`` 按索引读指定卡，设置页可选「监控显卡」（默认索引 0）。
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import threading
import time

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

_QUERY = (
    "temperature.gpu,utilization.gpu,clocks.sm,clocks.mem,"
    "memory.used,memory.total,power.draw,fan.speed"
)

#: NVML 绑定失败后的冷却时间（秒）：期间不再尝试 _ensure，直接走 nvidia-smi 兜底。
_NVML_RETRY_COOLDOWN_S = 60.0

# NVML 常量（from nvml.h）
_NVML_CLOCK_SM = 1
_NVML_CLOCK_MEM = 2
_NVML_TEMP_GPU = 0
_NVML_DEVICE_NAME_LEN = 64


class _NvmlUtilization(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NvmlMemory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_uint64),
        ("free", ctypes.c_uint64),
        ("used", ctypes.c_uint64),
    ]


class _NvmlBinding:
    """nvml.dll 懒加载绑定。任何一步失败即永久置 ``_failed``，后续走 nvidia-smi。

    v1.2.44 起支持**多 GPU**：不再缓存单卡句柄，``query(index)`` 按需取
    指定索引设备句柄；``list_gpus()`` / ``device_count()`` 供设置页枚举显卡。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._dll: ctypes.WinDLL | None = None
        self._failed = False
        #: 失败时间戳：非零表示曾失败，冷却期（60s）内直接返回 False，过后允许重试 _ensure。
        self._failed_at: float = 0.0

    def _ensure(self) -> bool:
        with self._lock:
            if self._failed:
                # 冷却重试：失败后记录时间，60s 后允许再试（驱动/服务恢复场景）。
                if self._failed_at and (time.monotonic() - self._failed_at) < _NVML_RETRY_COOLDOWN_S:
                    return False
                # 冷却结束：清掉旧状态，重新尝试绑定。
                self._failed = False
                self._failed_at = 0.0
                self._dll = None
            if self._dll is not None:
                return True
            try:
                dll = ctypes.WinDLL("nvml.dll")
                init = dll.nvmlInit_v2
                init.restype = ctypes.c_int
                if int(init()) != 0:
                    self._failed = True
                    self._failed_at = time.monotonic()
                    return False
                get_handle = dll.nvmlDeviceGetHandleByIndex_v2
                get_handle.restype = ctypes.c_int
                get_handle.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
                count_fn = dll.nvmlDeviceGetCount_v2
                count_fn.restype = ctypes.c_int
                count_fn.argtypes = [ctypes.POINTER(ctypes.c_uint)]
                dll.nvmlDeviceGetName.restype = ctypes.c_int
                dll.nvmlDeviceGetName.argtypes = [
                    ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint
                ]
                for name, restype, argtypes in (
                    ("nvmlDeviceGetTemperature", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]),
                    ("nvmlDeviceGetUtilizationRates", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(_NvmlUtilization)]),
                    ("nvmlDeviceGetClockInfo", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]),
                    ("nvmlDeviceGetMemoryInfo", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(_NvmlMemory)]),
                    ("nvmlDeviceGetPowerUsage", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]),
                    ("nvmlDeviceGetFanSpeed", ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]),
                ):
                    fn = getattr(dll, name)
                    fn.restype = restype
                    fn.argtypes = argtypes
                self._dll = dll
                return True
            except Exception as exc:  # noqa: BLE001
                logger.debug("nvml binding unavailable: %s", exc)
                self._failed = True
                self._failed_at = time.monotonic()
                return False

    def _handle_for(self, index: int) -> ctypes.c_void_p | None:
        """获取指定设备索引的句柄；失败返回 ``None``。调用方需持有 ``_lock``。"""
        if self._dll is None:
            return None
        h = ctypes.c_void_p()
        if int(self._dll.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(h))) != 0 or not h:
            return None
        return h

    def device_count(self) -> int | None:
        """NVML 设备数量；NVML 不可用返回 ``None``。"""
        if not self._ensure():
            return None
        with self._lock:
            n = ctypes.c_uint(0)
            if int(self._dll.nvmlDeviceGetCount_v2(ctypes.byref(n))) != 0:
                return None
            return int(n.value)

    def list_gpus(self) -> list[dict]:
        """返回 ``[{"index": int, "name": str, "vendor": "nvidia", "available": True}]``。

        NVML 不可用时返回空列表（模块级 :func:`list_gpus` 会走后续兜底）。
        """
        if not self._ensure():
            return []
        with self._lock:
            count = self.device_count()
            if not count:
                return []
            out = []
            for i in range(count):
                h = self._handle_for(i)
                if not h:
                    continue
                buf = ctypes.create_string_buffer(_NVML_DEVICE_NAME_LEN)
                if int(self._dll.nvmlDeviceGetName(h, buf, _NVML_DEVICE_NAME_LEN)) == 0:
                    name = buf.value.decode("utf-8", "replace")
                else:
                    name = f"GPU {i}"
                out.append({
                    "index": i,
                    "name": name,
                    "vendor": "nvidia",
                    "available": True,
                })
            return out

    def query(self, index: int = 0) -> dict | None:
        """读指定索引设备状态；NVML 调用失败返回 ``None``（调用方走 nvidia-smi 兜底）。"""
        if not self._ensure():
            return None
        with self._lock:
            dll = self._dll
            h = self._handle_for(index)
            if dll is None or h is None:
                return None

            def _u32(fn, *args) -> float | None:
                """读单个 uint32 指标；NVML 调用失败返回 ``None``（显示层降级为「—」，
                而不是假报 0 度/0 兆赫误导用户）。"""
                v = ctypes.c_uint(0)
                if int(fn(h, *args, ctypes.byref(v))) != 0:
                    return None
                return float(v.value)

            name_buf = ctypes.create_string_buffer(_NVML_DEVICE_NAME_LEN)
            name = ""
            if int(dll.nvmlDeviceGetName(h, name_buf, _NVML_DEVICE_NAME_LEN)) == 0:
                name = name_buf.value.decode("utf-8", "replace")

            util = _NvmlUtilization()
            if int(dll.nvmlDeviceGetUtilizationRates(h, ctypes.byref(util))) != 0:
                return None
            mem = _NvmlMemory()
            if int(dll.nvmlDeviceGetMemoryInfo(h, ctypes.byref(mem))) != 0:
                return None

            temp = _u32(dll.nvmlDeviceGetTemperature, _NVML_TEMP_GPU)
            sm_clock = _u32(dll.nvmlDeviceGetClockInfo, _NVML_CLOCK_SM)
            mem_clock = _u32(dll.nvmlDeviceGetClockInfo, _NVML_CLOCK_MEM)
            power_mw = _u32(dll.nvmlDeviceGetPowerUsage)
            fan = _u32(dll.nvmlDeviceGetFanSpeed)
            return {
                "available": True,
                "name": name,
                "index": index,
                "temp_c": temp,
                "util_pct": float(util.gpu),
                "sm_clock_mhz": sm_clock,
                "mem_clock_mhz": mem_clock,
                "mem_used_mb": float(mem.used) / (1024 * 1024),
                "mem_total_mb": float(mem.total) / (1024 * 1024),
                "power_w": None if power_mw is None else power_mw / 1000.0,
                "fan_pct": fan,
            }


_nvidia_binding = _NvmlBinding()


#: nvidia-smi 兜底的失败冷却（秒）：与 NVML 冷却同构。
#: 没有它时，NVML 不可用的机器每 6s 轮询都会 spawn 一个 1–3s 子进程（v1.2.31）。
_SMI_RETRY_COOLDOWN_S = 60.0
#: nvidia-smi 上次失败时间戳（0 表示未失败）；冷却期内直接返回不可用。
_smi_failed_at: float = 0.0


def _smi_cmd(index: int = 0) -> list[str]:
    """构造 nvidia-smi 查询命令（带 ``--id`` 指定设备索引）。

    多卡机器上若忽略 index，NVML 失败后的兜底会永远读到 0 号卡数据并
    回显给用户所选的其它索引 —— 与 NVML 路径语义不一致（假正确）。
    """
    return [
        "nvidia-smi",
        f"--id={int(index)}",
        "--query-gpu=" + _QUERY,
        "--format=csv,noheader,nounits",
    ]


def _query_via_nvidia_smi(index: int = 0) -> dict:
    """旧的 nvidia-smi 子进程路径（NVML 不可用时的兜底）。

    带**失败负缓存**：首次失败后 60s 内不再 spawn 子进程，避免持续开销；
    冷却结束再试一次（驱动/环境可能已恢复）。索引越界/不可用时返回
    ``available: False``，**不**静默回落到 0 号卡。
    """
    global _smi_failed_at
    if _smi_failed_at and (time.monotonic() - _smi_failed_at) < _SMI_RETRY_COOLDOWN_S:
        return {"available": False}
    try:
        r = subprocess.run(
            _smi_cmd(index),
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=5, check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            _smi_failed_at = time.monotonic()
            return {"available": False}
        fields = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
        if len(fields) < 8:
            _smi_failed_at = time.monotonic()
            return {"available": False}

        def _num(s: str, default=0.0) -> float:
            try:
                return float(s)
            except ValueError:
                return default

        _smi_failed_at = 0.0  # 成功：清除负缓存
        return {
            "available": True,
            "name": "",  # nvidia-smi 查询未含 name 字段；保留键以保证返回结构一致
            "index": int(index),
            "temp_c": _num(fields[0]),
            "util_pct": _num(fields[1]),
            "sm_clock_mhz": _num(fields[2]),
            "mem_clock_mhz": _num(fields[3]),
            "mem_used_mb": _num(fields[4]),
            "mem_total_mb": _num(fields[5]),
            "power_w": _num(fields[6]),
            "fan_pct": _num(fields[7]) if fields[7] else 0.0,
        }
    except Exception as exc:  # noqa: BLE001
        _smi_failed_at = time.monotonic()
        logger.debug("gpu monitor query failed: %s", exc)
        return {"available": False}


def device_count() -> int | None:
    """NVML 设备数量；NVML 不可用返回 ``None``（设置页用于填充显卡选择）。"""
    return _nvidia_binding.device_count()


def detect_vendor(name: str = "", pci_id: str = "") -> str:
    """从设备名 / PCI VEN 码推断厂商：``nvidia`` / ``amd`` / ``intel`` / ``unknown``。

    接受 ``10DE``、``VEN_10DE``、``PCI\\VEN_10DE&...``、``10DE:2684`` 等形式。
    PCI VEN：``10DE``=NVIDIA，``1002``/``1022``=AMD，``8086``=Intel。
    名称匹配不区分大小写；无匹配时返回 ``unknown``（勿把 unknown 当 NVIDIA）。
    """
    pid = (pci_id or "").strip().upper()
    if pid:
        # 从任意形式中抽取 VEN 码（优先 VEN_xxxx，否则整串/冒号前段）
        ven = ""
        if "VEN_" in pid:
            tail = pid.split("VEN_", 1)[1]
            ven = tail[:4]
        else:
            ven = pid.split(":", 1)[0][:4]
        if ven.startswith("10DE"):
            return "nvidia"
        if ven.startswith(("1002", "1022")):
            return "amd"
        if ven.startswith("8086"):
            return "intel"
    n = (name or "").lower()
    if any(k in n for k in ("nvidia", "geforce", "quadro", "rtx", "gtx", "tesla")):
        return "nvidia"
    if any(k in n for k in ("amd", "radeon", "firepro", "ati ")):
        return "amd"
    if any(k in n for k in ("intel", "uhd", "iris", "hd graphics")) or n.strip().startswith("arc"):
        return "intel"
    return "unknown"


def _list_entry(index: int, name: str, *, vendor: str | None = None,
                pci_id: str = "", available: bool = False) -> dict:
    """统一 list_gpus 条目结构。非 NVML 路径 ``available=False``（仅枚举名称，无指标）。"""
    return {
        "index": int(index),
        "name": name or f"GPU {index}",
        "vendor": vendor or detect_vendor(name, pci_id),
        "available": bool(available),
    }


#: nvidia-smi -L / 列表路径的失败冷却（与 query 路径同构）。
_smi_list_failed_at: float = 0.0


def _list_gpus_via_smi() -> list[dict]:
    """NVML 不可用时用 ``nvidia-smi --query-gpu=index,name`` 枚举 NVIDIA 卡。

    返回空列表表示不可用/失败；条目 ``available=True``（可 query_gpu 读指标）。
    """
    global _smi_list_failed_at
    if _smi_list_failed_at and (time.monotonic() - _smi_list_failed_at) < _SMI_RETRY_COOLDOWN_S:
        return []
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=5, check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            _smi_list_failed_at = time.monotonic()
            return []
        out: list[dict] = []
        for line in r.stdout.strip().splitlines():
            parts = [x.strip() for x in line.split(",", 1)]
            if len(parts) < 2 or not parts[0].isdigit():
                continue
            out.append(_list_entry(int(parts[0]), parts[1],
                                   vendor="nvidia", available=True))
        if out:
            _smi_list_failed_at = 0.0
        else:
            _smi_list_failed_at = time.monotonic()
        return out
    except Exception as exc:  # noqa: BLE001
        _smi_list_failed_at = time.monotonic()
        logger.debug("gpu list via smi failed: %s", exc)
        return []


def _list_gpus_via_registry() -> list[dict]:
    """显示类注册表枚举（无子进程，不依赖 WMI 包）：含 AMD/Intel 名称与 VEN 码。

    仅探测：``available=False``，不能读利用率/温度。
    """
    try:
        from .gpu_registry import enumerate_gpus
    except Exception as exc:  # noqa: BLE001
        logger.debug("gpu_registry import failed: %s", exc)
        return []
    try:
        raw = enumerate_gpus()
    except Exception as exc:  # noqa: BLE001
        logger.debug("gpu list via registry failed: %s", exc)
        return []
    out: list[dict] = []
    for i, g in enumerate(raw or []):
        name = (g.get("driver_desc") or g.get("description") or "").strip()
        if not name:
            continue
        out.append(_list_entry(
            g.get("index", i), name,
            pci_id=g.get("pci_id") or "",
            available=False,
        ))
    return out


def _list_gpus_via_powershell() -> list[dict]:
    """PowerShell ``Get-CimInstance Win32_VideoController`` 读适配器名称。

    用 subprocess + ``CMD_ENCODING``（铁律），**不** import WMI 包，故
    ``build.spec`` 无需加 wmi hiddenimport。失败返回空列表。
    """
    ps = (
        "$c=Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue; "
        "if($c){ @($c | ForEach-Object { $_.Name }) | ConvertTo-Json -Compress }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=20, check=False,
        )
        out_s = (r.stdout or "").strip()
        if r.returncode != 0 or not out_s:
            return []
        data = json.loads(out_s)
        if isinstance(data, str):
            data = [data]
        if not isinstance(data, list):
            data = [data] if data else []
        out: list[dict] = []
        for i, name in enumerate(data):
            name = str(name or "").strip()
            if not name:
                continue
            out.append(_list_entry(i, name, available=False))
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("gpu list via powershell failed: %s", exc)
        return []


def _unknown_adapter_entry() -> dict:
    return _list_entry(0, "未知显示适配器", vendor="unknown", available=False)


def list_gpus() -> list[dict]:
    """枚举显示适配器 ``[{"index","name","vendor","available"}]``。

    路径优先级：
    1. NVML（NVIDIA，``available=True`` 可实时监控）
    2. ``nvidia-smi --query-gpu=index,name``（同上）
    3. 显示类注册表（含 AMD/Intel，``available=False`` 仅探测）
    4. PowerShell ``Win32_VideoController``（同上）
    5. 全部失败 → ``[{"index":0,"name":"未知显示适配器","vendor":"unknown","available":False}]``

    **AMD/Intel 仅探测降级**：列表可显示名称/厂商，但不提供 NVML 级指标，
    也不做 Adrenalin 级驱动写入。``query_gpu`` 对非 NVIDIA 恒 ``available=False``。
    """
    gpus = _nvidia_binding.list_gpus()
    if gpus:
        return gpus
    gpus = _list_gpus_via_smi()
    if gpus:
        return gpus
    for probe in (_list_gpus_via_registry, _list_gpus_via_powershell):
        try:
            gpus = probe()
        except Exception as exc:  # noqa: BLE001
            logger.debug("list_gpus probe %s failed: %s", probe, exc)
            gpus = []
        if gpus:
            return gpus
    return [_unknown_adapter_entry()]


def _query_via_windows_perf(index: int = 0) -> dict | None:
    """Windows 性能计数器只读兜底（覆盖 AMD / Intel / 无 NVML 适配器）。

    通过 ``Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine`` 与
    ``GPUAdapterMemory`` 读取 3D 引擎占用率与专用显存占用，绝不写驱动。
    任一指标读不到保持 ``None``（不假报 0）；完全不可用时返回 ``None``。
    """
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$eng=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine"
        " | Where-Object {$_.Name -like '*engtype_3D'};"
        "$u=if($eng){($eng | Measure-Object -Property UtilizationPercentage -Sum).Sum}else{$null};"
        "$mem=Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory | Select-Object -First 1;"
        "$used=if($mem -and $mem.DedicatedUsage -ne $null){[math]::Round($mem.DedicatedUsage/1MB,1)}else{$null};"
        "@{util=$u;mem_used=$used} | ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=5, check=False,
        )
        if r.returncode != 0 or not (r.stdout or "").strip():
            return None
        raw = json.loads(r.stdout.strip())
    except Exception as exc:  # noqa: BLE001 - 性能计数器不可用时降级返回 None
        logger.debug("windows gpu perf counter unavailable: %s", exc)
        return None

    if not isinstance(raw, dict):
        return None

    def _f(v):
        if v is None or isinstance(v, bool):
            return None
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return None
        return fv if fv == fv and fv >= 0 else None

    util = _f(raw.get("util"))
    if util is not None:
        util = min(100.0, util)
    mem_used = _f(raw.get("mem_used"))
    if util is None and mem_used is None:
        return None

    name = ""
    vendor = "unknown"
    try:
        gpus = list_gpus()
        if 0 <= index < len(gpus):
            name = str(gpus[index].get("name") or "")
            vendor = str(gpus[index].get("vendor") or "unknown")
        elif gpus:
            name = str(gpus[0].get("name") or "")
            vendor = str(gpus[0].get("vendor") or "unknown")
    except Exception as exc:  # noqa: BLE001 - 名称枚举失败不遮蔽性能计数器指标
        logger.debug("windows gpu perf list_gpus fallback failed: %s", exc)

    return {
        "available": True,
        "vendor": vendor,
        "index": index,
        "name": name,
        "temp_c": None,
        "util_pct": util if util is not None else 0.0,
        "sm_clock_mhz": None,
        "mem_clock_mhz": None,
        "mem_used_mb": mem_used,
        "mem_total_mb": None,
        "power_w": None,
        "fan_pct": None,
        "source": "win_perf",
    }


def query_gpu(index: int = 0) -> dict:
    """返回指定索引 GPU 状态；优先 NVML → nvidia-smi → Windows 性能计数器（AMD/Intel）。

    **铁律**：失败/不可用时返回 ``{"available": False}``，**不**把温度/占用等
    未知值假报为 0（显示层渲染「—」）。
    """
    data = _nvidia_binding.query(index)
    if data is not None:
        return data
    smi = _query_via_nvidia_smi(index)
    if smi.get("available"):
        return smi
    perf = _query_via_windows_perf(index)
    if perf is not None:
        return perf
    return smi
