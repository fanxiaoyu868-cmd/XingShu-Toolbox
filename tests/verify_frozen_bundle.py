# -*- coding: utf-8 -*-
r"""冻结包侧验证：module_bundle 声明的模块必须**真实存在于冻结产物**内。

四期 P4 打包图机制的第三端（质量门槛第 5 条：新增懒导入必须有构建期校验**与
冻结包侧验证**）：

* 声明端：``modules/<id>/module_bundle.py`` 的 ``LAZY_IMPORTS``；
* 构建端：``build.spec::_bundle_hiddenimports`` 按同一 AST 规则收进 hiddenimports；
* **本门禁**：读冻结产物的 CArchive → 解出内嵌 PYZ → 逐条核对 LAZY_IMPORTS
  在归档目录里。文件系统上找不到纯 Python 模块是正常的——它们都在 PYZ 里。

前提与降级：产物不存在时**显式 SKIP**（exit 0）——本门禁只对"已构建"的产物
负责，无产物不构成失败。但 SKIP 必须可见，不许静默装作验过：所以 SUMMARY 记
``pass=0 fail=0 skipped=1``，绝不把 SKIP 算成一次通过（ISS-201 修掉的恒绿）。

用法::

    "$PY" tests/verify_frozen_bundle.py        # 产物存在时校验，否则 SKIP
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))

MODULES = REPO / "modules"
ONEDIR_EXE = REPO / "dist" / "星枢工具箱" / "星枢工具箱.exe"
ONEFILE_EXE = REPO / "dist" / "星枢工具箱.exe"


def bundle_names() -> list[str]:
    """全部 module_bundle 声明 —— 单一真源 ``tests/_bundle_source.py``（ISS-203）。

    **必须保留模块级可 patch 的这个名字、返回 ``list[str]``、``main()`` 调用形式不变**：
    ``tests/test_gate_honesty.py`` 用 ``mock.patch(mod, "bundle_names", ...)``
    做「SKIP 不计 pass / 真产物计 pass」的阳性反证，改签名会让它静默假绿。
    """
    import _bundle_source  # noqa: PLC0415  tests/ 已在 sys.path 上

    return _bundle_source.bundle_names(MODULES, REPO)


def pyz_names(exe: Path) -> set[str]:
    """读冻结产物的 CArchive → 解出内嵌 PYZ → 归档内全部模块名。"""
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

    arch = CArchiveReader(str(exe))
    toc = arch.toc if isinstance(arch.toc, dict) else {e[0]: e for e in arch.toc}
    pyz_name = next((k for k in toc if "PYZ" in k.upper()), None)
    if not pyz_name:
        raise SystemExit(f"{exe.name} 的 CArchive 里没有 PYZ 条目——产物形态变了，门禁需更新")
    import tempfile

    data = arch.extract(pyz_name)
    tmp = os.path.join(tempfile.gettempdir(), "chudong_check.pyz")
    with open(tmp, "wb") as fh:
        fh.write(data)
    return set(ZlibArchiveReader(tmp).toc)


def main() -> int:
    if not bundle_names():
        print("SKIP：仓库里没有任何 module_bundle 声明")
        print("本门禁未验：SKIP 不计入 pass（不许静默装作验过）")
        print("SUMMARY pass=0 fail=0 skipped=1")
        return 0
    exe = next((p for p in (ONEDIR_EXE, ONEFILE_EXE) if p.is_file()), None)
    if exe is None:
        print("SKIP：dist/ 下没有冻结产物（先 tools/build.py --both 再验）")
        print("本门禁未验：SKIP 不计入 pass（不许静默装作验过）")
        print("SUMMARY pass=0 fail=0 skipped=1")
        return 0

    names = pyz_names(exe)
    missing = [n for n in bundle_names() if n not in names]
    if missing:
        print(f"冻结产物 {exe.name} 缺 {len(missing)} 个 bundle 声明的模块：")
        for m in missing:
            print(f"  ✗ {m}")
        print("SUMMARY pass=0 fail=1")
        return 1
    print(f"冻结产物 {exe.name}：bundle 声明的 {len(bundle_names())} 个模块全部在 PYZ 归档内")
    print("SUMMARY pass=1 fail=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
