"""核心调度台功能声明（v2.2 并入「电源与调度」中心页签，不再单列导航页）。"""
# --- 服务型声明 ---
from ...core.framework.descriptor import ServiceDescriptor

SERVICE = ServiceDescriptor(
    id="corex",
    writes_system=True,
    deletes_files=False,
    requires_admin=True,
    uses_external_commands=False,
    # 凭据不住在本模块：改动前原值由执行器自己落盘 —— 进程侧
    # `modules/sched/engine.py::_STATE_PATH`（sched_state.json）、
    # 线程侧 `modules/sched/threads.py::_STATE_PATH`（sched_thread_state.json）。
    # 页面只是调用方，所以这里是 module 而不是 disk（写 disk 就是假声明：
    # 本模块目录里没有备份原语，`verify_service_manifest` 也正是这么判的）。
    backup_kind="module",
    notes="恢复凭据 = modules/sched 的两个改动前快照文件（进程 sched_state.json / "
          "线程 sched_thread_state.json），由执行器 engine.apply* 与 threads.pin_* 写入",
)
