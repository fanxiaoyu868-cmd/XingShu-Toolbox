# -*- coding: utf-8 -*-
"""ISS-192：`QTimer.singleShot` 的延后回调必须带 context —— 四格真值表 + 形状锁。

现场（2026-10-18，本轮实测，不是抄文档）：`core/app.py` 原来写着
``QTimer.singleShot(0, lambda: self._switch_page(0, animate=False))``。把窗口
先销毁再跑一轮事件循环，实测从 Qt 的定时器回调帧里抛出
``RuntimeError: libshiboken: Internal C++ object (QStackedWidget) already deleted.``
—— 异常穿过 C++ 帧往外逃，在 windowed 产物里没有 try/except 接得住它。

四格真值表（`TestDeferredSemantics` 逐格钉住，全部用裸 `QObject`，不需要建窗口）：

| 调用形状 | 回调是否读 context | 实测结果 |
|---|---|---|
| 二参 `singleShot(0, cb)` | 读 | **开火 ⇒ RuntimeError 从 processEvents 里抛出** |
| 二参 | 不读 | 开火（这一格证明"三参被取消"不是"根本没排上队"） |
| 三参 `singleShot(0, ctx, cb)` | 读 | **不开火**（context 析构即取消） |
| 三参 + context 存活 | — | 开火（反向对照，防整条判据空转） |

形状锁（`TestSingleShotShape`）：产品代码里**不许**再出现"二参 + lambda"这种
延后回调（二参 + 具名可调用如 `app.quit` 放过：它不攥着某个窗口）。阳性对照与
真扫描**共用同一个采集函数**，否则"判据没抓到"和"判据没看" again 同形
（本仓第 N 次立这条，见记忆 42/50/60）。
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = _env_guard.REPO_PATH
PRODUCT_DIRS = ("core", "modules", "tray")


def _singleshot_calls(source: str, rel: str) -> list[dict]:
    """一个文件里所有 `QTimer.singleShot(...)` 调用（返回列表，不打印）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    out: list[dict] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        # 认 `QTimer.singleShot` 与 `self.singleShot` 两种属性链，名字对上就行
        if not (isinstance(f, ast.Attribute) and f.attr == "singleShot"):
            continue
        out.append({
            "file": rel,
            "line": node.lineno,
            "argc": len(node.args),
            "second_is_lambda": (len(node.args) >= 2
                                 and isinstance(node.args[1], ast.Lambda)),
        })
    return out


def bare_lambda_sites(source: str, rel: str) -> list[dict]:
    """违规形状：**二参 + 第二个参数是 lambda**（延后回调攥着闭包里的对象）。"""
    return [c for c in _singleshot_calls(source, rel)
            if c["argc"] == 2 and c["second_is_lambda"]]


def product_py_files() -> list[Path]:
    skip = {"__pycache__", "dist", "build", "_internal"}
    out: list[Path] = []
    for d in PRODUCT_DIRS:
        root = REPO / d
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.py")):
            if skip & set(p.relative_to(REPO).parts):
                continue
            out.append(p)
    return out


class TestSingleShotShape(unittest.TestCase):
    """形状锁：产品代码里不许再有"二参 + lambda"的延后回调。"""

    @classmethod
    def setUpClass(cls):
        cls.files = product_py_files()
        cls.calls: list[dict] = []
        cls.hits: list[dict] = []
        for p in cls.files:
            text = p.read_text(encoding="utf-8")
            rel = p.relative_to(REPO).as_posix()
            cls.calls += _singleshot_calls(text, rel)
            cls.hits += bare_lambda_sites(text, rel)

    def test_分母必须自证覆盖不是零(self):
        self.assertGreaterEqual(len(self.files), 200,
                                f"只扫到 {len(self.files)} 个产品文件 ⇒ 射程塌陷")
        self.assertGreaterEqual(len(self.calls), 3,
                                f"只扫到 {len(self.calls)} 处 singleShot ⇒ 本判据没有对象")

    def test_产品里没有二参加lambda的延后回调(self):
        self.assertEqual(
            self.hits, [],
            "违规站点: " + "; ".join(f"{h['file']}:{h['line']}" for h in self.hits))

    def test_已知站点逐个点名必须带context(self):
        """已知三处延后回调逐个点名：谁退回二参，这里当场红在那一行。"""
        by_file: dict[str, list[dict]] = {}
        for c in self.calls:
            by_file.setdefault(c["file"], []).append(c)
        for rel, want in (("core/app.py", 2), ("core/framework/bootstrap.py", 2)):
            sites = by_file.get(rel, [])
            self.assertEqual(len(sites), want,
                             f"{rel} 的 singleShot 站点数应当是 {want}，"
                             f"现测 {len(sites)} ⇒ 请同步本判据")
            for s in sites:
                self.assertEqual(s["argc"], 3,
                                 f"{rel}:{s['line']} 退回二参了（延后回调没有 context）")

    def test_阳性对照与真扫描共用同一个采集函数(self):
        """坏形状必须被抓、好形状必须不被抓 —— 且走的是生产同一个 `bare_lambda_sites`。"""
        bad = "from PySide6.QtCore import QTimer\nQTimer.singleShot(0, lambda: w.f())\n"
        good = "from PySide6.QtCore import QTimer\nQTimer.singleShot(0, w, lambda: w.f())\n"
        named = "from PySide6.QtCore import QTimer\nQTimer.singleShot(0, app.quit)\n"
        self.assertEqual(len(bare_lambda_sites(bad, "<synthetic>")), 1,
                         "阳性对照没被抓到 ⇒ 采集器是瞎的")
        self.assertEqual(bare_lambda_sites(good, "<synthetic>"), [],
                         "带 context 的写法被误报")
        self.assertEqual(bare_lambda_sites(named, "<synthetic>"), [],
                         "具名可调用（不攥窗口）被误报")


class TestDeferredSemantics(unittest.TestCase):
    """真值表：context 析构后，二参开火并炸、三参被取消；context 活着三参照样开火。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _run(self, three_arg: bool, touch: bool) -> tuple[list, str]:
        from PySide6.QtCore import QEvent, QObject, QCoreApplication, QTimer
        ctx = QObject()
        ctx.setObjectName("probe-ctx")
        log: list[str] = []

        def cb():
            log.append("called")
            if touch:
                log.append(ctx.objectName())   # 真去读那个 C++ 对象

        if three_arg:
            QTimer.singleShot(0, ctx, cb)
        else:
            QTimer.singleShot(0, cb)
        ctx.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        err = ""
        caught: list[str] = []
        old_hook = sys.excepthook

        def _hook(tp, val, tb):
            caught.append(f"{tp.__name__}: {val}")

        sys.excepthook = _hook
        try:
            try:
                self.app.processEvents()
            except RuntimeError as exc:      # 二参 + 读已析构对象：异常从 C++ 回调帧逃出来
                err = str(exc)
        finally:
            sys.excepthook = old_hook
        if not err and caught:
            err = " | ".join(caught)
        return log, err

    def test_二参在context析构后仍开火并抛出RuntimeError(self):
        log, err = self._run(three_arg=False, touch=True)
        self.assertEqual(log, ["called"], "二参版没开火 ⇒ 下面那格失去意义")
        self.assertIn("already deleted", err,
                      "二参版应当从 Qt 回调帧里抛出 use-after-delete")

    def test_二参不读context时也开火(self):
        """这一格是"排上队了"的证明 —— 否则三参的『不开火』可以是『根本没注册上』。"""
        log, err = self._run(three_arg=False, touch=False)
        self.assertEqual(log, ["called"])
        self.assertEqual(err, "")

    def test_三参在context析构后被取消(self):
        log, err = self._run(three_arg=True, touch=True)
        self.assertEqual(log, [], "带 context 的回调仍在析构后开火 ⇒ 修法无效")
        self.assertEqual(err, "")

    def test_反向对照_context存活时三参照样开火(self):
        from PySide6.QtCore import QObject, QTimer
        live = QObject()
        hit: list[str] = []
        QTimer.singleShot(0, live, lambda: hit.append("fired"))
        self.app.processEvents()
        self.assertEqual(hit, ["fired"],
                         "context 活着也不开火 ⇒ 三参版根本没生效，上面那格是空判据")
        del live


if __name__ == "__main__":
    unittest.main(verbosity=2)
