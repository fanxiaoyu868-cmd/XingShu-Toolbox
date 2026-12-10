"""音频优化：降低音频处理延迟，优化游戏音效体验。

参考 YuqiEngine（宇奇引擎）功能矩阵「音频优化」模块实现思路，clean-room
按烬工具箱的 TweakDef 模式重写；所有项均为注册表写入 + 备份可恢复，
不涉及网络/电源策略。部分值需重启或重新登录后生效。

**v1.2.51+ 迁移到 F2 事务层**（模板同 `modules/privacy/engine.py`）：`_sample_rate_apply`
一次写 3 个值（其中两个是 REG_SZ）、`_dword_apply` 也支持多值，旧实现 `ok &=` 逐条与
运算，中途失败**不回滚已写值**；且 msg 恒为"已应用"，失败时面板会拼成
「操作失败：已应用」。现统一走 `WriteTxn`：备份 → 写 → 读回比对 → 失败逆序回滚 → 审计。
值类型由目标值推导（str→REG_SZ，其余→REG_DWORD），与原实现逐处手写的
`winreg.REG_SZ` / `REG_DWORD` 结果完全一致。
"""
from __future__ import annotations

import winreg

from ...core.framework.write_txn import WriteTxn
from ...core.registry import HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, read_value
from ...core.tweaks_kit import TweakDef, backup_value, restore_value, run_elevated_if_needed
from ...core.verify_probe import verify_reg_entries

HKLM, HKCU = HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER

_AUDIO_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Audio"
_AUDIO_TASK = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Audio"
_GAMES_TASK = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games"
_AUDIOSRV = r"SYSTEM\CurrentControlSet\Services\Audiosrv"
_DUCK_KEY = r"SOFTWARE\Microsoft\Multimedia\Audio"

#: (别名, hive, 子键, 值名, 目标值)
Entry = tuple[str, int, str, str, object]


def _vtype(value: object) -> int:
    return winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD


def _write(hive: int, subkey: str, name: str, value: object, vtype: int) -> bool:
    from ...core.registry import write_value

    return write_value(hive, subkey, name, value, vtype)


def _apply(tweak_id: str, entries: list[Entry], *, need_admin: bool = False) -> dict:
    if need_admin:
        err = run_elevated_if_needed()
        if err:
            return err
    txn = WriteTxn("audio", f"apply:{tweak_id}")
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
    txn = WriteTxn("audio", f"restore:{tweak_id}")
    for alias in aliases:
        txn.backup(alias, tweak_id)
        txn.write(alias, lambda t_id=tweak_id, a=alias: restore_value(t_id, a), target=alias)
    res = txn.commit()
    return {"ok": res.ok, "msg": res.msg}


def _verify_entries(entries: list[Entry], *, state_text: str = "") -> dict:
    return verify_reg_entries(entries, state_text=state_text)


def _aliases(entries: list[Entry]) -> list[str]:
    return [e[0] for e in entries]


# --- 7 项声明 --------------------------------------------------------------
_ENH: list[Entry] = [("e1", HKLM, _AUDIO_KEY, "DisableSystemEffects", 1)]
_EXC: list[Entry] = [("e1", HKLM, _AUDIO_TASK, "Priority", 6)]
_SPAT: list[Entry] = [("e1", HKLM, _AUDIO_KEY, "EnableSpatialAudio", 0)]
_BUF: list[Entry] = [("e1", HKLM, _GAMES_TASK, "Latency Sensitive", "True")]
_SRV: list[Entry] = [("e1", HKLM, _AUDIOSRV, "DelayedAutoStart", 0)]
# 别名沿用 "a"/"s"/"sf"：改名会让用户磁盘上既有备份的恢复路径失效
_SR: list[Entry] = [
    ("a", HKLM, _AUDIO_TASK, "Affinity", 0),
    ("s", HKLM, _AUDIO_TASK, "Scheduling Category", "High"),
    ("sf", HKLM, _AUDIO_TASK, "SFIO Priority", "High"),
]
_DUCK: list[Entry] = [("e1", HKCU, _DUCK_KEY, "UserDuckingPreference", 3)]


def _sample_rate_read() -> dict:
    """三项全量核验（Affinity=0 / Scheduling=High / SFIO=High）。"""
    return verify_reg_entries(_SR)


TWEAKS: list[TweakDef] = [
    TweakDef("audio_enhancements", "音频", "禁用音频增强",
             "关闭 Windows 音频增强效果（DisableSystemEffects=1），减少音频处理延迟，声音更真实；失去虚拟环绕声等音效。", "低风险",
             True, lambda: _verify_entries(_ENH),
             lambda: _apply("audio_enh", _ENH, need_admin=True),
             lambda: _restore("audio_enh", _aliases(_ENH))),
    TweakDef("audio_exclusive", "音频", "音频独占模式优先",
             "将 Audio 多媒体任务优先级设为 6，提升音频调度优先级，获得更低延迟的音频输出；独占模式下其他应用无法播放声音。", "低风险",
             True, lambda: _verify_entries(_EXC),
             lambda: _apply("audio_exc", _EXC, need_admin=True),
             lambda: _restore("audio_exc", _aliases(_EXC))),
    TweakDef("audio_spatial", "音频", "禁用空间音效",
             "关闭 Windows Sonic 等空间音效处理（EnableSpatialAudio=0），减少音频延迟；失去 3D 环绕声效果。", "低风险",
             True, lambda: _verify_entries(_SPAT),
             lambda: _apply("audio_spat", _SPAT, need_admin=True),
             lambda: _restore("audio_spat", _aliases(_SPAT))),
    TweakDef("audio_buffer", "音频", "优化音频缓冲区",
             "将 Games 任务 Latency Sensitive 设为 True，降低音频缓冲延迟约 10-20ms；低端声卡可能出现爆音。", "中风险",
             True, lambda: _verify_entries(_BUF),
             lambda: _apply("audio_buf", _BUF, need_admin=True),
             lambda: _restore("audio_buf", _aliases(_BUF))),
    TweakDef("audio_srv_restart", "音频", "禁用音频服务自动重启",
             "关闭 Audiosrv 延迟自动启动（DelayedAutoStart=0），加快音频服务响应，避免游戏音频中断。", "低风险",
             True, lambda: _verify_entries(_SRV),
             lambda: _apply("audio_srv", _SRV, need_admin=True),
             lambda: _restore("audio_srv", _aliases(_SRV))),
    TweakDef("audio_sample_rate", "音频", "优化音频采样率",
             "配置 Audio 多媒体任务调度（Affinity=0 / 调度与 SFIO=High），获得更稳定音质与更低延迟；略微增加 CPU 开销。", "低风险",
             True, _sample_rate_read,
             lambda: _apply("audio_sr", _SR, need_admin=True),
             lambda: _restore("audio_sr", _aliases(_SR))),
    TweakDef("audio_ducking", "音频", "禁用通信音量降低",
             "将 UserDuckingPreference 设为 3，关闭通话时自动压低其他音量的功能，游戏音量不被语音通话影响。", "低风险",
             False, lambda: _verify_entries(_DUCK),
             lambda: _apply("audio_duck", _DUCK),
             lambda: _restore("audio_duck", _aliases(_DUCK))),
]


# --- F6 声明化（C3：只登记进注册表，不接任何执行入口）------------------------
# `_apply`/`_restore` 是被 7 个 tweak 共享的 helper，每个 tweak 的 (tweak_id, entries)
# 在调用期才确定。故这里登记的是**模板声明**：取该模块第一项（_ENH / 其别名）作实例，
# 逐点形状与 _apply/_restore 的 txn.write 完全一致；真实步骤仍由 helper 现展开。
from ...core.framework.descriptor import RISK_MEDIUM, RISK_SAFE
from ...core.framework.operation import (
    OperationDescriptor,
    OpStep,
    register_operation,
)


def _build_apply_operation() -> OperationDescriptor:
    alias, hive, subkey, name, want = _ENH[0]
    vt = _vtype(want)
    return OperationDescriptor(
        id="audio.apply.decl",
        module="modules.audio.engine",
        title="音频注册表优化（apply 模板声明）",
        risk=RISK_MEDIUM,
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="audio",
        steps=(OpStep(
            name=name,
            do_write=lambda: _write(hive, subkey, name, want, vt),
            restore=lambda: restore_value("audio_enh", alias),
            target=alias,
            read_back=lambda: read_value(hive, subkey, name, None),
            expect=want,
            read_before=lambda: read_value(hive, subkey, name, None),
            before=lambda: backup_value("audio_enh", alias, hive, subkey, name, vt),
        ),),
    )


def _build_restore_operation() -> OperationDescriptor:
    aliases = _aliases(_ENH)
    return OperationDescriptor(
        id="audio.restore.decl",
        module="modules.audio.engine",
        title="音频注册表优化（restore 模板声明）",
        risk=RISK_SAFE,       # 按既有磁盘备份还原，不引入新写入面
        requires_admin=True,
        requires_confirm=True,
        supports_dry_run=True,
        category="audio",
        steps=tuple(
            OpStep(
                name=a,
                do_write=lambda a=a: restore_value("audio_enh", a),
                target=a,
            )
            for a in aliases
        ),
    )


register_operation(_build_apply_operation())
register_operation(_build_restore_operation())
