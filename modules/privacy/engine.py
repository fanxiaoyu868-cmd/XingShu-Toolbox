"""隐私保护：锁定遥测、权限与云同步，避免后台泄露个人数据。

参考 YuqiEngine（宇奇引擎）功能矩阵「隐私保护」模块实现思路，clean-room
按烬工具箱的 TweakDef 模式重写。全部为注册表写入 + 备份可恢复，不涉及
网络/电源策略；「拒绝应用权限」为 HKCU 下 CapabilityAccessManager 的
ConsentStore 值，应用后可在 Windows 设置 → 隐私中单独恢复。

**v1.2.51+ 迁移到 F2 事务层**（新核心框架首个生产调用方）：原先 15 个
apply/restore 各写各的，有三个共同毛病——
1. 多项写入中途失败**不回滚已写项**（如 14 类权限写到第 7 项被拒，前 6 项留在
   Deny 状态，而界面显示"操作失败"，用户以为什么都没动）；
2. `msg` 硬编码"已应用/已恢复"，与 `ok=False` 自相矛盾（`core/tweak_panel.py:242`
   会拼成「操作失败：已应用」）；
3. 无读回校验、无审计落点。
现统一走 `core/framework/write_txn.WriteTxn`：备份（仍用既有 `backup_value` 落盘，
**不另建第二套备份**）→ 写 → 读回比对 → 失败逆序回滚 + 保留备份 → 落一条审计。
`ok` 仍只由返回值/读回决定，`msg` 由 `commit()` 依真实结果生成。
"""
from __future__ import annotations

import winreg

from ...core.framework.write_txn import WriteTxn
from ...core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, read_value
from ...core.tweaks_kit import TweakDef, backup_value, restore_value, run_elevated_if_needed
from ...core.verify_probe import verify_reg_entries
from ..tweaks.rt._privacy import (
    _telemetry_apply,
    _telemetry_read,
    _telemetry_restore,
    _web_search_apply,
    _web_search_read,
    _web_search_restore,
)

# Windows 应用权限（CapabilityAccessManager ConsentStore）列表。
# 每一项对应「设置 → 隐私」中的一个权限开关，顶层 Value=Deny 后所有
# UWP 应用对该能力的访问默认被拒绝。
_CAPABILITIES = [
    ("radios", "Wi-Fi / 蓝牙开关"),
    ("chat", "短信 / 聊天"),
    ("email", "邮箱"),
    ("appointments", "日历"),
    ("contacts", "联系人"),
    ("webcam", "相机"),
    ("phoneCall", "拨号"),
    ("phoneCallHistory", "通话记录"),
    ("trustedDevices", "受信任设备"),
    ("activity", "运动数据"),
    ("userDataTasks", "待办事项"),
    ("userNotificationListener", "系统通知"),
    ("userAccountInformation", "账户信息"),
    ("appDiagnostics", "诊断信息"),
]
_CAP_STORE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

# (别名, hive, 子键, 值名, 目标值)：值类型按目标值推导（str→REG_SZ，其余→REG_DWORD），
# 与原实现里逐处手写 winreg.REG_DWORD/REG_SZ 的结果一致。
Entry = tuple[str, int, str, str, object]


def _vtype(value: object) -> int:
    return winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD


def _apply(tweak_id: str, entries: list[Entry], *, need_admin: bool = False) -> dict:
    """按事务写入若干注册表值。任一步失败即回滚已成功项并保留备份。"""
    if need_admin:
        err = run_elevated_if_needed()
        if err:
            return err
    txn = WriteTxn("privacy", f"apply:{tweak_id}")
    for alias, hive, subkey, name, want in entries:
        vt = _vtype(want)
        # 备份仍走既有 backup_value（落盘失败抛 OSError）；txn.backup() 只登记
        # "已有可恢复原值"，让事务层能在缺备份时拒写。备份失败不能让异常逃出
        # 循环——否则 commit() 不会被调用，此前已写入的项就泄漏在系统里。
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
    txn = WriteTxn("privacy", f"restore:{tweak_id}")
    for alias in aliases:
        txn.backup(alias, tweak_id)
        txn.write(alias, lambda t_id=tweak_id, a=alias: restore_value(t_id, a), target=alias)
    res = txn.commit()
    return {"ok": res.ok, "msg": res.msg}


def _write(hive: int, subkey: str, name: str, value: object, vtype: int) -> bool:
    from ...core.registry import write_value

    return write_value(hive, subkey, name, value, vtype)


def _verify_entries(entries: list[Entry], *, requires_reboot: bool = False,
                    state_text: str = "") -> dict:
    return verify_reg_entries(entries, requires_reboot=requires_reboot, state_text=state_text)


# --- 以下 15 项只声明"改哪些值"，写入/回滚/审计由 _apply/_restore 统一承担 -----
_ADV = r"SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo"
_CORTANA = r"SOFTWARE\Policies\Microsoft\Windows\Windows Search"
_LIC = r"SOFTWARE\Policies\Microsoft\Windows NT\CurrentVersion\Software Protection Platform"
_APPCOMPAT = r"SOFTWARE\Policies\Microsoft\Windows\AppCompat"
_SYNC = r"SOFTWARE\Policies\Microsoft\Windows\SettingSync"
_CLOUD = r"SOFTWARE\Policies\Microsoft\Windows\CloudContent"
_PRIVACY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Privacy"
_WER = r"SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting"
_INPUT_U = r"SOFTWARE\Microsoft\InputPersonalization"
_INPUT_M = r"SOFTWARE\Policies\Microsoft\InputPersonalization"
_ONEDRIVE = r"SOFTWARE\Policies\Microsoft\Windows\OneDrive"

_ADVERTISING: list[Entry] = [
    ("e1", HKCU, _ADV, "Enabled", 0),
    ("e2", HKCU, _ADV, "Id", "00000000-0000-0000-0000-000000000000"),
]
_CORTEX: list[Entry] = [("e1", HKLM, _CORTANA, "AllowCortana", 0)]
_LICENSE: list[Entry] = [("e1", HKLM, _LIC, "NoGenTicket", 1)]
_COMPAT: list[Entry] = [("e1", HKLM, _APPCOMPAT, "DisableUAR", 1)]
_INVENTORY: list[Entry] = [("e1", HKLM, _APPCOMPAT, "DisableInventory", 1)]
_AIT: list[Entry] = [("e1", HKLM, _APPCOMPAT, "AITEnable", 0)]
_SYNC_EN: list[Entry] = [
    ("e1", HKLM, _SYNC, "DisableSettingSync", 1),
    ("e2", HKLM, _SYNC, "DisableSettingSyncUserOverride", 1),
]
_CLOUD_EN: list[Entry] = [
    ("e1", HKLM, _CLOUD, "DisableWindowsConsumerFeatures", 1),
    ("e2", HKLM, _CLOUD, "DisableWindowsSpotlightFeatures", 1),
    ("e3", HKLM, _CLOUD, "DisableSoftLanding", 1),
]
_TAILORED: list[Entry] = [
    ("e1", HKCU, _PRIVACY, "TailoredExperiencesWithDiagnosticDataEnabled", 0)
]
_WER_ON: list[Entry] = [("e1", HKLM, _WER, "Disabled", 1)]
_HANDWRITING: list[Entry] = [
    ("e1", HKCU, _INPUT_U, "RestrictImplicitInkCollection", 1),
    ("e2", HKCU, _INPUT_U, "RestrictImplicitTextCollection", 1),
]
_SPEECH: list[Entry] = [("e1", HKLM, _INPUT_M, "AllowInputPersonalization", 0)]
_ONEDRIVE_ON: list[Entry] = [("e1", HKLM, _ONEDRIVE, "DisableFileSyncNGSC", 1)]
_COPILOT: list[Entry] = [
    ("e1", HKCU, r"Software\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot", 1),
]
_RECALL: list[Entry] = [
    ("e1", HKCU, r"Software\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis", 1),
]
_EDGE_DEBLOAT: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "StartupBoostEnabled", 0),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "BackgroundModeEnabled", 0),
    ("e3", HKLM, r"SOFTWARE\Policies\Microsoft\Edge", "HubsSidebarEnabled", 0),
]
_STORE_AUTO: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\Microsoft\WindowsStore", "AutoDownload", 2),
]
_AI_24H2: list[Entry] = [
    ("e1", HKCU, r"Software\Policies\Microsoft\Windows\WindowsAI", "DisableClickToDo", 1),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableClickToDo", 1),
    ("e3", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "AllowRecallEnablement", 0),
]
_PAINT_AI: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\Paint", "DisableImageCreator", 1),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\Paint", "DisableCocreator", 1),
    ("e3", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\Paint", "DisableGenerativeFill", 1),
]
_NOTEPAD_AI: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\WindowsNotepad", "DisableAIFeatures", 1),
]
_WSAI_FABRIC: list[Entry] = [
    ("WSAIFabricSvc", HKLM, r"SYSTEM\CurrentControlSet\Services\WSAIFabricSvc", "Start", 4),
]
_ACTIVITY_HISTORY: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\System", "EnableActivityFeed", 0),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\System", "PublishUserActivities", 0),
    ("e3", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\System", "UploadUserActivities", 0),
]
_LOCATION_POLICY: list[Entry] = [
    ("e1", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors", "DisableLocation", 1),
    ("e2", HKLM, r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors", "DisableWindowsLocationProvider", 1),
]
_SENSORS: list[Entry] = [
    (svc, HKLM, rf"SYSTEM\CurrentControlSet\Services\{svc}", "Start", 4)
    for svc in ("SensorDataService", "SensrSvc")
]
_CAPS: list[Entry] = [
    (name, HKCU, rf"{_CAP_STORE}\{name}", "Value", "Deny") for name, _ in _CAPABILITIES
]


def _adv_read() -> dict:
    return verify_reg_entries(_ADVERTISING)


def _caps_read() -> dict:
    """全量逐项核验 14 类应用权限 Deny 状态。"""
    return verify_reg_entries(_CAPS)


def _sensor_read() -> dict:
    return verify_reg_entries(_SENSORS)


def _caps_apply() -> dict:
    out = _apply("privacy_caps", _CAPS)
    if out["ok"]:
        # 顶层 Value=Deny 只覆盖"未单独授权"的应用；已在设置中逐应用授权的条目
        # 优先级更高，需用户自行在系统设置中调整。文案如实说明，不做过度承诺。
        out["msg"] = f"{out['msg']}；已单独授权的应用不受影响"
    return out


TWEAKS: list[TweakDef] = [
    TweakDef("privacy_advertising_id", "遥测与上云", "禁用广告 ID",
             "重置广告标识并关闭（Enabled=0 + 全零 ID），阻止跨应用广告跟踪；广告推荐可能不够精准。", "中风险",
             False, _adv_read, lambda: _apply("privacy_adv", _ADVERTISING),
             lambda: _restore("privacy_adv", ["e1", "e2"])),
    TweakDef("privacy_cortana", "遥测与上云", "关闭 Cortana",
             "策略级禁用语音助理与云端收集（AllowCortana=0），减少后台资源占用；无法使用 Cortana 功能。", "低风险",
             True, lambda: _verify_entries(_CORTEX),
             lambda: _apply("privacy_cortana", _CORTEX, need_admin=True),
             lambda: _restore("privacy_cortana", ["e1"])),
    TweakDef("privacy_license_telemetry", "遥测与上云", "阻止许可证遥测",
             "NoGenTicket=1，阻止软件许可状态被周期性上报。", "低风险",
             True, lambda: _verify_entries(_LICENSE),
             lambda: _apply("privacy_lic", _LICENSE, need_admin=True),
             lambda: _restore("privacy_lic", ["e1"])),
    TweakDef("privacy_compat_telemetry", "遥测与上云", "禁用兼容性遥测",
             "DisableUAR=1，阻止兼容性评估数据回传，减少后台 CPU 和磁盘占用。", "低风险",
             True, lambda: _verify_entries(_COMPAT),
             lambda: _apply("privacy_compat", _COMPAT, need_admin=True),
             lambda: _restore("privacy_compat", ["e1"])),
    TweakDef("privacy_sensor_services", "遥测与上云", "禁用传感器服务",
             "停用 SensorDataService / SensrSvc，应用无法获取环境与运动数据；依赖传感器的应用可能异常。", "低风险",
             True, _sensor_read,
             lambda: _apply("privacy_sensor", _SENSORS, need_admin=True),
             lambda: _restore("privacy_sensor", ["SensorDataService", "SensrSvc"])),
    TweakDef("privacy_deny_caps", "遥测与上云", "拒绝应用权限（14 类）",
             "将相机 / 麦克风 / 联系人 / 邮箱 / 日历 / 短信 / 通话 / 账户等 14 类应用权限统一置为拒绝，防止后台偷拍与数据读取；可在设置 → 隐私中单独恢复。", "中风险",
             False, _caps_read, _caps_apply,
             lambda: _restore("privacy_caps", [name for name, _ in _CAPABILITIES])),
    TweakDef("privacy_app_sync", "遥测与上云", "禁用设置/应用同步",
             "策略级关闭设置与应用数据上传到云端；更换设备时需重新配置所有设置。", "低风险",
             True, lambda: _verify_entries(_SYNC_EN),
             lambda: _apply("privacy_sync", _SYNC_EN, need_admin=True),
             lambda: _restore("privacy_sync", ["e1", "e2"])),
    TweakDef("privacy_cloud_content", "遥测与上云", "关闭云推荐内容",
             "禁用消费者体验 / Spotlight / 软推荐等云推送，消除锁屏广告；无法看到 Windows 聚焦壁纸。", "低风险",
             True, lambda: _verify_entries(_CLOUD_EN),
             lambda: _apply("privacy_cloud", _CLOUD_EN, need_admin=True),
             lambda: _restore("privacy_cloud", ["e1", "e2", "e3"])),
    TweakDef("privacy_tailored", "遥测与上云", "关闭定向体验",
             "停止根据诊断数据定制建议与个性化内容，保护隐私。", "低风险",
             False, lambda: _verify_entries(_TAILORED),
             lambda: _apply("privacy_tail", _TAILORED),
             lambda: _restore("privacy_tail", ["e1"])),
    TweakDef("privacy_error_reporting", "遥测与上云", "禁用错误报告",
             "策略级阻止 Windows Error Reporting 上传崩溃 dump；微软无法收集错误信息修复 Bug。", "低风险",
             True, lambda: _verify_entries(_WER_ON),
             lambda: _apply("privacy_wer", _WER_ON, need_admin=True),
             lambda: _restore("privacy_wer", ["e1"])),
    TweakDef("privacy_inventory", "遥测与上云", "停用 Inventory Collector",
             "DisableInventory=1，阻止硬件 / 应用清单被回传。", "低风险",
             True, lambda: _verify_entries(_INVENTORY),
             lambda: _apply("privacy_inv", _INVENTORY, need_admin=True),
             lambda: _restore("privacy_inv", ["e1"])),
    TweakDef("privacy_handwriting", "遥测与上云", "禁止文本/手写收集",
             "RestrictImplicit*Collection=1，阻止输入内容被收集用于改进输入法；输入法个性化学习效果可能下降。", "中风险",
             False, lambda: _verify_entries(_HANDWRITING),
             lambda: _apply("privacy_ink", _HANDWRITING),
             lambda: _restore("privacy_ink", ["e1", "e2"])),
    TweakDef("privacy_cloud_speech", "遥测与上云", "关闭云端语音识别",
             "AllowInputPersonalization=0，禁用语音 / 墨迹上传到云端；语音识别准确度可能下降。", "低风险",
             True, lambda: _verify_entries(_SPEECH),
             lambda: _apply("privacy_speech", _SPEECH, need_admin=True),
             lambda: _restore("privacy_speech", ["e1"])),
    TweakDef("privacy_onedrive", "遥测与上云", "停用 OneDrive 同步",
             "DisableFileSyncNGSC=1，防止文件后台自动上传；文件不会自动备份到 OneDrive。", "低风险",
             True, lambda: _verify_entries(_ONEDRIVE_ON),
             lambda: _apply("privacy_od", _ONEDRIVE_ON, need_admin=True),
             lambda: _restore("privacy_od", ["e1"])),
    TweakDef("privacy_app_impact", "遥测与上云", "关闭应用影响遥测",
             "AITEnable=0，停止 Application Telemetry 引擎，减少后台遥测进程的 CPU 占用。", "低风险",
             True, lambda: _verify_entries(_AIT),
             lambda: _apply("privacy_ait", _AIT, need_admin=True),
             lambda: _restore("privacy_ait", ["e1"])),
    TweakDef("privacy_copilot", "遥测与上云", "禁用 Windows Copilot 助手",
             "策略级关闭 Copilot 侧栏与后台驻留（TurnOffWindowsCopilot=1），节省内存与后台开销。", "低风险",
             True, lambda: _verify_entries(_COPILOT, requires_reboot=True),
             lambda: _apply("privacy_copilot", _COPILOT, need_admin=True),
             lambda: _restore("privacy_copilot", ["e1", "e2"])),
    TweakDef("privacy_recall", "遥测与上云", "禁用 Windows Recall 快照分析",
             "策略级禁止 Recall 屏幕快照回忆与 AI 索引（DisableAIDataAnalysis=1），保护隐私并减少 SSD 写入。", "低风险",
             True, lambda: _verify_entries(_RECALL),
             lambda: _apply("privacy_recall", _RECALL, need_admin=True),
             lambda: _restore("privacy_recall", ["e1", "e2"])),
    TweakDef("privacy_edge_debloat", "遥测与上云", "禁用 Edge 启动增强与后台驻留",
             "策略级关闭 Edge 开机预启动、关闭后继续后台驻留及侧边栏推广，释放闲置内存。", "低风险",
             True, lambda: _verify_entries(_EDGE_DEBLOAT),
             lambda: _apply("privacy_edge_debloat", _EDGE_DEBLOAT, need_admin=True),
             lambda: _restore("privacy_edge_debloat", ["e1", "e2", "e3"])),
    TweakDef("privacy_store_autoupdate", "遥测与上云", "关闭应用商店自动下载与推广",
             "策略级设置 WindowsStore AutoDownload=2，禁止系统后台静默下载推广应用。", "低风险",
             True, lambda: _verify_entries(_STORE_AUTO),
             lambda: _apply("privacy_store_auto", _STORE_AUTO, need_admin=True),
             lambda: _restore("privacy_store_auto", ["e1"])),
    TweakDef("privacy_ai_24h2", "遥测与上云", "禁用 Win11 24H2+ AI 组件 (Click to Do / Recall 策略)",
             "禁用 Click to Do 文本/图像 AI 交互分析并锁定 AllowRecallEnablement=0（参考 Win11Debloat，可还原）。", "低风险",
             True, lambda: _verify_entries(_AI_24H2),
             lambda: _apply("privacy_ai_24h2", _AI_24H2, need_admin=True),
             lambda: _restore("privacy_ai_24h2", ["e1", "e2", "e3"])),
    TweakDef("privacy_paint_ai", "遥测与上云", "禁用画图 (Paint) AI 创作功能",
             "策略级禁用 Paint 的 Image Creator / Cocreator / Generative Fill，减少内置应用 AI 联网与组件开销（可还原）。", "低风险",
             True, lambda: _verify_entries(_PAINT_AI),
             lambda: _apply("privacy_paint_ai", _PAINT_AI, need_admin=True),
             lambda: _restore("privacy_paint_ai", ["e1", "e2", "e3"])),
    TweakDef("privacy_notepad_ai", "遥测与上云", "禁用记事本 (Notepad) AI 功能",
             "策略级设置 DisableAIFeatures=1，关闭 Win11 记事本内的重写/摘要等 AI 菜单与云端调用（可还原）。", "低风险",
             True, lambda: _verify_entries(_NOTEPAD_AI),
             lambda: _apply("privacy_notepad_ai", _NOTEPAD_AI, need_admin=True),
             lambda: _restore("privacy_notepad_ai", ["e1"])),
    TweakDef("privacy_wsai_fabric", "遥测与上云", "禁用 Windows AI 结构服务 (WSAIFabricSvc)",
             "将 WSAIFabricSvc 启动类型设为禁用（Start=4，需重启）；可能影响 Copilot+ / Recall / 局部 NPU 语义特性，可一键还原。", "中风险",
             True, lambda: _verify_entries(_WSAI_FABRIC, requires_reboot=True),
             lambda: _apply("privacy_wsai_fabric", _WSAI_FABRIC, need_admin=True),
             lambda: _restore("privacy_wsai_fabric", ["WSAIFabricSvc"])),
    TweakDef("privacy_activity_history", "遥测与上云", "禁用活动历史与时间线上传",
             "设置 EnableActivityFeed/PublishUserActivities/UploadUserActivities=0（参考 WinUtil，可还原）。", "低风险",
             True, lambda: _verify_entries(_ACTIVITY_HISTORY),
             lambda: _apply("privacy_activity_history", _ACTIVITY_HISTORY, need_admin=True),
             lambda: _restore("privacy_activity_history", ["e1", "e2", "e3"])),
    TweakDef("privacy_location", "遥测与上云", "禁用系统定位与位置传感遥测",
             "策略级设置 DisableLocation=1，禁止应用与系统后台读取设备地理位置（参考 WinUtil，可还原）。", "中风险",
             True, lambda: _verify_entries(_LOCATION_POLICY),
             lambda: _apply("privacy_location", _LOCATION_POLICY, need_admin=True),
             lambda: _restore("privacy_location", ["e1", "e2"])),
    TweakDef("telemetry", "遥测与上云", "关闭 Windows 遥测与诊断总开关",
             "禁用 DiagTrack 诊断跟踪服务并设置 AllowTelemetry=0，从底层停止遥测上报（保留历史备份键，可一键恢复）。", "中风险",
             True, _telemetry_read, _telemetry_apply, _telemetry_restore),
    TweakDef("websearch", "遥测与上云", "关闭开始菜单联网网页搜索",
             "禁用任务栏/开始菜单的 Bing 联网网页搜索与 Cortana 结果，保留本地快速检索（可一键恢复）。", "低风险",
             False, _web_search_read, _web_search_apply, _web_search_restore),
]


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# `_apply`/`_restore` 被 15 个 tweak 共享；这里登记**模板声明**：取第一项
# （_ADVERTISING / "e1"）作实例，逐点形状与现有 txn.write 一致。真实步骤由
# helper 在调用期展开，现有函数体一行未动。
from ...core.framework.descriptor import RISK_MEDIUM, RISK_SAFE
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_apply_operation() -> OperationDescriptor:
    alias, hive, subkey, name, want = _ADVERTISING[0]
    vt = _vtype(want)
    return OperationDescriptor(
        id="privacy.apply.decl",
        module="modules.privacy.engine",
        title="隐私保护注册表优化（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="privacy",
        steps=(OpStep(
            name=name,
            do_write=lambda: _write(hive, subkey, name, want, vt),
            restore=lambda: restore_value("privacy_adv", alias),
            target=alias,
            read_back=lambda: read_value(hive, subkey, name, None),
            expect=want,
            read_before=lambda: read_value(hive, subkey, name, None),
            before=lambda: backup_value("privacy_adv", alias, hive, subkey, name, vt),
        ),),
    )


def _build_restore_operation() -> OperationDescriptor:
    aliases = ["e1"]
    return OperationDescriptor(
        id="privacy.restore.decl",
        module="modules.privacy.engine",
        title="隐私保护注册表优化（restore 模板声明）",
        risk=RISK_SAFE,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="privacy",
        steps=tuple(
            OpStep(
                name=a,
                do_write=lambda a=a: restore_value("privacy_adv", a),
                target=a,
            )
            for a in aliases
        ),
    )


register_operation(_build_apply_operation())
register_operation(_build_restore_operation())
