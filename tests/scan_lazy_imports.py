# -*- coding: utf-8 -*-
"""四期 P4 前置盘点：全产品源码的函数内懒导入 vs 打包覆盖宇宙（一次性工具）。"""
from __future__ import annotations

import ast
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(BASE)
sys.path.insert(0, REPO)
sys.path.insert(0, BASE)
os.environ.setdefault("CHUDONG_DATA_DIR", os.path.join(REPO, "_sandbox_data"))

import verify_cli_imports_packaged as V  # noqa: E402

universe = V.covered_universe()


def lazy_imports(tree, pkg_prefix):
    """函数/类体内的 chudong_toolbox 导入（相对导入按包路径归一化）。

    三种形态：``import chudong_toolbox.x``（绝对 Import）；
    ``from chudong_toolbox.x import y``（level=0）；``from ..x import y``（level>=1 相对）。
    """
    top = {n.lineno for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))}
    out = set()
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Import, ast.ImportFrom)) or n.lineno in top:
            continue
        if isinstance(n, ast.Import):
            mods = [a.name for a in n.names]
        elif n.level == 0:
            mods = [n.module or ""]
        else:
            parts = pkg_prefix.split(".")
            root_parts = parts[: len(parts) - (n.level - 1)] if n.level > 1 else parts
            root = "chudong_toolbox." + ".".join(root_parts)
            mods = [root if not n.module else root + "." + n.module]
        for m in mods:
            if m.startswith("chudong_toolbox"):
                out.add(m)
    return out


def main():
    gaps = []
    total = 0
    by_target = {}
    for dirpath, _dirs, files in os.walk(os.path.join(REPO, "modules")):
        if "__pycache__" in dirpath:
            continue
        rel = os.path.relpath(dirpath, REPO)
        # ⚠ 不带 chudong_toolbox. 前缀：level 归一化在相对路径上数层，
        # 带前缀会把根拼成 chudong_toolbox.chudong_toolbox.*（第一版红在这）。
        pkg_prefix = rel.replace(os.sep, ".")
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            tree = ast.parse(open(path, encoding="utf-8").read())
            for m in sorted(lazy_imports(tree, pkg_prefix)):
                if not m.startswith("chudong_toolbox.modules"):
                    continue
                total += 1
                by_target[m] = by_target.get(m, 0) + 1
                if not V.is_covered(m, universe):
                    gaps.append((path, m))
    print(f"modules 内函数懒导入（目标=modules.*）：{total} 处，去重 {len(by_target)} 个目标")
    print(f"覆盖宇宙外：{len(gaps)} 处")
    for path, m in sorted(set(gaps)):
        print(f"  ✗ {path} → {m}")
    print("—— 目标清单 ——")
    for m in sorted(by_target):
        print(f"  {by_target[m]:3d}  {m}")


if __name__ == "__main__":
    main()
