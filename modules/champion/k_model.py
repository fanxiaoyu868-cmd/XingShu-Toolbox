"""三角洲 K 模型驱动预设业务层（脱离 Qt，支持 NvAPI DRS 原生写回校验）。"""
from __future__ import annotations

import os

from ...core.result import Result
from ..gpu import df_presets, nprofile

_DRS_SAVE_DENIED_TIP = (
    "本机驱动对第三方进程启用了 DRS 写入限制（NVAPI_ACCESS_DENIED / -175），"
    "官方 NVIDIA Profile Inspector 同样无法保存，属驱动侧外部限制、非本工具缺陷。"
    "重启后、NVIDIA App 完全启动之前的短暂窗口内可能可写，可在该窗口重试。"
)


def probe_k_model() -> dict:
    """只读探测当前 Delta Force 驱动预设命中与快照可用性。"""
    from ..gpu import nvdrs

    ok, err = nvdrs.available()
    if not ok:
        return {"badge": "NvAPI 不可用", "tone": "neutral", "detail": str(err or "未检测到 NvAPI")}
    settings = df_presets.k_model_settings()
    snap = nvdrs.latest_snapshot(df_presets.DF_PROFILE)
    if not settings:
        return {"badge": "预设缺失", "tone": "warn", "detail": "未解析到 K 模型预设项"}
    ids = [s["id"] for s in settings]
    try:
        res = nvdrs.read_settings_by_ids(df_presets.DF_PROFILE, ids)
    except Exception as exc:  # noqa: BLE001
        return {"badge": "读取受限", "tone": "warn", "detail": str(exc)}
    matched = 0
    if isinstance(res, dict) and res.get("ok"):
        got = res.get("values") or res.get("settings") or {}
        if isinstance(got, dict):
            for s in settings:
                val = got.get(s["id"])
                if val is not None and str(val) == str(s.get("value")):
                    matched += 1
        elif isinstance(got, list):
            by_id = {int(item.get("id")): item.get("value") for item in got if isinstance(item, dict) and "id" in item}
            for s in settings:
                if by_id.get(s["id"]) == s.get("value"):
                    matched += 1
    total = len(settings)
    if matched == total:
        return {
            "badge": f"已核验 ({matched}/{total})",
            "tone": "ok",
            "detail": f"DRS 驱动数据库已匹配 {matched}/{total} 项" + (" · 已有快照可还原" if snap else ""),
        }
    if matched > 0:
        return {
            "badge": f"部分命中 ({matched}/{total})",
            "tone": "warn",
            "detail": f"DRS 当前匹配 {matched}/{total} 项" + (" · 已有快照" if snap else ""),
        }
    return {
        "badge": "未应用(默认)" if not snap else "有快照 · 未应用",
        "tone": "accent" if snap else "neutral",
        "detail": f"DRS 匹配 0/{total} 项" + ("（存在历史快照可还原）" if snap else ""),
    }


def apply_k_model() -> dict:
    """原生应用 K 模型（内置 NvAPI 引擎优先，NIP 仅作未知结果兜底）。"""
    from ..gpu import nvdrs

    settings = df_presets.k_model_settings()
    if not settings:
        return Result(ok=False, msg="K 模型预设解析失败。").as_dict()
    ok, _err = nvdrs.available()
    if ok:
        r = nvdrs.apply_settings(df_presets.DF_EXE, df_presets.DF_PROFILE, settings)
        if nvdrs.is_persisted(r):
            msg = r.get("msg", "已应用 K 模型。")
            if r.get("errors"):
                msg += f"（{len(r['errors'])} 项异常）"
            return Result(ok=True, msg=msg).as_dict()
        if r.get("applied"):
            return Result(
                ok=False,
                msg=(
                    f"K 模型未生效：会话内写入 {r.get('applied')} 项，"
                    f"但保存到驱动数据库被拒绝。" + _DRS_SAVE_DENIED_TIP
                ),
            ).as_dict()
        if r.get("errors"):
            return Result(ok=False, msg="；".join(r["errors"][:3])).as_dict()
    paths = df_presets.materialize_df_nip()
    k = next((p for p in paths if "K模型" in os.path.basename(p)), None)
    if not k:
        return Result(ok=False, msg="未找到 K 模型预设文件。").as_dict()
    r = nprofile.apply_nprofile(k)
    return Result(
        ok=False,
        msg=(
            f"{r.get('msg', '已打开外部工具')}。"
            "注意：NIP 回退无法确认是否真正写入驱动数据库，结果未知；"
            "请以新会话读回或驱动面板核对后再认为生效。"
        ),
    ).as_dict()


def restore_k_model() -> dict:
    """还原 K 模型（快照精确回退 → 无快照则删除设置回默认 → NIP 兜底）。"""
    from ..gpu import nvdrs

    ok, _err = nvdrs.available()
    if ok:
        snap = nvdrs.latest_snapshot(df_presets.DF_PROFILE)
        if snap:
            r = nvdrs.restore(snap)
            if r.get("ok") and nvdrs.is_persisted(r):
                return Result(ok=True, msg="K 模型已还原：" + r.get("msg", "")).as_dict()
        else:
            ids = [s["id"] for s in df_presets.k_model_settings()]
            r = nvdrs.delete_settings(df_presets.DF_EXE, df_presets.DF_PROFILE, ids)
            if r.get("deleted") and nvdrs.is_persisted(r):
                return Result(ok=True, msg="K 模型已还原：" + r.get("msg", "")).as_dict()
    paths = df_presets.materialize_df_nip()
    b = next((p for p in paths if "原模型" in os.path.basename(p)), None)
    if not b:
        return Result(ok=False, msg="未找到原模型（恢复）预设文件。").as_dict()
    r = nprofile.apply_nprofile(b)
    return Result(
        ok=False,
        msg=(
            f"{r.get('msg', '已打开外部工具')}。"
            "注意：NIP 回退无法确认是否真正还原，结果未知。"
        ),
    ).as_dict()
