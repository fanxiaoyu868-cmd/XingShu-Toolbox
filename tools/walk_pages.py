# -*- coding: utf-8 -*-
"""无头逐页走查：把 11 个页面全部构建一遍、截图、并挑出"看着能点其实没接线"的按钮。

为什么不等于 `CHUDONG_SELFTEST`：自检只证明"页面构造不抛异常"。本工具多两件事——
1. 每页存一张 PNG，改样式后能人眼比对 —— ⚠ **前提是平台插件给了字体库**：
   offscreen 插件在本机 `QFontDatabase.families()` 返回**空**，PNG 里的中文全是
   豆腐块（布局真、字假）。所以默认 `QT_QPA_PLATFORM=offscreen` 跑出来的图
   **不能**当"已人眼比对"的证据；要比对样式请用 `QT_QPA_PLATFORM=windows` 重跑。
   本工具会在开头声明这一点，并在结论行打 `fonts=<族数>`（0 即"这次没看到字"）。
2. 扫**未接线的按钮**：有文字、未禁用、不可勾选、且 `clicked` 一个接收者都没有的
   `QPushButton` —— 这类"点了没反应"是走查最容易漏、用户最反感的一种死路。

刻意**不调** `bootstrap.startup()`：那会拉起常驻优化（电源锁 / 调度轮询 / 网络探测 /
持久 tweak 自动应用），走查要的是 UI 接线，不是改用户的机器。

用法::

    PY="python"
    QT_QPA_PLATFORM=offscreen "$PY" tools/walk_pages.py            # 截图写 %TEMP%
    QT_QPA_PLATFORM=offscreen "$PY" tools/walk_pages.py --out D:/tmp/walk
    "$PY" tools/walk_pages.py --dead-ok    # 把"存在未接线按钮"也算失败（默认只报告）

退出码：0 = 全部页面构建成功（且未加 --dead-ok 或无死按钮）；1 = 有页面没建起来
（或 --dead-ok 下存在死键）；2 = 探测器自证失败，本次扫描不可信。
⚠ 三个退出码一律经 :func:`_finish` 走 `os._exit`：离屏 Qt 在拆除阶段会
`0xC0000409` fast-fail，把真实退出码盖成"像崩了"（实测 HEAD 纯净副本同现），
读退出码的脚本因此长期看到假红。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent            # chudong_toolbox/
sys.path.insert(0, str(REPO.parent))                      # 让 chudong_toolbox 可导入

#: PySide6 `receivers()` 要的是**归一化签名**，前缀数字是参数个数。
#: 写成 "clicked()" 或 "clicked(bool)" 一律返回 0 ⇒ 每个按钮都被判成死键（假红），
#: 反过来若哪天 Qt 改了规范化规则又可能恒为 0/恒 >0（假绿）。所以 `_detector_works()`
#: 在扫描前先自证一次，不成立就直接退出。
_CLICKED_SIG = "2clicked()"


def _detector_works() -> bool:
    from PySide6.QtWidgets import QPushButton

    wired = QPushButton("probe")
    wired.clicked.connect(lambda: None)
    plain = QPushButton("probe")
    return wired.receivers(_CLICKED_SIG) > 0 and plain.receivers(_CLICKED_SIG) == 0


def _finish(code: int) -> None:
    """带着**真实结论**退出，别让它死在 Qt 拆除阶段。

    实测：离屏模式下本工具所有逻辑跑完、`WALK PASS` 已经打印之后，解释器/Qt 拆除阶段
    会以 `0xC0000409` fast-fail 中止 ⇒ 进程退出码变成 3221226505（Git Bash 里看到 127）。
    用 `git archive HEAD` 导出的纯净副本同样如此 ⇒ 不是我某次改动引入的，而是这套
    PySide6 + offscreen 的固定行为。后果很实在：**任何读退出码的人都会看到假红**，
    于是 `run_all`/CI/交付清单里 walk 这一步等于没有判定。
    所以结论确定之后直接 `os._exit`：先 flush 两路输出（截图在 `grab().save()` 时
    已同步落盘，没有需要 atexit 收尾的东西）。
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def _report(page_index: int, title: str, widget, out_dir: Path) -> tuple[bool, list[str]]:
    """返回 (是否构建成功, 问题列表)。"""
    from PySide6.QtWidgets import QLabel, QPushButton

    problems: list[str] = []
    if widget is None:
        problems.append("面板未构建（_page_widgets[i] is None）")
        return False, problems

    shot = out_dir / f"page_{page_index:02d}.png"
    if not widget.grab().save(str(shot)):
        problems.append(f"截图失败：{shot}")

    dead = sorted({b.text().strip() for b in widget.findChildren(QPushButton)
                   if b.text().strip() and b.isEnabled() and not b.isCheckable()
                   and not b.receivers(_CLICKED_SIG)})
    if dead:
        problems.append("未接线按钮：" + "、".join(dead))
    labels = [l.text().strip() for l in widget.findChildren(QLabel) if l.text().strip()]
    if not labels and not dead:
        problems.append("页面内没有任何可见文本（可能是空面板）")
    print(f"[PAGE] {page_index} {title}: 文本 {len(labels)} 处，截图 {shot.name}")
    return True, problems


def main() -> int:
    parser = argparse.ArgumentParser(description="烬工具箱无头逐页走查")
    parser.add_argument("--out", default="", help="截图输出目录（默认 %TEMP%/jin_walk_<pid>）")
    parser.add_argument("--dead-ok", action="store_true",
                        help="把存在未接线按钮判为失败（默认仅报告）")
    args = parser.parse_args()

    out_dir = Path(args.out) if args.out else Path(tempfile.gettempdir()) / f"jin_walk_{os.getpid()}"
    out_dir.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    #: 走查要看到**全量界面**（精简模式会藏掉两个专家标签）。
    os.environ.setdefault("CHUDONG_SIMPLE_MODE", "0")

    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    from chudong_toolbox.core.app import MainWindow
    from chudong_toolbox.core.framework.registry import descriptors
    from chudong_toolbox.core.theme import apply

    app = QApplication(sys.argv[:1])
    if not _detector_works():
        print("WALK ABORT 死键探测器不成立（PySide 签名规则变了？扫了等于没扫）")
        _finish(2)
    apply(app)
    #: 截图能不能看，取决于平台插件有没有字体库 —— **离屏插件在本机字体族数为 0**
    #: （实测 `QFontDatabase().families()` 返回空，且 `horizontalAdvance("中文")`
    #: 与 `horizontalAdvance("ABCD")` 相等 ⇒ 每字符一律 12px，与字形无关）。
    #: 那种截图里全是豆腐块：布局是真的、字是假的。不声明就等于把一张没法看的图
    #: 交给下一个人当"已人眼比对"的证据。
    font_families = QFontDatabase.families()
    if not font_families:
        print("[!] 字体库为空（offscreen 平台插件的已知行为）⇒ 本次 PNG 里的文字"
              "全是替身方块，只能看布局、不能看字；任何按文字宽度做的判断也不成立。"
              "要人眼比对请用 QT_QPA_PLATFORM=windows 重跑。")
    window = MainWindow()
    window.show()
    for _ in range(6):                       # 让懒加载与布局在离屏渲染里落定
        app.processEvents()

    specs = list(descriptors())
    ok_pages = 0
    failed: list[str] = []
    dead_total = 0
    for i, spec in enumerate(specs):
        try:
            window._switch_page(i, animate=False)
        except Exception as exc:  # noqa: BLE001 - 走查要把异常变成结论而不是崩掉
            print(f"[FAIL] {i} {spec.title}: 切换抛错 {type(exc).__name__}: {exc}")
            failed.append(spec.title)
            continue
        for _ in range(4):
            app.processEvents()
        built, problems = _report(i, spec.title, window._page_widgets[i], out_dir)
        if built:
            ok_pages += 1
        else:
            failed.append(spec.title)
        for p in problems:
            print(f"       [!] {p}")
            if p.startswith("未接线按钮"):
                dead_total += 1

    status = "PASS" if not failed and (dead_total == 0 or not args.dead_ok) else "FAIL"
    print(f"WALK {status} pages={len(specs)} built={ok_pages} failed={len(failed)} "
          f"dead_button_pages={dead_total} fonts={len(font_families)} shots={out_dir}")
    if failed:
        print(f"WALK 未起来的面板：{failed}")
    _finish(0 if status == "PASS" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
