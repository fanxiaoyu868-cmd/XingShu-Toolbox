r"""门禁：禁止用**字符串匹配**判定成功/失败（ISS-058 的防复发面）。

为什么需要它：本项目已经三次栽在同一件事上——把"人看的文案"当成"程序看的结论"：
* nvdrs 的 `champion/panel` 曾只看中文错误串判断驱动是否拒绝（后改 `is_persisted()`）；
* `restore_all._noop()` 曾用 `_NOOP_HINTS` 中文子串决定一次恢复算不算失败
  （ISS-058：`未找到 backup.json` 这类真失败会被判成"无需恢复"⇒ 一键恢复报假成功）；
* `adapter_opt` / `qos_policy` 至今把失败编码成 `"ERR:..."` 字符串前缀再解析回来
  （已 allowlist 登记为债，见下）。

文案是给人看的，会改措辞、会本地化、会被上游拼上别的话；**用它承载结论，
就等于把正确性押在"没人改过这句话"上**。

三条规则（都只认"消息类"右操作数，避免误伤解析命令输出/文件名匹配这类合法字符串处理）：

* **R1** 中文字面量 `in` 一个名字含 `msg` 的表达式 —— 在人看的消息里搜关键词定成败。
* **R2** 模块级常量名以 `HINTS`/`KEYWORDS` 结尾且装着 ≥2 个中文字面量，
  又被用在 `... in msg ...` 的推导里 —— 正是 `_NOOP_HINTS` 的形状。
* **R3** 把结论塞进字符串前缀再解析回来（`X.startswith("ERR:")` / `state[4:]`）——
  同一族的反向写法。

allowlist 是**跑出来的**，不是手抄的；每条都要写理由。新增命中而不登记 ⇒ 失败。

    "$PY" tests/verify_no_string_success.py       # 单独跑
    "$PY" tests/run_all.py --quick                # 已入 SAFE 组

只读：只解析源码，不导入产品代码、不碰系统。
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("core", "modules", "tray")

#: 已登记的存量债务：`文件:行号锚点` -> 理由。**只许减不许增**（新增须先立项）。
ALLOW = {
    "modules/network/adapter_opt.py::R3": (
        "把失败编码成 'ERR:' 前缀再解析（`state[4:]`）。属 ISS-058 同族，"
        "改造要把 8 个返回点换成结构化结论，单独一轮做，不在门禁里顺手改。"),
    "modules/network/qos_policy.py::R3": (
        "同上，与 adapter_opt 共用那套 'ERR:' 约定。"),
    # 这两条是 ISS-058 修复**故意留下**的过渡兜底，不是漏网：`_noop()` 已改成字段优先，
    # 只有上游没给 `noop` 字段时才会走到这里，且必须 logger.warning 点名。
    # 收敛路径 = 给所有 restore() 补上 noop 字段，然后删掉这两行（届时本条应变成"过期"）。
    "modules/tweaks/restore_all.py::R2": (
        "过渡兜底：`_noop()` 字段优先，缺字段才用关键词猜，且告警点名（ISS-058）。"),
}

CJK = re.compile(r"[一-鿿]")
MSGISH = re.compile(r"\bmsg\b|\bmsgs?\b|get\(\s*[\"']msg", re.I)


def _src(node) -> str:
    try:
        return ast.get_source_segment("", node) or ""
    except Exception:  # noqa: BLE001
        return ""


def _dump(node) -> str:
    """节点的文本形态（不依赖源码片段，用于匹配 msg 这类标识符）。"""
    parts = []
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            parts.append(n.id)
        elif isinstance(n, ast.Attribute):
            parts.append(n.attr)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            parts.append(n.value)
    return " ".join(parts)


def _hint_names(tree) -> set[str]:
    """模块级 `*_HINTS` / `*_KEYWORDS` 且装着 ≥2 个中文字面量的常量名。"""
    out = set()
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        vals = node.value
        if not isinstance(vals, (ast.Tuple, ast.List)):
            continue
        cjk = [e for e in vals.elts
               if isinstance(e, ast.Constant) and isinstance(e.value, str) and CJK.search(e.value)]
        if len(cjk) < 2:
            continue
        for t in node.targets:
            if isinstance(t, ast.Name) and re.search(r"(HINTS|KEYWORDS)$", t.id):
                out.add(t.id)
    return out


def _comp_matches_msg_against_hints(node, hints: set[str]) -> bool:
    """推导式是否"拿关键词集合去和消息做 in 比较"。

    针对 `any(h in msg for h in _NOOP_HINTS)`：`_NOOP_HINTS` 出现在 `generators[*].iter`，
    `h in msg` 出现在 `elt` 或 `ifs` —— 两层分开，所以不能只看比较的操作数。
    """
    uses_hints = any(isinstance(g.iter, ast.Name) and g.iter.id in hints
                     for g in node.generators)
    if not uses_hints:
        return False
    bodies = [node.elt] if not isinstance(node, ast.DictComp) else [*[k for k, _ in node.items],
                                                                    *[v for _, v in node.items]]
    for g in node.generators:
        bodies.extend(g.ifs)
    for b in bodies:
        for sub in ast.walk(b):
            if not isinstance(sub, ast.Compare):
                continue
            if not any(isinstance(o, (ast.In, ast.NotIn)) for o in sub.ops):
                continue
            operands = [sub.left, *sub.comparators]
            # 一侧是推导变量（来自关键词集合），另一侧是消息类表达式
            if any(MSGISH.search(_dump(o)) for o in operands):
                return True
    return False


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    """返回 (行号, 规则, 代码片段)。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [(exc.lineno or 0, "PARSE", str(exc))]
    lines = text.splitlines()
    hints = _hint_names(tree)
    hits: list[tuple[int, str, str]] = []

    for node in ast.walk(tree):
        # ast.walk 会给出 Module 等无行号节点
        ln = getattr(node, "lineno", 0)
        snippet = lines[ln - 1].strip() if 0 < ln <= len(lines) else ""

        if isinstance(node, ast.Compare):
            ops = [type(o) for o in node.ops]
            if any(o in (ast.In, ast.NotIn) for o in ops):
                left, comps = node.left, node.comparators
                operands = [left, *comps]
                lits = [o for o in operands
                        if isinstance(o, ast.Constant) and isinstance(o.value, str)
                        and CJK.search(o.value)]
                others = [o for o in operands if o not in lits]
                # R1：中文字面量 与 消息类表达式 做 in 比较
                if lits and any(MSGISH.search(_dump(o)) for o in others):
                    hits.append((ln, "R1", snippet))
                    continue
                # R2：拿 *_HINTS 常量去 in 消息类表达式。
                # 注意 `any(h in msg for h in _NOOP_HINTS)` 里，常量挂在推导的 iter 上、
                # **不在比较的操作数里** —— 只看 operands 会漏（阳性对照就是这么抓出来的）。
                names = set()
                for o in operands:
                    names |= {n.id for n in ast.walk(o) if isinstance(n, ast.Name)}
                if names & hints and any(MSGISH.search(_dump(o)) for o in others):
                    hits.append((ln, "R2", snippet))

        # R3：解析自己写出去的前缀协议
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "startswith":
            for a in node.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) \
                        and re.match(r"^(ERR|ERROR|FAIL|OK)[:：]", a.value):
                    hits.append((ln, "R3", snippet))

        # R2 的第二种形状：关键词集合挂在推导式的 iter 上，
        # 而 `X in msg` 藏在 elt/ifs 里 —— 与比较操作数不同层，必须单独看。
        if hints and isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp,
                                       ast.DictComp)):
            if _comp_matches_msg_against_hints(node, hints):
                hits.append((ln, "R2", snippet))

    # 去重：同一行的多规则命中保留全部，但同一 (行,规则) 只记一次
    seen, uniq = set(), []
    for ln, rule, snip in hits:
        if (ln, rule) in seen:
            continue
        seen.add((ln, rule))
        uniq.append((ln, rule, snip))
    return uniq


def main() -> int:
    found: list[str] = []
    allow_seen: set[str] = set()
    total_files = 0
    for d in SCAN_DIRS:
        root = BASE / d
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [x for x in dirnames if x != "__pycache__"]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                p = Path(dirpath) / fn
                total_files += 1
                rel = str(p.relative_to(BASE)).replace("\\", "/")
                for ln, rule, snip in scan_file(p):
                    if rule == "PARSE":
                        found.append(f"{rel}:{ln} 无法解析：{snip}")
                        continue
                    key = f"{rel}::{rule}"
                    if key in ALLOW:
                        allow_seen.add(key)
                        continue
                    found.append(f"{key} @{rel}:{ln}  {snip[:90]}")

    print(f"扫描产品代码 {total_files} 个文件")
    stale = set(ALLOW) - allow_seen
    for s in sorted(stale):
        print(f"  [X] allowlist 过期（该写法已消失，请删掉这条）：{s}")
    if found:
        for f in found:
            print(f"  [X] {f}")
    ok = not found and not stale
    print(f"  [{'PASS' if ok else 'FAIL'}] 无新增「用字符串承载结论」的写法"
          f"（存量债务 {len(allow_seen)}/{len(ALLOW)} 条已登记）")

    # ---- 阳性对照：检查器必须认得这三种已知坏写法 ----
    print("== 阳性对照 ==")
    probe = (
        '_NOOP_HINTS = ("无需恢复", "未找到", "尚未应用")\n'
        'def _is_noop(msg):\n'
        '    return any(h in msg for h in _NOOP_HINTS)\n'
        'def _bad(r):\n'
        '    return "失败" in r["msg"]\n'
        'def _prefix(state):\n'
        '    return state.startswith("ERR:")\n'
    )
    tmp = BASE / "tests" / "_probe_no_string.py"
    tmp.write_text(probe, encoding="utf-8")
    try:
        rules = {r for _, r, _ in scan_file(tmp)}
    finally:
        tmp.unlink(missing_ok=True)
    probe_ok = {"R1", "R2", "R3"} <= rules
    print(f"  [{'PASS' if probe_ok else 'FAIL'}] 三种已知坏写法都被抓到：{sorted(rules)}")

    good = (
        'def _parse(out):\n'
        '    return [l for l in out.splitlines() if "Graphics" in l]\n'
        'def _pick(paths):\n'
        '    return next((p for p in paths if "K模型" in os.path.basename(p)), None)\n'
    )
    tmp2 = BASE / "tests" / "_probe_no_string2.py"
    tmp2.write_text(good, encoding="utf-8")
    try:
        false_pos = scan_file(tmp2)
    finally:
        tmp2.unlink(missing_ok=True)
    fp_ok = not false_pos
    print(f"  [{'PASS' if fp_ok else 'FAIL'}] 合法写法不误报（解析输出/文件名匹配）"
          + ("" if fp_ok else f"：{false_pos}"))

    return 0 if (ok and probe_ok and fp_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
