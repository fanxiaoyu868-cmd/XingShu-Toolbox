r"""F6 无头 CLI 门禁：命令能跑、JSON 有约定键、**且全程没有 Qt**（ISS-060 配套）。

## 这个门禁在守什么

`docs/ACCEPTANCE_v1.2.50.md` 里有几行长期标 SKIP，原因不是"没实现"，而是只能靠人
点界面确认。CLI 把这几行变成可复跑命令；但"无头"这个性质本身很容易被破坏而无人察觉
——某天有人在 `cli.py` 里顺手 `from PySide6.QtCore import QTimer`，界面照样能开，
只有"服务/计划任务/无显示环境"这条用途静默失效。所以这里断言的不是"输出对不对"，
而是**跑完之后 `sys.modules` 里一个 Qt 模块都没有**。

## 三条容易写空的判据（都已加对照）

1. **PySide6 缺失会让判据变成空判据。** 如果测试解释器本身装不到 PySide6，
   "没导入 Qt"永远成立，门禁绿得毫无意义（实测踩过：本机 PATH 上的
   `python` 就没有 PySide6，只有 `$PY` 有）。⇒ 第 0 节先把"解释器能 import PySide6"
   作为一条独立检查，不成立就红。
2. **阳性对照**：另跑一个"先 import Qt 再执行同一命令"的对照进程，断言同一套解析
   逻辑能看到 QTCOUNT>0。没有这一条，"QTCOUNT=0"可能只是标记根本没打出来。
3. **静态检查用 AST 不用子串**（本项目已三次栽在"子串断言命中了自己的注释"）。

## 产物形态要两道门都过才允许启动

只测源码不足以覆盖真正的风险：windowed 打包下 `print()` 走的是空 stdout，
CLI 有没有被收进冻结包、退出码能不能落到进程上，只有跑产物才知道。
但**启动一个不认这些参数的 exe 是会弹 GUI 的**（还会往真实用户目录写配置），
所以门槛是两条一起看：
1. exe 的 VERSIONINFO 版本 == 源码 `__version__`；
2. exe 的构建时间不早于 `cli.py` 的修改时间。

第二条不是多余的：写这个门禁的当下，`dist/` 里的产物版本与源码**同为 v1.2.70**，
但它是在 `cli.py` 存在之前构建的 —— 只看版本就会把一个"参数当空气、直接起界面"的
旧 exe 拉起来。任一条件不满足就如实打印 `SKIP（原因）` 并计入分母行，重建后自动生效。
`--version` 握手失败或超时则整段判失败且不再往下发命令。

## 两种形态断言的东西不一样，不装作一样

"跑完 CLI 后 `sys.modules` 里没有 Qt"这条**只在源码形态断言**——那是能读到自己模块表的
唯一途径。产物是外部进程，从外面读不到它的 `sys.modules`，所以产物形态改断两条
**确实观测得到**的：① 进程自己退出且 rc=0（进了 GUI 事件循环就永远不会退，配超时判红）；
② `--json` 是**纯 ASCII 字节**且按 UTF-8 解得开。

②起初只是"顺手加的严格化"，结果它抓到一个只有跑产物才能发现的问题：冻结的 windowed exe
按系统 ANSI 码页（本机 cp936）写 stdout，且**不受 `PYTHONIOENCODING` 影响**，
`ensure_ascii=False` 于是吐出一段 GBK 字节的 JSON——本机源码态跑一切正常（因为本机用户环境
变量设了 utf-8），换成 UTF-8 消费者（jq / 另一台机器 / 计划任务）连解码都过不去，
而 RFC 8259 规定交换格式必须是 UTF-8。修法见 `cli._emit`：JSON 一支强制 ASCII 转义。
人类可读那一支仍走本地码页（它本来就是给当前终端看的），所以本文件的
`_decode()` 要"先 UTF-8 失败再退 ANSI"，否则第 4 节那些中文字样断言会在产物态假红。

    "$PY" tests/verify_cli.py            # 单独跑
    "$PY" tests/run_all.py --all         # 已入 SAFE 组

零系统写入：命令本身只读；唯一落盘的 `--export-audit` 写到临时目录，
并断言真实审计文件前后逐字节相同。
"""
from __future__ import annotations

import ast
import concurrent.futures
import hashlib
import json
import locale
import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent          # chudong_toolbox/
if BASE.name != "chudong_toolbox" and "chudong_toolbox" not in sys.modules:
    import importlib.util as _importlib_util

    _spec = _importlib_util.spec_from_file_location(
        "chudong_toolbox",
        str(BASE / "__init__.py"),
        submodule_search_locations=[str(BASE)],
    )
    if _spec and _spec.loader:
        _pkg = _importlib_util.module_from_spec(_spec)
        sys.modules["chudong_toolbox"] = _pkg
        _spec.loader.exec_module(_pkg)
_MAIN_DIR = str(Path(__file__).resolve().parent)
if _MAIN_DIR not in sys.path:
    sys.path.insert(0, _MAIN_DIR)
from _artifact import file_version, versions_match   # noqa: E402  产物取数共用一份
MAIN = BASE / "main.py"
CLI_SRC = BASE / "core" / "framework" / "cli.py"
TIMEOUT = 240
#: 产物握手单独给短超时：不认参数的旧 exe 会进 GUI 事件循环，
#: 让它卡满 4 分钟只是把门禁拖慢；90 秒足够判定"它没退出"。
HANDSHAKE_TIMEOUT = 90

checks = 0
failures = 0
skips: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures += 1


def note_skip(label: str, reason: str) -> None:
    """跳过必须留下痕迹：静默 skip 的门禁等于没有门禁。"""
    skips.append(label)
    print(f"  [SKIP] {label} — {reason}")


#: 被执行的入口。用 runpy 跑**真实的 main.py**，跑完再看自己的 sys.modules，
#: 这样"没导入 Qt"是对真实启动路径的断言，不是对某个替身脚本的断言。
RUNNER = textwrap.dedent('''
    import runpy, sys
    _main = {main!r}
    sys.argv = [_main] + sys.argv[1:]
    try:
        runpy.run_path(_main, run_name="__main__")
        _code = 0
    except SystemExit as _e:
        _c = _e.code
        _code = 0 if _c is None else (_c if isinstance(_c, int) else 1)
    _qt = sorted(m for m in sys.modules if m == "PySide6" or m.startswith("PySide6."))
    sys.stderr.write("JINGATE QTCOUNT=%d QT=%s\\n" % (len(_qt), ",".join(_qt[:3])))
    sys.stderr.write("JINGATE RC=%d\\n" % _code)
    sys.stderr.flush()
''')

RUNNER_DIR = Path(tempfile.mkdtemp(prefix="jin-cli-gate-"))
RUNNER_PATH = RUNNER_DIR / "runner.py"


def write_runner() -> None:
    RUNNER_PATH.write_text(RUNNER.format(main=str(MAIN)), encoding="utf-8")


def _decode(raw: bytes) -> str:
    """按 utf-8 严格解，失败再退到本机 ANSI 码页，最后才 replace。

    必须这样：人类可读那一支（--help / 不带 --json 的输出）**本来就该是当前终端的
    码页**，本机实测是 cp936。固定按 utf-8 读会把"只读"两个字解成乱码，
    于是断言中文字样的那条检查会在产物态假红——错在读取方，不在被测方。
    """
    if raw is None:
        return ""
    for enc in ("utf-8", locale.getpreferredencoding(False) or "utf-8"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def run_python(args: list[str], exe: str | None = None,
               env: dict[str, str] | None = None,
               timeout: int = TIMEOUT) -> subprocess.CompletedProcess:
    real_exe = exe or sys.executable
    script = RUNNER_PATH if exe is None else None
    argv = [real_exe] + ([str(script)] if script else []) + args
    e = dict(os.environ)
    e["QT_QPA_PLATFORM"] = "offscreen"          # 兜底：万一真起了 GUI 也不许画到屏幕上
    e["CHUDONG_NO_CONFIG_FLUSH"] = "1"
    if env:
        e.update(env)
    try:
        r = subprocess.run(argv, capture_output=True, encoding=None,
                           cwd=str(BASE), env=e, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        # 超时不是崩溃而是**一条信号**：说明这条命令没自己退出，最可能是走到了 GUI 事件循环。
        # 报成 rc=-1 让对应的 check 变红，而不是让整个门禁异常终止。
        out = exc.stdout or b""
        err = exc.stderr or b""
        r = subprocess.CompletedProcess(
            argv, -1,
            (out if isinstance(out, str) else out.decode("utf-8", "replace"))
            + f"\nTIMEOUT after {timeout}s（疑似未命中 CLI 分支、起了 GUI）",
            (err if isinstance(err, str) else err.decode("utf-8", "replace"))
            + f"\nTIMEOUT after {timeout}s")
        return r
    r.stdout, r.stderr = _decode(r.stdout), _decode(r.stderr)
    return r


def markers(proc: subprocess.CompletedProcess) -> tuple[int | None, int | None, str]:
    """解析 (RC, QTCOUNT, Qt 模块样例)。

    两个都可能返回 None——**含义不同，别糊在一起**：
    * 跑源码（经 runner.py）时 None = 标记没打出来 = 判据本身失效，必须红；
    * 跑产物（直接起 exe，没有 runner）时"没有标记"是**预期**的，
      因为没法从一个外部进程里读它自己的 `sys.modules`。此时 RC 取 `proc.returncode`。
    所以要不要接受 None 由调用方按形态决定（见 `run_commands` 的 `form`）。
    """
    rc = qt = None
    sample = ""
    for ln in (proc.stderr or "").splitlines():
        if "JINGATE RC=" in ln:
            rc = int(ln.split("JINGATE RC=", 1)[1].split()[0])
        elif "JINGATE QTCOUNT=" in ln:
            body = ln.split("JINGATE QTCOUNT=", 1)[1]
            qt = int(body.split()[0])
            if "QT=" in body:
                sample = body.split("QT=", 1)[1].strip()
    return rc, qt, sample


def exit_code(proc: subprocess.CompletedProcess, form: str) -> int | None:
    """退出码：源码态信标记（那是我们自己回写的），产物态信进程返回码。"""
    rc = markers(proc)[0]
    if form == "产物":
        return proc.returncode if rc is None else rc
    return rc


def json_payload(proc: subprocess.CompletedProcess) -> dict | None:
    for ln in (proc.stdout or "").splitlines():
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                return json.loads(ln)
            except json.JSONDecodeError:
                return None
    return None


def audit_sha() -> str:
    sys.path.insert(0, str(BASE.parent))
    from chudong_toolbox.modules.audit import engine as audit
    p = audit.audit_path()
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "<absent>"


def audit_count() -> int:
    sys.path.insert(0, str(BASE.parent))
    from chudong_toolbox.modules.audit import engine as audit
    return len(audit._read_all())


def source_version() -> str:
    sys.path.insert(0, str(BASE.parent))
    from chudong_toolbox import __version__
    return __version__


#: ---------------- 静态：AST 找 Qt 导入 ----------------

def qt_imports(path: Path) -> list[str]:
    """返回该文件里所有指向 PySide6 的导入（含函数体内的延迟导入）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split(".")[0] == "PySide6"]
        elif isinstance(node, ast.ImportFrom) and node.module \
                and node.module.split(".")[0] == "PySide6":
            found.append(node.module)
    return found


def qt_in_run_body(path: Path) -> tuple[int, int]:
    """bootstrap.run 里 CLI 分派与 Qt 导入各自的**源码行号**（后者未找到记 -1）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "run"), None)
    if fn is None:
        return -1, -1
    cli_line = qt_line = -1
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "dispatch":
            cli_line = node.lineno
        if isinstance(node, ast.ImportFrom) and node.module \
                and node.module.split(".")[0] == "PySide6":
            qt_line = node.lineno if qt_line < 0 else qt_line
    return cli_line, qt_line


#: ---------------- 产物版本号（VERSIONINFO） ----------------
#: 读取与归一化住在 `tests/_artifact.py`，与 `verify_ui_geometry` 的产物分支共用一份
#: （ISS-156 的形状：同一条规则在各门禁里留私有副本 ⇒ 改一边忘另一边，且没人会被红）。


def json_raw(args: list[str], exe: str | None = None) -> tuple[bytes, int]:
    """跑一次，返回**未解码的 stdout 字节** + 退出码。

    这条检查必须看字节：先解码再判断就等于把要查的东西（码页）丢掉了。
    """
    argv = [exe or sys.executable] + ([] if exe else [str(RUNNER_PATH)]) + args
    e = dict(os.environ)
    e["QT_QPA_PLATFORM"] = "offscreen"
    e["CHUDONG_NO_CONFIG_FLUSH"] = "1"
    try:
        r = subprocess.run(argv, capture_output=True, cwd=str(BASE), env=e, timeout=TIMEOUT)
        return r.stdout or b"", r.returncode
    except subprocess.TimeoutExpired:
        return b"<TIMEOUT>", -1


def check_json_ascii(label: str, cmd: str, exe: str | None) -> None:
    """`--json` 的字节必须是 ASCII，且按 UTF-8 解得开。"""
    raw, rc = json_raw([cmd, "--json"], exe)
    parses = False
    try:
        obj = json.loads(raw.decode("utf-8"))
        parses = isinstance(obj, dict) and "ok" in obj
    except Exception:  # noqa: BLE001 — 解不开就是要报的事实本身
        pass
    check(f"[{label}] {cmd} --json：纯 ASCII 字节且按 UTF-8 可解（与码页无关）",
          raw.isascii() and parses, f"rc={rc} bytes={raw[:76]!r}")


def run_commands(form: str, label: str, invoker, want_admin: bool,
                 exe: str | None = None) -> None:
    """四个命令的共同断言。invoker(args) -> CompletedProcess。

    `form` 决定"无头"这一条怎么落地，两种形态能观测到的东西不一样，不装作一样：
    * **源码**：经 runner 跑真实 `main.py`，能读它自己的 `sys.modules`
      ⇒ 直接断言"一个 Qt 模块都没有"（这是这条性质的实质判据）。
    * **产物**：外部进程，**读不到它内部的 `sys.modules`** ⇒ 不声称检查 Qt。
      改为两条真能观测的：① 进程**自己退出且 rc=0**（进了 GUI 事件循环就不会退，
      配合超时即判红）；② `--json` 输出是**纯 ASCII 字节**——这条不是凑数，
      它正是产物态独有的缺陷（见 `check_json_ascii`）。
    """
    src = form == "源码"

    def qt_ok(qt):
        return qt == 0 if src else qt is None

    def rc_of(p):
        return exit_code(p, form)

    p = invoker(["--version", "--json"])
    rc, qt, sample = markers(p)
    body = json_payload(p)
    check(f"[{label}] --version --json：rc=0 / JSON 有 ok,name,version / "
          + ("无 Qt" if src else "自行退出"),
          rc_of(p) == 0 and qt_ok(qt) and isinstance(body, dict)
          and {"ok", "name", "version"} <= set(body),
          f"rc={rc_of(p)} qt={qt}({sample}) body={str(body)[:80]}")
    ver = (body or {}).get("version")
    check(f"[{label}] --version 报的版本 == 源码 __version__",
          ver == source_version(), f"子进程报 {ver}，源码 {source_version()}")
    check(f"[{label}] --version 的 frozen 位如实（源码 False / 产物 True）",
          body.get("frozen") is not src, f"frozen={body.get('frozen')} 形态={form}")

    p = invoker(["--status", "--json"])
    rc, qt, sample = markers(p)
    body = json_payload(p) or {}
    keys = {"ok", "version", "admin", "data_dir", "data_dir_fallback",
            "health_score", "probes"}
    probe_shape = isinstance(body.get("probes"), dict) and body["probes"] and all(
        {"label", "value", "ok"} <= set(v) for v in body["probes"].values())
    dd = str(body.get("data_dir", ""))
    check(f"[{label}] --status --json：rc=0 / 约定键齐全 / 探测项三段齐全 / "
          + ("无 Qt" if src else "自行退出"),
          rc_of(p) == 0 and qt_ok(qt) and keys <= set(body) and bool(probe_shape),
          f"rc={rc_of(p)} qt={qt}({sample}) 缺键={sorted(keys - set(body))} 探测={len(body.get('probes') or {})}")
    check(f"[{label}] --status 的 data_dir 是绝对路径且不在仓库之下（ISS-056 同源）",
          os.path.isabs(dd) and not dd.startswith(str(BASE)), dd)
    check(f"[{label}] --status 的 admin 与实际一致（bool，不是字符串）",
          isinstance(body.get("admin"), bool) and body["admin"] == want_admin,
          f"报 {body.get('admin')}，实际 {want_admin}")

    p = invoker(["--list", "--json"])
    rc, qt, sample = markers(p)
    body = json_payload(p) or {}
    items = body.get("items") or []
    shape = all({"id", "label", "category", "risk", "requires_admin", "undoable"}
                <= set(it) for it in items)
    check(f"[{label}] --list --json：rc=0 / count==len(items)>0 / 每项七键 / "
          + ("无 Qt" if src else "自行退出"),
          rc_of(p) == 0 and qt_ok(qt) and shape and body.get("count") == len(items) > 0,
          f"rc={rc_of(p)} qt={qt}({sample}) count={body.get('count')} 实际={len(items)}")
    ids = [it.get("id") for it in items]
    check(f"[{label}] --list 未执行任何动作（id 无重复、无 None，且审计文件随后仍逐字节不变）",
          len(ids) == len(set(ids)) and all(ids), f"{len(ids)} 项")

    p = invoker(["--help"])
    txt = p.stdout or ""
    check(f"[{label}] --help：rc=0 且列出四条命令并声明只读",
          rc_of(p) == 0 and all(k in txt for k in ("--version", "--status", "--list",
                                                   "--export-audit")) and "只读" in txt,
          f"rc={rc_of(p)}")

    p = invoker(["--list"])
    check(f"[{label}] 人类可读输出（不带 --json）首行给出条数",
          rc_of(p) == 0 and (p.stdout or "").lstrip().startswith("共"),
          (p.stdout or "").splitlines()[:1])

    # --json 必须是 ASCII 字节。这一条在产物态不是凑数：实测冻结的 windowed exe 按
    # 系统 ANSI 码页写 stdout 且不吃 PYTHONIOENCODING，ensure_ascii=False 会吐出
    # GBK 字节的 JSON，按 UTF-8 读直接解不开（RFC 8259 要求交换格式为 UTF-8）。
    for cmd in ("--version", "--status"):
        raw, rc = json_raw([cmd, "--json"], exe)
        parses = False
        try:
            obj = json.loads(raw.decode("utf-8"))
            parses = isinstance(obj, dict) and obj.get("ok") is True
        except Exception:  # noqa: BLE001 — 解不开本身就是要报出的事实
            pass
        check(f"[{label}] {cmd} --json：纯 ASCII 字节且按 UTF-8 可解（与码页无关）",
              raw.isascii() and parses, f"rc={rc} isascii={raw.isascii()} "
                                        f"bytes={raw[:72]!r}")

    # 每条已登记命令都要能被 `--json` 消费。**这条不是重复上面两行**：上面只挑了
    # `--version`/`--status`，而实测 `--timer measure --json` 因为
    # `Result(extra=<本来就带 ok 的模块 dict>)` 撞上核心键守卫，命令**只吐 traceback**
    # —— 一个"没被枚举到的命令"就是没被检查过的命令。
    #
    # 只枚举**顶层命令**是不够的：`--timer --json` 落在 auto 分支，它压根不碰核心键，
    # 于是"跑过了 --timer"会让人以为 --timer 全部分支都验过（出事的 measure 反而没跑到）。
    # 子命令清单从 cli.py 源码现抓（`if sub == "..."`），清单与代码脱钩时它会自己变。
    from chudong_toolbox.core.framework import cli as _cli_mod

    # --export-audit 要路径参数、且真往磁盘写文件，它的 --json 在下方用临时路径单独验
    sweep_skip = {"--export-audit"}
    cases = [[c, "--json"] for c in _cli_mod.CLI_COMMANDS if c not in sweep_skip]
    # `--timer scan` 会写 HKLM（管理员机上真改系统），门禁保持只读，不枚举它
    sub_skip = {"scan"}
    subs = re.findall(r'if sub == "([a-z-]+)"', CLI_SRC.read_text(encoding="utf-8"))
    cases += [["--timer", s, "--json"] for s in subs if s not in sub_skip]
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(4, max(1, len(cases)))
    ) as pool:
        results = list(pool.map(lambda a: (a, json_raw(a, exe)), cases))
    for argv, (raw, rc) in results:
        obj = None
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001 — 解不开就是要报出的事实（崩溃时输出是 traceback）
            pass
        check(f"[{label}] {' '.join(argv)}：JSON 解得开且 ok 是 bool"
              f"（枚举 {len(cases)} 条 = 顶层 {len(cases) - len(subs) + len(sub_skip)}"
              f" + 只读子命令 {len(subs) - len(sub_skip)}）",
              isinstance(obj, dict) and isinstance(obj.get("ok"), bool),
              f"rc={rc} isascii={raw.isascii()} bytes={raw[:72]!r}")


def main() -> int:
    write_runner()
    sys.path.insert(0, str(BASE.parent))
    from chudong_toolbox.core.admin import is_admin as real_is_admin
    is_admin = bool(real_is_admin())      # 与被测代码同一实现，避免两套管理员判据

    print("== 0. 前提：判据必须有判别力 ==")
    probe = subprocess.run([sys.executable, "-c", "import PySide6.QtWidgets"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=TIMEOUT)
    qt_available = probe.returncode == 0
    check("测试解释器能 import PySide6（否则『CLI 不导入 Qt』是空判据）",
          qt_available,
          "" if qt_available else f"{sys.executable} 里没有 PySide6："
          f"{(probe.stderr or '').strip()[-120:]}")
    check("main.py 与 cli.py 都存在", MAIN.exists() and CLI_SRC.exists(), str(CLI_SRC))

    print("== 1. 纯函数：什么时候才算一次 CLI 调用 ==")
    sys.path.insert(0, str(BASE.parent))
    from chudong_toolbox.core.framework import cli

    gui_cases = [["jin"], ["jin", "D:\\some\\file.json"], ["jin", "status"],
                 ["jin", "-widgetname", "x"], ["jin", "C:\\x\\y.json"]]
    cli_cases = [["jin", "--version"], ["jin", "--status", "--json"],
                 ["jin", "--list"], ["jin", "--export-audit", "C:\\t\\a.json"],
                 ["jin", "--export-audit=C:\\t\\a.json"], ["jin", "-h"],
                 ["jin", "--nope"], ["jin", "--build-info"], ["jin", "--width", "800"]]
    bad_gui = [a for a in gui_cases if cli.wants_cli(a)]
    bad_cli = [a for a in cli_cases if not cli.wants_cli(a)]
    check(f"非 CLI 输入不误入 CLI（{len(gui_cases)} 例：无参 / 裸文件路径 / 单横线 Qt 参数）",
          not bad_gui, str(bad_gui))
    check(f"CLI 输入不漏判（{len(cli_cases)} 例，含 `--x=v` 与未知长参数）",
          not bad_cli, str(bad_cli))
    # 契约变更（2026-10-03，`85729c4`）：**未知 `--` 长参数按 CLI 处理**，不再回落 GUI。
    # 我原先断言的是旧行为（"`--list-tweaks-old` 不该进 CLI"），那是**我写窄了**：
    # 拿新命令跑旧产物时，旧产物不认识 → 走 GUI 分支 → 脚本/计划任务直接挂死。
    # GUI 侧已核实不消费任何 `--` 参数，所以这样判不误伤。
    check("未知 `--` 长参数一律按 CLI 处理（不得回落成'静默起 GUI'）",
          all(cli.wants_cli(a) for a in (["jin", "--nope"], ["jin", "--build-info"],
                                          ["jin", "--width", "800"])))
    check("dispatch(无参数) 返回 None ⇒ 交回 GUI",
          cli.dispatch(["jin"]) is None)

    p = run_python(["--definitely-not-a-command"])
    rc_unknown, qt_unknown, _ = markers(p)
    out_unknown = (p.stdout or "") + (p.stderr or "")
    check("未知命令：进程自行退出且 rc≠0，并给出可用命令清单（真子进程验证，不看函数返回值）",
          rc_unknown not in (None, 0) and "未知命令" in out_unknown
          and "--status" in out_unknown,
          f"rc={rc_unknown} 输出前 90 字={out_unknown[:90]!r}")

    print("== 2. 静态：CLI 路径不得出现 Qt ==")
    qts = qt_imports(CLI_SRC)
    check("cli.py 无任何 PySide6 导入（AST，含函数体内延迟导入）", not qts, str(qts))
    boot = BASE / "core" / "framework" / "bootstrap.py"
    cli_line, qt_line = qt_in_run_body(boot)
    check("bootstrap.run 里 CLI 分派早于 Qt 导入（行号比较）",
          cli_line > 0 and qt_line > 0 and cli_line < qt_line,
          f"dispatch 行 {cli_line} / Qt 行 {qt_line}")

    print("== 3. 源码形态：四条命令 ==")
    before = audit_sha()
    n_audit = audit_count()
    run_commands("源码", "源码", run_python, is_admin)

    p = run_python(["--export-audit", str(RUNNER_DIR / "out.json"), "--json"])
    rc, qt, sample = markers(p)
    body = json_payload(p) or {}
    ok_json = (RUNNER_DIR / "out.json").exists()
    exported = json.loads((RUNNER_DIR / "out.json").read_text(encoding="utf-8")) if ok_json else []
    check(f"--export-audit 写盘：rc=0 / count==审计真实条数({n_audit}) / 无 Qt",
          rc == 0 and qt == 0 and body.get("ok") is True and body.get("count") == n_audit
          and len(exported) == n_audit,
          f"rc={rc} qt={qt}({sample}) body={str(body)[:120]}")
    p2 = run_python(["--export-audit=" + str(RUNNER_DIR / "eq.json"), "--json"])
    check("--export-audit=<路径> 等号形式同样可用（分派与取值语法必须一致）",
          markers(p2)[0] == 0 and (RUNNER_DIR / "eq.json").exists(),
          f"rc={markers(p2)[0]} err={(p2.stderr or '')[-80:]}")
    p3 = run_python(["--export-audit"])
    rc3, _, _ = markers(p3)
    check("缺少导出路径 ⇒ rc=1 且把用法写到 stderr",
          rc3 == 1 and "用法" in (p3.stderr or ""), f"rc={rc3}")
    after = audit_sha()
    check("真实审计文件前后逐字节相同（唯一落盘命令只写用户指定的目标）",
          before == after, f"{before[:12]} → {after[:12]}")

    print("== 4. 阳性对照：证明 Qt 判据不是摆设 ==")
    control = RUNNER_DIR / "runner_with_qt.py"
    control.write_text(RUNNER.format(main=str(MAIN)).replace(
        'runpy.run_path(_main, run_name="__main__")',
        'import PySide6.QtWidgets; runpy.run_path(_main, run_name="__main__")'),
        encoding="utf-8")
    cp = subprocess.run([sys.executable, str(control), "--version", "--json"],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", cwd=str(BASE), timeout=TIMEOUT)
    crc, cqt, csample = markers(cp)
    check("故意先 import Qt 的对照进程被同一套解析判为 QTCOUNT>0",
          cqt is not None and cqt > 0, f"rc={crc} qt={cqt}({csample})")
    static_control = RUNNER_DIR / "control_qt_src.py"
    static_control.write_text("def f():\n    from PySide6.QtCore import QTimer\n"
                              "    return QTimer\n", encoding="utf-8")
    hit = qt_imports(static_control)
    check("AST 静态检查能抓到函数体内的 Qt 导入（阳性对照）",
          hit == ["PySide6.QtCore"], str(hit))

    # ASCII 判据同样要有反证：把"GBK 字节的 JSON"这份已知坏样本喂给同一个条件，
    # 它必须判不通过。少了这条，"纯 ASCII"可能只是恒真（本机码页恰好是 cp936 时
    # 尤其危险——错的东西在本地看起来完全正常）。
    gbk_bytes = json.dumps({"ok": True, "name": "烬工具箱"},
                           ensure_ascii=False).encode("gbk")
    ascii_ok_after_fix = json.dumps({"ok": True, "name": "烬工具箱"}).encode("ascii")
    parses_gbk = True
    try:
        json.loads(gbk_bytes.decode("utf-8"))
    except Exception:
        parses_gbk = False
    check("ASCII 判据的反证：GBK 字节的 JSON 被判不合规，而 ASCII 转义版合规",
          (not gbk_bytes.isascii()) and parses_gbk is False
          and ascii_ok_after_fix.isascii(),
          f"gbk.isascii={gbk_bytes.isascii()} utf8 可解={parses_gbk}")

    print("== 5. 产物形态（版本一致**且**产物不早于 cli.py 的修改时间才启动） ==")
    check("版本归一化本身有判别力（1.2.70.0 == 1.2.70 且 1.2.70.0 != 1.2.71）",
          versions_match("1.2.70.0", "1.2.70") and not versions_match("1.2.70.0", "1.2.71")
          and not versions_match("", "1.2.70"),
          f"1.2.70.0/1.2.70={versions_match('1.2.70.0', '1.2.70')} "
          f"1.2.70.0/1.2.71={versions_match('1.2.70.0', '1.2.71')}")
    src_ver = source_version()
    cli_mtime = CLI_SRC.stat().st_mtime
    forms = ["源码"]
    # 交付前想先验**刚构建完、还没部署到 dist/** 的产物：给它一个环境变量指路。
    # 为什么必须留这个口子——构建到部署之间若有问题，唯一能救的就是"先验再部署"；
    # 而没有口子时只能先覆盖 dist/（那正是 SHA256SUMS 指向的那份）再发现问题，
    # 等于拿正式产物当试金石。默认路径不变，指了别处就**如实写明读的是哪条路径**，
    # 免得一次临时目录里的验证被当成"正式产物验过了"。
    override = {"onedir": os.environ.get("JIN_GATE_ONEDIR_EXE", "").strip(),
                "onefile": os.environ.get("JIN_GATE_ONEFILE_EXE", "").strip()}
    for name, default_exe in (("onedir", BASE / "dist" / "星枢工具箱" / "星枢工具箱.exe"),
                              ("onefile", BASE / "dist" / "星枢工具箱.exe")):
        exe = Path(override[name]) if override[name] else default_exe
        tag = f"产物[{name}]"
        if override[name]:
            tag += f"(临时路径 {exe})"
        if not exe.exists():
            note_skip(f"产物[{name}]", f"未找到 {exe}")
            continue
        fv = file_version(exe)
        if not fv:
            note_skip(tag, "VERSIONINFO 读不到（该产物早于版本资源补丁）")
            continue
        if not versions_match(fv, src_ver):
            note_skip(tag, f"产物 v{fv} ≠ 源码 v{src_ver}，重建后自动生效")
            continue
        # 版本相等**还不够**：源码里改了 __version__ 但没重建、或像现在这样
        # "产物与源码同为 v1.2.70、而 cli.py 是产物之后才写的"，都会拿一个不认
        # CLI 参数的旧 exe 去跑 —— 它会把参数当空气，直接弹 GUI。
        # 所以再加一条时间序：产物的构建时间必须不早于 cli.py。
        if exe.stat().st_mtime < cli_mtime:
            import datetime as _dt
            note_skip(tag, "产物构建于 "
                      + _dt.datetime.fromtimestamp(exe.stat().st_mtime).strftime("%m-%d %H:%M")
                      + "，早于 cli.py 的 "
                      + _dt.datetime.fromtimestamp(cli_mtime).strftime("%m-%d %H:%M")
                      + " ⇒ 该产物里没有 CLI，跑它只会弹界面")
            continue
        p = run_python(["--version", "--json"], exe=str(exe), timeout=HANDSHAKE_TIMEOUT)
        # 产物是外部进程，读不到它自己的 sys.modules ⇒ **不声称**在这里查 Qt。
        # 能查的是：进程**自己退出**了（进了 GUI 事件循环就永远不会退，超时即红）
        # 且 windowed 下 print 与退出码真的落到了进程上。
        if p.returncode != 0 or json_payload(p) is None:
            check(f"{tag} --version 握手（自行退出 rc=0 且 JSON 可解）", False,
                  f"rc={p.returncode} out={(p.stdout or '')[:120]} "
                  f"err={(p.stderr or '')[-160:]}")
            continue
        check(f"{tag} --version 握手（windowed 下自行退出、print 与退出码都落到进程上）",
              True)
        forms.append(tag)
        run_commands("产物", tag, lambda a, _e=str(exe): run_python(a, exe=_e),
                     is_admin, exe=str(exe))
        p = run_python(["--export-audit", str(RUNNER_DIR / f"{name}.json"), "--json"],
                       exe=str(exe))
        check(f"{tag} --export-audit rc=0 且写出文件",
              p.returncode == 0 and (RUNNER_DIR / f"{name}.json").exists(),
              f"rc={p.returncode}")

    print(f"—— 覆盖面：实际跑过 {len(forms)} 种形态 = {forms}；"
          f"SKIP {len(skips)} 项 = {skips}")

    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        import shutil
        shutil.rmtree(RUNNER_DIR, ignore_errors=True)
