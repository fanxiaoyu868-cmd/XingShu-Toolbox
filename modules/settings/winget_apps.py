# -*- coding: utf-8 -*-
"""WinGet 装机必备运行库与口碑工具一键部署（ChrisTitusTech/winutil 思路）。

完全调用 Windows 原生 ``winget``，只包含微软官方运行库与高口碑开源/免费装机底座；
所有操作先做只读 ``winget list`` 探测状态，安装使用 ``--silent`` 与协议自动确认。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from ...core.log import get_logger
from ...core.result import Result

logger = get_logger()

CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "Microsoft.VCRedist.2015+.x64",
        "name": "Visual C++ 2015–2022 运行库 (x64)",
        "group": "必备运行库",
        "desc": "绝大多数大型游戏与桌面软件必备的 C++ 运行环境",
        "essential": "1",
    },
    {
        "id": "Microsoft.VCRedist.2015+.x86",
        "name": "Visual C++ 2015–2022 运行库 (x86)",
        "group": "必备运行库",
        "desc": "部分 32 位游戏启动器、老款工具与驱动组件依赖",
        "essential": "1",
    },
    {
        "id": "Microsoft.DotNet.DesktopRuntime.8",
        "name": ".NET 8 桌面运行时",
        "group": "必备运行库",
        "desc": "新一代桌面工具箱、模组管理器与硬件监控软件运行依赖",
        "essential": "1",
    },
    {
        "id": "Microsoft.DirectX",
        "name": "DirectX 最终用户运行时",
        "group": "必备运行库",
        "desc": "补齐 d3dx9 / xinput 等经典 DX9–DX11 游戏缺失 DLL",
        "essential": "1",
    },
    {
        "id": "7zip.7zip",
        "name": "7-Zip 开源压缩工具",
        "group": "装机高效工具",
        "desc": "无广告纯净压缩解包器，右键菜单轻量极速",
        "essential": "",
    },
    {
        "id": "voidtools.Everything",
        "name": "Everything 秒级文件搜索",
        "group": "装机高效工具",
        "desc": "基于 NTFS USN 日志瞬时检索全盘文件",
        "essential": "",
    },
    {
        "id": "Microsoft.PowerToys",
        "name": "Microsoft PowerToys 效率集",
        "group": "装机高效工具",
        "desc": "微软官方窗口分屏、全局取色器与增强搜索工具包",
        "essential": "",
    },
    {
        "id": "CrystalDewWorld.CrystalDiskInfo",
        "name": "CrystalDiskInfo 硬盘健康",
        "group": "硬件验真检测",
        "desc": "读取 NVMe SSD 通电时长、温度与 SMART 健康度",
        "essential": "",
    },
    {
        "id": "TechPowerUp.GPU-Z",
        "name": "GPU-Z 显卡参数验真",
        "group": "硬件验真检测",
        "desc": "验真显卡芯片、显存颗粒、PCIe 通道与传感器负载",
        "essential": "",
    },
    {
        "id": "CPUID.CPU-Z",
        "name": "CPU-Z 处理器与内存验真",
        "group": "硬件验真检测",
        "desc": "查看 CPU 步进、内存双通道时序与主板 BIOS 版本",
        "essential": "",
    },
)


def probe_winget_status() -> dict:
    """只读检测 WinGet 是否可用及目录内各包当前安装情况。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(
            False,
            "未检测到系统自带 WinGet（请先在 Microsoft Store 更新「应用安装程序」）。",
            extra={"winget_available": False, "installed_ids": []},
        ).as_dict()
    try:
        proc = subprocess.run(
            [exe, "list", "--accept-source-agreements"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        installed = [
            item["id"]
            for item in CATALOG
            if item["id"].lower() in out.lower()
        ]
        return Result(
            True,
            f"WinGet 就绪（已识别目录中 {len(installed)}/{len(CATALOG)} 项已安装）。",
            extra={"winget_available": True, "installed_ids": installed},
        ).as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("probe_winget_status failed: %s", exc)
        return Result(
            False,
            f"检测 WinGet 列表失败：{exc}",
            extra={"winget_available": True, "installed_ids": []},
        ).as_dict()


def install_apps(app_ids: list[str]) -> dict:
    """按选中 WinGet ID 顺序静默安装运行库/常用工具。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(False, "当前系统未找到 winget 命令，无法安装。").as_dict()
    valid_ids = {item["id"]: item["name"] for item in CATALOG}
    targets = [aid for aid in (app_ids or []) if aid in valid_ids]
    if not targets:
        return Result(False, "未选择任何有效装机条目。").as_dict()

    done_ok: list[str] = []
    failed: list[str] = []
    for aid in targets:
        cmd = [
            exe, "install", "--id", aid, "-e",
            "--accept-package-agreements", "--accept-source-agreements", "--silent",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode == 0 or "already installed" in out.lower() or "已安装" in out:
                done_ok.append(valid_ids[aid])
            else:
                failed.append(f"{valid_ids[aid]} (exit={proc.returncode})")
        except Exception as exc:  # noqa: BLE001
            logger.warning("winget install %s failed: %s", aid, exc)
            failed.append(f"{valid_ids[aid]} ({exc})")

    if failed:
        return Result(
            bool(done_ok),
            f"已安装 {len(done_ok)} 项；失败 {len(failed)} 项（{'; '.join(failed)}）",
            extra={"installed": done_ok, "failed": failed},
        ).as_dict()
    return Result(
        True,
        f"全部完成：已就绪 {len(done_ok)} 项（{'、'.join(done_ok)}）",
        extra={"installed": done_ok, "failed": []},
    ).as_dict()


_HEADER_HINTS = ("id", "version", "available", "版本", "可用")
_FOOTER_RE = re.compile(r"^\d+\s+(?:upgrades?\s+available|个升级可用)", re.IGNORECASE)


def parse_winget_upgrade_output(text: str) -> list[dict[str, str]]:
    """解析 ``winget upgrade`` 表格文本（兼容中英文表头、进度噪声与末尾统计）。"""
    lines = [ln.replace("\r", "") for ln in (text or "").splitlines()]
    sep_idx = -1
    has_source = False
    for idx, raw in enumerate(lines):
        s = raw.strip()
        if s and set(s) == {"-"} and len(s) >= 20 and idx > 0:
            hdr_low = lines[idx - 1].lower()
            if sum(1 for k in _HEADER_HINTS if k in hdr_low) >= 2:
                sep_idx = idx
                has_source = ("source" in hdr_low) or ("源" in lines[idx - 1])
                break
    if sep_idx < 0:
        return []

    rows: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for raw in lines[sep_idx + 1:]:
        s = raw.strip()
        if not s:
            continue
        if _FOOTER_RE.match(s):
            break
        if s.lower().startswith("the following packages") or s.startswith("以下程序包"):
            break
        cols = [c.strip() for c in re.split(r"\s{2,}", s) if c.strip()]
        min_cols = 5 if has_source else 4
        if len(cols) < min_cols:
            # 宽字符/长名称紧贴 ID 导致列间只剩单空格时，从右向左拆分兜底
            toks = s.split()
            if len(toks) < min_cols:
                continue
            if has_source:
                source = toks[-1]
                available = toks[-2]
                version = toks[-3]
                pkg_id = toks[-4]
                name = " ".join(toks[:-4]).strip()
            else:
                source = ""
                available = toks[-1]
                version = toks[-2]
                pkg_id = toks[-3]
                name = " ".join(toks[:-3]).strip()
        else:
            if has_source:
                name, pkg_id, version, available, source = (
                    " ".join(cols[:-4]), cols[-4], cols[-3], cols[-2], cols[-1]
                )
            else:
                name, pkg_id, version, available = (
                    " ".join(cols[:-3]), cols[-3], cols[-2], cols[-1]
                )
                source = ""
        if not pkg_id or pkg_id.lower() in seen_ids or " " in pkg_id:
            continue
        seen_ids.add(pkg_id.lower())
        rows.append({
            "id": pkg_id,
            "name": name or pkg_id,
            "version": version,
            "available": available,
            "source": source,
        })
    return rows


def probe_winget_upgrades() -> dict:
    """只读执行 ``winget upgrade``，返回可更新软件清单。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(
            False,
            "未检测到系统自带 WinGet（请先在 Microsoft Store 更新「应用安装程序」）。",
            extra={"winget_available": False, "upgrades": []},
        ).as_dict()
    try:
        proc = subprocess.run(
            [exe, "upgrade", "--accept-source-agreements"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        upgrades = parse_winget_upgrade_output(out)
        if upgrades:
            msg = f"检测到 {len(upgrades)} 项可升级软件（只读预览，未做任何修改）。"
        elif proc.returncode == 0 or "no installed package found" in out.lower() or "找不到" in out:
            msg = "当前已装 WinGet 软件均为最新版本。"
        else:
            msg = f"未解析到可升级列表（exit={proc.returncode}）。"
        return Result(
            True,
            msg,
            extra={"winget_available": True, "upgrades": upgrades},
        ).as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("probe_winget_upgrades failed: %s", exc)
        return Result(
            False,
            f"检查 WinGet 更新失败：{exc}",
            extra={"winget_available": True, "upgrades": []},
        ).as_dict()


def upgrade_apps(app_ids: list[str]) -> dict:
    """按选中 WinGet ID 顺序静默升级软件。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(False, "当前系统未找到 winget 命令，无法升级。").as_dict()
    targets = [aid.strip() for aid in (app_ids or []) if isinstance(aid, str) and aid.strip()]
    if not targets:
        return Result(False, "未选择任何可升级软件。").as_dict()

    done_ok: list[str] = []
    failed: list[str] = []
    for aid in targets:
        cmd = [
            exe, "upgrade", "--id", aid, "-e",
            "--accept-package-agreements", "--accept-source-agreements", "--silent",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            if (
                proc.returncode == 0
                or "no applicable upgrade" in out.lower()
                or "没有可用的升级" in out
            ):
                done_ok.append(aid)
            else:
                failed.append(f"{aid} (exit={proc.returncode})")
        except Exception as exc:  # noqa: BLE001
            logger.warning("winget upgrade %s failed: %s", aid, exc)
            failed.append(f"{aid} ({exc})")

    if failed:
        return Result(
            bool(done_ok),
            f"已升级 {len(done_ok)} 项；失败 {len(failed)} 项（{'; '.join(failed)}）",
            extra={"upgraded": done_ok, "failed": failed},
        ).as_dict()
    return Result(
        True,
        f"升级完成：已更新 {len(done_ok)} 项（{'、'.join(done_ok)}）",
        extra={"upgraded": done_ok, "failed": []},
    ).as_dict()


def export_manifest(output_path: str) -> dict:
    """调用 ``winget export`` 导出本机软件 JSON 装机清单。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(False, "当前系统未找到 winget 命令，无法导出清单。").as_dict()
    target = (output_path or "").strip()
    if not target:
        return Result(False, "未指定清单导出路径。").as_dict()
    try:
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
        proc = subprocess.run(
            [exe, "export", "-o", target, "--accept-source-agreements"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and os.path.isfile(target):
            return Result(
                True,
                f"已导出 WinGet 装机清单：{target}",
                extra={"path": target},
            ).as_dict()
        tail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["未知错误"])[-1]
        return Result(False, f"导出装机清单失败（exit={proc.returncode}）：{tail}").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("winget export failed: %s", exc)
        return Result(False, f"导出装机清单异常：{exc}").as_dict()


def import_manifest(input_path: str) -> dict:
    """校验并调用 ``winget import`` 批量恢复 JSON 装机清单。"""
    exe = shutil.which("winget")
    if not exe:
        return Result(False, "当前系统未找到 winget 命令，无法导入清单。").as_dict()
    target = (input_path or "").strip()
    if not target or not os.path.isfile(target):
        return Result(False, "所选装机清单文件不存在。").as_dict()
    try:
        with open(target, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or "Sources" not in data:
            return Result(False, "JSON 格式不是有效的 WinGet 装机清单（缺少 Sources 字段）。").as_dict()
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return Result(False, f"读取或解析装机清单失败：{exc}").as_dict()

    try:
        proc = subprocess.run(
            [
                exe, "import", "-i", target,
                "--accept-package-agreements", "--accept-source-agreements",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            return Result(
                True,
                f"已按清单完成 WinGet 导入：{target}",
                extra={"path": target},
            ).as_dict()
        tail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["未知错误"])[-1]
        return Result(False, f"导入装机清单未全部成功（exit={proc.returncode}）：{tail}").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("winget import failed: %s", exc)
        return Result(False, f"导入装机清单异常：{exc}").as_dict()
