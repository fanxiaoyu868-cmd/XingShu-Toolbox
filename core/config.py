"""Persistent user configuration.

A simple JSON-backed store under ``%APPDATA%/JinToolbox/config.json``.
Used for theme, startup behaviour, auto-apply tweaks, and settings UI state.
"""
from __future__ import annotations

import contextlib
import copy
import json
import os
from pathlib import Path

from .jsonstore import save_json
from .log import get_logger

logger = get_logger()

_APP_NAME = "JinToolbox"

# 配置缓存：get_config 在高频路径（页面切换/收藏/主题）被反复调用，
# 每次都读盘 + json.load 是浪费。set/reset/import 后显式失效或更新。
_cache: dict | None = None

#: 性能监控默认轮询间隔（ms）。feat/perf：相对旧默认放缓，减少子进程/IO。
#: 旧默认（HEAD 14fca8f）：net 5000 / monitor 3000 / gpu 6000 / gs 5000。
#: 新默认：net 8000 / monitor 5000 / gpu 10000 / gs 8000。可经 config 同名键覆盖。
POLL_INTERVAL_DEFAULTS_MS: dict[str, int] = {
    "net": 8000,
    "monitor": 5000,
    "gpu": 10000,
    "gs": 8000,
}

_POLL_KIND_KEYS: dict[str, str] = {
    "net": "poll_interval_net_ms",
    "monitor": "poll_interval_monitor_ms",
    "gpu": "poll_interval_gpu_ms",
    "gs": "poll_interval_gs_ms",
}

#: 轮询间隔下限（ms），防止误配成忙等。
POLL_INTERVAL_MIN_MS = 1000


def _config_path() -> Path:
    # ISS-057：原先写 `os.environ.get("APPDATA") or expanduser("~")`，变量缺失时配置
    # 落到 `~/JinToolbox`，与正常位置的 `%APPDATA%\JinToolbox` 不是同一个目录 ——
    # 表现为"我的设置凭空全丢了"。env_dir 保证每一档兜底都是绝对路径。
    from .paths import env_dir

    base = env_dir("APPDATA")
    return Path(base) / _APP_NAME / "config.json"


def _default_config() -> dict:
    cfg = {
        "theme_mode": "system",
        "accent": "#4a6cff",
        "schedule_dark_at": "18:00",
        "schedule_light_at": "06:00",
        "minimize_to_tray": True,
        "auto_apply_tweaks": False,
        "game_optimize_on_boot": False,
        "network_optimize_on_boot": False,
        "game_session_auto": False,
        "game_session_restore_exit": True,
        # 用户拍板（2026-09-17）：退出回切网络/网卡默认开启；开机自启/DRS 除外全推
        "game_session_restore_network": True,
        "game_session_restore_adapter": True,
        "confirm_on_exit": False,
        #: 精简模式（2026-10-19，用户的「界面过于繁杂」需求）：默认收起系统优化页里
        #: 两个专家标签（前台窗口调度 / 应用与防护），并在页内留一行提示去哪打开。
        #: 环境变量 CHUDONG_SIMPLE_MODE 可强制覆盖（门禁要按全量界面测量与走查）。
        "simple_mode": True,
        # 用户拍板（2026-10-02）：Defender 相关操作**保留在默认包里但加护栏** ——
        # 默认关闭，须在设置页显式开启才可见可点。开启点有三处真实读取：
        # system_tools.defender_set_pause（引擎层拒绝）、tab_apptools（不构造控件）、
        # cleanup/scanner（过滤掉 defender_quar 目标）。不是装饰性开关。
        "advanced_defender": False,
        "gpu_monitor_index": 0,
        "log_level": "INFO",
        "backup_dir": "",
        # T93：调度自动化总开关（默认关；仅应用内轮询，不写 Windows 计划任务）
        "scheduler_enabled": False,
        # 退出时是否把「本工具改过且仍在运行」的进程调度恢复原值。
        # 默认 **False = 只如实报告**（用户拍板 2026-10-05）：游戏还开着的时候
        # 把亲和性抽掉，比留着更糟。本键唯一的读点在
        # `core/framework/lifecycle.py::restore_sched_rules` 的 `restore=None` 分支；
        # 托盘「退出并恢复调度状态」传 `restore=True` **绕过本键**，是一次性动作而非设置。
        "sched_restore_on_exit": False,
        # 启动时回收「已退出进程留下的改动前快照」（`modules/sched/engine.py::prune_dead`）。
        # 默认 **True**：那份记录对已退出的进程没有任何用处，留着只会让清单变长、
        # 并抬高 pid 撞上陌生实例的概率（ISS-090/091）。给键是因为**这是写盘动作**，
        # 要让人关得掉；唯一读点在 `core/framework/bootstrap.py::startup`。
        "sched_prune_on_boot": True,
        # T117 的 revkit 发布口径由页内 DISCLAIMER 文案承载；这里**不放**配置键。
        # 曾加过 "revkit_enabled": True 作占位，但它没有任何读取点，只会出现在
        # 导出/重置的 config.json 里，让手改配置的人以为它能开关某功能（ISS-050）。
    }
    for kind, key in _POLL_KIND_KEYS.items():
        cfg[key] = POLL_INTERVAL_DEFAULTS_MS[kind]
    return cfg


def poll_interval_ms(kind: str) -> int:
    """返回监控轮询间隔（毫秒）。``kind`` ∈ net/monitor/gpu/gs。

    默认取 :data:`POLL_INTERVAL_DEFAULTS_MS`；config 可覆盖；下限
    :data:`POLL_INTERVAL_MIN_MS`，避免误配导致忙等。
    """
    default = POLL_INTERVAL_DEFAULTS_MS.get(kind, 5000)
    key = _POLL_KIND_KEYS.get(kind, f"poll_interval_{kind}_ms")
    try:
        v = get(key, default)
        return max(POLL_INTERVAL_MIN_MS, int(v if v is not None else default))
    except Exception:
        return default


#: 已废弃的配置键：``键 -> 废弃版本与原因``。
#:
#: 为什么需要**机制**而不是手删一行：``get_config()`` 是 ``defaults.update(磁盘数据)``，
#: 磁盘上多出来的键会永久存活。只删默认值 ⇒ 新机器干净、**老用户 config.json 里的僵尸键
#: 还在**，而且「重置/导出配置」会把 `_default_config()` 之外的磁盘键一起带走，
#: 让已废弃的键在用户的文件里躺一辈子（ISS-050 的第一版修复就停在这儿）。
_REMOVED_KEYS: dict[str, str] = {
    "revkit_enabled": "v1.2.61 废弃（ISS-050：全仓无读取点，只会误导手改配置的人）",
    # v1.2.9 删「最近使用」功能时只删了 getter/setter，注释写着"无需迁移"——那时没有
    # 剪除机制，"忽略"就等于让这枚键在玩家文件里躺一辈子。实测本机它还在（8 条页面名）。
    "recent": "v1.2.9 起无读取点（ISS-053：当年注释写「无需迁移」，现在真清掉）",
    # 开机自启的**真值**是 HKCU\...\Run 下那个值名存不存在，界面也是读注册表
    # （`is_startup_launch_enabled()`）。配置里这份从写入那天起就没有任何读取点
    # （死代码清点 2026-10-16），留着只会让人以为"改文件就能开关自启"。
    "startup_launch": "v1.2.99 起无读取点：注册表才是唯一真相源，配置这份是第二份",
}

_pruned_keys_done = False        # 每次进程最多回写一次，避免加载路径上反复落盘

#: 置 1 时**整套废弃键剪除机制完全不生效**（既不回写也不内存剪除）。
#: 为什么不是"只挡回写"：实测 `run_all --all` 里 `verify_indicator_accent` 会经
#: `theme.apply()` 走到一次合法的 `set_config`，那次写入会把"内存里已剪掉"的键
#: 顺带从磁盘带走——所以只挡回写挡不住。语义改成"测试进程里这套机制等于不存在"，
#: 才是能对外声明的保证；被抑制的会话里僵尸键仍在字典中，但没有任何代码读它，无害。
#: 实测四个 verify（feature_smoke / indicator_accent / write_paths /
#: feedback_walkthrough）都会加载真实 APPDATA 下的配置，因为它们**故意**跑在
#: 真实目录下（有些脚本要核对真实目录指纹）。
_FLUSH_SUPPRESSED = os.environ.get("CHUDONG_NO_CONFIG_FLUSH") == "1"


def _prune_removed(data: dict) -> list[str]:
    """就地剪掉已废弃键，返回被剪掉的键名。"""
    gone = [k for k in _REMOVED_KEYS if k in data]
    for k in gone:
        data.pop(k, None)
    return gone


def _write_config(cfg: dict) -> bool:
    """原子写整个配置字典 —— **唯一实现是 :func:`core.jsonstore.save_json`**（ISS-148）。

    这里原先自己写过一份「固定名 ``config.json.tmp`` + ``os.replace``」，`reset_config`
    与 `import_config` 又各抄了一份。三份副本比公共原语少了两样东西：
    ① 临时文件是**定名**的，两个写者并发就会写同一个 `.tmp` 再各自 replace；
    ② 没有 ``fsync``，而 jsonstore 的 docstring 明写它存在的理由就是
    「避免崩溃/断电把备份写成半截 JSON 后被静默当成无备份」—— 配置同样是不能丢的那份。
    （ISS-108 那条教训的原文就是"一条安全判据被复制四次，就等于允许第五份是瞎的"。）

    部分机器 ``AppData\\Roaming`` 被网络/同步重定向，同目录建临时文件可能失败或挂起：
    那种情况下回退为直接写（原实现路径），直接写也带 fsync。

    **返回是否真的落盘**。原来返回 ``None``，于是 `set_config` 写失败只有日志，
    设置页照样弹「设置已保存」—— 那是本仓反复登记过的同一族缺陷
    （ISS-058/026 那一族："界面说的比实现强"），只是这次落在最不起眼的地方：配置。
    """
    path = _config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("配置目录建不出来 %s: %s", path.parent, exc)
        return False
    try:
        save_json(str(path), cfg, indent=2)
        return True
    except OSError as exc:
        # 原子写不成（重定向目录/权限/临时文件建不出来）才退回直接写
        logger.warning("配置原子写失败，退回直接写：%s: %s", type(exc).__name__, exc)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError as exc:
        logger.warning("配置写入失败（原子写与直接写都不成）：%s: %s",
                       type(exc).__name__, exc)
        return False


def get_config() -> dict:
    """Return a copy of the persisted configuration.

    **交出去的是深拷贝**（ISS-149）：改返回值里的任何一层都不会污染 `_cache`，
    也不会被下一次 `set_config` 顺带写上磁盘。旧文案写的是"浅拷贝；嵌套 list/dict
    若被原地修改会污染缓存"—— 那既比实现悲观（一级容器其实拷过），又把责任推给调用方
    （"关键列表请走 get_favorites 等专用 getter"）。现在由边界保证，专用 getter 仍然保留，
    它们额外做的是类型规范化（`_string_list` 防御旧格式），不再是防串数据。
    """
    global _cache, _pruned_keys_done
    if _cache is not None:
        return _copy_cfg(_cache)
    path = _config_path()
    data = None
    try:
        if path.exists():
            with open(path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
    except Exception as exc:
        logger.warning("Could not read config: %s", exc)
    defaults = _default_config()
    pruned: list[str] = []
    if data:
        # 抑制模式下**整套机制不生效**（连内存剪除都不做）：只挡"回写"是不够的——
        # 实测 `verify_indicator_accent` 会通过 theme.apply() 走到一次合法的
        # `set_config`，那次写入会把"已在内存里被剪掉"的键顺带从磁盘带走。
        # 语义改成"测试进程里这套机制等于不存在"，才是可声明的保证。
        # 被抑制的会话里僵尸键仍在字典中，但没有任何代码读它，无害。
        if not _FLUSH_SUPPRESSED:
            pruned = _prune_removed(data)
        defaults.update(data)
    _cache = defaults
    if pruned and not _pruned_keys_done:
        # 只在真剪掉东西时回写一次：加载路径上无谓落盘会把每次启动变成一次磁盘写。
        _pruned_keys_done = True
        try:
            _write_config(_copy_cfg(defaults))
            logger.info("已剪掉废弃配置键：%s", "、".join(pruned))
        except Exception as exc:  # noqa: BLE001 - 回写失败不影响本次读取结果
            logger.warning("废弃配置键回写失败（内存里已剪除，磁盘仍残留）：%s", exc)
    return _copy_cfg(defaults)


def _copy_cfg(src):
    """配置值的**深拷贝**（ISS-149）。

    以前只拷一级容器（`dict(src)` + 每个 list/dict 复制一层），于是还剩两条真实缝隙：
    ① 二层结构（`import_config` 可以从文件里带进来任意 JSON；今后任何一个
      「list[dict]」形状的配置键都会中）——`out[k] = list(v)` 里的 dict 元素仍是共享的；
    ② `set_config(key, value)` 把**调用方那个对象本身**存进 `_cache`，
      调用方之后再改它，内存里的配置就无声变了，而下一次 `set_config(别的键)`
      会把改过的内容写上磁盘（配置在无人调用时被改掉，是这里最坏的一种形状）。
    现在两个方向都过这道拷贝：出去的是副本、进来的也是副本。
    现存两个容器调用点（`nav_collapsed` 的 `sorted(...)`、`set_favorites` 的 `list(...)`）
    本来就各自拷过，所以本条**修的是缝隙而不是在产故障**；但那个保证过去靠调用方记得拷，
    现在由边界给。
    """
    return copy.deepcopy(src)


def set_config(key: str, value) -> bool:
    """Persist a single key, leaving other values intact.

    原子写逻辑抽在 :func:`_write_config`（废弃键回写也走它），避免两处各写一份
    临时文件 + ``os.replace`` 的实现、日后只改一处而另一处漏改。

    **返回是否落盘成功**（``False`` = 调用方**不许**说"已保存"）。
    内存里的 `_cache` 仍照常更新，所以界面当场看着是对的 —— 正因如此，
    不把失败报出去就等于让用户在重启后才发现设置回滚了。

    存进去的值先做一份深拷贝（ISS-149）：否则调用方之后改自己那个 list/dict，
    `_cache` 就无声跟着变，而下一次 `set_config(别的键)` 会把改过的内容写上磁盘 ——
    等于"配置在没人调用时被改掉"。
    """
    global _cache
    try:
        cfg = get_config()
        cfg[key] = _copy_cfg(value)
        ok = _write_config(cfg)
        _cache = cfg
        if not ok:
            logger.warning("配置项 %r 没能写入磁盘", key)
        return ok
    except Exception as exc:
        logger.warning("Could not write config key %r: %s", key, exc)
        return False


def get(key: str, default=None):
    """Read a single configuration value."""
    return get_config().get(key, default)


def _string_list(value, default=None) -> list[str]:
    """规范化配置中的字符串列表（防御旧格式）。"""
    if isinstance(value, list):
        return [str(x) for x in value]
    return default if default is not None else []


def get_favorites() -> list[str]:
    """返回收藏的页面标题列表。"""
    return _string_list(get_config().get("favorites"), [])


def set_favorites(items: list[str]) -> None:
    set_config("favorites", list(items))


# 注：``get_recents`` / ``set_recents`` 已随 v1.2.9「移除最近使用」一并删除，
# 全仓已无调用方。当年这里写的是"旧配置里的 ``recent`` 键会被 get_config 忽略，
# **无需迁移**"——那句话只对了一半：忽略 ≠ 清掉，磁盘上多出来的键在
# ``defaults.update(磁盘数据)`` 下会永久存活。v1.2.63 起该键登记进
# :data:`_REMOVED_KEYS`，由加载路径真正剪除并回写（ISS-053）。


def set_startup_launch(enabled: bool) -> dict:
    r"""Enable or disable launching the app on Windows login.

    Uses the standard ``HKCU\...\Run`` registry key so no additional
    permissions are required.
    """
    import sys
    import winreg

    try:
        # winreg 键支持上下文管理器：异常时自动关闭句柄。
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                # 打包后 sys.executable 即用户实际运行的 exe 真实路径，直接注册。
                # 源码运行时 sys.executable 是 python.exe，必须连同入口脚本一起注册，
                # 否则自启动只会拉起一个空解释器（旧实现按同目录猜同名 exe，
                # 既可能命中无关文件，也会退化成只注册 python.exe）。
                if getattr(sys, "frozen", False):
                    cmd = '"%s"' % os.path.abspath(sys.executable)
                else:
                    entry = os.path.abspath(sys.argv[0])
                    cmd = '"%s" "%s"' % (os.path.abspath(sys.executable), entry)
                winreg.SetValueEx(key, _APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(key, _APP_NAME)
        return {"ok": True, "msg": "已启用开机自启动" if enabled else "已取消开机自启动"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def is_startup_launch_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_QUERY_VALUE,
        ) as key:
            winreg.QueryValueEx(key, _APP_NAME)
        return True
    except Exception:
        return False


def _disk_fail(what: str) -> dict:
    """reset / import 两条路径共用的「没落盘」返回。

    刻意收成一处：两处各写一份 `{"ok": False, "msg": ...}` 会让 R2 / R2b 两条契约棘轮
    各多 1（收敛私有原子写顺手把契约债涨了，那是**用抬基线换重构**，本仓明令禁止）。
    文案统一，是为了不再把底层异常串（多半是英文 WinError）直接端给用户（ISS-140 同族）。
    """
    return {"ok": False, "msg": f"{what}失败：配置没能写进磁盘（详见日志）"}


def reset_config() -> dict:
    """Reset persisted configuration to defaults (keeps backup files).

    写入统一走 :func:`_write_config`（ISS-148）。**返回文案有意的变化**，如实登记：
    原来写盘失败会把底层异常字符串原样当提示返回，现在是统一的中文提示 ——
    判断依据（成败）没变，只是不再把内部错误串端给用户。
    """
    global _cache
    defaults = _default_config()
    if not _write_config(defaults):
        return _disk_fail("恢复默认")
    _cache = defaults
    return {"ok": True, "msg": "设置已恢复为默认"}


def export_config(to_path: str) -> dict:
    try:
        cfg = get_config()
        with open(to_path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
        return {"ok": True, "msg": f"已导出配置到 {to_path}"}
    except Exception as exc:
        return {"ok": False, "msg": str(exc)}


def import_config(from_path: str) -> dict:
    """从文件导入整份配置。写入统一走 :func:`_write_config`（ISS-148）。"""
    global _cache
    try:
        with open(from_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"ok": False, "msg": str(exc)}
    if not isinstance(data, dict):
        return {"ok": False, "msg": "配置文件格式不正确"}
    if not _write_config(data):
        return _disk_fail("导入")
    _cache = None  # 导入数据可能缺默认键，下次读取时重新合并
    return {"ok": True, "msg": "已导入配置，部分选项需重启后生效"}
