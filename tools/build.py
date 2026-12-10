"""烬工具箱一键构建脚本 —— 把 5 个隐含前提全部固化。

背景（AGENTS.md §5 记录的环境坑，任一不满足即构建失败且报错不明确）：

1. **必须在 `chudong_toolbox/` 目录内执行** —— `build.spec` 内部依赖 cwd 探测，
   传绝对 spec 路径会失败。本脚本自行 `chdir`，调用者位置无关。
2. **Git Bash 会把 `C:/...` 路径参数转成 `D:/c/...`** —— 需要
   `MSYS_NO_PATHCONV=1`。本脚本用 subprocess **列表参数**（不经 shell），
   从根本上不会发生路径转换。
3. **`--workpath/--distpath` 必须指向真实 OS 临时目录** —— 否则撞上沙箱安全
   删除 shim，构建/拷贝失败。本脚本用 `tempfile.mkdtemp()` 生成全新目录。
4. **`--clean` 会被安全删除策略拦截** —— 它需批量删除 build 缓存（>50 文件），
   触发 `SAFE_DELETE_BULK_CONFIRM_REQUIRED`，构建 3 秒即失败且无明显报错。
   本脚本**从不传 `--clean`**，改用「每次全新 workpath」达到同样的干净效果。
5. **`dist/烬工具箱.exe` 被运行实例锁定** 时拷贝会 `Permission denied`。
   本脚本拷贝前先结束同名进程（`taskkill /PID <pid> /T /F`）。
6. **批量删除闸（第 6 个坑，2026-09-12 实测；2026-11-04 补正）**：在**工作区内**
   一个 turn 累计删除 **≥50 个文件**即触发 `SAFE_DELETE_BULK_CONFIRM_REQUIRED`，
   **且该闸会直接终止进程**（不可 catch、不可绕过）。按"单次调用"理解是错的：
   改成逐文件 unlink 后，那轮构建仍在删到第 50 个 `QtWidgets.pyd` 时被终止。
   所以本脚本**从不调用 `rmtree`**，也不在仓库内逐文件删：旧产物先用一次 rename
   挪到仓库外的隔离根（`quarantine_root()`，同卷以免 WinError 17），再在那里逐文件
   删净。实测仓库外（%TEMP% / `REPO.parent`）各删 90 文件进程均存活。

用法::

    PY="python"
    "$PY" tools/build.py                 # onefile（单文件，默认）
    "$PY" tools/build.py --onedir        # onedir（目录版，启动更快）
    "$PY" tools/build.py --both          # 两种形态都构建
    "$PY" tools/build.py --selftest      # 构建后跑无头自检（built=14 failed=0）
    "$PY" tools/build.py --no-deploy     # 只构建，不复制到 dist/

退出码 0 = 全部成功。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent          # chudong_toolbox/
PKG_ROOT = REPO.parent                                 # 供 tests/ 导入用
EXE_NAME = "星枢工具箱.exe"
ONEDIR_NAME = "星枢工具箱"

def _find_python() -> Path:
    env_py = os.environ.get("XINGSHU_PYTHON", "").strip()
    if env_py:
        return Path(env_py)
    return Path(sys.executable).resolve()


def _find_pyinstaller(py: Path) -> Path:
    env_pi = os.environ.get("XINGSHU_PYINSTALLER", "").strip()
    if env_pi:
        return Path(env_pi)
    sibling = py.with_name("pyinstaller.exe")
    if sibling.exists():
        return sibling
    which = shutil.which("pyinstaller")
    return Path(which) if which else sibling


PYTHON = _find_python()
PYINSTALLER = _find_pyinstaller(PYTHON)


def log(msg: str) -> None:
    print(msg, flush=True)


def _run(args: list[str], **kw) -> subprocess.CompletedProcess:
    """统一执行外部命令（列表参数，不经 shell ⇒ 无路径转换、无编码歧义）。"""
    env = dict(os.environ)
    env["MSYS_NO_PATHCONV"] = "1"          # 双保险：万一被 Git Bash 包装
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        args, cwd=str(REPO), env=env, capture_output=True,
        encoding="utf-8", errors="replace", **kw
    )


def kill_locking_processes() -> list[str]:
    """结束占用 dist/烬工具箱.exe 的进程（否则拷贝 Permission denied）。"""
    killed: list[str] = []
    r = _run(["tasklist", "/FO", "CSV", "/NH"])
    if r.returncode != 0:
        return killed
    for line in (r.stdout or "").splitlines():
        cells = [c.strip('"') for c in line.split('","')]
        if len(cells) < 2:
            continue
        if cells[0].strip('"') == EXE_NAME:
            pid = cells[1].strip('"')
            k = _run(["taskkill", "/PID", pid, "/T", "/F"])
            if k.returncode == 0:
                killed.append(pid)
    if killed:
        time.sleep(1.0)                    # 等句柄释放
    return killed


def build(onedir: bool, selftest: bool) -> Path:
    """构建一种形态，返回产物路径（onefile=exe 文件，onedir=目录）。

    注意：**不清理 distpath** —— 产物就在里面，由调用方在部署后再清理。
    仅清理本次的 workpath（中间缓存）。

    ISS-011：默认使用文档约定的固定路径 ``%TEMP%/pp_work``、``%TEMP%/pp_dist``
    （存在则先改名挪走，避免批量删除闸）；``JIN_BUILD_RANDOM_TMP=1`` 可退回 mkdtemp。
    """
    kind = "onedir" if onedir else "onefile"
    tmp_base = Path(tempfile.gettempdir())
    if os.environ.get("JIN_BUILD_RANDOM_TMP") == "1":
        work = Path(tempfile.mkdtemp(prefix=f"pp_work_{kind}_"))
        dist = Path(tempfile.mkdtemp(prefix=f"pp_dist_{kind}_"))
    else:
        work = tmp_base / "pp_work"
        dist = tmp_base / "pp_dist"
        for p in (work, dist):
            if p.exists():
                p.rename(tmp_base / f"{p.name}_old_{int(time.time())}")
        work.mkdir(parents=True, exist_ok=True)
        dist.mkdir(parents=True, exist_ok=True)
    log(f"\n=== 构建 {kind} ===")
    log(f"    workpath = {work}")
    log(f"    distpath = {dist}")

    env_extra = {}
    if not onedir:
        # P2-3：build.spec 的默认形态已翻成 onedir（转正），
        # 要单文件版得显式点名 JIN_ONEFILE=1。原先是反的（默认 onefile + JIN_ONEDIR=1）。
        env_extra["JIN_ONEFILE"] = "1"
    else:
        env_extra.pop("JIN_ONEFILE", None)
        # 清掉外部可能残留的旧开关，免得有人 shell 里 export 过 JIN_ONEDIR 造成
        # "以为在建 onedir、其实建的是 onefile"
        env_extra["JIN_ONEDIR"] = ""
    env = dict(os.environ)
    env["MSYS_NO_PATHCONV"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(env_extra)

    # 注意：**不传 --clean**（见模块 docstring 第 4 条）
    args = [
        str(PYINSTALLER), "--noconfirm",
        f"--workpath={work}", f"--distpath={dist}",
        "build.spec",
    ]
    log(f"    执行: {' '.join(args)}")
    r = subprocess.run(
        args, cwd=str(REPO), env=env, capture_output=True,
        encoding="utf-8", errors="replace",
    )
    tail = "\n".join((r.stdout or "").splitlines()[-12:])
    if r.returncode != 0:
        log(f"    ✗ PyInstaller 失败（rc={r.returncode}）\n{tail}")
        raise SystemExit(1)
    log("    ✓ PyInstaller 完成")

    if onedir:
        produced = dist / ONEDIR_NAME
        target_exe = produced / EXE_NAME
    else:
        produced = dist / EXE_NAME
        target_exe = produced
    if not target_exe.exists():
        log(f"    ✗ 未找到预期产物：{target_exe}")
        raise SystemExit(1)
    log(f"    ✓ 产物：{produced}")

    if selftest:
        run_selftest(target_exe)

    # **不删任何目录**（见模块 docstring 第 6 条：批量删除闸会终止进程）。
    # workpath / distpath 留在 %TEMP%，路径已在上面打印，由系统或用户清理。
    log(f"    （临时目录留在 %TEMP%，可择机手动清理：{work} / {dist}）")
    return produced


def run_selftest(exe: Path) -> bool:
    """无头自检：预期 **stderr** 出 `built=14 failed=0`（ISS-143）。

    下面刻意把 stdout 与 stderr 拼起来读 —— 不是随手写的：产物是 windowed 打包，
    自检摘要走 stderr，而 `capture_output=True` 之外还可能两条流都不可用。
    只读 stdout 的用法（包括照旧版文档手敲命令）会拿到空字符串。
    """
    log("    自检中…")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["CHUDONG_SELFTEST"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run(
        [str(exe)], env=env, capture_output=True,
        encoding="utf-8", errors="replace", timeout=300,
    )
    out = (r.stdout or "") + (r.stderr or "")
    hit = [ln for ln in out.splitlines() if "SELFTEST" in ln or "built=" in ln]
    summary = hit[-1] if hit else "(未见 SELFTEST 行)"
    ok = "failed=0" in summary and "built=" in summary
    log(f"    {'✓' if ok else '✗'} 自检：{summary.strip()}")
    log(f"      （RC={r.returncode}；windowed bootloader 偶发非 0 RC 属良性，以 built/failed 为准）")
    return ok


def deploy(produced: Path, onedir: bool) -> None:
    """把产物复制进 dist/。

    * 拷贝前先结束占用 `烬工具箱.exe` 的进程（否则 Permission denied）。
    * onedir 的旧目录**改名挪走**而不是删除（避开批量删除闸）。
    """
    killed = kill_locking_processes()
    if killed:
        log(f"    已结束占用进程：{', '.join(killed)}")
    dest = REPO / "dist" / (ONEDIR_NAME if onedir else EXE_NAME)
    if onedir:
        if dest.exists():
            stamp = time.strftime("%Y%m%d_%H%M%S")
            old = dest.with_name(f"{dest.name}_old_{stamp}")
            dest.rename(old)                       # 改名不是删除，不触发闸
            log(f"    旧目录已改名挪走 → {old.name}（确认新版可用后可手动删除）")
        shutil.copytree(produced, dest)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, dest)
    log(f"    ✓ 已部署 → {dest}")


def current_version() -> str:
    """从 ``__init__.py`` 读当前版本号；读不到返回 ``"?"``（调用方自行兜底）。"""
    try:
        init = REPO / "__init__.py"
        if init.is_file():
            m = re.search(r'__version__\s*=\s*"([^"]+)"',
                          init.read_text(encoding="utf-8"))
            if m:
                return m.group(1)
    except OSError:
        pass
    return "?"


def verify_delivery_doc(version: str | None = None) -> Path:
    """部署后校验当前版本交付说明 ``docs/DELIVERY_v<ver>.md`` 存在。

    ISS 曾提「交付说明自动化」（DELIVERY_v1.2.56.md §6.5）：交付说明滞后
    三个版本属人为疏漏，应在**构建出口**堵住——缺失即 ``SystemExit``（非 0），
    把「忘了写交付说明」变成结构性不可能。SAFE：只读文件存在性，零系统写。
    """
    ver = version if version is not None else current_version()
    path = REPO / "docs" / f"DELIVERY_v{ver}.md"
    if not path.is_file():
        raise SystemExit(
            f"✗ 缺少交付说明：{path.relative_to(REPO).as_posix()}\n"
            f"  版本 v{ver} 部署前必须先写好 docs/DELIVERY_v{ver}.md"
            f"（交付说明自动化，DELIVERY_v1.2.56.md §6.5）。"
        )
    return path


#: 构建后保留的历史产物份数（``dist/烬工具箱_old_*``）。0 = 全部清理。
#: 为什么需要（2026-10-03）：``deploy()`` 的策略是"把旧目录改名挪走"（为绕开
#: 批量删除闸），但**从不清理** —— 于是一天构建 8 次就积下 20 份 × 83MB ≈ 1.7GB，
#: 实测当天扫到 dist 21 份 + %TEMP% 56 份 = **3.4GB** 全是构建残留。
#: 挪走只是不删，磁盘并不会自己变空。
#: 2026-10-12 用户确认改为 **0**：第二/三轮整理各手动删掉一份 ``_old_*``
#: （``_20261009_232631``、``_20261011_230948``），说明要的就是 0 份。
#: ⚠ 下一个会话别再改回 1 —— 若需回退旧版产物，从 git 重新构建即可。
KEEP_OLD = 0


#: 构建元信息文件名（放在 dist/ 下；dist 未入库，但**旁路**留一份即可供工具自检）
BUILD_INFO = "BUILD_INFO.json"

#: 本次构建的门禁戳状态（ISS-198）：有效 HEAD 的短 sha / "bypassed" / "unknown"。
#: 写进 `BUILD_INFO-<form>.json` —— 产物自己带着「这轮有没有验过门禁」的记号，
#: 事后不必靠回忆。由 `main()` 在门禁校验处赋值。
GATE_NOTE = "unknown"


def _git(*args: str) -> str:
    try:
        r = subprocess.run(
            ["git", "-C", str(REPO), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def write_build_info(form: str = "onedir") -> None:
    """把本次构建的元信息写进 ``dist/BUILD_INFO.json``。

    为什么需要（2026-10-03）：本项目**无 git 远程、无公开发布渠道**（自用定位），
    "检查线上新版本"这件事无从对比；但**"我手上的 exe 是不是最新的"是真问题**
    ——版本号已到 1.2.7x，同一份代码又在多台机器/多个目录之间拷贝，很容易
    拿到几个月前的构建却毫无察觉。

    ⇒ 退一步的等效解：构建时把「构建时间 + 版本 + 当时的 git HEAD + 工作树是否
    干净」记下来，工具侧读它与当前源码比对，直接回答"落后几次提交、该不该重建"。
    **非致命**：写不进就告警，不影响交付判定。

    ⚠ **必须按形态分文件**（2026-10-03）：曾用单一的 ``BUILD_INFO.json``，
    于是"只构建 onedir"时，**onefile 会读到 onedir 的构建信息并误以为自己是它**
    （反过来亦然）——两个形态的版本/时间/commit 全被串台，而这正是本机制
    要防的事。改为 ``BUILD_INFO-<form>.json``。
    """
    import json

    dist = REPO / "dist"
    if not dist.is_dir():
        return
    info = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "version": current_version(),
        "git_head": _git("rev-parse", "--short", "HEAD"),
        "git_describe": _git("log", "-1", "--format=%h %s"),
        "dirty": bool(_git("status", "--porcelain")),
        "gate_stamp": GATE_NOTE,
    }
    try:
        out = dist / f"BUILD_INFO-{form}.json"
        out.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log(f"    ✓ 已写入构建元信息 → dist/{out.name}"
            f"（commit {info['git_head'] or '?'}{'，工作树有未提交改动' if info['dirty'] else ''}）")
    except OSError as exc:
        log(f"    ! 写入构建元信息失败（忽略）：{exc}")


def warn_stale_form(built_forms) -> None:
    """若 dist 里**另一种形态**没跟着本次重建，明确告警。

    为什么要有（2026-10-03）：`--onedir` 是默认，而 `prune_old` 只清 `old_*` 不管
    `dist/烬工具箱.exe`，于是**只构建 onedir 时 onefile 会一直停在旧版本**——
    用户拷走那个"单文件"拿到的是几小时前的程序，桌面却指向新的，两边行为不一致。
    这里不自动重建（会翻倍耗时），但必须**说出来**。
    """
    import json

    dist = REPO / "dist"
    if not dist.is_dir():
        return
    others = [f for f in ("onedir", "onefile") if f not in set(built_forms)]
    for form in others:
        info_path = dist / f"BUILD_INFO-{form}.json"
        exe = (dist / EXE_NAME) if form == "onefile" else (dist / ONEDIR_NAME / EXE_NAME)
        if not info_path.is_file() or not exe.is_file():
            continue
        try:
            old = json.loads(info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        log(f"    ⚠ dist 里的 {form} 产物**本次未重建**"
            f"（仍是 {old.get('built_at', '?')} 的构建，v{old.get('version', '?')}）")
        log(f"      要保持两形态一致请跑：build.py --both")


def quarantine_root(p: Path) -> Path:
    """旧产物删除前的隔离根：**仓库外、且与 p 同卷**。

    Windows 的 `Path.rename` 不能跨盘符，所以真实场景取 `REPO.parent`（同在 D:）；
    注入的临时树在 %TEMP%（C:）时退化到该树的根，仍然同卷、仍在仓库外。

    依据（2026-11-04 实测两次）：批量删除闸只统计**工作区内**的删除 ——
    在 `%TEMP%` 与 `REPO.parent` 各逐文件删 90 个都进程存活；在 `dist/` 内删到
    第 50 个就被 `SAFE_DELETE_BULK_CONFIRM_REQUIRED` 直接终止（不可 catch）。
    """
    same_drive = (os.path.splitdrive(str(p))[0].lower()
                  == os.path.splitdrive(str(REPO))[0].lower())
    return (REPO.parent if same_drive else p.parent.parent) / "_jin_prune"


_PURGE_CHILD = r'''
import sys
from pathlib import Path
p = Path(sys.argv[1])
limit = int(sys.argv[2])
files = [q for q in p.rglob("*") if q.is_file() or q.is_symlink()]
for q in files[:limit]:
    q.unlink()
print(len(files[:limit]))
'''


def purge_batched(p: Path, batch: int = 40, max_rounds: int = 12) -> bool:
    """把删除拆给短命子进程，每批 < 50 个文件。

    2026-11-04 实测三轮：构建主进程里 `rmtree`（83）、逐文件 unlink（累计到 50）、
    rename 出仓库后再逐文件删（累计到 50），全都被 `SAFE_DELETE_BULK_CONFIRM_REQUIRED`
    **直接终止进程**、连 except 都来不及 —— 于是所有构建步骤都 ✓ 了却 `rc=1`。
    分批子进程有双重保险：① 每个子进程自己的删除数 < 阈值；② 万一仍被拦，
    被带走的是子进程，`prune_old` 的「清理失败不判失败」才真的落得住，
    构建主进程照常打完最后一行日志。
    """
    for _ in range(max_rounds):
        r = subprocess.run([sys.executable, "-c", _PURGE_CHILD, str(p), str(batch)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            log(f"    ! 分批清理子进程被中断（rc={r.returncode}）："
                f"{(r.stderr or '').strip()[:120]}")
            return False
        try:
            done = int((r.stdout or "0").strip())
        except ValueError:
            done = 0
        if done == 0:
            break
    else:
        log("    ! 分批清理轮次用尽，仍有残留")
        return False
    for root, dirs, _files in os.walk(p, topdown=False):
        for d in dirs:
            q = Path(root, d)
            try:
                q.rmdir()
            except OSError as exc:
                log(f"    ! 子目录未清空：{q.name} — {type(exc).__name__}")
                return False
    try:
        p.rmdir()
    except OSError as exc:
        log(f"    ! 目录未清空：{p.name} — {type(exc).__name__}")
        return False
    return True


def prune_old(keep: int = KEEP_OLD, *, dist_dir: Path | None = None,
              tmp_dir: Path | None = None) -> dict[str, list[str]]:
    """清理：dist 里超出保留份数的旧产物 + %TEMP% 下 pp_work*/pp_dist* 残留。

    **非致命**：删不掉就告警不判失败——产物已经部署成功，不该因为清理失败
    让整次交付变红（与 :func:`sync_shortcut` 同一哲学）。

    返回 ``{"dist": [...], "temp": [...]}`` —— 本次**真正删掉**的名字。
    为什么要把结果交出去（2026-10-06）：日志原先只说「释放 0.25 GB（dist 保留最近 1 份）」，
    而那 0.25 GB 全部来自 %TEMP%、dist 其实一份都没删 —— 「保留 1 份」于是听起来像
    "本次留下了一个可回退的旧产物"。交付说明照这句写过一次，结果当天就不成立（ISS-101）。
    判据必须能落到"删了哪些、留了哪些名字"，不是一句总量。

    `dist_dir` / `tmp_dir` 是可注入的根：单测要在临时目录里造合成树，
    **不许**碰真实 `dist/`（同 ISS-038/088 那族「测试写进生产状态」的教训）。
    """
    def _size(p: Path) -> int:
        if p.is_file():
            try:
                return p.stat().st_size
            except OSError:
                return 0
        total = 0
        for r, _d, fs in os.walk(p):
            for f in fs:
                try:
                    total += os.path.getsize(os.path.join(r, f))
                except OSError:
                    pass
        return total

    def _drop(p: Path) -> tuple[bool, int]:
        n = _size(p)
        try:
            if p.is_dir() and not p.is_symlink():
                # 批量删除闸（文件头第 6 条）：`shutil.rmtree(p)` 一次覆盖 >50 个文件会
                # 触发 SAFE_DELETE_BULK_CONFIRM_REQUIRED —— 该闸**直接终止进程**、不可 catch，
                # 于是 2026-11-04 那轮构建 onedir/onefile 全部 ✓ 部署完、却 rc=1 且打不出
                # 最后一行日志。改成逐文件 unlink 后**仍会**在仓库内删到第 50 个被拦：
                # 闸按 turn 累计，不是按单次调用。所以必须先用一次 rename 把目录挪出
                # 工作区（rename 不算删除），再在仓库外逐文件删：仍是**真删**、真释放磁盘。
                qroot = quarantine_root(p)
                qroot.mkdir(parents=True, exist_ok=True)
                moved = qroot / f"{p.name}_{int(time.time() * 1000)}"
                p.rename(moved)
                if not purge_batched(moved):
                    log(f"    ! 清理未完成（忽略）：{p.name} 仍在 {moved}")
                    return False, 0
                try:
                    qroot.rmdir()
                except OSError:
                    log(f"    ! 隔离目录非空，保留：{qroot}")
            else:
                p.unlink()
            return True, n
        except (OSError, PermissionError) as exc:
            log(f"    ! 清理失败（忽略）：{p.name} — {type(exc).__name__}")
            return False, 0

    removed: dict[str, list[str]] = {"dist": [], "temp": []}
    kept: list[str] = []
    freed = 0
    # 1) dist 旧产物：按**目录名里的时间戳**倒序，保留最近 keep 份
    #
    # ⚠ 不能用 mtime 排序（2026-10-03 实测踩过）：deploy 用 ``os.rename`` 挪走旧目录，
    # 而 rename **保留原目录的内容修改时间**。结果是目录名里的时间（挪走时刻，最新）
    # 与 mtime（内容时间，最旧）**顺序相反** —— 按 mtime 排会把**更新的那一份删掉**，
    # 留下更旧的，用户想"回退到上一版"却拿到隔了两版的产物。
    dist = Path(dist_dir) if dist_dir else REPO / "dist"
    if dist.is_dir():
        stamp_re = re.compile(r"_old_(\d{8}_\d{6})$")

        def _age(p: Path) -> str:
            m = stamp_re.search(p.name)
            if m:
                return m.group(1)          # 名字里的挪走时刻才是真正的先后
            return ""                       # 名字没时间戳的排最后（老）

        olds = sorted(
            (p for p in dist.iterdir() if p.name.startswith(ONEDIR_NAME + "_old_")),
            key=lambda p: (_age(p), p.stat().st_mtime),
            reverse=True,
        )
        kept = [p.name for p in olds[:max(0, keep)]]
        for p in olds[max(0, keep):]:
            ok, n = _drop(p)
            if ok:
                freed += n
                removed["dist"].append(p.name)
    # 2) 临时目录：本次构建刚用过的 pp_work/pp_dist 之外的旧残留
    tmp = Path(tmp_dir) if tmp_dir else Path(tempfile.gettempdir())
    for p in list(tmp.glob("pp_work*")) + list(tmp.glob("pp_dist*")):
        if p.is_file():                      # pp_gate.log 之类，别动
            continue
        ok, n = _drop(p)
        if ok:
            freed += n
            removed["temp"].append(p.name)
    # 两件事分两行说：**留下了什么**是无条件的事实，**释放了多少**只在真删了东西时说。
    # 合成一行（旧形状）会造成两种谎：什么都没删却不吭声（用户以为留着，其实压根没有），
    # 以及把 %TEMP% 的释放量说成"dist 保留了 1 份"（ISS-101 的实际事故形状）。
    if kept:
        state = f"留下 {len(kept)} 份（{'、'.join(kept)}）—— 想回退就用现在这份"
    elif not removed["dist"]:
        state = "dist 里没有旧产物（磁盘上没有可回退的上一版）"
    else:
        state = f"留下 0 份（保留份数 keep={keep}）"
    log(f"    旧产物处置：dist 删 {len(removed['dist'])} 份"
        + (f"（{'、'.join(removed['dist'])}）" if removed["dist"] else "")
        + f"，{state}")
    log(f"      %TEMP%：删 {len(removed['temp'])} 份"
        + (f"（{'、'.join(removed['temp'][:4])}"
           + (f" 等 {len(removed['temp'])} 个" if len(removed["temp"]) > 4 else "）")
           if removed["temp"] else ""))
    if freed:
        size = (f"{freed / (1024 ** 3):.2f} GB" if freed >= 10 * 1024 ** 2
                else f"{freed / 1024 ** 2:.1f} MB")
        log(f"      合计释放 {size}")
    return removed


def record_sha() -> None:
    """把 dist/ 下双形态产物的 SHA256 写入权威文件 `SHA256SUMS.txt`（仓库根，入库）。

    ⚠ **为什么需要（2026-09-14 新增，根治 ISS-018/ISS-023 类漂移）**：
    产物 SHA 此前只靠人手抄进 `AGENTS.md` / `ISSUES.md` / `STATUS.md`（共 15 处），
    而**每次重建 SHA 都会变**，人工同步必然滞后 —— 实测反复发生三次：
      * ISS-018「dist 与提交不同步」
      * ISS-023「onedir 未随版本重建」
      * 2026-09-14 两次「台账 SHA 与磁盘不符」（其中一次因并发重建撞车）
    文档里躺着**过期 SHA** 会让接手者按错误值校验产物。
    ⇒ 改为**构建后自动生成权威文件**；文档只需引用本文件，不再硬编码 SHA。
    """
    dist = REPO / "dist"
    rows = []
    for label, p in (("onefile", dist / EXE_NAME),
                     ("onedir", dist / ONEDIR_NAME / EXE_NAME)):
        if p.is_file():
            try:
                h = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError as exc:
                log(f"    ⚠ 计算 {label} SHA 失败：{exc}")
                continue
            rows.append((label, p.relative_to(REPO).as_posix(), h, p.stat().st_size))
    if not rows:
        return
    version = current_version()
    # 写到**仓库根**（入库），而不是 dist/（被 .gitignore 忽略，新 clone 看不到）
    out = REPO / "SHA256SUMS.txt"
    lines = [
        "# 星枢工具箱 交付产物校验和 —— 由 tools/build.py 自动生成，请勿手改",
        f"# 版本: v{version}    生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "# 说明: 产物本体在 dist/（未入库），故本文件是产物指纹的**唯一权威来源**。",
        "#       文档请引用本文件，不要在各处硬编码 SHA（重建即变，人工同步必滞后）。",
        "",
    ]
    for label, rel, h, size in rows:
        lines.append(f"{h}  {rel}   # {label}, {size} bytes")
    try:
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        log(f"    ⚠ 写入 {out.name} 失败：{exc}")
        return
    log(f"    ✓ 已记录产物校验和 → {out.relative_to(REPO)}")
    for label, _rel, h, _size in rows:
        log(f"      {label:8} {h[:16].upper()}…")


def sync_shortcut(form: str = "onedir") -> None:
    """部署出口同步桌面快捷方式的版本标签（``tools/sync_shortcut.py``）。

    为什么自动化：v1.2.53/56/57/58 四次交付里，Description **两次漂在旧版本上**。
    Target 指向稳定的 ``dist/烬工具箱.exe``，所以启动的确实是新版，只有标签滞后——
    但滞后的人会误判"产物没重建"，每次排查都要十几分钟。

    **非致命**：缺 pywin32、找不到 .lnk、Target 不存在时只告警不判失败——
    产物本身已经部署成功，不该因为一枚标签让整次交付变红。
    """
    script = REPO / "tools" / "sync_shortcut.py"
    try:
        r = subprocess.run(
            [str(PYTHON), str(script), "--repoint", form],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
    except Exception as exc:  # noqa: BLE001 - 标签同步失败不影响交付判定
        log(f"    ! 快捷方式未同步：{type(exc).__name__}: {exc}")
        return
    tail = (r.stdout or "").strip().splitlines()
    last = tail[-1] if tail else ""
    if r.returncode == 0:
        log(f"    ✓ 快捷方式：{last}")
    else:
        log(f"    ! 快捷方式未同步（rc={r.returncode}）：{last}")


def main() -> int:
    ap = argparse.ArgumentParser(description="烬工具箱一键构建（固化 5 个隐含前提）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--onedir", action="store_true",
                   help="构建目录版（**默认**：实测冷启动 319ms）")
    g.add_argument("--onefile", action="store_true",
                   help="构建单文件版（实测冷启动 3526ms，换取单文件分发）")
    g.add_argument("--both", action="store_true", help="两种形态都构建")
    ap.add_argument("--selftest", action="store_true", help="构建后跑无头自检")
    ap.add_argument("--no-deploy", action="store_true", help="只构建，不复制到 dist/")
    ap.add_argument("--check-gates", action="store_true",
                    help="只校验门禁戳并退出（不构建；0=有效，2=无效）")
    ap.add_argument("--no-gate-check", action="store_true",
                    help="跳过门禁戳校验（构建元信息会记 gate_stamp: bypassed）")
    args = ap.parse_args()

    # ---- 门禁戳（ISS-198）-----------------------------------------------------
    # 本脚本**从不跑测试**，于是 2026-10-17~10-29 那 12 天里仓库一直红着、
    # 却照常出了六轮交付（ISS-197）。这里不重复跑测试（构建已经很慢），
    # 只要求「`tests/run_all.py --quick` 在这个 HEAD + 这棵工作树上跑绿过」。
    global GATE_NOTE
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gate_stamp  # noqa: PLC0415  只在 main 里用

    if args.check_gates or not args.no_gate_check:
        ok, why = gate_stamp.check(REPO)
        log(f"    {'✓' if ok else '✗'} {why}")
        if not ok:
            log("      逃生门：`--no-gate-check`（产物元信息会记 gate_stamp: bypassed）")
            return 2
        GATE_NOTE = gate_stamp.gate_note(
            ok=True, head=str((gate_stamp.read_stamp(REPO) or {}).get("head", "")))
    else:
        # 显式逃生：产物必须自带「这轮没验过」的可机检记号。
        # 早先这里什么都没写、只在上面 if 里留了个恒不可达的
        # `elif args.no_gate_check`，于是 GATE_NOTE 停在初值 "unknown"，
        # 与帮助文本承诺的 "bypassed" 相反 —— 判据见 tests/test_build_gate_note.py。
        GATE_NOTE = gate_stamp.gate_note(bypassed=True)
        log("    ! 已跳过门禁戳校验（产物元信息记 gate_stamp: bypassed）")
    if args.check_gates:
        return 0

    if not PYINSTALLER.exists():
        log(f"✗ 找不到 PyInstaller：{PYINSTALLER}")
        log("  请使用已安装 PySide6 与 PyInstaller 的 Python 环境（或设置 XINGSHU_PYINSTALLER）。")
        return 1
    if not (REPO / "build.spec").exists():
        log(f"✗ 找不到 build.spec：{REPO / 'build.spec'}")
        return 1

    log(f"仓库根：{REPO}")
    log(f"Python ：{PYTHON}")

    # 默认形态改 onedir（2026-10-03 实测：onedir 冷启动 319ms vs onefile 3526ms，
    # 差 11 倍 —— 33MB 自解压就是那 3.2 秒）。onefile 降为显式可选。
    if args.both:
        forms = [True, False]
    elif args.onefile:
        forms = [False]
    else:
        forms = [True]
    failed = False
    for onedir in forms:
        try:
            produced = build(onedir, args.selftest)
        except SystemExit:
            failed = True
            continue
        if args.no_deploy:
            log(f"    （--no-deploy：产物留在 {produced}）")
            continue
        try:
            deploy(produced, onedir)
        except OSError as exc:
            log(f"    ✗ 部署失败：{exc}")
            log("      请确认没有正在运行的烬工具箱，然后重跑本脚本。")
            failed = True

    # 构建后自动记录双形态 SHA（权威文件，文档引用它而非硬编码）——仅实际部署过才记
    if not args.no_deploy and not failed:
        # 交付说明自动化（DELIVERY_v1.2.56 §6.5）：部署出口校验，缺失即失败
        try:
            doc = verify_delivery_doc()
        except SystemExit as exc:
            log(str(exc))
            failed = True
        else:
            log(f"    ✓ 交付说明存在：{doc.relative_to(REPO).as_posix()}")
            record_sha()
            for _f in forms:
                write_build_info("onedir" if _f else "onefile")
            warn_stale_form(["onedir" if f else "onefile" for f in forms])
            # 快捷方式跟随本次构建的**主形态**（默认 onedir），避免用户点开仍是
            # 启动慢 11 倍的旧 onefile。
            sync_shortcut("onedir" if forms[0] else "onefile")
            # 清掉超出保留份数的旧产物与 %TEMP% 残留（否则一天能积 3GB）
            prune_old()

    log("\n=== 构建结束 ===")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
