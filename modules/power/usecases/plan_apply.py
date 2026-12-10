r"""电源页**方案应用**族的用例层：路由决策与结果文案（无 Qt）。

三期第三步"壳卡拆分"第五刀（power 页第二族）。抽的是 `PowerPanel` 里三处判断：

* ``builtin_result_text`` —— 参数化建模应用的结果文案（成功带上"改了什么"对照文本，
  失败**忽略**对照文本——失败时对照没有意义，写进去只会让人以为改动生效了）；
* ``featured_route`` —— "应用精选方案"走哪条路：本地 ``.pow`` 导入 → 回退参数化建模 →
  两条错误路径（方案名不存在 / 文件不存在）。这是一条有分支的产品决策，此前只能
  靠起窗口点按钮验证；
* ``smart_match_text`` —— 智能匹配的状态行。

边界：不 import PySide6 / core.ui；不 import 引擎（``find_file`` 与两份数据表由调用方传入）。
"""
from __future__ import annotations


def builtin_result_text(ok: bool, contrast: str = "") -> str:
    """参数化建模应用的结果文案。

    ``contrast`` 只在成功时使用；失败时即使传了也忽略（与抽取前的分支结构一致）。
    """
    if not ok:
        return "电源模式应用失败"
    return "已应用" + (("\n" + contrast) if contrast else "")


def featured_route(name: str, *, pow_plans, profiles, find_file) -> dict:
    """决定"应用精选方案"走哪条路。

    返回 ``{"action": "pow"|"builtin"|"error", "path": str, "text": str}``：

    * 方案名不在 ``pow_plans`` 里 ⇒ ``error``（"未找到方案：<名>"）；
    * 找到本地 ``.pow`` 文件 ⇒ ``pow`` + 其路径；
    * 没有文件但 ``profiles`` 里有同名配置 ⇒ ``builtin``（回退参数化建模）；
    * 都没有 ⇒ ``error``，文案点名缺哪个文件、让用户去参考目录补。

    ``find_file`` 是"按文件名查本地文件"的注入点（面板传自己的扫描器），
    用例层因此不依赖文件系统与引擎。
    """
    plan = next((p for p in pow_plans if p.get("name") == name), None)
    if plan is None:
        return {"action": "error", "path": "", "text": f"未找到方案：{name}"}
    path = find_file(plan["file"])
    if path:
        return {"action": "pow", "path": path, "text": ""}
    if name in profiles:
        return {"action": "builtin", "path": "", "text": ""}
    return {"action": "error", "path": "",
            "text": f"未找到电源计划文件 {plan['file']}，请确认参考目录中存在该 .pow 文件"}


def smart_match_text(recommendation: str) -> str:
    """智能匹配的状态行文案。"""
    return f"已按智能匹配应用：{recommendation}"
