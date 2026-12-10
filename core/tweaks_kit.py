r"""微调作者套件（tweaks kit）：TweakDef 定义、注册表值备份/还原、三色状态。

为什么住在 core（ISS-111，一期分层后的二期收口，2026-10-07）
------------------------------------------------------------
本模块此前叫 ``modules/tweaks/engine.py``，却同时扮演两个角色：**基础库**
（audio / desktop / peripheral / privacy / tasks 五个业务模块都从它 import
``TweakDef`` / ``backup_value`` / ``reg_state`` …）和 **业务页**（自己还提供
"打开设备管理器"这类页面动作，并反向依赖 gamesession / network / power 等
十来个模块——外部扫描测得 tweaks 被 14 个模块依赖、又反向依赖 12 个，
依赖环靠函数内惰性导入绕开）。这是外部扫描与 Claude 规划（二期）一致点名的
结构性问题：库住在业务模块里，"谁依赖谁"只能靠读代码回答。

搬到这里之后：基础件只依赖 base 层（registry / result / paths / jsonstore /
admin），方向永远向下；业务模块直接 import 本模块；原路径
``modules/tweaks/engine.py`` 保留为**re-export 兼容层**（``rollback_report`` 按
``tweaks.engine._BACKUP_PATH`` 属性名读备份路径、若干测试按旧路径打桩，兼容层
让它们零改动；页面动作 ``open_device_manager`` / ``open_dxdiag`` 属于业务，
留在原地）。

行为约定（搬运零改动，历史注释原样保留）
----------------------------------------
* ``(tweak_id, alias)`` **首写为准**：重复 apply 不会把"已优化值"覆盖成新的原值；
* 备份值为 ``None`` 表示「修改前不存在」⇒ 恢复 = 删除，而不是写回某个值；
* 备份落盘失败抛 ``OSError``——调用方必须在改注册表**之前**调用
  ``backup_value``（``core/backup_store`` 的 hard-fail 约定同源）；
* ``reg_state``：读不到 ≠ 系统默认（ISS-059），三态 probe；
* ``TweakDef.__post_init__`` 给三个回调统一过结果契约（read 走状态探针契约，
  apply/restore 走结果契约——这条区别有回归测试钉在 ``test_result_contract``）。
"""
from __future__ import annotations

import contextlib
import threading
import winreg
from dataclasses import dataclass
from typing import Callable

from .admin import NEED_ADMIN_MSG, is_admin
from .log import get_logger
from .paths import app_data_path
from .registry import (
    HKEY_CURRENT_USER,
    HKEY_LOCAL_MACHINE,
    probe_value,
    write_value,
)
from .result import checked, checked_state

logger = get_logger()

#: 进程级锁：多面板（体验微调/后台/系统优化）并发 backup_value 时串行 RMW。
_BACKUP_LOCK = threading.RLock()

_BACKUP_PATH = app_data_path("tweaks_backup.json")


@dataclass
class TweakDef:
    id: str
    category: str
    name: str
    desc: str
    risk: str  # 低风险 / 中风险 / 高风险
    check_admin: bool
    read: Callable[[], dict]
    apply: Callable[[], dict]
    restore: Callable[[], dict]

    def __post_init__(self) -> None:
        """三个回调的返回值统一过结果契约（P1-2）。

        一处改动覆盖全部 **90 个 `TweakDef` 实例**（实测：import 全仓产品模块后计数，
        id 无重复；`TweakDef(` 字面量只有 76 处，其余由列表推导生成 ⇒ 数字面量会少数），
        比逐个改 394 处结果字面量安全（口径 = `verify_result_contract` 抹掉注释与
        docstring 后数出来的数，与门禁基线同源）：
        旧站点继续返回 dict（`coerce_result` 原样放行），只有**真的不合规**的
        （返回 None、缺 `ok`、`ok` 写成字符串）才在第一次被调用时抛 `ResultError`。
        抛异常而不是折成 `ok=False`：契约违例是程序 bug，把它伪装成"用户操作失败"
        就是用第二条谎盖第一条谎（ISS-058 那族）。
        调用侧 `core/tweak_panel.py` / `restore_all` 都有 on_err 通道，会显示出来。

        `read` 走**状态探针**契约而不是结果契约：它回答"这项现在是什么状态"，
        全仓 71 处返回 `{"state": ...}`、本来就没有 `ok`。第一版我把三者套了
        同一个规则，`verify_feature_smoke` 立刻在 `tweak[mouse_accel].read` 上报错——
        那是我的假设错，不是代码错（这条被留成回归，见 `tests/test_result_contract.py`）。
        """
        self.read = checked_state(self.read, f"tweak[{self.id}].read")
        self.apply = checked(self.apply, f"tweak[{self.id}].apply")
        self.restore = checked(self.restore, f"tweak[{self.id}].restore")


def _load_backup() -> dict:
    from .jsonstore import load_json

    data = load_json(_BACKUP_PATH, default={})
    return data if isinstance(data, dict) else {}


def _save_backup(data: dict) -> None:
    from .jsonstore import save_json_safe

    if not save_json_safe(_BACKUP_PATH, data, logger=logger):
        raise OSError(f"无法写入备份文件: {_BACKUP_PATH}")


def _snapshot_entry(key, subkey: str, value_name: str, value_type: int) -> dict:
    """读取当前注册表值并生成备份条目（不落盘）。"""
    try:
        with winreg.OpenKey(key, subkey) as hk:
            val, typ = winreg.QueryValueEx(hk, value_name)
            return {
                "subkey": subkey,
                "value_name": value_name,
                "value": val,
                "value_type": typ,
                "hive": "HKCU" if key == HKEY_CURRENT_USER else "HKLM",
            }
    except OSError:
        # 值不存在：仍记录元数据，value=None 表示「修改前无此值」，
        # 恢复时据此删除该值，确保真正回到原始状态。
        return {
            "subkey": subkey,
            "value_name": value_name,
            "value": None,
            "value_type": value_type,
            "hive": "HKCU" if key == HKEY_CURRENT_USER else "HKLM",
        }


def backup_value(tweak_id: str, alias: str, key, subkey: str, value_name: str, value_type: int):
    """Store the current value of a registry entry under ``tweak_id``.

    ``alias`` lets one tweak back up several values with distinct names. The
    first backup for a given ``(tweak_id, alias)`` is preserved across repeated
    applies, so restore always reverts to the value before the *first*
    modification rather than the most recent one.
    备份落盘失败会抛 ``OSError``——调用方应在改注册表**之前**调用本函数。
    """
    with _BACKUP_LOCK:
        backup = _load_backup()
        tweak_backup = backup.setdefault(tweak_id, {})
        if alias in tweak_backup:
            return  # 已备份过首次修改前的值，保留原始备份
        tweak_backup[alias] = _snapshot_entry(key, subkey, value_name, value_type)
        _save_backup(backup)


def restore_value(tweak_id: str, alias: str) -> bool:
    """按备份还原注册表值。

    * 备份为 ``None`` 表示「修改前该值不存在」，恢复为**删除**该值；
    * 兼容旧备份格式（旧版在值不存在时仅存 ``None``、无元数据）——
      无法定位的 None 备份按无操作处理，避免误删。
    """
    with _BACKUP_LOCK:
        tweak_backup = _load_backup().get(tweak_id, {})
    if alias not in tweak_backup:
        return True  # 从未备份过，无需恢复
    backup = tweak_backup[alias]
    if not isinstance(backup, dict):
        return True  # 旧格式 None（无元数据），按无操作处理
    subkey = backup["subkey"]
    value_name = backup["value_name"]
    hive = backup.get("hive", "HKCU")
    key = HKEY_CURRENT_USER if hive == "HKCU" else HKEY_LOCAL_MACHINE
    if backup.get("value") is None:
        # 修改前该值不存在 → 恢复为删除该值
        try:
            with winreg.OpenKey(key, subkey, 0, winreg.KEY_SET_VALUE) as hk:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(hk, value_name)
            return True
        except OSError:
            return False
    return write_value(key, subkey, value_name, backup["value"],
                       backup.get("value_type", winreg.REG_SZ))


def reg_state(key, subkey: str, value_name: str, expected, missing_default="系统默认") -> str:
    """三色状态文案。**读不到 ≠ 系统默认**（ISS-059）。

    旧实现走 `read_value` + `except Exception`，而 `read_value` 已经把
    `PermissionError` 折成 `None` 了 —— 那个 except 永远不会触发，权限错误
    于是被渲染成"你还没优化"。现在用 `probe_value` 分三态，只有值真的不存在
    才说"系统默认"。
    """
    status, val = probe_value(key, subkey, value_name)
    if status == "error":
        return "读不到（权限不足或子键异常，需管理员重试）"
    if status == "missing" or val is None:
        return missing_default
    return "已优化" if val == expected else "已自定义"


def run_elevated_if_needed() -> dict | None:
    if not is_admin():
        return {"ok": False, "msg": NEED_ADMIN_MSG}
    return None
