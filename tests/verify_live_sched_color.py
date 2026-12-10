# -*- coding: utf-8 -*-
"""sched / color 的真机往返验证（LIVE：会改**自己子进程**的调度，不碰用户屏幕）。

补的缺口：`verify_live_hklm_dns.py` 覆盖了 HKLM 注册表写路径，但
``modules/sched``（进程亲和性 / 优先级）与 ``modules/color``（Gamma Ramp）此前只有
mock 证据——而 ISS-047 / ISS-048 恰好都出在这两个模块上。

边界（重要）：
* **sched** 只作用于本脚本自己拉起的子进程（一条 sleep），改完立即还原、结束即杀进程；
  快照文件指向临时目录，绝不写用户机器上真实的 ``sched_state.json``。
  这样验证的是真 ``apply()`` / ``restore()`` / 真 Win32 调用，而不是复刻。
  优先级与**亲和性各自往返一次**（亲和性此前只有 mock 证据，见下面的注释）；
  若本机逻辑处理器跨处理器组，亲和性那一半自动改验「必须被拒、且拒在落快照之前」。
* **color 只验证"拒绝写"，不验证"写成功"**：把备份存储指向空临时目录后
  ``apply()`` 必须一个设备都不写（ISS-048 的守卫），写入探针被拦下并计数；
  真实改屏幕色彩**不适合自动化**（会闪屏且需要人眼判断），由实机验收清单人工勾验。
  只读部分则真跑：逐设备 ``read_original()`` 必须能取到 768 项原始曲线——
  这是"改前必须拿到原值"这条前置条件在本机是否可满足的实证。

用法::

    PY="python"
    "$PY" tests/verify_live_sched_color.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from _live_gate import require_live  # noqa: E402  （ISS-152：必须早于任何重量导入）

require_live("verify_live_sched_color.py", "真跑进程调度往返与色彩守卫（会起真子进程）")

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))

from chudong_toolbox.modules.color import engine as color          # noqa: E402
from chudong_toolbox.modules.sched import engine as sched          # noqa: E402

checks = 0
failures = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global checks, failures
    checks += 1
    if not cond:
        failures += 1
    print(f"[{'PASS' if cond else 'FAIL'}] {name}{(' — ' + extra) if extra else ''}")


def sched_roundtrip() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jin_sched_live_"))
    orig_dir, orig_path = sched._STATE_DIR, sched._STATE_PATH
    sched._STATE_DIR = str(tmp)
    sched._STATE_PATH = str(tmp / "sched_state.json")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        time.sleep(0.8)
        pid = child.pid
        before = sched.read_state(pid)
        check("子进程调度状态可读", not before.get("error") and before["priority"] is not None,
              before.get("error") or f"priority={before['priority']!r}")
        orig_priority = before["priority"]
        orig_affinity = before["affinity"]

        # --- 亲和性的真往返 ------------------------------------------------
        #
        # 补这条的理由不好听：本文件的文档串一直写着"验证的是真 apply()、真 Win32
        # 调用"，而它**从来没写过一次亲和性**——只写优先级。掩码怎么拼、`NtSetInformationProcess`
        # 与 `SetProcessAffinityMask` 谁先谁后、回读对不对，全是 mock 证据。
        # （同 ISS-080/083 那一族：门禁自述的覆盖面比实际覆盖面大。）
        threads = sched.cpu_threads()
        writable, why = sched.affinity_writable(threads)
        if not writable:
            check("跨处理器组 ⇒ 亲和性必须被拒（且拒在落快照之前）",
                  not sched.apply(pid, logicals=[0, 1]).get("ok")
                  and sched.saved(pid) is None, why)
        else:
            chosen = [t["logical"] for t in threads if t["logical"] != 0]
            expect = 0
            for n in chosen:
                expect |= 1 << n
            out = sched.apply(pid, logicals=chosen)
            check("真写亲和性：排除 0 号核后判定成功", bool(out.get("ok")), out.get("msg", ""))
            got = sched.read_state(pid)["affinity"]
            check("回读掩码 == 所选集合", got == expect, f"期望 {expect:#x} 实际 {got!r}")
            check("0 号核确实被腾出", got is not None and not got & 1, f"{got!r}")
            check("改动前快照存的是**原**掩码", (sched.saved(pid) or {}).get("affinity") == orig_affinity,
                  f"原 {orig_affinity!r}")
            r = sched.restore(pid)
            back = sched.read_state(pid)["affinity"]
            check("restore 把亲和性写回原掩码", bool(r.get("ok")) and back == orig_affinity,
                  f"{r.get('msg', '')}；回读 {back!r}，期望 {orig_affinity!r}")

        high = sched.PRIORITY_CLASSES["高"]
        if orig_priority == high:                     # 换一档，保证真的发生改动
            high = sched.PRIORITY_CLASSES["标准"]

        out = sched.apply(pid, priority=high)
        check("只改优先级也判定成功", bool(out.get("ok")), out.get("msg", ""))
        after = sched.read_state(pid)
        check("真 Win32 生效：GetPriorityClass 读回新值", after["priority"] == high,
              f"期望 {high!r} 实际 {after['priority']!r}")
        snap = sched.saved(pid)
        check("ISS-047 真进程版：只调优先级也落了改动前快照",
              snap is not None and snap.get("priority") == orig_priority,
              f"快照 {snap!r}")

        r = sched.restore(pid)
        check("restore 成功", bool(r.get("ok")), r.get("msg", ""))
        back = sched.read_state(pid)
        check("原优先级真的写回", back["priority"] == orig_priority,
              f"期望 {orig_priority!r} 实际 {back['priority']!r}")
        check("还原后快照被消费（撤销入口随之收起）", sched.saved(pid) is None)

        dead = sched.apply(0x7FFFFFF0, priority=high)
        check("对不存在的 pid 如实失败", not dead.get("ok"), dead.get("msg", ""))
        check("失败路径不得留下快照", sched.saved(0x7FFFFFF0) is None)
    finally:
        child.kill()
        child.wait(timeout=10)
        sched._STATE_DIR, sched._STATE_PATH = orig_dir, orig_path


def color_guard() -> None:
    devices = color.active_devices()
    check("枚举到活动显示设备", bool(devices), f"{len(devices)} 个")
    readable = [d for d in devices if color.read_original(d)]
    check("每台设备都能取到原始 Gamma Ramp（ISS-048 的前置条件在本机成立）",
          bool(devices) and len(readable) == len(devices),
          f"{len(readable)}/{len(devices)}")

    tmp = Path(tempfile.mkdtemp(prefix="jin_color_live_")) / "color_state.json"
    orig_load = color._load_state
    orig_save = color._save_state
    orig_path = getattr(color, "_STATE_PATH", None)
    written: list = []
    color._load_state = lambda: {}                    # 假装"磁盘上没有任何原始曲线"
    # apply() 开头会调 snapshot_original()，它会 _save_state() ⇒ 不拦下就往用户的
    # 真实色彩状态文件里写一份，所以这里也必须换掉。
    color._save_state = lambda data: True
    if orig_path is not None:
        color._STATE_PATH = str(tmp)
    orig_write = color._write_ramp
    color._write_ramp = lambda d, v: written.append(d) or True
    try:
        out = color.apply(color.ColorSettings())
        check("无原始曲线时一台都不写", written == [], f"实际写了 {written!r}")
        check("且如实报失败而不是假成功", not out.get("ok"), out.get("msg", ""))
        check("失败原因说清是「没有恢复依据」",
              ("取不到原始曲线" in out.get("msg", "")) or ("拒绝" in out.get("msg", "")),
              out.get("msg", ""))
    finally:
        color._write_ramp = orig_write
        color._save_state = orig_save
        color._load_state = orig_load
        if orig_path is not None:
            color._STATE_PATH = orig_path


def main() -> int:
    try:
        sched_roundtrip()
        color_guard()
    finally:
        pass
    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
