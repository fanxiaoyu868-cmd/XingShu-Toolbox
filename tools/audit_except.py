# -*- coding: utf-8 -*-
r"""宽 except 分类台账（ISS-214）：把「兜底」与「静默吞掉」分开。

只用 AST 静态分析，不导入任何业务模块、不建 QApplication、不写系统。
分类口径（按 handler.body 的直接证据，不猜注释）：

* ``logged``     —— 有 logger/warning/error 调用，或 ``Result.failure`` / ``reject`` / ``raise``
                    等显式留痕/结构化拒绝；
* ``structural`` —— 无留痕但有 ``return`` / ``continue`` / ``break``（控制流已表态）；
* ``silent``     —— body 只有 ``pass``（异常被完全吞掉，最需要复核）；
* ``other``      —— 以上都不匹配（通常是赋默认值后继续）。

用法::

    "$PY" tools/audit_except.py            # 打印台账
    "$PY" tools/audit_except.py --json     # 机器可读
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROOTS = (REPO / "core", REPO / "modules")

_LOG_NAMES = {"warning", "error", "exception", "critical", "info", "debug"}
_TRACE_NAMES = {"failure", "reject", "log_change", "warn", "report"}


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def classify(handler: ast.ExceptHandler) -> str:
    calls: list[str] = []
    has_pass = False
    has_raise = False
    has_flow = False
    for stmt in handler.body:
        if isinstance(stmt, ast.Pass):
            has_pass = True
        if isinstance(stmt, (ast.Return, ast.Continue, ast.Break)):
            has_flow = True
        for node in ast.walk(stmt):
            if isinstance(node, ast.Raise):
                has_raise = True
            if isinstance(node, ast.Call):
                calls.append(_call_name(node))
    if has_raise or any(c in _LOG_NAMES or c in _TRACE_NAMES for c in calls):
        return "logged"
    if has_flow:
        return "structural"
    if has_pass and len(handler.body) == 1:
        return "silent"
    return "other"


def audit() -> dict:
    buckets: dict[str, list[str]] = {
        k: [] for k in ("logged", "structural", "silent", "other")}
    by_type: dict[str, int] = {}
    total = 0
    for root in ROOTS:
        for p in sorted(root.rglob("*.py")):
            if "__pycache__" in str(p):
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except (OSError, SyntaxError):
                continue
            rel = str(p.relative_to(REPO)).replace("\\", "/")
            for node in ast.walk(tree):
                if not isinstance(node, ast.ExceptHandler):
                    continue
                total += 1
                typ = "Exception" if isinstance(node.type, ast.Name) else (
                    "bare" if node.type is None else ast.unparse(node.type))
                by_type[typ] = by_type.get(typ, 0) + 1
                buckets[classify(node)].append(f"{rel}:{node.lineno} ({typ})")
    return {"total": total, "by_type": by_type,
            "buckets": {k: sorted(v) for k, v in buckets.items()}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    r = audit()
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    print(f"except handler 总数: {r['total']}")
    print("按捕获类型:", ", ".join(f"{k}={v}" for k, v in sorted(r["by_type"].items())))
    for k, items in r["buckets"].items():
        print(f"  {k:<12} {len(items)}")
    silent = r["buckets"]["silent"]
    print(f"\n静默吞异常清单（{len(silent)} 处，需人工复核，按设计不改产品行为）:")
    for item in silent:
        print("  " + item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
