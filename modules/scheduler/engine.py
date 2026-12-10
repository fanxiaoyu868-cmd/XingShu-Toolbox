"""调度自动化（T93）：应用内定时应用场景档（**不**写 Windows 计划任务）。

公开 API：

* :func:`list_jobs` / :func:`add_job` / :func:`enable_job` / :func:`disable_job`
  / :func:`remove_job`
* :func:`tick` — 每分钟检查到点任务；执行时调 ``scenes.apply_scene`` + audit
* :func:`start_background_poller` — daemon 线程轮询（main 启动后）

存储：``%LOCALAPPDATA%\\烬工具箱\\scheduler_jobs.json``（jsonstore 原子写）。
总开关：config key ``scheduler_enabled``（默认 **False**）——未开启时 tick 直接 noop。

设计约束（用户拍板）：
* **不**写 Windows 计划任务（避免权限/破坏性）；仅应用内轮询。
* 执行到点任务时走 ``scenes.apply_scene``（与首页场景档同一路径），
  并 ``audit.log_change("scheduler", ...)``。
* 系统级写仍由 scenes/UI 铁律覆盖：引擎侧不另写系统。
"""
from __future__ import annotations

from ...core import paths
import os
import re
import threading
import time
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from ...core.jsonstore import load_json_cached, save_json_safe
from ...core.log import get_logger

if TYPE_CHECKING:
    from ...core.multistep import MultiStepController

logger = get_logger()

#: 任务存储路径（与 feedback / gamesession / audit 等一致的数据目录约定）。
_DATA_DIR = paths.app_data_dir()
_JOBS_FILE = "scheduler_jobs.json"

#: HH:MM 正则（24h；零填充可选）
_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

#: 后台轮询间隔（秒）
POLL_INTERVAL_S = 60

#: 模块级：轮询线程是否已启动（防双开）
_poller_started = False
_poller_lock = threading.Lock()


def jobs_path() -> str:
    return os.path.join(_DATA_DIR, _JOBS_FILE)


def _normalize_hhmm(at: str) -> str | None:
    """校验并规范化 ``HH:MM``；非法返回 None。"""
    s = (at or "").strip()
    m = _HHMM_RE.match(s)
    if not m:
        return None
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _job_enabled_flag(job: dict) -> bool:
    return bool(job.get("enabled", True))


def load_jobs() -> list[dict]:
    """读全部任务（原始列表，损坏时返回空）。

    走 ``core.jsonstore.load_json_cached``（TTL 1.5s）：设置页调度列表与
    后台 poller 会频繁 list；写路径 ``_save_jobs`` 仍原子写并失效缓存。
    """
    data = load_json_cached(jobs_path(), default=[])
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for it in data:
        if isinstance(it, dict) and it.get("id"):
            out.append(it)
    return out


def _save_jobs(jobs: list[dict]) -> bool:
    return save_json_safe(jobs_path(), list(jobs), logger=logger)


def list_jobs(*, only_enabled: bool = False) -> list[dict]:
    """返回任务列表：``[{id, scene, at, once, enabled, last_run?}]``。

    ``only_enabled=True`` 时只返回 ``enabled=True`` 的任务。
    """
    jobs = load_jobs()
    if only_enabled:
        jobs = [j for j in jobs if _job_enabled_flag(j)]
    return [
        {
            "id": str(j.get("id") or ""),
            "scene": str(j.get("scene") or ""),
            "at": str(j.get("at") or ""),
            "once": bool(j.get("once", True)),
            "enabled": _job_enabled_flag(j),
            "last_run": j.get("last_run"),
        }
        for j in jobs
    ]


def add_job(scene: str, at: str = "", once: bool = True) -> dict:
    """新增定时应用场景档任务。

    返回 ``{ok, msg, job?}``。``scene`` 需能被 ``scenes.engine._resolve`` 解析。
    同一 scene+at+once 重复添加时拒绝（避免 UI 连点重复任务）。
    """
    from ..scenes import engine as scenes

    resolved = scenes._resolve(scene)
    if not resolved:
        return {"ok": False, "msg": f"未知场景：{scene}"}
    key, cfg = resolved
    norm = _normalize_hhmm(at)
    if not norm:
        return {"ok": False, "msg": f"时间格式无效（应为 HH:MM）：{at}"}

    jobs = load_jobs()
    for j in jobs:
        if (
            str(j.get("scene") or "") == key
            and str(j.get("at") or "") == norm
            and bool(j.get("once", True)) == bool(once)
        ):
            return {"ok": False, "msg": "已存在相同任务（场景+时间+类型）", "job": j}

    job = {
        "id": uuid.uuid4().hex[:12],
        "scene": key,
        "scene_name": cfg.get("name") or key,
        "at": norm,
        "once": bool(once),
        "enabled": True,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    jobs.append(job)
    if not _save_jobs(jobs):
        return {"ok": False, "msg": "任务文件写入失败"}
    try:
        from ..audit.engine import log_change

        log_change("scheduler", "add_job", f"{key}@{norm} once={bool(once)}", True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scheduler audit failed: %s", exc)
    return {"ok": True, "msg": f"已添加：{cfg.get('name')} @ {norm}", "job": job}


def _find_job(jobs: list[dict], job_id: str) -> dict | None:
    for j in jobs:
        if str(j.get("id") or "") == str(job_id or ""):
            return j
    return None


def enable_job(job_id: str) -> dict:
    jobs = load_jobs()
    job = _find_job(jobs, job_id)
    if not job:
        return {"ok": False, "msg": f"任务不存在：{job_id}"}
    job["enabled"] = True
    if not _save_jobs(jobs):
        return {"ok": False, "msg": "任务文件写入失败"}
    return {"ok": True, "msg": "已启用", "job": job}


def disable_job(job_id: str) -> dict:
    jobs = load_jobs()
    job = _find_job(jobs, job_id)
    if not job:
        return {"ok": False, "msg": f"任务不存在：{job_id}"}
    job["enabled"] = False
    if not _save_jobs(jobs):
        return {"ok": False, "msg": "任务文件写入失败"}
    return {"ok": True, "msg": "已停用", "job": job}


def remove_job(job_id: str) -> dict:
    jobs = load_jobs()
    job = _find_job(jobs, job_id)
    if not job:
        return {"ok": False, "msg": f"任务不存在：{job_id}"}
    jobs = [j for j in jobs if str(j.get("id") or "") != str(job_id or "")]
    if not _save_jobs(jobs):
        return {"ok": False, "msg": "任务文件写入失败"}
    try:
        from ..audit.engine import log_change

        log_change("scheduler", "remove_job", str(job_id), True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scheduler audit failed: %s", exc)
    return {"ok": True, "msg": "已删除", "job": job}


def is_enabled() -> bool:
    """总开关：config ``scheduler_enabled``（默认 False）。"""
    try:
        from ...core.config import get as get_cfg

        return bool(get_cfg("scheduler_enabled", False))
    except Exception as exc:  # noqa: BLE001
        logger.debug("scheduler config read failed: %s", exc)
        return False


def _hhmm_now(now: datetime | None = None) -> str:
    n = now or datetime.now()
    return f"{n.hour:02d}:{n.minute:02d}"


def _already_ran_today(job: dict, now: datetime) -> bool:
    """once/每日任务当天已跑过则跳过（防止同一分钟内重复 apply）。"""
    last = str(job.get("last_run") or "")
    if not last:
        return False
    today = now.strftime("%Y-%m-%d")
    return last.startswith(today)


def due_jobs(jobs: list[dict] | None = None, *, now: datetime | None = None) -> list[dict]:
    """返回当前分钟应执行的**已启用**任务（不写盘、不 apply）。"""
    n = now or datetime.now()
    hhmm = _hhmm_now(n)
    src = jobs if jobs is not None else list_jobs(only_enabled=True)
    out: list[dict] = []
    for j in src:
        if not _job_enabled_flag(j):
            continue
        at = str(j.get("at") or "")
        if at != hhmm:
            continue
        if _already_ran_today(j, n):
            continue
        out.append(j)
    return out


def tick(
    *,
    now: datetime | None = None,
    apply_fn: Callable | None = None,
    enabled: bool | None = None,
) -> dict:
    """每分钟调度检查：总开关 + 到点任务 → ``scenes.apply_scene``。

    * ``enabled``：覆盖总开关（测试用）；默认读 config ``scheduler_enabled``。
    * ``apply_fn``：注入执行函数（测试 mock，**不**真实 apply）；
      签名 ``apply_fn(scene_key) -> dict``，默认 ``scenes.apply_scene``。

    返回 ``{ok, executed: [...], skipped_disabled, msg}``。
    未开启总开关时 ``executed=[]`` 且不读盘也可（仍返回结构）。
    """
    on = is_enabled() if enabled is None else bool(enabled)
    result: dict = {
        "ok": True,
        "executed": [],
        "skipped_disabled": False,
        "msg": "",
    }
    if not on:
        result["skipped_disabled"] = True
        result["msg"] = "调度总开关未开启"
        return result

    n = now or datetime.now()
    jobs = load_jobs()
    due = due_jobs(jobs, now=n)
    if not due:
        result["msg"] = "无到点任务"
        return result

    if apply_fn is None:
        from ..scenes import engine as scenes

        def _default_apply(scene_key: str) -> dict:
            return scenes.apply_scene(scene_key)

        apply_fn = _default_apply

    executed: list[dict] = []
    for job in due:
        scene_key = str(job.get("scene") or "")
        try:
            r = apply_fn(scene_key)
        except Exception as exc:  # noqa: BLE001
            logger.exception("scheduler apply failed for %s", scene_key)
            r = {"ok": False, "msg": str(exc)}
        stamp = n.strftime("%Y-%m-%d %H:%M")
        # 回写 last_run；once=True 任务执行后删除
        job["last_run"] = stamp
        if job.get("once"):
            jobs = [j for j in jobs if str(j.get("id") or "") != str(job.get("id") or "")]
        else:
            for j in jobs:
                if str(j.get("id") or "") == str(job.get("id") or ""):
                    j["last_run"] = stamp
        try:
            from ..audit.engine import log_change

            log_change(
                "scheduler", "tick",
                f"{scene_key}@{stamp}: {r.get('msg', '')}",
                bool(r.get("ok")),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("scheduler audit failed: %s", exc)
        executed.append({
            "id": job.get("id"),
            "scene": scene_key,
            "at": job.get("at"),
            "once": bool(job.get("once")),
            "ok": bool(r.get("ok")),
            "msg": r.get("msg", ""),
        })

    _save_jobs(jobs)
    result["executed"] = executed
    result["msg"] = f"已执行 {len(executed)} 个任务"
    result["ok"] = all(e.get("ok") for e in executed) if executed else True
    return result


def _poller_loop() -> None:
    """daemon 线程：每 60s tick；仅当总开关开启且存在任务。"""
    while True:
        try:
            if is_enabled():
                jobs = list_jobs(only_enabled=True)
                if jobs:
                    tick()
        except Exception:  # noqa: BLE001
            logger.exception("scheduler poller tick failed")
        time.sleep(POLL_INTERVAL_S)


def start_background_poller() -> bool:
    """启动后台轮询线程（幂等）。返回是否本次新启动。"""
    global _poller_started
    with _poller_lock:
        if _poller_started:
            return False
        t = threading.Thread(
            target=_poller_loop, daemon=True, name="jin-scheduler-poller"
        )
        t.start()
        _poller_started = True
        logger.info("scheduler background poller started (interval=%ss)", POLL_INTERVAL_S)
        return True
