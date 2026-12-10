"""文件系统安全原语（本仓唯一一份 reparse 判据）。

为什么单独开这个模块：判据「这个路径**自身**是不是 junction / 符号链接」在产品代码里
一度长成 **4 份私有实现**（`cleanup/scanner.py`、`aceclean/engine.py`、
`tweaks/cleanup.py`、`champion/psocleaner.py`），其中 `psocleaner` 那份写的是
`path.stat()` —— **恒返回 False**，而 `champion/graphics.py::shader_clear`
连一份都没有（枚举子项直接删）。
重复实现本身不是问题，**重复实现里有一份是瞎的**才是问题：两处删除路径看起来都有防护，
实际一处防得住、一处防不住，而读代码的人会按"都有"来推理。
现在这五处使用点全部 `= fsutil.is_reparse_point`（别名，不是各自再抄一遍），
由 `tests/test_reparse_delete_guards.py` 钉住"只有一份"。

三条不可简化的口径（都是本机真 junction 实测出来的）：
* 必须 `os.lstat`：`os.stat` / `Path.stat()` 会解析 junction，读到的是**目标**的属性；
* 不能用 `os.path.islink`：Windows 上对 junction 恒 False（它不是 symlink）；
* 读属性失败按"是链接"处理：宁可跳过也不穿透删除。
"""
from __future__ import annotations

import os

FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_reparse_point(path: str | os.PathLike[str]) -> bool:
    """`path` 自身是否为 reparse point（junction / symlink / mount point）。"""
    try:
        return bool(os.lstat(path).st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, AttributeError):
        return True


def fmt_size(n: int | float) -> str:
    """将字节数格式化为人类可读体积（B / KB / MB / GB / TB）。"""
    val = max(0.0, float(n or 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"
