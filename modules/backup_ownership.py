"""备份键 → 归属模块的对照表（ISS-076）。

## 为什么需要这张表

备份台账 `tweaks_backup.json` 的顶层键**不等于** `TweakDef.id`：
`modules/audio/engine.py` 里 id 为 `audio_ducking` 的卡片，备份键是 `audio_duck`
（由 `_apply("audio_duck", _DUCK)` 传进去的 `tweak_id`）。这是**故意的**——
`tweaks/rt/_common.py` 写明"别名与备份键必须与历史一致，改名等于让用户盘上已有的备份失效"。

代价是"这个键还有没有人负责"在代码里没有落点，只能靠跨仓扫文本 + 人眼判断，
于是 2026-10-04 我把它误判成"17 个孤儿键 = 恢复路径断裂"、差点去重键名——
真去重就会让用户已有的恢复依据集体失效。这张表就是为了让那个问题**一次问得出答案**。

## 怎么保证不漂

* 表内容由 AST 派生生成（不是手抄）；
* `tests/verify_backup_key_ownership.py` 每次从源码**重新派生**并双向核对：
  代码里有、表里没有 ⇒ 红（新键没人认领）；表里有、代码里没有 ⇒ 红（表被写成小说）；
* 参数位规则写死在两处且必须一致：`backup_value` / `restore_value` / `_apply` /
  `_restore` / `_save_flag` / `_load_flag` / `_save_extra_backup` / `_save_disabled` 取**首参**，
  `run_txn_apply` / `run_txn_restore` 取**第二个**参数（第一个是 category，
  我第一版就按首参取，于是把 `"rt_game"` 这类 category 当成了键——假阳性）。
* 表里只收**字面量**传进去的键；按变量传键的（`_apply(t.id, ...)`）由 :func:`owned_keys`
  并入全仓 `TweakDef.id` 一起判定。

运行时只读这张表 + `all_defs()`，**不解析源码**（冻结产物里没有 `.py` 可解析）。
"""


class OwnershipUnavailable(RuntimeError):
    """归属信息不完整。此时**不许**对"有没有孤儿键"下任何结论。

    刻意做成异常而不是返回空列表：空列表是一个结论（"全都有人负责"），
    而事实是我们不知道——与 ISS-059「读不到 ≠ 系统默认」同一条纪律。
    """


#: ``产品文件相对路径`` -> 该文件里以字面量传给备份 helper 的键（升序）。
#: 由 tools 侧 AST 派生生成；改动请先改代码，再跑 tests/verify_backup_key_ownership.py。
OWNERS: dict[str, tuple[str, ...]] = {
    'modules/audio/engine.py': (
        'audio_buf', 'audio_duck', 'audio_enh', 'audio_exc',
        'audio_spat', 'audio_sr', 'audio_srv',
    ),
    'modules/desktop/engine.py': (
        'desk_clip', 'desk_cmenu', 'desk_compact', 'desk_edge', 'desk_endtask',
        'desk_ext', 'desk_focus', 'desk_hidden', 'desk_hide_search',
        'desk_hide_tv', 'desk_lowdisk', 'desk_searchads', 'desk_sound',
        'desk_sugg', 'desk_tb_left', 'desk_thispc', 'desk_thumb',
        'desk_tips', 'desk_widgets',
    ),
    'modules/gpu/nvidia.py': (
        'gpu_nv_telem', 'gpu_reg_p0',
    ),
    'modules/network/qos_policy.py': (
        'net_qos_nla',
    ),
    'modules/peripheral/engine.py': (
        'per_usb_queue',
    ),
    'modules/privacy/engine.py': (
        'privacy_activity_history', 'privacy_adv', 'privacy_ai_24h2',
        'privacy_ait', 'privacy_caps', 'privacy_cloud', 'privacy_compat',
        'privacy_copilot', 'privacy_cortana', 'privacy_edge_debloat',
        'privacy_ink', 'privacy_inv', 'privacy_lic', 'privacy_location',
        'privacy_notepad_ai', 'privacy_od', 'privacy_paint_ai', 'privacy_recall',
        'privacy_sensor', 'privacy_speech', 'privacy_store_auto', 'privacy_sync',
        'privacy_tail', 'privacy_wer', 'privacy_wsai_fabric',
    ),
    'modules/sched/msi_mode.py': (
        'sched_msi_mode',
    ),
    'modules/tweaks/rt/_game.py': (
        'fse', 'game_mode', 'game_task', 'gamebar',
        'hags', 'mpo', 'mpo_win11',
        'network', 'qos', 'timer',
    ),
    'modules/tweaks/rt/_privacy.py': (
        'telemetry', 'websearch1',
    ),
    'modules/tweaks/rt/_system.py': (
        'delivery_opt', 'dyn_tick_off', 'fastboot', 'gpu_tdr_delay',
        'hibernate_off', 'lanman_throttling_off', 'lastaccess',
        'maintenance', 'maxuserport', 'mem_compress_off',
        'no_lazy', 'ntfs_8dot3_off', 'nvme_apst_off', 'power_throttling_off',
        'tcp1323', 'usb', 'vbs', 'wpad_off',
    ),
    'modules/tweaks/win32sched.py': (
        'win32sched',
    ),
}

#: 参数位规则（与 tests/verify_backup_key_ownership.py 必须一致，两处都有注释提醒）。
KEY_ARG_INDEX = {
    "backup_value": 0,
    "restore_value": 0,
    "_apply": 0,
    "_restore": 0,
    "_save_flag": 0,
    "_load_flag": 0,
    "_save_extra_backup": 0,
    "_save_disabled": 0,
    "run_txn_apply": 1,
    "run_txn_restore": 1,
}


def literal_keys() -> set[str]:
    """表里的全部字面量键。"""
    return {k for group in OWNERS.values() for k in group}


def owned_keys() -> set[str]:
    """所有"有主人"的备份键 = 表里的字面量键 ∪ 全仓 `TweakDef.id`。

    拿不到卡片清单时抛 :class:`OwnershipUnavailable`：半张清单比没有清单更危险，
    调用方拿它去判孤儿会得到一批假孤儿。
    """
    from .profiles.engine import all_defs

    try:
        defs = all_defs()
    except Exception as exc:  # noqa: BLE001 - 归属不可用要显式上报，不折成"没有主人"
        raise OwnershipUnavailable(f"读取 TweakDef 清单失败：{type(exc).__name__}: {exc}") from None
    if not defs:
        raise OwnershipUnavailable("all_defs() 返回空，def id 侧的归属无法确定")
    return literal_keys() | {d.id for d in defs}


def owner_of(key: str) -> str:
    """这个键归谁。表里没有则答 `"TweakDef id"`（键名就是卡片 id 的那批）。"""
    for path, group in OWNERS.items():
        if key in group:
            return path
    return "TweakDef id"


def unowned_or_unknown(keys) -> tuple[list[str] | None, str]:
    """返回 ``(无主键列表或 None, 说明)``。`None` = 无法判定，**不是"没有孤儿"**。"""
    try:
        owned = owned_keys()
    except OwnershipUnavailable as exc:
        return None, f"无法判定：{exc}"
    return sorted(k for k in keys if k not in owned), (
        f"归属清单来自 {len(OWNERS)} 个模块 + 全仓卡片 id，共 {len(owned)} 个有主键")
