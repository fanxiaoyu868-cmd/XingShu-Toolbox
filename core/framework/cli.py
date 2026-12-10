r"""F6 无头 CLI：不开 GUI 也能读到工具箱的判断。

## 为什么要它

`docs/ACCEPTANCE_v1.2.50.md` 的验收表里有几行一直标 SKIP，原因不是"没实现"，
而是**只能靠人点界面**才能确认。CLI 把这几行变成可复跑的命令，顺带解决另一件事：
远程排障时"先看看你这台机器现在什么状态"不必再让人截图。

## 结果一律走 `core.result.Result`

命令行输出是**跨边界**的（人 / 脚本 / 计划任务在读），所以这里不手写带 ok/msg 的裸 dict 字面量：
`tests/verify_result_contract.py` 的 R2 棘轮只许降不许升，新增合法站点也不豁免——
"第一次不方便就抬基线"正是棘轮作废的方式。`Result.as_dict()` 逐键摊平，JSON 形状不变。

## 两条硬约束

1. **CLI 路径绝不导入 PySide6。** 无头场景（服务、计划任务、被别的进程带起）里
   建一个 `QApplication` 既慢又可能在无显示环境下直接崩。这条不是口头承诺：
   `tests/verify_cli.py` 会断言命令跑完后 `sys.modules` 里没有 Qt。
2. **只读。** 本模块当前只提供读命令。写操作（`--apply` / `--restore-all`）
   必须等 F2 的确认与提权语义在命令行上想清楚之后再加——
   界面上有 `confirm(danger=True)` 兜着，命令行没有，误触代价不对等。

`--list` 刻意**只列元数据、不调 `run()`**：`capability.steps_for()` 的注释里
记着一次真实事故——末尾多写一对括号就把"列步骤表"变成了"真的执行一遍"。
"""
from __future__ import annotations

import json
import sys
from typing import Sequence

from ..log import get_logger
from ..result import Result, strip_core
from . import hooks

logger = get_logger()

EXIT_OK = 0
EXIT_FAIL = 1

#: 认这些前缀才进 CLI 分支，其余一律交给 GUI（保持现有启动行为不变）。
#: 命令清单**由** :data:`_DISPATCH` 派生（见文件后部）——单一真相。
#: 这里保留一个空占位只为让 :func:`wants_cli` 的文档字符串有据可依；
#: 真正赋值在 ``_DISPATCH`` 定义之后，避免"加了命令忘了登记"导致
#: CLI 参数被当成 GUI 启动（实测踩过：新命令跑起来直接去开界面）。
CLI_COMMANDS: tuple[str, ...] = ()


def _has(argv: Sequence[str], name: str) -> bool:
    """命令是否出现。同时认 `--x` 与 `--x=v`：`_opt` 认后者，
    分派若只认前者，`--export-audit=D:\\a.json` 会走到"不是 CLI"或 EXIT_FAIL，
    等于给用户两套语法。"""
    args = list(argv)
    return any(a == name or a.startswith(name + "=") for a in args)


def wants_cli(argv: Sequence[str]) -> bool:
    """是否是一次 CLI 调用。

    `-h/--help` 也算：GUI 版从不解释这些参数，留着不如给用法。
    """
    args = list(argv[1:])
    if any(_has(args, c) for c in CLI_COMMANDS) or _has(args, "-h") or _has(args, "--help"):
        return True
    # 未知的 ``--`` 长参数也**按 CLI 处理**（2026-10-03 修）。
    # 背景：拿旧产物跑新命令时，它不认这个命令 → 走 GUI 分支 → **静默弹界面**，
    # 脚本/计划任务直接挂死（实测 `--build-info` 在旧产物上就是 SIGTERM）。
    # 已核实主程序**只认** CLI 命令（GUI 侧不消费任何 ``--`` 参数，Qt 自己的
    # 单横线参数不受影响），所以这样判不会误伤。
    return any(a.startswith("--") for a in args)


def _flag(argv: Sequence[str], name: str) -> bool:
    return name in argv


def _opt(argv: Sequence[str], name: str, default: str = "") -> str:
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def _operand(argv: Sequence[str], name: str, default: str = "") -> str:
    """取某个命令自己的操作数，**两种写法都认**（ISS-157）。

    `_has()` 的注释早就立了这条：分派认 `--x` 与 `--x=v` 两种，取值若只认其中一种
    就等于给用户两套语法。本函数是这条规则的唯一实现：

    * `--timer read` / `--timer=read` 都能拿到 `read`；
    * 值本身看着像下一个开关（以 `-` 开头）时**不吞**它，退回 `default` ——
      `--export-audit --json` 曾被 `_opt` 读成"导出到一个叫 `--json` 的文件"。

    历史上这里有两处各写了一份 `next(a for a in argv[1:] if not a.startswith("-"))`：
    `--timer=read` 因此**静默跑成 auto**（用户要 read 拿到 auto，rc=0、零提示），
    `--profile-export=<路径>` 因此报「导出需要一个明确的目标路径」。
    """
    v = _opt(argv, name).strip()
    return v if v and not v.startswith("-") else default


def _result_of(d: dict) -> Result:
    """把模块给回的结果 dict 归位成 Result：核心键进字段，其余进 extra。

    别写成 ``Result(extra=<同一个 dict>)``：那个 dict 里本来就带 ``ok``/``msg``，
    而 ``as_dict()`` 按"extra 不得覆盖核心键"的契约抛 ``ResultError`` ——
    实测 ``--timer measure --json`` 就是死在那里（ISS-070）。
    过滤只经 `core.result.strip_core` 这一处（ISS-155：这里曾抄着一份私有 `_CORE_KEYS`，
    而同文件别处用的是正品 `CORE_KEYS`，两份集合会漂）。
    """
    return Result(ok=bool(d.get("ok")), msg=str(d.get("msg", "")),
                  noop=bool(d.get("noop")),
                  extra=strip_core(d))


def _emit(res: Result, as_json: bool, lines: list[str]) -> int:
    """`--json` 时打机器可读的一行，否则打人类可读的几行。

    JSON 那一支**必须 `ensure_ascii=True`**。实测：冻结的 windowed exe 把 stdout 按
    系统 ANSI 码页（本机 cp936）写，且**不受 `PYTHONIOENCODING` 影响**——源码态看着一切
    正常只是因为本机用户环境变量设了 utf-8。于是 `ensure_ascii=False` 会吐出一段
    GBK 字节的 JSON，而 RFC 8259 规定 JSON 交换格式必须是 UTF-8 ⇒ 任何按 UTF-8 读的
    消费者（jq / 另一台机器 / 计划任务收集输出）连解码都过不去。
    出 ASCII-only 转义后输出与码页彻底无关，`\\u70ec…` 由解析方还原成同一个字符串。
    人类可读那一支维持本地码页——它本来就是给当前这个终端看的。
    """
    if as_json:
        print(json.dumps(res.as_dict(), ensure_ascii=True, sort_keys=True))
    else:
        _emit_human(lines)
    return EXIT_OK if res.ok else EXIT_FAIL


def _emit_human(lines: list[str]) -> None:
    """人类可读输出：**管道/重定向固定 UTF-8，交互终端用本地码页**。

    为什么要分两种（v1.2.72）——同一命令此前在两种形态下吐出**两种编码**：

    * 冻结的 windowed exe 把 stdout 交给控制台时，按系统 ANSI 码页（本机
      cp936）写字节，且**不受 ``PYTHONIOENCODING`` 影响**；
    * 源码态则由 ``sys.stdout.encoding`` 决定（本机是 utf-8）。

    结果是消费方（脚本 / 计划任务 / 另一台机器 / 测试）**无法用固定编码读取**：
    读方只能靠"先试 utf-8 再退 cp936"去猜，而一旦本机 locale 不是 cp936
    （UTF-8 mode / 别的机器）就整片变乱码。

    ⇒ 判据只看"是不是交互终端"：管道与重定向都不是 tty，一律按 **UTF-8**
    写字节（与 ``--json`` 支一样做到与码页无关）；真在终端里给人看，才用
    本地码页，避免 cmd 下中文显示成乱码。
    """
    out = sys.stdout
    buf = getattr(out, "buffer", None)
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    if is_tty or buf is None:
        for ln in lines:
            print(ln)
        return
    for ln in lines:
        buf.write((ln + "\n").encode("utf-8"))
    buf.flush()


def _cmd_version(argv: Sequence[str]) -> int:
    from ... import __app_name__, __version__

    frozen = bool(getattr(sys, "frozen", False))
    res = Result(ok=True, extra={"name": __app_name__, "version": __version__,
                                 "frozen": frozen})
    return _emit(res, _flag(argv, "--json"),
                 [f"{__app_name__} v{__version__}（{'冻结版' if frozen else '源码'}）"])


def _status_payload() -> dict:
    """汇总一份"这台机器现在什么样"。全部走既有只读实现，不另起探测。"""
    from ... import __version__
    from ..admin import is_admin
    from ..paths import app_data_dir, fallback_reason
    health = hooks.provider("cli.health.engine")

    probes = {}
    err = ""
    try:
        s = health.summarize()
        probes = {i.get("key"): {"label": i.get("label"), "value": i.get("value"),
                                 "ok": bool(i.get("ok")), "hint": i.get("hint", "")}
                  for i in s.get("items", [])}
        score = s.get("score")
    except Exception as exc:  # noqa: BLE001 — 单个探测失败不该让整条命令没输出
        score = None
        err = f"{type(exc).__name__}: {exc}"

    payload = {
        "ok": not err,
        "version": __version__,
        "admin": bool(is_admin()),
        "data_dir": app_data_dir(),
        "data_dir_fallback": fallback_reason(),
        "health_score": score,
        "probes": probes,
    }
    if err:
        payload["error"] = err
    return payload


def _cmd_status(argv: Sequence[str]) -> int:
    payload = _status_payload()
    err = payload.pop("error", "")
    res = Result(ok=bool(payload.pop("ok")), msg=err, extra=strip_core(payload))
    lines = [
        f"版本      : v{payload['version']}",
        f"管理员    : {'是' if payload['admin'] else '否'}",
        f"数据目录  : {payload['data_dir']}"
        + (f"（兜底：{payload['data_dir_fallback']}）" if payload.get("data_dir_fallback") else ""),
        f"健康分    : {payload['health_score'] if payload.get('health_score') is not None else '—'}",
    ]
    for key, item in (payload.get("probes") or {}).items():
        mark = "OK  " if item["ok"] else "FAIL"
        lines.append(f"  [{mark}] {item['label']}: {item['value']}")
    if err:
        lines.append(f"  探测异常：{err}")
    return _emit(res, _flag(argv, "--json"), lines)


def _cmd_list(argv: Sequence[str]) -> int:
    """列能力索引里的优化项。**只读元数据，绝不调用 run()**。"""
    from . import capability

    ids = capability.ids()
    items = []
    for cid in ids:
        cap = capability.get(cid)
        items.append({"id": cap.id, "label": cap.label, "category": cap.category,
                      "risk": cap.risk, "requires_admin": bool(cap.requires_admin),
                      "undoable": cap.undo is not None, "tags": list(cap.tags)})
    lines = [f"共 {len(items)} 项可编排能力："]
    for it in items:
        flag = "需管理员" if it["requires_admin"] else ""
        lines.append(f"  [{it['category']}] {it['label']}  ({it['id']}"
                     + (f", {it['risk']}" if it["risk"] else "")
                     + (f", {flag}" if flag else "") + ")")
    return _emit(Result(ok=True, extra={"count": len(items), "items": items}),
                 _flag(argv, "--json"), lines)


def _find_build_info() -> tuple[dict | None, str]:
    """找构建元信息，返回 ``(内容或 None, 来源说明)``。

    产物形态下 ``BUILD_INFO.json`` 由 ``tools/build.py`` 写在 ``dist/``，而
    * onefile 的 exe 与它同目录；
    * onedir 的 exe 在 ``dist/烬工具箱/``，要往上找一层。
    源码态没有这个文件（它记的是"上次构建"），返回 ``None`` 并说明原因。
    """
    import json
    import os

    frozen = bool(getattr(sys, "frozen", False))
    try:
        here = os.path.dirname(os.path.abspath(
            sys.executable if frozen else __file__))
    except Exception as exc:  # noqa: BLE001
        # 退回 cwd 有可能让我们读到**另一个形态**的 BUILD_INFO（版本/commit 串台），
        # 所以这条必须留痕，不能悄悄换个基准继续跑。
        logger.warning("定位产物目录失败，退回当前工作目录：%s: %s", type(exc).__name__, exc)
        here = os.getcwd()

    # 先认形态：onedir 的 exe 同级有 ``_internal``，onefile 没有。
    # 认错形态就会读到**另一个形态**的构建信息（版本/时间/commit 全部串台），
    # 而"这份产物是哪次构建出来的"正是本命令要回答的问题。
    form = None
    if frozen:
        form = "onedir" if os.path.isdir(os.path.join(here, "_internal")) else "onefile"

    dirs = [here, os.path.dirname(here), os.path.dirname(os.path.dirname(here))]
    names = ([f"BUILD_INFO-{form}.json", "BUILD_INFO.json"] if form
             else ["BUILD_INFO.json"])
    for d in dirs:
        for nm in names:
            fp = os.path.join(d, nm)
            if os.path.isfile(fp):
                try:
                    with open(fp, encoding="utf-8") as f:
                        return json.load(f), fp
                except (OSError, ValueError) as exc:
                    return None, f"{fp}（读取失败：{type(exc).__name__}）"
    if frozen:
        return None, (f"未找到 {form} 形态的构建元信息"
                      f"（拷贝时没带上 BUILD_INFO-{form}.json，或构建早于此机制）")
    return None, "源码运行，无构建元信息"


def _source_head() -> tuple[str, str]:
    """当前源码的 ``(短 commit, 仓库根或空)``；无 git 时返回 ``("", "")``。"""
    import os
    import subprocess

    try:
        base = os.path.dirname(os.path.abspath(
            sys.executable if getattr(sys, "frozen", False) else __file__))
    except Exception as exc:  # noqa: BLE001
        logger.debug("取源码 HEAD 失败：%s: %s", type(exc).__name__, exc)
        return "", ""
    for d in (base, os.path.dirname(base), os.path.dirname(os.path.dirname(base))):
        if os.path.isdir(os.path.join(d, ".git")):
            try:
                r = subprocess.run(
                    ["git", "-C", d, "rev-parse", "--short", "HEAD"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=15)
                if r.returncode == 0:
                    return (r.stdout or "").strip(), d
            except (OSError, subprocess.SubprocessError):
                return "", ""
    return "", ""


def assess_freshness(info: dict | None, src_head: str, behind: int | None) -> dict:
    """判定产物相对源码的新鲜度（**纯函数**，便于单测）。

    返回 ``{verdict, detail}``；``verdict`` ∈ unknown / fresh / behind / ahead。
    没有元信息或没有源码可比时一律 ``unknown`` —— **不猜、不假装知道**。
    """
    if not info:
        return {"verdict": "unknown", "detail": "无构建元信息"}
    built = str(info.get("git_head") or "")
    if not src_head or not built:
        return {"verdict": "unknown", "detail": "缺少可比的 commit（无源码或元信息不全）"}
    # 构建时工作树有未提交改动 ⇒ 产物里有一部分代码**不对应任何 commit**，
    # 说"与源码同在 X"会误导：真正的状态是"含未提交改动，来源不可追溯"。
    if info.get("dirty"):
        return {
            "verdict": "unknown",
            "detail": f"该构建时工作树有未提交改动（HEAD={built}），"
                       f"产物含未入库代码，来源不可追溯——建议在干净工作树上重建",
        }
    if built == src_head:
        return {"verdict": "fresh", "detail": f"产物与源码同在 {built}"}
    if behind is None:
        # 拿不到落后数（历史被 rebase / 浅克隆）——只报"不一致"，不编数字
        return {"verdict": "behind", "detail": f"产物 {built} 与源码 {src_head} 不一致（算不出落后次数）"}
    if behind == 0:
        # behind = rev-list --count 产物HEAD..源码HEAD == 0 且两者不同
        # ⇒ 源码 HEAD 是产物 HEAD 的祖先：**产物比源码新**（源码被回退过 / checkout 到旧提交）。
        # 旧实现在这里说"算不出落后次数"——那是把自己算出来的 0 谎称成不知道。
        return {"verdict": "ahead",
                "detail": f"产物 {built} 比源码 {src_head} 新（源码停在产物的祖先提交上，"
                          f"多半是回退或 checkout 过旧版本）——要按源码出包请先前进到产物那个提交"}
    return {
        "verdict": "behind",
        "detail": f"产物 {built} 落后源码 {src_head} 共 {behind} 次提交，建议重新构建",
    }


def _cmd_gpu_compat(argv: Sequence[str]) -> int:
    """`--gpu-compat`：本机 NVIDIA 驱动是否接受标定的结构体尺寸（**只读**）。

    这是**跨机可用性**的判据：结构体尺寸是本机标定的，换卡/换驱动后驱动可能
    不再接受，届时 DRS 调用一律返回 -9，而底层会把非 0 码吞成「空结果」——
    用户看到的是「没有可优化项」，不是「不兼容」。本命令把区别说出来。
    """
    nvdrs = hooks.provider("cli.gpu.nvdrs")

    r = nvdrs.probe_compat()
    if r.get("compatible"):
        verdict = "兼容 ✓（读写路径可用）"
    elif r.get("ok"):
        verdict = "尺寸被接受，但字段偏移可能已变 —— 读到的值不可信"
    else:
        verdict = "不可用 ✗"
    lines = [
        f"本机判定    : {verdict}",
        f"结构体尺寸  : PROFILE={r['expected']['profile_size']} / "
        f"SETTING={r['expected']['setting_size']}（本工具标定值）",
        f"驱动版本    : {r.get('driver') or '（读取失败，非必需）'}",
        f"DRS 探测    : {r.get('status_text') or '（未执行）'}",
    ]
    if r.get("hint"):
        lines.append(f"说明        : {r['hint']}")
    # extra 里不能带 Result 的核心键（core/result.py 拒绝覆盖，会直接抛 ResultError）。
    # 只滤 `ok` 曾经够用，但 `probe_compat()` 现在自己就返回 Result 摊平后的 dict
    # ⇒ 它还带着 `msg`/`noop`，再塞进 extra 就撞上了（实测 --gpu-compat rc=1、零输出）。
    return _emit(Result(ok=bool(r.get("compatible") or r.get("ok")),
                        msg=r.get("hint", ""), extra=strip_core(r)),
                 _flag(argv, "--json"), lines)


def _cmd_timer(argv: Sequence[str]) -> int:
    """`--timer [read|measure|scan|advice|auto]`：定时器分辨率的**权威读数**与体检。

    社区工具（timertool-rs 等）给的是"实测最优值"；本命令给的是**内核自己
    报告的当前值**（``ntdll!NtQueryTimerResolution``）——它回答的是另一个
    更基础的问题："**这台机器现在到底是几毫秒，改了到底生效没有**"。

    子命令：
      read     读一次（当前值 / 内核支持区间 / 注册表开关）
      measure  连续采样，报告稳定性（CurrentResolution 会被任何进程的
               timeBeginPeriod 改动，单次读数会失真）
      scan     逐档探测的**只读预演**（列出档位与当前内核读数，不写注册表）
      advice   建议 + **明确的限制说明**（不给假权威）
      auto     read + measure + advice 一把梭（只读，不写）
    """
    sub = _operand(argv, "--timer", "auto")
    te = hooks.provider("cli.tweaks.rt.timer_engine")

    if sub == "read":
        r = te.read_current()
        if not r["available"]:
            return _emit(Result(ok=False, msg="NtQueryTimerResolution 不可用（读数未知）",
                                extra=strip_core(r)), _flag(argv, "--json"),
                          ["定时器分辨率：读不到（未知≠默认）"])
        lines = [
            f"当前分辨率  : {r['current_ms']} ms",
            f"内核支持区间: {r['coarsest_ms']}（最粗） ~ {r['finest_ms']}（最细） ms",
            f"注册表开关  : {r['reg_enabled']}（GlobalTimerResolutionRequests）",
        ]
        return _emit(Result(ok=True, extra=strip_core(r)), _flag(argv, "--json"), lines)

    if sub == "measure":
        raw_rounds = _opt(argv, "--rounds", "5") or "5"
        try:
            rounds = int(raw_rounds)
        except ValueError:
            return _emit(Result.failure(f"--rounds 要的是整数，给的是「{raw_rounds}」"),
                         _flag(argv, "--json"),
                         ["用法：--timer measure [--rounds 5]"])
        m = te.measure(rounds=rounds)
        return _emit(_result_of(m),
                      _flag(argv, "--json"), [m.get("msg", "")])

    if sub == "scan":
        # ISS-212（R-06）：这里原先直连 `te.scan()`，会临时写 HKLM 注册表。
        # 无头路径没有确认门与 UAC，与「CLI 只读」硬约束冲突，改为只读预演。
        p = te.preview_scan()
        if not p.get("ok"):
            return _emit(_result_of(p), _flag(argv, "--json"),
                         [str(p.get("msg", ""))])
        lines = [
            str(p["msg"]),
            f"当前分辨率: {p['current_ms']} ms"
            f"（内核区间 {p['coarsest_ms']} ~ {p['finest_ms']} ms）",
            "待试档位  : " + " / ".join(f"{v:g} ms" for v in p["presets_ms"]),
            str(p["note"]),
        ]
        return _emit(_result_of(p), _flag(argv, "--json"), lines)

    if sub == "advice":
        a = te.recommend()
        lines = [f"当前 {a['current_ms']} ms；建议档位 {a['suggested_ms']} ms"
                 f"（候选 {'/'.join(f'{v:g}' for v in a['presets'])}）", a["caveat"]]
        return _emit(Result(ok=True, extra=strip_core(a)), _flag(argv, "--json"), lines)

    # auto：只读一把梭（不写注册表）
    m = te.measure(rounds=3)
    a = te.recommend(measured_ms=m.get("median_ms"))
    lines = [
        f"实测        : {m.get('msg', '（不可用）')}",
        f"当前        : {a['current_ms']} ms（内核最细 {te.read_current().get('finest_ms')} ms）",
        f"建议        : {a['suggested_ms']} ms（候选 "
        + "/".join(f"{v:g}" for v in a["presets"]) + "）",
        f"注意        : {a['caveat']}",
    ]
    return _emit(Result(ok=True, extra={"measure": m, "advice": a}),
                  _flag(argv, "--json"), lines)


def _cmd_build_info(argv: Sequence[str]) -> int:
    """`--build-info`：这个 exe 是什么时候、哪个 commit 构建的？落后源码了吗？

    本项目**无远程仓库、无公开发布渠道**（自用定位），所以查不了"线上最新版"；
    但"手上的 exe 是不是最新的"是真问题——构建信息就在产物旁边，源码也在本机，
    两者一比就有答案。
    """
    import subprocess

    info, src_desc = _find_build_info()
    head, repo = _source_head()

    behind = None
    if info and info.get("git_head") and head and repo:
        try:
            r = subprocess.run(
                ["git", "-C", repo, "rev-list", "--count",
                 f"{info['git_head']}..{head}"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=15)
            if r.returncode == 0:
                behind = int((r.stdout or "0").strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            behind = None

    verdict = assess_freshness(info, head, behind)
    lines = []
    if info:
        lines.append(f"构建时间  : {info.get('built_at', '—')}")
        lines.append(f"构建版本  : v{info.get('version', '?')}"
                     + ("（构建时工作树有未提交改动）" if info.get("dirty") else ""))
        lines.append(f"构建提交  : {info.get('git_describe') or info.get('git_head') or '—'}")
    else:
        lines.append(f"构建信息  : {src_desc}")
    if head:
        lines.append(f"当前源码  : {head}")
    lines.append(f"新鲜度    : {verdict['detail']}")

    res = Result(ok=True, extra={"build": info, "source_head": head,
                                "behind": behind, **verdict})
    return _emit(res, _flag(argv, "--json"), lines)


def _cmd_export_audit(argv: Sequence[str]) -> int:
    """ACCEPTANCE §2「审计导出」的可复跑版本：写到指定路径。

    这是本模块**唯一会落盘**的命令，且只写用户指定的目标文件，
    不碰注册表、不碰真实审计文件（只读它）。
    """
    audit = hooks.provider("cli.audit.engine")

    dest = _operand(argv, "--export-audit")
    if not dest:
        # 同 _emit_human 的理由：stderr 也会被重定向/捕获，产物态下 print 会
        # 按 ANSI 码页写字节，调用方按 UTF-8 读就是乱码。
        _err = getattr(sys.stderr, "buffer", None)
        _msg = "用法：--export-audit <路径> [--fmt json|txt]\n"
        if _err is not None:
            _err.write(_msg.encode("utf-8"))
            _err.flush()
        else:
            sys.stderr.write(_msg)
        return _emit(Result.failure("缺少导出路径"), _flag(argv, "--json"), [])
    fmt = _opt(argv, "--fmt") or None
    r = audit.export_changes(dest, fmt=fmt)
    return _emit(Result(ok=bool(r.get("ok")), msg=str(r.get("msg", "")),
                        extra={"count": r.get("count", 0), "path": r.get("path", dest)}),
                 _flag(argv, "--json"),
                 [f"{'已导出' if r.get('ok') else '导出失败'} {r.get('count', 0)} 条 → {dest}"
                  f"（{r.get('msg', '')}）"])


def _cmd_drivers(argv: Sequence[str]) -> int:
    """`--drivers [--json] [--full]`：第三方驱动包盘点（**只读**）。

    为什么值得一个命令：玩家怕的是"驱动装了新的回不去"，而此前本工具对驱动存储
    没有任何可读入口（P4/B3）。这里只做 `pnputil /enum-drivers` 的读与解析；
    **导出**走 `modules/drivers/engine.py::export_driver`，需要用户点名具体
    `oemN.inf`——本机实测一个 NVIDIA 显示驱动包就是 210 文件 / 2.58 GiB，
    所以命令行不提供"一把梭全量导出"。
    """
    drv = hooks.provider("cli.drivers.engine")

    r = drv.list_drivers()
    items = r.get("items") or []
    as_json = _flag(argv, "--json")
    if not r.get("ok"):
        return _emit(_result_of(r), as_json, [str(r.get("msg", ""))])

    by_class: dict[str, int] = {}
    for it in items:
        by_class[str(it.get("class_name") or "?")] = by_class.get(str(it.get("class_name") or "?"), 0) + 1
    lines = [f"第三方驱动包 : {len(items)} 个"]
    if not r.get("labels_recognized"):
        lines.append("字段识别    : 本机 pnputil 标签不在已识别表里，"
                     "只展示按值形态确定解析出的部分（不猜字段含义）")
    lines.append("按类分布    : " + ", ".join(f"{k}×{v}" for k, v in
                                        sorted(by_class.items(), key=lambda kv: (-kv[1], kv[0]))))
    if _flag(argv, "--full"):
        for it in items:
            lines.append(f"  {it.get('published', '?'):<12} {it.get('original', '?'):<24} "
                         f"{it.get('provider', '?'):<24} {it.get('class_name', '?')}")
    else:
        lines.append("（加 --full 逐条列出；导出请用界面/引擎侧点名 oemN.inf）")
    return _emit(_result_of(r), as_json, lines)


def _cmd_rollback_report(argv: Sequence[str]) -> int:
    """`--rollback-report [--json]`：备份库存报告（**只读**，不消费任何备份）。

    回答的是界面上一直没答的问题："我这台机器上到底攒了多少恢复依据"。
    细节与口径见 :mod:`modules.tweaks.rollback_report`。
    """
    rollback_report = hooks.provider("cli.tweaks.rollback_report")

    r = rollback_report.build_report()
    as_json = _flag(argv, "--json")
    stores = r.get("stores") or []
    lines = [str(r.get("msg", ""))]
    for s in stores:
        if s.get("status") == "present" and (s.get("entries") or 0) > 0:
            lines.append(f"  {s.get('label'):<14} {s.get('entries')} 条"
                         f"{('  ' + s['note']) if s.get('note') else ''}")
    missing = [s.get("label") for s in stores if s.get("status") not in ("present", "absent")]
    if missing:
        lines.append("读不到的存储：" + "、".join(str(m) for m in missing)
                     + "（报告覆盖面不完整，别把'没读到'当成'没改过'）")
    return _emit(_result_of(r), as_json, lines)


def _cmd_profile(argv: Sequence[str]) -> int:
    """`--profile-export <路径>` / `--profile-plan <路径>`：配置档导出与对照（无 apply）。

    两条都只读系统（export 只写**用户点名的那一个文件**，与 `--export-audit` 同规格）；
    批量**应用**刻意不放在命令行上——界面有 `confirm(danger=True)` 与 UAC 兜着，
    命令行没有，误触代价不对等。引擎侧 `apply_profile()` 因此要求显式 `confirm=True`。
    """
    prof = hooks.provider("cli.profiles.engine")

    # 动词已经在命令名里了（`--profile-export` / `--profile-plan`），
    # 不要再要求用户写 `--profile-export export <路径>` 这种重复形式。
    as_json = _flag(argv, "--json")
    if _has(argv, "--profile-export") or _has(argv, "--profile-plan"):
        doing_export = _has(argv, "--profile-export")
        arg = _operand(argv, "--profile-export" if doing_export else "--profile-plan")
        r = prof.export_profile(arg) if doing_export else prof.plan_profile(arg)
        lines = [str(r.get("msg", ""))]
        buckets = r.get("buckets") or {}
        for key, label in (("change", "会改动"), ("same", "已相同"),
                           ("need_admin", "需管理员"), ("unknown", "本机没有"),
                           ("unsure", "读不出依据")):
            rows = buckets.get(key) or []
            if rows:
                lines.append(f"  {label}：{len(rows)} 项 —— "
                             + "、".join(str(x.get("id")) for x in rows[:8])
                             + ("…" if len(rows) > 8 else ""))
        return _emit(_result_of(r), as_json, lines)
    usage = "用法：--profile-export <路径> | --profile-plan <路径>（均只读系统）"
    return _emit(Result.failure("未指定配置文件路径"), as_json, [usage])


def _cmd_sched_plan(argv: Sequence[str]) -> int:
    """`--sched-plan [内置名或预设名] [--flags a,b] [--max-cores N]`：只读编译选核方案。

    **一个字节都不写系统**：实现走 `hooks.provider("cli.sched.planner")` —— `core → modules`
    是向上依赖、被 `verify_layering` 禁止，所以只能拿注入的门面；而"只读"这件事本身由
    `tests/test_sched_planner.py` 用 AST 钉在门面上（整条路径不许出现任何写入 API）。
    这条命令存在的理由是：S1/S2 的编译器此前**没有任何产品调用者**（ISS-172 同一族）。
    """
    as_json = _flag(argv, "--json")
    name = _operand(argv, "--sched-plan")
    flags_text = _opt(argv, "--flags")
    raw_cores = _opt(argv, "--max-cores", "0")
    usage = ("用法：--sched-plan [内置名或预设名] [--flags drop_smt_sibling,avoid_lead_core]"
             " [--max-cores 8]；不带参数 = 列出可编译对象")
    try:
        max_cores = int(raw_cores)
    except ValueError:
        return _emit(Result.failure(f"--max-cores 要的是整数，给的是「{raw_cores}」"),
                     as_json, [usage])
    planner = hooks.provider("cli.sched.planner")
    d = planner.plan(name=name, flags_text=flags_text, max_cores=max_cores)
    res = _result_of(d)
    lines = [res.msg]
    if res.extra.get("items") is not None:
        for item in res.extra["items"]:
            lines.append(f"  [{item.get('source')}] {item.get('name')}"
                         f" —— 开关 {list(item.get('flags') or []) or '（无）'}、"
                         f"上限 {item.get('max_cores') or '不限'}")
    elif "logicals" in res.extra:
        lines.append(f"  逻辑处理器 {res.extra['logicals']}（共 "
                     f"{len(res.extra.get('logicals') or [])} 个）")
        lines.append(f"  掩码 {res.extra.get('mask_hex')}，CPU Set 标识 "
                     f"{res.extra.get('cpu_set_ids') or '（本机查不到标识，只能走硬掩码）'}")
        lines.append(f"  方式 {'软绑（CPU Set，可被再平衡）' if res.extra.get('soft') else '硬掩码'}"
                     f"；来源 {res.extra.get('source')}")
        if res.extra.get("main_thread"):
            lines.append(f"  主线程定核：{(res.extra.get('note') or '').strip()}")
        if res.extra.get("recompiled"):
            lines.append("  这条预设不是本机存档的编号，而是**按意图在本机重编译**出来的")
    for reason in (res.extra.get("reasons") or [])[:4]:
        lines.append(f"  依据：{reason}")
    return _emit(res, as_json, lines)


_HELP = """烬工具箱 无头命令（只读）：
  --version                版本号
  --status [--json]        当前环境摘要（管理员 / 数据目录 / 六项健康探测）
  --list [--json]          列出可编排的优化项元数据（不执行）
  --build-info [--json]    本产物何时/哪个提交构建、是否落后源码
  --gpu-compat [--json]    本机 NVIDIA 驱动是否接受标定的结构体尺寸（只读）
  --timer [read|measure|scan|advice|auto]
                            定时器分辨率：内核权威读数 / 稳定性 / 只读预演 / 建议
  --export-audit <路径> [--fmt json|txt]
                           导出变更审计时间线
  --drivers [--json] [--full]
                           第三方驱动包盘点（只读；导出不在此，需点名 oemN.inf）
  --rollback-report [--json]
                           备份库存报告：哪些功能攒了恢复依据、各多少条（只读）
  --profile-export <路径> [--json]
                           导出本机 90 张优化卡片的当前状态为配置档
  --profile-plan <路径> [--json]
                           只读对照：这份配置档在本机每一项会怎样（不应用）
  --sched-plan [名称] [--flags a,b] [--max-cores N] [--json]
                           只读编译选核方案：打印本机编号 / 掩码 / CPU Set 标识 /
                           软绑与否；不带参数 = 列出内置意图与已存预设（零写入）
  --op-dry-run <操作 id> [--json]
                           按 F6 管线做只读预览（dry-run 不写系统）：
                           win32sched.apply:<预设名> / power.unlock_hidden_settings /
                           network.registry_tweaks / services.apply:<服务组名>
  --audit-tail [N] [--json]
                           审计时间线最近 N 条（默认 20，新→旧；与设置页同一渲染）
  --journal-status [--json]
                           未收口写入事务计数（只读；恢复需显式提供执行器）
  --integrity [--json]
                           内置信任根完整性自检（只读；冻结态只校验内置公钥）
  --doctor [--json]
                           一次汇总完整性 / 未收口事务（只读排障入口）
退出码：0 成功 / 1 失败（参数缺失、探测异常、导出写不进目标路径）
不带以上参数时正常启动图形界面。"""


def _op_descriptor_for_cli(op_id: str):
    """按 id 解析 F6 操作描述符：静态注册表 → 构建期工厂（三期三族）。

    工厂的 id 是参数化的，无法静态注册；这里的点名表与
    ``modules/runtime_bindings.py`` 的键是同一层真相（分层：cli 经 hooks 取模块）。
    """
    from .operation import get_operation

    # win32sched 的静态操作注册发生在模块导入时——CLI 路径上没有别人拉它，
    # 得先触发导入再查注册表（复用已有 boot 键，不另开第二把钥匙）。
    if op_id.startswith("win32sched.apply:"):
        hooks.provider("boot.tweaks.win32sched")
    # get_operation 对未注册 id 返回 None（不抛 KeyError）——必须先显式判 None，
    # 否则"return None"会短路掉后面的工厂分支（第一版就红在这）。
    op = get_operation(op_id)
    if op is not None:
        return op
    if op_id == "power.unlock_hidden_settings":
        return hooks.provider("cli.power.unlock").build_unlock_operation()
    if op_id == "network.registry_tweaks":
        # 复用已有的 boot 键（不另开第二把钥匙：同一模块路径在 runtime_bindings
        # 只能被一个键引用，新键会让 build.spec 的重复校验炸掉——实测）。
        return hooks.provider("boot.network.optimizer").build_network_registry_operation(enable=True)
    if op_id.startswith("services.apply:"):
        return hooks.provider("cli.tweaks.services").build_group_operation(
            op_id.split(":", 1)[1])
    return None


def _cmd_op_dry_run(args) -> int:
    """``--op-dry-run <操作 id>``：按 F6 管线做**只读预览**（dry-run，不写系统）。

    与「受限写命令维持拒绝」的边界完全兼容：dry-run 的管线分支在写入步骤之前
    就收口（``core/framework/operation.py`` 有专门判据钉住 dry-run 零写入），
    输出每一步的「原值 → 目标」预览——供脚本/冻结包侧核对管线行为，也供用户
    在面板切换前看清"它到底会改什么"（三期阶段 B 留下的并行入口的证据面）。
    """
    as_json = _flag(args, "--json")
    op_id = _operand(args, "--op-dry-run")
    if not op_id:
        return _emit(Result.failure("未指定操作 id"), as_json,
                     ["用法：--op-dry-run <操作 id> [--json]",
                      "静态注册：win32sched.apply:<预设名>",
                      "构建期工厂：power.unlock_hidden_settings / "
                      "network.registry_tweaks / services.apply:<服务组名>"])
    try:
        op = _op_descriptor_for_cli(op_id)
    except Exception as exc:  # 工厂自身会抛（未知服务组 raise ValueError 等）
        return _emit(Result.failure(f"操作 id 无法解析：{exc}"), as_json,
                     [f"操作 id 无法解析：{exc}"])
    if op is None:
        return _emit(Result.failure(f"没有 id 为 {op_id} 的操作"), as_json,
                     [f"没有 id 为 {op_id} 的操作（--list 可见已注册的静态操作）"])
    from ..admin import is_admin
    from .operation import execute

    result = execute(op, admin_ok=is_admin(), confirm=None, dry_run=True, audit=None)
    d = result.as_dict()
    lines = [f"操作：{op.id}（{op.title}）",
             f"风险：{op.risk}　步骤：{len(op.steps)}　dry-run 预览："]
    # preview 条目形状是 {"name","current"}（read_before 只读原值）——
    # 目标值在 OpStep.expect（None = 未声明目标校验），按索引对齐展示。
    for step, item in zip(op.steps, d.get("preview") or []):
        target = "—" if step.expect is None else step.expect
        lines.append(f"  {item['name']}：{item['current']} → {target}")
    return _emit(result, as_json, lines)


def _cmd_journal_status(args) -> int:
    """``--journal-status [--json]``：枚举未收口写入事务（只读，ISS-207）。

    只读是硬约束：崩溃残留的**恢复**会改系统，CLI 不提供写入口；这里只让
    「上次进程被杀时有没有留下半截事务」变成一个能查的事实。
    """
    as_json = _flag(args, "--json")
    from .journal import pending_summary

    s = pending_summary()
    lines = [f"未收口事务：{s['transactions']} 笔 / {s['steps']} 步",
             f"可自动重放 {s['recoverable']} 步 / 需人工处理 {s['unrecoverable']} 步"]
    if s["ids"]:
        lines.append("事务编号：" + "、".join(s["ids"][:5]))
    if s["transactions"]:
        lines.append("提示：现有写入步骤只有内存恢复闭包，恢复需显式提供执行器")
    res = Result(ok=True, msg=lines[0],
                 extra={"transactions": int(s["transactions"]),
                        "steps": int(s["steps"]),
                        "recoverable": int(s["recoverable"]),
                        "unrecoverable": int(s["unrecoverable"]),
                        "ids": list(s["ids"])})
    _emit(res, as_json, lines)
    return EXIT_OK


def _cmd_integrity(args) -> int:
    """``--integrity [--json]``：核心程序完整性自检（只读）。"""
    as_json = _flag(args, "--json")
    from ...core.integrity import verify_runtime

    r = verify_runtime()
    lines = [r["msg"],
             f"运行形态：{'冻结产物（只校验核心运行模块）' if r['mode'] == 'frozen' else '源码态（含全文摘要）'}",
             f"核心模块一致：{'是' if r['runtime_ok'] else '否'}",
             f"摘要一致 {len(r['matched'])} 项 / 不符 {len(r['mismatched'])} 项"
             f" / 读不到 {len(r['missing'])} 项"]
    if r["mode"] == "frozen":
        lines.append("说明：冻结产物内没有源码文本，全文摘要校验不可用；"
                     "上面的「读不到」是预期降级，不是文件缺失。")
    for rel in r["mismatched"]:
        lines.append(f"  ✗ 被改动：{rel}")
    for rel in r["missing"]:
        lines.append(f"  ? 读不到：{rel}")
    res = Result(ok=bool(r["ok"]), msg=r["msg"],
                 extra={"mode": str(r["mode"]), "runtime_ok": bool(r["runtime_ok"]),
                        "source_mode": str(r["source_mode"]),
                        "matched": list(r["matched"]),
                        "mismatched": list(r["mismatched"]),
                        "missing": list(r["missing"])})
    _emit(res, as_json, lines)
    return EXIT_OK


def _cmd_doctor(args) -> int:
    """``--doctor [--json]``：一次汇总只读自检（ISS-209 / R-04）。

    排障原本要分别敲 ``--integrity`` / ``--journal-status`` 两条命令。
    这里**复用各自的纯函数**做汇总，不复制判定逻辑，也不修改任何设置。

    整体结论只看两件会出故障的事：完整性与未收口事务。
    """
    as_json = _flag(args, "--json")
    from ...core.integrity import verify_runtime
    from . import journal

    integrity_r = verify_runtime()
    pend = journal.pending_summary()
    overall = bool(integrity_r["ok"]) and int(pend["transactions"]) == 0
    lines = [
        "系统自检：" + ("整体正常" if overall else "需要关注") + "（只读，不修改任何设置）",
        f"  完整性：{integrity_r['msg']}（{integrity_r['mode']}）",
        f"  未收口事务：{pend['transactions']} 笔 / {pend['steps']} 步"
        f"（需人工处理 {pend['unrecoverable']} 步）",
    ]
    if integrity_r["mode"] == "frozen":
        lines.append("  说明：冻结产物内无源码文本，完整性只校验内置公钥（预期降级）")
    if pend["transactions"]:
        lines.append("  提示：可用 --journal-status 查看残留明细")
    lines.append("分项详情：--integrity / --journal-status")
    res = Result(ok=overall, msg=lines[0],
                 extra={"integrity_ok": bool(integrity_r["ok"]),
                        "integrity_mode": str(integrity_r["mode"]),
                        "pending_transactions": int(pend["transactions"]),
                        "pending_steps": int(pend["steps"]),
                        "pending_unrecoverable": int(pend["unrecoverable"])})
    _emit(res, as_json, lines)
    return EXIT_OK


def _cmd_audit_tail(args) -> int:
    """``--audit-tail [N]``：审计时间线最近 N 条（只读，默认 20）。

    为什么单开一条命令而不是让 --export-audit 代劳：导出要落文件，而"刚修的
    东西到底记没记上"这类核对只需要**看一眼**——看一眼不该换来一个文件。
    输出与设置页同一渲染（``audit.format_line``），JSON 时给原始条目。
    """
    as_json = _flag(args, "--json")
    raw = _operand(args, "--audit-tail")
    n = 20
    if raw:
        try:
            n = max(1, min(1000, int(raw)))
        except ValueError:
            return _emit(Result.failure(f"--audit-tail 的数字无法解析：{raw!r}"),
                         as_json, [f"用法：--audit-tail [1-1000] [--json]（默认 20）"])
    audit = hooks.provider("cli.audit.engine")
    items = audit.list_changes(limit=n)
    res = Result(ok=True, msg=f"审计时间线最近 {len(items)} 条",
                 extra={"count": len(items), "items": items})
    lines = [f"审计时间线（最近 {len(items)} 条，新→旧）"]
    lines += [audit.format_line(it) for it in items]
    if not items:
        lines.append("（暂无记录）")
    return _emit(res, as_json, lines)


def _cmd_help() -> int:
    # 走 _emit_human 而非 print：产物态（windowed）下 print 会按系统 ANSI 码页
    # 写字节，管道捕获方按 UTF-8 读会整片乱码（--help 里的「只读」因此匹配不上）。
    _emit_human([_HELP])
    return EXIT_OK


_DISPATCH = (
    ("--version", _cmd_version),
    ("--status", _cmd_status),
    ("--list", _cmd_list),
    ("--build-info", _cmd_build_info),
    ("--timer", _cmd_timer),
    ("--gpu-compat", _cmd_gpu_compat),
    ("--export-audit", _cmd_export_audit),
    ("--drivers", _cmd_drivers),
    ("--rollback-report", _cmd_rollback_report),
    ("--profile-export", _cmd_profile),
    ("--profile-plan", _cmd_profile),
    ("--sched-plan", _cmd_sched_plan),
    ("--op-dry-run", _cmd_op_dry_run),
    ("--audit-tail", _cmd_audit_tail),
    ("--journal-status", _cmd_journal_status),
    ("--integrity", _cmd_integrity),
    ("--doctor", _cmd_doctor),
)

#: 真正的命令清单：从 :data:`_DISPATCH` 派生，杜绝"分派表加了、判定表没加"。
CLI_COMMANDS = tuple(name for name, _fn in _DISPATCH)


def dispatch(argv: Sequence[str]) -> int | None:
    """处理一次 CLI 调用。返回退出码；返回 None 表示"不是 CLI，去起 GUI"。

    返回码由 `main.py` 的 `sys.exit(bootstrap.run(sys.argv))` 落到进程退出码上——
    不在这里 `os._exit`：那条路会跳过 stdout 刷新，`--json` 的输出可能被截掉。

    命令按 `_DISPATCH` 的**书写顺序**匹配，`--list` 排在 `--export-audit` 之前
    不影响后者（两者不是前缀关系）；新增命令时必须用整词，避免 `--l` 这类
    前缀把用户导到别的命令上。
    """
    if not wants_cli(argv):
        return None
    args = list(argv[1:])
    if _has(args, "-h") or _has(args, "--help"):
        code = _cmd_help()
    else:
        code = None
        for name, fn in _DISPATCH:
            if _has(args, name):
                code = fn(args)
                break
        if code is None:
            # 未知命令：列出已注册的，并提示"多半是产物比源码旧"
            unknown = [a for a in args if a.startswith("--")]
            lines = [f"未知命令：{' '.join(unknown) if unknown else '(空)'}",
                     f"可用命令：{' '.join(CLI_COMMANDS)}",
                     "若你用的是从别处拷来的旧产物，它可能还不认识新命令——",
                     "在源码仓库里跑 `build.py --both` 重新构建即可。"]
            res = Result(ok=False, msg=lines[0],
                         extra={"unknown": unknown, "known": list(CLI_COMMANDS)})
            code = _emit(res, _flag(args, "--json"), lines)
    sys.stdout.flush()
    sys.stderr.flush()
    return code
