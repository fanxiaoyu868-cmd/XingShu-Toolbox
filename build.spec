# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置（优化体积）。

关键点：
* onefile + windowed：单文件、无控制台窗口。
* exclude_binaries / 排除未用 Qt 模块：只保留必要插件，显著减小体积。
* 若系统装有 UPX，可取消 --upx-dir 注释进一步压缩。
* 相比未裁剪的常规 Qt 打包（~48MB），本配置通过裁剪无用 Qt 插件与二进制，
  典型可压缩到 ~25-30MB 量级（取决于 PySide6 版本与 Windows SDK 依赖）。

用法：
    pyinstaller build.spec
或（开发期）：
    pyinstaller --onefile --windowed --name 星枢工具箱 main.py
"""
import os
import sys

# PyInstaller 6.x 在 exec spec 时不再向命名空间注入 __file__，
# 因此从项目根目录（即调用 pyinstaller 的工作目录）推导路径，并保留回退。
try:
    _spec_dir = os.path.dirname(os.path.abspath(__file__))
except NameError:
    _spec_dir = os.getcwd()
# 本仓库布局：项目文件夹 chudong_toolbox 本身即 Python 包（含 __init__.py、core、modules），
# 其上级目录作为 pathex，使 `import chudong_toolbox.xxx` 可解析。
if os.path.isfile(os.path.join(_spec_dir, "main.py")) and os.path.isfile(os.path.join(_spec_dir, "__init__.py")):
    app_dir = _spec_dir
    top_dir = os.path.dirname(_spec_dir)
    if os.path.basename(app_dir) != "chudong_toolbox":
        import subprocess
        import tempfile
        _alias_parent = os.path.join(tempfile.gettempdir(), f"xingshu_pathex_{os.getpid()}")
        os.makedirs(_alias_parent, exist_ok=True)
        _alias_pkg = os.path.join(_alias_parent, "chudong_toolbox")
        if not os.path.exists(_alias_pkg):
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", _alias_pkg, app_dir],
                               check=True, capture_output=True)
            else:
                os.symlink(app_dir, _alias_pkg)
        top_dir = _alias_parent
else:
    # 兼容「仓库根包含 chudong_toolbox 子包」的旧布局
    app_dir = _spec_dir if os.path.isdir(os.path.join(_spec_dir, "chudong_toolbox")) else os.getcwd()
    top_dir = app_dir

def _manifest_hiddenimports() -> list:
    """由 F1 注册表派生各页 manifest 的模块名，避免在这里手抄第二份页面清单。

    必要性：`core/framework/registry.py` 用 `importlib.import_module(f"...modules.{id}.manifest")`
    **按计算名动态导入**，PyInstaller 的静态分析看不到这种名字，收不到就会让冻结版在
    启动装配注册表时 ImportError —— 即"开发态全绿、打包版启动即炸"。
    这里用 AST 读 NAV_LAYOUT 而不是 import 注册表：spec 在 PyInstaller 进程里执行，
    导入业务包会连带触发 Qt 收集，拖慢且不稳。
    """
    import ast

    reg = os.path.join(app_dir, "core", "framework", "registry.py")
    with open(reg, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    ids: list = []
    for node in ast.walk(tree):
        # 必须同时处理 Assign 与 AnnAssign：registry.py 里写的是
        # `NAV_LAYOUT: tuple[...] = (...)`，带注解的赋值是 AnnAssign 节点。
        # 只找 Assign 会**静默拿到 0 个**模块名，于是 hiddenimports 少 11 项、
        # 冻结版启动即 ModuleNotFoundError，而开发态全绿（2026-09-25 实际踩到）。
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for tgt in targets:
                if isinstance(tgt, ast.Name) and tgt.id == "NAV_LAYOUT":
                    for _group, page_ids in ast.literal_eval(node.value):
                        ids.extend(page_ids)
    if len(ids) != len(set(ids)):
        raise SystemExit(f"NAV_LAYOUT 页面 id 重复：{ids}")
    # 数量必须与磁盘上的**页面** manifest 一致：宁可构建失败，也不交付"启动即炸"的包。
    # ⚠ 三期 manifest 统一（2026-10-08）后，非页面模块也有 manifest.py（服务型
    # SERVICE 声明），所以这里的等式对象是"含 PAGE 声明的 manifest"，而不是
    # "所有 manifest.py"——后者会把服务型声明也算进来，等式永假（本仓实测：14 vs 31）。
    # 服务型 manifest 目前没有运行时消费方，因此不进 hiddenimports；将来若 CLI 要
    # 按 id 列模块能力，需在这里按同一 AST 规则派生并加进来（否则冻结版缺模块）。
    def _has_page(path: str) -> bool:
        try:
            with open(path, encoding="utf-8") as fh:
                return "PAGE = " in fh.read()
        except OSError:
            return False

    on_disk = sorted(
        d for d in os.listdir(os.path.join(app_dir, "modules"))
        if os.path.isfile(os.path.join(app_dir, "modules", d, "manifest.py"))
        and _has_page(os.path.join(app_dir, "modules", d, "manifest.py"))
    )
    if not on_disk:
        raise SystemExit("页面 manifest 派生结果为空——静默漏掉就是冻结版启动即炸")
    if sorted(ids) != on_disk:
        raise SystemExit(
            f"页面 manifest 派生数量与磁盘不符：registry 得到 {sorted(ids)}，"
            f"磁盘存在 {on_disk}"
        )
    return [f"chudong_toolbox.modules.{i}.manifest" for i in ids]


def _panel_engine_hiddenimports() -> list:
    """派生 modules 下所有 panel.py / engine.py 的模块名（不再手抄第二份清单）。

    背景：manifest 的 hiddenimports 已由 NAV_LAYOUT 派生，但 panel/engine 仍是
    40+ 行手抄名——新增 `modules/gamesession/engine.py` 就被漏在清单外。派生后
    与磁盘做**硬校验**：数量不符或任一名映射不到真实文件即 `raise SystemExit`。
    ISS-042 教训：静默拿到 0 个名字 = 冻结版启动即炸，宁可构建失败。
    """
    import pathlib

    root = pathlib.Path(app_dir)
    modules_root = root / "modules"
    derived: list = []
    disk_files = []
    for py in sorted(modules_root.rglob("*.py")):
        if py.name not in ("panel.py", "engine.py"):
            continue
        disk_files.append(py)
        rel = py.relative_to(root).with_suffix("")
        derived.append("chudong_toolbox." + ".".join(rel.parts))
    if not derived:
        raise SystemExit("panel/engine 派生结果为空——静默漏掉就是冻结版启动即炸")
    if len(derived) != len(disk_files):
        raise SystemExit(
            f"panel/engine 派生数量与磁盘不符：派生 {len(derived)}，磁盘 {len(disk_files)}"
        )
    for name in derived:
        rel = name.removeprefix("chudong_toolbox.").replace(".", os.sep) + ".py"
        if not os.path.isfile(os.path.join(app_dir, rel)):
            raise SystemExit(f"派生出的 {name} 在磁盘上不存在：{rel}")
    return derived


_MANIFEST_HI = _manifest_hiddenimports()
_PANEL_ENGINE_HI = _panel_engine_hiddenimports()


def _bundle_hiddenimports() -> list:
    """派生各模块 ``module_bundle.py`` 自声明的懒导入（四期 P4，2026-10-08）。

    名字不叫 panel/engine 的懒导入目标由所在模块在 ``module_bundle.py`` 的
    ``LAZY_IMPORTS`` 里点名认领。派生规则现在只有**一个**实现：
    ``tests/_bundle_source.py``，与 ``verify_frozen_bundle.py`` /
    ``verify_cli_imports_packaged.py`` 共用（ISS-203）。

    spec 在 PyInstaller 进程里 exec，没有 ``__file__``、``pathex`` 也不是 exec 期的
    ``sys.path``；所以显式把 ``app_dir/tests`` 加进 sys.path 后按路径导入，
    并且**绝不 import 业务包**（会连带触发 Qt 收集，见本文件 :36-44 的说明）。
    """
    tests_dir = os.path.join(app_dir, "tests")
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    import _bundle_source  # noqa: PLC0415  spec exec 期按需导入，路径刚加好

    return _bundle_source.bundle_names(os.path.join(app_dir, "modules"), app_dir)


def _bindings_hiddenimports() -> list:
    """由 `modules/runtime_bindings.py` 派生注册表绑定的模块名（一期分层，2026-10-07）。

    背景：一期分层把 lifecycle/cli 对 modules 的惰性导入收口成
    `core.framework.hooks` 注册表，登记项是 `importlib.import_module("chudong_toolbox."
    + qualname)` 形态的**计算名**——PyInstaller 静态分析看不见，不派生就会让冻结版的
    启动动作 / CLI 命令首次执行即 ModuleNotFoundError（ISS-042/077 同族）。
    用 AST 读 `_mod("modules.x.y")` 的字符串实参（与上面两组同风格，不在 spec 进程里
    import 业务包），并做**硬校验**：派生名必须能落到磁盘上的真实文件/包。
    """
    import ast

    src = os.path.join(app_dir, "modules", "runtime_bindings.py")
    with open(src, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    qualnames: list = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_mod" and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            qualnames.append(node.args[0].value)
    if not qualnames:
        raise SystemExit("runtime_bindings 派生结果为空——登记表被改名/搬走时必须同步本函数")
    if len(qualnames) != len(set(qualnames)):
        raise SystemExit(f"runtime_bindings 登记键重复：{sorted(qualnames)}")
    out = []
    for q in qualnames:
        rel = q.replace(".", os.sep)
        if not (os.path.isfile(os.path.join(app_dir, rel + ".py"))
                or os.path.isfile(os.path.join(app_dir, rel, "__init__.py"))):
            raise SystemExit(f"runtime_bindings 派生出的 {q} 在磁盘上不存在")
        out.append("chudong_toolbox." + q)
    return out


_BINDINGS_HI = _bindings_hiddenimports()
_BUNDLE_HI = _bundle_hiddenimports()

# ISS-042 同族：`core/framework/capability.py:ensure_loaded()` 用**计算出来的模块名**
# 懒导入 `...modules.capabilities`（PyInstaller 静态分析看不见）。oneclick 虽然静态
# import 了 `modules.capabilities`，但 F3 的自动装配路径（隐私/桌面等页按 id 取能力）
# 走的是 ensure_loaded；冻结版缺这一项会在首次调用时 ModuleNotFoundError。
_CAPABILITY_HI = ["chudong_toolbox.modules.capabilities"]
if not os.path.isfile(os.path.join(app_dir, "modules", "capabilities.py")):
    raise SystemExit("hiddenimports 里的 chudong_toolbox.modules.capabilities 在磁盘上不存在")

a = Analysis(
    [os.path.join(app_dir, "main.py")],
    pathex=[app_dir, top_dir],
    binaries=[],
    datas=[(os.path.join(app_dir, "assets", "icons"), "assets/icons"),
           (os.path.join(app_dir, "assets", "network"), "assets/network"),
           (os.path.join(app_dir, "core", "tweaks_meta.json"), "core")],
    hiddenimports=_MANIFEST_HI + _PANEL_ENGINE_HI + _CAPABILITY_HI + _BINDINGS_HI + _BUNDLE_HI + [
        # ISS-077：`modules/**/{panel,engine}.py` 由 _PANEL_ENGINE_HI 按磁盘派生，但
        # **不叫这两个名字**的懒导入模块没有任何机制保证收进来。
        # `--rollback-report` 走的是 `modules/tweaks/rollback_report.py`（无面板、无引擎名），
        # 源码态正常、冻结版首次执行该命令就 ModuleNotFoundError。由
        # `tests/verify_cli_imports_packaged.py` 守住这一类，新增同类模块往这里加一行。
        "chudong_toolbox.modules.tweaks.rollback_report",
        "chudong_toolbox.core.app",
        "chudong_toolbox.core.admin",
        "chudong_toolbox.core.registry",
        "chudong_toolbox.core.theme",
        "chudong_toolbox.core.worker",
        "chudong_toolbox.core.log",
        "chudong_toolbox.core.config",
        "chudong_toolbox.core.cpu_topology",
        "chudong_toolbox.modules.dashboard.system",
        "chudong_toolbox.modules.gpu.gpu_registry",
        "chudong_toolbox.modules.gpu.nprofile",
        "chudong_toolbox.modules.dlss.nvapi",
        "chudong_toolbox.modules.power.detector",
        "chudong_toolbox.modules.power.manager",
        "chudong_toolbox.modules.power.powercfg",
        "chudong_toolbox.modules.power.profiles",
        "chudong_toolbox.modules.power.serializer",
        "chudong_toolbox.modules.tweaks.ui",
        "chudong_toolbox.modules.tweaks.ui.tweak_card",
        "chudong_toolbox.modules.tweaks.ui.tab_settings",
        "chudong_toolbox.modules.tweaks.ui.tab_memory",
        "chudong_toolbox.modules.tweaks.ui.tab_win32",
        "chudong_toolbox.modules.tweaks.ui.tab_startup",
        "chudong_toolbox.modules.tweaks.ui.tab_apptools",
        "chudong_toolbox.modules.tweaks.ui.tab_security",
        "chudong_toolbox.modules.tweaks.registry_tweaks",
        "chudong_toolbox.modules.tweaks.rt",
        "chudong_toolbox.modules.tweaks.rt._common",
        "chudong_toolbox.modules.tweaks.rt._game",
        "chudong_toolbox.modules.tweaks.rt._system",
        "chudong_toolbox.modules.tweaks.rt._privacy",
        "chudong_toolbox.modules.tweaks.rt._defs",
        "chudong_toolbox.modules.tweaks.win32sched",
        "chudong_toolbox.modules.tweaks.services",
        "chudong_toolbox.modules.tweaks.memory",
        "chudong_toolbox.modules.tweaks.restore_all",
        "chudong_toolbox.modules.champion.psocleaner",
        "chudong_toolbox.modules.champion.graphics",
        "chudong_toolbox.modules.gpu.gpu_monitor",
        "chudong_toolbox.modules.tweaks.startup",
        "chudong_toolbox.modules.cleanup.scanner",
        "chudong_toolbox.modules.network.optimizer",
        "chudong_toolbox.modules.network.hosts_opt",
        "chudong_toolbox.modules.network.qos_policy",
        "chudong_toolbox.modules.network.hypomux",
        "chudong_toolbox.modules.system.vbs",
        "chudong_toolbox.modules.system.windows_update",
        # T107 系统健康（只读探测；引擎由 settings 懒导入）
        "chudong_toolbox.modules.health",
        "chudong_toolbox.modules.health.engine",
        "chudong_toolbox.core.icons",
        "chudong_toolbox.core.restore_point",
        "chudong_toolbox.core.jsonstore",
        "chudong_toolbox.core.taskrun",
        "chudong_toolbox.core.backup_store",
        "chudong_toolbox.modules.oneclick",
        "chudong_toolbox.modules.scenes",
        "chudong_toolbox.modules.audit",
        # T92 诊断驱动优化 / T93 调度自动化
        "chudong_toolbox.modules.diagnose",
        "chudong_toolbox.modules.scheduler",
        "chudong_toolbox.modules.network.port_view",
        # 通用卡片面板 + 合并页（v1.2.19 起 11 页导航）
        "chudong_toolbox.core.tweak_panel",
        "chudong_toolbox.modules.power.lock_service",
        "chudong_toolbox.modules.power.lock",
        "chudong_toolbox.modules.gpu.nvdrs",
        "chudong_toolbox.modules.gpu.nvdrs._bindings",
        "chudong_toolbox.modules.gpu.nvdrs._session",
        "chudong_toolbox.modules.gpu.nvdrs._snapshot",
        "chudong_toolbox.modules.gpu.nvdrs._api",
        "chudong_toolbox.modules.gpu.nvdrs._nip_io",
        # T108：df_presets 数据表拆出（经 df_presets re-export）
        "chudong_toolbox.modules.gpu.df_presets",
        "chudong_toolbox.modules.gpu._tables",
        "chudong_toolbox.modules.feedback.store",
        "chudong_toolbox.tray.tray_manager",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 未使用的 GUI / 框架与体积较大的可选依赖，尽量裁剪
        "PySide6.QtNetwork",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtMultimedia",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtLocation",
        "PySide6.QtPositioning",
        "PySide6.QtRemoteObjects",
        "PySide6.QtScxml",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtXml",
        "PySide6.QtXmlPatterns",
        "PySide6.QtTextToSpeech",
        "tkinter",
        "unittest",
        "pydoc",
        "doctest",
    ],
)

# 二进制裁剪：excludes 对 PySide6 已附带的 Qt DLL 往往名存实亡。
# Analysis 之后按 _QT_DROP 名单过滤 a.binaries（黑名单式，见 _filter_binaries）。
# 历史：v1.2.30 曾用白名单（_QT_KEEP）裁剪，误删 PySide6 的 Python 扩展模块
# （QtWidgets.pyd 等）导致产物启动即崩，v1.2.31 改为黑名单并删除该白名单。
_QT_DROP = (
    "qt6quick",
    "qt6qml",
    "qt6pdf",
    "qt6network",
    "qt63d",
    "qt6charts",
    "qt6datavisualization",
    "qt6virtualkeyboard",
    "qt6multimedia",
    "qt6help",
    "qt6designer",
    "qt6location",
    "qt6positioning",
    "qt6remoteobjects",
    "qt6scxml",
    "qt6sensors",
    "qt6serialport",
    "qt6sql",
    "qt6test",
    "qt6xml",
    "qt6xmlpatterns",
    "qt6texttospeech",
    # 注：``opengl32sw``（软件 OpenGL）与 ``d3dcompiler`` 默认**不在**名单——
    # 它们是 Qt 初始化失败时的渲染兜底，删除会在无独显/驱动异常机器上
    # 触发 fail-fast，收益远小于启动风险（v1.2.31 教训）。
    # ⇒ 改为**可选**：``JIN_SLIM=1`` 构建时连它一起裁。2026-10-09 实测（同一台机
    #    同一份源码的同机位 A/B，见 docs/MEASURE_JIN_SLIM_20261009.md）：
    #      onedir  83.5 -> 63.8 MiB（少 19.7 MiB，-23.6%）
    #      onefile 33.2 -> 25.9 MiB（少  7.3 MiB，-22.0%）
    #    ⚠ 19.7 MiB 是**解压后**大小，别拿它去除压缩后的包体积当百分比
    #    （原先这里写「约占 onefile 的 58%」就是两个口径混用，实测是 22.0%）。
    #    冷启动只有 onefile 有可测差（--version min 802 -> 679 ms，约 -15%）；
    #    onedir 无可测差。只有确认目标机器都有可用 GPU 驱动时才用 JIN_SLIM。
)

#: 插件级裁剪（2026-10-03）。经全仓核验，这些 Qt 插件**确定用不到**：
#:   ① 图标全部由 ``core/icons.py`` 用 QPainter 现画，不读任何位图；
#:   ② 反馈模块的「截图」只把**路径**写进 JSON，从不渲染
#:      （``modules/feedback/panel.py:269`` 只做 ``setText(path)``）；
#:   ③ 目标是 Windows 10/11，``qwindows`` 足够，Direct2D 是历史备选路径。
#: **必须保留**（误删即功能损坏）：``qoffscreen`` —— 无头自检
#: ``CHUDONG_SELFTEST=1`` 依赖它；``qminimal``（测试用）；
#: ``qico``/``qsvg``/``qsvgicon``（图标）；``qwindows``（唯一平台插件）。
_QT_DROP_PLUGINS = (
    # imageformats：程序不读位图（见上① ②）
    "qjpeg", "qwebp", "qtiff", "qgif", "qicns", "qtga", "qwbmp",
    # platforms：Win10+ 走 qwindows，Direct2D 用不到
    "qdirect2d",
)

if os.environ.get("JIN_SLIM"):
    _QT_DROP = _QT_DROP + ("opengl32sw",)
    print("[jin-filter] JIN_SLIM=1：连软件渲染兜底 opengl32sw 一并裁剪")


def _filter_binaries(analysis):
    """只删除 :data:`_QT_DROP` 明确列出的**未使用** Qt 组件，其余一律保留。

    v1.2.31 由「白名单」改为「黑名单」：白名单要求逐个列举必需 DLL 与扩展模块，
    极易漏项——v1.2.30 就因白名单只列了 ``qt6widgets``（DLL 名）而未含
    ``QtWidgets.pyd``（PySide6 的 Python 扩展模块名），把 PySide6 的扩展模块
    整批删掉，产物启动即 ``0xC0000409`` fail-fast（fail-fast 无日志、难定位）。
    黑名单只删明确不用的组件，体积略大但不会破坏启动。
    """
    kept = []
    dropped = []
    for entry in list(analysis.binaries):
        name = (entry[0] or "").lower().replace("\\", "/")
        base = name.rsplit("/", 1)[-1]
        if any(k in base for k in _QT_DROP) or any(k in base for k in _QT_DROP_PLUGINS):
            dropped.append(base)
            continue
        kept.append(entry)
    analysis.binaries = kept
    # 打印裁剪摘要到 PyInstaller 日志（stderr）
    print(f"[jin-filter] dropped {len(dropped)} binaries, kept {len(kept)}")


def _filter_datas(analysis):
    """丢掉未使用的 Qt 翻译文件（``PySide6/translations/*.qm``）。

    这些文件在 PyInstaller 中归类为 **DATA**（不是 binaries），因此
    :func:`_filter_binaries` 的 DLL 规则完全不覆盖它们。全仓不使用
    ``QTranslator`` / ``installTranslator``（界面文案全部硬编码中文），
    因此这些 .qm 纯属多余体积（约 90+ 个文件、数 MB）。v1.2.31 新增。
    """
    kept = []
    dropped = 0
    for entry in list(analysis.datas):
        name = (entry[0] or "").lower().replace("\\", "/")
        if name.startswith("pyside6/") and "translations/" in name:
            dropped += 1
            continue
        kept.append(entry)
    analysis.datas = kept
    print(f"[jin-filter] dropped {dropped} qt translation datas, kept {len(kept)}")


if not os.environ.get("JIN_KEEP_BINARIES"):
    _filter_binaries(a)
else:
    print("[jin-filter] binaries filter DISABLED (JIN_KEEP_BINARIES)")

if not os.environ.get("JIN_KEEP_DATAS"):
    _filter_datas(a)
else:
    print("[jin-filter] datas filter DISABLED (JIN_KEEP_DATAS)")

pyz = PYZ(a.pure, a.zipped_data)


def _pkg_version() -> str:
    """从 `__init__.py` 读版本号——VERSIONINFO 不能抄第二份，抄了必滞后。"""
    import re

    try:
        src = open(os.path.join(app_dir, "__init__.py"), encoding="utf-8").read()
        m = re.search(r'__version__\s*=\s*"([^"]+)"', src)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "0.0.0"


def _write_version_file(ver: str) -> str:
    """生成 PyInstaller 的 VERSIONINFO 文本文件（P2-2）。

    为什么必须带：此前 spec 里**没有任何 `version=`**，产物没有 VERSIONINFO 资源，
    文件属性一片空白——对未签名分发来说，"能查到是哪个版本、谁做的"是
    用户和杀软判断可信度的最少信息，也是排查时确认"跑的就是刚构建的那个"的手段。
    """
    nums = (ver.split(".") + ["0", "0", "0", "0"])[:4]
    filevers = ", ".join(n if n.isdigit() else "0" for n in nums)
    body = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({filevers},),
    prodvers=({filevers},),
    flags=0x0,
    mask=0x3f,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo([
      StringTable('040904e4', [
        StringStruct('CompanyName', 'XingShu Toolbox'),
        StringStruct('FileDescription', '星枢工具箱 - 超频与游戏系统优化工具箱'),
        StringStruct('FileVersion', '{ver}'),
        StringStruct('InternalName', 'XingShuToolbox'),
        StringStruct('LegalCopyright', 'Copyright (c) 2026 XingShu'),
        StringStruct('OriginalFilename', 'xingshu-toolbox.exe'),
        StringStruct('ProductName', 'XingShu Toolbox'),
        StringStruct('ProductVersion', '{ver}'),
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1252])])
  ]
)
"""
    out = os.path.join(_spec_dir, "build", "version_info.txt")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(body)
    return out


_VERSION_FILE = _write_version_file(_pkg_version())

#: P2-1：关掉 UPX。`C:\ProgramData\chocolatey\bin\upx.exe` 在 PATH 上，
#: 实测产物里 29/61 个 dll/pyd 带 `UPX!` 签名——UPX 压缩是启发式误报的头号放大器，
#: 而未签名分发经不起任何额外的可疑信号。关掉只多几 MB，换掉一个真实风险。
_UPX = False

# 交付模式：**默认 onedir**（P2-3，2026-10-02 拍板转正）——exe 与依赖同目录、
# 启动无需把 39 个 DLL 解压到 %TEMP%，免解压既启动更快、也少一个典型触发行为。
# 设 `JIN_ONEFILE=1` 生成单文件版，用于"拷一个文件走人"的分发场景。
# 两形态自检输出一致（built=N failed=0）。
onedir = os.environ.get("JIN_ONEFILE", "") != "1"


if onedir:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="星枢工具箱",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=_UPX,
        console=False,
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=os.path.join(app_dir, "assets", "app.ico"),
        version=_VERSION_FILE,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=_UPX,
        name="星枢工具箱",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="星枢工具箱",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=_UPX,
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=os.path.join(app_dir, "assets", "app.ico"),
        version=_VERSION_FILE,
    )
