"""测试套件入口：聚合 unittest 单元测试与 verify_* 实测回归脚本。

背景：此前验证依赖散装的 verify_*.py 实测脚本（贴近真实环境，但无统一入口
与汇总）。本文件提供单一入口与 PASS/FAIL 汇总，逐步向标准测试体系靠拢；
unittest（标准库）编写的用例 pytest 亦可直接收集。

用法（需已安装 PySide6 的 Python 3.11+）：
    PY="python"
    cd chudong_toolbox
    "$PY" tests/run_all.py                # 单元测试 + 列出可用 verify 脚本
    "$PY" tests/run_all.py --quick        # 追加「安全组」verify（无系统写入）
    "$PY" tests/run_all.py --all          # 追加全部 verify_*（含需管理员/驱动的实测项；不含 LIVE）
    "$PY" tests/run_all.py --live         # 仅运行 LIVE 脚本（真实改系统/驱动；需用户主动指定）
    "$PY" tests/run_all.py --only verify_log,verify_cli

退出码：0 = 所选集合全部通过；1 = 有失败。verify 脚本自身要求退出码 0 表示通过。

注意：``--all`` **不含**会真实变更系统状态的一次性/恢复脚本（见
:data:`STATE_CHANGING_SCRIPTS`）与会真实改系统/驱动的 LIVE 脚本（见
:data:`LIVE_SCRIPTS`）——后者需手动 ``--live`` 显式执行。
**而且这两份名单只约束本运行器**：从 v1.2.87 起（ISS-152）那 11 个脚本自己装了护栏，
``python tests/verify_nvdrs.py`` 会打印 ``[REFUSED]`` 并以退出码 3 退出、什么都不改；
只有 ``--live`` 这条道给子进程注入 ``CHUDONG_ALLOW_LIVE=1`` 放行（``--only`` 不放行 ——
"点名了某个脚本"不等于"批准改这台机器"）。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)


def _pkg_alias_parent() -> str | None:
    """若仓库根目录名非 ``chudong_toolbox``（如用户 clone 到 XingShu-Toolbox），返回带包名联接的父目录。"""
    if os.path.basename(BASE) == "chudong_toolbox":
        return os.path.dirname(BASE)
    import importlib.util
    import tempfile

    if "chudong_toolbox" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "chudong_toolbox",
            os.path.join(BASE, "__init__.py"),
            submodule_search_locations=[BASE],
        )
        if spec and spec.loader:
            pkg = importlib.util.module_from_spec(spec)
            sys.modules["chudong_toolbox"] = pkg
            spec.loader.exec_module(pkg)
    alias_parent = os.path.join(tempfile.gettempdir(), f"xingshu_pkg_{os.getpid()}")
    os.makedirs(alias_parent, exist_ok=True)
    alias_pkg = os.path.join(alias_parent, "chudong_toolbox")
    if not os.path.exists(alias_pkg):
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", alias_pkg, BASE],
                           check=True, capture_output=True)
        else:
            os.symlink(BASE, alias_pkg)
    return alias_parent


_PKG_PARENT = _pkg_alias_parent()
if _PKG_PARENT and _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

#: 真实用户数据目录环境变量，必须在**本文件导入的第一时间**固定下来。
#: `_run_unit()` 是在本进程内 discover 跑单测的，而单测开头会 `import _env_guard`
#: （ISS-038）改写 LOCALAPPDATA/APPDATA ⇒ 若 verify 子进程直接继承这份被改过的环境，
#: 它们看到的就不是玩家目录而是测试沙箱。像 `verify_restore_all_idempotent` 这种
#: 「列真实备份清单」的脚本会因此**静默空跑**（清单恒空 = 恒 PASS），比越界写更难发现。
#: 本文件模块级除 stdlib 外不导入项目包，所以此处取到的必然是真实值。
_REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
_REAL_APPDATA = os.environ.get("APPDATA", "")


def _verify_env() -> dict[str, str]:
    """verify 子进程环境：显式还原真实 LOCALAPPDATA/APPDATA（不被单测沙箱污染）。"""
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # verify 子进程跑的是真实 APPDATA（有些脚本要核对真实目录指纹），
    # 所以必须显式禁掉配置回写：跑一遍测试套件不该改玩家的 config.json。
    env["CHUDONG_NO_CONFIG_FLUSH"] = "1"
    if _REAL_LOCALAPPDATA:
        env["LOCALAPPDATA"] = _REAL_LOCALAPPDATA
    if _REAL_APPDATA:
        env["APPDATA"] = _REAL_APPDATA
    if _PKG_PARENT:
        prev_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{_PKG_PARENT}{os.pathsep}{prev_pp}" if prev_pp else _PKG_PARENT
    return env

#: 「安全组」——不改动用户业务系统配置的脚本（临时目录 / mock / HKCU 探针键）。
#: 注：verify_write_paths 会创建/删除 HKCU\\Software\\JinToolboxWriteProbe 探针键
#: （写后即删，不触碰用户业务设置）——见 ISS-014。
#: 注：verify_restore_all_idempotent **默认 dry-run**（仅 list_restore_items，
#: 不改系统）；真实 restore_all 需显式 ``JIN_ALLOW_RESTORE_ALL=1``（ISS-001 收尾）。
#: 注：verify_tests_isolated 只**读**真实数据目录做前后指纹比对（自身零写入），
#: 守的是 ISS-038 那条不变量——跑单测不许落进玩家目录。
#: 注：verify_write_txn_live 在 HKCU\\Software\\JinToolboxWriteProbe 探针键下做真机
#: 写入/回滚往返（写后即删整键，不触碰用户业务设置）——与 verify_write_paths 同一约定。
#: 注：verify_cli 以子进程跑**真实 main.py** 的只读命令；唯一落盘的 --export-audit
#: 写到临时目录，并断言真实审计文件前后逐字节相同。产物分支默认 SKIP（见该脚本第 5 节）。
#: 注：verify_cli_imports_packaged 静态核对「cli.py 懒导入的模块有没有人负责打包」——
#: 冻结版缺模块只有真跑那条命令才暴露（ISS-077），所以放在 SAFE 里当便宜的前置检查。
#: 注：verify_test_file_shape 只读测试文件的 AST（零执行、零写入），守的是
#: "测试自己没在跑"那一族：同名类遮蔽 / 中部 __main__ 截断直跑 / create=True 空打桩 /
#: 相对 cwd 的 sys.path（ISS-072，四条都有阳性对照且已反证过一次）。
#: 注：verify_drivers_readonly 真机跑 `pnputil /enum-drivers`（**只读**）；导出路径默认 SKIP，
#: 需显式 JIN_ALLOW_DRIVER_EXPORT=1 + JIN_DRIVER_EXPORT_OEM=oemN.inf 才写临时目录（单个包实测
#: 64 KB ~ 2.58 GiB，量级差五个数量级，不能当顺手动作）。
#: 注：verify_backup_key_ownership.py 静态核对"备份键 → 归属模块"表与代码**双向**一致（ISS-076）。
#: 它守的是我 2026-10-04 真犯过的误判：备份台账的顶层键 ≠ `TweakDef.id`（`audio_duck` vs
#: `audio_ducking`），只按 def id 对账就会得出"17 个孤儿键 = 恢复路径断裂"的假 P1，
#: 而按它去"重键名"会让用户盘上已有的备份集体失效。表由 AST 派生、门禁重新派生并比对，
#: 因此**零执行、零写入**；参数位规则在门禁与表两处各写一份并互查，防"改一边忘另一边"。
SAFE_VERIFIES = [
    "verify_log.py",
    "verify_subproc.py",
    "verify_worker.py",
    "verify_services_merge.py",
    "verify_feedback_walkthrough.py",
    "verify_indicator_accent.py",
    "verify_c1h2h3.py",
    "verify_gpu_nip.py",
    "verify_h1m1.py",
    "verify_feature_smoke.py",
    "verify_write_paths.py",
    "verify_restore_all_idempotent.py",
    "verify_tests_isolated.py",
    "verify_write_txn_live.py",
    "verify_backup_before_write.py",
    "verify_ui_confirm.py",
    "verify_ui_geometry.py",     # 量"文字放得下吗"；字体库空时会自己改用 windows 平台
    "verify_user_data_absolute.py",
    "verify_no_string_success.py",
    "verify_result_contract.py",
    "verify_acceptance_readonly.py",
    "verify_cli.py",
    "verify_test_file_shape.py",
    "verify_drivers_readonly.py",
    "verify_cli_imports_packaged.py",
    "verify_frozen_bundle.py",   # 四期 P4：module_bundle 声明必须在冻结产物 PYZ 内（无产物时 SKIP）
    "verify_backup_key_ownership.py",
    "verify_scheduler_acceptance.py",
    "verify_layering.py",        # 一期分层：下层导入上层只许降不许升（2026-10-07）
    "verify_service_manifest.py",  # 三期：服务型声明 ↔ 代码事实双向核对（2026-10-08）
    "verify_ledger_consistency.py",  # 台账/状态文档计数逐数字一致（2026-10-09）
    "verify_artifact_ledger.py",     # 台账「已进/待进产物」必须与产物字节对得上（ISS-193，无产物时 SKIP）
    "verify_no_dead_symbols.py",  # 死代码：顶层名/方法零引用 + 豁免清单过期即红（2026-10-16）
]

#: **按需手动**跑的 verify 工具：既不是判定脚本（没有 PASS/FAIL 语义，
#: ``_run_verify`` 只看退出码），也不该在任何档位里被动跑。
#: * ``verify_effect_sample.py`` —— 效果 A/B **采样器**（只读，输出 JSON 供人工
#:   或 ``--diff`` 对照）。它需要"应用优化前跑一次、应用后跑一次"这种成对的
#:   人为编排，塞进 ``--quick``/``--all`` 只会产出无意义的孤立快照。
#: 列入本表是为了让 :func:`unclassified_verifies` 认它（防"新脚本忘记分类"），
#: 而**不是**要自动跑它。
MANUAL_VERIFIES = (
    "verify_effect_sample.py",
)

#: ``--all`` 白名单：安全组 + 明确点名放行的实测项。
#: 目前与 ``SAFE_VERIFIES`` 重合（历史上"--all"是目录扫描减黑名单，恰好等于这一批），
#: 转白名单的那一刻语义不变；此后想让某个新 verify 进 ``--all`` 必须改这里。
ALL_VERIFIES = list(SAFE_VERIFIES)


#: 一次性/恢复脚本（**会真实变更系统状态**，非测试语义，绝不入测试套件）。
#: 用途与风险：
#: * ``reapply_optimizations.py`` —— 真实重应用全部系统优化（把机器改成优化态）；
#: * ``exit_proxy_test.py`` —— 启停真实系统代理（拉起又还原）；
#: * ``list_reg_state.py`` —— 只读辅助（列出注册表状态），保留为诊断工具。
#: 如需手动执行：``"$PY" tests/<脚本名>``
STATE_CHANGING_SCRIPTS = ("exit_proxy_test.py", "reapply_optimizations.py", "list_reg_state.py")


#: LIVE 脚本（会真实改系统/驱动状态；``--all`` 排除，仅 ``--live`` 显式运行）。
#: 用途与风险：
#: * ``verify_nvdrs.py`` —— 真实写 NVIDIA DRS 设置（需 NVIDIA 驱动）；
#: * ``verify_restore_all_live.py`` —— 真实执行 restore_all（撤销全部优化、消费备份）；
#: * ``verify_round2.py`` —— 真实创建/移除 QoS 策略等系统级操作；
#: * ``verify_hypomux_restore.py`` —— 启停 HypoMux 代理并还原系统代理；
#: * ``verify_live_sched_color.py`` —— 真跑进程调度往返（只作用于脚本自己拉起的
#:   子进程，结束即杀）+ 色彩守卫（只验证"无原值即拒写"，不改用户屏幕）；
#: * ``verify_live_hklm_dns.py`` —— **真实写 HKLM** 探针键（Power\JinToolboxWriteProbe，
#:   写后即删整棵）+ DNS 还原路径，需管理员；非管理员时如实 SKIP 而不是假通过。
#: 如需手动执行：``"$PY" tests/run_all.py --live``
#: 注：``verify_restore_all_idempotent`` 已默认 dry-run 并入 SAFE（v1.2.39 / ISS-001）；
#: 真实幂等抽验请设 ``JIN_ALLOW_RESTORE_ALL=1`` 后**直接**运行该脚本（勿经 --all）。
LIVE_SCRIPTS = (
    "verify_nvdrs.py",
    "verify_restore_all_live.py",
    "verify_round2.py",
    "verify_hypomux_restore.py",
    "verify_live_hklm_dns.py",
    "verify_live_sched_color.py",
    "verify_live_sched_rules.py",
    "verify_pow_roundtrip_live.py",
)


def _all_verifies() -> list[str]:
    """``--all`` 集合：**白名单** ALL_VERIFIES，而不是"目录里全部 verify_ 减黑名单"。

    为什么必须是白名单：反向选择下，任何人新加一个会真实改系统的 ``verify_*.py``，
    只要忘记登记进 ``LIVE_SCRIPTS``，就会被 ``--all`` 自动收走并在别人机器上跑起来。
    靠"别人记得写黑名单"来保证安全不是保证。代价是新脚本必须显式登记，
    所以这里同时报"漏登记"和"已登记但文件不在了"两种失配。
    """
    here = set(
        f for f in os.listdir(HERE) if f.startswith("verify_") and f.endswith(".py")
    )
    ghost = [f for f in ALL_VERIFIES if f not in here]
    if ghost:
        raise SystemExit(f"ALL_VERIFIES 里的脚本已不存在：{ghost}")
    return sorted(ALL_VERIFIES)


def unclassified_verifies() -> list[str]:
    """既不在 ``--all`` 白名单、也不在 LIVE / 状态变更名单里的 ``verify_*.py``。

    非空即"有人新加了脚本却没分类"，``--all`` 会直接失败（见 ``_all_verifies``）。
    """
    known = (
        set(ALL_VERIFIES)
        | set(LIVE_SCRIPTS)
        | set(STATE_CHANGING_SCRIPTS)
        | set(MANUAL_VERIFIES)
    )
    return sorted(
        f for f in os.listdir(HERE)
        if f.startswith("verify_") and f.endswith(".py") and f not in known
    )


def _live_verifies() -> list[str]:
    """``--live`` 集合：会真实改系统/驱动状态的 verify 脚本。"""
    return list(LIVE_SCRIPTS)


def _run_unit() -> tuple[bool, int]:
    suite = unittest.defaultTestLoader.discover(HERE, pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    # 条数要带出来写进门禁戳（ISS-198）：只记 PASS/FAIL 的话，"跑了个空套件"
    # 与"跑了 1812 项"在戳上长得一模一样。
    return result.wasSuccessful(), result.testsRun


def _player_audit_state():
    """玩家目录 `change_audit.jsonl` 的 `(存在?, 行数, 内容 sha256)`；定位不到返回 None。

    为什么要带哈希：只数行数就是单向盲区 —— 把时间线**截断**、**原地改写**、
    甚至**整个删掉**（删掉会被读成 0 行，而 0 < 前值，旧判据只报"变多"）都能安静通过。
    这份文件是**只追加**的（`modules/audit/engine.py::log_change` 一次 append 一行，
    全仓没有任何轮询/收缩路径），所以任何"变少 / 消失 / 条数没变但内容变了"都只能是坏了。

    ⚠ 路径**必须**用导入期捕获的 `_REAL_LOCALAPPDATA` 拼，不能用
    `paths.app_data_path()`：本文件的 `_run_unit()` 是在**本进程内**跑单测的，
    单测开头 `import _env_guard` 会把 `LOCALAPPDATA` 改成沙箱目录 —— 走 paths
    就会去数沙箱里那个不存在的文件，恒为 0，闸就变成假的
    （第一版就是这么写的，反证当场没红）。这正是 ISS-039 的同一族。
    """
    try:
        if not _REAL_LOCALAPPDATA:
            return None
        from chudong_toolbox.core import paths      # 只取目录名常量，不取环境

        f = os.path.join(_REAL_LOCALAPPDATA, paths.APP_DIR_NAME, "change_audit.jsonl")
        if not os.path.isfile(f):
            return (False, 0, "")
        digest = hashlib.sha256()
        lines = 0
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
                lines += chunk.count(b"\n")
        return (True, lines, digest.hexdigest())
    except Exception:  # noqa: BLE001 - 判据本身不许把套件带崩
        return None


#: 判据无法成立时的提示：并发写这份文件的只可能是**正在运行的工具箱本体**。
_AUDIT_CONCURRENCY_HINT = "（也可能是有一个烬工具箱实例正在运行并写了它 —— 跑套件前先关掉）"


def _audit_note(before, after) -> str:
    """定位不到玩家目录时**必须**打一句话。

    一条静默跳过的判据和一条没写出来的判据，在结果上完全一样 ——
    而前者更坏，因为它看起来是绿的（ISS-080/081 那一族）。
    """
    if before is None or after is None:
        return ("定位不到玩家审计文件，「不许污染玩家时间线」这条判据本次"
                "**没有参与判定**（不是通过，是没测）")
    return ""


def _audit_guard(before, after) -> list[str]:
    """纯函数：比较跑前/跑后两份快照，返回问题列表（空 = 这条判据没意见）。

    拆成纯函数是为了能被单测直接喂形状 —— 以前这段判定长在 `main()` 里，
    只能靠"改代码 + 真跑一遍套件"来验，那是最贵的验法（也最容易验不到）。
    """
    if before is None or after is None:
        return []
    existed_before, n_before, sha_before = before
    existed_after, n_after, sha_after = after
    if not existed_before and not existed_after:
        return []
    if not existed_before and existed_after:
        return [f"玩家变更时间线在本次套件期间**凭空出现**（0 → {n_after} 条）"
                f" —— 门禁要落审计请用 WriteTxn(..., audit=回调) 注入到内存（ISS-088）"]
    if existed_before and not existed_after:
        return [f"玩家变更时间线**整个不见了**（跑前 {n_before} 条，跑后文件不存在）"
                f" —— 它是只追加账本，没有任何合法路径会删它"
                f"{_AUDIT_CONCURRENCY_HINT}"]
    if n_after < n_before:
        return [f"玩家变更时间线被**改小**了（{n_before} → {n_after} 条）"
                f" —— 只追加的账本被截断/重写，历史条目已经丢失"
                f"{_AUDIT_CONCURRENCY_HINT}"]
    if n_after > n_before:
        return [f"有 verify 脚本往玩家真实的变更时间线里多写了 {n_after - n_before} 条"
                f"（{n_before} → {n_after}）—— 那是设置页给用户看的列表；"
                f"门禁要落审计请用 WriteTxn(..., audit=回调) 注入到内存（ISS-088）"]
    if sha_before != sha_after:
        return [f"玩家变更时间线条数没变（{n_after} 条）但**内容被原地改写**"
                f"（SHA {sha_before[:12]} → {sha_after[:12]}）—— 只追加的账本不该被改写"
                f"{_AUDIT_CONCURRENCY_HINT}"]
    return []


_SEQUENTIAL_VERIFIES = frozenset({
    "verify_tests_isolated.py",
    "verify_write_paths.py",
    "verify_write_txn_live.py",
    "verify_restore_all_idempotent.py",
})


def _run_verify(name: str, *, allow_live: bool = False,
                emit: list[str] | None = None) -> bool:
    env = _verify_env()
    if allow_live:
        # LIVE 脚本自己会拒绝被直接 python 跑掉（ISS-152），只有 --live 这条道给它放行。
        env["CHUDONG_ALLOW_LIVE"] = "1"
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, name)],
        cwd=BASE,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    ok = proc.returncode == 0
    lines = (proc.stdout or "").strip().splitlines()
    tail = lines[-3:]
    out: list[str] = []
    if not ok:
        # 只回显末 3 行的话，**红了也不知道红在哪** —— 而 verify 脚本普遍把结论打在
        # 中间（进度式输出，最后一行往往只是 SUMMARY 计数）。失败时额外点名带 FAIL
        # 的行；stderr 也一并打出来（子进程崩在 import 上时 stdout 是空的）。
        hits = [l for l in lines if "FAIL" in l or "[X]" in l][:12]
        out.append(f"  [FAIL] {name} (exit={proc.returncode})")
        for line in hits:
            out.append(f"         点名: {line}")
        for line in tail:
            out.append(f"         {line}")
        err = (proc.stderr or "").strip().splitlines()[-6:]
        for line in err:
            out.append(f"         stderr: {line}")
    else:
        out.append(f"  [PASS] {name} (exit={proc.returncode})")
        for line in tail:
            out.append(f"         {line}")
    if emit is not None:
        emit.extend(out)
    else:
        for line in out:
            print(line)
    return ok


def _exec_verify(name: str, *, allow_live: bool = False) -> tuple[bool, list[str]]:
    out: list[str] = []
    ok = _run_verify(name, allow_live=allow_live, emit=out)
    return ok, out


def main() -> int:
    parser = argparse.ArgumentParser(description="烬工具箱测试套件")
    parser.add_argument("--quick", action="store_true", help="追加安全组 verify 脚本")
    parser.add_argument("--all", action="store_true", help="追加全部 verify（不含 LIVE/状态变更脚本）")
    parser.add_argument("--live", action="store_true", help="仅运行 LIVE 脚本（真实改系统/驱动；需用户主动指定）")
    parser.add_argument("--only", default="", help="仅运行指定 verify 脚本（逗号分隔，可带 .py）")
    args = parser.parse_args()

    if args.all:
        stray = unclassified_verifies()
        if stray:
            print("== 分类缺失（--all 中止；先分类再跑，别让未登记脚本自动进套件）==")
            for f in stray:
                print(f"  [FAIL] {f} —— 请登记进 ALL_VERIFIES / SAFE_VERIFIES / "
                      f"LIVE_SCRIPTS / STATE_CHANGING_SCRIPTS 之一")
            return 1

    print("== 单元测试（unittest）==")
    unit_ok, unit_count = _run_unit()

    verify_ok = True
    if args.only:
        names = [n if n.endswith(".py") else n + ".py" for n in args.only.split(",") if n]
    elif args.live:
        names = _live_verifies()
    elif args.all:
        names = _all_verifies()
    elif args.quick:
        names = SAFE_VERIFIES
    else:
        names = []

    if names:
        print(f"\n== verify 实测脚本（{len(names)} 个）==")
        audit_before = _player_audit_state()
        present: list[str] = []
        for name in names:
            if not os.path.isfile(os.path.join(HERE, name)):
                print(f"  [SKIP] {name}（不存在）")
            else:
                present.append(name)
        seq_names = present if args.live else [
            n for n in present if n in _SEQUENTIAL_VERIFIES
        ]
        par_names = [] if args.live else [
            n for n in present if n not in _SEQUENTIAL_VERIFIES
        ]
        for name in seq_names:
            if not _run_verify(name, allow_live=bool(args.live)):
                verify_ok = False
        if len(par_names) <= 1:
            for name in par_names:
                if not _run_verify(name, allow_live=False):
                    verify_ok = False
        else:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(6, len(par_names))
            ) as pool:
                futures = [
                    (name, pool.submit(_exec_verify, name, allow_live=False))
                    for name in par_names
                ]
                for _name, fut in futures:
                    ok, out = fut.result()
                    for line in out:
                        print(line)
                    if not ok:
                        verify_ok = False
        audit_after = _player_audit_state()
        note = _audit_note(audit_before, audit_after)
        if note:
            print(f"  [注意] {note}")
        for problem in _audit_guard(audit_before, audit_after):
            print(f"  [FAIL] {problem}")
            verify_ok = False
    else:
        print("\n== 可用 verify 脚本（--quick 安全组 / --all 非LIVE全部 / --live LIVE组 / --only 指定）==")
        for name in _all_verifies():
            tag = "安全组" if name in SAFE_VERIFIES else "实测"
            print(f"  - {name} [{tag}]")
        for name in _live_verifies():
            print(f"  - {name} [LIVE：真实改系统，--live 才跑]")

    print("\n== 汇总 ==")
    print(f"  单元测试: {'PASS' if unit_ok else 'FAIL'}")
    if names:
        print(f"  verify 脚本: {'PASS' if verify_ok else 'FAIL'}")

    # ---- 门禁戳（ISS-198）----------------------------------------------------
    # 为什么要写：`tools/build.py` 从不跑测试，于是 2026-10-17~10-29 这 12 天里
    # 仓库一直红着、却照常出了六轮交付（ISS-197）。判据再多，没人跑就等于没有。
    # 写戳 = 把「这套门禁在这个 commit + 这棵工作树上跑绿过」变成可机检的事实。
    ok = unit_ok and verify_ok
    try:
        sys.path.insert(0, os.path.join(BASE, "tools"))
        import gate_stamp  # noqa: PLC0415  仅本函数用，避免模块级多一条导入路径

        if not ok:
            gate_stamp.clear_stamp(BASE)
            print("  [门禁戳] 本次跑红 ⇒ 已清除（不留过期的绿）")
        elif names and not args.only and not args.live:
            mode = "all" if args.all else "quick"
            p = gate_stamp.write_stamp(BASE, mode=mode, tests=unit_count, verify="PASS")
            print(f"  [门禁戳] 已写入 {p.name}（{mode}，{unit_count} 项单测 + verify PASS）")
        else:
            print("  [门禁戳] 本次是部分运行（默认/--only/--live），不写戳")
    except Exception as exc:  # noqa: BLE001  写戳失败不该把一次全绿的套件判红
        print(f"  [门禁戳] 写戳失败（不阻断套件）：{exc}")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
