"""桌面体验：改善资源管理器可读性并减少系统干扰提示。

参考 YuqiEngine（宇奇引擎）功能矩阵「桌面体验」模块实现思路，clean-room
按烬工具箱的 TweakDef 模式重写。全部为注册表写入 + 备份可恢复，不涉及
网络/电源策略。

**v1.2.51+ 迁移到 F2 事务层**（模板同 `modules/privacy/engine.py`）：本模块 12 项里有
9 项是**一次写多个值**（如"禁用建议应用"连写 4 个、"禁用时间线"连写 3 个），旧实现
`ok &= write_value(...)` 逐条与运算——中途某条失败时**前面已写的值留在系统里不回滚**，
而界面显示"操作失败"，用户以为什么都没动。现由 `WriteTxn` 统一：备份 → 写 → 读回比对
→ 失败逆序回滚且保留备份 → 落一条审计；`msg` 由真实结果生成，不再出现
「操作失败：已禁用时间线」这种自相矛盾文案。
"""
from __future__ import annotations

import winreg

from ...core.framework.write_txn import WriteTxn
from ...core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, read_value
from ...core.tweaks_kit import TweakDef, backup_value, restore_value, run_elevated_if_needed
from ...core.verify_probe import verify_reg_entries

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

_EXPLORER_ADV = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_POL_SYSTEM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
_POL_EXPLORER = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\Explorer"
_EDGE_ASSIST = r"Software\Microsoft\Edge\GameAssist"
_CDM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
_CLIPBOARD = r"SOFTWARE\Microsoft\Clipboard"
_NOTIF = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Notifications\Settings"
_TASKBAR = (r"SOFTWARE\Microsoft\Windows\CurrentVersion"
            r"\Explorer\Advanced\TaskbarDeveloperSettings")

#: (别名, hive, 子键, 值名, 目标值)。桌面体验全为 REG_DWORD，值类型仍按目标值推导，
#: 与 privacy 共用同一形状，便于后续模块照抄。
Entry = tuple[str, int, str, str, int]


def _vtype(value: object) -> int:
    return winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD


def _apply(tweak_id: str, entries: list[Entry], *, need_admin: bool = False) -> dict:
    if need_admin:
        err = run_elevated_if_needed()
        if err:
            return err
    txn = WriteTxn("desktop", f"apply:{tweak_id}")
    for alias, hive, subkey, name, want in entries:
        vt = _vtype(want)
        # 备份失败不得让异常逃出循环（否则 commit 不会跑、已写项不回滚）。
        try:
            backup_value(tweak_id, alias, hive, subkey, name, vt)
            txn.backup(alias, tweak_id)
        except Exception as exc:  # noqa: BLE001
            txn.reject(name, f"备份失败，已拒绝写入：{type(exc).__name__}: {exc}")
            continue
        txn.write(
            name,
            lambda h=hive, s=subkey, n=name, v=want, t=vt: _write(h, s, n, v, t),
            target=alias,
            restore=lambda t_id=tweak_id, a=alias: restore_value(t_id, a),
            read_back=lambda h=hive, s=subkey, n=name: read_value(h, s, n, None),
            expect=want,
        )
    res = txn.commit()
    return {"ok": res.ok, "msg": res.msg}


def _restore(tweak_id: str, aliases: list[str]) -> dict:
    txn = WriteTxn("desktop", f"restore:{tweak_id}")
    for alias in aliases:
        txn.backup(alias, tweak_id)
        txn.write(alias, lambda t_id=tweak_id, a=alias: restore_value(t_id, a), target=alias)
    res = txn.commit()
    return {"ok": res.ok, "msg": res.msg}


def _write(hive: int, subkey: str, name: str, value: object, vtype: int) -> bool:
    from ...core.registry import write_value

    return write_value(hive, subkey, name, value, vtype)


def _verify_entries(entries: list[Entry], *, requires_reboot: bool = False) -> dict:
    return verify_reg_entries(entries, requires_reboot=requires_reboot)


def _aliases(entries: list[Entry]) -> list[str]:
    return [e[0] for e in entries]


# --- 12 项声明：只写"改哪些值"，写入/回滚/审计交给 _apply/_restore -------------
_HIDDEN: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "Hidden", 1)]
_EXT: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "HideFileExt", 0)]
_THUMB: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "ExtendedUIHoverTime", 1)]
_SOUND: list[Entry] = [("e1", HKLM, _POL_SYSTEM, "DisableStartupSound", 1)]
_LOWDISK: list[Entry] = [("e1", HKCU, _POL_EXPLORER, "NoLowDiskSpaceChecks", 1)]
_EDGE: list[Entry] = [("e1", HKCU, _EDGE_ASSIST, "Enabled", 0)]
_TIPS: list[Entry] = [
    ("e1", HKCU, _CDM, "SoftLandingEnabled", 0),
    ("e2", HKCU, _CDM, "SubscribedContent-338389Enabled", 0),
]
_SUGG: list[Entry] = [
    ("e0", HKCU, _CDM, "OemPreInstalledAppsEnabled", 0),
    ("e1", HKCU, _CDM, "PreInstalledAppsEnabled", 0),
    ("e2", HKCU, _CDM, "PreInstalledAppsEverEnabled", 0),
    ("e3", HKCU, _CDM, "SilentInstalledAppsEnabled", 0),
]
_CLIP: list[Entry] = [("e1", HKCU, _CLIPBOARD, "EnableClipboardHistory", 0)]
_FOCUS: list[Entry] = [("e1", HKCU, _NOTIF, "NOC_GLOBAL_SETTING_TOASTS_ENABLED", 0)]
_ENDTASK: list[Entry] = [("e1", HKCU, _TASKBAR, "TaskbarEndTask", 1)]
_CLASSIC_MENU: list[Entry] = [
    ("e1", HKCU, r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}\InprocServer32", "", ""),
]
_SEARCH_ADS: list[Entry] = [
    ("e1", HKCU, r"SOFTWARE\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", 1),
]
_TB_LEFT: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "TaskbarAl", 0)]
_HIDE_SEARCH: list[Entry] = [
    ("e1", HKCU, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Search", "SearchboxTaskbarMode", 0),
]
_HIDE_TV: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "ShowTaskViewButton", 0)]
_WIDGETS: list[Entry] = [
    ("e1", HKCU, _EXPLORER_ADV, "TaskbarDa", 0),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Dsh", "AllowNewsAndInterests", 0),
]
_THISPC: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "LaunchTo", 1)]
_COMPACT: list[Entry] = [("e1", HKCU, _EXPLORER_ADV, "UseCompactMode", 1)]


TWEAKS: list[TweakDef] = [
    TweakDef("desk_hidden_files", "资源管理器", "显示隐藏文件",
             "在资源管理器中显示带隐藏属性的文件与文件夹，便于排查与整理；隐藏系统文件可见后存在误删风险。", "低风险",
             False, lambda: _verify_entries(_HIDDEN),
             lambda: _apply("desk_hidden", _HIDDEN),
             lambda: _restore("desk_hidden", _aliases(_HIDDEN))),
    TweakDef("desk_file_ext", "资源管理器", "显示文件扩展名",
             "HideFileExt=0，使所有文件始终显示其扩展名，避免伪装文件。", "低风险",
             False, lambda: _verify_entries(_EXT),
             lambda: _apply("desk_ext", _EXT),
             lambda: _restore("desk_ext", _aliases(_EXT))),
    TweakDef("desk_thumb_delay", "资源管理器", "移除缩略图悬停延迟",
             "ExtendedUIHoverTime=1，使任务栏 / 缩略图预览立即出现，操作更流畅。", "低风险",
             False, lambda: _verify_entries(_THUMB),
             lambda: _apply("desk_thumb", _THUMB),
             lambda: _restore("desk_thumb", _aliases(_THUMB))),
    TweakDef("desk_startup_sound", "体验", "禁用启动声音",
             "开机时不播放系统启动声音，适合公共场所或夜间使用。", "中风险",
             True, lambda: _verify_entries(_SOUND, requires_reboot=True),
             lambda: _apply("desk_sound", _SOUND, need_admin=True),
             lambda: _restore("desk_sound", _aliases(_SOUND))),
    TweakDef("desk_low_disk", "体验", "禁用低磁盘空间警报",
             "关闭低磁盘空间提醒，减少重复弹窗；可能掩盖磁盘即将耗尽的风险。", "中风险",
             False, lambda: _verify_entries(_LOWDISK),
             lambda: _apply("desk_lowdisk", _LOWDISK),
             lambda: _restore("desk_lowdisk", _aliases(_LOWDISK))),
    TweakDef("desk_edge_assist", "体验", "禁用 Edge 游戏助手",
             "关闭 Edge 游戏助手覆盖层，避免游戏时 GPU 资源竞争与帧率下降。", "低风险",
             False, lambda: _verify_entries(_EDGE),
             lambda: _apply("desk_edge", _EDGE),
             lambda: _restore("desk_edge", _aliases(_EDGE))),
    TweakDef("desk_tips", "体验", "禁用 Windows 提示",
             "关闭 ContentDeliveryManager 的软推荐与提示内容，减少系统提示干扰。", "中风险",
             False, lambda: _verify_entries(_TIPS),
             lambda: _apply("desk_tips", _TIPS),
             lambda: _restore("desk_tips", _aliases(_TIPS))),
    TweakDef("desk_suggested_apps", "体验", "禁用建议应用",
             "关闭预装、静默安装与 OEM 建议应用入口，避免系统静默推荐或安装应用。", "中风险",
             False, lambda: _verify_entries(_SUGG),
             lambda: _apply("desk_sugg", _SUGG),
             lambda: _restore("desk_sugg", _aliases(_SUGG))),
    TweakDef("desk_clipboard", "桌面记录", "禁用剪贴板历史",
             "关闭剪贴板历史记录功能，保护剪贴板隐私；无法使用 Win+V 历史记录。", "低风险",
             False, lambda: _verify_entries(_CLIP),
             lambda: _apply("desk_clip", _CLIP),
             lambda: _restore("desk_clip", _aliases(_CLIP))),
    TweakDef("desk_focus_assist", "体验", "静默系统横幅通知",
             "设置 NOC_GLOBAL_SETTING_TOASTS_ENABLED=0，关闭桌面全局 Toast 横幅弹窗干扰。", "低风险",
             False, lambda: _verify_entries(_FOCUS),
             lambda: _apply("desk_focus", _FOCUS),
             lambda: _restore("desk_focus", _aliases(_FOCUS))),
    TweakDef("desk_end_task", "体验", "任务栏右键结束任务",
             "在任务栏右键菜单显示「结束任务」，无需打开任务管理器；仅 Windows 11 有效。", "低风险",
             False, lambda: _verify_entries(_ENDTASK),
             lambda: _apply("desk_endtask", _ENDTASK),
             lambda: _restore("desk_endtask", _aliases(_ENDTASK))),
    TweakDef("desk_classic_menu", "体验", "启用 Win11 经典右键菜单",
             "写入用户级 CLSID 开关恢复 Windows 10 完整右键菜单（免二级展开），可一键还原。", "低风险",
             False, lambda: _verify_entries(_CLASSIC_MENU, requires_reboot=True),
             lambda: _apply("desk_cmenu", _CLASSIC_MENU),
             lambda: _restore("desk_cmenu", _aliases(_CLASSIC_MENU))),
    TweakDef("desk_search_ads", "体验", "关闭开始菜单搜索广告建议",
             "DisableSearchBoxSuggestions=1，隐藏任务栏搜索框内的热点词条与联网推荐卡片。", "低风险",
             False, lambda: _verify_entries(_SEARCH_ADS),
             lambda: _apply("desk_searchads", _SEARCH_ADS),
             lambda: _restore("desk_searchads", _aliases(_SEARCH_ADS))),
    TweakDef("desk_taskbar_left", "体验", "任务栏图标靠左对齐（Win11）",
             "TaskbarAl=0，将 Win11 任务栏图标恢复为传统左对齐位置，操作位置固定。", "低风险",
             False, lambda: _verify_entries(_TB_LEFT),
             lambda: _apply("desk_tb_left", _TB_LEFT),
             lambda: _restore("desk_tb_left", _aliases(_TB_LEFT))),
    TweakDef("desk_hide_search", "体验", "隐藏任务栏搜索框",
             "SearchboxTaskbarMode=0，隐藏占用任务栏宽度的搜索框/按钮（按 Win 键打字仍可搜）。", "低风险",
             False, lambda: _verify_entries(_HIDE_SEARCH),
             lambda: _apply("desk_hide_search", _HIDE_SEARCH),
             lambda: _restore("desk_hide_search", _aliases(_HIDE_SEARCH))),
    TweakDef("desk_hide_taskview", "体验", "隐藏任务视图按钮",
             "ShowTaskViewButton=0，隐藏任务栏多余的任务视图图标，释放空间（Win+Tab 仍可用）。", "低风险",
             False, lambda: _verify_entries(_HIDE_TV),
             lambda: _apply("desk_hide_tv", _HIDE_TV),
             lambda: _restore("desk_hide_tv", _aliases(_HIDE_TV))),
    TweakDef("desk_hide_widgets", "体验", "禁用任务栏小组件与资讯",
             "策略级关闭 Win11 小组件弹窗与新闻资讯推送，减少后台 WebView 内存占用。", "低风险",
             True, lambda: _verify_entries(_WIDGETS),
             lambda: _apply("desk_widgets", _WIDGETS, need_admin=True),
             lambda: _restore("desk_widgets", _aliases(_WIDGETS))),
    TweakDef("desk_explorer_thispc", "资源管理器", "资源管理器默认打开「此电脑」",
             "LaunchTo=1，打开文件资源管理器直达磁盘分区列表，跳过「主文件夹 / 快速访问」。", "低风险",
             False, lambda: _verify_entries(_THISPC),
             lambda: _apply("desk_thispc", _THISPC),
             lambda: _restore("desk_thispc", _aliases(_THISPC))),
    TweakDef("desk_compact_explorer", "资源管理器", "启用资源管理器紧凑模式",
             "UseCompactMode=1，收紧 Win11 文件列表多余行间距，单屏展示更多文件。", "低风险",
             False, lambda: _verify_entries(_COMPACT),
             lambda: _apply("desk_compact", _COMPACT),
             lambda: _restore("desk_compact", _aliases(_COMPACT))),
]


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# `_apply`/`_restore` 被 12 个 tweak 共享，逐项 (tweak_id, entries) 在调用期确定。
# 这里登记**模板声明**：取第一项（_HIDDEN / 其别名）作实例，逐点形状与现有
# txn.write 完全一致；真实步骤仍由 helper 现展开，现有函数体一行未动。
from ...core.framework.descriptor import RISK_MEDIUM, RISK_SAFE
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_apply_operation() -> OperationDescriptor:
    alias, hive, subkey, name, want = _HIDDEN[0]
    vt = _vtype(want)
    return OperationDescriptor(
        id="desktop.apply.decl",
        module="modules.desktop.engine",
        title="桌面体验注册表优化（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="desktop",
        steps=(OpStep(
            name=name,
            do_write=lambda: _write(hive, subkey, name, want, vt),
            restore=lambda: restore_value("desk_hidden", alias),
            target=alias,
            read_back=lambda: read_value(hive, subkey, name, None),
            expect=want,
            read_before=lambda: read_value(hive, subkey, name, None),
            before=lambda: backup_value("desk_hidden", alias, hive, subkey, name, vt),
        ),),
    )


def _build_restore_operation() -> OperationDescriptor:
    aliases = _aliases(_HIDDEN)
    return OperationDescriptor(
        id="desktop.restore.decl",
        module="modules.desktop.engine",
        title="桌面体验注册表优化（restore 模板声明）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="desktop",
        steps=tuple(
            OpStep(
                name=a,
                do_write=lambda a=a: restore_value("desk_hidden", a),
                target=a,
            )
            for a in aliases
        ),
    )


register_operation(_build_apply_operation())
register_operation(_build_restore_operation())
