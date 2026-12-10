# -*- coding: utf-8 -*-
r"""判据普查（ISS-218）：客观统计 verify 脚本，不修改任何判据。

战略复盘提出「判据从加法转减法」，但减之前必须先分类——本工具只出统计：
规模、是否带变异反证、被哪些 run_all 分组收录、引用了哪些历史 ISS。
"可合并"属于语义判断，工具不猜，留给报告人工确认。

用法::

    "$PY" tools/audit_gates.py
    "$PY" tools/audit_gates.py --json
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"
RUNNER = TESTS / "run_all.py"

MUTATION_WORDS = ("变异反证", "阳性对照", "mutant", "反向锁", "自证")
ISS_RE = re.compile(r"ISS-(\d+)")


def _runner_groups() -> dict[str, set[str]]:
    """从 run_all.py 的源码里捞脚本名 -> 收录分组（不导入,避免副作用）。"""
    src = RUNNER.read_text(encoding="utf-8")
    out: dict[str, set[str]] = {}
    for group in ("SAFE_VERIFIES", "LIVE_SCRIPTS",
                  "STATE_CHANGING_SCRIPTS", "MANUAL_VERIFIES"):
        # SAFE_VERIFIES 用 []，LIVE/STATE 组用 ()，两种都要认。
        m = re.search(rf"{group}\s*=\s*[\(\[](.*?)[\)\]]", src, re.S)
        if not m:
            continue
        for name in re.findall(r"[\"']([\w.-]+\.py)[\"']", m.group(1)):
            out.setdefault(name, set()).add(group)
    return out


def _one(path: Path, groups: dict[str, set[str]]) -> dict:
    text = path.read_text(encoding="utf-8")
    lines = len(text.splitlines())
    tree = ast.parse(text)
    checks = sum(1 for n in ast.walk(tree)
                 if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "check")
    mutation = [w for w in MUTATION_WORDS if w in text]
    iss = sorted({int(x) for x in ISS_RE.findall(text)})
    has_cli = any(isinstance(n, ast.Call)
                  and getattr(n.func, "attr", "") in ("add_argument",)
                  for n in ast.walk(tree))
    grp = sorted(groups.get(path.name, set()))
    return {"name": path.name, "lines": lines, "checks": checks,
            "mutation": bool(mutation), "mutation_words": mutation,
            "iss": iss, "cli": has_cli, "groups": grp,
            "tracked": bool(grp)}


def audit() -> dict:
    groups = _runner_groups()
    rows = [_one(p, groups) for p in sorted(TESTS.glob("verify_*.py"))]
    tracked = [r for r in rows if r["tracked"]]
    untracked = [r for r in rows if not r["tracked"]]
    with_mutation = [r for r in tracked if r["mutation"]]
    return {
        "total": len(rows),
        "total_lines": sum(r["lines"] for r in rows),
        "tracked": len(tracked),
        "tracked_lines": sum(r["lines"] for r in tracked),
        "untracked": [r["name"] for r in untracked],
        "manual_only": [r["name"] for r in rows
                        if "MANUAL_VERIFIES" in r["groups"]],
        "tracked_with_mutation": len(with_mutation),
        "tracked_without_mutation": [r["name"] for r in tracked
                                     if not r["mutation"]],
        "top_by_lines": [{"name": r["name"], "lines": r["lines"],
                          "checks": r["checks"], "mutation": r["mutation"]}
                         for r in sorted(tracked, key=lambda x: -x["lines"])[:12]],
        "historical_iss": sorted({i for r in rows for i in r["iss"]}),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    r = audit()
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    print(f"verify 脚本: {r['total']} 个 / {r['total_lines']} 行")
    print(f"run_all 收录: {r['tracked']} 个 / {r['tracked_lines']} 行")
    print(f"带变异反证/阳性对照: {r['tracked_with_mutation']}/{r['tracked']}")
    print(f"\n仅手动（有意排除，非死码）: {', '.join(r['manual_only']) or '无'}")
    print(f"未分类（现场枚举但 runner 没管）: {', '.join(r['untracked']) or '无'}")
    print(f"\n无变异反证的已收录脚本（{len(r['tracked_without_mutation'])} 个）:")
    for name in r["tracked_without_mutation"]:
        print("  - " + name)
    print("\n体量前 12:")
    for row in r["top_by_lines"]:
        print(f"  {row['lines']:>5} 行 / {row['checks']:>3} 判据 "
              f"变异={'有' if row['mutation'] else '无'}  {row['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
