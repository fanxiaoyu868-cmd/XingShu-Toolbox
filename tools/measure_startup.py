# -*- coding: utf-8 -*-
r"""启动耗时基线（ISS-214）：先测量，再决定要不要拆长文件。

三类冷启动，每类独立子进程，取中位数 / 最小 / 最大：

* ``cli``      —— 无头 CLI ``--version``（不建 QApplication）
* ``doctor``   —— ``--doctor``（完整性 + journal 汇总）
* ``gui``      —— offscreen 下构造 ``QApplication`` 与 ``MainWindow``（不进事件循环）

GUI 子进程用 ``os._exit(0)`` 收尾，绕开 Qt 拆除阶段已知的 0xC0000409 间歇崩溃
（ISS-151 同族），它影响的是退出而非构建耗时。全程不写系统设置。
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

_GUI_PROBE = r'''
import os, sys, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
t0 = time.perf_counter()
from PySide6.QtWidgets import QApplication
app = QApplication([])
t1 = time.perf_counter()
from chudong_toolbox.core.app import MainWindow
w = MainWindow()
w.show()
t2 = time.perf_counter()
print(f"{t1-t0:.6f} {t2-t1:.6f}", flush=True)
os._exit(0)
'''


def _timed(cmd: list[str], rounds: int, cwd: Path) -> dict:
    samples: list[float] = []
    extra: list[float] = []
    failures = 0
    for _ in range(rounds):
        t0 = time.perf_counter()
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        dt = time.perf_counter() - t0
        if r.returncode != 0:
            failures += 1
            continue
        samples.append(dt)
        parts = (r.stdout or "").strip().split()
        if len(parts) == 2:
            try:
                extra.append(float(parts[1]))
            except ValueError:
                pass
    out = {"rounds": rounds, "failures": failures,
           "median_s": round(statistics.median(samples), 4) if samples else None,
           "min_s": round(min(samples), 4) if samples else None,
           "max_s": round(max(samples), 4) if samples else None}
    if extra:
        out["gui_construct_s_median"] = round(statistics.median(extra), 4)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = REPO.parent
    result = {
        "cli": _timed([PY, "-m", "chudong_toolbox.main", "--version"],
                      args.rounds, root),
        "doctor": _timed([PY, "-m", "chudong_toolbox.main", "--doctor", "--json"],
                         args.rounds, root),
        "gui": _timed([PY, "-c", _GUI_PROBE], min(args.rounds, 3), root),
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print("启动耗时基线（秒，独立子进程冷启动）")
    for name, r in result.items():
        print(f"  {name:<8} median={r['median_s']} "
              f"min={r['min_s']} max={r['max_s']} failures={r['failures']}")
        if "gui_construct_s_median" in r:
            print(f"           其中 MainWindow 构造 median={r['gui_construct_s_median']}")
    print("注意：这是本机单次采样基线，不作为回归阈值；无瓶颈证据前不改性能代码。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
