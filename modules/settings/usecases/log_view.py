r"""设置页「日志查看」卡片的用例层：状态渲染与选项解析（无 Qt）。

C1 的面板接线（``core/log.py`` 的 ``read_tail`` 已入库，本模块是它的显示侧）。
抽出的规则：

* ``status_text``：把 ``read_tail`` 的统计渲染成状态行——**读到了什么、丢了什么、
  是不是只看得到尾部一段**都必须显示（``truncated`` 不写清就是冒充全量）；
* ``level_param``：下拉文案 → ``read_tail(level=...)`` 的实参（"全部" → None）；
* 选项常量（级别 / 行数）——面板与测试引用同一份，改一处不至于两处漂移。

边界：不 import PySide6 / core.ui；不 import core.log（输入是 ``read_tail`` 的统计 dict）。
"""
from __future__ import annotations

#: 级别下拉文案（"全部" = 不过滤）。
LEVEL_OPTIONS = ("全部", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

#: 行数下拉值（read_tail 的 max_lines；它的 TAIL_READ_BYTES 约束下 800 行仍轻）。
LINES_OPTIONS = (100, 200, 400, 800)


def level_param(choice: str) -> str | None:
    """下拉文案 → ``read_tail(level=...)`` 实参；"全部" 不过滤（None）。"""
    return None if choice in ("", "全部") else choice


def status_text(stats: dict) -> str:
    """``read_tail`` 的统计 → 状态行。

    三态：读不到（原因如实显示）/ 截断（**必须**说明只看得到尾部）/ 正常。
    ``dropped_by_level`` 非零时追加被级别滤掉的行数——"没看到"与"被滤掉"是两种事实。
    """
    if not stats.get("exists"):
        return str(stats.get("error") or "日志文件还不存在")
    shown = int(stats.get("shown", 0))
    total = int(stats.get("total", 0))
    parts = [f"显示 {shown} 行"]
    if stats.get("truncated"):
        parts.append(f"（日志较大，只读到尾部一段；尾段共 {total} 行）")
    dropped = int(stats.get("dropped_by_level", 0))
    if dropped:
        parts.append(f"，按级别滤掉 {dropped} 行")
    return "".join(parts) + "。"


def path_text(log_file: str, log_dir: str) -> str:
    """路径行：文件 + 目录两段（目录是给"想去文件夹里看"的人的）。"""
    return f"当前文件：{log_file}\n日志目录：{log_dir}"
