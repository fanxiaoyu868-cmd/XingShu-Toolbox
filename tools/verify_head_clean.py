"""提交后门禁：在**不依赖工作树**的前提下验证 HEAD。

为什么需要它（本仓库两次真实事故同型）：`490de1e`（Qoder）在 `core/framework/__init__.py`
里 import 了 `.write_txn`，但该文件从未 `git add` —— `git commit --only <目录>` 不会带
未跟踪文件，于是**那一笔单独检出即 ModuleNotFoundError、整套测试在 import 阶段全红**，
而在工作树里跑却一切正常（因为文件躺在磁盘上）。另一处历史提交同型：卷进了
当时还不存在的符号。工作树永远掩盖这类断裂，只有干净解包能量出来。

做法：`git archive HEAD` 解到临时目录（目录名必须保持 `chudong_toolbox`，其父目录进
`sys.path`，否则 `import chudong_toolbox` 不成立）→ 在那里跑单测 → 另外检查工作树里
是否残留本次已提交内容所引用、却未跟踪的文件。

    "$PY" tools/verify_head_clean.py            # 全量单测
    "$PY" tools/verify_head_clean.py --quick    # 只 import 冒烟（快）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]          # chudong_toolbox/
PKG = "chudong_toolbox"                             # 归档解包用标准包名 chudong_toolbox
failures = 0


def check(name: str, ok: bool, extra: str = "") -> None:
    global failures
    if not ok:
        failures += 1
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def main() -> int:
    ap = argparse.ArgumentParser(description="验证 HEAD 自身可跑，不依赖工作树")
    ap.add_argument("--quick", action="store_true", help="只做 import 冒烟")
    args = ap.parse_args()

    def git(*a: str) -> str:
        r = subprocess.run(("git", *a), cwd=str(REPO), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        return r.stdout

    head = git("rev-parse", "--short", "HEAD").strip()
    print(f"HEAD={head}")

    staging = git("status --porcelain").splitlines()
    untracked_ref = [l for l in staging if l.startswith("??") and "framework" in l]
    check("无 framework 相关未跟踪文件残留", not untracked_ref,
          "；".join(l[3:40] for l in untracked_ref[:3]))

    tmp = Path(tempfile.mkdtemp(prefix="jin-headchk-"))
    try:
        dest = tmp / PKG
        dest.mkdir(parents=True)
        with open(dest / "x.tar", "wb") as fh:
            subprocess.run(("git", "archive", "HEAD"), cwd=str(REPO),
                           stdout=fh, check=True)
        subprocess.run(("tar", "-xf", "x.tar"), cwd=str(dest), check=True)
        (dest / "x.tar").unlink()

        py = str(Path(sys.executable))
        probe = (
            "import sys, importlib;"
            "importlib.import_module('chudong_toolbox.core.framework');"
            "print('import-ok')"
        )
        if args.quick:
            r = subprocess.run([py, "-c", probe], cwd=str(tmp), capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
            check("HEAD 可干净导入 framework", r.returncode == 0 and "import-ok" in r.stdout,
                  (r.stderr or "").strip().splitlines()[-1:] and r.stderr.strip().splitlines()[-1][:160] or "")
        else:
            # 关键：cwd 是 tmp（不是 chudong_toolbox 内部），这样 sys.path 才有包父目录
            env = os.environ.copy()
            env["PYTHONPATH"] = str(tmp)
            r = subprocess.run(
                [py, "-m", "unittest", "discover", "-s", f"{PKG}/tests", "-p", "test_*.py"],
                cwd=str(tmp), capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env,
            )
            tail = (r.stdout + r.stderr).strip().splitlines()
            summary = next((l for l in reversed(tail) if l.startswith(("OK", "FAILED"))), "")
            check("HEAD 干净解包跑通全量单测", r.returncode == 0, summary)
            if r.returncode != 0:
                for line in tail[-6:]:
                    print("    |", line)
        return 1 if failures else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
