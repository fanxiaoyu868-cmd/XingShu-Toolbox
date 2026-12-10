"""多 AI 共享 git 写锁 —— 把「写前确认另一路空闲」从人工纪律变成机制保障。

## 为什么需要

`chudong_toolbox` 是 **多协作者仓库**。
`AGENTS.md` §1 要求「勿同时改同一文件，写前确认另一路空闲」——但这只是一条**人工纪律**。
实际发生过 **2 次**：两路 AI 并行在共享 `.git` 上做写操作，导致 **HEAD unborn / 批量删文件**。

本脚本提供一把**可见、可查、会自动过期**的锁，让"另一路是否空闲"变成可程序化判定的事实。

## 设计

* 锁文件：`.git/ai-lock`（在 `.git` 内，**不会被提交、不会被 git 状态污染**）。
* 内容为 JSON：`{"ai": 名, "pid": 进程号, "since": ISO 时间, "why": 目的}`。
* **两种持有模式**（判定过期的方式不同，这点很关键）：
  * ``run``（**推荐**）—— `ai_lock.py run --ai X -- <命令>`：锁在整条命令期间由**存活的**
    本进程持有，跑完自动释放；进程被强杀也能被立即识别为过期。
  * ``manual`` —— 先 `acquire`、干完再 `release`。`acquire` 进程会立刻退出，
    所以该模式**只看 TTL**（默认 15 分钟），不靠 pid 判定。
* **不阻塞**：本脚本只做「登记 / 查询 / 释放」，不提供阻塞等待——AI 拿到锁就干活，
  拿不到就换做只读分析或等对方释放。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（已获得锁 / 已释放 / 当前无锁） |
| 2 | **被另一路 AI 持有且未过期** —— 此时**不要**做 git 写操作 |
| 1 | 参数或 IO 错误 |

## 用法

```bash
PY="python"

"$PY" tools/ai_lock.py status                # 现在谁持锁？（0=无锁，2=有人持锁）

"$PY" tools/ai_lock.py acquire --ai "dev-a" --why "提交变更"
#   → 拿到锁（rc=0）后做 git add/commit/rm 等写操作
"$PY" tools/ai_lock.py release --ai "dev-a"

# 简化写法：把写操作包起来（结束自动释放，异常也会释放）
"$PY" tools/ai_lock.py run --ai "dev-a" --why "提交" -- git commit -m "..."
```

> **约定**：任何 AI 在本仓库执行 `git add/commit/rm/reset/rebase/checkout -f` 等**写**操作前，
> 先 `acquire`；完成后 `release`。只读操作（`status/log/diff/show`）不需要锁。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
GIT_DIR = os.path.join(REPO, ".git")
LOCK = os.path.join(GIT_DIR, "ai-lock")
DEFAULT_TTL = 15 * 60          # manual 模式：15 分钟自动过期
RUN_TTL = 60 * 60              # run 模式：由存活进程持有，TTL 只作兜底
PID_CHECK = ("tasklist", "/FI", "PID eq {pid}", "/FO", "CSV", "/NH")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_LOCKED = 2


def log(msg: str) -> None:
    print(msg, flush=True)


# -------------------------------------------------------------------- 工具

def pid_alive(pid: int) -> bool:
    """判断 pid 是否存活（PowerShell / COM 在本机被安全策略拦截，只能用 tasklist）。"""
    if pid <= 0:
        return False
    try:
        r = subprocess.run(
            [a.format(pid=pid) for a in PID_CHECK],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False          # 查不到就当不存活，宁可放行也不要锁死仓库
    return r.returncode == 0 and str(pid) in (r.stdout or "")


def read_lock() -> dict | None:
    if not os.path.isfile(LOCK):
        return None
    try:
        with open(LOCK, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {"ai": "(损坏)", "pid": 0, "since": "", "why": "锁文件无法解析"}


def lock_age(info: dict) -> float:
    try:
        t0 = datetime.fromisoformat(info.get("since", ""))
    except (ValueError, TypeError):
        return float("inf")
    return (datetime.now() - t0).total_seconds()


def is_stale(info: dict, ttl: int) -> bool:
    """判定锁是否过期 —— **按持有模式区分**，否则会形同虚设。

    * ``run`` 模式：锁由一个**存活的** `ai_lock.py run` 进程持有。
      **先判 pid 存活**：进程已死 ⇒ 可立即接管；存活则用 ``RUN_TTL`` 兜底，
      避免长构建（>15 分钟）被他路误判可抢（ISS-003）。
    * ``manual`` 模式：acquire 进程会立刻退出，pid 必然已死——**只看 TTL**。
    """
    if info.get("mode") == "run":
        if not pid_alive(int(info.get("pid", 0))):
            return True
        return lock_age(info) > RUN_TTL
    return lock_age(info) > ttl


def write_lock(ai: str, why: str, mode: str) -> bool:
    payload = {
        "ai": ai,
        "pid": os.getpid(),
        "since": datetime.now().isoformat(timespec="seconds"),
        "why": why,
        "mode": mode,                       # run | manual
        "host": os.environ.get("COMPUTERNAME", ""),
    }
    try:
        os.makedirs(GIT_DIR, exist_ok=True)
        with open(LOCK, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return True
    except OSError as exc:
        log(f"✗ 写锁失败：{exc}")
        return False


def remove_lock(force: bool, ai: str | None = None) -> int:
    info = read_lock()
    if info is None:
        log("当前无锁，无需释放。")
        return EXIT_OK
    if not force and ai and info.get("ai") != ai:
        log(f"✗ 锁由 {info.get('ai')} 持有，你（{ai}）不能释放。加 --force 强制清除。")
        return EXIT_ERROR
    try:
        os.remove(LOCK)
    except OSError as exc:
        log(f"✗ 删锁失败：{exc}")
        return EXIT_ERROR
    log(f"✓ 已释放锁（原持有者：{info.get('ai')}）。")
    return EXIT_OK


# -------------------------------------------------------------------- 命令

def cmd_status(ttl: int) -> int:
    info = read_lock()
    if info is None:
        log("当前无锁 —— 可以安全执行 git 写操作。")
        return EXIT_OK
    # run 模式按 RUN_TTL/存活判定；manual 用调用方 TTL（ISS-003）
    use_ttl = RUN_TTL if info.get("mode") == "run" else ttl
    if is_stale(info, use_ttl):
        log(f"⚠ 存在**过期**锁（持有者 {info.get('ai')}，{info.get('since')}，"
            f"目的：{info.get('why')}）—— 可被直接接管。")
        return EXIT_OK
    if info.get("mode") != "run" and not pid_alive(int(info.get("pid", 0))):
        # ⚠ 这里**不能**断言"僵尸锁"：manual 模式下 acquire 进程本来就立刻退出，
        # pid 已死是**常态**（实测：给正常锁也报僵尸，纯属误导）。正常持锁与
        # 中断残留（acquire 成功但后续没跑完）在文件上**无法区分**——都只剩
        # 「pid 已死 + 未 release」。⇒ 只陈述事实 + 给出可控出路，不下断言。
        log(f"🔒 锁由 **{info.get('ai')}** 持有（pid={info.get('pid')}，始于 {info.get('since')}，"
            f"已 {int(lock_age(info))}s，mode={info.get('mode')}）")
        log(f"   目的：{info.get('why')}")
        log("   提示：manual 模式**不校验持锁进程存活**（acquire 执行完就退出，"
            "pid 已死属常态），故这里既不能证明对方在忙、也不能证明它已结束。")
        log("   ⇒ 若你确信持锁者已不在（常见于命令被中断：acquire 成功、后续没跑完），"
            "可 `release --ai <名字>` 或 `acquire --force`；不确定就别动。")
        return EXIT_LOCKED
    log(f"🔒 锁由 **{info.get('ai')}** 持有（pid={info.get('pid')}，始于 {info.get('since')}，"
        f"已 {int(lock_age(info))}s，mode={info.get('mode')}）")
    log(f"   目的：{info.get('why')}")
    log("   ⇒ 此时**不要**执行 git 写操作。")
    return EXIT_LOCKED


def cmd_acquire(ai: str, why: str, ttl: int, force: bool, mode: str = "manual") -> int:
    info = read_lock()
    if info is not None and not is_stale(info, ttl):
        if not force:
            if info.get("mode") != "run" and not pid_alive(int(info.get("pid", 0))):
                log(f"🔒 锁由 **{info.get('ai')}** 持有（始于 {info.get('since')}，"
                    f"目的：{info.get('why')}，pid={info.get('pid')}）")
                log("   提示：持锁进程 pid 已退出，但这在 manual 模式里**是常态**"
                    "（acquire 执行完即退出），不能据此断定对方已结束。")
                log("   ⇒ 若你确信那是命令被中断的残留，可 release 或 --force；"
                    "不确定就别动。")
                return EXIT_LOCKED
            log(f"🔒 锁由 **{info.get('ai')}** 持有（始于 {info.get('since')}，"
                f"目的：{info.get('why')}）")
            log("   ⇒ 请等对方 release，或确认其已结束后用 --force 接管。")
            return EXIT_LOCKED
        log(f"⚠ --force：接管 {info.get('ai')} 持有的锁。")
    if not write_lock(ai, why, mode):
        return EXIT_ERROR
    log(f"✓ 已获得锁：{ai}（mode={mode}，TTL {ttl}s）")
    log(f"   目的：{why}")
    if mode == "manual":
        log("   完成后请务必 release（否则要等 TTL 过期才自动失效）。")
    return EXIT_OK


def cmd_run(ai: str, why: str, ttl: int, cmd: list[str]) -> int:
    """获得锁 → 执行命令 → 仅释放自己的 run 锁。

    修复 ISS-002：写锁前检查现有锁；finally 不用 force 删他人锁。
    修复 ISS-003：run 过期用 RUN_TTL + pid 存活（见 is_stale）。
    """
    info = read_lock()
    if info is not None and not is_stale(info, RUN_TTL):
        log(f"🔒 锁由 **{info.get('ai')}** 持有（始于 {info.get('since')}，"
            f"目的：{info.get('why')}）—— run 模式不会 --force 抢占。")
        return EXIT_LOCKED
    if not write_lock(ai, why, "run"):
        return EXIT_ERROR
    log(f"✓ 已获得锁（run 模式）：{ai} —— 命令结束后自动释放")
    try:
        log(f"$ {' '.join(cmd)}")
        r = subprocess.run(cmd, cwd=REPO)
        return r.returncode
    finally:
        info2 = read_lock()
        if info2 is not None and info2.get("ai") == ai and info2.get("mode") == "run":
            try:
                os.remove(LOCK)
                log("✓ 已释放本进程 run 锁。")
            except OSError as exc:
                log(f"⚠ 释放 run 锁失败：{exc}")


def main() -> int:
    ap = argparse.ArgumentParser(description="多 AI 共享 git 写锁")
    ap.add_argument("cmd", choices=["acquire", "release", "status", "run"])
    ap.add_argument("--ai", help="持有者名称（如 \"dev-a\"）")
    ap.add_argument("--why", default="", help="本次写操作的目的（会写进锁文件，便于他人判断）")
    ap.add_argument("--ttl", type=int, default=DEFAULT_TTL, help=f"过期秒数（默认 {DEFAULT_TTL}）")
    ap.add_argument("--force", action="store_true", help="强制接管/释放")
    ap.add_argument("rest", nargs="*", help="run 模式下要执行的命令（建议前加 --）")
    # 用 parse_known_args + 手工取剩余：argparse 的 REMAINDER 与其它位置参数混用时会
    # 吞掉后续选项（实测 `acquire --ai X` 里的 --ai 会被吃进 rest），不可用。
    args, extra = ap.parse_known_args()
    args.rest = list(args.rest) + [a for a in extra if a != "--"]
    if extra and extra[0] == "--" and not args.rest:
        args.rest = []

    if not os.path.isdir(GIT_DIR):
        log(f"✗ 不是 git 仓库（找不到 {GIT_DIR}）")
        return EXIT_ERROR

    if args.cmd == "status":
        # status 用 manual 的 TTL 兜底即可（run 模式另有 pid 判定）
        return cmd_status(args.ttl)
    if args.cmd == "release":
        return remove_lock(force=args.force, ai=args.ai)
    if args.cmd in ("acquire", "run"):
        ai = args.ai or os.environ.get("AI_NAME", "")
        if not ai:
            log("✗ 必须用 --ai 指定持有者（或设 AI_NAME 环境变量）")
            return EXIT_ERROR
        if not args.why:
            log("⚠ 建议用 --why 说明目的，方便其他 AI 判断能否等待。")
        if args.cmd == "acquire":
            return cmd_acquire(ai, args.why or "(未说明)", args.ttl, args.force,
                               mode="manual")
        rest = [a for a in args.rest if a != "--"]
        if not rest:
            log("✗ run 模式需要跟上要执行的命令，如：run --ai X -- git commit -m '...'")
            return EXIT_ERROR
        return cmd_run(ai, args.why or "(未说明)",
                       args.ttl if args.ttl != DEFAULT_TTL else RUN_TTL, rest)
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
