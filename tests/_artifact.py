# -*- coding: utf-8 -*-
r"""冻结产物的公共取数：版本握手 + "某个相对路径在两种产物里的字节"。

为什么要单独有这个文件（2026-10-19，ISS-194）：`verify_cli` 自己写了 VERSIONINFO
的读取与归一化，`verify_frozen_bundle` / `verify_artifact_ledger` 各写了一份
CArchive 打开方式，现在 `verify_ui_geometry` 还要核**资源字节**（onedir 读
`_internal/<rel>`、onefile 读 CArchive TOC 条目）。同一条规则在四处各写一份，
就是 ISS-156 那个形状（改一边忘另一边，而且没人会被红）。取数与归一化收在这儿一份。

⚠ :func:`norm_rel` 是"自证与实跑共用"的那把尺子，不是顺手写的格式化：
产物里的条目名用反斜杠（实测 onefile TOC 是 `assets\icons\app.svg`），Windows
路径也是反斜杠，而**相对路径比较一旦退化成只比 basename**，"匹配不上"这件事就
和"产物里没有这东西 ⇒ 不用比 ⇒ 通过"长得一模一样（本仓教训 42 抓过的形状）。
所以：两种形态都必须过同一个 `norm_rel`，且**匹配不上 = 失败**，不是跳过。

两种形态的地位不同，别混着说：
* **onedir**：资源是磁盘上的散文件（`_internal/assets/...`），直接按路径读；
* **onefile**：资源在 exe 的 CArchive 里，条目名就是打包时的目标相对路径。
  解不出来 / 条目不存在 / 读到空字节，三者都必须由调用方区分并如实报。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent        # chudong_toolbox/
DIST = REPO / "dist"
ONEDIR_DIR = DIST / "星枢工具箱"
ONEDIR_EXE = ONEDIR_DIR / "星枢工具箱.exe"
ONEFILE_EXE = DIST / "星枢工具箱.exe"
#: onedir 里数据文件的根：PyInstaller 6 把 datas 放进 `_internal/`，
#: 而 `icons_dir()` 在冻结态取 `_MEIPASS or dirname(sys.executable)` ⇒ 两侧口径不同，
#: 所以这里只认"相对仓库根的路径"，由调用方各自拼接。
ONEDIR_INTERNAL = ONEDIR_DIR / "_internal"


def norm_rel(path: object) -> str:
    """把"源码侧相对路径"和"产物侧条目名"归一到同一个形状（唯一一把尺子）。

    只做三件事：反斜杠→正斜杠、丢掉 `./`、去掉首尾斜杠。大小写**不动**——
    资源名在 Windows 上不区分大小写，但打包条目名直接来自源码路径，
    大小写不一致本身就是"两边的表不是同一份"的证据，不能靠归一化抹平。
    """
    s = str(path).replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.strip("/")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


#: ---------------- 产物版本号（VERSIONINFO） ----------------

def file_version(path: Path) -> str:
    """读 PE 的 VERSIONINFO。读不到返回 ""（调用方据此判 SKIP，不当成 0.0.0）。"""
    import ctypes
    from ctypes import wintypes

    if not path.exists():
        return ""
    ver = ctypes.WinDLL("version")
    GetSize, GetInfo, Query = (ver.GetFileVersionInfoSizeW, ver.GetFileVersionInfoW,
                               ver.VerQueryValueW)
    GetSize.restype = wintypes.DWORD
    GetSize.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    GetInfo.restype = wintypes.BOOL
    GetInfo.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    Query.restype = wintypes.BOOL
    Query.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    size = GetSize(str(path), None)
    if not size:
        return ""
    buf = ctypes.create_string_buffer(size)
    if not GetInfo(str(path), 0, size, ctypes.byref(buf)):
        return ""
    pval = ctypes.c_void_p()
    vlen = wintypes.UINT()
    if not Query(ctypes.byref(buf), ctypes.c_wchar_p("\\"), ctypes.byref(pval),
                 ctypes.byref(vlen)):
        return ""

    class FFInfo(ctypes.Structure):
        _fields_ = [("dwSignature", wintypes.DWORD), ("dwStrucVersion", wintypes.DWORD),
                    ("dwFileVersionMS", wintypes.DWORD), ("dwFileVersionLS", wintypes.DWORD),
                    ("dwProductVersionMS", wintypes.DWORD), ("dwProductVersionLS", wintypes.DWORD),
                    ("dwFileFlagsMask", wintypes.DWORD), ("dwFileFlags", wintypes.DWORD),
                    ("dwFileOS", wintypes.DWORD), ("dwFileType", wintypes.DWORD),
                    ("dwFileSubtype", wintypes.DWORD), ("dwFileDateMS", wintypes.DWORD),
                    ("dwFileDateLS", wintypes.DWORD)]

    ffi = ctypes.cast(pval, ctypes.POINTER(FFInfo)).contents
    ms, ls = ffi.dwFileVersionMS, ffi.dwFileVersionLS
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


#: VERSIONINFO 是四段（实测 v1.2.70 打成 `1.2.70.0`），源码 `__version__` 是三段。
#: 直接字符串比永远不等 ⇒ 产物分支会**静默永不激活**（正是本仓反复在抓的那类假绿）。
#: 所以两边都归一成整数元组并去掉尾部 0 再比。
def _ver_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for p in str(text).split("."):
        if not p.isdigit():
            return ()                      # 认不出来就别硬比，交给调用方判不匹配
        parts.append(int(p))
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def versions_match(exe_ver: str, src_ver: str) -> bool:
    a, b = _ver_tuple(exe_ver), _ver_tuple(src_ver)
    return bool(a) and bool(b) and a == b


def source_version() -> str:
    """读 `chudong_toolbox/__init__.py` 里的 `__version__`（按字节读，不 import）。

    不 import 是因为调用方可能正跑在离屏 Qt 里，而这条只想要一个字符串；
    AST 取赋值也比正则稳（`__version__` 出现在别处注释里不会被骗到）。
    """
    import ast

    tree = ast.parse((REPO / "__init__.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = (node.targets if isinstance(node, ast.Assign) else [node.target])
            for t in targets:
                if isinstance(t, ast.Name) and t.id == "__version__":
                    return str(ast.literal_eval(node.value))
    return ""


#: ---------------- 两种形态的字节读取 ----------------

def onedir_bytes(rel: str) -> bytes | None:
    """onedir：`_internal/<rel>`。文件不存在返回 None（调用方判失败，不判跳过）。"""
    p = ONEDIR_INTERNAL / Path(*norm_rel(rel).split("/"))
    return p.read_bytes() if p.is_file() else None


class OnefileArchive:
    """onefile：一次打开 CArchive，按归一化条目名取字节。

    故意把 TOC 的名字先全部过一遍 :func:`norm_rel` 存成集合：条目名带反斜杠
    （实测），而调用方交来的是 POSIX 风格相对路径 —— 不归一就直接查，
    每个条目都会"查不到"，然后按"产物里没有 ⇒ 不用比"的形状静默放行。
    """

    def __init__(self, exe: Path) -> None:
        from PyInstaller.archive.readers import CArchiveReader

        self.exe = Path(exe)
        self._arch = CArchiveReader(str(exe))
        raw = self._arch.toc
        names = list(raw) if isinstance(raw, dict) else [e[0] for e in raw]
        self._by_norm = {norm_rel(n): n for n in names}
        if len(self._by_norm) != len(names):
            raise RuntimeError(
                f"{self.exe.name} 的 TOC 里有 {len(names)} 条归一化成 "
                f"{len(self._by_norm)} 个名字 ⇒ 归一化把不同的条目并成了一个，"
                "本文件的比较口径不再可靠")

    @property
    def entry_count(self) -> int:
        return len(self._by_norm)

    def has(self, rel: str) -> bool:
        return norm_rel(rel) in self._by_norm

    def bytes_for(self, rel: str) -> bytes | None:
        name = self._by_norm.get(norm_rel(rel))
        if name is None:
            return None
        return self._arch.extract(name)
