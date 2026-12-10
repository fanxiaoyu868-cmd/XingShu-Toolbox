# -*- coding: utf-8 -*-
"""门禁：UI 层的**不可逆操作**必须有二次确认（``core/ui.confirm``）。

来源（2026-10-04）：``modules/cleanup/panel.py`` 有两个入口漏了 confirm ——
  * ``_empty_recycle``（清空回收站）：永久删除且无法恢复；
  * ``_run_component_cleanup``（WinSxS 组件商店清理）：不可回退，且**还缺 is_admin**。
同文件的 ``_do_clean`` 本就有 confirm，说明是「漏了一个」而非设计取舍 ——
靠人眼逐个 panel 复查必然再漏，所以把判据写成扫描留下。

判据（刻意保守：宁可漏报，也不要噪到被人绕过）：
* **不可逆动作** = ``DANGER`` 里登记的删除/清空/清理/还原类函数名。
  识别**三种引用形态**（v1.2.72 补齐）：① 直接调用 ``clean(ids)``；
  ② 作为参数传递 ``run_task(empty_recycle_bin, ...)``——这是最初漏掉 ``_empty_recycle`` 的原因；
  ③ **带前缀的属性调用** ``nvdrs.delete_settings(...)`` / ``prof.apply_profile(...)``。
  第 ③ 类此前**完全看不见**，而本文件一直声称覆盖了两种形态——"能力写在 docstring 里、
  没写在代码里"正是门禁最危险的失效形状（现场对照：同一份代码 Name-only 5 处，
  Name+Attribute 10 处）。
* **确认痕迹** = 同一方法体内出现 ``confirm`` 名字（含 ``from ...core.ui import confirm``）。
* 只检查**类方法级**函数（``ClassDef`` 的直接子节点）—— 方法内部的嵌套函数
  （如 ``_do_clean`` 里的 ``work``）不单独判定，否则会误报（confirm 在外层）。

用法::

    PY="python"
    "$PY" tests/verify_ui_confirm.py      # 退出码 0 = 所有不可逆入口都有确认
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # chudong_toolbox/

#: 不可逆 / 高风险动作：删除、清空、清理、还原、重放。
#: 新增此类入口时，把它登记到这里 —— 否则本守卫看不见它。
DANGER = {
    "empty_recycle_bin",        # 清空回收站（永久删除）
    "clean_component_store",    # WinSxS 组件商店清理（不可回退）
    "clean",                    # 白名单目录清理（永久删除）
    "restore_all",              # 一键还原全部优化
    "reapply_optimizations",    # 重放优化（改系统）
    "restore_system_proxy",     # 还原系统代理（写 HKCU）
    "delete_settings",          # 删除驱动设置
    # v1.2.72（任务 I 挂载后补）：
    "apply_profile",            # 按配置档批量写系统（多卡循环，单项失败不回滚）
    "export_driver",            # 往用户盘写数 GiB；误触代价与按钮分量不对等，故也要求确认
    "delete_scheme",            # 删电源方案（若将来提供）
}

#: 已知豁免：``类.方法`` → 理由。**每一条都要能被读回代码验证**，不是为了让门禁变绿。
ALLOWED: dict[str, str] = {
    # 预览：走的是 ``gs.apply_profile(p, dry_run=True)``，只列步骤不写系统。
    "DashboardPanel._gs_preview_sel": "dry_run=True 预览，不触碰系统",
}

passed = 0
failed = 0


def check(name: str, cond: bool) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}")


def call_names(fn) -> set[str]:
    """一个方法里出现的**被调用者名字**，覆盖三种形态：裸名、属性调用、把函数当参数传。"""
    out: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
    return out


def scan_method(fn):
    """返回 ``(命中的不可逆动作, 方法体内有没有 confirm)``。"""
    names = call_names(fn)
    return sorted(names & DANGER), ("confirm" in names)


print("===== 不可逆 UI 入口必须二次确认（AST 精确校验）=====")
panels = sorted(ROOT.glob("modules/**/panel.py"))
print(f"  扫描 {len(panels)} 个 panel.py")

sites: list[tuple[str, str, str, list[str], bool]] = []   # (文件, 类, 方法, 命中动作, 有confirm)
for p in panels:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    except (SyntaxError, UnicodeDecodeError) as exc:
        print(f"  [SKIP] {p.relative_to(ROOT)}: 无法解析（{exc}）")
        continue
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:                      # 仅类直接子节点 = 方法级
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            hit, has_confirm = scan_method(fn)
            if hit:
                sites.append((p.relative_to(ROOT).as_posix(), cls.name, fn.name,
                              hit, has_confirm))

unconfirmed = [s for s in sites if not s[4] and f"{s[1]}.{s[2]}" not in ALLOWED]
for rel, cls, meth, hit, ok in sites:
    tag = "✓" if ok else ("○豁免" if f"{cls}.{meth}" in ALLOWED else "✗")
    print(f"  [{tag}] {rel}::{cls}.{meth} → {hit}")

check(f"发现 {len(sites)} 个不可逆 UI 入口（用于自证扫描生效）", len(sites) > 0)

# 阳性对照：**属性形态**的危险调用必须被抓到，且带 confirm 的版本必须放过。
# 没有这一段，"扩到 Attribute"这件事只是我的一句声明。
PROBE_BAD = """
class ProbePanel:
    def _do_bad(self):
        from ..gpu import nvdrs
        nvdrs.delete_settings("a.exe", "p", [1, 2])
"""
PROBE_GOOD = """
class ProbePanel2:
    def _do_good(self):
        from ...core.ui import confirm
        from ..gpu import nvdrs
        if not confirm(self, "确认", "要删哦"):
            return
        nvdrs.delete_settings("a.exe", "p", [1, 2])
"""
hits_bad = scan_method(ast.parse(PROBE_BAD).body[0].body[0])[0]
hits_good, ok_good = scan_method(ast.parse(PROBE_GOOD).body[0].body[0])
if not hits_bad:
    failed += 1
    print("  [FAIL] 阳性对照：属性调用 nvdrs.delete_settings(...) 没被识别成不可逆入口")
else:
    passed += 1
    print(f"  [PASS] 阳性对照：属性调用被识别（{hits_bad}）")
if not (hits_good and ok_good):
    failed += 1
    print("  [FAIL] 阳性对照失效：合法写法应「识别到危险调用 + 看到 confirm」"
          f"（实际 hit={hits_good}, confirm={ok_good}）")
else:
    passed += 1
    print(f"  [PASS] 合法写法（属性调用 + confirm）被正确判为已确认 (hit={hits_good})")
check(f"豁免清单每条都真的对应一个站点（{len(ALLOWED)} 条）",
      all(any(f"{c}.{m}" == k for _r, c, m, _h, _ok in sites) for k in ALLOWED))
check(
    f"全部不可逆入口都有二次确认（未确认 {len(unconfirmed)} 个）",
    not unconfirmed,
)
if unconfirmed:
    for rel, cls, meth, hit, _ok in unconfirmed:
        print(f"    ✗ {rel}::{cls}.{meth} 调用了 {hit} 但没有 confirm —— "
              f"不可逆操作必须二次确认（AGENTS.md §4）")

print(f"\n===== 结果: {passed} 通过 / {failed} 失败 =====")
sys.exit(1 if failed else 0)
