"""验证 TaskWorker 端到端 task_id 关联。

PySide6 未安装在当前环境，故注入最小 Qt 桩模块：
仅替换 QThread/Signal，真实加载并执行 chudong_toolbox/core/worker.py 与 log.py。
"""
import os
import shutil
import sys
import tempfile

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# ---- 1. 构造 PySide6 桩 ----
stub = tempfile.mkdtemp(prefix="qtpystub_")
pkg = os.path.join(stub, "PySide6")
os.makedirs(pkg)
with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
    f.write("")
with open(os.path.join(pkg, "QtCore.py"), "w", encoding="utf-8") as f:
    # 复现 PySide6 语义：槽函数形参可少于信号实参，多余实参被自动截断。
    f.write(
        "import inspect\n"
        "\n"
        "class Signal:\n"
        "    def __init__(self, *t): self._slots = []\n"
        "    def connect(self, s): self._slots.append(s)\n"
        "    def emit(self, *a):\n"
        "        for s in list(self._slots):\n"
        "            try:\n"
        "                params = [p for p in inspect.signature(s).parameters.values()\n"
        "                          if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]\n"
        "                s(*a[:len(params)])\n"
        "            except (ValueError, TypeError):\n"
        "                s(*a)\n"
        "\n"
        "class QThread:\n"
        "    def __init__(self, *a, **k): pass\n"
        "    def start(self): self.run()\n"
    )

# ---- 2. 日志重定向到临时目录 ----
tmp = tempfile.mkdtemp(prefix="jinworker_")
os.environ["LOCALAPPDATA"] = tmp

sys.path.insert(0, stub)
sys.path.insert(0, BASE)

from chudong_toolbox.core import worker  # noqa: E402
from chudong_toolbox.core.log import current_task_id, get_logger  # noqa: E402

log = get_logger()
log.info("UI thread before dispatch")


def ok_job():
    log.info("ok_job running")
    return 42


def bad_job():
    log.info("bad_job about to fail")
    raise ValueError("boom")


state = {}

w1 = worker.TaskWorker(ok_job)
w1.finished.connect(lambda r: state.__setitem__("ok", r))
w1.run()  # 同步执行，等价于 start() 触发的 run()

w2 = worker.TaskWorker(bad_job)
w2.error.connect(lambda e: state.__setitem__("err", "captured"))
w2.run()

log.info("UI thread after dispatch")

print("=" * 64)
print("信号回调状态:", state)
print("主线程 current_task_id =", current_task_id())

path = os.path.join(tmp, "烬工具箱", "logs", "jin.log")
with open(path, encoding="utf-8") as f:
    content = f.read()
print()
print("日志内容:")
print(content)

print("=" * 64)
print("断言:")
lines = [l for l in content.splitlines() if l.strip()]


def find(sub):
    return [l for l in lines if sub in l]


def tid(line):
    return line.split("task=")[1].split(":")[0]


ok_l, bad_l, fail_l = find("ok_job running"), find("bad_job about to fail"), find("TaskWorker task failed")
checks = [
    ("ok_job 产生日志", len(ok_l) == 1),
    ("bad_job 产生日志", len(bad_l) == 1),
    ("异常被记录为 TaskWorker task failed", len(fail_l) == 1),
    ("finished 信号返回结果 42", state.get("ok") == 42),
    ("error 信号被触发", state.get("err") == "captured"),
]
if ok_l and bad_l and fail_l:
    t_ok, t_bad, t_fail = tid(ok_l[0]), tid(bad_l[0]), tid(fail_l[0])
    print(f"   ok_job task={t_ok} | bad_job task={t_bad} | 失败日志 task={t_fail}")
    checks += [
        ("ok_job task_id 非空且非 '-'", t_ok not in ("-", "")),
        ("bad_job 与其失败日志 task_id 一致（关键）", t_bad == t_fail),
        ("两个 worker 的 task_id 不同", t_ok != t_bad),
    ]
checks += [
    ("worker 执行后主线程 task 还原为 '-'", any("task=-" in l for l in lines)),
    ("无 logging 格式化错误", "--- Logging error ---" not in content),
]

allok = True
for label, cond in checks:
    print(f"   [{'PASS' if cond else 'FAIL'}] {label}")
    allok = allok and cond

print()
print("总判定:", "全部通过" if allok else "存在失败项")

shutil.rmtree(stub, ignore_errors=True)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(0 if allok else 1)
