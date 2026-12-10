r"""场景档调度的**用例层**：面板只管控件与弹窗，规则与编排住在这里。

为什么抽出来（三期第三步"壳卡拆分"，GPT P1 收窄版）：``settings/panel.py`` 1390 行
里混着两类东西——控件布局/信号，与"作业怎么列、总开关什么时候存、失败怎么折"。
后者的正确性此前只能靠 GUI 测试或人读；抽到本模块后可以用**不导入 PySide6** 的
单测逐条钉住（`tests/test_settings_scheduler_usecases.py` 里有一条断言专门看
``sys.modules`` 里没有 Qt）。

边界（别越）：
* 本模块**不 import PySide6 / core.ui**——弹窗、确认框是面板的职责；
* 返回一律是 ``core.result.Result.as_dict()``（异常折成 ``extra={"exception": True}``
  的失败结果，让面板决定怎么渲染）；**msg 只给异常类型，原文只进日志** ——
  原始异常可能带绝对路径/用户名，面板的 ``error_tail`` 只截断长度不脱敏
  （REVIEW R-02 / ISS-209 同族口径）；
* 引擎用惰性取用（``_engine()``）：用例层不常驻导入业务引擎，单测 patch 这一处即可。
"""
from __future__ import annotations

from ....core.admin import admin_msg, is_admin
from ....core.log import get_logger
from ....core.result import Result

logger = get_logger()

#: 列表为空时面板要显示的那一行（文案与抽取前逐字一致）。
PLACEHOLDER_EMPTY = "（暂无调度任务）"

#: 总开关需要管理员的场景名（admin_msg 入参，文案与抽取前一致）。
_SWITCH_SCENE_LABEL = "场景档调度"


def _engine():
    """惰性取 scheduler 引擎（唯一取用点，便于单测打桩）。"""
    from ...scheduler import engine as sch

    return sch


def format_job_row(job: dict) -> str:
    """一行作业的显示文本（与抽取前逐字一致）。"""
    mark = "✓" if job.get("enabled") else "✗"
    once = "一次" if job.get("once") else "每天"
    name = job.get("scene_name") or job.get("scene")
    return f"{mark} {name} @ {job.get('at')} [{once}] id={job.get('id')}"


def format_job_rows(jobs: list | None) -> list[str]:
    """列表渲染：空列表给占位行，绝不返回空（空列表面板会看起来像坏了）。"""
    if not jobs:
        return [PLACEHOLDER_EMPTY]
    return [format_job_row(j) for j in jobs]


def list_items(jobs: list | None) -> list[dict]:
    """面板列表项：``[{"text": 显示文本, "id": 作业 id 或 None}]``。

    占位行的 ``id`` 是 None——面板据此**不写** UserRole，"选中占位行"因此读不到
    id（与抽取前的行为逐点一致：占位项从来没被 setData 过）。
    """
    if not jobs:
        return [{"text": PLACEHOLDER_EMPTY, "id": None}]
    return [{"text": format_job_row(j), "id": j.get("id")} for j in jobs]


def load_state() -> dict:
    """一次拉齐面板刷新要的三样：总开关、作业原文、渲染行。

    引擎读取失败**不抛**：面板刷新是显示路径，抛出去会把刷新按钮变成崩溃入口。
    失败时如实标记 ``error``，让面板决定怎么显示（抽取前是静默空列表——那条
    行为在 ISS-059 的口径下是"读不到说成没有"，这里保留原文案但把事实带出来）。
    """
    try:
        sch = _engine()
        enabled = bool(sch.is_enabled())
        jobs = list(sch.list_jobs() or [])
        return Result(True, "", extra={"enabled": enabled, "jobs": jobs,
                                       "items": list_items(jobs), "error": ""}).as_dict()
    except Exception as exc:  # noqa: BLE001 - 显示路径不许抛
        # 原文只进日志：error 字段会经面板渲染给用户，路径/用户名不得回显。
        logger.warning("读取调度状态失败：%s: %s", type(exc).__name__, exc)
        return Result(True, "", extra={"enabled": False, "jobs": [],
                                       "items": list_items([]),
                                       "error": f"读取调度状态失败（{type(exc).__name__}）"}).as_dict()


def master_switch_rule(checked: bool, *, admin: bool | None = None) -> dict:
    """总开关的业务规则：开启需要管理员；关闭不需要。

    ``admin`` 可注入（单测不碰真实权限检查）；缺省现场 ``is_admin()``。
    返回 ``{"on": bool, "warn_title": str, "warn_body": str}``——``warn_title``
    非空表示面板要弹一条警告并把勾选回退（文案与抽取前逐字一致）。
    """
    if admin is None:
        admin = bool(is_admin())
    on = bool(checked)
    if on and not admin:
        return {"on": False, "warn_title": "需要管理员",
                "warn_body": admin_msg(_SWITCH_SCENE_LABEL) + "\n总开关未保存。"}
    return {"on": on, "warn_title": "", "warn_body": ""}


def add_job(scene: str, at: str, once: bool) -> dict:
    """添加作业。引擎异常折成失败结果（``extra.exception=True``）。"""
    try:
        return _engine().add_job(str(scene or ""), at=at, once=once)
    except Exception as exc:  # noqa: BLE001 - 折进结果，不炸面板
        logger.warning("添加调度任务失败：%s: %s", type(exc).__name__, exc)
        return Result(False, f"添加调度任务失败（{type(exc).__name__}）",
                      extra={"exception": True}).as_dict()


def remove_job(job_id: str) -> dict:
    try:
        return _engine().remove_job(job_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("删除调度任务失败：%s: %s", type(exc).__name__, exc)
        return Result(False, f"删除调度任务失败（{type(exc).__name__}）",
                      extra={"exception": True}).as_dict()


def enable_job(job_id: str) -> dict:
    try:
        _engine().enable_job(job_id)
        return Result(True, "").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("启用调度任务失败：%s: %s", type(exc).__name__, exc)
        return Result(False, f"启用调度任务失败（{type(exc).__name__}）",
                      extra={"exception": True}).as_dict()


def disable_job(job_id: str) -> dict:
    try:
        _engine().disable_job(job_id)
        return Result(True, "").as_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("停用调度任务失败：%s: %s", type(exc).__name__, exc)
        return Result(False, f"停用调度任务失败（{type(exc).__name__}）",
                      extra={"exception": True}).as_dict()
