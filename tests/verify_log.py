"""验证 core/log.py 与 core/worker.py 的 task_id 关联改造（临时脚本，不入库）。"""
import importlib.util
import os
import sys
import tempfile
import threading

tmp = tempfile.mkdtemp(prefix="jinlog_")
os.environ["LOCALAPPDATA"] = tmp  # 重定向日志，避免污染真实日志

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

# 按文件路径加载 core/log.py：绕开 Qt，但**模块名必须是完整点号名**——
# log.py 自 ISS-056 起 `from .paths import local_appdata`，叫 "jinlog" 这种
# 无包名的话相对导入会 ImportError（attempted relative import with no known parent package）。
_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.basename(_REPO_DIR) != "chudong_toolbox" and "chudong_toolbox" not in sys.modules:
    _pkg_spec = importlib.util.spec_from_file_location(
        "chudong_toolbox",
        os.path.join(_REPO_DIR, "__init__.py"),
        submodule_search_locations=[_REPO_DIR],
    )
    if _pkg_spec and _pkg_spec.loader:
        _pkg = importlib.util.module_from_spec(_pkg_spec)
        sys.modules["chudong_toolbox"] = _pkg
        _pkg_spec.loader.exec_module(_pkg)
_LOG_PY = os.path.join(_REPO_DIR, "core", "log.py")
spec = importlib.util.spec_from_file_location(
    "chudong_toolbox.core.log",
    _LOG_PY,
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

log = m.get_logger()

print("=" * 60)
print("1) Handler 类型与轮转配置")
h = log.handlers[0]
print("   handler      :", type(h).__name__)
print("   maxBytes     :", getattr(h, "maxBytes", None))
print("   backupCount  :", getattr(h, "backupCount", None))
print("   formatter fmt:", h.formatter._fmt)
print("   filters      :", [type(f).__name__ for f in h.filters])

print()
print("2) 并发任务隔离测试（3 个线程各自绑定 task_id）")
log.info("main-thread message (task 应为 -)")

ids = {}


def work(name):
    tok = m.set_task_id(m.new_task_id())
    ids[name] = m.current_task_id()
    try:
        for i in range(2):
            log.info("%s step %d", name, i)
    finally:
        m.reset_task_id(tok)


ts = [threading.Thread(target=work, args=(f"task{i}",)) for i in range(3)]
for t in ts:
    t.start()
for t in ts:
    t.join()

log.info("after tasks (task 应恢复为 -)")
print("   各线程 task_id:", ids)
print("   是否互不相同  :", len(set(ids.values())) == 3)

print()
print("3) 实际日志内容")
path = os.path.join(tmp, "烬工具箱", "logs", "jin.log")
with open(path, encoding="utf-8") as f:
    content = f.read()
print(content)

print("=" * 60)
print("4) 断言")
ok = True


def check(label, cond):
    global ok
    print(f"   [{'PASS' if cond else 'FAIL'}] {label}")
    ok = ok and cond


check("handler 为 RotatingFileHandler", type(h).__name__ == "RotatingFileHandler")
check("maxBytes == 2MB", getattr(h, "maxBytes", None) == 2 * 1024 * 1024)
check("backupCount == 3", getattr(h, "backupCount", None) == 3)
check("格式含 threadName", "%(threadName)s" in h.formatter._fmt)
check("格式含 task_id", "%(task_id)s" in h.formatter._fmt)
check("主线程日志 task=-", "task=-" in content)
check("3 个 task_id 互不相同", len(set(ids.values())) == 3)
for name, tid in ids.items():
    check(f"{name} 的两行日志均带 task={tid}", content.count(f"task={tid}") == 2)
check("无 AttributeError/格式化错误", "--- Logging error ---" not in content)

print()
print("总判定:", "全部通过" if ok else "存在失败项")
print("临时日志目录:", tmp)
