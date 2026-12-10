"""NVIDIA 驱动配置（nProfile）管理。

nProfile = NVIDIA Profile Inspector 导出的驱动级配置文件（.nip，XML 格式）。
本模块负责在本地磁盘扫描这些文件、解析其中的 profile 名称与参数数量，
并交给 NVIDIA Profile Inspector 应用。

扫描目录（存在才扫描，递归查找子目录）：
* ``C:\\Windows\\XExtra\\01-驱动&优化\\NVIDIA\\安装后&配置导入`` —— 常用驱动预设库
* ``D:\\1\\驱动安装后调整`` 等参考目录

注意：.nip 的写入对象是 NVIDIA 驱动的二进制 DRS 数据库（nvdrsdb*.bin），
应用动作必须由 NVIDIA Profile Inspector 完成——工具箱不做二进制改写，
只负责「找到文件 → 打开 Profile Inspector 导入」，避免损坏驱动数据库。
"""
from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET

from ...core.log import get_logger
from ...core.paths import env_dir, local_appdata
from . import df_presets

logger = get_logger()

#: 本机常见的 .nip 参考目录（存在才扫描，递归）
#:
#: 第一项为用户专属目录（内置预设也落到这里），必须排在最前 —— 其余路径是
#: 历史遗留的机器专属目录，在多数机器上并不存在；保留它们仅为向后兼容。
_NPROFILE_DIRS = [
    df_presets.nip_user_dir(),
    r"C:\Windows\XExtra\01-驱动&优化\NVIDIA\安装后&配置导入",
    r"D:\1\驱动安装后调整",
    r"D:\1\图吧工具箱202608\tools\显卡工具\nvidiaProfileInspector",
]

#: NVIDIA Profile Inspector 可执行文件的常见位置（用于打开 .nip）
_INSPECTOR_EXES = [
    r"D:\1\图吧工具箱202608\tools\显卡工具\nvidiaProfileInspector\nvidiaProfileInspector.exe",
]


def _iter_nip_files(root: str):
    """递归遍历目录，产出全部 .nip 文件路径（已排序）。"""
    for dirpath, _dirs, files in os.walk(root):
        for fn in sorted(files):
            if fn.lower().endswith(".nip"):
                yield os.path.join(dirpath, fn)


#: 三角洲 K 模型专属预设：不进入通用 nProfile 列表（由 Champion 卡片单独提供）
_DF_NIP_NAMES = frozenset(df_presets.DF_PRESETS.keys())


def _is_df_reserved_nip(path: str) -> bool:
    """是否为三角洲 K/原模型保留 nip（应从通用驱动预设列表剔除）。"""
    name = os.path.basename(path)
    if name in _DF_NIP_NAMES:
        return True
    # 兼容：文件放在 dfk 专属目录或路径含 K模型/原模型
    with contextlib.suppress(OSError):
        dfk = os.path.normcase(os.path.abspath(df_presets.df_nip_dir()))
        p = os.path.normcase(os.path.abspath(path))
        if p.startswith(dfk + os.sep) or p.startswith(dfk + "/"):
            return True
    low = name.lower()
    return "k模型" in low or "k model" in low or "原模型" in low


def scan_nprofiles() -> list[dict]:
    """扫描参考目录中的 .nip 文件（递归），返回可应用/可导入的配置清单。

    仅把通用内置预设（Dun极意）落到用户目录；**不**再落盘三角洲 K/原模型
    （它们由 Champion 专属卡片管理，避免在「驱动预设」下拉里重复出现）。
    """
    df_presets.materialize_builtin_nip()
    found: list[dict] = []
    seen: set[str] = set()
    for d in _NPROFILE_DIRS:
        if not os.path.isdir(d):
            continue
        try:
            for path in _iter_nip_files(d):
                if path in seen:
                    continue
                if _is_df_reserved_nip(path):
                    continue
                seen.add(path)
                info = parse_nprofile(path)
                found.append(
                    {
                        "path": path,
                        "file": os.path.basename(path),
                        "profiles": info["profiles"],
                        "settings": info["settings"],
                        "source": d,
                    }
                )
        except OSError:
            continue
    return found


def parse_nprofile(path: str) -> dict:
    """轻量解析 .nip XML：返回 profile 名列表与参数总条数。"""
    text = _decode_nip_text(path)
    if not text:
        return {"profiles": [], "settings": 0}
    try:
        root = ET.fromstring(text)
    except Exception as exc:  # noqa: BLE001
        logger.debug("parse_nprofile failed %s: %s", path, exc)
        return {"profiles": [], "settings": 0}
    profiles: list[str] = []
    settings = 0
    for prof in root.findall("Profile"):
        name = prof.findtext("ProfileName") or "未命名配置"
        profiles.append(name)
        settings += len(prof.findall("Settings/ProfileSetting"))
    return {"profiles": profiles, "settings": settings}


def _decode_nip_text(path: str) -> str | None:
    """按字节读取 .nip 并尝试常见编码解码（成功返回文本，失败返回 ``None``）。

    部分 .nip 的 XML 声明与实际编码不一致（声明 utf-16 实为 utf-8），
    因此按字节读取后依次尝试常见编码解码，再从字符串解析。
    """
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-16", "gbk"):
        try:
            candidate = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\x00" in candidate:
            # 含有 NUL 说明不是该编码的正确解码结果（如 utf-8 误解 utf-16）
            continue
        try:
            ET.fromstring(candidate)
            return candidate
        except Exception:  # noqa: BLE001
            continue
    return None


def parse_nprofile_full(path: str) -> list[dict]:
    """完整解析 .nip：返回可直接交给原生引擎的 profile 清单。

    :returns: ``[{"name": str, "exes": [str], "settings": [nvdrs 设置字典]}]``；
        解析失败返回空列表。
    """
    from . import nvdrs

    text = _decode_nip_text(path)
    if not text:
        return []
    try:
        root = ET.fromstring(text)
    except Exception as exc:  # noqa: BLE001
        logger.debug("parse_nprofile_full failed %s: %s", path, exc)
        return []
    out: list[dict] = []
    for prof in root.findall("Profile"):
        name = (prof.findtext("ProfileName") or "").strip()
        exes = [
            (e.text or "").strip()
            for e in prof.findall("Executeables/string")
            if (e.text or "").strip()
        ]
        xml_settings = prof.findall("Settings/ProfileSetting")
        if not name or not xml_settings:
            # 空配置（如「原模型(恢复)」）没有可写内容，跳过
            continue
        # 复用 nvdrs 的 .nip 解析：单 Profile 片段逐个解析
        frag = (
            '<?xml version="1.0" encoding="utf-16"?><ArrayOfProfile>'
            + ET.tostring(prof, encoding="unicode")
            + "</ArrayOfProfile>"
        )
        settings = nvdrs.parse_settings_from_nip(frag)
        if settings:
            out.append({"name": name, "exes": exes, "settings": settings})
    return out


def apply_nprofile_native(path: str) -> dict:
    """用内置 NvAPI 引擎**原生**应用 .nip 预设（不依赖 Profile Inspector）。

    对文件中每个含设置的 Profile：按名定位/创建驱动 Profile，把首个
    可执行文件关联进去（可空 = 全局预设），逐条写入设置；写前自动生成
    可精确回退的快照（见 :func:`restore_native`）。

    :returns: ``{"ok": bool, "msg": str, "applied": int, "profiles": [...],
        "errors": [...]}``
    """
    from . import nvdrs

    ok, err = nvdrs.available()
    if not ok:
        return {"ok": False, "msg": f"原生引擎不可用：{err}", "applied": 0,
                "profiles": [], "errors": [err]}
    if not os.path.isfile(path):
        return {"ok": False, "msg": "配置文件不存在。", "applied": 0,
                "profiles": [], "errors": []}
    profiles = parse_nprofile_full(path)
    if not profiles:
        return {"ok": False, "msg": "该预设没有可写入的设置项。", "applied": 0,
                "profiles": [], "errors": []}
    applied = 0
    errors: list[str] = []
    done: list[str] = []
    save_blocked = False
    for prof in profiles:
        exe = prof["exes"][0] if prof["exes"] else ""
        r = nvdrs.apply_settings(exe, prof["name"], prof["settings"])
        applied += int(r.get("applied", 0))
        errors.extend(r.get("errors", []))
        if r.get("saved") is False:
            save_blocked = True
        done.append(prof["name"])
    msg = f"原生写入完成：{len(done)} 个配置（{applied} 项设置）。"
    if save_blocked:
        msg += (
            "⚠ 但保存到驱动数据库被驱动拒绝——本机驱动存在已知的 DRS 写入故障"
            "（NVIDIA 572.70+，官方 Profile Inspector 同样受影响），"
            "需重置 DRS 库或重装驱动后改动才能生效。"
        )
    elif errors:
        msg += f"（{len(errors)} 项异常）"
    return {
        "ok": applied > 0 and not save_blocked,
        "msg": msg,
        "applied": applied,
        "saved": not save_blocked,
        "profiles": done,
        "errors": errors,
    }


def restore_native(profile_name: str) -> dict:
    """原生还原：按快照把某 profile 最近一次写入精确回退。

    快照中记录「原本不存在」的 SettingID 会被删除（回到驱动默认），
    记录「原有值」的会写回原值——比 NIP 导入空配置的伪还原可靠。

    :returns: ``{"ok": bool, "msg": str, ...}``
    """
    from . import nvdrs

    ok, err = nvdrs.available()
    if not ok:
        return {"ok": False, "msg": f"原生引擎不可用：{err}"}
    snap = nvdrs.latest_snapshot(profile_name)
    if not snap:
        return {
            "ok": False,
            "msg": f"「{profile_name}」没有可还原的原生应用快照。",
        }
    return nvdrs.restore(snap)


def find_inspector() -> str:
    """定位 NVIDIA Profile Inspector 可执行文件（找不到返回空串）。

    依次尝试：已知路径 → 常见安装位置 → 系统 PATH。
    ``_INSPECTOR_EXES`` 里的历史路径在大多数机器上并不存在，若不做后两级
    回退，该功能形同虚设，因此这里补齐了通用查找逻辑。
    """
    for exe in _INSPECTOR_EXES:
        if exe and os.path.isabs(exe) and os.path.isfile(exe):
            return exe
    candidates = [
        os.path.join(
            local_appdata(),
            "Programs", "nvidiaProfileInspector", "nvidiaProfileInspector.exe",
        ),
        os.path.join(
            env_dir("ProgramFiles"),
            "nvidiaProfileInspector", "nvidiaProfileInspector.exe",
        ),
        os.path.join(
            env_dir("ProgramFiles(x86)"),
            "nvidiaProfileInspector", "nvidiaProfileInspector.exe",
        ),
    ]
    for exe in candidates:
        # 必须是绝对路径才允许被执行：变量缺失时 `os.environ.get("ProgramFiles", "")`
        # 拼出的是相对路径，`isfile()` 会按**进程 CWD** 解析 ⇒ 谁在运行目录里放一个
        # `nvidiaProfileInspector\nvidiaProfileInspector.exe` 就能让本工具去执行它
        # （未受控的搜索路径，ISS-082）。
        if exe and os.path.isabs(exe) and os.path.isfile(exe):
            return exe
    found = shutil.which("nvidiaProfileInspector.exe") or ""
    if found:
        # `shutil.which` 在 Windows 上**先搜当前目录**，而双击启动时 CWD 就是本工具的
        # exe 目录 ⇒ 谁在旁边放一个同名 exe，我们就会去执行它。这条一律拒绝，
        # 宁可说"找不到 Inspector"也不执行一个来路不明的同名文件（ISS-082）。
        real = os.path.realpath(found)
        cwd = os.path.realpath(os.getcwd())
        if real == cwd or real.startswith(cwd + os.sep):
            logger.warning("忽略当前工作目录下的同名 Profile Inspector（未受控搜索路径）：%s", real)
            return ""
    return found


def apply_nprofile(path: str) -> dict:
    """应用一个 .nip 配置：优先调用 NVIDIA Profile Inspector 打开导入。

    由于 .nip 需要写 NVIDIA 驱动 DRS 数据库，必须借助 Profile Inspector；
    若本机未找到该工具，则提示用户手动打开文件。
    """
    if not os.path.isfile(path):
        return {"ok": False, "msg": "配置文件不存在。"}
    inspector = find_inspector()
    if not inspector:
        return {
            "ok": False,
            "msg": f"未找到 NVIDIA Profile Inspector。请手动双击 {path} 导入，"
            "或将工具安装到图吧工具箱目录。",
        }
    try:
        subprocess.Popen([inspector, path], close_fds=True)
        return {
            # 中性结论：外部 Inspector 应用结果未知，不得 ok=True 假报成功（ISS-004）
            "ok": False,
            "external": True,
            "msg": "已调用 NVIDIA Profile Inspector 打开配置。请在窗口点击"
            "「Apply changes」；本工具无法确认是否写入驱动成功，结果未知。",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "msg": f"启动 Profile Inspector 失败：{exc}"}
