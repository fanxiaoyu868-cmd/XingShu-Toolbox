"""外设调优：键鼠响应 · 输入延迟 · 辅助功能热键。

参考 YuqiEngine（宇奇引擎）功能矩阵「外设调优」模块实现思路，clean-room
按烬工具箱的 TweakDef 模式重写。按用户约定只吸收「基础功能」：

* 吸收：注册表级键鼠/触控设置、USB 数据队列、原始输入缓冲、
  粘滞键/筛选键/切换键热键禁用（SPI API，无需管理员）。
* 排除：设备管理器级操作（禁用 System Timer / UMBus / Composite Bus /
  HPET，Extreme 风险，可能导致系统不稳定）、USB 选择性挂起
  （属电源策略，用户明确暂不启用）。

全部改动可逆（注册表项经 tweaks 引擎备份；SPI 项经本模块快照文件备份）。

**v1.2.51+ 迁移到 F2 事务层**（ISS-041 存量）：本文件 5 个写入站点（`_hkcu_string` /
`_hkcu_dword` / `_hklm_dword_elevated` / `_restore_all` / `_usb_queue_apply`）原先逐项
手写 `ok &= write_value(...)` 并硬编码 `"msg": "已应用"`，多值站点（鼠标精度 3 值、
键盘响应 2 值、触控反馈 2 值、USB 数据队列 2 值）中途失败时**已写的值留在系统里不回滚**，
界面却显示"操作失败"，用户无从判断系统动没动。现统一走
`modules/tweaks/rt/_common` 的 `run_txn_apply` / `run_txn_restore`（模板同
`modules/tweaks/rt/_game.py`）：备份 → 写 → 读回比对 → 失败逆序回滚 + 保留备份 →
落一条审计。备份仍用既有 `backup_value` 落盘，**未另建第二套备份**。

函数名与签名全部保留，别名与 tweak id **一字未改**——用户磁盘上已有的备份按
`(tweak_id, 别名)` 索引，改名等于让恢复路径失效。SPI 热键三项走本模块快照文件
（非注册表），不在本次范围内。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes

from ...core.log import get_logger
from ...core.paths import app_data_path
from ...core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, read_value
from ...core.tweaks_kit import TweakDef, run_elevated_if_needed
from ...core.verify_probe import attach_verify, verify_reg_entries
from ..tweaks.rt._common import aliases_of, run_txn_apply, run_txn_restore

HKLM = HKEY_LOCAL_MACHINE

logger = get_logger()

_SPI_BACKUP_PATH = app_data_path("peripheral_spi_backup.json")

# --- 通用注册表辅助 -------------------------------------------------------


def _hkcu_string(tweak_id: str, aliases: list[str], subkey: str,
                 pairs: list[tuple[str, str]]) -> dict:
    """写入一组 REG_SZ 字符串值（Control Panel 键的典型存储类型）。"""
    entries = [(alias, HKEY_CURRENT_USER, subkey, name, val)
               for alias, (name, val) in zip(aliases, pairs)]
    return run_txn_apply("peripheral", tweak_id, entries, success_msg="已应用")


def _hkcu_dword(tweak_id: str, aliases: list[str], subkey: str,
                pairs: list[tuple[str, int]]) -> dict:
    entries = [(alias, HKEY_CURRENT_USER, subkey, name, val)
               for alias, (name, val) in zip(aliases, pairs)]
    return run_txn_apply("peripheral", tweak_id, entries, success_msg="已应用")


def _restore_all(tweak_id: str, aliases: list[str]) -> dict:
    return run_txn_restore("peripheral", tweak_id, aliases, success_msg="已恢复")


# --- 禁用 Win 键误触 ------------------------------------------------------
def _win_mistouch_read() -> dict:
    return verify_reg_entries([(HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer", "NoWinKeys", 1)])


def _win_mistouch_apply() -> dict:
    return _hkcu_dword("per_win_mistouch", ["e1"],
                       r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
                       [("NoWinKeys", 1)])


def _win_mistouch_restore() -> dict:
    return _restore_all("per_win_mistouch", ["e1"])


# --- 提升鼠标精度（统一入口 + Win32 SPI_SETMOUSE 即时生效与实时核验） ---------
_SPI_GETMOUSE = 0x0003
_SPI_SETMOUSE = 0x0004


def _spi_get_mouse_params() -> tuple[int, int, int] | None:
    """读取当前系统实时鼠标加速参数 ``(threshold1, threshold2, speed)``。"""
    try:
        arr = (ctypes.c_int * 3)()
        if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETMOUSE, 0, arr, 0):
            return int(arr[0]), int(arr[1]), int(arr[2])
    except Exception as exc:  # noqa: BLE001
        logger.debug("_spi_get_mouse_params failed: %s", exc)
    return None


def _spi_set_mouse_params(t1: int, t2: int, speed: int) -> bool:
    """立即通知 Windows 桌面更新指针加速曲线（免注销即时生效）。"""
    try:
        arr = (ctypes.c_int * 3)(int(t1), int(t2), int(speed))
        return bool(ctypes.windll.user32.SystemParametersInfoW(
            _SPI_SETMOUSE, 0, arr, 0x01 | 0x02))
    except Exception:
        return False


_MOUSE_PRECISION_ENTRIES = [
    ("e1", HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseSpeed", "0"),
    ("e2", HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseThreshold1", "0"),
    ("e3", HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseThreshold2", "0"),
    ("e4", HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseEnhancePointerPrecision", "0"),
]


def _mouse_precision_read() -> dict:
    def _probe():
        live = _spi_get_mouse_params()
        if live is None:
            return None, "SPI_GETMOUSE 读取失败"
        return (live == (0, 0, 0)), f"Win32 SPI_GETMOUSE 实时值={live}（期望 (0, 0, 0)）"

    return verify_reg_entries(_MOUSE_PRECISION_ENTRIES, runtime_probe=_probe)


def _mouse_precision_apply() -> dict:
    # MouseSpeed/Threshold1/Threshold2/MouseEnhancePointerPrecision 全置 0 + SPI_SETMOUSE 立即生效。
    res = _hkcu_string("per_mouse_precision", ["e1", "e2", "e3", "e4"],
                       r"Control Panel\Mouse",
                       [("MouseSpeed", "0"), ("MouseThreshold1", "0"),
                        ("MouseThreshold2", "0"), ("MouseEnhancePointerPrecision", "0")])
    if res.get("ok") and _spi_set_mouse_params(0, 0, 0):
        res["msg"] = f"{res['msg']}（已调用 SPI_SETMOUSE 实时生效）"
    return res


def _mouse_precision_restore() -> dict:
    res = _restore_all("per_mouse_precision", ["e1", "e2", "e3", "e4"])
    if res.get("ok"):
        t1 = int(read_value(HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseThreshold1", "6") or 6)
        t2 = int(read_value(HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseThreshold2", "10") or 10)
        spd = int(read_value(HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseSpeed", "1") or 1)
        _spi_set_mouse_params(t1, t2, spd)
    return res


# --- 优化键盘响应 ---------------------------------------------------------
def _keyboard_response_read() -> dict:
    return verify_reg_entries([
        (HKEY_CURRENT_USER, r"Control Panel\Keyboard", "KeyboardDelay", "0"),
        (HKEY_CURRENT_USER, r"Control Panel\Keyboard", "KeyboardSpeed", "31"),
    ])


def _keyboard_response_apply() -> dict:
    return _hkcu_string("per_keyboard_response", ["e1", "e2"],
                        r"Control Panel\Keyboard",
                        [("KeyboardDelay", "0"), ("KeyboardSpeed", "31")])


def _keyboard_response_restore() -> dict:
    return _restore_all("per_keyboard_response", ["e1", "e2"])


# --- 禁用鼠标指针轨迹 -----------------------------------------------------
def _pointer_trails_read() -> dict:
    return verify_reg_entries([(HKEY_CURRENT_USER, r"Control Panel\Mouse", "MouseTrails", "0")])


def _pointer_trails_apply() -> dict:
    return _hkcu_string("per_pointer_trails", ["e1"], r"Control Panel\Mouse", [("MouseTrails", "0")])


def _pointer_trails_restore() -> dict:
    return _restore_all("per_pointer_trails", ["e1"])


# --- 禁用自动跳转到默认按钮 ------------------------------------------------
def _snap_to_read() -> dict:
    return verify_reg_entries([(HKEY_CURRENT_USER, r"Control Panel\Mouse", "SnapToDefaultButton", "0")])


def _snap_to_apply() -> dict:
    return _hkcu_string("per_snap_to", ["e1"], r"Control Panel\Mouse",
                        [("SnapToDefaultButton", "0")])


def _snap_to_restore() -> dict:
    return _restore_all("per_snap_to", ["e1"])


# --- 禁用触控反馈 ---------------------------------------------------------
def _touch_feedback_read() -> dict:
    return verify_reg_entries([
        (HKEY_CURRENT_USER, r"Control Panel\Cursors", "ContactVisualization", 0),
        (HKEY_CURRENT_USER, r"Control Panel\Cursors", "GestureVisualization", 0),
    ])


def _touch_feedback_apply() -> dict:
    return _hkcu_dword("per_touch_feedback", ["e1", "e2"], r"Control Panel\Cursors",
                       [("ContactVisualization", 0), ("GestureVisualization", 0)])


def _touch_feedback_restore() -> dict:
    return _restore_all("per_touch_feedback", ["e1", "e2"])


# --- 禁用手写笔反馈 -------------------------------------------------------
def _pen_feedback_read() -> dict:
    return verify_reg_entries([
        (HKEY_CURRENT_USER, r"Software\Microsoft\TabletTip\1.7", "PenVisualization", 0),
    ])


def _pen_feedback_apply() -> dict:
    return _hkcu_dword("per_pen_feedback", ["e1"], r"Software\Microsoft\TabletTip\1.7",
                       [("PenVisualization", 0)])


def _pen_feedback_restore() -> dict:
    return _restore_all("per_pen_feedback", ["e1"])


# --- 优化 USB 数据队列 ----------------------------------------------------
_USB_MOUSE_KEY = r"SYSTEM\CurrentControlSet\Services\mouclass\Parameters"
_USB_KEYBOARD_KEY = r"SYSTEM\CurrentControlSet\Services\kbdclass\Parameters"
_USB_QUEUE_SIZE = 200
# Windows 出厂默认：mouclass/kbdclass 的 *DataQueueSize 键存在且常为 100。
# reg_state 只把「键缺失」当系统默认，会把 100 误判成「已自定义」→
# 两侧均为 100 时被错标「部分已优化」。此处显式把 100 也视为出厂默认。
_USB_FACTORY_DEFAULT = 100


def _usb_queue_state(value_name: str, subkey: str) -> str:
    """单个队列键状态：缺失或 =100 → 系统默认；=200 → 已优化；其余 → 已自定义。"""
    val = read_value(HKEY_LOCAL_MACHINE, subkey, value_name, None)
    if val is None or val == _USB_FACTORY_DEFAULT:
        return "系统默认"
    return "已优化" if val == _USB_QUEUE_SIZE else "已自定义"


def _usb_queue_read() -> dict:
    mouse = _usb_queue_state("MouseDataQueueSize", _USB_MOUSE_KEY)
    keyboard = _usb_queue_state("KeyboardDataQueueSize", _USB_KEYBOARD_KEY)
    st = ("已优化" if mouse == "已优化" and keyboard == "已优化"
          else "系统默认" if mouse == "系统默认" and keyboard == "系统默认"
          else "部分已优化")
    return verify_reg_entries(_USB_QUEUE, requires_reboot=True, state_text=st)


#: (别名, hive, 子键, 值名, 目标值)：别名与 tweak id 沿用历史，用户既有备份按此索引。
_USB_QUEUE: list[tuple] = [
    ("e1", HKLM, _USB_MOUSE_KEY, "MouseDataQueueSize", _USB_QUEUE_SIZE),
    ("e2", HKLM, _USB_KEYBOARD_KEY, "KeyboardDataQueueSize", _USB_QUEUE_SIZE),
]


def _usb_queue_apply() -> dict:
    err = run_elevated_if_needed()
    if err:
        return err
    return run_txn_apply("peripheral", "per_usb_queue", _USB_QUEUE, need_admin=True,
                         success_msg="已将鼠标/键盘数据队列调整为 200")


def _usb_queue_restore() -> dict:
    return run_txn_restore("peripheral", "per_usb_queue", aliases_of(_USB_QUEUE),
                           success_msg="已恢复")


# --- 辅助功能热键（SPI API） ----------------------------------------------
# 与 YuqiEngine 一致：通过 SystemParametersInfoW 清除热键启用位
# （SKF/FKF/TKF 的 HOTKEYACTIVE=0x04；粘滞键另有 CONFIRMHOTKEY=0x08），
# 避免游戏时连按 Shift / 长按 Shift / Num Lock 触发系统提示。
# 原参数经本模块快照文件保存，恢复时完整回写。

class _STICKYKEYS(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.DWORD), ("dwFlags", ctypes.wintypes.DWORD)]


class _FILTERKEYS(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.DWORD), ("dwFlags", ctypes.wintypes.DWORD),
                ("iWaitMSec", ctypes.wintypes.DWORD), ("iDelayMSec", ctypes.wintypes.DWORD),
                ("iRepeatMSec", ctypes.wintypes.DWORD), ("iBounceMSec", ctypes.wintypes.DWORD)]


class _TOGGLEKEYS(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.wintypes.DWORD), ("dwFlags", ctypes.wintypes.DWORD)]


_SPI = ctypes.windll.user32.SystemParametersInfoW
_SPI.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
_SPI.restype = ctypes.c_bool

_SPI_GETSTICKYKEYS, _SPI_SETSTICKYKEYS = 0x003A, 0x003B
_SPI_GETFILTERKEYS, _SPI_SETFILTERKEYS = 0x0032, 0x0033
_SPI_GETTOGGLEKEYS, _SPI_SETTOGGLEKEYS = 0x0034, 0x0035
_SPIF_UPDATEINIFILE = 0x01
_SPIF_SENDCHANGE = 0x02
_HOTKEY_ACTIVE = 0x04
_CONFIRM_HOTKEY = 0x08


def _spi_get(setting: str) -> dict | None:
    """读取当前 SPI 参数，返回结构体字段字典；失败返回 None。"""
    if setting == "sticky":
        data = _STICKYKEYS(cbSize=ctypes.sizeof(_STICKYKEYS))
        ok = _SPI(_SPI_GETSTICKYKEYS, data.cbSize, ctypes.byref(data), 0)
        return {"flags": data.dwFlags} if ok else None
    if setting == "filter":
        data = _FILTERKEYS(cbSize=ctypes.sizeof(_FILTERKEYS))
        ok = _SPI(_SPI_GETFILTERKEYS, data.cbSize, ctypes.byref(data), 0)
        if not ok:
            return None
        return {"flags": data.dwFlags, "wait": data.iWaitMSec, "delay": data.iDelayMSec,
                "repeat": data.iRepeatMSec, "bounce": data.iBounceMSec}
    data = _TOGGLEKEYS(cbSize=ctypes.sizeof(_TOGGLEKEYS))
    ok = _SPI(_SPI_GETTOGGLEKEYS, data.cbSize, ctypes.byref(data), 0)
    return {"flags": data.dwFlags} if ok else None


def _spi_set(setting: str, params: dict) -> bool:
    """写回 SPI 参数并持久化（SPIF_UPDATEINIFILE | SPIF_SENDCHANGE）。"""
    opts = _SPIF_UPDATEINIFILE | _SPIF_SENDCHANGE
    if setting == "sticky":
        data = _STICKYKEYS(cbSize=ctypes.sizeof(_STICKYKEYS), dwFlags=params["flags"])
        return bool(_SPI(_SPI_SETSTICKYKEYS, data.cbSize, ctypes.byref(data), opts))
    if setting == "filter":
        data = _FILTERKEYS(cbSize=ctypes.sizeof(_FILTERKEYS), dwFlags=params["flags"],
                           iWaitMSec=params.get("wait", 0), iDelayMSec=params.get("delay", 0),
                           iRepeatMSec=params.get("repeat", 0), iBounceMSec=params.get("bounce", 0))
        return bool(_SPI(_SPI_SETFILTERKEYS, data.cbSize, ctypes.byref(data), opts))
    data = _TOGGLEKEYS(cbSize=ctypes.sizeof(_TOGGLEKEYS), dwFlags=params["flags"])
    return bool(_SPI(_SPI_SETTOGGLEKEYS, data.cbSize, ctypes.byref(data), opts))


def _spi_load_backup() -> dict:
    from ...core.jsonstore import load_json

    data = load_json(_SPI_BACKUP_PATH, default={})
    return data if isinstance(data, dict) else {}


def _spi_save_backup(data: dict) -> bool:
    from ...core.jsonstore import save_json_safe

    return save_json_safe(_SPI_BACKUP_PATH, data, logger=logger)


def _spi_read(setting: str, label: str) -> dict:
    cur = _spi_get(setting)
    if cur is None:
        return attach_verify(
            {"state": "读取失败"},
            status="error", tone="danger", badge="读取受限",
            items=[{"path": f"Win32 SPI ({label})", "expected": "热键停用", "actual": "<读取失败>", "matched": False}],
        )
    off = not (cur["flags"] & _HOTKEY_ACTIVE)
    return attach_verify(
        {"state": "已优化" if off else "已启用"},
        status="verified_live" if off else "default",
        tone="ok" if off else "neutral",
        badge="已核验生效" if off else "未应用(默认)",
        runtime_note=f"SPI dwFlags=0x{int(cur['flags']):X}（实时读取）",
        items=[{
            "path": f"SystemParametersInfoW ({label})",
            "expected": f"Flags & 0x{_HOTKEY_ACTIVE:X} == 0",
            "actual": f"0x{int(cur['flags']):X}",
            "matched": off,
        }],
    )


def _spi_apply(tweak_id: str, setting: str, label: str,
               extra_clear: int = 0) -> dict:
    """清除热键启用位；首次应用成功后才保存原始参数快照。"""
    cur = _spi_get(setting)
    if cur is None:
        return {"ok": False, "msg": f"读取{label}状态失败"}
    target = dict(cur)
    target["flags"] = cur["flags"] & ~(_HOTKEY_ACTIVE | extra_clear)
    if target["flags"] == cur["flags"]:
        return {"ok": True, "msg": f"{label}热键已处于禁用状态"}
    if not _spi_set(setting, target):
        return {"ok": False, "msg": f"设置{label}热键失败"}
    # 设置成功后才落盘快照：若 set 失败，不留"已应用"的假记录，
    # 否则用户稍后点恢复会用本次快照覆盖其手动改动。
    backup = _spi_load_backup()
    if tweak_id not in backup:
        backup[tweak_id] = cur
        if not _spi_save_backup(backup):
            return {"ok": False, "msg": f"已改写{label}但快照写入失败，无法保证可恢复；请手动检查"}
    return {"ok": True, "msg": f"已禁用{label}热键"}


def _spi_restore(tweak_id: str, setting: str, label: str) -> dict:
    backup = _spi_load_backup()
    original = backup.pop(tweak_id, None)
    if original is None:
        return {"ok": True, "msg": f"{label}无快照，无需恢复"}
    if _spi_set(setting, original):
        if not _spi_save_backup(backup):
            return {"ok": False, "msg": f"已恢复{label}但快照清理写入失败（可能再次恢复时重复）"}
        return {"ok": True, "msg": f"已恢复{label}设置"}
    return {"ok": False, "msg": f"恢复{label}设置失败"}


# --- 粘滞键 ---------------------------------------------------------------
def _sticky_keys_read() -> dict:
    return _spi_read("sticky", "粘滞键")


def _sticky_keys_apply() -> dict:
    return _spi_apply("per_sticky_keys", "sticky", "粘滞键", extra_clear=_CONFIRM_HOTKEY)


def _sticky_keys_restore() -> dict:
    return _spi_restore("per_sticky_keys", "sticky", "粘滞键")


# --- 筛选键 ---------------------------------------------------------------
def _filter_keys_read() -> dict:
    return _spi_read("filter", "筛选键")


def _filter_keys_apply() -> dict:
    return _spi_apply("per_filter_keys", "filter", "筛选键")


def _filter_keys_restore() -> dict:
    return _spi_restore("per_filter_keys", "filter", "筛选键")


# --- 切换键 ---------------------------------------------------------------
def _toggle_keys_read() -> dict:
    return _spi_read("toggle", "切换键")


def _toggle_keys_apply() -> dict:
    return _spi_apply("per_toggle_keys", "toggle", "切换键")


def _toggle_keys_restore() -> dict:
    return _spi_restore("per_toggle_keys", "toggle", "切换键")


TWEAKS: list[TweakDef] = [
    TweakDef("per_win_mistouch", "键鼠", "禁用 Win 键误触",
             "NoWinKeys=1，游戏时按 Win 键不再弹出开始菜单；Win+V、Win+R 等系统快捷键一并失效。", "中风险",
             False, _win_mistouch_read, _win_mistouch_apply, _win_mistouch_restore),
    TweakDef("per_mouse_precision", "键鼠", "提升鼠标精度",
             "关闭指针加速（MouseSpeed/Threshold1/Threshold2=0），保持 1:1 物理位移轨迹。", "中风险",
             False, _mouse_precision_read, _mouse_precision_apply, _mouse_precision_restore),
    TweakDef("per_keyboard_response", "键鼠", "优化键盘响应",
             "KeyboardDelay=0、KeyboardSpeed=31，获得最快的按键重复延迟与速度。", "中风险",
             False, _keyboard_response_read, _keyboard_response_apply, _keyboard_response_restore),
    TweakDef("per_pointer_trails", "键鼠", "禁用鼠标指针轨迹",
             "MouseTrails=0，关闭指针拖影，减少额外绘制与视觉干扰。", "低风险",
             False, _pointer_trails_read, _pointer_trails_apply, _pointer_trails_restore),
    TweakDef("per_snap_to", "键鼠", "禁用自动跳转到默认按钮",
             "SnapToDefaultButton=0，指针不再被系统自动吸附到对话框默认按钮。", "低风险",
             False, _snap_to_read, _snap_to_apply, _snap_to_restore),
    TweakDef("per_touch_feedback", "键鼠", "禁用触控反馈",
             "关闭触点与手势可视化反馈（Contact/GestureVisualization=0），减少触控动画开销。", "低风险",
             False, _touch_feedback_read, _touch_feedback_apply, _touch_feedback_restore),
    TweakDef("per_pen_feedback", "键鼠", "禁用手写笔反馈",
             "PenVisualization=0，关闭手写笔输入时的视觉反馈动画。", "低风险",
             False, _pen_feedback_read, _pen_feedback_apply, _pen_feedback_restore),
    TweakDef("per_usb_queue", "输入延迟", "优化 USB 数据队列",
             "将鼠标/键盘数据队列调整为 200（mouclass/kbdclass），配合高轮询率外设减少输入丢失。", "低风险",
             True, _usb_queue_read, _usb_queue_apply, _usb_queue_restore),
    TweakDef("per_sticky_keys", "辅助功能", "禁用粘滞键热键",
             "清除粘滞键热键标志，连按 5 次 Shift 不再弹出系统提示。", "低风险",
             False, _sticky_keys_read, _sticky_keys_apply, _sticky_keys_restore),
    TweakDef("per_filter_keys", "辅助功能", "禁用筛选键热键",
             "清除筛选键热键标志，长按右 Shift 不再弹出系统提示。", "低风险",
             False, _filter_keys_read, _filter_keys_apply, _filter_keys_restore),
    TweakDef("per_toggle_keys", "辅助功能", "禁用切换键热键",
             "清除切换键热键标志，按 Num Lock 等键不再出现提示音。", "低风险",
             False, _toggle_keys_read, _toggle_keys_apply, _toggle_keys_restore),
]
