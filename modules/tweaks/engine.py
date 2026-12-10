r"""兼容层：微调基础件已下沉到 ``core/tweaks_kit``（ISS-111，二期收口）。

为什么保留本文件而不直接改全部调用方：

* ``modules/tweaks/rollback_report.py`` 按 ``("tweaks", "tweaks.engine", "_BACKUP_PATH")``
  **属性名**从宿主模块读备份路径（路径只有宿主知道那份，抄第二份就是 ISS-056/057
  的老毛病）——兼容层让这个读取点零改动；
* 冻结产物与外部脚本里可能存在按旧路径 import 的残余；re-export 保证它们
  拿到的是**同一个类/函数对象**，行为与打桩兼容性不变；
* 分层上本文件是服务层 → 基础层（core/tweaks_kit），方向合法。

新代码请直接 ``from ...core.tweaks_kit import ...``；本层不再新增任何逻辑。
真正的业务（系统优化页的面板与各 rt/ 调优项）仍在 tweaks 包内。
"""
from __future__ import annotations

import os

from ...core.tweaks_kit import (  # noqa: F401  re-export 兼容层，见 docstring
    TweakDef,
    _BACKUP_LOCK,
    _BACKUP_PATH,
    _load_backup,
    _save_backup,
    _snapshot_entry,
    backup_value,
    reg_state,
    restore_value,
    run_elevated_if_needed,
)


def open_device_manager() -> None:
    # os.startfile 借助文件关联启动，避免 shell 参与（更安全、无命令行窗口）。
    os.startfile("devmgmt.msc")  # noqa: S606 - 固定字面量，无用户输入


def open_dxdiag() -> None:
    # DirectX 诊断工具：查看 GPU / 驱动 / 系统信息，排查游戏兼容性问题
    os.startfile("dxdiag")  # noqa: S606 - 固定字面量，无用户输入
