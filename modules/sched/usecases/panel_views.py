r"""sched 页的**用例层**：拓扑文本、追踪行状态标注、进程过滤（无 Qt）。

三期第三步"壳卡拆分"第七刀（sched 页第一族）。抽的都是"读引擎结果 → 拼给
用户看的行"，此前内联在 ``SchedPanel`` 的方法里。

三个边界判据（docstring 引用的 ISS 都有台账）：

* ``topo_text``：CCD 分组三态（有 / AMD 但读取失败 / 非 AMD）、拓扑告警、
  能效等级两态——**读不到要说读不到**；
* ``tracked_notes``：改动前快照的四态标注（未核对 / 已退出 / PID 复用 / 在运行）。
  **「未核对」不能偷偷当成「已退出」**——最近一次真读到的进程表还没有时，
  我们确实不知道（ISS-059 族：显示层的假状态）；
* ``filtered_processes``：按名称过滤（大小写不敏感），空键返回全部。

边界：不 import PySide6 / core.ui / 引擎（``classes`` 由调用方算好传入）。
"""
from __future__ import annotations


def topo_text(topo: dict, classes: dict, *, affinity_ok: bool, why: str) -> str:
    """CPU 拓扑 → 多行文本。

    ``classes`` 是 ``engine.efficiency_classes(threads)`` 的结果（调用方算好传入，
    用例层不依赖引擎）。``affinity_ok=False`` 时追加"核心绑定不可用"的原因行。
    """
    vendor = topo.get("vendor") or "未知"
    text = (f"{topo.get('name') or '未知 CPU'}　厂商：{vendor}　"
            f"物理核心：{topo.get('physical')}　逻辑处理器：{topo.get('logical')}")
    if topo.get("ccds"):
        ccds = "　".join(f"CCD{i}：{len(g)} 线程" for i, g in enumerate(topo["ccds"]))
        text += f"\nCCD 分组：{ccds}"
    elif vendor == "AMD":
        text += "\nCCD 分组：读取失败（已按厂商门禁跳过）"
    elif vendor:
        text += "\nCCD 分组：非 AMD 平台不适用（CCD 是 AMD Zen 专属概念）"
    if topo.get("error"):
        text += f"\n拓扑读取告警：{topo['error']}"
    if len(classes) > 1:
        grade = "　".join(f"等级 {k}：{len(v)} 线程"
                         for k, v in sorted(classes.items(), reverse=True))
        text += f"\n能效等级（Windows EfficiencyClass，值越大性能越高）：{grade}"
    elif threads := (topo.get("threads") or []):
        text += "\n能效等级：单档（本机不区分性能核 / 能效核）"
    if not affinity_ok:
        text += f"\n核心绑定不可用：{why}"
    return text


def filtered_processes(procs: list[dict], key: str) -> list[dict]:
    """按名称过滤进程（大小写不敏感，包含匹配）；空键返回全部。"""
    k = (key or "").strip().lower()
    if not k:
        return list(procs or [])
    return [p for p in procs or [] if k in str(p.get("name") or "").lower()]


def tracked_notes(tracked: list[dict], procs: list[dict] | None) -> list[dict]:
    """改动前快照 → 行列表，每行标注**此刻能不能用来恢复**。

    四态（``note`` 字段）：
    * ``procs is None``（最近一次还没采集到进程表）⇒ **未核对**——不知道就是不知道，
      不能当成"已退出"；
    * PID 不在进程表 ⇒ 已退出（设置随进程消失，无需恢复）；
    * PID 在但名字对不上 ⇒ PID 复用（恢复会被引擎拒绝，要提前说）；
    * 否则 ⇒ 在运行。

    返回 ``[{"text": 一行完整文本}]``，格式与抽取前逐字一致。
    """
    alive: dict[int, str] | None = None
    if procs is not None:
        alive = {}
        for p in procs:
            try:
                alive[int(p.get("pid") or 0)] = str(p.get("name") or "").lower()
            except (TypeError, ValueError):
                continue
    rows: list[dict] = []
    for t in tracked or []:
        try:
            pid = int(t.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        name = str(t.get("name") or "?")
        if alive is None:
            note = "未核对（还没读到进程表）"
        elif pid not in alive:
            note = "已退出（设置随进程消失，无需恢复）"
        elif alive[pid] and alive[pid] != name.lower():
            note = f"PID 现在属于 {alive[pid]}（快照对不上号，恢复会被拒绝）"
        else:
            note = "在运行"
        rows.append({"text": f"{name}    (PID {pid})    —  {note}"})
    return rows
