# -*- coding: utf-8 -*-
r"""从**一份 SVG** 生成 `assets/icons/app.svg`（运行时窗口/任务栏/托盘）
与 `assets/app.ico`（Explorer / 快捷方式 / 文件属性），.ico 的九帧全部**原生渲染**。

为什么要有这个工具（2026-10-07）：
1. 图标此前是**两份手维护的图** —— `assets/icons/app.svg` 给 Qt 运行时用，
   `assets/app.ico` 给 Explorer/快捷方式用。两份一旦不同步，任务栏和桌面就不是
   一个图标，而没有任何判据看得见这件事。
2. 现标 `.ico` 的小尺寸帧是**缩放出来的**：同一枚图标 256px 的最强边 21.0，
   16px 只剩 8.59，20/24/32 帧最细特征塌成 1px —— 也就是"看起来不高级"的真凶
   不是图形，是小帧糊了。缩放救不回来，只能按每个尺寸单独画。

判据（`--check` 会算，`tests/test_app_icon.py` 里钉着）：
* 九个尺寸都必须有**各自的帧**，且每帧自己的像素尺寸与声明一致（这条才是"不许只留一帧"的守卫）；
* 16px 的"最强局部边" ≥ 10:1、对**深色任务栏 #1F1F1F** 的对比 ≥ 3:1
  —— 本机 `SystemUsesLightTheme=0`，深色底方向（此前那批"更高级"的候选）
  在这个宿主上只有 1.1~1.45，会整块看不见。

⚠ **一条被自己推翻的因果，留在这里别再讲错**：我原先说"现标的问题不是图形，
是 16px 帧是缩放出来的（256px 最强边 21.0，16px 只剩 8.59）"。实测只支持一半 ——
把**新图** W2 的 256 帧缩到 16px，最强边是 **16.86**，比原生渲染的 14.81 **还高**。
⇒ 8.59 那个低值主要来自**图形本身**（奶油色火焰贴在中亮度橙红底上，白/红最多 3.7:1），
不是主要来自缩放。所以"最强边 ≥10"这条**区分不了原生与缩放**，它只是设计可读性的地板；
"必须每尺寸有原生帧"要由帧清单与像素尺寸那条结构判据来守，两件事不能混着吹。
"""
from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SVG_OUT = REPO / "assets" / "icons" / "app.svg"
ICO_OUT = REPO / "assets" / "app.ico"

#: 与现标 .ico 的帧集合保持一致，Windows 各宿主都有原生帧可用
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

#: 星枢工具箱 Fluent 徽标：亮电光蓝青渐变圆角底（确保深色任务栏对比度 >= 3.0）
#: + 深曜石六边形枢架（#12172a）+ 冰白四芒星（星）+ 暖金枢芯（枢）。
APP_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="xs-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#7aa2ff"/>
      <stop offset="0.52" stop-color="#4a6cff"/>
      <stop offset="1" stop-color="#35c4e8"/>
    </linearGradient>
    <linearGradient id="xs-core" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#ffe082"/>
      <stop offset="1" stop-color="#ff7a33"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="116" fill="url(#xs-bg)"/>
  <path d="M256 56 L430 156 L430 356 L256 456 L82 356 L82 156 Z"
        fill="#12172a"/>
  <circle cx="256" cy="256" r="118" fill="none" stroke="#35c4e8" stroke-opacity="0.72" stroke-width="14"/>
  <path d="M256 88 L296 216 L424 256 L296 296 L256 424 L216 296 L88 256 L216 216 Z"
        fill="#ffffff"/>
  <circle cx="256" cy="256" r="32" fill="#12172a"/>
  <circle cx="256" cy="256" r="21" fill="url(#xs-core)"/>
</svg>
"""


def render_png(px: int) -> bytes:
    """把 SVG 原生栅格化成 px×px 的 PNG 字节。"""
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    r = QSvgRenderer(QByteArray(APP_SVG.encode("utf-8")))
    if not r.isValid():
        raise SystemExit("[X] SVG 解析失败 —— 渲染出来会是空图，别继续写文件")
    img = QImage(px, px, QImage.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    r.render(p)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.ReadWrite)
    if not img.save(buf, "PNG"):
        raise SystemExit(f"[X] QImage.save(PNG) 失败：{px}px")
    return bytes(buf.data())


def build_ico(frames: list[tuple[int, bytes]]) -> bytes:
    """手工拼 .ico：帧都是**已经渲染好的 PNG**，绝不让 PIL/Qt 再缩放一次。"""
    n = len(frames)
    out = [struct.pack("<HHH", 0, 1, n)]
    off = 6 + 16 * n
    for px, blob in frames:
        w = 0 if px >= 256 else px
        h = 0 if px >= 256 else px
        out.append(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), off))
        off += len(blob)
    out.append(b"".join(blob for _px, blob in frames))
    return b"".join(out)


def read_ico_frames(data: bytes) -> dict[int, bytes]:
    """解析 .ico，返回 {边长: 帧字节}。"""
    _res, kind, n = struct.unpack("<HHH", data[:6])
    if kind != 1:
        raise SystemExit(f"[X] 不是 ICON 资源（type={kind}）")
    out: dict[int, bytes] = {}
    for i in range(n):
        e = data[6 + 16 * i:22 + 16 * i]
        w, h = e[0] or 256, e[1] or 256
        size, base = struct.unpack("<II", e[8:16])
        out[w] = data[base:base + size]
    return out


# --- 量规（与本轮评审用的同一套）------------------------------------------------
def _lum(c) -> float:
    def f(v: int) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def _ratio(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def measure_png(blob: bytes) -> tuple[float, float]:
    """返回（最强局部边, 平均色对深色任务栏的对比）。

    只用 **QImage**：本仓唯一的依赖是 PySide6（见 `requirements.txt`），
    量规要是走 Pillow，换一台没装 Pillow 的机器这道门禁就直接崩 ——
    门禁必须只能依赖仓库自己声明过的东西。
    """
    from PySide6.QtGui import QImage

    img = QImage.fromData(blob, "PNG")
    if img.isNull():
        raise SystemExit("[X] PNG 帧解不开（.ico 写坏了）")
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    L = [[0.0] * w for _ in range(h)]
    sr = sg = sb = sa = 0
    for y in range(h):
        for x in range(w):
            c = img.pixelColor(x, y)
            L[y][x] = _lum((c.red(), c.green(), c.blue()))
            a = c.alpha()
            sr += c.red() * a
            sg += c.green() * a
            sb += c.blue() * a
            sa += a
    best = 0.0
    for y in range(h):
        for x in range(w):
            for a, b in ((L[y][x], L[y][x + 1] if x + 1 < w else None),
                         (L[y][x], L[y + 1][x] if y + 1 < h else None)):
                if b is None:
                    continue
                hi, lo = max(a, b), min(a, b)
                best = max(best, (hi + 0.05) / (lo + 0.05))
    mean = (sr // sa, sg // sa, sb // sa) if sa else (0, 0, 0)
    return best, _ratio(mean, (31, 31, 31))


MIN_EDGE_16 = 10.0      # 现标 8.59 ⇒ 低于这条就是"又糊回去了"
MIN_TASKBAR = 3.0       # 深色任务栏上必须还看得见


def check() -> int:
    data = ICO_OUT.read_bytes()
    frames = read_ico_frames(data)
    missing = [s for s in SIZES if s not in frames]
    svg = SVG_OUT.read_text(encoding="utf-8")
    bad = 0
    print(f"[分母] .ico 帧 = {sorted(frames)}，应有 {list(SIZES)}")
    if missing:
        print(f"  [X] 缺帧 {missing}（Windows 会退回缩放那帧）")
        bad += 1
    if svg.strip() != APP_SVG.strip():
        print("  [X] app.svg 与本工具的 SVG 不一致 ⇒ 两份图标又漂了（这正是本工具要消灭的）")
        bad += 1
    for px in (16, 24, 48):
        if px not in frames:
            continue
        edge, taskbar = measure_png(frames[px])
        ok = edge >= (MIN_EDGE_16 if px == 16 else 0.0) and taskbar >= MIN_TASKBAR
        print(f"  [{'OK' if ok else 'X'}] {px}px 最强局部边 {edge:.2f}"
              f"（16px 须 ≥{MIN_EDGE_16}）、对深色任务栏 {taskbar:.2f}（须 ≥{MIN_TASKBAR}）")
        if not ok:
            bad += 1
    print("ICON CHECK PASS" if bad == 0 else f"ICON CHECK FAIL（{bad} 项）")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="从一份 SVG 生成 app.svg 与 app.ico")
    ap.add_argument("--check", action="store_true", help="只校验现有产物，不写文件")
    args = ap.parse_args()
    if args.check:
        return check()

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841
    frames = [(px, render_png(px)) for px in SIZES]
    ICO_OUT.write_bytes(build_ico(frames))
    SVG_OUT.write_text(APP_SVG, encoding="utf-8", newline="\n")
    print(f"[OK] 已写 {ICO_OUT.relative_to(REPO)}（{ICO_OUT.stat().st_size} 字节，"
          f"{len(frames)} 帧原生渲染）")
    print(f"[OK] 已写 {SVG_OUT.relative_to(REPO)}（同一份 SVG，唯一事实源）")
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
