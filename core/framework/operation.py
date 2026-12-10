r"""F6 安全操作执行器（OperationRunner）：**操作契约** + **固定安全管线**。

来源与定位
----------
GPT(Codex) 框架规划的首张任务卡（2026-10-07，经用户拍板并入合并路线图
``docs/FRAMEWORK_ROADMAP.md`` 三期第一步）：把"一次会改系统状态的功能"从
**按钮回调**升级为**可声明的操作**——id / 风险 / 提权与确认要求 / dry-run /
备份与读回策略全部落在声明里，执行顺序固定，四种结果（正常执行 / 拒绝执行 /
读回失败回滚 / 审计失败旁路）各有自动化测试。

与 F2 的关系：**本模块是 WriteTxn 之上的一层，不替代它**。备份 → 写 → 读回校验 →
失败逆序回滚仍由 F2 完成（那些行为有自己的回归钉着）；本层补的是 F2 刻意不做
的那部分**入口语义**——管理员、确认、dry-run、审计可见性，并把它们从
"散在各面板入口"收敛成一份声明 + 一个固定顺序。

设计边界（与 F2 同一条线，别越）：

* **不弹确认框、不调 UAC、不做线程调度**——``confirm`` 由调用方注入
  （UI/任务层职责，见 F2 docstring 同款理由）；``requires_confirm=True`` 而
  没有注入确认入口时**拒绝执行**（写动作没有确认入口就不该跑，宁可不执行）。
* 管理员检测默认走 ``core.admin.is_admin``（app→base 合法），测试可用
  ``admin_ok=`` 注入绕开真实检测。
* 操作实现由**服务层**以步骤声明（``OpStep``）提供；本模块不 import 任何
  ``modules.*``（分层棘轮 R2），注册表里躺的是惰性数据不是活性导入。

执行顺序（固定，GPT §4）：管理员检测 → 确认 → （dry-run 只读预览）→
每步：备份前置 → 读原值 → 写 → 读回校验 → 失败逆序回滚 → 审计 → 结构化结果。
结果一律是 :class:`core.result.Result`（``refused`` / ``dry_run`` / ``preview`` /
``applied`` / ``failed`` / ``rolled_back`` / ``rollback_failed`` / ``audit_ok``
放在 ``extra``，核心键不让位）。

审计是**旁路记录**：审计落点抛错或返回假值记 ``audit_ok=False`` 并在 msg 里
说一句，**绝不影响**操作本身的 ok（与 F2 的旁路约定同源）——但必须可见，
不许静默吞掉（ISS-059/092 同族纪律）。可见性覆盖**两条**落点（调用方注入的回调
与 F2 默认真实落点），判定统一取自 ``WriteTxn.audit_ok``；本层不再自己包一层
（ISS-159：原先只有注入侧可见，生产路径没人注入 ⇒ 恒报"审计已落"）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Hashable

from ..log import get_logger
from ..result import Result
from .descriptor import RISK_LEVELS, RISK_SAFE
from .write_txn import WriteTxn

logger = get_logger()

#: ``OpStep.expect`` 的"未声明"哨兵。与 F2 内部哨兵**刻意不是同一个对象**：
#: 跨模块共享私有哨兵会让两份实现隐式耦合，本模块在组装时只在自己这边判"声明了没有"。
_UNSET = object()


@dataclass(frozen=True)
class OpStep:
    """一步写动作的完整声明。字段与 F2 ``WriteTxn.backup/write`` 一一对应。

    ``before``：备份前置动作（典型：往 ``tweaks_backup.json`` 落磁盘备份）。
    它抛错 ⇒ 该步被**结构性拒绝**（``WriteTxn.reject``，不执行写函数）——
    没有恢复路径就不写，与 F2 的铁律同源。
    ``read_before``：执行期读取"改动前的值"喂给 ``txn.backup``；必须与
    ``do_write`` 写的是同一个位置。声明了 ``read_back`` 就必须声明 ``expect``
    （反之亦然），成对校验放在 ``__post_init__``。
    """

    name: str
    do_write: Callable[[], Any]
    restore: Callable[[], Any] | None = None
    target: Hashable | None = None
    read_back: Callable[[], Any] | None = None
    expect: Any = _UNSET
    read_before: Callable[[], Any] | None = None
    before: Callable[[], Any] | None = None

    def __post_init__(self) -> None:
        has_rb = self.read_back is not None
        has_expect = self.expect is not _UNSET
        if has_rb != has_expect:
            raise ValueError(
                f"步骤 {self.name!r}：read_back 与 expect 必须成对声明"
                "（只读不比对是假校验，只比对没读回是死代码）"
            )


@dataclass(frozen=True)
class OperationDescriptor:
    """一个可执行操作的全部声明。**惰性数据**：不导入业务模块、不碰系统。"""

    id: str
    module: str
    title: str
    risk: str = RISK_SAFE
    requires_admin: bool = False
    requires_confirm: bool = False
    supports_dry_run: bool = False
    category: str = ""          # 审计 category；空则用 module
    success_msg: str | None = None
    steps: tuple[OpStep, ...] = ()

    def __post_init__(self) -> None:
        if self.risk not in RISK_LEVELS:
            raise ValueError(f"未知 risk: {self.risk!r}（合法值 {RISK_LEVELS}）")
        if not self.id:
            raise ValueError("操作必须带 id（CLI/审计/测试按它定位）")


#: 操作注册表：id → 描述符。登记是**声明**不是执行；消费方（未来的 CLI 路由、
#: 能力编排、帮助索引）按 id 取用。id 冲突当场抛——两个模块认领同一个 id
#: 意味着审计与 CLI 会指向说不清谁的操作。
_REGISTRY: dict[str, OperationDescriptor] = {}


def register_operation(desc: OperationDescriptor) -> None:
    if desc.id in _REGISTRY:
        raise ValueError(f"操作 id 重复登记：{desc.id!r}")
    _REGISTRY[desc.id] = desc


def get_operation(op_id: str) -> OperationDescriptor | None:
    return _REGISTRY.get(op_id)


def registered_operations() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def execute(
    op: OperationDescriptor,
    *,
    admin_ok: bool | None = None,
    confirm: Callable[[], bool] | None = None,
    dry_run: bool = False,
    audit: Callable[[str, str, str, bool], Any] | None = None,
) -> Result:
    """按固定管线执行一个操作。**绝不抛**：一切失败都折进 Result。

    ``admin_ok``：注入管理员状态（测试用）；缺省时现场检测。
    ``confirm``：确认入口注入；``requires_confirm`` 而未注入 ⇒ 拒绝执行。
    ``audit``：审计落点注入（单测不碰生产 change_audit.jsonl，ISS-038 同款约定）；
    缺省时走 F2 的默认落点。
    """
    base: dict[str, Any] = {"id": op.id, "module": op.module}

    # ① 管理员：声明了要求就**必须**满足，探测不到一律当不满足（宁拒不执行）
    if op.requires_admin:
        if admin_ok is None:
            from ..admin import is_admin

            admin_ok = bool(is_admin())
        if not admin_ok:
            return Result(False, f"{op.title}：需要管理员权限，未执行",
                          extra={**base, "refused": "admin"})

    # ② dry-run：只读预览。**排在确认门之前**——预览不写系统（步骤的 before/do_write
    #    都不执行），要求"先确认才能看将改什么"是本末倒置；管理员门保留（构建期
    #    枚举已发生，权限语义一致）。不支持就明说，不把"没执行"伪装成预览成功
    if dry_run:
        if not op.supports_dry_run:
            return Result(False, f"{op.title}：该操作不支持预览",
                          extra={**base, "refused": "dry_run_unsupported"})
        preview: list[dict] = []
        for s in op.steps:
            if s.read_before is None:
                # 兜底：该步未声明原值读取，预览里如实说"读不到声明"，不猜当前值
                preview.append({"name": s.name, "current": "（未声明原值读取）"})
                continue
            try:
                preview.append({"name": s.name, "current": s.read_before()})
            except Exception as exc:  # 兜底：读不到折进预览条目（可计数，不算纯吞）
                preview.append({"name": s.name,
                                "current": f"读不到：{type(exc).__name__}: {exc}"})
        return Result(True, f"预览：{op.title} 将执行 {len(op.steps)} 步（未写入任何值）",
                      extra={**base, "dry_run": True, "preview": preview})

    # ③ 确认：要求确认就必须有确认入口；入口存在且被拒绝也拒绝执行
    if op.requires_confirm:
        if confirm is None:
            return Result(False, f"{op.title}：没有确认入口，拒绝执行（写动作不允许无确认执行）",
                          extra={**base, "refused": "confirm", "confirm_provided": False})
        if not confirm():
            return Result(False, f"{op.title}：已在确认环节取消，未执行",
                          extra={**base, "refused": "confirm", "confirm_provided": True})

    # ④ 无步骤的操作是声明错误，拒绝而不是假装成功
    if not op.steps:
        return Result(False, f"{op.title}：没有声明任何执行步骤",
                      extra={**base, "refused": "no_steps"})

    # ⑤ 组装 F2 事务并按声明执行；审计失败旁路可见（audit_ok），不影响操作结果。
    # 可见性只有一处实现：WriteTxn 落审计时把结果记进 `txn.audit_ok`（ISS-159）。
    # 本层原先自带 `_safe_audit` 包装，但它只在调用方**注入了**回调时才被挂上——
    # 生产路径（面板点按钮）没人注入，于是"审计写进时间线了吗"永远答 True。
    # ISS-207（C2）：生产路径注入 journal 落点 —— C1 的机制此前因默认关闭而
    # 从未在产品里生效。用函数取路径而非模块级常量：测试可 patch，且 import 期不建目录。
    from .journal import default_journal_dir

    txn = WriteTxn(op.category or op.module, op.id, audit=audit,
                   journal_dir=default_journal_dir())
    for s in op.steps:
        target = s.target if s.target is not None else s.name
        if s.before is not None:
            try:
                s.before()
            except Exception as exc:  # 兜底：备份前置失败 = 没有恢复路径，结构性拒绝该步
                txn.reject(s.name, f"备份失败，已拒绝写入：{type(exc).__name__}: {exc}")
                continue
        if s.read_before is not None:
            try:
                txn.backup(target, s.read_before())
            except Exception as exc:  # 兜底：读不到原值 = 不知道改回什么，拒绝写入
                txn.reject(s.name, f"读取原值失败，已拒绝写入：{type(exc).__name__}: {exc}")
                continue
        else:
            txn.backup(target, "declared")   # 无原值可读的步：记标记满足"先备份后写"护栏
        txn.write(s.name, s.do_write, restore=s.restore, target=target,
                  read_back=s.read_back, expect=s.expect)

    res = txn.commit(rollback_on_failure=True, success_msg=op.success_msg)

    # `audit_ok` 为 None 在 commit 之后不可达（_log 每条路径都赋值）；真出现就按
    # "没落下"处理——宁误报，不拿一个没值的字段冒充"审计已落"。
    audit_ok = txn.audit_ok is True
    msg = res.msg
    if not audit_ok:
        msg += "；审计未落盘（不影响操作结果，请检查审计模块）"
        logger.warning("操作 %s 的审计落点失败（已旁路，不影响操作结果）", op.id)
    extra: dict[str, Any] = {**base, "audit_ok": audit_ok}
    if res.failed:
        extra["failed"] = [{"name": f.name, "detail": f.detail} for f in res.failed]
    if res.rollback_failed:
        extra["rollback_failed"] = list(res.rollback_failed)
    if res.rolled_back:
        extra["rolled_back"] = res.rolled_back
    if res.applied:
        extra["applied"] = res.applied
    return Result(ok=res.ok, msg=msg, extra=extra)
