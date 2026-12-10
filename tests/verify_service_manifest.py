# -*- coding: utf-8 -*-
r"""门禁：服务型模块声明与代码事实必须一致（三期 manifest 统一）。

## 为什么需要它

31 个模块里 17 个此前没有任何声明——"它会写系统吗 / 需要管理员吗 / 登记了哪些
F6 操作"只能靠读代码回答。但**只有判据没有声明是空话，只有声明没有判据是摆设**
（ISS-050：没人读的配置键）。本门禁把每条字段变成机器判据，声明与代码不一致就红。

## 判据（逐字段，双向核对）

| 字段 | 判据 |
|---|---|
| （完整性） | `modules/*` 每个目录必须有 `manifest.py` + `SERVICE`，`SERVICE.id == 目录名`，id 无重复 |
| （懒加载契约） | manifest 源码**不得** import panel 或 PySide6（启动期导入，同 PAGE） |
| `writes_system` | 命中写原语 ⇔ 声明 True（双向）。命令式写（sc/schtasks 等静态原语看不见的）必须进 :data:`EXTRA_WRITE_EVIDENCE` 并写理由 |
| `deletes_files` | 命中**限定名**文件原语 ⇔ 声明 True（双向）。口径见下面「删文件取证为什么按限定名」 |
| `uses_external_commands` | 命中外部命令原语或 `import subprocess` / `from ...core.subproc import` ⇔ 声明 True |
| `backup_kind` | `"disk"` ⇔ 有备份原语；`"none"` ⇒ 无备份原语；`"module"` 表示模块自建凭据，不做原语核对（但必须写 notes） |
| `requires_admin` | `writes_system=True` 时**双向**核对（True ⇔ 有管理员引用）；仅 `deletes_files=True` 时只做正向（删自己的临时文件不需要管理员，只读探测里引用 is_admin 也不算） |
| `orchestrates` | 每个目标：模块存在、其自身会写/删、且本模块源码**确实引用**了它 |
| `operations` | 运行时双向：注册表里 module == 本模块的操作 id 必须被声明的某个前缀覆盖；每个声明的前缀至少覆盖一个真实操作 |

## 删文件取证为什么按**限定名**（ISS-169）

原判据只看**标识符/属性名**，于是 `pool.remove(lead)`（列表方法，一个字节都没碰磁盘）
让整门门禁报 `sched: deletes_files=False 与代码事实不符（证据：[remove]）`。
假阳性的代价不是"红一次"：它把人推向**把 `deletes_files` 改成 True 好让门禁绿**，
而那正好是把假的机器行为写进自述声明 —— 声明一旦说谎，依赖它的所有面
（权限提示、审计、危险度排序、`orchestrates` 的"目标自身会写/删"这条）都跟着说谎。
同一个名字口径也**漏报**另一头：`getattr(os, "rem" + "ove")` 这类真删除看不见。

收紧后的规则（判据只有这一个出处，`_file_evidence()`）：

* `rmtree` / `unlink` / `copy2` / `copytree` / `MoveFileEx` —— 名字本身不歧义，见到就算；
* `remove` / `move` —— **歧义名**（list/set/dict 的常规方法；`move` 还是 Qt 控件的方法，
  `widget.move(x, y)` 与磁盘无关），只有**根名认得是文件系统行为体**才算：
  `os.remove` / `shutil.move` / 别名 `import os as _os` 之后的 `_os.remove` /
  `Path(p).unlink()` 这种链，以及 `from os import remove` 之后的裸 `remove(p)`；
* 被放过的歧义名**不静默**：`facts()["file_ambiguous"]` 收着，`main()` 打印放行清单，
  `check()` 的报错文案也带上它 —— 收紧一个口径若不留痕，下一个读代码的人只会以为"没发生过"。

## 阳性对照（判据必须有判别力）

合成模块喂已知坏形状：声明 False 但代码里写注册表 / 声明 True 但代码干净 /
manifest 里 `import subprocess as _x` 也不许放过（外部命令判据认导入形态）。
删文件那条**双向都要**：`os.remove` / `Path().unlink` / 别名 `_os.remove` /
`from shutil import rmtree` 必须仍被抓到，`pool.remove` / `self.move` / `widget.move`
必须不再被抓，且"只写歧义名却声明 `deletes_files=True`"仍然要红。

用法::

    PY="python"
    "$PY" tests/verify_service_manifest.py
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO.parent))
sys.path.insert(0, str(HERE))

MODULES = REPO / "modules"
PKG = "chudong_toolbox"

#: 写系统原语（注册表 / 受保护写）。`save_backup` **不在**此列——它写的是数据目录
#: 里的备份，不是系统状态（备份原语另见 BACKUP_PRIMITIVES）。
WRITE_PRIMITIVES = frozenset({
    "write_value", "delete_value", "SetValueEx", "DeleteValue", "DeleteKey",
    "CreateKey", "WriteTxn", "run_txn_apply", "run_txn_restore",
})
#: 备份/恢复凭据原语（`run_txn_*` 是 rt/_common 的"带备份的写"，peripheral 等经它落盘）。
BACKUP_PRIMITIVES = frozenset({"backup_value", "save_backup", "WriteTxn",
                               "run_txn_apply", "run_txn_restore"})
#: 文件删除/移动原语。⚠ **这张表只回答"哪些名字可能与磁盘有关"，不回答"这是删除"**——
#: 后者由 :func:`_file_evidence` 按限定名判（ISS-169：`remove` / `move` 是歧义名）。
FILE_PRIMITIVES = frozenset({
    "remove", "rmtree", "unlink", "move", "MoveFileEx", "copytree", "copy2",
})
#: 歧义名：集合/列表也有 `remove`，Qt 控件也有 `move`。按名字取证会把它们算成删文件。
AMBIGUOUS_FILE_NAMES = frozenset({"remove", "move"})
#: 认得的文件系统行为体根名（别名与 `from … import …` 在 :func:`_fs_scope` 里补进来）。
FS_ROOTS = frozenset({"os", "shutil", "pathlib", "Path", "WindowsPath"})
#: 哪些顶层包算文件系统模块（用来把 `import os as _os` / `from shutil import rmtree` 认出来）。
FS_MODULES = frozenset({"os", "shutil", "pathlib"})
#: 外部命令原语。
EXT_COMMAND_NAMES = frozenset({
    "subprocess", "Popen", "run_cmd", "run_cmd_text", "_run_sc", "_ps",
    "check_output", "run_powershell",
})
#: 管理员引用形态（含 `_hklm_dword_elevated` 这类带 elevat 的自建包装）。
ADMIN_NAMES = frozenset({
    "is_admin", "NEED_ADMIN", "NEED_ADMIN_MSG", "admin_msg",
    "run_elevated", "run_elevated_if_needed",
})

#: 命令式写的显式登记：静态原语看不见（sc / schtasks 经子进程执行），
#: 每条必须写清"写什么、经什么命令"。**只进这一张表，不许在判定函数里特判模块名。**
EXTRA_WRITE_EVIDENCE: dict[str, str] = {
    # 键 = 模块 id。服务引擎住在 tweaks 包内（modules/tweaks/services.py），
    # 页面模块 modules/services 只是外壳——这条正是本轮盘点抓出来的结构事实。
    "tweaks": "经 `sc config <name> start=` 改服务启动类型"
              "（modules/tweaks/services.py，命令式写）",
    "tasks": "经计划任务命令行写任务状态（命令式写）",
    # 第 15 页是**薄壳**：真正的写发生在 modules/sched 的执行器里，
    # 页面调用的是 `engine.apply_compiled` / `threads.pin_main_thread` 这类
    # 自定义函数名 —— 静态原语表看不见它们（它们本来也不是注册表里的动词）。
    # 走 EXTRA_WRITE_EVIDENCE 这条登记通道，而不是把 writes_system 谎报成 False
    # （那个字段是给管理员闸门与风险路由用的，谎报等于把写系统的页面放行到无权限路径）。
    "corex": "经 modules/sched 的执行器写系统状态：`engine.apply_compiled`"
              "（进程亲和性 / CPU Sets / 优先级）与 `threads.pin_main_thread`"
              "（线程 CPU Set 集合）与 `reserve.apply_reserved`"
              "（保留域：把核从每个非保护进程的允许集合里摘掉）；改动前原值由这三个执行器自己落盘",
}


def _module_dirs() -> list[str]:
    """模块目录：有 ``__init__.py`` 或 ``manifest.py`` 的都算。

    ⚠ 不能只认 ``__init__.py``：``modules/feedback`` 是命名空间包（无 __init__），
    只认那一项会让它**静默漏出覆盖面**（本门禁第一版就漏了 1 个模块，分母 30/31）。
    """
    return sorted(
        d for d in os.listdir(MODULES)
        if os.path.isdir(MODULES / d) and not d.startswith("__")
        and ((MODULES / d / "__init__.py").is_file()
             or (MODULES / d / "manifest.py").is_file())
    )


def _py_files(mid: str) -> list[Path]:
    d = MODULES / mid
    return sorted(p for p in d.rglob("*.py") if p.is_file())


def _names(tree: ast.AST) -> set[str]:
    """源码里出现过的标识符 / 属性名 / 导入名（含 asname）。"""
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            out.add(n.attr)
        elif isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Import):
            for a in n.names:
                out.add((a.asname or a.name).split(".")[0])
                out.add(a.name.split(".")[-1])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                out.add(a.asname or a.name)
            if n.module:
                out.add(n.module.split(".")[-1])
    return out


def _root_name(node) -> str | None:
    """调用链最左边的名字：`_os.remove` → `_os`，`Path(p).unlink` → `Path`。

    穿过 `Attribute` / `Subscript` / `Call` 三种中间形状 —— 只穿 `Attribute` 的话
    `Path(p).unlink()` 的根会是那个 Call 本身（没有 `id`），真删除就被放过了。
    """
    while True:
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return getattr(node, "id", None)


def _fs_scope(tree) -> tuple[set[str], set[str]]:
    """本文件的 (可当文件系统根的别名集合, 从 os/shutil/pathlib **直接导入的名字**集合)。

    只扫当前文件的 AST，不做跨文件类型推断：判据要能被读代码的人一眼复核，
    "这个 `remove` 的接收者是什么类型"在这台机器上是推不准的，
    推不准的时候宁可放行并留痕（`file_ambiguous`），也不要逼作者去改声明字段。
    """
    roots: set[str] = set(FS_ROOTS)
    direct: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] in FS_MODULES:
                    roots.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[0] in FS_MODULES:
                for a in n.names:
                    roots.add(a.asname or a.name)
                    direct.add(a.name)
    return roots, direct


def _file_evidence(tree) -> tuple[set[str], set[str]]:
    """返回 (算作删/移文件的证据, 因歧义被放过的名字)。全仓只有这一处判这个。"""
    roots, direct = _fs_scope(tree)
    hits: set[str] = set()
    skipped: set[str] = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        fn = n.func
        if isinstance(fn, ast.Attribute):
            if fn.attr not in FILE_PRIMITIVES:
                continue
            if fn.attr in AMBIGUOUS_FILE_NAMES and _root_name(fn.value) not in roots:
                skipped.add(fn.attr)
                continue
            hits.add(fn.attr)
        elif isinstance(fn, ast.Name) and fn.id in FILE_PRIMITIVES:
            # 裸名调用：只有 `from os import remove` 这类**直接导入**才证明它是磁盘动作
            (hits if fn.id in direct else skipped).add(fn.id)
    return hits, skipped


def facts(mid: str, *, files: list[Path] | None = None,
          extra_texts: dict[str, str] | None = None) -> dict[str, set[str]]:
    """扫描一个模块的事实：写 / 备份 / 文件 / 外命令 / 管理员 引用集合。"""
    f: dict[str, set[str]] = {"write": set(), "backup": set(), "file": set(),
                              "ext": set(), "admin": set(), "file_ambiguous": set()}
    texts: list[str] = []
    for p in (files if files is not None else _py_files(mid)):
        texts.append(p.read_text(encoding="utf-8"))
    for t in (extra_texts or {}).values():
        texts.append(t)
    for text in texts:
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            raise SystemExit(f"解析失败（{mid}）：{exc}")
        ns = _names(tree)
        hits, skipped = _file_evidence(tree)
        f["write"] |= ns & WRITE_PRIMITIVES
        f["backup"] |= ns & BACKUP_PRIMITIVES
        f["file"] |= hits
        f["file_ambiguous"] |= skipped
        f["ext"] |= ns & EXT_COMMAND_NAMES
        f["admin"] |= ns & ADMIN_NAMES
        f["admin"] |= {x for x in ns if "elevat" in x.lower()}
        if "subprocess" in ns or "subproc" in ns:
            f["ext"].add("subprocess")
    return f


def check(desc, f: dict[str, set[str]]) -> list[str]:
    """返回违规列表（空 = 声明与事实一致）。"""
    bad: list[str] = []
    wrote = bool(f["write"]) or desc.id in EXTRA_WRITE_EVIDENCE
    if desc.writes_system != wrote:
        ev = sorted(f["write"]) or ([EXTRA_WRITE_EVIDENCE[desc.id]] if desc.id in EXTRA_WRITE_EVIDENCE else ["无"])
        bad.append(f"writes_system={desc.writes_system} 与代码事实不符（证据：{ev}）")

    deleted = bool(f["file"])
    if desc.deletes_files != deleted:
        hint = (f"；另有歧义名 {sorted(f['file_ambiguous'])} **未计入**"
                f"（`remove`/`move` 要限定名才算，见文件头 ISS-169 口径）"
                if f.get("file_ambiguous") else "")
        bad.append(f"deletes_files={desc.deletes_files} 与代码事实不符"
                   f"（限定名证据：{sorted(f['file']) or '无'}）{hint}")

    used_ext = bool(f["ext"])
    if desc.uses_external_commands != used_ext:
        bad.append(f"uses_external_commands={desc.uses_external_commands} 与代码事实不符"
                   f"（证据：{sorted(f['ext']) or '无'}）")

    has_backup = bool(f["backup"])
    if desc.backup_kind == "disk" and not has_backup:
        bad.append("backup_kind='disk' 但代码里没有备份原语")
    if desc.backup_kind == "none" and has_backup:
        bad.append(f"backup_kind='none' 但代码里有备份原语：{sorted(f['backup'])}")
    if desc.backup_kind == "module" and not desc.notes:
        bad.append("backup_kind='module'（模块自建凭据）必须在 notes 里写清凭据落点")

    admin_used = bool(f["admin"])
    if desc.writes_system:
        if desc.requires_admin != admin_used:
            bad.append(f"requires_admin={desc.requires_admin} 与代码事实不符"
                       f"（写系统模块必须双向一致；证据：{sorted(f['admin']) or '无'}）")
    elif desc.deletes_files and desc.requires_admin and not admin_used:
        bad.append("requires_admin=True 但代码里没有任何管理员检查引用")
    return bad


def check_manifest_contract(mid: str) -> list[str]:
    """manifest 自身的契约：不得 import panel / PySide6（启动期导入）。"""
    p = MODULES / mid / "manifest.py"
    if not p.is_file():
        return [f"{mid}: 缺少 manifest.py（每个模块必须有自描述声明）"]
    text = p.read_text(encoding="utf-8")
    bad: list[str] = []
    for tok in ("PySide6", "modules.panel", ".panel"):
        if f"import {tok}" in text or f"from {tok}" in text:
            bad.append(f"{mid}: manifest 里出现 {tok} 导入（违反懒加载契约）")
    if "SERVICE = " not in text and "SERVICE=" not in text:
        bad.append(f"{mid}: manifest 没有 SERVICE 声明")
    return bad


def _load_service(mid: str):
    import importlib

    mod = importlib.import_module(f"{PKG}.modules.{mid}.manifest")
    return getattr(mod, "SERVICE", None)


def _controls() -> tuple[bool, str]:
    """阳性对照：合成坏形状必须被抓。"""
    from chudong_toolbox.core.framework.descriptor import ServiceDescriptor

    clean = facts("audit", files=[], extra_texts={"t": "x = 1\n"})
    d_clean = ServiceDescriptor(id="audit")
    ok_clean = not check(d_clean, clean)

    dirty = facts("x", files=[], extra_texts={
        "t": "from ...core.registry import write_value\nwrite_value(0, 'a', 'b', 1, 4)\n"})
    d_false = ServiceDescriptor(id="audit")           # 声明 False 但写注册表
    caught_write = bool(check(d_false, dirty))

    d_true = ServiceDescriptor(id="audit", writes_system=True)
    caught_overclaim = bool(check(d_true, clean))                # 声明 True 但代码干净

    imp = facts("y", files=[], extra_texts={"t": "import subprocess as _s\n"})
    d_ext = ServiceDescriptor(id="audit")
    caught_import_form = bool(check(d_ext, imp))                 # 别名的导入形态也要认

    # 删文件取证（ISS-169）**两个方向都要**：真删除仍被抓，歧义名不再被抓。
    # 只测一个方向的收紧等于把假阳性换成假阴性 —— 后者更贵，因为它从此不再报错。
    real = facts("r", files=[], extra_texts={
        "a": "import os\nos.remove(p)\n",
        "b": "from pathlib import Path\nPath(p).unlink()\n",
        "c": "import os as _os\n_os.remove(p)\n",                      # 别名
        "d": "from shutil import rmtree\nrmtree(d)\n",                  # 直接导入的裸名
        "e": "import shutil\nshutil.move(a, b)\n",                      # 歧义名 + 限定根
    })
    caught_real = {"remove", "unlink", "rmtree", "move"} <= real["file"]
    fake = facts("f", files=[], extra_texts={
        "a": "pool.remove(lead)\n",                                     # 列表方法
        "b": "self.move(0, 0)\n",                                       # 对象方法
        "c": "widget.move(x, y)\n",                                     # Qt 控件
        "d": "seen.remove(k)\n",
    })
    caught_ambiguity_ignored = (not fake["file"]
                                and fake["file_ambiguous"] == {"remove", "move"})
    # 收紧之后仍要拦住说谎：只写歧义名却声明 deletes_files=True ⇒ 必须红
    d_del = ServiceDescriptor(id="audit", deletes_files=True)
    caught_overclaim_on_ambiguous = bool(check(d_del, fake))

    ok = (ok_clean and caught_write and caught_overclaim and caught_import_form
          and caught_real and caught_ambiguity_ignored
          and caught_overclaim_on_ambiguous)
    return (ok, f"干净放行={ok_clean} 漏声明被抓={caught_write} "
                f"过度声明被抓={caught_overclaim} 别名导入被抓={caught_import_form} "
                f"真删除仍被抓={caught_real} 歧义名放行={caught_ambiguity_ignored} "
                f"歧义名谎报被抓={caught_overclaim_on_ambiguous}")


def main() -> int:
    ok, detail = _controls()
    print("== 前提：判据必须有判别力 ==")
    print(f"  [{'PASS' if ok else 'FAIL'}] 阳性对照 — {detail}")
    if not ok:
        print("SUMMARY pass=0 fail=1")
        return 1

    dirs = _module_dirs()
    if len(dirs) < 20:
        raise SystemExit(f"只见到 {len(dirs)} 个模块目录，覆盖面塌了，拒绝给结论")

    print(f"\n== 逐模块声明 ↔ 代码事实（{len(dirs)} 个） ==")
    problems: list[str] = []
    services: dict[str, object] = {}
    amb_notes: list[str] = []
    for mid in dirs:
        problems.extend(check_manifest_contract(mid))
        desc = _load_service(mid)
        if desc is None:
            continue
        services[mid] = desc
        if desc.id != mid:
            problems.append(f"{mid}: SERVICE.id={desc.id!r} 与目录名不符")
        f = facts(mid)
        if f["file_ambiguous"]:
            # 收紧过的口径必须**留痕**：不留痕的话，下一个读代码的人只会以为
            # "这些名字在这个仓里没出现过"，而放过它们的理由也一起消失了。
            amb_notes.append(f"{mid}: {sorted(f['file_ambiguous'])}")
        problems.extend([f"{mid}: {m}" for m in check(desc, f)])
    if len(services) != len(dirs):
        problems.append(f"只有 {len(services)} 个模块有 SERVICE，磁盘上有 {len(dirs)} 个")
    print(f"  歧义名放行（不计入 deletes_files）：{len(amb_notes)} 个模块 / 受检 {len(dirs)} 个 "
          f"{amb_notes or '—— 受检模块里没有这类裸调用（口径是前瞻性的，不因为今天没有就删掉）'}")

    print("\n== orchestrates：声明的编排目标必须存在、会写、且真被引用 ==")
    for mid, desc in sorted(services.items()):
        for tgt in getattr(desc, "orchestrates", ()):
            t = services.get(tgt)
            if t is None:
                problems.append(f"{mid}: 编排目标 {tgt} 不存在")
                continue
            if not (t.writes_system or t.deletes_files):
                problems.append(f"{mid}: 编排目标 {tgt} 自身不写也不删，声明它没有意义")
            src = "\n".join(p.read_text(encoding="utf-8") for p in _py_files(mid))
            if f"..{tgt}" not in src and f"modules.{tgt}" not in src:
                problems.append(f"{mid}: 声明编排 {tgt}，但源码里找不到对它的引用")

    print("\n== operations：运行时注册表双向核对 ==")
    from chudong_toolbox.modules import runtime_bindings  # noqa: F401  接线（其它模块依赖）

    runtime_bindings.register()
    import importlib

    # 提供 F6 操作的模块必须在**这里**被导入（操作登记发生在模块导入期）。
    for qual in ("modules.power.unlock", "modules.network.optimizer",
                 "modules.tweaks.services", "modules.tweaks.win32sched"):
        importlib.import_module(f"{PKG}.{qual}")
    from chudong_toolbox.core.framework.operation import (
        get_operation, registered_operations,
    )

    by_module: dict[str, list[str]] = {}
    for op_id in registered_operations():
        op = get_operation(op_id)
        by_module.setdefault(str(getattr(op, "module", "")), []).append(op_id)
    for mid, desc in sorted(services.items()):
        # op.module 书写为仓内相对点路（"modules.power.unlock"），不带包名前缀——
        # 这里按同一口径匹配，否则永远匹配不上（会伪装成"注册表里没有操作"）。
        prefix = f"modules.{mid}"
        ids = sorted(i for m, lst in by_module.items()
                     if m == prefix or m.startswith(prefix + ".")
                     for i in lst)
        declared = tuple(getattr(desc, "operations", ()))
        for i in ids:
            if not any(i.startswith(p) for p in declared):
                problems.append(f"{mid}: 操作 {i} 已登记但未在 SERVICE.operations 里声明")
        for p in declared:
            if not any(i.startswith(p) for i in ids):
                problems.append(f"{mid}: 声明了操作前缀 {p!r} 但注册表里没有匹配的操作")

    if problems:
        print(f"\n共 {len(problems)} 处不一致：")
        for p in problems:
            print(f"  ✗ {p}")
        print("⇒ 改代码或改声明，二选一；声明不许当注释用。")
        print(f"SUMMARY pass=0 fail={len(problems)}")
        return 1
    print(f"\n{len(services)} 个模块声明与代码事实一致（字段级双向核对）")
    print("SUMMARY pass=1 fail=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
