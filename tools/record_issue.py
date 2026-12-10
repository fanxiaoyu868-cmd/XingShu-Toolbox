# -*- coding: utf-8 -*-
r"""台账记账自动化（ISS-216）：一条命令追加 ISS 行并同步所有计数。

过去多轮靠手写临时脚本改 `ISSUES.md` / `STATUS.md`，出现过计数错位与 EOL 漂移。
本工具把「编号 → 追加 → 计数 → 校验」收成一步，全程**二进制写入**保持原文件行尾。

用法::

    "$PY" tools/record_issue.py --check
    "$PY" tools/record_issue.py --row '| **ISS-216** | P2 | ... | **fixed** | maintainer |'
    "$PY" tools/record_issue.py --row '...' --dry-run

`--row` 必须自带 `| **ISS-N** |` 前缀；工具从文件现算下一个编号并拒绝重复/跳号。
`--check` 只核对现有计数与真实行数是否一致，不写盘（可接进 CI）。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANCHOR = b"\r\n\r\n## \xe5\x90\x8e\xe7\xbb\xad\xe4\xbf\xae\xe5\xa4\x8d\xe6\x89\xb9\xe6\xac\xa1"
ROW_RE = re.compile(rb"^\| \*\*ISS-(\d+)\*\* \|", re.M)
ISS_ROW_RE = re.compile(rb"^\| \*\*ISS-\d+\*\* \|", re.M)
STATUS_RE = re.compile(
    r"当前实测 (\d+) 项 = P0×(\d+) / P1×(\d+) / P2×(\d+)，"
    r"fixed (\d+) / wontfix (\d+) / \*\*open (\d+)\*\*".encode("utf-8"))


def counts(issues: bytes) -> dict:
    rows = [l for l in issues.split(b"\r\n") if ISS_ROW_RE.match(l)]
    p0 = len(re.findall(rb"\| \*\*ISS-\d+\*\* \| P0 \|", issues))
    p1 = len(re.findall(rb"\| \*\*ISS-\d+\*\* \| P1 \|", issues))
    p2 = len(re.findall(rb"\| \*\*ISS-\d+\*\* \| P2 \|", issues))
    # 状态列有 6 种历史写法：`**fixed**` / `fixed（…）` / `fixed` /
    # `**fixed**（…）` / `**fixed（本轮）**` / `**wontfix**`。
    # 按「倒数第 3 个单元格去掉前导星号后的前缀」判定，不做精确匹配。
    fixed = wontfix = 0
    for line in rows:
        cells = [x.strip() for x in line.split(b"|")]
        state = (cells[-3] if len(cells) >= 3 else b"").lstrip(b"*")
        state = state.decode("utf-8", "replace")
        if state.startswith("fixed"):
            fixed += 1
        elif state.startswith("wontfix"):
            wontfix += 1
    return {"total": len(rows), "p0": p0, "p1": p1, "p2": p2,
            "fixed": fixed, "wontfix": wontfix,
            "open": len(rows) - fixed - wontfix}


def status_line(c: dict) -> bytes:
    return (f"当前实测 {c['total']} 项 = P0×{c['p0']} / P1×{c['p1']} / P2×{c['p2']}，"
            f"fixed {c['fixed']} / wontfix {c['wontfix']} / **open {c['open']}**").encode("utf-8")


def check(issues: bytes, status: bytes) -> tuple[bool, str]:
    c = counts(issues)
    m = STATUS_RE.search(status)
    if not m:
        return False, "STATUS.md 里找不到计数行"
    got = tuple(int(x) for x in m.groups())
    want = (c["total"], c["p0"], c["p1"], c["p2"],
            c["fixed"], c["wontfix"], c["open"])
    if got != want:
        return False, f"计数不一致：STATUS={got}，台账实算={want}"
    return True, f"计数一致 {want}"


def apply(row: str, issues: bytes, status: bytes) -> tuple[bytes, bytes, dict]:
    row_b = row.encode("utf-8")
    m = ROW_RE.match(row_b)
    if not m:
        raise SystemExit("--row 必须以 '| **ISS-N** |' 开头")
    new_id = int(m.group(1))
    existing = [int(x) for x in ROW_RE.findall(issues)]
    if new_id in existing:
        raise SystemExit(f"ISS-{new_id} 已存在，拒绝重复记账")
    if existing and new_id != max(existing) + 1:
        raise SystemExit(f"编号跳号：应为 ISS-{max(existing) + 1}，收到 ISS-{new_id}")
    if ANCHOR not in issues:
        raise SystemExit("ISSUES.md 里找不到追加锚点")
    issues_new = issues.replace(ANCHOR, b"\r\n" + row_b + ANCHOR, 1)
    c = counts(issues_new)
    old_status = STATUS_RE.search(status)
    if not old_status:
        raise SystemExit("STATUS.md 里找不到计数行")
    status_new = status.replace(old_status.group(0), status_line(c), 1)
    issues_new = _bump_headers(issues_new, c)
    return issues_new, status_new, c


def _bump_headers(issues: bytes, c: dict) -> bytes:
    out = re.sub(rb"(## \xe7\xbc\xba\xe9\x99\xb7\xe6\xb8\x85\xe5\x8d\x95\xef\xbc\x88)\d+",
                 lambda m: m.group(1) + str(c["total"]).encode(), issues, count=1)
    out = re.sub(rb"(### P2 \xe2\x80\x94\xe2\x80\x94 \xe4\xb8\x80\xe8\x88\xac\xef\xbc\x88)\d+",
                 lambda m: m.group(1) + str(c["p2"]).encode(), out, count=1)
    return out


def atomic(p: Path, data: bytes) -> None:
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


def main(root: Path, args) -> int:
    ip, sp = root / "ISSUES.md", root / "STATUS.md"
    issues, status = ip.read_bytes(), sp.read_bytes()
    if args.check:
        ok, msg = check(issues, status)
        print(("OK " if ok else "FAIL ") + msg)
        return 0 if ok else 1
    if not args.row:
        print("需要 --row 或 --check；用法见文件头。")
        return 2
    new_i, new_s, c = apply(args.row, issues, status)
    ok, msg = check(new_i, new_s)
    if not ok:
        raise SystemExit("写入后自校验失败，未落盘：" + msg)
    print(f"将追加 ISS 行；新计数 {c}；自校验 {msg}")
    if args.dry_run:
        print("--dry-run：未写盘")
        return 0
    atomic(ip, new_i)
    atomic(sp, new_s)
    print(f"已写入 {ip.name} / {sp.name}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--row", default="")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", default=str(REPO))
    sys.exit(main(Path(ap.parse_args().root), ap.parse_args()))
