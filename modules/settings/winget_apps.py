# -*- coding: utf-8 -*-
"""WinGet 装机必备运行库与口碑工具一键部署（ChrisTitusTech/winutil 思路）。

完全调用 Windows 原生 ``winget``，只包含微软官方运行库与高口碑开源/免费装机底座；
所有操作先做只读 ``winget list`` 探测状态，安装使用 ``--silent`` 与协议自动确认。
"""
from __future__ import annotations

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
