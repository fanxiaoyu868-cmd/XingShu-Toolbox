r"""用户数据目录的**唯一**取值入口（ISS-056）。

为什么要有这个模块：全仓 34 处写成

```python
os.path.join(os.environ.get("LOCALAPPDATA", "") or "", "烬工具箱")
```

环境变量缺失时它不报错，而是安静地拼出一个**相对路径** `烬工具箱\xxx.json`，
于是文件落到进程的当前工作目录。对普通日志只是难看，对本工具却是安全问题：
`color_original.json` / `network_opt_backup.json` / `services_backup.json` /
`vbs_backup.json` / `drs_snapshots\` 这些"改系统前先存原值"的回滚快照全存在这里，
写入时落在 A 目录、恢复时按另一条路径去找 ⇒ 找不到 ⇒ 用户失去唯一一条还原路径，
而且界面还会显示"已备份"。

实测触发（2026-10-02，v1.2.65 交付版）：从一个没有 `LOCALAPPDATA` 的上下文启动
`dist\星枢工具箱.exe`，日志写到 `C:\Users\<user>\烬工具箱\logs\jin.log`——
`core/log.py` 的兜底是 `Path.home()`，其余 33 处的兜底是空字符串。
双击桌面快捷方式不会有这事（交互式登录会注入 `LOCALAPPDATA`），但服务、
计划任务、被别的进程带起的场景都可能没有。

约定：**返回值永远是绝对路径**，且永远在用户配置目录之下，绝不落在 `os.getcwd()`。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

__all__ = ["APP_DIR_NAME", "local_appdata", "app_data_dir", "app_data_path",
           "fallback_reason"]

#: 数据目录名。历史上叫过 `JinToolbox`（`%APPDATA%` 下的配置文件），
#: `%LOCALAPPDATA%` 下一直是中文目录名，这里不改名——改名等于让用户已有的
#: 回滚快照集体失联，那是比"目录名不统一"严重得多的回归。
APP_DIR_NAME = "烬工具箱"

_FALLBACK: list[str] = []


def _note(reason: str) -> None:
    """记录**最近一次**解析走没走兜底。

    刻意不累加：`local_appdata()` 会在 30 多个模块 import 期各调一次，累加的话
    只要历史上落过一次，`fallback_reason()` 就永远非空——那正是本函数要避免的
    一类"比事实更强的结论"。同一进程内环境变量不会变，所以最近一次即当前事实。
    """
    _FALLBACK.clear()
    if reason:
        _FALLBACK.append(reason)


def _abs(p) -> str:
    """非空且绝对才算数，否则返回空串。"""
    try:
        s = str(p or "").strip().strip('"')
    except Exception:  # noqa: BLE001
        return ""
    return s if s and os.path.isabs(s) else ""


def local_appdata() -> str:
    """`%LOCALAPPDATA%` 的等价物，**保证绝对路径**。

    兜底链按"最贴近真实用户目录"排序；每一档都要求绝对路径，
    因为相对路径正是本模块要消灭的东西。
    """
    v = _abs(os.environ.get("LOCALAPPDATA"))
    if v:
        _note("")
        return v

    up = _abs(os.environ.get("USERPROFILE"))
    if up:
        _note("LOCALAPPDATA 缺失，改用 %USERPROFILE%\\AppData\\Local")
        return os.path.join(up, "AppData", "Local")

    hd, hp = os.environ.get("HOMEDRIVE"), os.environ.get("HOMEPATH")
    home = _abs((hd or "") + (hp or ""))
    if home:
        _note("LOCALAPPDATA 缺失，改用 %HOMEDRIVE%%HOMEPATH%")
        return os.path.join(home, "AppData", "Local")

    try:
        home = _abs(Path.home())
    except Exception:  # noqa: BLE001  # 极端环境（无家目录）下 Path.home 自己会抛
        home = ""
    if home:
        _note("LOCALAPPDATA 缺失，改用 Path.home()")
        return os.path.join(home, "AppData", "Local")

    # 最后一档：临时目录。至少是绝对路径、至少看得见，
    # 比"落在进程 CWD、而 CWD 可能是 System32"好得多。
    _note("LOCALAPPDATA 与家目录均不可得，退回临时目录（回滚快照可能随清理丢失）")
    return os.path.join(tempfile.gettempdir(), "JinToolbox-fallback")


def app_data_dir() -> str:
    """本工具的用户数据目录（绝对路径），即 `%LOCALAPPDATA%\\烬工具箱`。"""
    return os.path.join(local_appdata(), APP_DIR_NAME)


def _check_part(part: str) -> str:
    """拼接部件必须是**单纯的相对路径**，不许逃出用户数据目录。

    注意校验落在这里而不是 ``_abs()``：后者同时服务于 ``env_dir()`` 读取
    ``C:\\ProgramData`` / ``C:\\Windows`` 等系统目录，在那里拒绝对路径会打断既有功能。
    允许相对子目录（journal 要用 ``app_data_path("txn", "<uuid>.json")``），
    但逐段检查 ``..``，并拒盘符、绝对路径与 UNC。
    """
    s = str(part).strip()
    if not s:
        raise ValueError("app_data_path 的部件不能为空")
    if os.path.isabs(s) or os.path.splitdrive(s)[0] or s.startswith(("\\\\", "//")):
        raise ValueError(f"app_data_path 的部件必须是相对路径：{part!r}")
    if any(seg == ".." for seg in s.replace("\\", "/").split("/")):
        raise ValueError(f"app_data_path 的部件不许路径穿越：{part!r}")
    return s


def app_data_path(*parts: str) -> str:
    """数据目录下的子路径，如 `app_data_path("color_original.json")`。"""
    return os.path.join(app_data_dir(), *(_check_part(p) for p in parts))


def fallback_reason() -> str:
    """本次进程是否走了兜底链；返回原因供日志与「反馈与报告」页展示，未走则空串。"""
    return _FALLBACK[0] if _FALLBACK else ""


# ---------------------------------------------------------------- 其它已知目录

#: Windows 已知文件夹环境变量 → 环境变量取不到时的绝对兜底（相对 `USERPROFILE`）。
_ENV_FALLBACKS: dict[str, tuple[str, ...]] = {
    "APPDATA": ("AppData", "Roaming"),
    "LOCALAPPDATA": ("AppData", "Local"),
    "TEMP": ("AppData", "Local", "Temp"),
    "TMP": ("AppData", "Local", "Temp"),
}
#: 与用户无关、直接给绝对字面量的系统目录
_ENV_LITERALS: dict[str, str] = {
    "PROGRAMDATA": r"C:\ProgramData",
    "SYSTEMROOT": r"C:\Windows",
    "WINDIR": r"C:\Windows",
    # ISS-082：这两个此前不在表里，`env_dir("ProgramFiles")` 会掉到"家目录"兜底，
    # 那是**错的位置**（虽然绝对）。系统目录就该给系统目录的字面量。
    "PROGRAMFILES": r"C:\Program Files",
    "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
}


def env_dir(name: str) -> str:
    """Windows 已知文件夹的绝对路径（ISS-057：`LOCALAPPDATA` 那一族的其余成员）。

    和 :func:`local_appdata` 同一条铁律：**取不到也绝不返回相对路径**。
    `os.environ.get("APPDATA", "")` 这类写法在变量缺失时拼出来的是
    `Microsoft\\Windows\\Start Menu\\...` 这种相对路径，会落到进程的当前工作目录——
    本工具里它被用来定位"启动文件夹"和"配置目录"，最坏情况是功能静默不生效、
    或界面展示一个不存在的路径。

    兜底顺序：环境变量（须为绝对路径）→ 由家目录推出 → 系统目录字面量 → 临时目录。
    """
    key = name.upper()
    v = _abs(os.environ.get(name)) or _abs(os.environ.get(key))
    if v:
        _note("")
        return v

    if key in _ENV_LITERALS:
        _note(f"{name} 缺失，改用 {_ENV_LITERALS[key]}")
        return _ENV_LITERALS[key]

    home = _abs(os.environ.get("USERPROFILE"))
    if not home:
        try:
            home = _abs(Path.home())
        except Exception:  # noqa: BLE001
            home = ""
    if home:
        parts = _ENV_FALLBACKS.get(key)
        if parts:
            _note("%s 缺失，改用家目录推出的 %s" % (name, chr(92).join(parts)))
            return os.path.join(home, *parts)
        # 未知变量：至少给一个家目录下的绝对位置，别退回相对路径
        _note(f"{name} 缺失且无兜底表项，改用家目录")
        return home

    _note(f"{name} 与家目录均不可得，退回临时目录")
    return tempfile.gettempdir()
