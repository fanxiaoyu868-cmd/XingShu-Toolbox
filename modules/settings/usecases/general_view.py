r"""常规设置的**用例层**：规则 + 文案（无 Qt、不 import 引擎）。

三期第三步收尾刀。抽的是 `SettingsPanel` 里五处"读控件 → 算 → 写控件 / 弹框"的分支：

1. ``gpu_index_choice`` —— 配置里的 GPU 索引回退（对应卡被拔出时回退到第一张**并纠正配置**）；
2. ``theme_index`` / ``theme_mode`` —— 主题下拉索引 ↔ 模式常量的双向映射；
3. ``backup_dir_display`` —— 备份目录空则回落应用数据目录；
4. ``gs_auto_decision`` / ``gs_auto_toggle_guard`` —— 「进游戏自动应用深度配置」的**管理员门**
   （ISS-036：该功能命中游戏后会自动改系统，非管理员勾选必然无效，此前无任何反馈）；
5. ``unsaved_alert`` / ``saved_alert`` / ``SCHEDULE_INVALID_ALERT`` —— 保存结果的提示文案
   （最后一个是**常量**不是函数：定时切换的文案没有分支，只有一个失败出口）。

边界（与 ``system_views`` / ``log_view`` 同一条）：

* **不 import PySide6 / core.ui**；
* **不 import 引擎**——输入是控件值与引擎返回值，输出是纯数据；
* **不 import `core.theme`**：它顶层 `import PySide6`（`core/theme.py:26-27`），
  一旦引入，本模块的"干净子进程无 Qt"判据必红。所以模式常量在此**复制一份**，
  并由 `tests/test_settings_general_usecases.py::test_theme_index_matches_core_theme`
  在测试侧（那里可以 import `core.theme`）断言两份一致 —— 复制可以，漂移不行。
* 一行的薄透传（`setChecked(cfg.get(k))`、`set_config(k, chk.isChecked())`）**不算用例**，留在面板。
"""
from __future__ import annotations

from ....core.admin import admin_msg

#: 主题模式 → 下拉索引（`_load_values` 回填用）。
#: 值必须与 `core.theme.MODE_*` 一致；由测试钉死（本模块不能 import 它）。
THEME_INDEX = {"system": 0, "dark": 1, "light": 2, "schedule": 3}

#: 下拉文本 → 主题模式（`_on_theme_changed` 用）。缺省回落 "system"。
THEME_MODES = {"跟随系统": "system", "深色": "dark",
               "浅色": "light", "定时切换": "schedule"}

#: 「进游戏自动应用深度配置」的提示动作名（喂给 `admin_msg`）。
GS_AUTO_ACTION = "进游戏自动应用深度配置"

#: 定时切换时间格式无效的提示（逐字保留原面板文案）。
SCHEDULE_INVALID_ALERT = {"title": "定时切换", "body": "时间格式无效，未保存。", "level": "warn"}


def gpu_index_choice(want, available: list) -> dict:
    """GPU 监视器索引回退。返回 ``{"index", "correct", "correct_to"}``。

    * ``want`` 在 ``available`` 里 ⇒ 用它，不纠正；
    * 不在 ⇒ 回退到 ``available[0]``，并**要求纠正配置**（``correct=True``）——
      对应卡已被拔出/不可用时，配置留着旧索引会让下次启动又走一遍同样的回退。
    * ``available`` 为空 ⇒ ``index=None``（调用方不要动下拉），且不纠正。
    """
    try:
        want_i = int(want or 0)
    except (TypeError, ValueError):
        want_i = 0
    if want_i in available:
        return {"index": want_i, "correct": False, "correct_to": None}
    if not available:
        return {"index": None, "correct": False, "correct_to": None}
    return {"index": available[0], "correct": True, "correct_to": available[0]}


def theme_index(mode: str) -> int:
    """主题模式 → 下拉索引（认不出回落 0 = 跟随系统）。"""
    return THEME_INDEX.get(str(mode), 0)


def theme_mode(text: str) -> str:
    """下拉文本 → 主题模式（认不出回落 "system"）。"""
    return THEME_MODES.get(str(text), "system")


def backup_dir_display(cfg_dir, app_data_dir: str) -> str:
    """备份目录的展示值：配置为空则回落应用数据目录。"""
    return str(cfg_dir) if cfg_dir else str(app_data_dir)


def gs_auto_decision(checked: bool, admin: bool) -> dict:
    """落盘前的管理员门。返回 ``{"value", "alert"}``。

    非管理员勾了 ⇒ 值**降为 False**（不落盘）并给出提示；
    否则原样落盘、不提示。文案里那句"该项未保存。"必须保留 ——
    用户看到勾还在界面上，得知道它没进配置。
    """
    if checked and not admin:
        return {"value": False,
                "alert": {"title": "需要管理员",
                          "body": admin_msg(GS_AUTO_ACTION) + "\n该项未保存。",
                          "level": "warn"}}
    return {"value": bool(checked), "alert": None}


def gs_auto_toggle_guard(checked: bool, admin: bool) -> dict:
    """勾选瞬间的门。返回 ``{"revert", "alert"}``。

    非管理员勾上 ⇒ ``revert=True``（调用方负责取消勾选，并要 blockSignals，
    否则 setChecked 会再触发一次 toggled 形成回环）。
    """
    if checked and not admin:
        return {"revert": True,
                "alert": {"title": "需要管理员",
                          "body": admin_msg(GS_AUTO_ACTION),
                          "level": "warn"}}
    return {"revert": False, "alert": None}


def unsaved_alert(unsaved: list) -> dict | None:
    """有项没落盘时的提示；没有则 ``None``（调用方改弹"已保存"）。

    原面板在 12 个 `set_config` 的返回值全被丢弃时**无条件**弹「设置已保存」——
    `%APPDATA%` 不可写（同步盘接管/权限不足/磁盘满）时用户看到"已保存"、
    重启后设置回滚，且没有任何地方说过原因（同族 ISS-058/026）。
    """
    if not unsaved:
        return None
    return {
        "title": "设置未完全保存",
        "body": (f"有 {len(unsaved)} 项没能写进配置文件：{ '、'.join(unsaved) }。\n\n"
                 "界面上显示的是你刚选的值，但**重启后会回到原样**。\n"
                 "常见原因：%APPDATA%\\JinToolbox 不可写"
                 "（被同步盘接管、权限不足、或磁盘已满）。"),
        "level": "warn",
    }


def saved_alert() -> dict:
    """全部落盘时的提示（逐字保留原面板文案）。"""
    return {"title": "设置已保存", "body": "常规设置已保存。\n部分选项需重启后生效。", "level": ""}
