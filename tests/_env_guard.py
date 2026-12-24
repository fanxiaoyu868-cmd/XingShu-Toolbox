r"""把 ``%LOCALAPPDATA%`` / ``%APPDATA%`` 指向临时目录，**必须在导入任何
``chudong_toolbox`` 模块之前**导入本模块。

为什么要放在导入前：`core/log.py` 的 `_LOG_DIR`、`modules/audit/engine.py` 的
`_DATA_DIR` 等约 30 处都是在 **import 期**用这两个环境变量算出用户真实数据路径的。
事后对单个模块属性打桩只能覆盖"测试作者想到了的那几个模块"，漏一个就写进玩家目录。
实测 v1.2.51：`tests/test_unit.py` 每跑一轮就往真实
`%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 追加 9 行伪造记录（含「回切失败」这类
失败条目），同时往 `logs\jin.log` 写十余行 INFO —— 而设置页「变更审计」是直接展示
并可导出那个 jsonl 的。

做法沿用本仓 `tests/verify_*.py` 的既有约定（`verify_log.py` / `verify_gpu_nip.py` /
`verify_services_merge.py` 均注释"必须在导入前设置，目录在导入期求值"），差别只是：
一次性收口 + 两个环境变量一起管，新增模块无需再各自补补丁。

沙箱目录按 PID 命名，导入时先清空自己、再回收 24 小时前的同类残留
（不用 `TemporaryDirectory`：它的 finalize 在解释器退出时清理失败会打印
"Exception ignored"，正是 ISS-024 那类噪音）。
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

#: 重定向前的真实值，保留给断言与排错用
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
REAL_APPDATA = os.environ.get("APPDATA", "")

_PREFIX = "jin-unittest-sandbox-"
_ROOT = Path(tempfile.gettempdir())
SANDBOX = _ROOT / f"{_PREFIX}{os.getpid()}"


def _prune_stale(max_age_s: int = 86400) -> None:
    """删除 1 天前的同类沙箱（本进程 PID 的那个除外）。"""
    for p in _ROOT.glob(_PREFIX + "*"):
        if p == SANDBOX:
            continue
        try:
            if p.is_dir() and (time.time() - p.stat().st_mtime) > max_age_s:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            continue


if "chudong_toolbox" in sys.modules:
    raise RuntimeError(
        "_env_guard imported too late: chudong_toolbox is already imported, "
        "so module-level paths were resolved against the REAL user data dir. "
        "Move 'import _env_guard' above every chudong_toolbox import."
    )

_prune_stale()
shutil.rmtree(SANDBOX, ignore_errors=True)


def _cleanup_self_sandbox(_p: Path = SANDBOX) -> None:
    """进程正常退出时自动清理本次测试沙箱，防止 %TEMP% 持续堆积上千个空目录。"""
    shutil.rmtree(_p, ignore_errors=True)


atexit.register(_cleanup_self_sandbox)
for _sub in ("Local", "Roaming"):
    (SANDBOX / _sub).mkdir(parents=True, exist_ok=True)

os.environ["LOCALAPPDATA"] = str(SANDBOX / "Local")
os.environ["APPDATA"] = str(SANDBOX / "Roaming")
# 测试进程一律不得回写用户配置文件：core/config.py 的废弃键剪除只走内存路径
# （见 _FLUSH_SUPPRESSED）。沙箱本身已经隔开了，这里是第二道闸——
# 万一有测试把 _config_path 打回真实路径，也不会写到玩家的 config.json。
os.environ["CHUDONG_NO_CONFIG_FLUSH"] = "1"

# 注册包名别名：支持任意目录名克隆（如 git clone .../XingShu-Toolbox），无需强迫目录叫 chudong_toolbox
_REPO_DIR = Path(os.path.abspath(__file__)).parent.parent
REPO_PATH = _REPO_DIR
REPO_DIR = str(_REPO_DIR)
if _REPO_DIR.name != "chudong_toolbox":
    import importlib.util as _importlib_util

    _spec = _importlib_util.spec_from_file_location(
        "chudong_toolbox",
        str(_REPO_DIR / "__init__.py"),
        submodule_search_locations=[str(_REPO_DIR)],
    )
    if _spec and _spec.loader and "chudong_toolbox" not in sys.modules:
        _pkg = _importlib_util.module_from_spec(_spec)
        sys.modules["chudong_toolbox"] = _pkg
        _spec.loader.exec_module(_pkg)
    import atexit as _atexit
    import subprocess as _subprocess

    _alias_parent = os.path.join(tempfile.gettempdir(), f"xingshu_ut_pkg_{os.getpid()}")
    _alias_pkg = os.path.join(_alias_parent, "chudong_toolbox")
    if not os.path.exists(_alias_pkg):
        os.makedirs(_alias_parent, exist_ok=True)
        if os.name == "nt":
            _subprocess.run(["cmd", "/c", "mklink", "/J", _alias_pkg, REPO_DIR],
                            check=True, capture_output=True)
        else:
            os.symlink(REPO_DIR, _alias_pkg)

        def _cleanup_pkg_alias(_p=_alias_pkg, _d=_alias_parent) -> None:
            try:
                if os.path.exists(_p):
                    if os.name == "nt":
                        _subprocess.run(["cmd", "/c", "rmdir", _p], capture_output=True)
                    else:
                        os.unlink(_p)
                if os.path.isdir(_d):
                    os.rmdir(_d)
            except OSError:
                return

        _atexit.register(_cleanup_pkg_alias)
    _prev_pp = os.environ.get("PYTHONPATH", "")
    if _alias_parent not in _prev_pp.split(os.pathsep):
        os.environ["PYTHONPATH"] = f"{_alias_parent}{os.pathsep}{_prev_pp}" if _prev_pp else _alias_parent

# 一期分层（2026-10-07）接线：lifecycle/cli 对业务实现的取用走
# `core.framework.hooks` 注册表，生产环境由 main.py 登记；测试进程统一在这里
# 登记同一份绑定表，用例就不必各自登记（漏登记的表现是动作降级并记日志，
# 那类失败很难读）。登记本身是惰性工厂，不导入任何业务引擎，不影响上面的沙箱前提。
from chudong_toolbox.modules import runtime_bindings  # noqa: E402

runtime_bindings.register()
