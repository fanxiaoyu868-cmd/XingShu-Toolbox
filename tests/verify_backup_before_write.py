# -*- coding: utf-8 -*-
"""门禁：函数体内有「改系统」的硬写入，却没有任何备份/快照动作 ⇒ 必须登记并给出理由。

来源（2026-09-28）：一天之内在同一形状上撞出三个 P1——
  ISS-047 ``sched.apply()`` 只在勾了 CPU 亲和性时才落「改动前快照」，而 ``restore()`` 依赖它；
  ISS-048 ``color.apply()`` 丢弃 ``snapshot_original()`` 返回值，取不到原值照样写 Gamma Ramp；
  ISS-049 ``network.set_dns()`` 改前不记录、``restore_all()`` 也不管 DNS。
三处的形状都是**「取不到原值 / 快照写失败，却照样改系统」**。修完前两个之后不是靠运气
找到第三个，而是把这条判据写成扫描跑了一遍全仓——所以它必须留下：否则下次改代码没人再跑。

判据（刻意保守，宁可漏报也别噪到被人绕过）：
* 硬写入 = 注册表写/删、Gamma Ramp、进程调度类 Win32 API、``netsh … set/add/delete/reset``、
  ``sc config``、``reg add/delete``。只读的 ``netsh … show`` 不算。
* 备份痕迹 = ``backup_value`` / ``restore_value`` / ``WriteTxn`` / ``run_txn_*`` / ``txn.backup``
  / ``_backup_`` / ``snapshot`` / ``_save_state`` / ``_load_state`` / ``_save_backup``
  / ``_load_backup`` / ``get_dns``。本仓的备份是「读原值 + 落盘」两个动作，所以 ``_load_state``
  也算——它正是 ISS-048 修法里「确认磁盘上真有原值」那一步。

三类结果都算失败：
1. 出现**未登记**的新站点（有人新写了不备份的改系统动作）；
2. 登记项**已不存在**（清单与代码脱钩 ⇒ 假绿，且会掩盖"原语被删了但清单还留着"）；
3. 登记为「底层原语」的站点，其**直接调用方里没有一个带备份动作**（原语还在，但
   「调用前先备份」的约定已经断了）。

用法::

    PY="python"
    "$PY" tests/verify_backup_before_write.py        # 退出码 0 = 全部站点已登记且有据

每条登记都带理由：后来人改到这些函数时至少会被迫读一遍「为什么这里可以不备份」。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent                      # 仓库根即包目录 chudong_toolbox/

#: 改系统的硬写入。netsh 只认写动作，``show`` 是只读。
HARD_PATTERNS = [
    re.compile(r"\bwrite_value\s*\("),
    re.compile(r"\bSetValueEx\s*\("),
    re.compile(r"\bDeleteValue\s*\("),
    re.compile(r"\bwinreg\.DeleteKey\s*\("),
    re.compile(r"\bSetDeviceGammaRamp\s*\("),
    re.compile(r"\bSetPriorityClass\s*\("),
    re.compile(r"\bSetProcessAffinityMask\s*\("),
    re.compile(r"\bSetThreadPriority\s*\("),
    re.compile(r"netsh[^\n]*?\b(?:set|add|delete|reset)\b"),
    re.compile(r"\bsc\s+config\b"),
    re.compile(r"\breg\s+(?:add|delete)\b"),
]

#: 备份/快照动作的**函数名**特征。只看被调用的名字，不做裸子串匹配——
#: 否则函数里一句提到 backup 的注释或 docstring 就能把自己洗白。
#: 覆盖本仓三种写法：``backup_value``/``restore_value``（注册表）、
#: ``*_backup``/``*_snapshot``/``*_state``（模块自己的原值存档，如
#: ``_save_extra_backup``、``_load_state``）、``_save_disabled``/``_load_disabled``
#: （启动项的原始命令记录），以及 F2 的 ``WriteTxn``/``run_txn_*``/``txn.backup``。
BACKUP_NAME_RX = re.compile(
    r"backup|snapshot|restore_value|get_dns|WriteTxn|run_txn_|(?:^|_)state$|_disabled$"
)

KIND_PRIMITIVE = "primitive"     # 底层原语：额外检查调用方是否带备份
KIND_RESTORE = "restore"         # 本身就是还原路径
KIND_SCRIPT = "script"           # 只拼命令文本，不执行

#: 已复核的站点：``文件::函数`` -> (类别, 理由)。
#: 类别为 ``primitive`` 的会额外检查「至少一个直接调用方带备份动作」。
ALLOWED: dict[str, tuple[str, str]] = {
    # --- 底层原语：备份责任在调用方 ---
    "modules/aceclean/engine.py::_write_cpu_priority": (
        KIND_PRIMITIVE, "单个 ACE 进程的 IFEO CpuPriorityClass 写入；唯一改值调用方 "
                        "apply_priority_downgrade 先把原值落进 aceclean_state.json"
                        "（三态读取，读不到整批拒写；快照落盘失败也拒写），再走 WriteTxn"),
    "modules/aceclean/engine.py::_restore_one_priority": (
        KIND_RESTORE, "还原路径本身：按快照里的原值写回，原本不存在则删除。"
                      "它调用 _write_cpu_priority 正是为了撤销改动（同 sched::_restore_affinity）"),
    "core/registry.py::write_value": (
        KIND_PRIMITIVE, "注册表写原语，本身不知调用方意图；备份由上层负责（backup_value / WriteTxn）"),
    "modules/audio/engine.py::_write": (
        KIND_PRIMITIVE, "音频模块的注册表写包装，备份在 _dword_apply 与各 apply 站点"),
    "modules/desktop/engine.py::_write": (
        KIND_PRIMITIVE, "桌面模块的注册表写包装，备份在各 _apply 站点"),
    "modules/privacy/engine.py::_write": (
        KIND_PRIMITIVE, "隐私模块的注册表写包装，备份在 _apply 的事务循环里"),
    "modules/color/engine.py::_write_ramp": (
        KIND_PRIMITIVE, "单设备写 Gamma Ramp；调用方 apply() 先确认磁盘上有原始曲线（ISS-048）"),
    "modules/network/adapter_opt.py::_build_apply_script": (
        KIND_SCRIPT, "只拼 netsh 命令文本、不执行；原值快照在同模块 apply 侧的 _SNAPSHOT_PATH"
                     "（load_json/save_json 记，名字里没有 backup 字样，所以只能靠人工复核登记）"),
    "modules/network/adapter_opt.py::_build_restore_script": (
        KIND_SCRIPT, "同上，还原侧脚本拼装"),
    "modules/network/optimizer.py::_apply_dns": (
        KIND_PRIMITIVE, "DNS 下发执行体；备份在 set_dns 的 _backup_dns（读不到原值即拒写，ISS-049），"
                        "还原侧刻意复用本函数以免二次备份"),
    "modules/power/unlock.py::_write_attributes": (
        KIND_PRIMITIVE, "单键写 Attributes；调用方 unlock() 先落持久备份且备份失败即拒写"),
    "modules/power/unlock.py::_delete_attributes": (
        KIND_PRIMITIVE, "同上，还原侧删除 Attributes"),
    "modules/sched/engine.py::_write_affinity": (
        KIND_PRIMITIVE, "单进程亲和性写入；apply() 先落改动前快照（ISS-047）"),
    "modules/sched/engine.py::_write_priority": (
        KIND_PRIMITIVE, "同上，优先级写入"),
    "modules/system/vbs.py::_write_reg_dword": (
        KIND_PRIMITIVE, "VBS 策略键写入；调用方先 backup_value"),
    "modules/system/vbs.py::_restore_reg_entry": (
        KIND_PRIMITIVE, "还原函数本身：删除/回写都属于恢复动作"),
    "modules/system/windows_update.py::_write": (
        KIND_PRIMITIVE, "Windows 更新策略键写包装；调用方走 backup_value"),
    "modules/system/windows_update.py::_delete": (
        KIND_RESTORE, "唯一调用点是按快照回写的还原路径（_write/_delete 二选一）"),
    "modules/tweaks/memory.py::_set_or_delete": (
        KIND_PRIMITIVE, "内存档位键写入；调用方走备份"),
    "modules/tweaks/rt/timer_engine.py::_write_reg": (
        KIND_PRIMITIVE, "定时器分辨率启用键；唯一调用方 scan() 先 snapshot_original()，"
                        "取不到原状（status==error）即拒写，改动后在 finally 里 restore_original() 复原"),
    "modules/tweaks/rt/timer_engine.py::restore_original": (
        KIND_RESTORE, "scan() 的复原路径：写回原值或删除（原本不存在时），属还原动作"),
    # --- 本工具自己的状态，不是用户系统配置 ---
    "core/config.py::set_startup_launch": (
        "own-state", "写本工具自己的 HKCU Run 键（开机自启开关），不动第三方启动项"),
    # --- 不可备份的动作：靠显式确认 ---
    "modules/network/optimizer.py::reset_winsock": (
        "confirmed-reset", "Winsock 重置没有「原值」可备份；面板 _confirm_run 显式确认并提示需重启"),
    "modules/network/optimizer.py::reset_tcpip": (
        "confirmed-reset", "TCP/IP 重置同上：不可逆的排障动作，靠显式确认而不是备份"),
    "modules/tweaks/services.py::repair_obs_ndi": (
        "confirmed-reset", "netsh int ip set global mldlevel=all 修复组播发现，面板经 confirm() 显式确认后执行"),
    # --- UI 回调：命中的是界面文案里的命令字样，不执行命令 ---
    "modules/services/panel.py::_init_ui": (
        "ui", "构建面板时把「sc config」写进说明文字；真正的服务改动在 services/engine 侧带备份"),
    "modules/services/panel.py::_build_repairs": (
        "ui", "构建组件急救面板时把「netsh ... set」写进提示与确认文案；执行经 services 侧确认门"),
}

#: **调用方**的逐条豁免：``文件::函数`` -> 理由。
#:
#: 为什么单开一张表而不是塞进 ``ALLOWED``：``ALLOWED`` 的条目必须是 `collect_sites()`
#: 真命中的站点（否则算失效条目），而下面这两个函数体内带 ``restore``/``snapshot``
#: 字样，本来就不成站点 —— 它们需要被裁决的是**作为调用方**的身份。
#: 这张表同样受"过期即失败"约束：调用方没了/改名了，条目必须跟着删。
CALLER_EXEMPT: dict[str, str] = {
    "modules/sched/engine.py::_restore_affinity": (
        "还原路径：把盘上改动前快照里的原掩码写回进程（ISS-047 的还原侧），"
        "它调用 _write_affinity 正是为了撤销改动"),
    "modules/sched/engine.py::_write_field": (
        "ISS-164 重构后的分发闭包：**定义在 restore() 体内**，除该闭包外无人可达，"
        "而 restore() 对每个字段先做 `txn.backup((\"sched\", pid, \"restore\", key), 当前值)` "
        "再把这个函数交进 `txn.write(..., write=…, restore=…)` —— 备份/读回/回滚责任都在 "
        "restore() 那一层，本函数只是按 key 选一个写入原语。"
        "**这条豁免的结构前提由 tests/test_sched_restore_txn.py::TestWriteFieldClosure 钉住**"
        "（把它提到模块级、或让 restore() 不再先 backup，那条测试当场红）。"),
    "modules/system/windows_update.py::_apply_snapshot": (
        "还原路径：按先前落盘的快照回写/删除策略键，本身就是撤销动作"),
    "modules/power/unlock.py::_build_restore_decl_operation": (
        "C3 声明模板：仅把 restore() 的写回动作表达成 OpStep 并登记进 F6 注册表，"
        "该函数从不执行；真实写回仍走 restore() 的 txn.backup + txn.write，"
        "没有第二条执行路径"),
    "modules/sched/engine.py::_decl_write_field": (
        "C3 声明模板的分派闭包，与上方 _write_field 同构：只复制按 key 选写入原语的"
        "形状，只登记不执行；真实 restore() 对每个字段先 txn.backup 再写，"
        "备份/回滚责任仍在 restore() 那一层"),
}


def _py_files():
    for base in ("modules", "core"):
        for p in sorted((REPO / base).rglob("*.py")):
            if "__pycache__" not in str(p):
                yield p


def _parse_all():
    """[(相对路径, 树)]；解析失败直接判失败（不许静默跳过文件）。"""
    out = []
    for p in _py_files():
        rel = p.relative_to(REPO).as_posix()
        try:
            out.append((rel, ast.parse(p.read_text(encoding="utf-8"))))
        except (SyntaxError, UnicodeDecodeError) as exc:
            raise SystemExit(f"[FAIL] 解析 {rel} 失败：{exc}")
    return out


def _funcs(parsed):
    """(相对路径, 行号, 函数名, 函数体源码, AST 节点)。"""
    for rel, tree in parsed:
        for n in ast.walk(tree):
            if isinstance(n, ast.FunctionDef):
                yield rel, n.lineno, n.name, ast.unparse(n), n


def _called_names(fn_node) -> set[str]:
    """该函数体里被**调用**的名字（属性调用取 attr，普通调用取 id）。"""
    out = set()
    for n in ast.walk(fn_node):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Attribute):
                out.add(n.func.attr)
            elif isinstance(n.func, ast.Name):
                out.add(n.func.id)
    return out


def _has_backup_evidence(fn_node) -> bool:
    return any(BACKUP_NAME_RX.search(n) for n in _called_names(fn_node))


def collect_sites(parsed):
    """{``文件::函数``: 行号} —— 有硬写入且本函数体内无备份痕迹。"""
    sites = {}
    for rel, lineno, name, body, node in _funcs(parsed):
        if not any(rx.search(body) for rx in HARD_PATTERNS):
            continue
        if _has_backup_evidence(node):
            continue
        sites[f"{rel}::{name}"] = lineno
    return sites


def find_callers(parsed, name, def_rel):
    """调用了 ``name`` 的函数（排除定义处自身）。

    下划线开头的模块私有名（audio/desktop/privacy 各有一个 ``_write``）**只认同文件调用方**：
    否则三个同名函数会互相顶包，某个模块真的断了备份也查不出来。
    """
    private = name.startswith("_")
    out = []
    for rel, _lineno, fname, body, node in _funcs(parsed):
        if rel == def_rel and fname == name:
            continue
        if private and rel != def_rel:
            continue
        if name in _called_names(node):
            out.append((rel, fname, node))
    return out


def adjudicate_primitives(parsed, allowed=None, exempt=None) -> list[str]:
    """逐个调用方裁决「底层原语」的使用是否带备份，返回问题列表（空 = 全部裁决过）。

    **旧形状是存在量词**：`if not any(带备份 for 调用方)` —— 一个原语只要**有任何一个**
    调用方带备份，其余调用方就全部免检（实测 40 个调用方里 6 个是这么过去的）。
    往一个已登记的原语上新加一个裸调用，旧闸不会红，而这恰恰是 ISS-069/072 那两笔
    「改系统不备份」的形状。改成全称：**每个调用方**都必须满足三条之一：
    ① 函数体内有备份动作证据；② 它自己就是 ``ALLOWED`` 里被逐条裁决过的站点
    （primitive 会递归适用本判据；restore/script/own-state 等类别自带理由）；
    ③ 它在 ``CALLER_EXEMPT`` 里有具名理由。

    另外两条防的是"改成全称之后新出现的空档"：
    - 原语**一个调用方都没有** ⇒ 登记在遮蔽死代码，报；
    - ``CALLER_EXEMPT`` 里的条目**不再对应任何调用方** ⇒ 豁免过期，报。
    """
    allowed = ALLOWED if allowed is None else allowed
    exempt = CALLER_EXEMPT if exempt is None else exempt
    problems: list[str] = []
    used_exempts: set[str] = set()
    for key, (kind, _why) in allowed.items():
        if kind != KIND_PRIMITIVE:
            continue
        def_rel, name = key.split("::", 1)
        callers = find_callers(parsed, name, def_rel)
        if not callers:
            problems.append(f"{key} 没有任何调用方（登记成底层原语却无人调用 = 清单在遮蔽死代码）")
            continue
        for c_rel, c_name, node in callers:
            c_key = f"{c_rel}::{c_name}"
            if _has_backup_evidence(node):
                continue
            if c_key in allowed:
                continue          # 它自己也是被逐条裁决过的站点
            if c_key in exempt:
                used_exempts.add(c_key)
                continue
            problems.append(f"{key} ← {c_key}（行 {node.lineno}）"
                            f"既无备份动作、也未在 ALLOWED / CALLER_EXEMPT 里被单独裁决")
    stale = sorted(set(exempt) - used_exempts)
    for s in stale:
        problems.append(f"CALLER_EXEMPT 条目已无对应调用方（过期豁免要么删掉，"
                        f"要么它正在遮蔽一个新调用点）：{s}")
    return problems


def main() -> int:
    parsed = _parse_all()
    sites = collect_sites(parsed)
    checks = failures = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal checks, failures
        checks += 1
        if not cond:
            failures += 1
        print(f"[{'PASS' if cond else 'FAIL'}] {msg}")

    new = sorted(set(sites) - set(ALLOWED))
    stale = sorted(set(ALLOWED) - set(sites))
    detail_new = "".join(f"\n        + {k}（行 {sites[k]}）" for k in new[:15])
    detail_stale = "".join(f"\n        - {k}" for k in stale[:15])
    check(not new,
          f"没有未登记的「改系统但不备份」站点（新命中 {len(new)} 个）{detail_new}")
    check(not stale, f"ALLOWED 里没有失效条目（与代码脱钩 {len(stale)} 个）{detail_stale}")

    problems = adjudicate_primitives(parsed)
    n_prim = sum(1 for k, (kind, _w) in ALLOWED.items() if kind == KIND_PRIMITIVE)
    check(not problems,
          f"登记为「底层原语」的 {n_prim} 个站点，其**每一个**调用方都已逐个裁决"
          + "".join(f"\n        ! {p}" for p in problems[:12]))

    print(f"\n扫到硬写入无备份站点 {len(sites)} 个，全部属已复核类别；登记清单 {len(ALLOWED)} 条")
    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
