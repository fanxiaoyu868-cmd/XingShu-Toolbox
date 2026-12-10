# -*- coding: utf-8 -*-
r"""门禁：台账里「已进产物 / 待进产物」这句话必须与**产物字节**对得上（2026-10-18，ISS-193）。

## 为什么现在才有它

`ISS-145`（2026-10-11）就是因为"四条台账行停在『待进产物』，而产物已经重建过五轮"立过案，
当时它的"建议动作"原话是：**要根治需要一条门禁 —— 声称已进产物的条目，其取证符号必须能在
当前产物里命中**。那条门禁没建。七天后同一条病以 **18 行**的规模长回来：本轮做 v1.2.105
交付前逐行核对，发现 21 行写着「源码已合入，待进产物」，而其中 18 行点名的文件
（`core/result.py`、`cli.py`、`write_txn.py`、`cpu_topology.py`、`log.py`、`theme.py`、
`sched/engine.py`、`enforce.py`、`cpu_mask.py`、`tweaks/cleanup.py`、`corex/manifest.py` …）
**在已发布的 v1.2.104 onefile 里与当前源码逐模块同构** —— 早就进包了。

## 判据

* **声称「已在产物 vX」的行**：其点名文件必须在产物 PYZ 里，且**代码签名与当前源码同构**；
* **声称「待进产物」的行**：其点名文件必须真的还不同构（否则这句是假话），
  且这类行的总数不得超过下面那张显式清单（防"待进产物"再攒成一堆，见 ISS-145 的原文训）；
* 写着「不打包 / 产物里没有它的字节」的判据类行：不许同时声称某个产品文件待进包（互相矛盾）；
* 分母自证：受检行数 > 0、PYZ 解出的模块数 ≥ 200（解不出就是量具瞎了，不是"没问题"）；
* 产物缺失 ⇒ **显式 SKIP 并把 skip 计数打进 SUMMARY**，不许静默绿。

## 签名口径（为什么不能直接比 marshal 字节）

`sig()` 递归比较 `co_code` 摘要、argcount、varnames、names、常量形状与嵌套代码对象，
**忽略 `co_filename`**（打包时是构建机绝对路径）与**行号**（注释增删会让行号整体位移）。
⚠ 一个真实的坑：`x in {'a','b'}` 编译成 `frozenset` 常量，而它的 `repr()` 顺序**随进程哈希
种子变** —— 第一版把它直接 `repr` 进签名，于是 DIFF 数在 8/7/5 之间跳，三次跑出三个结论
（差点被拿去指控 5 个根本没改过的文件）。修法是排序后再比，并把"frozenset 顺序无关"
做成 `self_check()` 里的一格自检，否则下一个人还会踩。

用法::

    PY="python"
    "$PY" tests/verify_artifact_ledger.py             # 正常核对
    "$PY" tests/verify_artifact_ledger.py --positive   # 阳性对照（临时改台账，跑完还原）
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent      # chudong_toolbox/
ONEFILE = REPO / "dist" / "星枢工具箱.exe"
LEDGER = REPO / "ISSUES.md"

#: 当前**确实**还没进产物的行（新建一行必须先进这里，否则门禁红）。
PENDING_ALLOWED: dict[str, list[str]] = {
    # 空 = 台账里不该有任何「待进产物」行。要新增这条声明，先把落点登记进来，
    # 否则门禁红 —— 这一条就是 ISS-145 当年提了没建、结果 18 行长回来的病根。
    #
    # 2026-10-29：ISS-195 / ISS-196 的 v1.2.106 双形态重建已于 10-22 13:34 落地，
    # 门禁复核两行点名文件全部与产物同构 ⇒ 台账改口径为「已在产物」，本清单清空。
    # 这正是清单注释里写的"下次重建后删掉这一项"，不是放宽判据。
}

#: 行内点名、但**本来就不该出现在产物里**的文件：必须逐条写明原因。
#: 没有这张表的话，「已在产物」这句话会对这类文件永远判红（或者被悄悄删掉路径 = 免检）。
NOT_PACKAGED: dict[str, list[str]] = {
    # v2.2 极简 3 组 7 页重构将 corex 并入 power、backend/experience/services 并入 tweaks，
    # 对应 manifest.py 不再声明 PAGE，随 _manifest_hiddenimports 自然不入包。
    "ISS-179": ["modules/corex/manifest.py"],
    "ISS-196": ["modules/backend/manifest.py"],
}

#: 行内没写出文件路径的那几行，落点从**它自己的提交**里取（`git show --name-only`），
#: 不是回忆。key = 台账 ID，value = 该笔改动的产品文件。
ROW_FILES = {
    "ISS-158": ["core/framework/cli.py"],
    "ISS-165": ["modules/sched/engine.py"],
    "ISS-170": ["modules/sched/presets.py", "modules/sched/compiler.py"],
    "ISS-173": ["modules/sched/threads.py"],
    "ISS-174": ["modules/sched/threads.py"],
    "ISS-176": ["modules/sched/intents.py"],
    "ISS-195": ["core/config.py", "core/ui_mode.py", "modules/tweaks/panel.py",
                "modules/tweaks/ui/tabs_plan.py", "modules/settings/panel.py",
                "modules/dashboard/panel.py"],
}

_PATH = re.compile(r"(?:core|modules|tray)/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py")
_ROW = re.compile(r"^\|\s*\*\*(ISS-\d+)\*\*", re.M)

checks = 0
failures = 0
skips = 0


def report(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def skipped(label: str, why: str) -> None:
    global skips
    skips += 1
    print(f"  [SKIP] {label} — {why}")


# ---------------------------------------------------------------- 代码签名
def sig(co: types.CodeType) -> tuple:
    consts = []
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            consts.append(("CODE", sig(c)))
        elif isinstance(c, frozenset):
            # 顺序无关（见模块 docstring：这是把 DIFF 数跑出噪声的真凶）
            consts.append(("frozenset", tuple(sorted(repr(e) for e in c))))
        elif isinstance(c, (str, bytes, int, float, complex, bool, type(None), tuple)):
            consts.append((type(c).__name__, repr(c)))
        else:
            consts.append((type(c).__name__, ""))
    return (hashlib.sha256(co.co_code).hexdigest()[:16], co.co_argcount,
            co.co_posonlyargcount, co.co_kwonlyargcount,
            tuple(co.co_varnames), tuple(co.co_names), tuple(consts))


def artifact_modules(exe: Path) -> dict[str, types.CodeType]:
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

    arch = CArchiveReader(str(exe))
    pyz_name = next((k for k in arch.toc if "PYZ" in k.upper()), None)
    if pyz_name is None:
        raise RuntimeError(f"TOC 里没有 PYZ 条目：{sorted(arch.toc)[:8]}")
    data = arch.extract(pyz_name)
    if not data:
        raise RuntimeError("extract(PYZ) 返回空字节")
    tmp = Path(tempfile.mkdtemp()) / "PYZ.pyz"
    tmp.write_bytes(data)
    z = ZlibArchiveReader(str(tmp))
    out: dict[str, types.CodeType] = {}
    for name in z.toc:
        if not name.startswith("chudong_toolbox"):
            continue
        code = z.extract(name)
        if isinstance(code, types.CodeType):
            out[name] = code
    if len(out) < 200:
        raise RuntimeError(f"PYZ 只解出 {len(out)} 个包内模块（<200）⇒ 量具没在看")
    return out


def source_of(module: str) -> Path | None:
    parts = module.split(".")
    if parts[0] != "chudong_toolbox":
        return None
    rel = parts[1:]
    if not rel:
        return REPO / "__init__.py"
    one = REPO.joinpath(*rel).with_suffix(".py")
    pkg = REPO.joinpath(*rel) / "__init__.py"
    return one if one.is_file() else (pkg if pkg.is_file() else None)


def matching_sources(exe: Path) -> tuple[set[str], set[str], set[str]]:
    """返回（与当前源码同构、不同构、在包里出现过）三组仓内相对路径。"""
    same: set[str] = set()
    other: set[str] = set()
    present: set[str] = set()
    for name, co in artifact_modules(exe).items():
        src = source_of(name)
        if src is None:
            continue
        rel = src.relative_to(REPO).as_posix()
        present.add(rel)
        # ⚠ dont_inherit=True 是必须的：`compile()` **会继承调用方 frame 的
        # `__future__` 标记**，而本文件顶部就有 `from __future__ import annotations`
        # —— 不钉住就会把"当前源码"编成不求值注解，产物那侧是求值的，于是凭空
        # 多出 3 个假 DIFF（实测：两份各自稳定却互相矛盾的实现，差的就是这一面）。
        cur = compile(io.open(src, encoding="utf-8").read(), str(src), "exec",
                      dont_inherit=True)
        (same if sig(cur) == sig(co) else other).add(rel)
    return same, other, present


def ledger_claims() -> list[tuple[str, str, list[str]]]:
    """台账里所有对"进没进产物"表过态的行：(ID, 声明类型, 点名文件)。"""
    rows = []
    for line in io.open(LEDGER, encoding="utf-8", newline="").read().split("\r\n"):
        m = _ROW.match(line)
        if not m:
            continue
        iss = m.group(1)
        status = [c.strip() for c in line.split("|")][-3]
        files = sorted(set(_PATH.findall(line)) | set(ROW_FILES.get(iss, [])))
        if "待进产物" in status:
            kind = "pending"
        elif "已在产物" in status or "已进产物" in status:
            kind = "in"
        elif "不打包" in status or "产物里没有它的字节" in status:
            kind = "notpackaged"
        else:
            continue
        rows.append((iss, kind, files))
    return rows


def audit() -> int:
    print("\n== 1. 自检：量具自己先证明有牙 ==")
    ok_cases = self_check()
    report("自检全过（行号无关 / 参数个数敏感 / docstring 敏感 / frozenset 顺序无关 / "
           "compile 的 future 继承必须钉住）", ok_cases)
    if not ok_cases:
        return failures

    print("\n== 2. 产物 ==")
    if not ONEFILE.is_file():
        skipped("产物字节核对", f"{ONEFILE.name} 不存在（未构建）⇒ 本判据今天没看任何东西")
        report(f"SKIP 计数必须被打印出来（{skips} 条）", skips > 0)
        return failures
    same, other, present = matching_sources(ONEFILE)
    report(f"PYZ 解出 {len(present)} 个包内模块，与当前源码同构 {len(same)}、"
           f"不同构 {len(other)}", len(same) >= 200,
           f"不同构清单：{sorted(other)[:6]}")

    print("\n== 3. 台账声明 vs 产物 ==")
    rows = ledger_claims()
    report(f"至少有一行在对『进没进产物』表态（受检 {len(rows)} 行）", bool(rows))
    bad_in, bad_pending = [], []
    for iss, kind, files in rows:
        if kind == "in":
            # 「已在产物 vX」说的是**当时**进过包 ⇒ 只能核存在性；拿"今天是否同构"
            # 去判它会把后来合法的新改动误判成假话（实测第一条红就是 ISS-149）。
            # 例外只认 `NOT_PACKAGED` 里逐条写明原因的文件（如导航页移除后的 manifest）。
            excused = set(NOT_PACKAGED.get(iss, ()))
            missing = [f for f in files if f not in present and f not in excused]
            if missing:
                bad_in.append(f"{iss}→{missing}")
        elif kind == "pending":
            already = [f for f in files if f in same]
            if already:
                bad_pending.append(f"{iss}→{already}")
    report(f"声称「已在产物」的行，点名文件确实出现在包里（"
           f"{len([r for r in rows if r[1] == 'in'])} 行）",
           not bad_in, "；".join(bad_in[:4]))
    # 例外必须真的是例外：清单里的文件若已进包，说明这条豁免过期了（否则会变成免检区）
    stale_exc = [f"{iss}→{f}" for iss, fs in NOT_PACKAGED.items()
                 for f in fs if f in present]
    report(f"`NOT_PACKAGED` 的 {sum(len(v) for v in NOT_PACKAGED.values())} 条例外"
           f"确实不在产物里（豁免不得过期）", not stale_exc, "；".join(stale_exc[:4]))
    report(f"声称「待进产物」的行，点名文件确实还没同构"
           f"（{len([r for r in rows if r[1] == 'pending'])} 行）",
           not bad_pending, "；".join(bad_pending[:4]))
    listed = {iss for iss, kind, _ in rows if kind == "pending"}
    report(f"「待进产物」只允许出现在显式清单里的行（清单 {sorted(PENDING_ALLOWED)}，"
           f"实见 {sorted(listed)}）", listed <= set(PENDING_ALLOWED),
           "多出来的行没登记进 PENDING_ALLOWED ⇒ 要么改文案要么先进清单")
    # 清单为空是**正常终态**（东西都进包了）而不是"判据空转"，所以两种情况分开说，
    # 别用一句"不为空转"把空清单糊过去 —— 那时真正的守卫是上面那条"只能出现在清单里"。
    if PENDING_ALLOWED:
        still = {k: fs for k, fs in PENDING_ALLOWED.items()
                 if not any(f in other for f in fs)}
        report(f"清单里登记的行今天确实还不同构（{len(PENDING_ALLOWED)} 项）",
               not still, f"其实已同构、请把『待进产物』改成『已在产物』：{sorted(still)}")
    else:
        report("清单为空 ⇒ 台账里不该有任何『待进产物』行（由上一条守着，不是空转）",
               not [r for r in rows if r[1] == "pending"],
               "有行声称待进产物却不在清单里" if [r for r in rows if r[1] == "pending"] else "")
    return failures


def self_check() -> bool:
    a = compile("def f(x):\n    return g(x)\n", "<p>", "exec")
    b = compile("\n\n\ndef f(x):\n\n    return g(x)\n", "<q>", "exec")
    c = compile("def f(x):\n    return g(x, self)\n", "<r>", "exec")
    d = compile("def f(x):\n    '''新文案'''\n    return g(x)\n", "<s>", "exec")
    s1 = compile("def f(x):\n    return x in {'a', 'b', 'c'}\n", "<t>", "exec")
    s2 = compile("def f(x):\n    return x in {'c', 'a', 'b'}\n", "<u>", "exec")
    # 第五格：`compile()` 默认**继承调用方 frame 的 future 标记**。本文件顶部有
    # `from __future__ import annotations`，不写 dont_inherit 就会把源码编成
    # "注解不求值"，而产物那侧是求值的 —— 凭空 3 个假 DIFF 就是这么来的。
    srcann = compile("def f(x: int) -> str:\n    return str(x)\n", "<inh>", "exec")
    pinned = compile("def f(x: int) -> str:\n    return str(x)\n", "<pin>", "exec",
                     dont_inherit=True)
    return (sig(a) == sig(b)) and (sig(a) != sig(c)) and (sig(a) != sig(d)) \
        and (sig(s1) == sig(s2)) and (sig(srcann) != sig(pinned))


# ---------------------------------------------------------------- 阳性对照
def positive_control() -> int:
    """把一行「已在产物」临时改成「待进产物」⇒ 必须被那条判据**点名**是假话。

    认的是那句红里的**编号**，不是失败计数 —— 只比"红没变多"会被任何一条不相干的
    常驻红替它作弊（同 `verify_ledger_consistency._audit_naming` 那条教训）。
    """
    import contextlib

    if not ONEFILE.is_file():
        print("  [SKIP] 阳性对照：产物不存在")
        return 0
    raw = LEDGER.read_bytes()
    text = raw.decode("utf-8")
    m = re.search(r"\*\*ISS-156\*\*.*?已在产物 v[\d.]+", text, re.S)
    if not m:
        report("阳性对照前提：ISS-156 行里有「已在产物」字样可改", False,
               "找不到 ⇒ 本对照是空转，请同步改写")
        return 1
    mutated = (text[:m.start()] + m.group(0).replace("已在产物", "待进产物（对照）", 1)
               + text[m.end():])
    try:
        LEDGER.write_bytes(mutated.encode("utf-8"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            audit()
        named = any(ln.startswith("  [FAIL]") and "ISS-156" in ln
                    for ln in buf.getvalue().splitlines())
        report("阳性对照：把「已在产物」改成「待进产物」必须被点名是假话", named,
               "" if named else "没点名 ⇒ 判据没真正接上台账声明")
    finally:
        LEDGER.write_bytes(raw)
        report("阳性对照：跑完已逐字节还原 ISSUES.md", LEDGER.read_bytes() == raw)
    return 0


def main() -> int:
    global checks, failures
    ap = argparse.ArgumentParser(description="台账『进产物』声明与产物字节的核对门禁")
    ap.add_argument("--positive", action="store_true", help="阳性对照（临时改台账后还原）")
    args = ap.parse_args()
    if args.positive:
        positive_control()
        checks, failures = 0, 0
        audit()
    else:
        audit()
    print(f"\nSUMMARY pass={checks - failures} fail={failures} skip={skips}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
