"""电源计划防漂移锁：powrprof.dll 快照 + 后台周期重应用。

原理：启用锁定后，把当前活动电源计划的全部 AC/DC 设置值快照下来（排除屏幕
亮度等动态项），后台每隔 N 秒重应用一次快照，并确保该计划始终是活动计划。
当 Windows 或第三方软件重置 / 漂移了电源参数（OEM 工具、显卡驱动恢复、系统
还原默认电源方案等）时，锁定会静默纠正回去。

clean-room 移植 MoBai ``PowerPolicyNative``（GPL-3.0）概念：仅使用公开的
powrprof.dll API 与枚举方式，不复制其源码。

公开函数：
- ``get_active_scheme()``            当前活动电源计划 GUID
- ``snapshot_scheme(guid)``          快照计划全部可读 AC/DC（排除屏幕亮度）
- ``apply_snapshot(guid, snap)``     只纠正发生漂移的值，返回纠正项数
- ``PowerLockEngine``                后台周期复核引擎（QTimer）
- ``load/save_lock_state()``         锁定状态持久化（%LOCALAPPDATA%\\烬工具箱\\power_lock.json）
"""
from __future__ import annotations

import ctypes
import json
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ...core.admin import is_admin
from ...core.jsonstore import save_json_safe
from ...core.log import get_logger
from ...core.paths import app_data_path
from .powercfg import record_status

logger = get_logger()

_powrprof = ctypes.windll.powrprof
_kernel32 = ctypes.windll.kernel32

ERROR_SUCCESS = 0
ERROR_MORE_DATA = 234
ERROR_NO_MORE_ITEMS = 259

ACCESS_SUBGROUP = 17
ACCESS_INDIVIDUAL_SETTING = 18

# 屏幕亮度（动态项，锁定跳过，避免锁死后无法调节亮度）。
SUB_VIDEO = "7516b95f-f776-4464-8c53-06167f40cc99"
SET_DISPLAY_BRIGHTNESS = "adc0f17b-55f6-4d5e-9803-2c11f8677903"

# 处理器最高频率（处理器子组下的独立设置；0 = 不限制，1000–7000 MHz）。
SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
SET_MAX_FREQ = "75b0ae3f-bce0-45a7-8c89-c9611c25e100"

LOCK_SETTINGS_PATH = Path(app_data_path("power_lock.json"))


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_parse(text: str) -> _GUID:
    t = (text or "").strip().strip("{}")
    g = _GUID()
    g.Data1 = int(t[0:8], 16)
    g.Data2 = int(t[9:13], 16)
    g.Data3 = int(t[14:18], 16)
    d4 = bytes.fromhex(t[19:23] + t[24:36])
    for i in range(8):
        g.Data4[i] = d4[i]
    return g


def _guid_string(g: _GUID) -> str:
    return (
        f"{g.Data1:08x}-{g.Data2:04x}-{g.Data3:04x}-"
        f"{bytes(g.Data4[:2]).hex()}-{bytes(g.Data4[2:]).hex()}"
    )


# 规范 Win32 签名（避免 64 位指针截断）。
_powrprof.PowerGetActiveScheme.restype = wintypes.DWORD
_powrprof.PowerGetActiveScheme.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_powrprof.PowerSetActiveScheme.restype = wintypes.DWORD
_powrprof.PowerSetActiveScheme.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_powrprof.PowerEnumerate.restype = wintypes.DWORD
_powrprof.PowerEnumerate.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
]
_powrprof.PowerReadACValueIndex.restype = wintypes.DWORD
_powrprof.PowerReadACValueIndex.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD),
]
_powrprof.PowerReadDCValueIndex.restype = wintypes.DWORD
_powrprof.PowerReadDCValueIndex.argtypes = _powrprof.PowerReadACValueIndex.argtypes
_powrprof.PowerWriteACValueIndex.restype = wintypes.DWORD
_powrprof.PowerWriteACValueIndex.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
]
_powrprof.PowerWriteDCValueIndex.restype = wintypes.DWORD
_powrprof.PowerWriteDCValueIndex.argtypes = _powrprof.PowerWriteACValueIndex.argtypes
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]


def _raise(err: int, message: str) -> None:
    raise OSError(err, f"{message}（错误 {err}）")


def get_active_scheme() -> str:
    """返回当前活动电源计划的 GUID 字符串。"""
    ptr = ctypes.c_void_p()
    err = _powrprof.PowerGetActiveScheme(None, ctypes.byref(ptr))
    if err != ERROR_SUCCESS or not ptr.value:
        _raise(err or ERROR_MORE_DATA, "无法读取当前电源计划")
    try:
        g = _GUID.from_buffer_copy(ctypes.string_at(ptr.value, ctypes.sizeof(_GUID)))
        return _guid_string(g)
    finally:
        _kernel32.LocalFree(ptr.value)


def _enumerate_guids(scheme: str, subgroup: str | None, access: int) -> list[str]:
    """枚举 scheme 下的子组（subgroup=None）或子组下的设置。"""
    scheme_g = _guid_parse(scheme)
    sub_g = _guid_parse(subgroup) if subgroup else None
    out: list[str] = []
    index = 0
    while True:
        size = wintypes.DWORD(16)
        buf = ctypes.create_string_buffer(16)
        err = _powrprof.PowerEnumerate(
            None,
            ctypes.byref(scheme_g),
            ctypes.byref(sub_g) if sub_g else None,
            access,
            index,
            buf,
            ctypes.byref(size),
        )
        if err == ERROR_NO_MORE_ITEMS:
            break
        if err != ERROR_SUCCESS:
            _raise(err, "枚举电源设置失败")
        out.append(_guid_string(_GUID.from_buffer_copy(buf)))
        index += 1
    return out


def snapshot_scheme(guid: str) -> dict:
    """快照指定计划全部可读 AC/DC 值（排除屏幕亮度）。

    返回 ``{"<subgroup>|<setting>": {"ac": int, "dc": int}}``，某端不可读则不包含该键。
    """
    snapshot: dict = {}
    scheme_g = _guid_parse(guid)
    for subgroup in _enumerate_guids(guid, None, ACCESS_SUBGROUP):
        for setting in _enumerate_guids(guid, subgroup, ACCESS_INDIVIDUAL_SETTING):
            if subgroup.lower() == SUB_VIDEO and setting.lower() == SET_DISPLAY_BRIGHTNESS:
                continue
            sg, st = _guid_parse(subgroup), _guid_parse(setting)
            ac, dc = wintypes.DWORD(), wintypes.DWORD()
            err_ac = _powrprof.PowerReadACValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(ac))
            err_dc = _powrprof.PowerReadDCValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(dc))
            entry: dict = {}
            if err_ac == ERROR_SUCCESS:
                entry["ac"] = int(ac.value)
            if err_dc == ERROR_SUCCESS:
                entry["dc"] = int(dc.value)
            if entry:
                snapshot[f"{subgroup}|{setting}"] = entry
    return snapshot


def apply_snapshot(guid: str, snapshot: dict) -> int:
    """把快照写回指定计划：只纠正发生漂移的值，写后激活生效。

    返回纠正的项数；无漂移返回 0（不产生任何写操作）。
    """
    if not snapshot:
        return 0
    if not is_admin():
        raise PermissionError("电源计划写入需要管理员权限")
    scheme_g = _guid_parse(guid)
    changed = 0
    for key, entry in snapshot.items():
        subgroup, setting = key.split("|", 1)
        sg, st = _guid_parse(subgroup), _guid_parse(setting)
        cur: dict = {}
        if "ac" in entry:
            v = wintypes.DWORD()
            if _powrprof.PowerReadACValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(v)
            ) == ERROR_SUCCESS:
                cur["ac"] = int(v.value)
        if "dc" in entry:
            v = wintypes.DWORD()
            if _powrprof.PowerReadDCValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(v)
            ) == ERROR_SUCCESS:
                cur["dc"] = int(v.value)
        if "ac" in entry and cur.get("ac") != entry["ac"]:
            err = _powrprof.PowerWriteACValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), entry["ac"])
            if err != ERROR_SUCCESS:
                _raise(err, "写入电源计划 AC 值失败（需管理员权限）")
            changed += 1
        if "dc" in entry and cur.get("dc") != entry["dc"]:
            err = _powrprof.PowerWriteDCValueIndex(
                None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), entry["dc"])
            if err != ERROR_SUCCESS:
                _raise(err, "写入电源计划 DC 值失败（需管理员权限）")
            changed += 1
    if changed:
        err = _powrprof.PowerSetActiveScheme(None, ctypes.byref(scheme_g))
        if err != ERROR_SUCCESS:
            _raise(err, "重应用后激活电源计划失败")
    return changed


def _set_active(guid: str) -> None:
    err = _powrprof.PowerSetActiveScheme(None, ctypes.byref(_guid_parse(guid)))
    if err != ERROR_SUCCESS:
        _raise(err, "切换活动电源计划失败")


# ---------------------------------------------------------------------------
# 处理器最高频率（独立读写，0 = 不限制）
# ---------------------------------------------------------------------------

def read_value_index_native(guid: str, subgroup: str, setting: str, acdc: str = "AC") -> int | None:
    """用 powrprof.dll 原生只读某个电源子项索引，失败返回 None。"""
    try:
        scheme_g = _guid_parse(guid)
        sg, st = _guid_parse(subgroup), _guid_parse(setting)
        fn = _powrprof.PowerReadACValueIndex if acdc.upper() == "AC" else _powrprof.PowerReadDCValueIndex
        v = wintypes.DWORD()
        if fn(None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(v)) == ERROR_SUCCESS:
            return int(v.value)
    except Exception as exc:  # noqa: BLE001
        logger.debug("read_value_index_native(%s) failed: %s", setting, exc)
    return None


def write_value_index_native(guid: str, subgroup: str, setting: str, acdc: str, value: int) -> bool:
    """用 powrprof.dll 原生直接写入电源子项索引（免去拉起 powercfg 子进程）。"""
    try:
        scheme_g = _guid_parse(guid)
        sg, st = _guid_parse(subgroup), _guid_parse(setting)
        fn = _powrprof.PowerWriteACValueIndex if acdc.upper() == "AC" else _powrprof.PowerWriteDCValueIndex
        err = fn(None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), int(value))
        return err == ERROR_SUCCESS
    except Exception as exc:  # noqa: BLE001
        logger.debug("write_value_index_native(%s) failed: %s", setting, exc)
        return False


def read_max_frequency(guid: str) -> dict:
    """读取当前电源计划处理器最高频率 AC/DC 值（MHz；0 表示不限制）。"""
    scheme_g = _guid_parse(guid)
    sg, st = _guid_parse(SUB_PROCESSOR), _guid_parse(SET_MAX_FREQ)
    out: dict = {}
    for key, fn in (("ac", _powrprof.PowerReadACValueIndex), ("dc", _powrprof.PowerReadDCValueIndex)):
        v = wintypes.DWORD()
        if fn(None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), ctypes.byref(v)) == ERROR_SUCCESS:
            out[key] = int(v.value)
    return out


def set_max_frequency(guid: str, ac: int, dc: int) -> dict:
    """写入处理器最高频率并回读校验，然后激活生效。返回回读结果。"""
    scheme_g = _guid_parse(guid)
    sg, st = _guid_parse(SUB_PROCESSOR), _guid_parse(SET_MAX_FREQ)
    for acdc, val in (("AC", ac), ("DC", dc)):
        fn = _powrprof.PowerWriteACValueIndex if acdc == "AC" else _powrprof.PowerWriteDCValueIndex
        err = fn(None, ctypes.byref(scheme_g), ctypes.byref(sg), ctypes.byref(st), int(val))
        if err != ERROR_SUCCESS:
            _raise(err, f"写入{acdc}处理器最高频率失败")
    cur = read_max_frequency(guid)
    for acdc, val in (("AC", ac), ("DC", dc)):
        if cur.get(acdc.lower()) != int(val):
            _raise(ERROR_MORE_DATA, f"{acdc} 处理器最高频率回读校验失败：期望 {val}，实际 {cur.get(acdc.lower())}")
    err = _powrprof.PowerSetActiveScheme(None, ctypes.byref(scheme_g))
    if err != ERROR_SUCCESS:
        _raise(err, "应用后激活电源计划失败")
    return cur


# ---------------------------------------------------------------------------
# 后台复核引擎
# ---------------------------------------------------------------------------

class PowerLockEngine(QObject):
    """电源防漂移引擎：周期复核并纠正漂移。必须持有强引用。

    周期复核在后台线程执行（v1.2.29）：powrprof 枚举/写回可能耗时数秒，
    放在 Qt 主线程 QTimer 里会周期性卡 UI。``status_changed`` 仍从主线程发射。
    """

    status_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scheme_guid: str | None = None
        self._snapshot: dict = {}
        self._interval_ms = 10000
        self._busy = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._verify)

    @property
    def is_running(self) -> bool:
        return self._timer.isActive()

    def start(self, guid: str, snapshot: dict, interval_ms: int = 10000) -> None:
        # 空 GUID 直接拒绝：否则计时器激活、is_running=True 但 _verify 因
        # `not self._scheme_guid` 提前返回，出现「UI 显示已开启、实际空转」。
        if not guid:
            self.status_changed.emit("电源计划 GUID 无效，防漂移锁未开启")
            return
        self._scheme_guid = guid
        self._snapshot = snapshot or {}
        self.set_interval(interval_ms)
        if not self._timer.isActive():
            self._timer.start(self._interval_ms)
        self._verify()
        self.status_changed.emit(
            f"电源防漂移锁已开启（{len(self._snapshot)} 项设置 · 每 {self._interval_ms // 1000} 秒复核）")

    def stop(self) -> None:
        if not self._timer.isActive():
            return
        self._timer.stop()
        self.status_changed.emit("电源防漂移锁已关闭")

    def set_interval(self, interval_ms: int) -> None:
        self._interval_ms = max(5000, min(60000, int(interval_ms)))
        if self._timer.isActive():
            self._timer.start(self._interval_ms)

    def _verify(self) -> None:
        """后台线程执行 powrprof 读写；主线程只收结果并发射 status_changed。"""
        if not self._scheme_guid or self._busy:
            return
        self._busy = True
        guid = self._scheme_guid
        snap = dict(self._snapshot)

        def work():
            switched = 0
            active = get_active_scheme()
            if active and active.lower() != guid.lower():
                # 这是**第二条**改激活方案的路（powrprof，不走 powercfg.set_active），
                # 所以原值记录必须在这里也点一次，否则锁频页改的方案仍然不可恢复。
                # 与 set_active 同一口径：**备份写不进就不切换**（E1）；
                # 只是"读不到当前方案"时照常切换（不拿回归换一个本来就没有的能力）。
                _orig, _wf = record_status()
                if _wf:
                    logger.error(
                        "已读到改动前方案 %s 但备份写入失败 ⇒ 本次不切换活动方案（E1）",
                        _orig)
                else:
                    _set_active(guid)
                    switched = 1
            changed = apply_snapshot(guid, snap)
            return changed, switched

        def on_done(result) -> None:
            self._busy = False
            changed, switched = result
            if changed or switched:
                logger.info("power lock corrected %d items, plan switched %d", changed, switched)
                self.status_changed.emit(
                    f"电源锁定已纠正 {changed} 项设置" + ("，切回锁定计划" if switched else "")
                )

        def on_err(_tb: str) -> None:
            self._busy = False
            logger.warning("power lock verify task failed")
            # 必须上抛到 UI：锁定显示"已开启"但纠正任务失败，意味着设置正在被
            # 系统漂移（常见原因是非管理员 / 权限被组策略限制），静默会让用户
            # 误以为防护生效（v1.2.31 修复）。
            self.status_changed.emit(
                "电源锁定纠正失败（可能缺少管理员权限），设置可能被系统改回"
            )

        from ...core.taskrun import run_task

        run_task(work, on_done, on_err=on_err)


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------

def load_lock_state() -> dict:
    try:
        if LOCK_SETTINGS_PATH.exists():
            data = json.loads(LOCK_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception as exc:  # noqa: BLE001 - 损坏时回退
        logger.warning("load power lock state failed: %s", exc)
    return {"enabled": False, "scheme_guid": "", "snapshot": {}, "interval_ms": 10000}


def save_lock_state(state: dict) -> None:
    save_json_safe(str(LOCK_SETTINGS_PATH), state, logger=logger)
