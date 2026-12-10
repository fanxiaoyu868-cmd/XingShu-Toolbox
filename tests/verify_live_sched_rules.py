# -*- coding: utf-8 -*-
"""规则引擎的 LIVE 端到端验证：真起轮询线程、真改**三个**子进程、真拒一次 pid 复用。

补的是 `docs/DELIVERY_v1.2.73.md` §6 自己声明的缺口：`enforce.py` 的 5 秒 tick 此前
**只有 mock 级证据**（所有单测都打桩 `engine.apply`）。「规则命中真进程」这件事
由两半拼起来不等于它成立，所以这里把中间那段真的跑一遍。

本次（10-05 下午）把它从「1 条规则 × 1 个进程」扩成 **2 条规则 × 2 个进程 + 1 个对照进程**，
并加了一段**用真 Win32 时间演的 ISS-090 拒绝**（§6 剩下的另一半空白）。

边界（重要，别改坏）
--------------------
* 只作用于本脚本**自己拉起**的子进程。规则是**按进程名**匹配的，
  所以探针用「复制成唯一名字」的 exe（`jinprobe_<tag>_<pid>.exe`），而不是 `python.exe`——
  后者会把本机所有 python 进程都算进射程，那是不可接受的误伤面。
  脚本会**逐个探针数同名进程数**，不等于 1 就直接拒绝往下跑。
* 现场对照有三层：① C 什么都不建 ⇒ 必须一直没被动过（否则「A/B 变了」可能只是环境里
  有东西在动亲和性）；② A、B 用**两个不同的掩码** ⇒ 证明是按规则分派而不是广播；
  ③ 两个掩码必须真的不相等，否则 A 与 B 的断言只是同一件事说两遍 —— 这一点脚本自己检查，
  相等就直接退出而不是给个绿。
* **陈旧判定拿真进程时间测**：把 A 的快照 `start` 改成一个假值再叫 `restore_live()`，
  真的 `GetProcessTimes` 必然对不上 ⇒ 它必须拒绝动 A，而 B 照常恢复；
  再把 `start` 修回真实值，同一个 A 立刻可恢复 —— 这一对**正反**才说明拒绝的原因是时间，
  而不是别的什么。单测里这段只能靠桩演，这里第一次拿真系统验。
* 三份落盘（预设 / 改动前快照 / 变更审计）全部指到临时目录，
  **绝不写玩家真实的 `%LOCALAPPDATA%\\烬工具箱\\`**
  （ISS-038/039 那一族：verify 子进程拿到的是真实 LOCALAPPDATA，不是测试沙箱）。
* 计数代理只是"看着真 apply 被调了几次"，替换的是包装函数、执行仍是真的 `engine.apply`，
  所以去重这条判据不是自证。

用法::

    PY="python"
    "$PY" tests/verify_live_sched_rules.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_live_sched_rules.py", "真实把调度规则下发到本机进程")

BASE = Path(__file__).resolve().parents[2]     # chudong_toolbox 是包，父目录进 sys.path
sys.path.insert(0, str(BASE))

from chudong_toolbox.modules.audit import engine as audit_engine      # noqa: E402
from chudong_toolbox.modules.sched import engine as sched             # noqa: E402
from chudong_toolbox.modules.sched import enforce, presets            # noqa: E402

checks = 0
failures = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global checks, failures
    checks += 1
    if not cond:
        failures += 1
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def spawn_probe(tmp: Path, tag: str):
    """复制一个自给自足的系统 exe 成唯一名字，跑 `ping -n 300` 让它活着。"""
    exe = tmp / f"jinprobe_{tag}_{os.getpid()}.exe"
    shutil.copy2(Path(os.environ["WINDIR"]) / "System32" / "ping.exe", exe)
    proc = subprocess.Popen([str(exe), "-n", "300", "127.0.0.1"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return exe, proc


def wait_for(predicate, timeout_s: float, step_s: float = 0.5) -> float:
    """轮询到条件成立，返回耗时秒数；超时返回 -1。"""
    start = time.monotonic()
    while time.monotonic() - start < timeout_s:
        if predicate():
            return time.monotonic() - start
        time.sleep(step_s)
    return -1.0


def mask_of(logicals) -> int:
    m = 0
    for n in logicals:
        m |= 1 << n
    return m


def read_aff(pid: int):
    return sched.read_state(pid).get("affinity")


def state_on_disk() -> dict:
    return json.loads(Path(sched._STATE_PATH).read_text(encoding="utf-8"))


def rewrite_snapshot(pid: int, **fields) -> None:
    """直接改盘上那份改动前快照 —— 测的就是「快照与真进程不符」这一族。"""
    path = Path(sched._STATE_PATH)
    data = json.loads(path.read_text(encoding="utf-8"))
    data[str(pid)].update(fields)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="jin_sched_rules_live_"))
    keep = {
        "presets_dir": presets._PRESETS_DIR, "presets_path": presets._PRESETS_PATH,
        "state_dir": sched._STATE_DIR, "state_path": sched._STATE_PATH,
        "audit_dir": audit_engine._DATA_DIR,
    }
    presets._PRESETS_DIR = str(tmp)
    presets._PRESETS_PATH = str(tmp / "sched_presets.json")
    sched._STATE_DIR = str(tmp)
    sched._STATE_PATH = str(tmp / "sched_state.json")
    audit_engine._DATA_DIR = str(tmp)          # 变更审计也只进临时目录

    enforce.reset_state()
    probes: list = []
    real_apply = sched.apply
    calls: list[int] = []

    def counting(pid: int, **kw):
        calls.append(pid)
        return real_apply(pid, **kw)

    sched.apply = counting                     # 只是包装，真写仍走真 engine.apply
    try:
        threads = sched.cpu_threads()
        ok, why = sched.affinity_writable(threads)
        check("本机必须支持亲和性写入才能做这条验证", ok, why or "单组，可写")
        if not ok:
            return 1

        logicals = [t["logical"] for t in threads]
        set_a = [n for n in logicals if n != 0]                    # 除 0 号核以外的全部
        set_b = [n for n in logicals if n % 3 == 0 and n != 0]     # 每三颗取一颗
        mask_a, mask_b = mask_of(set_a), mask_of(set_b)
        check("两个方案必须给出**不同**的掩码（否则 A/B 的断言是同一件事说两遍）",
              mask_a != mask_b and mask_b != 0, f"{mask_a:#x} vs {mask_b:#x}")
        if mask_a == mask_b or not mask_b:
            return 1

        exe_a, a = spawn_probe(tmp, "A")
        exe_b, b = spawn_probe(tmp, "B")
        exe_c, c = spawn_probe(tmp, "C")
        probes = [a, b, c]
        time.sleep(1.0)
        procs = sched.list_processes()
        for tag, exe in (("A", exe_a), ("B", exe_b), ("C", exe_c)):
            same = [p for p in procs if p["name"].lower() == exe.name.lower()]
            check(f"误伤面钉死：与探针 {tag} 同名的进程恰好 1 个", len(same) == 1,
                  f"实际 {len(same)} 个")
            if len(same) != 1:
                return 1          # 名字不唯一就别往下写，宁可不出结论
        check("三个探针名互不相同",
              len({exe_a.name.lower(), exe_b.name.lower(), exe_c.name.lower()}) == 3)

        orig_a, orig_b, orig_c = read_aff(a.pid), read_aff(b.pid), read_aff(c.pid)
        check("三个探针的原始亲和性都可读",
              None not in (orig_a, orig_b, orig_c), f"{orig_a!r} {orig_b!r} {orig_c!r}")
        if None in (orig_a, orig_b, orig_c):
            return 1

        check("建预设①「除0号核」",
              presets.save_preset("除0号核", logicals=set_a, threads=threads)["ok"])
        check("建预设②「每三颗」（与①不同）",
              presets.save_preset("每三颗", logicals=set_b, threads=threads)["ok"])
        check("给探针 A 建规则 → 预设①", presets.set_rule(exe_a.name, "除0号核")["ok"])
        check("给探针 B 建规则 → 预设②", presets.set_rule(exe_b.name, "每三颗")["ok"])
        check("探针 C 故意不建规则（现场对照）",
              exe_c.name.lower() not in [str(r.get("exe") or "").lower()
                                         for r in presets.list_rules()])

        enforce.start_poller()
        t_a = wait_for(lambda: read_aff(a.pid) == mask_a, 30.0)
        t_b = wait_for(lambda: read_aff(b.pid) == mask_b, 30.0)
        check("真轮询把规则①套到了探针 A", t_a >= 0,
              f"耗时 {t_a:.1f}s（tick 间隔 {enforce.POLL_INTERVAL_S}s）")
        check("真轮询把**另一条**规则②套到了探针 B", t_b >= 0, f"耗时 {t_b:.1f}s")
        check("A 的掩码 == 预设①", read_aff(a.pid) == mask_a,
              f"期望 {mask_a:#x} 实际 {read_aff(a.pid)!r}")
        check("B 的掩码 == 预设②（不是①，证明按规则分派而不是广播）",
              read_aff(b.pid) == mask_b, f"期望 {mask_b:#x} 实际 {read_aff(b.pid)!r}")
        check("A 确实被改过（原值不等于目标值，否则这条判据是空的）",
              orig_a != mask_a, f"原 {orig_a!r}")
        check("B 确实被改过", orig_b != mask_b, f"原 {orig_b!r}")

        time.sleep(enforce.POLL_INTERVAL_S + 2.0)      # 再多跑两轮 tick
        check("对照：没建规则的探针 C 一直没被动过", read_aff(c.pid) == orig_c,
              f"现在 {read_aff(c.pid)!r}（原 {orig_c!r}）")
        check("去重：每个 pid 的 apply 只被调一次（多轮 tick 后）",
              calls.count(a.pid) == 1 and calls.count(b.pid) == 1, f"全部调用 {calls}")
        check("规模：总共只有两次 apply（没有交叉套用）",
              sorted(calls) == sorted([a.pid, b.pid]), f"{calls}")
        check("去重集合恰好是 A 与 B", enforce.applied_pids() == {a.pid, b.pid},
              f"{sorted(enforce.applied_pids())}")

        targets = {t["pid"]: t for t in enforce.exit_targets()}
        check("退出侧把 A、B 都算作目标（磁盘 ∪ 内存）",
              {a.pid, b.pid} <= set(targets), f"{sorted(targets)}")
        check("真落盘之后 source 必须是 both（磁盘快照 + 内存去重同时命中）",
              {targets[p]["source"] for p in (a.pid, b.pid) if p in targets} == {"both"},
              str({p: targets[p]["source"] for p in targets}))
        check("对照进程 C 不在退出侧的清单里", c.pid not in targets, str(sorted(targets)))
        check("盘上确实有 A、B 两份改动前快照",
              {str(a.pid), str(b.pid)} <= set(state_on_disk()), str(sorted(state_on_disk())))

        before_report = len(calls)
        rep = enforce.report_live()
        check("退出报告点名了仍活着的 A 与 B",
              exe_a.name.lower() in rep.lower() and exe_b.name.lower() in rep.lower()
              and str(a.pid) in rep and str(b.pid) in rep, rep[:200])
        check("退出报告只说不做：调用次数没有因为报告而增加", len(calls) == before_report,
              f"报告前 {before_report} 次，报告后 {len(calls)} 次")

        # —— ISS-090：拿真 Win32 时间演一次「快照不属于这个进程实例」
        real_start = sched._process_start_time(a.pid)
        check("真进程创建时间可读（否则下面这条拒绝判据无从成立）",
              isinstance(real_start, int) and real_start != 12345, f"{real_start}")
        rewrite_snapshot(a.pid, start=12345)           # 伪造成另一个实例的创建时间
        mid = enforce.restore_live()
        check("陈旧快照被拒：B 照常恢复、A 算「没敢自动恢复」",
              "恢复 1 个进程" in mid and "1 个没敢自动恢复" in mid, mid[:200])
        check("被拒的 A 掩码原样保留（没把陌生实例的原值写上去）",
              read_aff(a.pid) == mask_a, f"实际 {read_aff(a.pid)!r}")
        check("被拒时那份快照不许被删（用户还得能手动处理）",
              str(a.pid) in state_on_disk(), "A 的条目还在盘上")
        check("B 真被写回原值", read_aff(b.pid) == orig_b,
              f"期望 {orig_b!r} 实际 {read_aff(b.pid)!r}")

        rewrite_snapshot(a.pid, start=real_start)      # 修回真实创建时间
        line = enforce.restore_live()
        check("时间对上后同一个 A 立刻可恢复（证明拒绝的原因就是时间）",
              "恢复 1 个进程" in line and "没敢自动恢复" not in line, line)
        check("A 的亲和性真写回原值", read_aff(a.pid) == orig_a,
              f"期望 {orig_a!r} 实际 {read_aff(a.pid)!r}")
        check("恢复后去重集合清空（不留下已还的 pid）", enforce.applied_pids() == set())
        check("恢复后退出报告为空", enforce.report_live() == "")
        check("恢复后两份快照都从盘上消失（forget 真的生效）",
              not ({str(a.pid), str(b.pid)} & set(state_on_disk())),
              "盘上已无 A/B 条目")

        for p in (a, b):
            p.kill()
            p.wait(timeout=10)
            probes.remove(p)
        enforce.prune(sched.list_processes())
        check("探针退出后 prune 不再把它们算作在改", enforce.applied_pids() == set())
    finally:
        enforce.stop_poller()
        sched.apply = real_apply
        for p in probes:
            try:
                p.kill()
                p.wait(timeout=10)
            except Exception:  # noqa: BLE001 - 收尾尽力而为，失败不得阻断还原
                pass
        enforce.reset_state()
        presets._PRESETS_DIR, presets._PRESETS_PATH = keep["presets_dir"], keep["presets_path"]
        sched._STATE_DIR, sched._STATE_PATH = keep["state_dir"], keep["state_path"]
        audit_engine._DATA_DIR = keep["audit_dir"]
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
