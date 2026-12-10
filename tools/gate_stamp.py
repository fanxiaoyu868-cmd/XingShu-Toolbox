# -*- coding: utf-8 -*-
"""门禁戳（gate stamp）：把「这套门禁在**这个 commit + 这棵工作树**上真的跑绿过」记下来。

## 为什么需要（ISS-197 的直接教训）

2026-10-17 到 10-29 的 12 天里，仓库一直是红的（`run_all` 13 项、`--quick` 2 项），
期间照常出了 v1.2.101~v1.2.106 六轮交付 —— 因为 `tools/build.py` **从不跑测试**，
它只做「构建 + 产物自检」。门禁存在、也有牙（`verify_test_file_shape` 本来就能抓到
那个未闭合的 docstring），但没有任何东西**要求**它在交付前跑过一次。

⇒ 光加判据不够，得让「没跑」本身变成交付阻断。本模块就是那根钉子：

* `tests/run_all.py` 跑绿 ⇒ 写戳（HEAD + 工作树指纹 + 时间 + 模式）；
* `tests/run_all.py` 跑红 ⇒ **删戳**（宁可没有，也不留一个过期的绿）；
* `tools/build.py` 构建前 ⇒ 读戳，比对 HEAD 与工作树指纹，不符即拒绝构建。

## 为什么用「工作树指纹」而不只是 HEAD

本仓的常见工作流是「改代码 → 跑测试 → 构建」，而构建常常发生在**未提交**的工作树上
（`KEEP_OLD` 那次就是）。只比 HEAD 会放过「测试跑完之后又改了代码」这一整类。

指纹 = `git status --porcelain` 的状态行 **+ 状态行点名的每个文件的内容哈希**。
只散列状态行是不够的：已跟踪文件改了内容，porcelain 仍是同一个 ` M path`，
文本一字不变 —— 2026-11-04 实测「测完又改代码」照样被判有效。现在连内容一起散列，
未跟踪目录也递归进去；读不到的文件用固定哨兵占位，**绝不静默跳过**（跳过等于留后门）。

## 边界（如实写清）

* 戳是**本机文件**（`.gate-stamp.json`，已 gitignore），不跨机器、不跨 clone；
* 它证明的是「有人在本机跑过并跑绿」，**不证明**跑的是哪一份解释器/依赖；
* 逃生门是显式的：`tools/build.py --no-gate-check`，且构建元信息里会记
  `gate_stamp: "bypassed"` —— 产物自己带着「这轮没验」的记号，事后可查。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

STAMP_NAME = ".gate-stamp.json"


def stamp_path(repo: Path | str) -> Path:
    return Path(repo) / STAMP_NAME


def _git(repo: Path | str, *args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout or "").strip() if out.returncode == 0 else ""


def git_head(repo: Path | str) -> str:
    """当前 HEAD 的完整 sha；不在 git 仓库里返回空串。"""
    return _git(repo, "rev-parse", "HEAD")


def _porcelain(repo: Path | str) -> str:
    """原始 porcelain 文本 —— **不能 strip**。

    ``_git()`` 会对 stdout 做 ``.strip()``，而 porcelain 的状态码占前两列：
    ``" M tracked.txt"`` 被 strip 成 ``"M tracked.txt"``，再按 ``line[3:]``
    取路径就会截成 ``racked.txt`` ⇒ 已跟踪文件的内容永远参与不了哈希。
    这里只去掉尾部换行，前导空格必须原样保留。
    """
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotePath=false", "status", "--porcelain"],
            cwd=str(repo), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout or "") if out.returncode == 0 else ""


def worktree_digest(repo: Path | str) -> str:
    """工作树指纹：porcelain 状态行 + 所有脏文件/未跟踪文件的**内容**哈希。

    用 porcelain 而不是 `git diff`：后者看不见未跟踪文件，而"新加了一个文件但没测"
    恰恰是最常见的漏网形状。但 porcelain 只见状态、不见内容，所以还要把它点名的
    文件连字节一起散列：`tests/test_gate_stamp.py` 用真实临时 git 仓反证
    「改内容而 status 文本不变 ⇒ 戳必须失效」。
    """
    status = _porcelain(repo)
    h = hashlib.sha256(status.encode("utf-8"))
    root = Path(repo)
    for line in status.splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        if " -> " in path:                      # rename 行：只关心新路径的当前内容
            path = path.split(" -> ", 1)[1]
        p = root / path
        if p.is_file():
            files = [p]
        elif p.is_dir():                        # 未跟踪目录：porcelain 只给一行 `?? dir/`
            files = [f for f in sorted(p.rglob("*")) if f.is_file()]
        else:                                   # 已删除：状态行本身已变，无需额外内容
            continue
        for f in files:
            rel = f.relative_to(root).as_posix()
            h.update(b"\0F\0" + rel.encode("utf-8") + b"\0")
            try:
                h.update(hashlib.sha256(f.read_bytes()).digest())
            except OSError:
                h.update(b"<unreadable>")       # 不静默跳过：读不到也要让戳变化
    return h.hexdigest()


def write_stamp(repo: Path | str, *, mode: str, tests: int = 0,
                verify: str = "") -> Path:
    """跑绿之后写戳（原子替换，避免读到半份 JSON）。"""
    p = stamp_path(repo)
    info = {
        "head": git_head(repo),
        "worktree": worktree_digest(repo),
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": mode,            # unit | quick | all
        "tests": tests,
        "verify": verify,        # PASS / ""（未跑 verify）
    }
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


def read_stamp(repo: Path | str) -> dict | None:
    p = stamp_path(repo)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def clear_stamp(repo: Path | str) -> None:
    """跑红即删戳。**不保留**上一次的绿 —— 那正是最危险的假证据。"""
    try:
        stamp_path(repo).unlink()
    except OSError:
        pass


def gate_note(*, bypassed: bool = False, ok: bool = False, head: str = "") -> str:
    """构建元信息里 `gate_stamp` 字段该写什么 —— 三态，不许含糊。

    * 显式逃生（``--no-gate-check``）⇒ ``"bypassed"``，**优先级最高**：
      哪怕本机恰好留着一张有效绿戳，也不许借它的绿把"这轮没验"写成 HEAD sha；
    * 验过且有效 ⇒ HEAD 短 sha（事后可追溯到是哪一次绿）；
    * 验过但无效且非逃生 ⇒ ``"refused"``（构建会被 `return 2` 挡下，
      本不会走到写元信息；留一个显式值便于单测与自检机检）。

    为什么单独抽成纯函数：`tools/build.py` 的 ``--no-gate-check`` 曾把
    ``elif args.no_gate_check: GATE_NOTE = "bypassed"`` 写在
    ``if args.check_gates or not args.no_gate_check`` 里面 —— 该分支恒不可达，
    产物因此记成 ``"unknown"``，与帮助文本 / 本模块 docstring 的承诺相反。
    把语义收在这里，才有办法不真跑一次构建就把它钉住。
    """
    if bypassed:
        return "bypassed"
    if ok:
        return head[:8] or "ok"
    return "refused"


def check(repo: Path | str, *, head: str | None = None,
          worktree: str | None = None) -> tuple[bool, str]:
    """构建前的判定：`(ok, reason)`。

    `head` / `worktree` 允许调用方传入（便于单测），不传则现取。
    """
    info = read_stamp(repo)
    if not info:
        return False, ("没有门禁戳：先跑 `python tests/run_all.py --quick`（或 --all）并跑绿。"
                       "本仓 2026-10-17~10-29 曾带着 13 项红出了六轮交付，这就是这道闸的由来。")
    cur_head = git_head(repo) if head is None else head
    cur_tree = worktree_digest(repo) if worktree is None else worktree
    if info.get("head") != cur_head:
        return False, (f"门禁戳是给 {str(info.get('head'))[:8]} 打的，当前 HEAD 是 "
                       f"{cur_head[:8]} —— 测试跑完之后代码变过，重跑测试。")
    if info.get("worktree") != cur_tree:
        return False, ("门禁戳打完之后工作树变过（含未提交/未跟踪文件）—— 当前这棵树的代码"
                       "没被测试覆盖过，重跑 `python tests/run_all.py --quick`。")
    if str(info.get("verify", "")).upper() != "PASS":
        return False, (f"门禁戳是 {info.get('mode')} 模式打的、没跑 verify 组 —— "
                       "构建前请用 `--quick` 或 `--all` 跑一次。")
    return True, (f"门禁戳有效（{info.get('written_at')}，{info.get('mode')}，"
                  f"{info.get('tests')} 项单测 + verify PASS，HEAD {cur_head[:8]}）")
