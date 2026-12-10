r"""``module_bundle.LAZY_IMPORTS`` 派生的**单一真源**（ISS-203）。

此前同一条 AST 规则被抄了三份，校验强度各不相同：

* ``build.spec::_bundle_hiddenimports`` —— 硬校验前缀与磁盘存在，失败 ``SystemExit``，返回 ``list``；
* ``tests/verify_frozen_bundle.py::bundle_names`` —— 无前缀/磁盘校验，``literal_eval`` 无 except；
* ``tests/verify_cli_imports_packaged.py::derived_bundle`` —— ``except ValueError: continue``
  **静默跳过**非法声明，返回 ``set``。

⇒ 改一处漏两处会静默漏包，而三份都绿的门禁什么也不会说。现在统一走本模块。

两条硬约束：

1. **按路径 AST 读源码，绝不 import 业务包**：``build.spec`` 在 PyInstaller 进程里 exec，
   导入业务包会连带触发 Qt 收集（见 ``build.spec:36-44``）；且 spec exec 期没有 ``__file__``，
   ``pathex`` 也不是 exec 期的 ``sys.path``。所以模块路径一律由调用方显式传入。
2. 保留「前缀 + 磁盘存在」硬校验，非法声明直接 ``SystemExit``，不静默跳过。
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

_PREFIX = "chudong_toolbox.modules."


def bundle_names(modules_root: Path | str,
                 app_dir: Path | str | None = None) -> list[str]:
    """扫描 ``modules_root`` 下全部 ``module_bundle.py`` 的 ``LAZY_IMPORTS``。

    ``app_dir`` 是包根目录（磁盘存在性校验的基准）；不传时取 ``modules_root.parent``。
    返回按文件名排序的 ``list[str]`` —— 与 ``build.spec`` 的 hiddenimports 顺序一致。
    """
    root = Path(modules_root)
    base = Path(app_dir) if app_dir is not None else root.parent
    out: list[str] = []
    for bf in sorted(root.rglob("module_bundle.py")):
        tree = ast.parse(bf.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(t, ast.Name) and t.id == "LAZY_IMPORTS"
                       for t in targets):
                continue
            try:
                values = ast.literal_eval(node.value)
            except (ValueError, TypeError, SyntaxError) as exc:
                raise SystemExit(
                    f"module_bundle 的 LAZY_IMPORTS 不是字面量：{bf}") from exc
            for v in values:
                if not isinstance(v, str) or not v.startswith(_PREFIX):
                    raise SystemExit(
                        f"{bf}: LAZY_IMPORTS 条目必须是 {_PREFIX}* 字符串：{v!r}")
                rel = v.removeprefix("chudong_toolbox.").replace(".", os.sep)
                if not (os.path.isfile(os.path.join(base, rel + ".py"))
                        or os.path.isdir(os.path.join(base, rel))):
                    raise SystemExit(f"{bf} 声明的 {v} 在磁盘上不存在")
                out.append(v)
    return out
