"""无弹窗子进程封装。

PyInstaller ``--windowed`` 模式下进程没有控制台。直接 ``subprocess.run``
调用 powershell / bcdedit / netsh / sc / nvidia-smi / UsoClient 等控制台
程序时，Windows 会为子进程**新建控制台窗口**（游戏/全屏时弹窗非常干扰）。

方案：在入口调用一次 :func:`hide_console_windows`，给 ``subprocess`` 的全部
执行函数统一注入 ``CREATE_NO_WINDOW``(0x08000000)，彻底消除弹窗，且不影响
任何子进程的功能与输出捕获。集中一处维护，避免漏改个别调用点。
"""
from __future__ import annotations

import codecs
import contextlib
import locale
import os
import subprocess

_CREATE_NO_WINDOW = 0x08000000

#: 系统 ANSI 编码的**唯一**口径。
#:
#: Windows 上用 ``mbcs`` —— 它由 CPython 映射到进程的活动代码页（本机实测
#: ``GetACP() = 936``，与写死 ``"gbk"`` 逐字节相同，见
#: ``tests/test_ansi_encoding_single_source.py``），因此在别的 ACP（英文 1252、
#: 开「Unicode UTF-8 全球支持」后的 65001）上也跟着系统走。写死 ``"gbk"`` 的
#: 私有副本正是本条要收掉的东西（ISS-150：本仓铁律「禁止写死 utf-8/mbcs」
#: 写在 ``modules/aceclean/engine.py`` 的注释里，而 ``nvdrs/_session.py``
#: 的注释说"按 ANSI 解码"、代码却写死 GBK —— 声称与实现不一致）。
NATIVE_ANSI = "mbcs" if os.name == "nt" else locale.getpreferredencoding(False)

_applied = False


def _decode_native(data: bytes) -> str:
    """自适应解码原生控制台命令输出：优先 UTF-8，整段失败回退系统 ANSI（中文=GBK）。

    Windows 原生命令（powercfg/ping/sc/bcdedit/dism 等）的输出编码取决于子进程
    继承的控制台代码页：默认 GBK(CP936)，但若父进程处于 UTF-8 代码页（或系统开启
    「使用 Unicode UTF-8 提供全球语言支持」）则为 UTF-8。固定任一编码都会在另一种
    环境下把中文解成乱码，导致依赖中文关键字的正则完全失配（如 powercfg /LIST 的
    「电源方案 GUID:」→ 方案列表恒空）。这里先尝试 UTF-8，失败再回退系统 ANSI，
    保证两种环境都能得到正确中文。
    """
    if not data:
        return ""
    with contextlib.suppress(UnicodeDecodeError):
        return data.decode("utf-8")
    return data.decode(NATIVE_ANSI, errors="replace")


class _NativeDecoder(codecs.IncrementalDecoder):
    """增量解码器：累积整段字节，到 ``final`` 时一次性自适应解码。

    ``subprocess`` 的 ``text=True`` 模式基于 :class:`io.TextIOWrapper`，要求编码
    具备增量解码器。原生命令输出量小且一次性读取，累积后解码与流式等价，且能对
    整段做「UTF-8 优先、ANSI 回退」的正确判断。
    """

    def __init__(self, errors: str = "strict") -> None:
        super().__init__(errors)
        self._chunks: list[bytes] = []

    def decode(self, input, final: bool = False) -> str:
        if input:
            self._chunks.append(bytes(input))
        if final:
            data = b"".join(self._chunks)
            self._chunks = []
            return _decode_native(data)
        return ""

    def reset(self) -> None:
        self._chunks = []


def _native_search(encoding_name: str):
    if encoding_name != "native":
        return None
    return codecs.CodecInfo(
        name="native",
        encode=lambda s, errors="strict": (s.encode("utf-8"), len(s)),
        decode=lambda b, errors="strict": (_decode_native(bytes(b)), len(bytes(b))),
        incrementaldecoder=_NativeDecoder,
    )


try:
    codecs.lookup("native")
except LookupError:
    codecs.register(_native_search)

# ---------------------------------------------------------------------------
# 外部命令输出的解码编码
# ---------------------------------------------------------------------------
# 原生命令统一用自适应编码解码（见上），避免固定编码在 UTF-8/GBK 环境下失配。
# 例外：PowerShell 调用若已在脚本内设置 ``[Console]::OutputEncoding`` 为 UTF-8
# （见 modules/tasks/engine.py），其输出确为 UTF-8，应继续用 utf-8 解码。
CMD_ENCODING = "native"
CMD_ERRORS = "replace"


def hide_console_windows() -> None:
    """给 subprocess 的 run/Popen/call/check_output/check_call 追加 CREATE_NO_WINDOW。

    说明：这是**全局**补丁，会一并影响第三方库（pywin32 等）发起的子进程。
    对本应用而言这符合预期（任何子进程都不应弹出控制台窗口）；副作用仅在于
    其它库若想自行指定窗口行为，其显式 ``creationflags`` 会被 ``setdefault`` 保留。
    幂等：重复调用直接返回，避免对已包装函数再次包装产生嵌套。
    """
    global _applied
    if _applied or os.name != "nt":
        return
    _applied = True
    for name in ("run", "Popen", "call", "check_output", "check_call"):
        fn = getattr(subprocess, name)

        def _wrapper(*args, _fn=fn, **kwargs):
            kwargs.setdefault("creationflags", _CREATE_NO_WINDOW)
            return _fn(*args, **kwargs)

        setattr(subprocess, name, _wrapper)
