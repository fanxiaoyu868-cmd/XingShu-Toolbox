"""体验微调页（键鼠 + 桌面的聚合面板）。

`ExperiencePanel` 走 PEP 562 惰性属性：包被导入时不再拉起 `panel`（连带 PySide6）。
否则 `core/framework/registry` 在启动期读 `manifest.py` 就会把真面板装进内存，
`_ensure_page` 的懒加载收益白丢。公开用法不变：
`from chudong_toolbox.modules.experience import ExperiencePanel`。
"""
from __future__ import annotations

__all__ = ["ExperiencePanel"]


def __getattr__(name: str):
    if name == "ExperiencePanel":
        from .panel import ExperiencePanel

        return ExperiencePanel
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
