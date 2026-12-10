"""烬工具箱 - 入口。

只剩两件必须在"导入业务包之前"做的事，其余流程全在 `core/framework/bootstrap.py`（F5）：

1. **sys.path**：PyInstaller 单文件模式下本脚本以 `__main__` 身份运行、没有父包上下文，
   相对导入会失败。冻结态取 `sys._MEIPASS`（包解包根），开发态取项目根目录。
2. **hide_console_windows**：windowed 打包下不隐藏就会弹子进程控制台窗口，必须早于
   任何会起子进程的模块导入。

主题 / 常驻优化 / 建窗 / 自检的时序约束写在 bootstrap 的模块 docstring 里，勿在此重新实现。
"""
from __future__ import annotations

import os
import sys

def _bootstrap_pkg_path() -> None:
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
        if base not in sys.path:
            sys.path.insert(0, base)
        return
    app_dir = os.path.dirname(os.path.abspath(__file__))
    if os.path.basename(app_dir) == "chudong_toolbox":
        base = os.path.dirname(app_dir)
        if base not in sys.path:
            sys.path.insert(0, base)
        return
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "chudong_toolbox",
        os.path.join(app_dir, "__init__.py"),
        submodule_search_locations=[app_dir],
    )
    if spec and spec.loader and "chudong_toolbox" not in sys.modules:
        pkg = importlib.util.module_from_spec(spec)
        sys.modules["chudong_toolbox"] = pkg
        spec.loader.exec_module(pkg)


_bootstrap_pkg_path()

# 先隐藏子进程控制台窗口（windowed 打包下不弹窗），再导入业务模块。
from chudong_toolbox.core.subproc import hide_console_windows

hide_console_windows()

from chudong_toolbox.core.framework import bootstrap  # noqa: E402
from chudong_toolbox.modules import runtime_bindings  # noqa: E402

# 入口层接线（一期分层）：服务层向应用层登记实现，bootstrap/lifecycle/cli 才能取用。
# 必须在 bootstrap.run() 之前；登记是惰性工厂，此处不导入任何业务引擎。
runtime_bindings.register()

if __name__ == "__main__":
    sys.exit(bootstrap.run(sys.argv))
