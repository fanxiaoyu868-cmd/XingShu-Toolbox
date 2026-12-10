# -*- coding: utf-8 -*-
"""重新生成 `core/integrity.py` 的核心源码 SHA-256 摘要。

改动受保护核心文件后必须运行一次，否则 `tests/test_integrity.py` 的
「摘要与磁盘一致」判据会失败。

用法::

    python tools/gen_integrity.py             # 重新生成并写回
    python tools/gen_integrity.py --check     # 只比对，不写盘；不一致返回 1
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INTEGRITY = REPO / "core" / "integrity.py"
_PATTERN = re.compile(
    r"(EXPECTED_SOURCE_DIGESTS:\s*dict\[str,\s*str\]\s*=\s*\{)[^}]*(\})", re.S)


def protected_sources(src: str) -> tuple[str, ...]:
    for node in ast.parse(src).body:
        if (isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "PROTECTED_SOURCES"):
            return tuple(ast.literal_eval(node.value))
    raise SystemExit("core/integrity.py 里找不到 PROTECTED_SOURCES")


def current_digests(src: str) -> dict[str, str]:
    out = {}
    for rel in protected_sources(src):
        p = REPO / rel
        if not p.is_file():
            raise SystemExit(f"受保护文件不存在：{p}")
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="只比对，不写盘")
    args = ap.parse_args()

    raw = INTEGRITY.read_bytes()
    src = raw.decode("utf-8").replace("\r\n", "\n")
    digests = current_digests(src)
    body = "\n".join(f'    "{k}": "{v}",' for k, v in digests.items())
    updated, n = _PATTERN.subn(
        lambda m: m.group(1) + "\n" + body + "\n" + m.group(2), src, count=1)
    if n != 1:
        raise SystemExit("找不到 EXPECTED_SOURCE_DIGESTS 字典块，工具需同步更新")

    payload = updated.encode("utf-8")
    if args.check:
        if raw != payload:
            print("[!] 摘要或行尾已过期：请运行 python tools/gen_integrity.py")
            return 1
        print(f"[OK] 摘要一致（{len(digests)} 个受保护文件）")
        return 0
    if raw != payload:
        INTEGRITY.write_bytes(payload)
        print(f"[OK] 已更新 {len(digests)} 条摘要 -> {INTEGRITY}（LF）")
    else:
        print(f"[OK] 摘要未变（{len(digests)} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
