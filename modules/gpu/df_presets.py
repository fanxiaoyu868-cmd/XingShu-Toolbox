"""三角洲行动（Delta Force）内置 NVIDIA 驱动预设（K 模型 / 原模型）。

来源
----
取自「三角洲K模型+显卡型号修改.exe」内嵌的 ``K.nip`` 与 ``B.nip``
（PyInstaller 归档解包所得，NVIDIA Profile Inspector 的 XML 预设格式）。
两者针对同一可执行文件 ``deltaforceclient-win64-shipping.exe``：

* **K 模型** —— 13 项驱动级设置：垂直同步相关、平滑 AFR、DLSS-SR/RR 性能
  模式与预设、DLSS 帧生成开关等。
* **原模型** —— 同名但 ``<Settings />`` 为空，用于把上述设置**还原**。

归属与落盘
----------
本模块把预设分为两份表，分别落到不同目录：

* :data:`DF_PRESETS` —— 三角洲 K 模型 / 原模型，归「三角洲行动优化（champion）」
  模块所有，写到 ``df_nip_dir()``（``%LOCALAPPDATA%\\烬工具箱\\dfk``）。
  该目录**不在**显卡优化通用 nProfile 扫描列表中，因此只在 champion 模块出现。
* :data:`BUILTIN_NIP` —— 显卡优化（dlss）通用 nProfile 内置预设（如 Dun极意
  全局 Base Profile），写到 ``nip_user_dir()``，由 :mod:`.nprofile` 的常规扫描发现。

安全说明
--------
仅写入**用户自己的**配置目录，不触碰系统路径；预设的应用与还原完全依赖
NVIDIA 官方 Profile Inspector 自身的导入机制，可随时用「原模型」还原。

分层（T108）
------------
XML 数据表在 :mod:`._tables`；本模块保留目录/落盘/解析逻辑，并 **re-export**
全部数据符号，旧 import 路径（``from .df_presets import DF_PRESETS`` /
``df_presets._K_MODEL``）不变。
"""
from __future__ import annotations

from ...core import paths
import os

from ...core.log import get_logger
from ._tables import (
    _B_MODEL,
    _DUN_MODEL,
    _K_MODEL,
    BUILTIN_NIP,
    DF_PRESETS,
)

__all__ = [
    "nip_user_dir",
    "df_nip_dir",
    "materialize_builtin_nip",
    "materialize_df_nip",
    "k_model_settings",
    "DF_EXE",
    "DF_PROFILE",
    "DF_PRESETS",
    "BUILTIN_NIP",
    "_K_MODEL",
    "_B_MODEL",
    "_DUN_MODEL",
]

logger = get_logger()

#: 显卡优化通用内置预设的存放目录（用户级，写入安全）
def nip_user_dir() -> str:
    """返回显卡优化通用 .nip 预设的存放目录。"""
    return paths.app_data_path("niprofiles")


#: 三角洲 K 模型专属预设目录（独立于通用 nProfile 扫描列表）
def df_nip_dir() -> str:
    """返回三角洲 K 模型专属 .nip 预设的存放目录（供 champion 模块调用）。"""
    return paths.app_data_path("dfk")


def _materialize(table: dict[str, str], target_dir: str, force: bool = False) -> list[str]:
    """把给定预设表写入 target_dir，返回已写入/已存在的文件路径列表。

    :param force: ``True`` 时即使文件已存在也覆盖（用于预设内容升级）
    :returns: 成功写入或已存在的路径列表；目录创建失败时返回空列表
    """
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        logger.warning("create nip dir failed: %s", exc)
        return []
    written: list[str] = []
    for name, content in table.items():
        path = os.path.join(target_dir, name)
        if os.path.isfile(path) and not force:
            written.append(path)
            continue
        try:
            # 原文件为 UTF-8 BOM（XML 声明写的是 utf-16，属常见不一致，
            # Profile Inspector 可正常读取），保持一致以免导入失败。
            with open(path, "w", encoding="utf-8-sig", newline="\n") as fh:
                fh.write(content)
            written.append(path)
        except OSError as exc:
            logger.warning("write nip failed %s: %s", name, exc)
    return written


def materialize_builtin_nip(force: bool = False) -> list[str]:
    """把显卡优化通用内置预设（Dun极意）写入用户 .nip 目录。"""
    return _materialize(BUILTIN_NIP, nip_user_dir(), force)


def materialize_df_nip(force: bool = False) -> list[str]:
    """把三角洲 K 模型专属预设写入 dfk 目录（供「三角洲行动优化」模块调用）。"""
    return _materialize(DF_PRESETS, df_nip_dir(), force)


# K 模型对应的可执行文件（驱动 profile 关联用）
DF_EXE = "deltaforceclient-win64-shipping.exe"
# K 模型 / 原模型 对应的驱动 profile 名
DF_PROFILE = "Delta Force"


def k_model_settings() -> list[dict]:
    """把内置 K 模型 XML 解析为原生引擎可写的设置列表。

    供 :func:`nvdrs.apply_settings` 直接消费（v1.2.9 起 K 模型不再依赖
    Profile Inspector）。解析失败返回空列表。
    """
    from . import nvdrs

    return nvdrs.parse_settings_from_nip(_K_MODEL)
