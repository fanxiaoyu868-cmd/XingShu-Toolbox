"""F2 受保护写入事务层（guarded write）。

把台账里一整族缺陷收成一个类型上绕不过去的流程：

| 缺陷族 | 本层的强制方式 |
|---|---|
| ISS-008/009「无备份即写系统」 | `write(target=...)` 必须早于同 target 的 `backup()`，否则**根本不调用**写入函数 |
| ISS-026/027「恢复先写后 pop」「吞掉失败报成功」 | 只有 `do_write()` 返回真值才算成功；备份在成功之后才丢 |
| ISS-021「硬编码 msg 假成功」 | `ok` 只由返回值/读回校验决定，**永不匹配字符串** |
| ISS-004/007/034「未落盘也报成功」「退出无条件回切」 | 可选 `read_back` + `expect`：写进去但读回不符即失败 |
| T91 审计口径 | `commit()` 统一落一条 `audit.log_change(category, action, detail, ok)` |

设计边界（别扩）：
* **不做** admin / confirm——面板入口已有 `is_admin()` + `core/ui.confirm`（铁律 3），
  这里重复一层会让"谁弹的确认框"变得不可追。
* **不做** UI 线程调度——后台线程归 `core/taskrun.run_task` / `core/worker.TaskWorker`。
* 回滚是**尽力而为**：任一回滚失败都会保留对应备份并如实上报 `rollback_failed`，
  绝不清空备份假装干净（这是 ISS-026 的教训）。
* 审计是**旁路记录，但必须可见**：落点失败永不改写 `res.ok`，一律折进
  :attr:`WriteTxn.audit_ok`（ISS-159——原先默认落点 `except: pass` 把失败吞干净，
  上层 F6 却照报 `audit_ok=True`，等于用"我没出错"证明"事情成了"）。
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Hashable

from ..log import get_logger
from ..result import Result

logger = get_logger()

_UNSET = object()

#: 读回校验失败时的统一措辞（不含任何"成功"字样，避免被上层再次字符串判定）
_NOT_PERSISTED = "写入未落盘（读回值与期望不符）"


@dataclass
class StepOutcome:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class TxnResult:
    """`commit()` 的返回。判定只看 `ok` 布尔（铁律 7/13）。"""

    ok: bool = True
    applied: int = 0
    failed: list[StepOutcome] = field(default_factory=list)
    rolled_back: int = 0
    rollback_failed: list[str] = field(default_factory=list)
    msg: str = ""

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "applied": self.applied,
            "failed": [{"name": s.name, "detail": s.detail} for s in self.failed],
            "rolled_back": self.rolled_back,
            "rollback_failed": list(self.rollback_failed),
            "msg": self.msg,
        }


class WriteTxn:
    """一个批量写动作的事务句柄。

    典型用法::

        txn = WriteTxn("network", "apply_tcp")
        txn.backup("tcp", read_current("TcpNumOffsets"))
        txn.write("tcp", lambda: set_tcp(True), restore=lambda: set_tcp(saved),
                  target="tcp", read_back=read_current, expect=1)
        result = txn.commit()
    """

    def __init__(
        self,
        category: str,
        action: str,
        *,
        audit: Callable[[str, str, str, bool], bool] | None = None,
        journal_dir: Path | str | None = None,
        txn_id: str | None = None,
    ) -> None:
        self.category = category
        self.action = action
        self._backups: dict[str, Any] = {}
        self._steps: list[dict] = []
        self._written: list[dict] = []
        #: 落盘 journal（ISS-205）。**默认关闭**：不传就与旧实现逐字同行为，
        #: 现有 F6 调用方与 3 个全 mock 测试一行都不用改。开启后由调用方注入目录，
        #: 测试可用临时目录，生产由 C2 接 `app_data_path("txn")`。
        self._journal_dir = Path(journal_dir) if journal_dir is not None else None
        self._txn_id = txn_id or uuid.uuid4().hex[:12]
        self._journal: list[dict] = []
        #: 审计落点可注入（单测不碰生产 `change_audit.jsonl`；见 ISS-038 教训）
        self._audit = audit
        #: 审计是否落下：`None` = 尚未提交，`True` = 已落，`False` = 失败（已旁路）。
        #: 由 :meth:`commit` 经 `_log` 写入，供 F6 组装 `audit_ok`（ISS-159）。
        self.audit_ok: bool | None = None

    # --- 崩溃残留 journal ---------------------------------------------------

    def _journal_path(self) -> Path | None:
        if self._journal_dir is None:
            return None
        return self._journal_dir / f"txn_{self._txn_id}.json"

    def _persist_journal(self) -> None:
        """每写一步就原子落一次盘：进程在任意两步之间被杀都留得下证据。

        ``before`` 只存 ``repr`` 供诊断，**不用于自动恢复** —— 原值可能是复杂对象，
        把它当可重放数据会造出「恢复成了另一个东西」这种更坏的静默错误。
        真正能自动重放的只有显式给的 ``restore_spec``。
        """
        p = self._journal_path()
        if p is None:
            return
        payload = {
            "version": 1,
            "txn_id": self._txn_id,
            "category": self.category,
            "action": self.action,
            "created_at": int(time.time()),
            "steps": self._journal,
        }
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(p)
        except OSError as exc:
            logger.warning("事务 journal 写不进去（%s）：%s: %s —— 本次写入将没有"
                           "崩溃恢复依据", p, type(exc).__name__, exc)

    def _clear_journal(self) -> None:
        p = self._journal_path()
        if p is None:
            return
        try:
            p.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("事务 journal 清不掉（%s）：%s: %s —— 冷启动会看到一份"
                           "已收口事务，按残留上报", p, type(exc).__name__, exc)

    # --- 备份 ---------------------------------------------------------------

    def backup(self, target: Hashable, before: Any) -> None:
        """记下写入前原值。同 target 重复记录以**首次**为准（防幂等重跑抹掉原值）。"""
        if target not in self._backups:
            self._backups[target] = before

    def has_backup(self, target: Hashable) -> bool:
        return target in self._backups

    def reject(self, name: str, detail: str) -> StepOutcome:
        """登记一步被结构性拒绝（不执行写函数）。

        典型场景：`backup_value` 落盘失败 —— 没有恢复路径就必须拒写本项，
        同时把原因记成失败步，让 `commit()` 能回滚本事务里**此前已写入**的项。
        若在这里直接抛出，`commit()` 不会被调用，已写项就会泄漏在系统里。
        """
        out = StepOutcome(name, False, detail)
        self._steps.append(out)
        return out

    # --- 写入 ---------------------------------------------------------------

    def write(
        self,
        name: str,
        do_write: Callable[[], Any],
        *,
        restore: Callable[[], Any] | None = None,
        target: Hashable | None = None,
        read_back: Callable[[], Any] | None = None,
        expect: Any = _UNSET,
        restore_spec: dict | None = None,
    ) -> StepOutcome:
        """执行一步写入并登记结果。**不会抛**：异常按失败计入。

        `target` 是本步所改对象的备份标识；省略时退回用 `name`。它对本层**不透明**
        （任何可哈希值都行）：一个事务里若同时管多个磁盘备份键，就必须传
        `(备份键, 别名)` 这类复合标识，传裸别名会让同别名的两项互相顶过护栏（ISS-043）。
        """
        key = target if target is not None else name
        if key not in self._backups:
            # 结构性拦截：没有原值就没有恢复路径，宁可不写。
            out = StepOutcome(name, False, "缺少备份，已拒绝写入（不执行写函数）")
            self._steps.append(out)
            return out
        try:
            raw = do_write()
        except Exception as exc:  # noqa: BLE001 - 一步失败不得掀翻整批
            out = StepOutcome(name, False, f"写入抛错：{type(exc).__name__}: {exc}")
            self._steps.append(out)
            return out
        if not raw:
            out = StepOutcome(name, False, "写入函数返回假值")
            self._steps.append(out)
            return out
        # 写入函数说"我动了"，此后任何一步失败（含读回不符）都**必须**可回滚：
        # 值已经改过一次了，只是没改成想要的样子。ISS-046 —— 原先把这类失败当成
        # "什么都没发生"而不登记回滚闭包，读到旧值/半值的对象会永久留在系统里。
        self._written.append({"key": key, "name": name, "restore": restore})
        if self._journal_dir is not None:
            self._journal.append({
                "name": name,
                "key": repr(key),
                "before": repr(self._backups.get(key)),
                # 只有显式声明的、可序列化的恢复描述才能被冷启动自动重放；
                # 纯闭包 restore 记成 unrecoverable，绝不假称「已恢复」。
                "restore_spec": restore_spec if isinstance(restore_spec, dict) else None,
            })
            self._persist_journal()
        if read_back is not None and expect is not _UNSET:
            try:
                got = read_back()
            except Exception as exc:  # noqa: BLE001
                out = StepOutcome(name, False, f"读回抛错：{type(exc).__name__}: {exc}")
                self._steps.append(out)
                return out
            if got != expect:
                out = StepOutcome(name, False, f"{_NOT_PERSISTED}：{got!r} != {expect!r}")
                self._steps.append(out)
                return out
        self._steps.append(StepOutcome(name, True, ""))
        return StepOutcome(name, True, "")

    # --- 收口 ---------------------------------------------------------------

    def commit(self, *, rollback_on_failure: bool = True,
               success_msg: str | None = None) -> TxnResult:
        """汇总；有失败则尽力回滚已成功项，并落一条审计。

        `success_msg`：全部成功时改用它。很多调用方的原文案带**只有作者知道的操作后果**
        （如「已禁用 MPO 多平面叠加，需注销/重启生效」里的生效时机），迁移时不该被
        生成式的「已应用 1 项」吃掉。失败时**一律忽略**本参数——那正是原文案撒谎的场合。
        """
        res = TxnResult()
        failures = [s for s in self._steps if not s.ok]
        # applied 统计**写入成功**的步数，不能等于 _written 的长度：读回不符的步也在
        # _written 里（它确实动过、需要回滚），但不算应用成功。
        # ⚠ 它**不扣回滚**：整体失败并回滚后 applied 仍是"当初写成的步数"（钉在
        # tests/verify_write_txn_live.py 的 live_partial_rollback），残留情况请看
        # rolled_back / rollback_failed 两个字段，别把 applied 读成"现在还有几项生效"。
        res.applied = len([s for s in self._steps if s.ok])
        res.failed = failures

        if failures and rollback_on_failure:
            for item in reversed(self._written):
                fn = item["restore"]
                if fn is None:
                    res.rollback_failed.append(item["name"])
                    continue
                try:
                    if fn():
                        res.rolled_back += 1
                    else:
                        res.rollback_failed.append(item["name"])
                except Exception:  # noqa: BLE001 - 回滚失败只记录，不再抛
                    res.rollback_failed.append(item["name"])

        res.ok = not failures and not res.rollback_failed
        if not failures:
            res.msg = success_msg or f"已应用 {res.applied} 项"
        else:
            names = "；".join(f"{s.name}:{s.detail}" for s in failures[:3])
            res.msg = f"{len(failures)} 项失败，已回滚 {res.rolled_back} 项：{names}"
        if res.rollback_failed:
            res.msg += f"；回滚失败 {len(res.rollback_failed)} 项（备份已保留可重试）"

        self._log(res)
        # 只有「没有残留」才删 journal：全成功，或失败项已全部成功回滚。
        # 回滚失败 / 调用方关掉回滚 / 进程在 commit 之前被杀 ⇒ 保留，
        # 供冷启动 :func:`replay_pending` 枚举并如实上报（ISS-205）。
        fully_settled = (not failures) or (
            not res.rollback_failed and res.rolled_back >= len(self._written))
        if fully_settled:
            self._clear_journal()
        return res

    def _log(self, res: TxnResult) -> None:
        """落一条审计，并把"落没落成"记进 `self.audit_ok`。

        旁路语义（**两条形成本层的边界**）：审计失败既不改 `res.ok`，也不许静默——
        注入回调与默认真实落点走同一条捕获，返回假值或抛错都记 `audit_ok=False` 并
        告警。ISS-159 之前只有注入侧可见，默认落点 `except: pass` 把失败吞掉，
        于是上层拿着恒真的 `audit_ok` 告诉用户"已记入变更时间线"。
        """
        detail = f"applied={res.applied}; {res.msg}"
        try:
            if self._audit is not None:
                landed = self._audit(self.category, self.action, detail, res.ok)
            else:
                # 延迟导入：core → modules 的方向性依赖集中在此一处，避免包初始化环。
                from ...modules.audit.engine import log_change

                landed = log_change(self.category, self.action, detail, res.ok)
        except Exception as exc:  # noqa: BLE001 - 旁路记录不许掀翻写入结果，但必须留痕
            self.audit_ok = False
            logger.warning("审计落点抛错（%s/%s）：%s: %s —— 本次改动没有进变更时间线，"
                           "已旁路（不影响写入结果）", self.category, self.action,
                           type(exc).__name__, exc)
            return
        # 回调返回 None 视为成功（多数注入方以 append 收尾、无返回值）；
        # 真实落点 log_change 明确返回 bool，False = 写不进去。
        self.audit_ok = True if landed is None else bool(landed)
        if not self.audit_ok:
            logger.warning("审计返回假值（%s/%s）—— 本次改动没有进变更时间线，"
                           "已旁路（不影响写入结果）", self.category, self.action)


# --- 冷启动重放（不依赖任何 WriteTxn 实例，专抓「restore 闭包只在内存」） -----

def pending_journals(journal_dir: Path | str) -> list[dict]:
    """枚举未收口的事务 journal；读不出的文件点名告警，不静默跳过。

    返回的每项附带 ``path``（``Path``），供 :func:`replay_pending` 在成功后删除。
    """
    root = Path(journal_dir)
    if not root.is_dir():
        return []
    out: list[dict] = []
    for p in sorted(root.glob("txn_*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("事务 journal 读不出（%s）：%s: %s —— 按残留保留",
                           p.name, type(exc).__name__, exc)
            continue
        if not isinstance(data, dict):
            continue
        out.append({**data, "path": p})
    return out


def replay_pending(journal_dir: Path | str,
                   restorer: Callable[[dict], bool]) -> dict:
    """冷启动重放：逆序调用 ``restorer(restore_spec)``，全部成功才删 journal。

    **诚实边界**：没有 ``restore_spec`` 的步（只有内存闭包）一律计入
    ``unrecoverable``，journal 保留并让 ``ok=False`` —— 自动重放不了就说重放不了，
    绝不把「枚举到了」报成「已恢复」（ISS-026/159 同族教训）。
    """
    restored: list[str] = []
    failed: list[str] = []
    unrecoverable: list[str] = []
    cleared: list[str] = []
    for entry in pending_journals(journal_dir):
        entry_ok = True
        for step in reversed(entry.get("steps") or []):
            name = str(step.get("name") or "?")
            spec = step.get("restore_spec")
            if not isinstance(spec, dict):
                unrecoverable.append(name)
                entry_ok = False
                continue
            try:
                hit = bool(restorer(spec))
            except Exception as exc:  # noqa: BLE001 - 单个恢复失败不许掀翻整轮重放
                logger.warning("重放恢复抛错（%s）：%s: %s", name,
                               type(exc).__name__, exc)
                hit = False
            if hit:
                restored.append(name)
            else:
                failed.append(name)
                entry_ok = False
        if entry_ok:
            try:
                Path(entry["path"]).unlink(missing_ok=True)
                cleared.append(Path(entry["path"]).name)
            except OSError as exc:
                logger.warning("重放完毕但 journal 清不掉（%s）：%s: %s",
                               entry["path"], type(exc).__name__, exc)
    ok = not failed and not unrecoverable
    # 接全仓 Result 契约：自拼 {"ok": ...} 会被 verify_result_contract 的
    # R2/R2b 棘轮计成新增契约债（基线不许下调），所以走 Result.as_dict()。
    return Result(
        ok=ok,
        msg=("残留事务已全部恢复" if ok else
             f"残留事务未完全恢复：失败 {len(failed)} 项、"
             f"不可自动恢复 {len(unrecoverable)} 项"),
        extra={"restored": list(restored), "failed": list(failed),
               "unrecoverable": list(unrecoverable), "cleared": list(cleared)},
    ).as_dict()
