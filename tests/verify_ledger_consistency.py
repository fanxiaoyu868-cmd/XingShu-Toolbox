# -*- coding: utf-8 -*-
"""门禁：台账 `ISSUES.md` 与状态文档 `STATUS.md` 的计数必须**逐数字**一致。

## 为什么需要它

这两份文件里的数字是**手抄**的，而手抄必然漂。历史上已经漂过：

* `ISSUES.md:31` 自己就写着「不要在 ID 里追加 ✅/★ 等符号……会**让按行清点的脚本
  静默漏数**——实测漏 2 行就使节标题从 65 漂到 67 而总数对不上」；
* `STATUS.md:232` 末尾写着「计数由 `awk -F'|' '/^\\| \\*\\*ISS-/{...}'` 现场数得，**勿手抄**」；
* 10-03 那条记录里还有一次「纠正我自己抄进 4 份文件的错数 483→**407**→现口径 **394**」。

数字漂了不会让程序崩，但会让**下一个接手的人基于错误基线开工** —— 这正是本仓
反复吃过的亏（转接清单 §0「基线不符时：先停下核对」）。所以把它变成可执行判据。

## 判据（三类）

1. **台账内部自洽**：条目数、P0/P1/P2 分档、状态前缀分档（fixed/wontfix/open）、
   ID 连续且无重复；
2. **跨文件一致**：`STATUS.md` 摘要行的七个数与上面**逐个**相等；
3. **引用不悬空**：全仓 `ISS-\\d+` 引用都能在台账里找到定义；
4. **产物路径引用可核对**（4b）：台账行、代码 docstring、文档正文里点名
   `docs/patches/*.{patch,md}` 的地方，文件必须真在；两块射程**各自**要有样本。

## 关于状态列

状态列是**自由文本**（`fixed` 后面常跟括注，如 `fixed（本轮）`、`fixed（源码已合入，待进产物）`），
所以只能**按前缀归类**，不能精确匹配。同时断言「三档之和 == 总条目数」——
否则一个既不以 fixed 也不以 wontfix 开头的新写法会**静默漏计**（与 ID 里加符号同族）。

## 阳性对照

`--positive` 跑三组，每组都必须**点名变红** —— 红的那一句里要出现被改坏的那个
**名字**，只看失败计数会被不相干的红蒙蔽（见 `_audit_naming` 里那次实测）。
跑完自动还原（`try/finally`，中途异常也不留脏文件）：`STATUS.md` 摘要行改一个数字、
ISSUES.md 台账行里的 patch 引用换成幽灵路径、`tests/test_panel_f6_switch.py`
docstring 里的引用换成幽灵路径（先证采集得到再证变红）。

用法::

    PY="python"
    "$PY" tests/verify_ledger_consistency.py            # 正常核对
    "$PY" tests/verify_ledger_consistency.py --positive # 阳性对照
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import io
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: 台账数据行：`| **ISS-0NN** | P级 | ...`
_ROW = re.compile(r"^\| \*\*ISS-(\d+)\*\* \| (P\d) \|(.*)$", re.M)

#: `STATUS.md` 的摘要行。刻意做成**整段**匹配（而不是分别抓 7 个数字）：
#: 分开抓的话，句子被改写后可能只匹配到一半，剩下的数字就没人核了。
_SUMMARY = re.compile(
    r"当前实测\s*(\d+)\s*项\s*=\s*P0×(\d+)\s*/\s*P1×(\d+)\s*/\s*P2×(\d+)"
    r"\s*[，,]\s*fixed\s*(\d+)\s*/\s*wontfix\s*(\d+)\s*/\s*\*{0,2}open\s*(\d+)"
)

#: 全仓 ISS 引用。`(?![0-9A-Za-z])` 用来排除文档里的占位符写法（形如 ISS- 后跟
#: 数字再跟字母，如 `ISS-0NN`）——否则会被截成一个短编号并报**假的**「引用不存在的编号」。
#: 注意本注释自己也不能出现那个裸短编号，否则门禁会扫到自己（实测踩过一次）。
_REF = re.compile(r"ISS-(\d+)(?![0-9A-Za-z])")

#: 扫描时跳过的目录（产物/缓存/版本库，不是事实源）。
_SKIP_DIRS = {".git", "dist", "build", "__pycache__", "_internal", ".venv"}

checks = 0
failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def _read(path: Path) -> str:
    return io.open(path, encoding="utf-8").read()


def parse_ledger(text: str) -> dict:
    """把台账正文解析成计数。返回 ``{"ids","levels","status","total"}``。"""
    rows = _ROW.findall(text)
    ids: list[int] = []
    levels: dict[str, int] = {}
    status: dict[str, int] = {"fixed": 0, "wontfix": 0, "open": 0}
    for raw_id, level, rest in rows:
        ids.append(int(raw_id))
        levels[level] = levels.get(level, 0) + 1
        cells = [c.strip() for c in rest.split("|")]
        # 形如 ['', 现象, 影响, 处置, status, 作者, ''] ⇒ 状态在倒数第三格
        cell = cells[-3] if len(cells) >= 3 else ""
        plain = re.sub(r"[*~\s]", "", cell)
        for key in status:
            if plain.startswith(key):
                status[key] += 1
                break
    return {"ids": ids, "levels": levels, "status": status, "total": len(rows)}


def parse_status_summary(text: str) -> tuple[int, ...] | None:
    m = _SUMMARY.search(text)
    return tuple(int(g) for g in m.groups()) if m else None


def _iter_sources():
    for p in REPO.rglob("*"):
        if not p.is_file() or p.suffix not in (".py", ".md"):
            continue
        parts = set(p.relative_to(REPO).parts)
        if parts & _SKIP_DIRS:
            continue
        yield p


#: ISS 行 / 代码 docstring / 文档正文里的产物路径引用。**占位符豁免**：
#: `docs/patches/<名称>.patch` 这类写法是举例不是引用（ISS-155 首版就在
#: 这红过——门禁连自己行文里的举例都不放过，说明判据真的接上了）。
_PATH_REF = re.compile(r"(docs/patches/[^<>\s/]+\.(?:patch|md))")


def patch_ref_hits(text: str) -> list[str]:
    """从一份正文里取产物引用名。**采集与阳性对照共用这一个函数**，不各写一份解析。"""
    return _PATH_REF.findall(text)


def promise_text(path: Path, text: str) -> str:
    """这个文件里「给人读的承诺」：.py 只取 docstring，其余（.md）取全文。

    为什么 .py 不按整份正文扫：本门禁自己就在**代码**里写着那个故意不存在的
    幽灵路径（阳性对照要用），按全文扫就会把自己判红 —— 而把判据改成"跳过本
    文件"是更坏的做法（豁免一个文件等于给整类形状开门）。docstring 是给人读的
    承诺，字符串字面量是机器用的数据，只有前者算引用。
    """
    if path.suffix != ".py":
        return text
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return ""
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef,
                             ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node)
            if doc:
                out.append(doc)
    return "\n".join(out)


def collect_patch_refs(ledger_text: str) -> list[tuple[str, str]]:
    """采集 ``(出处, 被引用的产物路径)``。台账行按行归因，其余文件按承诺面。"""
    hits: list[tuple[str, str]] = []
    for row in ledger_text.splitlines():
        m = re.match(r"\|\s*\*\*ISS-(\d+)\*\*", row)
        if not m:
            continue
        hits += [(f"ISS-{int(m.group(1)):03d}", p) for p in patch_ref_hits(row)]
    for p in _iter_sources():
        rel = str(p.relative_to(REPO)).replace("\\", "/")
        if rel == "ISSUES.md":
            continue                      # 已按行归因，同一引用不重复计
        try:
            txt = io.open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        hits += [(rel, q) for q in patch_ref_hits(promise_text(p, txt))]
    return hits


def audit() -> int:
    """跑全部判据，返回失败数。"""
    issues_path = REPO / "ISSUES.md"
    status_path = REPO / "STATUS.md"
    for p in (issues_path, status_path):
        if not p.is_file():
            print(f"  [FAIL] 缺文件：{p}")
            return 1

    ledger_text = _read(issues_path)
    ledger = parse_ledger(ledger_text)
    ids = ledger["ids"]
    levels = ledger["levels"]
    status = ledger["status"]

    print("\n== 1. 台账内部自洽 ==")
    check(f"解析到 {ledger['total']} 条条目（正则命中行数）", ledger["total"] > 0)
    dup = sorted({n for n in ids if ids.count(n) > 1})
    check("ID 无重复", not dup, f"重复：{[f'ISS-{n:03d}' for n in dup][:6]}")
    missing = [n for n in range(min(ids), max(ids) + 1) if n not in set(ids)] if ids else []
    check(f"ID 在 {min(ids)}–{max(ids)} 区间内连续无缺口", not missing,
          f"缺：{[f'ISS-{n:03d}' for n in missing][:6]}")
    classified = sum(status.values())
    check(f"三档状态之和 == 总条目数（{classified} == {ledger['total']}）",
          classified == ledger["total"],
          "有状态既不 fixed 也不 wontfix/open 开头 ⇒ 会被静默漏计")
    check(f"P 档之和 == 总条目数（{sum(levels.values())} == {ledger['total']}）",
          sum(levels.values()) == ledger["total"])

    print("\n== 2. ISSUES.md 内嵌标题的项数 ==")
    # 标题里的数字是**第 3、4、5 处**手抄点。为什么必须一并核：写本门禁时只核了
    # 表格行与 STATUS.md，改完发现 `test_unit.py::test_ledger_headings_…` 立刻红
    # （`## 缺陷清单（125 项）` 与 `### P2 —— 一般（74 项）` 都没跟上）。
    # 一个"计数一致性"门禁却漏掉计数出现的地方，等于没做。
    h = re.search(r"^## 缺陷清单（(\d+) 项）", ledger_text, re.M)
    check("找得到「## 缺陷清单（N 项）」标题", h is not None,
          "" if h else "标题被改写 ⇒ 本判据失效，请同步正则")
    if h:
        check(f"总标题 {h.group(1)} == 表格实有 {ledger['total']}",
              int(h.group(1)) == ledger["total"])
    for lv in ("P0", "P1", "P2"):
        hh = re.search(rf"^### {lv} ——[^\n]*?（(\d+) 项）", ledger_text, re.M)
        check(f"找得到 {lv} 小节标题", hh is not None)
        if hh:
            check(f"{lv} 小节标题 {hh.group(1)} == 实有 {levels.get(lv, 0)}",
                  int(hh.group(1)) == levels.get(lv, 0))

    print("\n== 3. STATUS.md 摘要与台账逐数字一致 ==")
    summary = parse_status_summary(_read(status_path))
    if summary is None:
        check("STATUS.md 里能找到摘要行（「当前实测 N 项 = P0×… / …」）", False,
              "句子被改写过 ⇒ 本门禁失效，请同步 _SUMMARY 正则")
    else:
        total, p0, p1, p2, fixed, wontfix, opened = summary
        check(f"总数 {total} == {ledger['total']}", total == ledger["total"])
        check(f"P0×{p0} == {levels.get('P0', 0)}", p0 == levels.get("P0", 0))
        check(f"P1×{p1} == {levels.get('P1', 0)}", p1 == levels.get("P1", 0))
        check(f"P2×{p2} == {levels.get('P2', 0)}", p2 == levels.get("P2", 0))
        check(f"fixed {fixed} == {status['fixed']}", fixed == status["fixed"])
        check(f"wontfix {wontfix} == {status['wontfix']}", wontfix == status["wontfix"])
        check(f"open {opened} == {status['open']}", opened == status["open"])

    print("\n== 4. 全仓 ISS 引用不悬空 ==")
    defined = set(ids)
    dangling: list[str] = []
    for p in _iter_sources():
        try:
            txt = io.open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        rel = str(p.relative_to(REPO)).replace("\\", "/")
        for m in _REF.finditer(txt):
            n = int(m.group(1))
            if n not in defined:
                dangling.append(f"{rel}:ISS-{n:03d}")
    check(f"引用的编号都能在台账找到定义（扫 {sum(1 for _ in _iter_sources())} 个文件）",
          not dangling, "；".join(sorted(set(dangling))[:6]))

    print("\n== 4b. 产物路径引用必须存在（台账行 + 代码 docstring + 文档正文）==")
    # ISS-151 实测到的形状：某条 ISS 写着「转接清单 §4.5 明确记过」，而本仓
    # docs/ 里根本没有那份清单 ⇒ 那句话在本仓库内不可核对（编号引用有上面
    # section 4 管，**文件路径引用**此前没有任何判据）。补丁被挪走/删掉时，
    # ISS 行就成了不可核对的死引——下一棒只能从头再找一遍（ISS-151 原文）。
    #
    # 射程第二刀（2026-10-18，见 ISS-155 行）：同一形状**又长了一次，这次落在
    # .py 的 docstring 里** —— `tests/test_iss151_flake_accounting.py` 头上写着
    # 「评审材料见 `docs/patches/2026-10-13-iss151-flake-accounting.md`」，而那份
    # 文档从未被写出（接手时 `docs/patches/` 里只有 ISS-127 那两个文件）。
    # 原来这半句判据只扫 ISSUES.md 的行，对它整个看不见。
    #
    # ⚠ 本判据分不清**活引用**与**墓碑**：「那份文档从未被写出，原来写的是
    # `docs/patches/<那个名字>`」这种更正记录里，只要目录与文件名连写成一条完整
    # 路径就会被当成引用判红（2026-10-18 实测：我更正 ISS-151 引文时保留原文，
    # 当场被自己的新判据抓住）。这是**判据正确、写法该改** —— 要记死引就断开
    # 目录与文件名（如「`docs/patches/` 下的 …-iss151-flake-accounting.md」），
    # 别来给判据加"墓碑识别"豁免：豁免桶一旦要人判断"这句是不是承诺"，
    # 它就变成可以任意解释的口子（ISS-089/155 那一族）。
    refs = collect_patch_refs(ledger_text)
    missing = sorted({f"{src}→{p}" for src, p in refs if not (REPO / p).is_file()})
    check(f"产物路径引用 {len(refs)} 处全部存在", not missing, "；".join(missing[:6]))
    # 反向锁：0 条引用时本判据形同虚设（"从没红过的断言与没测不可区分"）。
    # 两块射程**各自**要有样本 —— 只数总量的话，新加的 docstring 那一半可以
    # 一条样本都没有而照样绿（同 ISS-155 首版红在自己身上的那个教训）。
    ledger_refs = [r for r in refs if r[0].startswith("ISS-")]
    promise_refs = [r for r in refs if not r[0].startswith("ISS-")]
    check(f"台账行确有引用在受检（{len(ledger_refs)} 条）", bool(ledger_refs),
          "若近期移除了 patch 引用，请同步改写本判据——不许留恒真空转")
    check(f"代码/文档承诺面确有引用在受检（{len(promise_refs)} 条，来自 "
          f"{len({r[0] for r in promise_refs})} 个文件）", bool(promise_refs),
          "0 条 ⇒ docstring 这一半射程是装饰，要么补样本要么删判据")

    print("\n== 5. 协作文档行尾必须单一 ==")
    # 为什么这条要进门禁：混行尾不是洁癖问题 —— 台账门禁自己就差点被它骗过。
    # `ISSUES.md` 若主体是 CRLF 而夹几行裸 LF，任何用 `split("\r\n")` 数条目的脚本
    # 都会把裸 LF 后面那行**粘进前一行**，于是数出来少 1~2 条，
    # 而"少数的结果"看起来完全像"台账本来就少这些条"（2026-10-09 实测踩过）。
    # 本仓既有约定：`core.autocrlf=false`，入库 blob 一律 LF，只有 ISSUES.md 是 CRLF。
    _EOL_EXPECT = {
        "ISSUES.md": "crlf",
        "STATUS.md": "lf",
        "README.md": "lf",
        "HANDOFF.md": "lf",
        "AGENTS.md": "lf",
    }
    bad_eol: list[str] = []
    for rel, want in _EOL_EXPECT.items():
        p = REPO / rel
        if not p.is_file():
            bad_eol.append(f"{rel} 不存在")
            continue
        b = p.read_bytes()
        crlf = b.count(b"\r\n")
        bare_lf = b.count(b"\n") - crlf
        if crlf and bare_lf:
            bad_eol.append(f"{rel} 混用（CRLF {crlf} / 裸 LF {bare_lf}）")
        elif want == "crlf" and bare_lf:
            bad_eol.append(f"{rel} 约定 CRLF 却有 {bare_lf} 行裸 LF")
        elif want == "lf" and crlf:
            bad_eol.append(f"{rel} 约定 LF 却有 {crlf} 行 CRLF")
    check(f"{len(_EOL_EXPECT)} 份协作文档行尾单一且符合约定", not bad_eol,
          "；".join(bad_eol))

    # 同一节里再管全仓行尾。本仓约定：`core.autocrlf=false`，入库 blob 一律 LF，
    # 只有少数历史文件是 CRLF（下面点名）。
    #
    # ⚠ 判据必须取 `git ls-files --eol` 的**两列**，不能只读工作树字节，也不能信
    # `git status`：索引里记的 size 可能是 CRLF 时代的旧值，于是工作树已经悄悄
    # 变成 CRLF 而 status 一句都不报 —— 下一次随手保存就成了整文件重写
    # （ISS-132：56 个 .py；ISS-134：又找到 24 个**非 .py** 的 tracked 文本文件，
    # 而同一个复制目录里它们一次性冒出 24 个 M）。`--eol` 的 w/ 列是 git 现场
    # 读盘得到的，实测能看到 status 看不见的那 24 个。
    tracked_eol: dict[str, tuple[str, str]] = {}
    try:
        import subprocess as _sp

        _out = _sp.run(["git", "ls-files", "--eol"], cwd=str(REPO),
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace").stdout
        for _line in _out.splitlines():
            _parts = _line.split()
            if len(_parts) >= 3:
                tracked_eol[_parts[-1].replace("\\", "/")] = (_parts[0], _parts[1])
    except OSError:
        pass
    check("拿得到 `git ls-files --eol`（tracked 行尾判据靠它，不受陈旧 stat 缓存蒙蔽）",
          bool(tracked_eol), "取不到就退回只看工作树，等于放弃 tracked 面的真相")

    diverged: list[str] = []
    if tracked_eol:
        diverged = sorted(f for f, (i, w) in tracked_eol.items()
                          if i == "i/lf" and w == "w/crlf")
    check(f"tracked 文件里不存在「索引 LF / 工作树 CRLF」潜伏分歧（{len(tracked_eol)} 个受检）",
          not diverged,
          "；".join(diverged[:6]) + (f"；共 {len(diverged)} 个" if len(diverged) > 6 else ""))

    # 入库即 CRLF 的历史文件**逐名记账**，并且这张清单自己受检查（da09c48 的思路）：
    # 多出没点名的 => 有人新存成 CRLF；点名了却已不是 i/crlf => 清单过期。
    # 两种都会以「一切正常」的形状混过去，所以宁可在这里红。
    _CRLF_BLOB = {"ISSUES.md", "SHA256SUMS.txt", "docs/DISPATCH_20261004.md"}
    if tracked_eol:
        crlf_now = {f for f, (i, _w) in tracked_eol.items() if i == "i/crlf"}
        unlisted = sorted(crlf_now - _CRLF_BLOB)
        stale = sorted(_CRLF_BLOB - crlf_now)
        check("入库即 CRLF 的文件逐名在点名清单里（新增即红，清单过期也红）",
              not unlisted and not stale,
              "；".join([f"未点名却 i/crlf：{f}" for f in unlisted[:4]]
                        + [f"清单里 {f} 已不是 i/crlf ⇒ 请把条目删掉" for f in stale[:4]]))

    # 还没入库的 .py：git 那两列看不见它们，只能读盘。分母写出来，
    # 免得"扫 0 个"被当成"覆盖了全部"。
    py_bad: list[str] = []
    py_scanned = 0
    for p in sorted(REPO.rglob("*.py")):
        rel = p.relative_to(REPO).as_posix()
        top = rel.split("/")
        if "__pycache__" in top or top[0] in {"dist", "build", ".workbuddy"}:
            continue
        if rel in tracked_eol:          # 已由上面的 git 权威判据覆盖
            continue
        b = p.read_bytes()
        crlf = b.count(b"\r\n")
        py_scanned += 1
        if crlf:
            py_bad.append(f"{rel} 未入库就带 {crlf} 行 CRLF")
    check(f"未入库的 .py 工作树也不带 CRLF（扫 {py_scanned} 个）", not py_bad,
          "；".join(sorted(py_bad)[:6]) +
          (f"；共 {len(py_bad)} 个" if len(py_bad) > 6 else ""))

    return failures


def _audit_naming(needle: str) -> tuple[int, bool]:
    """跑一次嵌套 audit，返回 ``(新增失败数, 那句红**点名**了 needle)``。

    为什么不能只看计数：``failures > before`` 会把**任何**一条不相干的红算成
    「对照成功」。2026-10-18 在隔离副本里实测撞上：副本不是 git 仓库，
    ``git ls-files --eol`` 那条判据每次 audit 都恒红 ⇒ 把 4b 的判据整个摘掉
    （``missing = []``）之后两条对照照样「变红」照样打 [PASS] —— **被测判断没了，
    锁却绿着**，比没有锁更坏（ISS-050「声明了没接到执行路径上」、记忆 52
    「牙要认那句判红自己的话术」同族）。所以牙必须认那句红里的**名字**。
    """
    buf = io.StringIO()
    before = failures
    with contextlib.redirect_stdout(buf):
        audit()
    return failures - before, needle in buf.getvalue()


def positive_control(status_path: Path) -> int:
    """阳性对照：把摘要行里的总数 +1，必须**点名**变红；跑完还原。

    **必须走字节读写**：`Path.write_text()` 在 Windows 上会把 `\\n` 翻成 `\\r\\n`，
    于是"还原"回来的 STATUS.md 行尾符全变 —— 实测把 370 行 LF 整体改成 CRLF，
    `git diff` 直接变成 370/370 的整文件替换（ISS-073 同族第七次）。
    字节读写不做任何翻译，改前改后逐字节可控。
    """
    raw = status_path.read_bytes()
    original = raw.decode("utf-8")
    m = _SUMMARY.search(original)
    if m is None:
        print("  [FAIL] 阳性对照无法进行：摘要行匹配不到")
        return 1
    old_total = int(m.group(1))
    mutated = original[:m.start(1)] + str(old_total + 1) + original[m.end(1):]
    try:
        status_path.write_bytes(mutated.encode("utf-8"))
        print(f"  （已把 STATUS.md 摘要总数 {old_total} 改为 {old_total + 1}）")
        added, named = _audit_naming(f"总数 {old_total + 1} ==")
        check("阳性对照：改一个数字后门禁**点名变红**", added > 0 and named,
              "" if (added > 0 and named) else "没点名变红 ⇒ 判据没真正接上 STATUS.md，"
                                               "或红来自不相干的另一条判据")
    finally:
        status_path.write_bytes(raw)          # 逐字节还原，不动行尾符
        same = status_path.read_bytes() == raw
        check("阳性对照：跑完已逐字节还原 STATUS.md", same,
              "" if same else "还原不一致，请手工 `git checkout -- STATUS.md`")
        print("  （已还原 STATUS.md）")


def positive_control_path_ref(issues_path: Path) -> int:
    """阳性对照（4b 用）：把 ISS-127 行里的 patch 引用改成不存在的路径，必须变红。

    与总数对照同款字节读写纪律：ISSUES.md 入库即 CRLF，`write_text` 会把整文件
    行尾翻掉（ISS-073 同族）；改完必须逐字节还原并在还原后核对。
    """
    raw = issues_path.read_bytes()
    text = raw.decode("utf-8")
    m = re.search(r"docs/patches/2026-10-09-f6-panel-switch-power-services\.patch", text)
    if m is None:
        print("  [SKIP] 4b 阳性对照：ISS 行里的 patch 引用不在（该引用已消失，"
              "请同步改写 4b 判据）")
        return 0
    ghost = "docs/patches/__ghost__-should-not-exist.patch"
    try:
        issues_path.write_bytes(
            (text[:m.start()] + ghost + text[m.end():]).encode("utf-8"))
        added, ghost_named = _audit_naming(ghost)
        check("阳性对照（4b）：台账行引用指向不存在的文件时门禁**点名变红**",
              added > 0 and ghost_named,
              "没点名变红 ⇒ 4b 没真正接上 ISS 行的路径引用，"
              "或上涨的红来自不相干的另一条判据（副本非 git 仓库时必然如此）")
    finally:
        issues_path.write_bytes(raw)
        same = issues_path.read_bytes() == raw
        check("阳性对照（4b）：跑完已逐字节还原 ISSUES.md", same,
              "" if same else "还原不一致，请手工 `git checkout -- ISSUES.md`")
        print("  （已还原 ISSUES.md）")
    return 0
    return failures


def positive_control_promise_ref(target: Path) -> int:
    """阳性对照（4b 的第二块射程）：docstring 里的真引用换成幽灵路径 ⇒ 必须红。

    分两步，两步都过才说明这一半射程真的接在 docstring 上：
    ① 先证明**采集得到**那个文件里那条真引用（否则"没报错"可能只是"没看见"，
       探针找不到被测对象时返回 0 与"没问题"长得一模一样）；
    ② 再把它的文件名换成不存在的名字，必须**当场变红**。
    改的是 tracked 文件，字节读写 + `finally` 还原 + 还原后逐字节核对。
    """
    raw = target.read_bytes()
    text = raw.decode("utf-8")
    hits = patch_ref_hits(promise_text(target, text))
    rel = target.relative_to(REPO).as_posix()
    if not hits:
        check(f"阳性对照（4b·承诺面）：{rel} 的 docstring 里有产物引用可改", False,
              "采集为空 ⇒ 这一半射程没有样本，判据是装饰")
        return 1
    real = hits[0]
    ghost = "docs/patches/__ghost__-promise-should-not-exist.patch"
    mutated = text.replace(real, ghost, 1)
    if mutated == text:
        check(f"阳性对照（4b·承诺面）：{rel} 的引用可替换", False, "replace 没改动任何字节")
        return 1
    try:
        target.write_bytes(mutated.encode("utf-8"))
        added, ghost_named = _audit_naming(ghost)
        check("阳性对照（4b·承诺面）：docstring 引用指向不存在的文件时门禁**点名变红**",
              added > 0 and ghost_named,
              "没点名变红说明采集没真正接上 docstring，而不是引用本身没问题"
              if not (added > 0 and ghost_named) else "")
    finally:
        target.write_bytes(raw)
        same = target.read_bytes() == raw
        check(f"阳性对照（4b·承诺面）：跑完已逐字节还原 {rel}", same,
              "" if same else "还原不一致，请手工 `git checkout -- tests/test_panel_f6_switch.py`")
        print(f"  （已还原 {rel}）")
    return 0


def main() -> int:
    global checks, failures
    ap = argparse.ArgumentParser(description="台账/状态文档一致性门禁")
    ap.add_argument("--positive", action="store_true",
                    help="阳性对照：临时改一个数字，必须变红（跑完自动还原）")
    args = ap.parse_args()

    if args.positive:
        print("== 阳性对照 ==")
        positive_control(REPO / "STATUS.md")
        positive_control_path_ref(REPO / "ISSUES.md")
        positive_control_promise_ref(REPO / "tests" / "test_panel_f6_switch.py")
        # 阳性对照的"变红"是**设计行为**，不能污染最终 SUMMARY——还原后重跑一次
        # 干净 audit，让 SUMMARY 反映"还原后是否真的干净"。
        global checks
        checks, failures = 0, 0
        audit()
    else:
        audit()

    print(f"\nSUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
