r"""门禁：结果契约的静态半边（P1-3）。三条规则，两条是棘轮。

运行时校验只覆盖 `TweakDef` 那一层（90 个定义）；本脚本管的是**它管不到的地方**：
新增函数有没有遵守契约、宽 `except` 有没有把异常咽成"看起来正常"。

## 为什么是棘轮而不是"零违规"

存量 394 处结果字面量与 253 处 `except Exception`（其中 109 处是"纯吞"）不可能一轮改完，
把它们全列进 allowlist 等于写一张没人敢删的免罪符。棘轮的做法是：
**钉住今天实测的数量，只许降不许降反**——新增即失败，减少要同步下调基线，
基线本身还要求"实测必须等于登记值"，防止有人只改数字不改代码。

## 三条规则

* **R1（零容忍，实测 0 条）**：**返回了 `msg` 就必须返回 `ok`**。
  第一版按"`-> dict` 注解 + dict 字面量必须含 ok/state"判，59 条里绝大多数是误报
  （`status()` / `detect()` 返回的是数据 dict，没有成败可言）；换成"带 msg 就必须带 ok"
  之后实测 0 条，才敢设成零容忍。另：`TweakDef.read` 返回 `{"state": ...}` 不带 `ok`
  是**正确**的，运行时那侧也为此分成两套契约（见 `core/result.py::coerce_state`）。
* **R2（棘轮，基线 = :data:`BASELINE_OK_LITERALS`）**：产品代码里 ok 结果字面量的数量必须**等于**基线；
  还了债就下调，新增就失败。**数之前先抹掉注释与 docstring**（见 `strip_noncode`）——
  旧口径按裸子串数，把"解释这个指标是多少"的那句散文也算进了债，v1.2.71 实测
  同一份代码裸子串 406 / 只数代码 394 ⇒ 差 **12 处分布在 9 个文件**，旧基线一直在**高估**契约债。
  抹的时候只许抹注释与 docstring，
  连字符串字面量一起抹会让计数直接归 0、变成"零债务"假绿（第一版就这么错过）。
* **R2b（棘轮，基线 = :data:`BASELINE_OK_DICTS_AST`；v1.2.72 新增）**：用 AST 数**首键为 `ok`
  的 dict 字面量**。加它的原因不是"想换个数字"，而是现测出来的口径盲区：子串 `{"ok":`
  只看得到单行写法，同一份代码 **子串 394 / AST 468，差 74 处**——一个能被"把 dict 拆两行写"
  躲掉的棘轮约束不了任何行为（ISS-078）。两个数**不是同一个量**，不可互相换算；
  旧口径继续按自己的量只降不升，新口径起点=现测，差值每次运行都打印出来（`[INFO]` 行），
  免得"盲区"这件事又被埋回注释里。
* **R3（棘轮，基线 = :data:`BASELINE_SWALLOW_EXCEPT`）**：宽 `except Exception` 之后 5 行内既无 `logger` / `raise`、
  也不写 `ok`、又没有显式旁路注释的"纯吞"数量 ≤ 基线。
  *必要兜底* = 契约是"永不抛"且异常被折进**可计数**的 outcome；
  *吞 bug* = 异常与"系统本来就这样"共用同一个出口（ISS-059 的 `reg_state` 就是这一类）。

三条规则都有**阳性对照**：把已知坏写法喂给同一个检查器，必须报错。

    "$PY" tests/verify_result_contract.py            # 单独跑
    "$PY" tests/verify_result_contract.py --baseline # 打印当前实测值（下调基线时用）
    "$PY" tests/run_all.py --quick                   # 已入 SAFE 组

只读：只解析源码，不导入产品代码、不碰系统。
"""
from __future__ import annotations

import ast
import io
import os
import re
import sys
import tokenize
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("core", "modules", "tray")

#: R2 / R3 基线。**只能往下改**，且必须与实测一致（脚本会校验）。
#:
#: 口径（v1.2.71 起）：**先抹掉注释与 docstring 再数**（见 :func:`strip_noncode`）。
#: 旧口径按裸子串数会把"散文里解释这个指标是多少"也算成债（同一份代码差 12 处、
#: 分布在 9 个文件）⇒ 与更早文档里的 **407 不可直接比较**，引用一律以本文件实测为准。
#:
#: ⚠ 2026-10-04 被动上调过一次（394/109 → 403/116）。这**不是**"评审后决定接受新债"，
#: 而是发现基线已经与现实脱钩：`git archive HEAD` 独立导出实测 HEAD 本身就是 403/116
#: ——上一批提交加进来的 16 处从没同步过基线，于是 `run_all --all` 在 HEAD 上一直是红的，
#: 而那份红被默认当成"下一个人的问题"。归因（对比最后一次全绿的 `c18e45c`）：
#:   R2 +9 = `modules/tweaks/rt/timer_engine.py` 新增 6 + `modules/gamesession/engine.py` +3
#:   R3 +7 = `modules/power/panel.py` +3、`core/framework/cli.py` +2、`modules/services/panel.py` +1
#: 这 16 处登记为 **ISS-068（open）**，还掉一处就把基线改小一处。
#: **抬基线只有一个正当理由：数字已经不等于现实**；且必须在同一次提交里写清归因 +
#: 开一条 open 台账。做不到这两条就是在给棘轮松螺丝。
#:
#: 2026-10-04 还掉第一笔（403 → **399**，ISS-069 的修复顺带）：
#:   R2 −4 全部在 `modules/tweaks/rt/timer_engine.py::scan()`——4 处结果字面量
#:   （3 个早退 + 末尾 out dict）改走 `core.result.Result`。该文件当时还剩 2 处在
#:   `measure()` 里（实测该文件 `{"ok":` 计 2），已在同日的任务 H 还清（见下面第二笔）。
#:   R3 **不变**（实测 116）：新代码没有引入宽 `except Exception` 站点——
#:   `restore_original()` 的"原本不存在 ⇒ 删除"分支只捕 `OSError`，
#:   "写回"分支按 `write_value` 的返回 bool 判定，压根不捕异常。
#: 2026-10-04 还掉第二笔（任务 H，ISS-068 就此**还清**）：
#:   R2 399 → **394**（−5）：`timer_engine.py::measure()` 2 处 + `gamesession/engine.py`
#:   `_do_plan()` 里 ISS-066 新增的 3 处，全部改走 `Result`。该文件字面量回到
#:   `c18e45c` 的 29 处，与"净增 3"的归因对得上。
#:   R3 116 → **110**（−6）：`power/panel.py:52,66,72`、`core/framework/cli.py:244,280`、
#:   `services/panel.py:101` 各补 logger 出口。**6 处全部选"补出口"而不是"写旁路注释"**，
#:   理由写进 ISS-068：这 6 处吞掉的都是「读不到」这个事实本身，而"读不到 ≠ 没有/默认"
#:   正是 ISS-059/074 那一族——旁路注释只适用于"这里没有可诊断信息"的地方。
#: 2026-12-10 v2.2：351 → **339**（−12），`modules/tweaks/startup.py` 改用 `core.result.Result`。
BASELINE_OK_LITERALS = 339
#: 2026-12-05：391 → **390**（−1），`modules/tweaks/restore_all.py` NVIDIA 收尾改走 `Result` 且 `cleanup/scanner.py` 新增 DISM/SFC 也统一走 `Result`。
#: 2026-10-14（S0，ISS-164/165）：394 → **391**（−3），全部在
#: `modules/sched/engine.py::restore()` —— 旧实现把恢复拆成"`apply()` 写三项 +
#: 事务外补写亲和性"，三个结果字面量是那条形状的产物（其中
#: `{"ok": True, "msg": "已恢复…"}` 更是"亲和性根本没读回却照样报成功"的出口）。
#: 现在 restore 自己组一个 WriteTxn，四项各自 backup/write/read_back，
#: 结果一律走 `TxnResult.as_dict()` 与 `Result.failure/skipped`，字面量随之消失。
#: 同一笔的 R2b 也 −3（465），两个口径的差仍是 74 处——那是口径差，不是新增债。
#: 2026-10-04 第三笔（ISS-083）：110 → **109**。
#: 不是"又还了一处吞异常"，而是**旁路标记的判定被收紧**：以前在 except 起 6 行窗口里
#: 搜标记，`modules/health/engine.py` 里有两处只读探测的 handler 靠"下一段代码的注释"过关；
#: 收紧成"必须贴在 handler 上"之后，其中一处（注册表兜底那条）本来就是真吞、现在如实计入，
#: 另一处与 icons 那条都改成了**写在 except 行上的准确表述**，于是净 −1。
#: 现场数得：产品代码 276 个 `except Exception` 里，把标记写在正确位置的原本有 **0** 个。
#: 2026-10-13 第四笔（ISS-159）：109 → **108**（−1，真还了一处吞异常）。
#: 还掉的是 `core/framework/write_txn.py::_log()` 里的 `except Exception: pass`——
#: 默认真实落点把异常与返回假值一起吞掉，上层 F6 却照报 `audit_ok=True`。
#: 修法把两条路径的失败都折进 `WriteTxn.audit_ok` 并各打一条 `logger.warning`
#: （旁路语义不变：绝不改写 `res.ok`）。归因用 `git show HEAD:<路径>` 逐文件量过：
#: 该文件 HEAD 4 处 / 现 3 处，剩下 3 处（`write()` 两处抛错兜底 + `commit()` 回滚兜底）
#: 都是**已有**站点，只是行号随本笔下移，本笔没碰它们的判定。
#: 2026-11-20 第五笔（ISS-223）：108 → **103**（−5，真还了五处吞异常）。
#: 还掉的是 `modules/settings/usecases/scheduler_jobs.py` 的 5 个 `except Exception`
#: （load_state / add_job / remove_job / enable_job / disable_job）——原先直接把
#: `str(exc)` 塞进用户可见的 msg/error，既吞异常又泄漏路径/用户名；现在各加一条
#: `logger.warning` 记原文、msg 只给异常类型。归因：本次只动该文件与其判据，
#: 实测 108→103 恰为 −5，与该文件的 handler 数一致。
#: 2026-11-24 第六笔：103 → **100**（−3，清掉 core/taskrun.py、core/theme.py 等静默吞异常并补日志）。
#: 2026-11-27 第七笔：100 → **99**（−1，modules/gpu/nvidia.py::pstate_status() 静默吞异常改为 logger.debug）。
#: 2026-12-05 第八笔：99 → **98**（−1，`modules/tweaks/rt/_game.py::_game_task_read()` 改用 `reg_state` 移除静默吞异常）。
#: 2026-12-06 第十笔：96 → **93**（−3，`modules/network/panel.py` 重写并清理静默吞异常）。
#: 2026-12-07 第十一笔：93 → **73**（−20，全仓 61 处静默 `except ...: pass` 清零，补 `logger.debug` 与 `contextlib.suppress`）。
BASELINE_SWALLOW_EXCEPT = 73

#: 第二条 R2（v1.2.72 起，ISS-078）：用 AST 数**首键为 ``ok`` 的 dict 字面量**。
#: 起点 = 现测 **468**，它比上面的 394 多 74 处——那 74 处不是新债，是旧口径
#: **看不见**的债（写成多行的结果字面量）。两个数不是同一个量，不可互相换算，
#: 引用时必须说明是哪一个口径。
#: 为什么单独一条：子串口径可以靠"把 dict 拆成两行写"绕过，一个能被排版躲掉的
#: 棘轮约束不了任何行为。AST 口径同时天然免疫散文（docstring 里写的不是 dict 节点），
#: 正是 ISS-061 那一族的解法。
#: 2026-12-10 v2.2：418 → **406**（−12），同 R2 `modules/tweaks/startup.py` 改用 `core.result.Result`。
BASELINE_OK_DICTS_AST = 406
#: 2026-12-05：465 → **464**（−1），同 R2 `restore_all.py` NVIDIA 返回改走 `Result`。
#: 2026-10-14（S0，同上）：468 → **465**（−3），三处都在
#: `modules/sched/engine.py::restore()`，与 R2 那 −3 是同一批字面量
#: （两个口径数的是同一批返回，只是 AST 口径还看得见写成多行的那些）。

#: R3 的显式旁路注释标记：写了它就算"我知道我在吞异常，且这是有意的"。
BYPASS_MARK = re.compile(r"(旁路|兜底|尽力而为|不得阻断|不阻断|best-effort|never raise)", re.I)


def product_files():
    n = 0
    for d in SCAN_DIRS:
        root = BASE / d
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [x for x in dirnames if x != "__pycache__"]
            for fn in filenames:
                if fn.endswith(".py"):
                    n += 1
                    yield Path(dirpath) / fn


def _returns_dict_literals(fn: ast.FunctionDef):
    out = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            out.append(node.value)
    return out


def _has_ok_or_state(d: ast.Dict) -> bool:
    for k in d.keys:
        if isinstance(k, ast.Constant) and k.value in ("ok", "state"):
            return True
    return False


def check_r1(path: Path, tree: ast.AST) -> list[str]:
    """R1：**返回了 `msg` 就必须返回 `ok`**。零容忍，今天实测 0 条。

    第一版我按"`-> dict` 注解 + 返回 dict 字面量就得带 ok/state"来判，实测 59 条里
    绝大多数是误报——`status()` / `detect()` / `score_compare()` 返回的是**数据** dict，
    本来就没有成败可言。换成"带 msg 就必须带 ok"之后：
    msg 是"要告诉用户的话"，那必然有个"到底成没成"配套；只给话不给结论，
    调用方就只能去猜（ISS-021/058 那一族的共同形状）。实测 0 条 ⇒ 可以零容忍。
    """
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in _returns_dict_literals(node):
            ks = [k.value for k in d.keys if isinstance(k, ast.Constant)]
            if "msg" in ks and "ok" not in ks:
                bad.append(f"{path.name}:{d.lineno} {node.name}() 返回带 msg 却缺 ok"
                           f"（键：{ks}）⇒ 只给话不给结论")
    return bad


def _mark_on_next_line(lines, i: int) -> bool:
    """except 下一行若是**整行注释**且带标记，也算贴在 handler 上。"""
    nxt = lines[i + 1] if i + 1 < len(lines) else ""
    return bool(re.match(r"^\s*#", nxt)) and bool(BYPASS_MARK.search(nxt))


def check_r3(path: Path, lines: list[str]) -> list[str]:
    """宽 except 之后 5 行内有没有"出口"。纯文本窗口判定，够用且不会因 AST 结构漏看。"""
    bad = []
    for i, ln in enumerate(lines):
        if not re.match(r"\s*except\s+Exception", ln):
            continue
        window = "\n".join(lines[i:i + 6])
        if re.search(r"logger\.|logging\.|raise\b|\.exception\(|\.warning\(|\.error\(", window):
            continue
        if re.search(r"[\"']ok[\"']\s*:", window) or "ok=False" in window or "Result.failure" in window:
            continue
        # 旁路标记必须**贴在这个 handler 上**（except 那一行本身、含行尾注释，
        # 或紧随其后的整行注释）。以前是在 6 行窗口里搜——实测产品代码 276 个
        # `except Exception` 里把标记写在正确位置的有 0 个，而“被下一段代码的注释救活”
        # 的有 2 个（`core/icons.py:55` 靠 `# 兜底：纯色圆角徽标` 过关，那句话说的是下面的
        # 代码，不是这个 handler 的意图声明）。一个只在误用时才生效的机制等于没有机制（ISS-083）。
        if BYPASS_MARK.search(lines[i]) or _mark_on_next_line(lines, i):
            continue
        bad.append(f"{path.name}:{i + 1} 宽 except 之后 5 行内无日志/raise/结果出口/旁路注释")
    return bad


def _docstring_spans(tree: ast.AST) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """module / class / function 的 docstring 所占的**字符区间**（1-based 行列）。

    取那条 `ast.Expr` 自身的范围而不是整行：见 :func:`strip_noncode` 里
    "按行抹会连代码一起抹掉"那条教训。
    """
    spans = []
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not body or not isinstance(node, (ast.Module, ast.ClassDef,
                                             ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                and isinstance(first.value.value, str):
            spans.append(((first.lineno, first.col_offset),
                          (first.end_lineno or first.lineno,
                           first.end_col_offset or 0)))
    return spans


def strip_noncode(text: str):
    """抹掉**注释与 docstring 所占的字符**，保留其余代码；解析不过的文件返回 None。

    为什么必须有这一步：R2 是在**数** ok 字面量的出现次数，而按裸子串数会把
    "解释这个指标是多少"的那句**散文**也数进去。实测踩过：我在 `core/result.py` 与
    `modules/tweaks/engine.py` 的 docstring 里各写了一次那个字面量（正是为了说明口径），
    于是裸子串数比代码真实债数多出 12 处（分布在 9 个文件）、门禁因**文档**翻红。
    一个会被自己的注释改动的指标没有意义。

    ⚠ **按字符区间抹，不要按整行抹**——这是一条**防回退**的约束，不是我修掉的现账：
    把"注释所在那一行"整行清掉，`X = {"ok": True}  # 说明` 这种行连代码一起被抹 ⇒
    计数偏低、报出"债还掉了"的好消息。**全仓实测两种粒度差 0**（当前没有任何
    ok 字面量与注释同行）。曾有一次跑出 391 让我把这个数归给了"按整行抹"，
    **那个归因是错的且已撤回**：同一份代码随后连续两次 `--baseline` 都稳定读回 394，
    且当时一小时内没有任何产品文件变动 ⇒ 391 **无法复现**，我不给它编因果
    （本轮已出现多起与磁盘状态矛盾的假工具输出，见跨会话记忆）。
    保留字符级实现只因为它是**防回退**：现在差 0 只说明今天没人写行尾注释，
    一旦有人写了，整行实现就会静默放行——计数类指标低估比高估危险得多，
    高估会红给人看，低估是悄悄把基线降下来。

    ⚠ 同样**不许抹全部字符串字面量**：第一版图省事把所有 STRING token 一起抹掉，
    而 `ok` 这个键本身就是 STRING token ⇒ 全仓计数直接归 **0**、报"零契约债"全绿。
    这个反向假绿是我自己跑 `--baseline` 看到 0 才发现的——它比原缺陷危险得多，
    因为它看起来是"债还清了"。
    """
    try:
        tree = ast.parse(text)
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, ValueError, tokenize.TokenError, IndentationError):
        return None
    lines = [list(ln) for ln in text.splitlines(keepends=True)]

    def blank(start, end):
        (sr, sc), (er, ec) = start, end
        for ln in range(sr, min(er, len(lines)) + 1):
            buf = lines[ln - 1]
            lo = sc if ln == sr else 0
            hi = ec if ln == er else len(buf)
            for i in range(max(0, lo), min(hi, len(buf))):
                if buf[i] not in "\r\n":
                    buf[i] = " "

    for start, end in _docstring_spans(tree):
        blank(start, end)
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            blank(tok.start, tok.end)
    return "".join("".join(ln) for ln in lines)


def count_ok_dicts(text: str) -> int:
    """AST 口径：首键为常量 ``ok`` 的 dict 字面量个数（解析不过返回 -1，由调用方点名）。

    刻意不要求"必须是 return 的值"——`r = {"ok": ...}` 之后 `return r` 同样是在手写结果，
    而 R1/R2 要钉的就是"有没有第二个结果构造器"。
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return -1
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and node.keys:
            k = node.keys[0]
            if isinstance(k, ast.Constant) and k.value == "ok":
                n += 1
    return n


def measure():
    ok_count = 0
    ast_count = 0
    r1: list[str] = []
    r3: list[str] = []
    files = 0
    unlexable: list[str] = []
    unparsed: list[str] = []
    for p in product_files():
        files += 1
        text = p.read_text(encoding="utf-8", errors="replace")
        code = strip_noncode(text)
        if code is None:
            unlexable.append(str(p.relative_to(BASE)))
        else:
            ok_count += code.count('{"ok":')
        n_ast = count_ok_dicts(text)
        if n_ast < 0:
            unparsed.append(str(p.relative_to(BASE)))
        else:
            ast_count += n_ast
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            r1.append(f"{p.name}: 无法解析 {exc}")
            continue
        rel = str(p.relative_to(BASE)).replace("\\", "/")
        r1 += [f"{rel}::{x}" for x in check_r1(p, tree)]
        r3 += [f"{rel}::{x}" for x in check_r3(p, text.splitlines())]
    return files, ok_count, r1, r3, unlexable, ast_count, unparsed


def main() -> int:
    files, ok_count, r1, r3, unlexable, ast_count, unparsed = measure()
    print(f"扫描产品代码 {files} 个文件")

    if "--baseline" in sys.argv:
        print(f"  {{\"ok\": 字面量（子串）  = {ok_count}")
        print(f"  首键 ok 的 dict（AST） = {ast_count}  ← 第二条口径，含子串看不见的多行写法")
        print(f"  两口径之差（旧盲区）   = {ast_count - ok_count}")
        print(f"  宽 except 纯吞        = {len(r3)}")
        print(f"  R1 违规               = {len(r1)}")
        for x in r1[:20]:
            print("     ", x)
        for x in r3[:20]:
            print("     ", x)
        return 0

    fail = 0
    if r1:
        fail = 1
        for x in r1[:15]:
            print(f"  [X] R1 {x}")
    print(f"  [{'PASS' if not r1 else 'FAIL'}] R1 没有「返回 msg 却不返回 ok」的只给话不给结论"
          f"（违规 {len(r1)}，零容忍）")

    for label, got, base in (("R2（子串口径）", ok_count, BASELINE_OK_LITERALS),
                             ("R2b（AST 口径）", ast_count, BASELINE_OK_DICTS_AST),
                             ("R3", len(r3), BASELINE_SWALLOW_EXCEPT)):
        if got > base:
            fail = 1
            print(f"  [FAIL] {label} 实测 {got} > 基线 {base} ⇒ 新增了契约债，"
                  f"要么改掉，要么在评审后显式下调说明")
        elif got < base:
            fail = 1
            print(f"  [FAIL] {label} 实测 {got} < 基线 {base} ⇒ 你已经还了债，"
                  f"请把基线一起改小（棘轮不许留松）")
        else:
            print(f"  [PASS] {label} 实测 == 基线 == {base}")

    # 阳性对照：三条规则各自的已知坏写法必须被抓
    probe_src = (
        'def f() -> dict:\n    return {"msg": "没有结论键"}\n'
        'def g():\n    try:\n        x = 1\n    except Exception:\n        x = 2\n'
    )
    # 旁路标记必须贴在 handler 上：远处注释不许救活一个真吞异常的 handler。
    mark_far = (
        "def f():\n"
        "    try:\n"
        "        x = 1\n"
        "    except Exception:\n"
        "        x = 2\n"
        "    # 兜底：下面才是本函数真正想做的事\n"
        "    y = 3\n"
    )
    mark_near = (
        "def g():\n"
        "    try:\n"
        "        x = 1\n"
        '    except Exception:  # 尽力而为，取不到就跳过\n'
        "        x = 2\n"
    )
    far_hits = check_r3(Path("mark_far.py"), mark_far.splitlines())
    near_hits = check_r3(Path("mark_near.py"), mark_near.splitlines())
    if not far_hits or near_hits:
        fail = 1
    print(f"  [{'PASS' if (far_hits and not near_hits) else 'FAIL'}] 旁路标记的贴附对照："
          f"远处注释站点被抓（{len(far_hits)}，须 ≥1）、贴在 handler 上的站点被放过"
          f"（{len(near_hits)}，须 0）")

    # 第二条口径的阳性对照：**多行写法**的结果字面量。子串口径数到 0、AST 口径必须数到 1，
    # 这条对照就是 ISS-078 的探测器——它一红就说明"靠排版躲棘轮"这条路又通了。
    multiline_probe = 'def m():\n    return {\n        "ok": True,\n        "msg": "分行写",\n    }\n'
    sub_hits = (strip_noncode(multiline_probe) or "").count('{"ok":')
    ast_hits = count_ok_dicts(multiline_probe)
    probe = BASE / "tests" / "_probe_result_contract.py"
    probe.write_text(probe_src, encoding="utf-8")
    try:
        tree = ast.parse(probe_src)
        hits_r1 = check_r1(probe, tree)
        hits_r3 = check_r3(probe, probe_src.splitlines())
    finally:
        probe.unlink(missing_ok=True)
    if not hits_r1 or not hits_r3:
        fail = 1
    print(f"  [{'PASS' if hits_r1 and hits_r3 else 'FAIL'}] 阳性对照："
          f"R1 抓到 {len(hits_r1)} 条、R3 抓到 {len(hits_r3)} 条（各须 ≥1）")
    if sub_hits != 0 or ast_hits != 1:
        fail = 1
    print(f"  [{'PASS' if sub_hits == 0 and ast_hits == 1 else 'FAIL'}] 第二条口径的对照："
          f"多行字面量子串={sub_hits}（须 0，这是旧口径的盲区）、AST={ast_hits}（须 1）")
    print(f"  [INFO] 两口径之差 = {ast_count - ok_count} 处（旧口径看不见的多行写法；"
          f"这是口径差，不是新增债）")
    if unparsed:
        fail = 1
        for x in unparsed[:10]:
            print(f"  [FAIL] AST 口径无法解析：{x}")
    print(f"  [{'PASS' if not unparsed else 'FAIL'}] {files} 个文件全部可参与 AST 口径计数"
          f"（不可解析 {len(unparsed)}）")

    # 探针必须打回**曾经真的误报过**的那一类，否则它什么也证明不了：
    # 返回数据 dict（既无 msg 也无 ok）。第一版规则把 59 条这样的函数全打了红。
    legit = ('def h() -> dict:\n    return {"state": "已优化"}\n'
             'def status() -> dict:\n    return {"gpu": "4060", "driver": "566.36"}\n'
             'def detect() -> dict:\n    return {"found": True, "path": "D:/x"}\n')
    probe2 = BASE / "tests" / "_probe_result_contract2.py"
    probe2.write_text(legit, encoding="utf-8")
    try:
        fp = check_r1(probe2, ast.parse(legit))
    finally:
        probe2.unlink(missing_ok=True)
    if fp:
        fail = 1
    print(f"  [{'PASS' if not fp else 'FAIL'}] 数据型返回（无 msg 无 ok）不误报"
          f"（第一版在这里误判 59 条）" + ("" if not fp else f"：{fp[:3]}"))

    # R2 的抹除器必须有判别力：它同时得"抹得掉散文"且"留得下代码"。
    # 只测其中一半会放过两种相反的错：全抹（连代码一起）⇒ 计数归 0 的假绿；
    # 没抹 ⇒ 因文档翻红。两个方向各一条，缺一条这个对照就是摆设。
    #
    # 第四条 `in_mix` 是**后来补的**，因为我自己就在这上面栽过一次：
    # 抹注释时按"整行"清，于是 `x = {"ok": True}  # 说明` 连代码一起被抹，
    # 基线从 394 静默"降"到 391（没人还债，是我把检查器改瞎了）。
    # 前三条用例**全都抓不到**这个错——必须有一条"代码与注释同行"的形状。
    in_code = 'def f():\n    x = {"ok": True}\n    return x\n'
    in_doc = 'def f():\n    """解释 {"ok": 这个口径"""\n    return 1\n'
    in_cmt = 'def f():\n    # 旧写法是 {"ok": True}\n    return 1\n'
    in_mix = 'def f():\n    x = {"ok": True}  # 注释里再提一次 {"ok":\n    return x\n'
    n_code = (strip_noncode(in_code) or "").count('{"ok":')
    n_doc = (strip_noncode(in_doc) or "").count('{"ok":')
    n_cmt = (strip_noncode(in_cmt) or "").count('{"ok":')
    n_mix = (strip_noncode(in_mix) or "").count('{"ok":')
    n_broken = strip_noncode("def f(:\n")
    ok_mask = (n_code == 1 and n_doc == 0 and n_cmt == 0
               and n_mix == 1 and n_broken is None)
    if not ok_mask:
        fail = 1
    print(f"  [{'PASS' if ok_mask else 'FAIL'}] 抹除器双向对照：代码留 {n_code}（须 1）/ "
          f"docstring 抹 {n_doc}（须 0）/ 注释抹 {n_cmt}（须 0）/ "
          f"同行代码+注释留 {n_mix}（须 1，这条专抓'按整行抹'）/ 坏语法返回 {n_broken}（须 None）")

    # 分母：抹除器要求 AST + 词法都过；过不了的文件**不进 R2**，那就必须点名，
    # 否则"少扫了几个文件"会伪装成"债变少了"。
    if unlexable:
        fail = 1
    print(f"  [{'PASS' if not unlexable else 'FAIL'}] {files} 个文件全部可参与 R2 计数"
          f"（不可解析 {len(unlexable)}）" + ("" if not unlexable else f"：{unlexable[:5]}"))

    return fail


if __name__ == "__main__":
    raise SystemExit(main())
