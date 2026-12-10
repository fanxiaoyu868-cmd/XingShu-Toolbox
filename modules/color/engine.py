"""显卡色彩引擎：Windows Gamma Ramp +（可选）AMD ADL 饱和度。

两条路径
--------
1. **Windows Gamma Ramp**（默认，全平台可用）
   通过 ``gdi32.SetDeviceGammaRamp`` 给每个活动显示设备写 256 级 × R/G/B 的查找表。
   亮度 / 对比度 / 伽马 / 数字振动(vibrance) 全部折算进这条曲线，不依赖任何厂商驱动。
   写入前用 ``GetDeviceGammaRamp`` 读回原始曲线并存盘，因此**可完整还原**。

2. **AMD ADL 饱和度**（可选，需要原生桥 DLL）
   AMD 的饱和度是驱动级参数，Win32 没有对应 API，必须经 ADL。外部扩展桥
   自带一个自研桥 ``amd_color_bridge.dll``（导出 ``AdlColor_Initialize`` /
   ``AdlColor_SetSaturation`` / ``AdlColor_GetLastError`` / ``AdlColor_Shutdown``）。

   ⚠ 本仓库**不内置**这个第三方二进制。启用方式：把 DLL 放到
   ``%LOCALAPPDATA%\\烬工具箱\\amd_color_bridge.dll``，或在页面里指定其路径
   （记到配置项 ``color_bridge_dll``）。找不到桥时页面如实显示「不可用」，
   不静默降级成 Gamma Ramp 冒充 ADL 成功。

关于可逆性
----------
Gamma Ramp 是**会话级**状态（注销 / 驱动重载即复位），但本模块仍把原始曲线落盘，
以便用户在同一会话内点「恢复原始色彩」。找不到原始曲线时**不猜默认值**——
``SetDeviceGammaRamp`` 传全 0 会让屏幕全黑，宁可不写。
"""
from __future__ import annotations

import contextlib
from ...core import paths
import base64
import ctypes
import os
import re
import sys
from ctypes import wintypes
from dataclasses import dataclass, field

from ...core.jsonstore import load_json, save_json_safe
from ...core.log import get_logger

logger = get_logger()

#: 显示设备状态位
DISPLAY_DEVICE_ACTIVE = 0x1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x4
DISPLAY_DEVICE_MIRRORING_DRIVER = 0x8

NVIDIA_VENDOR_ID = 0x10DE
AMD_VENDOR_ID = 0x1002
INTEL_VENDOR_ID = 0x8086

VENDOR_NAMES = {
    NVIDIA_VENDOR_ID: "NVIDIA",
    AMD_VENDOR_ID: "AMD",
    INTEL_VENDOR_ID: "Intel",
}

#: 数字振动 / 饱和度取值范围（50 = 原样）
VIBRANCE_MIN = 0
VIBRANCE_MAX = 100

_STATE_DIR = paths.app_data_dir()
_STATE_PATH = os.path.join(_STATE_DIR, "color_original.json")
_BRIDGE_DEFAULT = os.path.join(_STATE_DIR, "amd_color_bridge.dll")

_CHANNEL_KEYS = ("all", "R", "G", "B")


class ColorError(RuntimeError):
    """色彩写入失败（无活动显示、驱动拒绝、桥缺失等）。"""


@dataclass
class ChannelValues:
    brightness: int = 0
    contrast: int = 100
    gamma: int = 100


def _default_channels() -> dict[str, ChannelValues]:
    return {key: ChannelValues() for key in _CHANNEL_KEYS}


@dataclass
class ColorSettings:
    vibrance: int = 50
    channels: dict[str, ChannelValues] = field(default_factory=_default_channels)

    def normalized(self) -> "ColorSettings":
        """把各通道夹到合法区间，避免 UI 传进越界值。"""
        vibrance = max(VIBRANCE_MIN, min(VIBRANCE_MAX, int(self.vibrance)))
        channels: dict[str, ChannelValues] = {}
        for key in _CHANNEL_KEYS:
            src = self.channels.get(key) or ChannelValues()
            channels[key] = ChannelValues(
                brightness=max(-100, min(100, int(src.brightness))),
                contrast=max(1, min(300, int(src.contrast))),
                gamma=max(1, min(300, int(src.gamma))),
            )
        return ColorSettings(vibrance=vibrance, channels=channels)


@dataclass
class DisplayAdapter:
    name: str
    device_id: str
    vendor_id: int | None
    active: bool
    primary: bool
    device_name: str = ""

    @property
    def vendor(self) -> str:
        return VENDOR_NAMES.get(self.vendor_id or 0, "未知")


# ---------------------------------------------------------------- 显示枚举

class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


def parse_vendor_id(device_id: str) -> int | None:
    match = re.search(r"VEN_([0-9A-Fa-f]{4})", device_id or "")
    return int(match.group(1), 16) if match else None


def list_displays() -> list[DisplayAdapter]:
    """枚举显示适配器（跳过镜像驱动）。只读，不起子进程。"""
    if sys.platform != "win32":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_devices = user32.EnumDisplayDevicesW
    enum_devices.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                             ctypes.POINTER(_DISPLAY_DEVICEW), wintypes.DWORD]
    enum_devices.restype = wintypes.BOOL

    adapters: list[DisplayAdapter] = []
    index = 0
    while True:
        info = _DISPLAY_DEVICEW()
        info.cb = ctypes.sizeof(info)
        if not enum_devices(None, index, ctypes.byref(info), 0):
            break
        flags = int(info.StateFlags)
        if not flags & DISPLAY_DEVICE_MIRRORING_DRIVER:
            adapters.append(DisplayAdapter(
                name=info.DeviceString,
                device_id=info.DeviceID,
                vendor_id=parse_vendor_id(info.DeviceID),
                active=bool(flags & DISPLAY_DEVICE_ACTIVE),
                primary=bool(flags & DISPLAY_DEVICE_PRIMARY_DEVICE),
                device_name=info.DeviceName,
            ))
        index += 1
    return adapters


def active_devices() -> list[str]:
    return [a.device_name for a in list_displays() if a.active and a.device_name]


def has_amd_active() -> bool:
    return any(a.active and a.vendor_id == AMD_VENDOR_ID for a in list_displays())


# ---------------------------------------------------------------- Gamma Ramp

def _vibrance_tone_curve(value: float, vibrance: int) -> float:
    """数字振动：正值提饱和（S 曲线），负值降饱和（向 0.5 收缩）。

    这是"近似"而非真正的色彩空间饱和度变换——真正的饱和度只有驱动/GPU 能做。
    之所以还留着，是因为它对**画面观感**（对比与色彩分离度）的改善是可见的，
    且完全走 Gamma Ramp、任何显卡都生效。
    """
    strength = (vibrance - 50) / 50
    if strength >= 0:
        smooth = value * value * (3 - 2 * value)
        return value + smooth * 0.38 * strength - value * 0.38 * strength
    return 0.5 + (value - 0.5) * (1 + 0.28 * strength)


def build_gamma_ramp(settings: ColorSettings) -> tuple[int, ...]:
    """按设置构造 768 项（3×256）Gamma 查找表，值域 0-65535。"""
    settings = settings.normalized()
    common = settings.channels["all"]
    values: list[int] = []
    for key in ("R", "G", "B"):
        channel = settings.channels[key]
        brightness = common.brightness + channel.brightness
        contrast = common.contrast + channel.contrast - 100
        gamma = max(1, common.gamma + channel.gamma - 100)
        for index in range(256):
            value = index / 255
            if gamma != 100 and value > 0:
                value = value ** (gamma / 100)
            if contrast != 100:
                value = (value - 0.5) * (contrast / 100) + 0.5
            if brightness:
                value += brightness / 100
            value = max(0.0, min(1.0, value))
            value = _vibrance_tone_curve(value, settings.vibrance)
            values.append(round(max(0.0, min(1.0, value)) * 65535))
    return tuple(values)


def _gdi():
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    gdi32.CreateDCW.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
    gdi32.SetDeviceGammaRamp.restype = wintypes.BOOL
    gdi32.GetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
    gdi32.GetDeviceGammaRamp.restype = wintypes.BOOL
    return gdi32


def read_original(device: str) -> bytes | None:
    """读取某显示设备当前的原始 Gamma 曲线（1536 字节）。"""
    if sys.platform != "win32":
        return None
    gdi32 = _gdi()
    dc = gdi32.CreateDCW("DISPLAY", device, None, None)
    if not dc:
        return None
    try:
        buf = (ctypes.c_ushort * 768)()
        if not gdi32.GetDeviceGammaRamp(dc, ctypes.byref(buf)):
            return None
        return bytes(buf)
    finally:
        gdi32.DeleteDC(dc)


def _write_ramp(device: str, values: tuple[int, ...]) -> bool:
    gdi32 = _gdi()
    dc = gdi32.CreateDCW("DISPLAY", device, None, None)
    if not dc:
        return False
    try:
        ramp = (ctypes.c_ushort * 768)(*values)
        return bool(gdi32.SetDeviceGammaRamp(dc, ctypes.byref(ramp)))
    finally:
        gdi32.DeleteDC(dc)


# ---------------------------------------------------------------- 状态存取

def _load_state() -> dict:
    data = load_json(_STATE_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_state(data: dict) -> bool:
    os.makedirs(_STATE_DIR, exist_ok=True)
    return save_json_safe(_STATE_PATH, data)


def has_original() -> bool:
    return bool(_load_state().get("devices"))


def snapshot_original() -> dict:
    """把每个活动设备的原始曲线存盘（已存过的不覆盖，保证是"最初"那份）。"""
    data = _load_state()
    devices = data.setdefault("devices", {})
    saved = 0
    for device in active_devices():
        if device in devices:
            continue
        raw = read_original(device)
        if raw:
            devices[device] = base64.b64encode(raw).decode("ascii")
            saved += 1
    if saved:
        _save_state(data)
    return {"saved": saved, "total": len(devices)}


def restore() -> dict:
    """恢复原始色彩曲线。没有快照时**拒绝写入**（不猜默认值）。"""
    data = _load_state()
    devices = data.get("devices") or {}
    if not devices:
        return {"ok": False, "msg": "没有原始色彩快照，无法恢复（本工具不会用默认值硬写，避免把屏幕写黑）"}
    changed, failed = 0, []
    for device, blob in devices.items():
        try:
            raw = base64.b64decode(blob)
        except Exception:  # noqa: BLE001
            failed.append(device)
            continue
        if len(raw) != 1536:
            failed.append(device)
            continue
        values = tuple(int.from_bytes(raw[i:i + 2], "little") for i in range(0, 1536, 2))
        if _write_ramp(device, values):
            changed += 1
        else:
            failed.append(device)
    # AMD 饱和度一并复位（桥可用时才做，失败不影响 Gamma 的结论）
    bridge_note = ""
    if changed and has_amd_active():
        try:
            bridge = AmdBridge()
            if bridge.available():
                bridge.set_saturation(50)
                bridge.close()
                bridge_note = "，AMD 饱和度已复位为 50"
        except Exception as exc:  # noqa: BLE001
            bridge_note = f"（AMD 饱和度复位失败：{exc}）"
    if not changed:
        return {"ok": False, "msg": f"恢复失败：{len(failed)} 个显示设备写入被拒绝"}
    msg = f"已恢复 {changed} 个显示设备的原始色彩{bridge_note}"
    if failed:
        msg += f"；{len(failed)} 个失败：{'、'.join(failed[:3])}"
    return {"ok": changed > 0, "msg": msg, "changed": changed}


# ---------------------------------------------------------------- AMD ADL 桥

# ---------------------------------------------------------------- AMD ADL 桥

#: 桥必须导出的符号。缺任何一个都不该等到 `WinDLL` 之后才炸——那时用户已经点了"应用"。
BRIDGE_REQUIRED_EXPORTS = (
    "AdlColor_Initialize",
    "AdlColor_SetSaturation",
    "AdlColor_GetLastError",
    "AdlColor_Shutdown",
)
#: 可选符号：版本查询。有则做握手，没有（旧桥）也不判不可用。
BRIDGE_VERSION_EXPORT = "AdlColor_GetApiVersion"

_X64_MACHINE = 0x8664


def pe_exports(path: str) -> dict | None:
    """静态解析 PE 文件的命名导出表，返回 ``{"machine", "pe32", "names"}``；解析失败返回 ``None``。

    **只读文件字节，绝不 ``LoadLibrary``**：第三方二进制的 ``DllMain`` 会在校验阶段就执行，
    而我们要的只是"这个文件是不是引擎期望的那个桥"。
    """
    import struct

    try:
        with open(path, "rb") as fh:
            data = fh.read(32 * 1024 * 1024)          # 上限 32MB，防把超大文件整个吞进内存
        if data[:2] != b"MZ":
            return None
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return None
        machine = struct.unpack_from("<H", data, pe + 4)[0]
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        pe32 = magic == 0x20B
        dd = opt + (112 if pe32 else 96)
        exp_rva = struct.unpack_from("<I", data, dd)[0]
        if not exp_rva:
            return {"machine": machine, "pe32": pe32, "names": []}
        secs = []
        base = opt + opt_size
        for i in range(nsec):
            o = base + i * 40
            vsize, vaddr, rawsize, ptr = struct.unpack_from("<IIII", data, o + 8)
            secs.append((vaddr, vsize, ptr, rawsize))

        def r2o(rva: int) -> int:
            for vaddr, vsize, ptr, rawsize in secs:
                if vaddr <= rva < vaddr + max(vsize, rawsize):
                    return ptr + (rva - vaddr)
            raise ValueError(f"RVA {rva:#x} 不在任何节内")

        e = r2o(exp_rva)
        nnames = struct.unpack_from("<I", data, e + 24)[0]
        addr_names = r2o(struct.unpack_from("<I", data, e + 32)[0])
        names = []
        for i in range(nnames):
            o = r2o(struct.unpack_from("<I", data, addr_names + i * 4)[0])
            end = data.index(b"\0", o)
            names.append(data[o:end].decode("ascii", "replace"))
        return {"machine": machine, "pe32": pe32, "names": sorted(names)}
    except Exception:  # noqa: BLE001 - 解析失败就是"不是可校验的 PE"，交由调用方如实报
        return None


def verify_bridge(path: str) -> dict:
    """只读校验桥 DLL 是否是本引擎期望的那个，返回 ``{"ok", "reason", "exports", "has_version"}``。

    替代原先的"文件存在即就绪"：`AmdBridge.available()` 只看文件在不在，页面却写
    「桥已就绪」——用户指错文件（x86 版、改名的无关 DLL）也说就绪，直到真去应用饱和度
    才在 ``WinDLL`` 那步炸。校验前置到这里，任何机器都能做，**不需要 AMD 显卡**。
    """
    if not path or not os.path.isfile(path):
        return {"ok": False, "reason": "未找到文件", "exports": [], "has_version": False}
    info = pe_exports(path)
    if info is None:
        return {"ok": False, "reason": "不是可解析的 PE 文件", "exports": [], "has_version": False}
    if info["machine"] != _X64_MACHINE:
        return {"ok": False,
                "reason": f"架构不是 x64（PE machine=0x{info['machine']:04x}）",
                "exports": info["names"], "has_version": False}
    have = set(info["names"])
    missing = [s for s in BRIDGE_REQUIRED_EXPORTS if s not in have]
    has_version = BRIDGE_VERSION_EXPORT in have
    if missing:
        return {"ok": False,
                "reason": "缺少导出符号：" + "、".join(missing),
                "exports": sorted(have), "has_version": has_version}
    return {"ok": True,
            "reason": "四个必需符号齐备" + ("，含版本查询符号" if has_version
                                          else "，但无版本查询符号（旧桥，不做握手）"),
            "exports": sorted(have), "has_version": has_version}


class AmdBridge:
    """可选的原生 ADL 桥封装。

    可选的原生 ADL 桥封装（导出 ``AdlColor_*`` 四个符号，本仓库
    不内置。查找顺序：显式路径 → 配置项 ``color_bridge_dll`` → ``%LOCALAPPDATA%``
    下的默认位置。找不到就 ``available() is False``，调用方如实显示不可用。

    ``check()`` 是**静态**校验（只读文件头与导出表，不 ``LoadLibrary``）：
    文件存在 ≠ 桥可用，指错文件也必须当场说清楚。
    """

    def __init__(self, dll_path: str | None = None):
        self.dll_path = dll_path or self._resolve_path()
        self._dll = None
        self.api_version: int | None = None

    def check(self) -> dict:
        return verify_bridge(self.dll_path)

    @staticmethod
    def _resolve_path() -> str:
        explicit = os.environ.get("JIN_COLOR_BRIDGE", "")
        if explicit and os.path.isfile(explicit):
            return explicit
        try:
            from ...core.config import get as cfg_get

            configured = cfg_get("color_bridge_dll", "") or ""
            if configured and os.path.isfile(configured):
                return configured
        except Exception as exc:  # noqa: BLE001
            logger.debug("read color_bridge_dll config failed: %s", exc)
        return _BRIDGE_DEFAULT

    def available(self) -> bool:
        return bool(self.dll_path) and os.path.isfile(self.dll_path)

    def _load(self):
        if self._dll is not None:
            return self._dll
        if not self.available():
            raise ColorError(f"AMD ADL 桥不可用：{self.dll_path}")
        # 先静态校验再加载：文件在但符号不对时，给出"缺哪个符号"而不是 WinDLL 的一句
        # OSError（用户看到"加载失败"是没法自查的）。
        pre = self.check()
        if not pre["ok"]:
            raise ColorError(f"桥文件不合规（{pre['reason']}）：{self.dll_path}")
        try:
            dll = ctypes.WinDLL(self.dll_path)
        except OSError as exc:
            raise ColorError(f"加载 AMD ADL 桥失败：{exc}") from exc
        dll.AdlColor_Initialize.argtypes = []
        dll.AdlColor_Initialize.restype = ctypes.c_int
        dll.AdlColor_SetSaturation.argtypes = [ctypes.c_int]
        dll.AdlColor_SetSaturation.restype = ctypes.c_int
        dll.AdlColor_GetLastError.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
        dll.AdlColor_GetLastError.restype = ctypes.c_int
        dll.AdlColor_Shutdown.argtypes = []
        dll.AdlColor_Shutdown.restype = None
        self._dll = dll
        if dll.AdlColor_Initialize() != 0:
            self._dll = None
            raise ColorError(self._last_error(dll) or "AMD ADL 桥初始化失败")
        self._handshake(dll)
        return dll

    def _handshake(self, dll) -> None:
        """版本握手：问桥要 API 版本，问不动就当不兼容，不带病去写驱动参数。

        刻意**不**对版本号数值设门槛：我们没有 AMD 机器可确立"期望版本"是多少，
        凭空写一个 `if v != 1` 是编造契约。这里只保证两件事——
        ① 该符号可调用且不报错；② 版本号被记进 ``self.api_version`` 供页面/日志展示。
        负数按失败处理，依据是**同一个桥**的 ``SetSaturation`` 用 ``< 0`` 表示错误
        （见 :meth:`set_saturation`），这是从现有约定推断的，不是官方文档。
        """
        try:
            get_ver = getattr(dll, BRIDGE_VERSION_EXPORT)
        except AttributeError:
            get_ver = None
        if get_ver is None:
            self.api_version = None          # 旧桥没这个符号：可用，但不做握手
            return
        try:
            get_ver.argtypes = []
            get_ver.restype = ctypes.c_int
            version = int(get_ver())
        except Exception as exc:  # noqa: BLE001 - 符号存在却调不动，同样是不兼容
            self._dll = None
            raise ColorError(f"AMD ADL 桥版本握手失败：{exc}") from exc
        if version < 0:
            self._dll = None
            raise ColorError(self._last_error(dll) or "AMD ADL 桥版本握手失败")
        self.api_version = version
        logger.info("AMD ADL 桥 API 版本：%s", version)

    @staticmethod
    def _last_error(dll) -> str:
        try:
            buf = ctypes.create_unicode_buffer(512)
            dll.AdlColor_GetLastError(buf, len(buf))
            return buf.value or ""
        except Exception:  # noqa: BLE001
            return ""

    def set_saturation(self, value: int) -> int:
        if not VIBRANCE_MIN <= value <= VIBRANCE_MAX:
            raise ValueError("饱和度必须在 0-100 之间")
        dll = self._load()
        changed = int(dll.AdlColor_SetSaturation(int(value)))
        if changed < 0:
            raise ColorError(self._last_error(dll) or "AMD ADL 设置饱和度失败")
        return changed

    def close(self) -> None:
        if self._dll is not None:
            with contextlib.suppress(Exception):
                self._dll.AdlColor_Shutdown()
            self._dll = None


# ---------------------------------------------------------------- 高层入口

def status() -> dict:
    """当前色彩环境摘要（只读，供面板显示）。"""
    displays = list_displays()
    active = [d for d in displays if d.active]
    bridge = AmdBridge()
    return {
        "displays": displays,
        "active": len(active),
        "amd_active": any(d.vendor_id == AMD_VENDOR_ID for d in active),
        "bridge_path": bridge.dll_path,
        "bridge_available": bridge.available(),
        # 静态校验（只读文件头，不 LoadLibrary、不初始化 ADL）：状态刷新必须是纯读，
        # 否则会为了显示一行状态就去调用第三方二进制的 DllMain。
        "bridge_check": bridge.check(),
        "has_original": has_original(),
    }


def apply(settings: ColorSettings, *, use_adl: bool = False) -> dict:
    """应用色彩设置。

    ``use_adl=True`` 时额外调用 AMD 饱和度；此时若桥不可用会**如实失败**，
    不会退回 Gamma Ramp 冒充成功。
    """
    if sys.platform != "win32":
        return {"ok": False, "msg": "色彩调节仅在 Windows 上可用"}
    devices = active_devices()
    if not devices:
        return {"ok": False, "msg": "没有检测到活动的显示设备"}

    settings = settings.normalized()
    snapshot_original()  # 首次写入前留一份"最初"的曲线

    # 只改**磁盘上确认已有原始曲线**的设备。`read_original()` 取不到（驱动拒绝
    # GetDeviceGammaRamp）或 `_save_state()` 落盘失败时，快照里不会有它，而
    # `restore()` 对没有快照的设备是明确拒写的 ⇒ 此刻改完就再也恢复不回来。
    # 与 ISS-047 同族（`restore()` 的这条规矩原先只写在恢复侧，没写在应用侧）。
    known = set((_load_state().get("devices") or {}).keys())
    no_backup = [d for d in devices if d not in known]

    changed, failed = 0, []
    values = build_gamma_ramp(settings)
    for device in devices:
        if device in no_backup:
            continue
        if _write_ramp(device, values):
            changed += 1
        else:
            failed.append(device)

    notes = []
    if no_backup:
        notes.append(f"{len(no_backup)} 个设备取不到原始曲线，已拒绝改动（没有恢复依据）")
    if failed:
        notes.append(f"{len(failed)} 个显示设备拒绝写入（可能被驱动或 HDR 模式接管）")

    if use_adl:
        if not has_amd_active():
            notes.append("当前没有活动的 AMD 显示适配器，已跳过 ADL 饱和度")
        else:
            bridge = AmdBridge()
            if not bridge.available():
                return {
                    "ok": False,
                    "msg": "AMD ADL 桥不可用，饱和度未生效（Gamma Ramp 部分已写入）："
                           f"{bridge.dll_path}",
                    "changed": changed,
                }
            try:
                bridge.set_saturation(settings.vibrance)
                notes.append(f"AMD ADL 饱和度已设为 {settings.vibrance}")
            except ColorError as exc:
                return {"ok": False, "msg": f"AMD ADL 饱和度设置失败：{exc}", "changed": changed}
            finally:
                bridge.close()

    if not changed:
        return {"ok": False,
                "msg": "；".join(notes) if notes else "所有显示设备都拒绝写入 Gamma Ramp",
                "changed": 0}
    msg = f"已应用到 {changed} 个显示设备"
    if notes:
        msg += "；" + "；".join(notes)
    return {"ok": True, "msg": msg, "changed": changed}


def apply_amd_saturation(value: int) -> dict:
    """单独设置 AMD 饱和度（不动 Gamma Ramp）。"""
    if not has_amd_active():
        return {"ok": False, "msg": "当前没有活动的 AMD 显示适配器"}
    bridge = AmdBridge()
    if not bridge.available():
        return {"ok": False, "msg": f"AMD ADL 桥不可用：{bridge.dll_path}"}
    try:
        bridge.set_saturation(value)
    except ColorError as exc:
        return {"ok": False, "msg": str(exc)}
    finally:
        bridge.close()
    return {"ok": True, "msg": f"AMD 饱和度已设为 {value}"}
