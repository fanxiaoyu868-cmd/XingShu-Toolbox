# -*- coding: utf-8 -*-
"""C1/H2/H3 修复回归验证脚本。

- C1: win32sched.PRESET_FOREGROUND 常量存在且命中 PRESETS（半角旧字面量不命中）
- H2: gpu_registry._validate_display_name 拦截分号/控制字符/超长
- H3: 审计清单中所有 subprocess.run/Popen/check_output 调用均带 timeout（AST 精确校验）
- H4: tests/ 下所有 subprocess 调用若带 text=True 则必须带 encoding（AST 精确校验）——
      防"GBK 输出被 utf-8 解码 → UnicodeDecodeError 抛在子线程、测试仍绿但 stderr 被吞"

用法: python verify_c1h2h3.py
"""
import ast
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # chudong_toolbox 目录
PKG_ROOT = ROOT.parent  # 包根（含 chudong_toolbox 包）
sys.path.insert(0, str(PKG_ROOT))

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


print("===== C1: 调度预设名常量闭环 =====")
from chudong_toolbox.modules.tweaks import win32sched  # noqa: E402

check("PRESET_FOREGROUND 常量已定义", hasattr(win32sched, "PRESET_FOREGROUND"))
check(
    "常量是 PRESETS 的有效键（全角）",
    win32sched.PRESET_FOREGROUND in win32sched.PRESETS,
)
check(
    "半角旧字面量不在 PRESETS 中（复现旧 Bug 根因）",
    "前台程序优先(推荐)" not in win32sched.PRESETS,
)
# apply_preset 为通用查表（PRESETS），守卫是 `name not in PRESETS`；常量由调用方传入。
check(
    "apply_preset 存在未命中守卫（name not in PRESETS）",
    "name not in PRESETS" in inspect.getsource(win32sched.apply_preset),
)

# 调用方静态检查。
# ⚠ 2026-09-25 更新：常驻优化的启动逻辑从 `main.py` 迁入
# `core/framework/lifecycle.py:84`（新核心框架 F5 启动编排），调用方随之搬家。
# 本检查守的是"调用方必须引用常量、不得写半角字面量"，与文件在哪无关，故跟着改路径；
# ⚠ 2026-09-27 更新：F3 能力索引把 `_do_win32` 从 `oneclick.py` 搬进
# `modules/capabilities.py:49` 的 `win32.foreground`。oneclick 里不再有 `apply_preset`
# 调用（会走下面的"跳过"分支），所以必须把新调用方加进名单，否则这道守卫悄悄失去覆盖面。
# 老位置仍保留：防止有人把字面量塞回去。
CALLERS = (
    "core/framework/lifecycle.py",
    "main.py",
    "modules/oneclick.py",
    "modules/capabilities.py",
)
# ⚠ 2026-09-27 更新：改用 AST 判定"本文件是否真的调用 apply_preset"。
# 原实现用 `"apply_preset" in text` 子串匹配，被 `oneclick.py` 迁移后**仅剩的文档字符串**
# 触发：它已不调用，却因为 docstring 里提到该函数而被判"该用常量"→ 假红。
# 反向更危险：docstring 里写一句 `win32sched.PRESET_FOREGROUND` 就能让真正的裸字面量调用变绿。
# 现在只有 AST 里存在 `apply_preset(...)` 调用才要求常量，且常量必须是属性访问而非注释。
def _ast(path: str):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def _calls_apply_preset(tree) -> bool:
    # 注意 getattr 的默认值是**实参**，会提前求值，不能写成
    # getattr(node, "attr", node.id)。
    return any(
        (n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id) == "apply_preset"
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, (ast.Attribute, ast.Name))
    )


def _refs_preset_constant(tree) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == "PRESET_FOREGROUND"
        for n in ast.walk(tree)
    )


for path in CALLERS:
    tree = _ast(path)
    if not _calls_apply_preset(tree):
        check(f"{path} 不调用 apply_preset（无需常量）", True)
        continue
    check(f"{path} 使用常量", _refs_preset_constant(tree))
    check(f"{path} 不再使用半角字面量", "前台程序优先(推荐)" not in ast.unparse(tree))

print("\n===== H2: GPU 型号伪装写路径已移除确认 =====")
from chudong_toolbox.modules.gpu import gpu_registry  # noqa: E402

check("set_gpu_name 已移除（保留只读 enumerate_gpus）",
      not hasattr(gpu_registry, "set_gpu_name") and callable(getattr(gpu_registry, "enumerate_gpus", None)))

print("\n===== H3: subprocess 调用均带 timeout（AST 精确校验）=====")
AUDIT_FILES = [
    "modules/power/manager.py",
    "modules/tweaks/registry_tweaks.py",
    "modules/gpu/nvidia.py",
    "modules/tweaks/services.py",
    "modules/network/optimizer.py",
    "modules/network/adapter_opt.py",
    "modules/network/qos_policy.py",
]
SUBPROC_NAMES = {"run", "Popen", "check_output", "check_call", "call"}
total_missing = 0
for rel in AUDIT_FILES:
    p = ROOT / rel
    if not p.exists():
        print(f"  [SKIP] {rel} 不存在")
        continue
    tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    missing = []

    class _V(ast.NodeVisitor):
        def visit_Call(self, node):  # noqa: N802
            fn = node.func
            if (
                isinstance(fn, ast.Attribute)
                and isinstance(fn.value, ast.Name)
                and fn.value.id == "subprocess"
                and fn.attr in SUBPROC_NAMES
            ):
                if not any(kw.arg == "timeout" for kw in node.keywords):
                    missing.append(node.lineno)
            self.generic_visit(node)

    _V().visit(tree)
    total_missing += len(missing)
    if missing:
        print(f"  [FAIL] {rel}: {len(missing)} 处缺 timeout（行 {missing}）")
    else:
        print(f"  [PASS] {rel}: 全部 subprocess 调用带 timeout")
check("审计清单中无缺失 timeout 的 subprocess 调用", total_missing == 0)

print("\n===== H4: subprocess 带 text=True 必须带 encoding（AST 精确校验）=====")
# 背景（2026-09-24）：tests/test_unit.py 3 处 mklink 调用用 `text=True` 但未指定
# encoding，Python 默认按 utf-8 解码 mklink 的 **GBK 中文输出** → UnicodeDecodeError。
# 该异常抛在 `subprocess._readerthread` **子线程**里，**不会让测试失败**，
# 但 stderr 被吞 —— 一旦 mklink 真失败，`skipTest(f"...{r.stderr}")` 的失败原因变空，
# 属"静默降级"（与项目铁律冲突）。
# 本机是中文 Windows，外部命令输出普遍是 GBK，故此类隐患面很广。
# 约定：统一 `encoding=CMD_ENCODING, errors=CMD_ERRORS`（见 core/subproc.py）。
H4_FILES = sorted((ROOT / "tests").glob("*.py"))
h4_missing = 0
for p in H4_FILES:
    try:
        tree4 = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    except (SyntaxError, UnicodeDecodeError) as exc:
        print(f"  [SKIP] {p.name}: 无法解析（{exc}）")
        continue
    miss4 = []

    class _V4(ast.NodeVisitor):
        def visit_Call(self, node):  # noqa: N802
            fn = node.func
            if (
                isinstance(fn, ast.Attribute)
                and isinstance(fn.value, ast.Name)
                and fn.value.id == "subprocess"
                and fn.attr in SUBPROC_NAMES
            ):
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                is_text = any(
                    isinstance(kw.get(n), ast.Constant) and kw[n].value is True
                    for n in ("text", "universal_newlines")
                )
                if is_text and "encoding" not in kw:
                    miss4.append(node.lineno)
            self.generic_visit(node)

    _V4().visit(tree4)
    h4_missing += len(miss4)
    if miss4:
        print(f"  [FAIL] {p.name}: {len(miss4)} 处 text=True 缺 encoding（行 {miss4}）")
check("tests/ 下无「text=True 但缺 encoding」的 subprocess 调用", h4_missing == 0)

print(f"\n===== 结果: {passed} 通过 / {failed} 失败 =====")
sys.exit(1 if failed else 0)
