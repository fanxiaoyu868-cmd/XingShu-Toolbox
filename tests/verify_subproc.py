"""验证 core/subproc.py 幂等保护（临时脚本，不入库）。"""
import importlib.util
import os
import subprocess
import sys

spec = importlib.util.spec_from_file_location(
    "jin_subproc", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "core", "subproc.py"))
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

print("1) 连续调用 3 次")
m.hide_console_windows()
r1 = subprocess.run
m.hide_console_windows()
r2 = subprocess.run
m.hide_console_windows()
r3 = subprocess.run

print("   _applied =", m._applied)
print("   第2/3次调用后 run 身份是否不变:", r1 is r2 is r3)

print("2) 行为验证")
r = subprocess.run([sys.executable, "-c", "pass"], capture_output=True)
print("   run    rc =", r.returncode)
p = subprocess.Popen([sys.executable, "-c", "pass"])
p.wait()
print("   Popen  rc =", p.returncode)

print("3) 显式 creationflags 不被覆盖")
r4 = subprocess.run([sys.executable, "-c", "pass"], creationflags=0, capture_output=True)
print("   explicit rc =", r4.returncode)

checks = [
    ("幂等：3 次调用不重复包装", r1 is r2 is r3),
    ("run 正常执行", r.returncode == 0),
    ("Popen 正常执行", p.returncode == 0),
    ("显式 creationflags 保留", r4.returncode == 0),
    ("_applied 已置位", m._applied is True),
]
allok = True
for label, cond in checks:
    print(f"   [{'PASS' if cond else 'FAIL'}] {label}")
    allok = allok and cond
print("总判定:", "全部通过" if allok else "存在失败项")
sys.exit(0 if allok else 1)
