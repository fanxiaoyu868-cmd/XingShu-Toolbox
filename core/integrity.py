# -*- coding: utf-8 -*-
r"""核心模块源码完整性自检。

校验者（期望摘要常量）随产物一起编译进 PYZ，与被校验的核心源码文件分离：

* **源码态**（开发机 / ``tests/run_all.py``）：逐文件比对受保护核心源码的 SHA-256，
  任何一处改动都必须同步更新 :data:`EXPECTED_SOURCE_DIGESTS`，否则构建前门禁红。
* **冻结态**（PyInstaller 产物内没有源码文本）：:func:`verify_sources` 返回
  ``mode="unavailable"``，:func:`verify_runtime` 校验核心模块可导入并如实报告降级，
  绝不把「读不到源码」报成「源码摘要一致」。

摘要更新用 ``tools/gen_integrity.py`` 生成，不要手抄。
"""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

from .result import Result

__all__ = ["PROTECTED_SOURCES", "EXPECTED_SOURCE_DIGESTS",
           "verify_sources", "verify_runtime"]

#: 核心关键模块中要求显式确认摘要的源码文件（相对包根）。
PROTECTED_SOURCES: tuple[str, ...] = (
    "core/admin.py",
    "core/paths.py",
    "core/result.py",
)

#: 由 ``tools/gen_integrity.py`` 生成；与源码一起入库，改动即需重生成。
EXPECTED_SOURCE_DIGESTS: dict[str, str] = {
    "core/admin.py": "68915734582ac293bdc950a651645e75e1719ecf2760cf6272570dfdb23a6052",
    "core/paths.py": "11cf47455c998f54d8dde2487dd05b1786366568d633fbe10aa91890cb44112d",
    "core/result.py": "9b7db065e65ce0a57b4ba27add2bdbcadb82c3ea9261bdafdbd2abcdddfb21f3",
}


def _repo_root(root: Path | str | None) -> Path:
    if root is not None:
        return Path(root)
    return Path(__file__).resolve().parent.parent


def _core_modules_intact() -> bool:
    """确认核心运行模块可正常导入。"""
    try:
        from . import admin, paths, result

        return bool(admin and paths and result)
    except (ImportError, OSError):
        return False


def verify_sources(root: Path | str | None = None) -> dict:
    """逐文件比对源码摘要；返回全仓统一的 ``Result`` 字典。

    ``mode``：``full``（全部读到）/ ``partial``（读到了一部分，缺的算失败）/
    ``unavailable``（一个都没有 = 冻结产物内无源码文本）。
    """
    base = _repo_root(root)
    matched: list[str] = []
    mismatched: list[str] = []
    missing: list[str] = []
    for rel in PROTECTED_SOURCES:
        p = base / rel
        if not p.is_file():
            missing.append(rel)
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        expected = EXPECTED_SOURCE_DIGESTS.get(rel, "")
        if expected and hmac.compare_digest(digest, expected):
            matched.append(rel)
        else:
            mismatched.append(rel)
    if len(missing) == len(PROTECTED_SOURCES):
        mode = "unavailable"
    elif missing:
        mode = "partial"
    else:
        mode = "full"
    return Result(
        ok=(not mismatched and not missing),
        msg=(f"源码摘要比对：{len(matched)} 项一致"
             + (f"、{len(mismatched)} 项不符" if mismatched else "")
             + (f"、{len(missing)} 项读不到" if missing else "")),
        extra={"mode": mode, "matched": matched, "mismatched": mismatched,
               "missing": missing},
    ).as_dict()


def verify_runtime(root: Path | str | None = None) -> dict:
    """运行时完整性自检：核心模块可用 + 源码摘要比对（有源码时要求全部一致）。"""
    runtime_ok = _core_modules_intact()
    sources = verify_sources(root)
    has_sources = sources["mode"] != "unavailable"
    ok = runtime_ok and (not has_sources or bool(sources["ok"]))
    return Result(
        ok=ok,
        msg=("核心程序完整性：通过" if ok else
             "核心程序完整性：未通过（核心模块异常或源码摘要被改动）"),
        extra={"mode": "frozen" if not has_sources else "source",
               "runtime_ok": runtime_ok,
               "source_mode": sources["mode"],
               "mismatched": list(sources["mismatched"]),
               "missing": list(sources["missing"]),
               "matched": list(sources["matched"])},
    ).as_dict()
