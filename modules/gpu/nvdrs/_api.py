"""公开业务 API：读/写/删/还原（原样搬移）；.nip XML 侧见 :mod:`._nip_io`。"""
from __future__ import annotations

import json
import os
from datetime import datetime

from ....core.log import get_logger
from ....core.result import Result
from ._bindings import (
    _DWORD,
    _NAME_TO_TYPE,
    _SAVE_DENIED_HINT,
    _ensure_init,
    _status_text,
)
from ._session import (
    _Session,
    _create_application,
    _create_profile,
    _delete_setting,
    _find_profile,
    _get_setting,
    _profile_has_app,
    _profile_info,
    _read_settings,
    _setting_to_dict,
    _write_setting,
    find_profile_by_exe,
)
from ._snapshot import _write_snapshot, snapshot_dir
from ._nip_io import (
    _xml_escape,
    _xml_value,
    export_nip,
    parse_settings_from_nip,
)

logger = get_logger()


def probe_compat() -> dict:
    """**只读**自检：本机驱动是否接受我们标定的结构体尺寸（跨机可用性的判据）。

    ## 为什么需要

    :mod:`._bindings` 的结构体尺寸（``PROFILE=4116`` / ``SETTING=12320``）与
    ``u32CurrentValue``@8220 都是**本机实测标定值**。换卡或换驱动后驱动可能不再
    接受该尺寸，届时所有 DRS 调用一律返回
    ``-9 NVAPI_INCOMPATIBLE_STRUCT_VERSION``。

    **危险之处在于它不报错**：``_find_profile`` 把非 0 码吞成 ``None``、
    ``_profile_info`` 吞成 ``{}`` —— 上层拿到的只是「没读到设置」。于是在一台
    不兼容的机器上，用户看到的是「这个 profile 里没有可优化项」，而不是
    「本机驱动不兼容」。**这是跨机可用性最容易被误判成"功能就这样"的一处。**

    本函数用**与当初标定同一个探针**（``GetProfileInfo``，见 ``_bindings`` 顶部
    注释）把状态码取回来，明确回答"这台机器到底能不能用"。

    与 :func:`._bindings.available` 的分工：那个只看 DLL 与接口指针是否存在
    （绝大多数机器都为真）；本函数看的是**结构体尺寸是否被接受**。

    :returns: ``{ok, compatible, driver, expected, status, status_text, hint}``；
        ``compatible=False`` 时 ``hint`` 给出可操作建议。**不做任何写入**，
        不改任何状态，可重复调用。
    """
    import ctypes

    from . import _bindings as b

    #: 走 `Result` 而不是手写 `{"ok": ...}`：这个字典后面会被逐字段改（hint/status），
    #: 手写形状时 `ok` 与 `msg` 各改各的，最后容易出现"ok=False 但没有任何一句话说明为什么"
    #: —— 那正是 ISS-099 那一族。核心键由构造器保证，附加键照常可改。
    out: dict = Result(ok=False, msg="", extra={
        "compatible": False, "driver": "",
        "expected": {"profile_size": 0, "setting_size": 0},
        "status": None, "status_text": "", "hint": "",
    }).as_dict()

    avail, err = b.available()
    if not avail:
        out["hint"] = err or "DRS 接口不可用（无 NVIDIA 驱动或非 NVIDIA 显卡）"
        return out

    out["expected"] = {
        "profile_size": ctypes.sizeof(b._NvProfile),
        "setting_size": ctypes.sizeof(b._NvSetting),
    }
    # 驱动版本只是附加信息，判定兼容性靠 status；取不到就留空（不编）
    try:
        from ..gpu_registry import enumerate_gpus

        for a in enumerate_gpus() or []:
            if a.get("driver_version"):
                out["driver"] = str(a["driver_version"])
                break
    except Exception as exc:  # noqa: BLE001 - 驱动版本只是附加信息，取不到留空但不静默
        logger.warning("探测驱动版本失败（不影响兼容性判定）：%s: %s",
                       type(exc).__name__, exc)

    with _Session() as sess:
        if not getattr(sess, "_ok", False):
            out["hint"] = getattr(sess, "err", "") or "创建 DRS 会话失败"
            return out
        # 探针用 Base Profile：NVIDIA 预置一定存在，所以任何非 0 返回都不是
        # "找不到"，而是"这次调用本身没被接受"。
        f = b._fn(b._IID_DRS_FIND_PROFILE_BY_NAME, ctypes.c_int32, ctypes.c_void_p,
                  b._UNICODE_STR, ctypes.POINTER(ctypes.c_void_p))
        if f is None:
            out["hint"] = "取不到 FindProfileByName 函数指针"
            return out
        buf = b._UNICODE_STR()
        buf.value = "Base Profile"
        h = ctypes.c_void_p()
        st = int(f(sess.h, buf, ctypes.byref(h)))
        if st != 0:
            out.update(status=st, status_text=b._status_text(st),
                       hint=f"查找 Base Profile 返回 {b._status_text(st)}")
            return out

        g = b._fn(b._IID_DRS_GET_PROFILE_INFO, ctypes.c_int32, ctypes.c_void_p,
                  ctypes.c_void_p, ctypes.POINTER(b._NvProfile))
        if g is None:
            out["hint"] = "取不到 GetProfileInfo 函数指针"
            return out
        prof = b._NvProfile()
        prof.version = b._make_version(b._NvProfile)
        st2 = int(g(sess.h, h, ctypes.byref(prof)))
        out.update(status=st2, status_text=b._status_text(st2))

        if st2 == 0:
            raw = prof.profileName if isinstance(prof.profileName, str) else str(prof.profileName)
            name = (raw or "").split("\x00")[0]
            if name:
                out.update(ok=True, compatible=True)
            else:
                out["hint"] = ("结构体尺寸被接受，但 profileName 读出来为空 ⇒ "
                               "字段偏移可能已变化，读到的值不可信")
            return out

        if st2 == -9:                     # NVAPI_INCOMPATIBLE_STRUCT_VERSION
            out["hint"] = (
                f"本机驱动不接受标定的结构体尺寸（PROFILE="
                f"{out['expected']['profile_size']}）。DRS 读写在本机**不可用** —— "
                "这不是「没有可优化项」，而是接口不兼容；换驱动后需按 "
                "modules/gpu/nvdrs/_bindings.py 顶部注释的方法重新标定尺寸与偏移。")
        else:
            out["hint"] = f"GetProfileInfo 返回 {b._status_text(st2)}"
        return out


def is_persisted(result: dict) -> bool:
    """判定一次 DRS 写操作是否**真正落盘**（唯一正确的成功口径）。

    ``apply_settings`` / ``delete_settings`` / ``restore`` 返回的 ``applied`` /
    ``deleted`` 只是**会话内**写入计数：一旦 ``NvAPI_DRS_SaveSettings`` 被驱动
    拒绝（实测 58x 系驱动对非 NVIDIA 签名进程恒返回 -175），会话随即销毁，
    这些内存改动全部丢弃。

    因此调用方**只能**看 ``saved``（或等价的 ``ok``），**禁止**用中文错误串
    匹配判定（见 AGENTS.md §4.5；2026-09-06 曾据此误判，已更正）。

    :param result: 上述任一函数的返回字典
    :returns: 是否已持久化到驱动数据库
    """
    if not isinstance(result, dict):
        return False
    if result.get("saved") is not True:
        return False
    n = int(result.get("applied") or result.get("deleted") or 0)
    return n > 0


# --------------------------------------------------------------------------
# 公开 API
# --------------------------------------------------------------------------
def read_profile(app_exe: str, profile_name: str | None = None) -> dict:
    """读取某个程序（或指定 profile）当前的驱动设置。

    :param app_exe: 可执行文件名，如 ``deltaforceclient-win64-shipping.exe``
    :param profile_name: 已知 profile 名时直接按名查找，省去遍历
    :returns: ``{"ok": bool, "profile": str, "settings": [...], "msg": str}``
    """
    ok, err = _ensure_init()
    if not ok:
        return {"ok": False, "profile": "", "settings": [], "msg": err}
    try:
        with _Session() as sess:
            if not sess._ok:
                return {"ok": False, "profile": "", "settings": [], "msg": sess.err}
            h = _find_profile(sess, profile_name) if profile_name else None
            if h is None:
                h = find_profile_by_exe(sess, app_exe)
            if h is None:
                return {
                    "ok": True,
                    "profile": profile_name or "",
                    "settings": [],
                    "msg": "驱动中尚无该程序的配置（全部为默认值）。",
                }
            info = _profile_info(sess, h)
            return {
                "ok": True,
                "profile": info.get("name") or profile_name or "",
                "settings": _read_settings(sess, h),
                "msg": "",
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("nvdrs.read_profile failed: %s", exc)
        return {"ok": False, "profile": "", "settings": [], "msg": f"读取驱动配置失败：{exc}"}


def read_settings_by_ids(
    app_exe: str, profile_name: str, setting_ids: list[int]
) -> dict:
    """按 SettingID 精确读取某 profile 的当前值。

    本机驱动上 ``EnumSettings`` 不可用（见 :class:`_NvSetting` 文档），
    读取一律走 ``GetSetting``——因此只支持**已知 ID** 的查询，
    这对预设应用/还原场景（ID 集合已知）完全够用。

    :returns: ``{"ok": bool, "msg": str, "values": {id: value-dict}}``；
        不存在的 ID 不出现在 ``values`` 中。
    """
    ok, err = _ensure_init()
    if not ok:
        return {"ok": False, "msg": err, "values": {}}
    try:
        with _Session() as sess:
            if not sess._ok:
                return {"ok": False, "msg": sess.err, "values": {}}
            h = _find_profile(sess, profile_name)
            if h is None:
                return {"ok": True, "msg": "profile 不存在，全部为默认值。", "values": {}}
            values: dict[int, dict] = {}
            for sid in setting_ids:
                s = _get_setting(sess, h, int(sid))
                if s is not None:
                    values[int(sid)] = _setting_to_dict(s)
            return {"ok": True, "msg": "", "values": values}
    except Exception as exc:  # noqa: BLE001
        logger.warning("nvdrs.read_settings_by_ids failed: %s", exc)
        return {"ok": False, "msg": f"读取驱动设置失败：{exc}", "values": {}}


def apply_settings(
    app_exe: str,
    profile_name: str,
    settings: list[dict],
    snapshot_dir_override: str | None = None,
) -> dict:
    """把设置写入驱动，并在写前生成可精确回退的快照。

    :param app_exe: 关联的可执行文件名
    :param profile_name: profile 名；不存在时自动创建
    :param settings: 每项 ``{"id": int, "name": str, "value": ...,
        "type": "dword"|"binary"|"string"|"wstring"}``
    :param snapshot_dir_override: 快照存放目录，默认 :func:`snapshot_dir`
    :returns: ``{"ok", "msg", "applied", "snapshot", "errors"}``
    """
    ok, err = _ensure_init()
    if not ok:
        return {"ok": False, "msg": err, "applied": 0, "saved": False, "snapshot": "", "errors": [err]}
    if not settings:
        return {"ok": False, "msg": "没有需要应用的设置。", "applied": 0, "saved": False, "snapshot": "", "errors": []}

    normalized: list[dict] = []
    for item in settings:
        try:
            entry = dict(item)
            if isinstance(entry.get("type"), str):
                entry["type"] = _NAME_TO_TYPE.get(entry["type"].lower(), _DWORD)
            normalized.append(entry)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "msg": f"设置项格式无效：{exc}",
                "applied": 0,
                "saved": False,
                "snapshot": "",
                "errors": [str(exc)],
            }

    try:
        with _Session() as sess:
            if not sess._ok:
                return {"ok": False, "msg": sess.err, "applied": 0, "saved": False, "snapshot": "", "errors": [sess.err]}
            h = _find_profile(sess, profile_name)
            if h is None:
                h = _create_profile(sess, profile_name)
            if h is None:
                msg = f"无法创建或定位驱动配置「{profile_name}」。"
                return {"ok": False, "msg": msg, "applied": 0, "saved": False, "snapshot": "", "errors": [msg]}
            if app_exe and not _profile_has_app(sess, h, app_exe):
                if not _create_application(sess, h, app_exe):
                    logger.debug("create application failed for %s", app_exe)

            # 1) 先快照：逐项记录修改前的值（不存在记为 absent）
            before: list[dict] = []
            for item in normalized:
                cur = _get_setting(sess, h, int(item["id"]))
                if cur is None:
                    before.append({"id": int(item["id"]), "present": False})
                else:
                    old = _setting_to_dict(cur)
                    before.append(
                        {
                            "id": int(item["id"]),
                            "present": True,
                            "type": old["type"],
                            "value": old["value"],
                        }
                    )

            # 2) 写入
            errors: list[str] = []
            applied = 0
            for item in normalized:
                st = _write_setting(sess, h, item)
                if st != 0:
                    errors.append(f"SettingID {item['id']} 写入失败：{_status_text(st)}")
                else:
                    applied += 1

            # 3) 落盘
            save_st = sess.save()
            saved = save_st == 0
            if not saved:
                errors.append(f"保存驱动设置失败：{_status_text(save_st)}")
                if save_st == -175:
                    errors.append(_SAVE_DENIED_HINT)

            payload = {
                "version": 1,
                "created": datetime.now().isoformat(timespec="seconds"),
                "profile": profile_name,
                "app_exe": app_exe,
                "entries": before,
            }
            snap_path = ""
            if applied and saved:
                try:
                    snap_path = _write_snapshot(
                        payload, snapshot_dir_override or snapshot_dir()
                    )
                except OSError as exc:
                    errors.append(f"快照写入失败（不影响设置生效）：{exc}")

            if applied == 0:
                return {
                    "ok": False,
                    "msg": "没有任何设置成功写入。",
                    "applied": 0,
                    "saved": False if save_st != 0 else saved,
                    "save_status": save_st,
                    "snapshot": snap_path,
                    "errors": errors,
                }
            # save 失败时会话销毁，内存写入全部丢弃——applied 仅表示会话内
            # 写入计数，不能据此宣称成功。ok/saved 必须反映是否真正落盘。
            if not saved:
                return {
                    "ok": False,
                    "msg": (
                        f"会话内写入 {applied}/{len(normalized)} 项到「{profile_name}」，"
                        f"但保存到驱动数据库被拒绝（{_status_text(save_st)}），未持久化。"
                    ),
                    "applied": applied,
                    "saved": False,
                    "save_status": save_st,
                    "snapshot": "",
                    "errors": errors,
                }
            msg = f"已应用并保存 {applied}/{len(normalized)} 项驱动设置到「{profile_name}」。"
            if errors:
                msg += f"（{len(errors)} 项异常）"
            return {
                "ok": not errors,
                "msg": msg,
                "applied": applied,
                "saved": True,
                "save_status": save_st,
                "snapshot": snap_path,
                "errors": errors,
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("nvdrs.apply_settings failed: %s", exc)
        return {"ok": False, "msg": f"应用驱动设置失败：{exc}", "applied": 0, "saved": False, "snapshot": "", "errors": [str(exc)]}


def delete_settings(
    app_exe: str,
    profile_name: str,
    setting_ids: list[int],
    snapshot_dir_override: str | None = None,
) -> dict:
    """删除 profile 上的指定设置（即回到驱动默认），删除前生成快照。

    与 :func:`restore` 配合构成「无快照时的还原」路径：先删（快照留底），
    日后可用快照再写回。

    :returns: ``{"ok", "msg", "deleted", "snapshot", "errors"}``
    """
    ok, err = _ensure_init()
    if not ok:
        return {"ok": False, "msg": err, "deleted": 0, "saved": False, "snapshot": "", "errors": [err]}
    try:
        with _Session() as sess:
            if not sess._ok:
                return {"ok": False, "msg": sess.err, "deleted": 0, "saved": False, "snapshot": "", "errors": [sess.err]}
            h = _find_profile(sess, profile_name)
            if h is None:
                return {
                    "ok": True,
                    "msg": f"驱动配置「{profile_name}」不存在，无需删除。",
                    "deleted": 0,
                    "saved": False,
                    "snapshot": "",
                    "errors": [],
                }
            # 快照：记录删除前的现值
            before: list[dict] = []
            for sid in setting_ids:
                cur = _get_setting(sess, h, int(sid))
                if cur is None:
                    before.append({"id": int(sid), "present": False})
                else:
                    old = _setting_to_dict(cur)
                    before.append(
                        {"id": int(sid), "present": True,
                         "type": old["type"], "value": old["value"]}
                    )
            errors: list[str] = []
            deleted = 0
            for sid in setting_ids:
                st = _delete_setting(sess, h, int(sid))
                if st in (0, -9, -13, -15):
                    deleted += 1
                else:
                    errors.append(f"SettingID {sid} 删除失败：{_status_text(st)}")
            save_st = sess.save()
            saved = save_st == 0
            if not saved:
                errors.append(f"保存驱动设置失败：{_status_text(save_st)}")
                if save_st == -175:
                    errors.append(_SAVE_DENIED_HINT)
            payload = {
                "version": 1,
                "created": datetime.now().isoformat(timespec="seconds"),
                "profile": profile_name,
                "app_exe": app_exe,
                "entries": before,
            }
            snap_path = ""
            try:
                snap_path = _write_snapshot(payload, snapshot_dir_override or snapshot_dir())
            except OSError as exc:
                errors.append(f"快照写入失败：{exc}")
            # 与 apply_settings 同口径：save 失败时会话销毁、删除全部丢弃，
            # deleted 仅是会话内计数，不能据此宣称成功。ok 必须要求真正落盘。
            return {
                "ok": saved and deleted > 0,
                "msg": f"已删除 {deleted}/{len(setting_ids)} 项设置（回到驱动默认）。",
                "deleted": deleted,
                "saved": saved,
                "save_status": save_st,
                "snapshot": snap_path,
                "errors": errors,
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("nvdrs.delete_settings failed: %s", exc)
        return {"ok": False, "msg": f"删除驱动设置失败：{exc}", "deleted": 0,
                "snapshot": "", "errors": [str(exc)]}


def restore(snapshot_path: str) -> dict:
    """按快照精确还原驱动设置。

    还原语义：快照中记录为「原本不存在」的 SettingID 一律**删除**（回到驱动默认）；
    记录为「原有值」的 SettingID 写回原值。这是相比 NIP「导入空配置」的关键改进。

    :param snapshot_path: :func:`apply_settings` 返回的快照文件路径
    :returns: ``{"ok", "msg", "restored", "deleted", "errors"}``
    """
    ok, err = _ensure_init()
    if not ok:
        return {"ok": False, "msg": err, "restored": 0, "deleted": 0, "errors": [err]}
    if not snapshot_path or not os.path.isfile(snapshot_path):
        return {
            "ok": False,
            "msg": f"快照文件不存在：{snapshot_path or '(空路径)'}",
            "restored": 0,
            "deleted": 0,
            "errors": ["snapshot missing"],
        }
    try:
        with open(snapshot_path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        entries = payload.get("entries")
        profile_name = payload.get("profile", "")
        if not isinstance(entries, list) or not profile_name:
            return {
                "ok": False,
                "msg": "快照文件损坏（缺少 entries 或 profile）。",
                "restored": 0,
                "deleted": 0,
                "errors": ["invalid snapshot"],
            }
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "msg": f"读取快照失败：{exc}",
            "restored": 0,
            "deleted": 0,
            "errors": [str(exc)],
        }

    try:
        with _Session() as sess:
            if not sess._ok:
                return {"ok": False, "msg": sess.err, "restored": 0, "deleted": 0, "errors": [sess.err]}
            h = _find_profile(sess, profile_name)
            if h is None:
                return {
                    "ok": True,
                    "msg": f"驱动配置「{profile_name}」已不存在，无需还原。",
                    "restored": 0,
                    "deleted": 0,
                    "errors": [],
                }
            errors: list[str] = []
            restored = deleted = 0
            for entry in entries:
                sid = int(entry.get("id", 0))
                if not sid:
                    continue
                if entry.get("present"):
                    item = {
                        "id": sid,
                        "name": "",
                        "type": _NAME_TO_TYPE.get(str(entry.get("type", "dword")).lower(), _DWORD),
                        "value": entry.get("value"),
                    }
                    st = _write_setting(sess, h, item)
                    if st != 0:
                        errors.append(f"SettingID {sid} 还原失败：{_status_text(st)}")
                    else:
                        restored += 1
                else:
                    st = _delete_setting(sess, h, sid)
                    # 已不存在（-9 / -13）也算达成目标
                    if st not in (0, -9, -13, -15):
                        errors.append(f"SettingID {sid} 删除失败：{_status_text(st)}")
                    else:
                        deleted += 1
            save_st = sess.save()
            saved = save_st == 0
            if not saved:
                errors.append(f"保存驱动设置失败：{_status_text(save_st)}")
                if save_st == -175:
                    errors.append(_SAVE_DENIED_HINT)
            msg = f"已还原：{restored} 项写回原值，{deleted} 项恢复默认。"
            if errors:
                msg += f"（{len(errors)} 项异常）"
            return {
                "ok": saved and not errors,
                "msg": msg,
                "restored": restored,
                "deleted": deleted,
                "saved": saved,
                "save_status": save_st,
                "errors": errors,
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("nvdrs.restore failed: %s", exc)
        return {"ok": False, "msg": f"还原失败：{exc}", "restored": 0, "deleted": 0, "errors": [str(exc)]}


# ---- T108：.nip XML 侧在 _nip_io；本模块名空间已 re-export ----
# export_nip / parse_settings_from_nip / _xml_value / _xml_escape
