r"""端到端回归：跑单测**不得**往真实用户数据目录写任何东西（ISS-038）。

`TestUserDataIsolated` 只验"各模块 import 期解析出的路径落在沙箱内"；本脚本验
的是更强的事实——**真实目录在两轮单测前后逐字节不变**。两者互补：前者拦"忘了
加 `_env_guard`"，后者连"绕开 LOCALAPPDATA 直接用绝对路径写玩家目录"这种新写法
也拦得住。

做法：对**真实**用户数据目录做 sha256 快照 → 以子进程逐个跑 `tests/test_*.py`
（**现场枚举，不写死清单**；一个都不许漏出射程）→ 再快照一次 → 比对。

    "$PY" tests/verify_tests_isolated.py          # 单独跑
    "$PY" tests/run_all.py --quick                # 已入 SAFE 组

⚠ **不能读 `LOCALAPPDATA`**：本脚本也会被 `run_all.py --quick` 以子进程启动，而
`run_all` 会在**自己进程内**先跑一遍单测 —— `_env_guard` 改写过的是它进程里的
`LOCALAPPDATA`。这里若信那个变量，量到的就是测试沙箱自己（沙箱 → 沙箱，恒 PASS）。
故真实目录一律由 `USERPROFILE`（`_env_guard` 不碰它）推出。

零系统写入：只读用户目录 + 写自己的临时快照，不改任何注册表/文件。
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent          # chudong_toolbox/
SANDBOX_MARK = "jin-unittest-sandbox-"


def _real_data_dir() -> Path:
    """由 `USERPROFILE` 推真实数据目录，绝不采信可能已被改写的 LOCALAPPDATA。"""
    d = Path(os.path.expanduser("~")) / "AppData" / "Local" / "烬工具箱"
    if SANDBOX_MARK in str(d).lower():
        raise RuntimeError(f"USERPROFILE 也指向测试沙箱，无法判定真实目录: {d}")
    return d


DATA_DIR = _real_data_dir()


def _suites() -> tuple[str, ...]:
    """射程 = **现场枚举的每一个** `tests/test_*.py`。

    旧版写死两个文件（`test_unit` + `test_highrisk`），而本脚本的宣称是"跑单测
    不得往真实用户数据目录写任何东西" —— 那是一条**全称**命题，用 2/21 的样本去证
    就是给自己发免检牌（ISS-096）。今天新增的测试文件尤其危险：它们里就有
    真构造 `MainWindow` / 面板的（`test_exit_chain`、`test_sched_panel_tracked`），
    恰恰是最可能越界写的那类，却完全不在射程内。
    """
    return tuple(f"tests/{p.name}" for p in sorted((BASE / "tests").glob("test_*.py")))


SUITES = _suites()

failures = 0
checks = 0

#: ISS-151 登记的已知 fast-fail：**具名 + 具 rc 值**的双要素台账。
#: 为什么不是"rc≠0 一律豁免"：那等于把退出码判据整条作废（恒真免检，
#: ISS-089 一族的教训）。新形状（新文件、新 rc 值）进不来这个桶。
#: ⚠ 键的**形状**必须由 `suite_key()` 定义，不能手写猜：`SUITES` 交出来的是
#: `tests/test_exit_chain.py`，而这一版原来登记的是裸文件名 `test_exit_chain.py`，
#: 于是实跑路径上 `.get(rel)` 永远落空 —— 真 flake 照样判 `fail`，桶是死的，
#: 而 11 条单测喂的是裸文件名所以全绿（2026-10-18 接手复核时发现，见 ISS-151 行）。
KNOWN_FASTFAIL = {
    "test_exit_chain.py": 0xC0000409,   # 3221226505：STATUS_FAIL_FAST_EXCEPTION
}


def suite_key(rel: str) -> str:
    """登记册与扫描面**共用的同一个**归一化：`tests/x.py` 与 `x.py` 都归到裸文件名。

    归一化必须只有一份：分两处各写一遍，迟早一处认路径、一处认裸名，
    而那副样子读起来跟"没登记过任何文件"一模一样（ISS-042 那一族）。
    """
    return rel.replace("\\", "/").rsplit("/", 1)[-1]

#: 本局观察到的 flake（rel -> rc），供汇总显式计数。
flake_hits: dict[str, int] = {}


def classify_exit(rel: str, rc: int, last_line: str) -> tuple[str, str]:
    """子进程退出形态分类 ⇒ (verdict, detail)。

    * ``ok``：rc=0；
    * ``flake``：**这个文件自己**登记的 rc 值命中**且** unittest 末行是 ``OK``
      （断言全过、进程在 Qt 拆除阶段崩，ISS-151 实测形状）——
      仍算**失败**（信字节不信叙述），但红得可读：下一棒不用从头 A/B；
    * ``fail``：其余一切 rc≠0。

    ⚠ `rel` 是**必须参与匹配**的，不是只用来打印：这一版接手时它被写成
    "遍历登记册、只比 rc 值"，于是**任何**文件以 0xC0000409 退出且末行 OK
    都会被判成已知 flake，并且**冒名**报成 `test_exit_chain.py`
    —— 与它自己 docstring 里那句"新文件进不了这个桶"正好相反。
    双要素台账的意思就是两个要素都要比（2026-10-18 复核时发现，见 ISS-151 行）。
    ⚠ 名字这一半要在 `suite_key()` **之后**比：登记册按裸文件名记账，而扫描面
    交出来的是 `tests/x.py`；不归一化就是「比了个永远不相等的键」，判据看着严格、
    实际一条也进不来（接手时就是这个形状，11 条单测全绿而实跑路径是死的）。

    抽成纯函数只为可单测：flake 复现率不支持稳定观察（ISS-151：3/5），
    判定逻辑必须能在测试里直接钉。
    """
    if rc == 0:
        return "ok", ""
    want_rc = KNOWN_FASTFAIL.get(suite_key(rel))
    if want_rc is not None and rc == want_rc and last_line.strip() == "OK":
        return "flake", (f"已知 fast-fail（ISS-151 登记：{rel} rc=0x{rc:08X}）——"
                         f"断言全过但进程在 Qt 拆除阶段崩；仍按失败计"
                         f"（信字节不信叙述），红在此行为可读")
    return "fail", ""


def tally_exit(rel: str, rc: int, last_line: str,
               hits: dict) -> tuple[bool, str]:
    """把一次子进程退出**记进账**：返回（算不算通过，打印用的补充信息），命中 flake 时递增 hits。

    为什么这段不能留在 `main()` 里：「flake 仍然算失败」正是 ISS-151 拍板的那个决定，
    而它一旦只写在 `main()` 就没有任何测试经过 —— 把 `ok = verdict == "ok"` 改成
    `ok = verdict != "fail"` 会让豁免桶悄悄变成放行桶，全套测试照样绿
    （本仓"声明了但没接到执行路径上"那一族）。所以决定本身放进可单测的函数。
    """
    verdict, detail = classify_exit(rel, rc, last_line)
    if verdict == "flake":
        key = suite_key(rel)
        hits[key] = hits.get(key, 0) + 1
    return verdict == "ok", (f"rc={rc} 末行={last_line}"
                             + (f"；{detail}" if detail else ""))


def check(name: str, ok: bool, extra: str = "") -> None:
    global failures, checks
    checks += 1
    if not ok:
        failures += 1
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def snapshot() -> dict[str, tuple[int, str]]:
    """真实数据目录整目录指纹（相对路径 -> (字节数, sha256 前 12 位)）。"""
    out: dict[str, tuple[int, str]] = {}
    if not DATA_DIR.is_dir():
        return out
    for p in DATA_DIR.rglob("*"):
        if not p.is_file():
            continue
        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
        except OSError:
            digest = "UNREADABLE"          # 被占用也要能比对出"变了没有"
        out[str(p.relative_to(DATA_DIR))] = (p.stat().st_size, digest)
    return out


def main() -> int:
    # 目录不存在不算失败：全新机器上应用还没跑过就是空的。此时 before 快照为 {}，
    # 而单测若真越界会让 after 出现文件 —— 检出能力不受影响。
    print(f"真实数据目录: {DATA_DIR}"
          f"{'' if DATA_DIR.is_dir() else '（不存在，按空集对照）'}")

    before = snapshot()
    print(f"射程：现场枚举到 {len(SUITES)} 个 tests/test_*.py（分母可见，别拿样本当全称）")

    def _run_suite(rel: str) -> tuple[str, int, str]:
        r = subprocess.run([sys.executable, str(BASE / rel)],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=str(BASE))
        tail = (r.stdout + r.stderr).strip().splitlines()
        last = tail[-1] if tail else "(无输出)"
        return rel, r.returncode, last

    # 涉及工作区锁/门禁戳的测试串行执行，其余只写各自沙箱的测试并发执行
    serial_names = {"test_ai_lock.py", "test_gate_stamp.py"}
    par_suites = [rel for rel in SUITES if suite_key(rel) not in serial_names]
    seq_suites = [rel for rel in SUITES if suite_key(rel) in serial_names]
    suite_results: dict[str, tuple[int, str]] = {}
    if par_suites:
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(4, len(par_suites))
        ) as pool:
            for rel, rc, last in pool.map(_run_suite, par_suites):
                suite_results[rel] = (rc, last)
    for rel in seq_suites:
        _, rc, last = _run_suite(rel)
        suite_results[rel] = (rc, last)

    for rel in SUITES:
        rc, last = suite_results[rel]
        # `extra` 必须带 rc：判据是**退出码**，而 unittest 末行可能写着 "OK" 却 rc≠0
        # （已知 flaky `test_exit_chain.py` 就是这个形状）。只打末行的话，红的那一行
        # 会长成 `[FAIL] xxx 通过 — OK` —— 看着像门禁误判，实际是门禁判对了没说清。
        ok, extra = tally_exit(rel, rc, last, flake_hits)
        check(f"{rel} 通过", ok, extra)
    after = snapshot()

    changed = [k for k in sorted(set(before) | set(after))
               if before.get(k) != after.get(k)]
    check(f"单测前后真实目录逐字节不变（{len(before)} 项）", not changed,
          "" if not changed else
          "被改动: " + "；".join(f"{k} {before.get(k)} -> {after.get(k)}"
                                 for k in changed[:5]))
    # ISS-151 出路的落地形状：flake **显式计数 + 汇总可见**，且**仍然算失败**
    # （exit 码不变）。红的原因从此可读，下一棒不用从头做 A/B。
    if flake_hits:
        print("已知 fast-fail（ISS-151 登记，本局命中）："
              + "；".join(f"{rel} ×{n}" for rel, n in sorted(flake_hits.items()))
              + " —— 断言全过、进程在 Qt 拆除阶段崩；按「信字节不信叙述」仍计失败")
    else:
        print("本局无已知 fast-fail")
    # 反向锁：登记项若已连续不再崩（根因被修），提醒清理登记——防登记变石化。
    # 两边都必须过 `suite_key()`：登记册是裸文件名，`SUITES` 是 `tests/x.py`，
    # 不归一化这个条件恒假 ⇒ 提醒行永远打不出来（接手时就是这个形状，
    # 而它看起来与"登记项本局没崩"完全一样）。
    in_range = {suite_key(s) for s in SUITES}
    for rel in KNOWN_FASTFAIL:
        if rel not in flake_hits and rel in in_range:
            print(f"提醒：{rel} 本局未再 fast-fail —— 若已稳定，请复核 ISS-151 是否可清理登记")
    # 登记册自证：登记的每个文件必须真在射程里，否则那条登记是死的（同 ISS-133
    # "放行清单里的名字已不存在"那一族 —— 名单自己也要被检查）。
    stale = [rel for rel in KNOWN_FASTFAIL if rel not in in_range]
    check(f"登记的已知 fast-fail 全部落在射程内（{len(KNOWN_FASTFAIL)} 项）", not stale,
          "；".join(stale) + " —— 该文件已不在射程（改名/删除？），请把登记清掉")
    print(f"SUMMARY pass={checks - failures} fail={failures} flake={sum(flake_hits.values())}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
