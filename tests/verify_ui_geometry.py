# -*- coding: utf-8 -*-
r"""UI 几何门禁：在**窗口能拉到的最窄处**量每个带文本控件，裁字/溢出即红。

为什么需要它（2026-10-07）：全站每一页、1100+ 个带文本控件，此前**没有任何一条判据**
量过"文字放得下吗"。`walk_pages` 量的是接线（按钮有没有连槽），`verify_indicator_accent`
量的是配色，样式一改只要不抛异常就全绿。而裁字是**尺寸相关**的：窗口拉窄、系统缩放
125%、用户换字体都会让同一句话突然放不下 —— 截图只能证明"这一张图里没看到"，
不能证明"放不下"这件事没发生。

三条让它不至于变成摆设的设计：
1. **字体库前置**。本机实测 `QT_QPA_PLATFORM=offscreen` 时 `QFontDatabase.families()`
   返回**空表**，中文与 ASCII 被量成同一个宽度 ⇒ 离屏态量的全是替身字形。
   本门禁遇到空字体库会**用 windows 平台重启自己**（不调 `show()`，不会闪窗口），
   绝不"扫不到就当 0 违规"。
2. **分母**。量到的控件数低于 `MIN_MEASURED` 即红 —— 不然"0 命中"和"探针瞎了"
   在证据上不可区分（本仓反复踩的那条）。
3. **双向对照**。合成一个一定放不下的控件，判据必须报它；再合成一个放得下的，
   必须归零。

已知看不见什么（别把本门禁当成"排版都对"）：
* 横向量 `minimumWidth`、纵向量两类：wordWrap 的 `QLabel`（按 `boundingRect` 现算需要多高）
  与**手写 `\n` 的多行控件**（按「非空行数 × 行高」，是下界，不扣 QSS padding 与指示器）；
  **不量**重叠、不量截断后是否还读得懂、不量"挤不挤"（只量"放不下"）；
* wordWrap 标签**不做横向判定，这是量过之后的决定**（见下面"wordWrap 标签的横向"）；
* 用的是 `minimumWidth`，比用户实际窗口更苛刻，但**不测**极宽窗口下的拉伸错位；
* 缩放只测到"字号 ×1.25"这一档（近似本机真实 125%），不遍历 150%/175%。

wordWrap 标签的横向：查过，不可达，所以**不加**这条判据（2026-10-18 本轮量）
------------------------------------------------------------------------------
`Qt.TextWordWrap` 只在**词边界**折行，所以"比可用宽还长的不可分片段"理论上会从右边切掉，
而本门禁对 wordWrap 标签整块跳过横向判定 —— 这个组合看着就像又一个盲区。三条读数：

1. **机制是真的**：一个 284px 的驼峰标识放进 200px 宽的顶层标签，`boundingRect(TextWordWrap)`
   仍报宽 284（超出 84），像素墨色顶到右边界。顺带推翻一个假设：**反斜杠不是断行点**
   （`HKLM\\SOFTWARE\\...` 这种注册表路径两口径一致判溢出 +240/+241px）。
2. **但全仓 134 个可见 wordWrap 标签里违规 0 个**，且**没有一个**标签的祖先带
   `setFixedWidth`/`setMaximumWidth`（钉宽 ⇒ 撑不开 ⇒ 只能切，那是唯一可达的形状）。
3. **为什么撑不开就切不到**：把 891px 的不可分路径塞进一张真卡的描述里，
   标签宽 467→912、卡片 831→1276、页 879→1324，而窗口仍 980
   ⇒ Qt 把 `minimumSizeHint` 的宽度一路上抛，后果是**列被撑宽 / 出现横向滚动**，不是裁字。

⇒ 结论：这条判据在**当前布局结构下**没有可构造的失效形状，按"写不出对照的守卫等于没装"
（同一天删掉 `_laid_out` 里那道不可观察比较用的就是这条）不加。
**什么时候要回来查**：任何人给含 wordWrap 标签的容器加 `setFixedWidth`/`setMaximumWidth`，
或把描述文本改成必须钉宽显示的形式 —— 那时上面第 2、3 条同时失效，判据立刻变成可达。
复现配方见沙箱 `tmp_probe_longword*.py` / `tmp_probe_token_reach.py` / `tmp_probe_pinned.py`。

产物分支（2026-10-19，ISS-194）：本门禁量的是源码树，凭什么说产物也这样？
------------------------------------------------------------------------------
交付说明里长期写着"界面读数是源码态离屏渲染的"（v1.2.100~105 的 §6 都点过名）。
源码与产物之间的输入分三类，**各有归宿，别一句话糊过去**：

1. **代码**：QSS 是 `core/theme.py` 里的字符串字面量（实测全仓没有 `.qss` 文件；
   `core/` 与 `modules/` 里 `QPixmap(` 只出现 3 处且全是 `(size, size)` 程序化构造，
   没有按路径加载的图片）⇒ "样式进没进产物"归 `verify_artifact_ledger` 的字节签名
   （v1.2.105 实测 211 个包内模块同构、不同构 0）。
2. **资源字节**：图标是 `assets/icons/*.svg`，由 `core/icons.py` 用 `open()` 读原文、
   替换 `__COLOR__` 后交给 `QSvgRenderer` 现算尺寸 —— 这一条**此前任何门禁都没核过**。
   本节的分母**由插桩量出来**（`builtins.open` 与 `io.open` 两条绑定各钩一次，
   因为 `pathlib` 只走后者），本轮实测 18 个仓内资源，onefile TOC 与 onedir
   `_internal` 两侧逐字节相同。为什么不写死一份 `assets/` 清单：手抄清单从写下那刻
   就开始过期，UI 换个图标就静默失去覆盖，而门禁照绿。
3. **运行时环境**：字体族与系统缩放不属于产物（本机 167 个字体族），产物里带的是
   Qt 平台插件、字体表由操作系统给 ⇒ **本节不声称覆盖它**。

**为什么不干脆"跑一遍产物再量几何"**：那要么把这套测量装进产品（新增 env 开关 +
重出包，为一条门禁扩产品面），要么取巧从 PYZ 里 marshal 出代码对象、在本进程拼一个
假 `chudong_toolbox` —— 后者会让"源码模块冒充产物模块"变成**静默可能**，正是本仓
反复在抓的假绿形状。所以本节口径收在"字节相同 ⇒ 源码态量测可迁移"，不多不少。
**钩子盖不到的读法**：`io.open_code`（import 机制走它，本轮实测记到 0 次代码文件，
代码由第 1 条那扇门管）与 `os.open`/`os.read` 这类低层读；后者由"图标缓存对账"
那段兜住 —— 缓存里的每一项都必须是采集到的读，绕过去就当场红。
**还有一类盲区要点名**：分母是「**本次执行到**的读」—— 因配置/开关而没走到的分支里
读的文件不在分母里（本机默认配置下 18 个；换一个打开更多功能的配置应当更多）。
这不是缺陷，是覆盖面边界；要扩大它得让测量真的走到那些分支，而不是往清单里补名字。
"""
from __future__ import annotations

import os
import sys

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BASE not in sys.path:
    sys.path.insert(0, BASE)
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("CHUDONG_NO_CONFIG_FLUSH", "1")   # 跑门禁不许改玩家 config.json
#: 门禁按**全量界面**测量：精简模式默认会藏掉两个专家标签，别让它们从覆盖面里
#: 静默消失（"门禁绿"≠"门禁量了"）。
os.environ.setdefault("CHUDONG_SIMPLE_MODE", "0")

import _artifact as _A                                   # noqa: E402

REEXEC_MARK = "JIN_UI_GEOMETRY_REEXEC"
MIN_MEASURED = 600          # 14 页实测 1100+，掉到 600 以下就是扫不到东西
MIN_VERTICAL = 60           # 实测 wordWrap 可见标签 127 个（15 页），掉到 60 以下是扫不到
BTN_PAD = 16                # 按钮样式内边距的保守估计
DEFAULT_W = 640             # Qt 给"从没被布局过"的 widget 的默认宽（640x480）
#: 图标缓存的下界：产物采集器第③段拿它对账，缓存空的话那把锁就是恒通过的死锁
#: （本仓教训 39「自证样本自己不存在时锁恒通过」）。
#: **实测 16 项**（v1.2.105 本机，`--assets` 打出来的那轮）；这里钉 8 而不是 16，
#: 因为"某一页的图标没被加载"是真会发生的变化，而 0 与 16 之间那条线才是我要的。
MIN_ICONS = 8


def _font_families(app) -> list:
    from PySide6.QtGui import QFontDatabase
    return QFontDatabase.families()


def _need_px(w) -> int:
    """多行文本要**逐行取最大**：`horizontalAdvance("A\nB")` 会把换行符算成一个
    宽字形（实测 150px，两行各自只有 45/25px）⇒ 直接拿它当"需要的宽度"
    会把每个多行按钮都误报成裁字。
    """
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QCheckBox, QPushButton, QRadioButton, QToolButton

    text = w.text()
    if isinstance(w, (QPushButton, QToolButton, QCheckBox, QRadioButton)):
        text = text.replace("&", "")
    fm = QFontMetrics(w.font())
    return max((fm.horizontalAdvance(line) for line in text.split("\n")), default=0)


def _have_px(w) -> int:
    from PySide6.QtWidgets import (QPushButton, QStyle, QStyleOptionButton,
                                   QToolButton)

    if isinstance(w, QPushButton):
        #: 这里以前是 `width - BTN_PAD`，而 BTN_PAD 是**手填的 16**：QSS 真正生效的
        #: 内边距没进公式，于是顶栏那颗「固定宽 30 + padding 11/边 ⇒ 实际只剩 6px」
        #: 的收藏按钮把 10.7px 的 ☆ 裁成空白也没人判红（ISS-138）。
        #: 改成问样式本人：`SE_PushButtonContents` 已经把 QSS 的 padding 算进去了。
        opt = QStyleOptionButton()
        opt.initFrom(w)
        opt.text = w.text()
        try:
            r = w.style().subElementRect(QStyle.SubElement.SE_PushButtonContents,
                                         opt, w)
        except Exception:      # noqa: BLE001 - 拿不到就退回旧公式，别让门禁整个失效
            r = None
        if r is not None and r.width() > 0:
            return r.width()
    m = w.contentsMargins()
    pad = BTN_PAD if isinstance(w, (QPushButton, QToolButton)) else 0
    return w.width() - m.left() - m.right() - pad


def _laid_out(w) -> bool:
    """纵向判据的前置闸：**控件必须是其父布局的成员**，否则不判。

    为什么需要：`WA_DontShowOnScreen` 下从没被布局过的控件会留着一个"看着像尺寸"的
    `height()`（28/46px 这类），与 `heightForWidth` 一比就"撑破"—— 第一版纵向判据
    就是这么误报 3 处的。`width() == 640` 那道闸只挡得住"整个布局没跑过"，
    挡不住"这个标签压根不在布局里"（浮层、手动 resize 的临时件）。

    ⚠ 这里**故意不做**"布局项几何 == 控件几何"那层更严的比较：本轮实测造不出反例 ——
    对脏布局调 `QLayoutItem::geometry()` 会现算新值，两者永远相等，于是那半条判断
    恒真、属于不可观察的死闸（本仓规矩：写不出对照的守卫等于没装，宁可删）。
    真需要它的那天，要先交出一个能构造的失效形状。
    """
    par = w.parent()
    lay = par.layout() if par is not None else None
    if lay is None:
        return False
    for i in range(lay.count()):
        if lay.itemAt(i).widget() is w:
            return True
    return False


def _texty(root):
    from PySide6.QtWidgets import (
        QCheckBox, QLabel, QPushButton, QRadioButton, QToolButton)
    for cls in (QLabel, QPushButton, QCheckBox, QRadioButton, QToolButton):
        for w in root.findChildren(cls):
            yield w


def _activate_all(root) -> int:
    """递归 activate 每一条子布局。

    只 activate 页面顶层布局是不够的：页4 那种带子标签页的页面，非当前标签里的
    控件从没被算过几何，会一直停在 Qt 默认的 640x480 ⇒ 门禁把"没算过"报成"裁字"
    （第一版就是这样误报了 4 处）。返回 activate 过的布局条数，作为覆盖面的一部分。
    """
    from PySide6.QtWidgets import QWidget

    n = 0
    lay = root.layout()
    if lay is not None:
        lay.activate()
        n += 1
    for child in root.findChildren(QWidget):
        cl = child.layout()
        if cl is not None:
            cl.activate()
            n += 1
    return n


def _nav_metrics(app, height: int):
    """量侧栏导航区「要不要滚动才能看全部分类」。

    返回 (视口高, 内容高, 可滚距离)；任何一环找不到就返回 None —— 调用方必须把
    None 当**探针失效**判红，不能当"没有滚动条所以通过"（报 0 先怀疑探针）。

    另建一个窗口实例：主流程那个已经被 resize 到最窄 900 高，量不到默认尺寸下的真相。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QScrollArea

    from chudong_toolbox.core.app import MainWindow

    win = MainWindow()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    if height < win.minimumHeight():
        win.setMinimumHeight(height)
    win.resize(1280, height)
    #: 「收藏」快捷区只有用户配了收藏才渲染（按真实配置走 ⇒ 换台机器就多一截高度，
    #: 判据会变成"看人脸色"）。这条要量的是**导航本身**放不放得下，先把可选区藏掉。
    quick = getattr(win, "_quick", None)
    if quick is not None:
        quick.setVisible(False)
    win.show()
    try:
        nav = win.findChild(QFrame, "SideNav")
        area = nav.findChild(QScrollArea) if nav is not None else None
        if area is None or area.widget() is None:
            return None
        _activate_all(nav)
        for _ in range(3):
            app.processEvents()
        return (area.viewport().height(), area.widget().sizeHint().height(),
                area.verticalScrollBar().maximum())
    finally:
        win.close()


def _focus_tab_ancestors(tabs) -> None:
    """把包裹 ``tabs`` 的所有外层 QTabWidget 逐层切到包含它的那一页（ISS-206）。

    二级标签结构下，内层 QTabWidget 的页面在「外层当前页不是本组」时
    ``isHidden()`` 为真，:func:`scan` 会整页跳过 —— 于是判据照样 12/12 绿，
    分母却从 1155 缩到 1037（实测）。这正是 ISS-139「量不到 ≠ 没问题」的形状。
    这里从最外层往内逐层 ``setCurrentIndex``，保证轮到内层时它真的可见。
    """
    from PySide6.QtWidgets import QTabWidget

    ancestors = []
    p = tabs.parentWidget()
    while p is not None:
        if isinstance(p, QTabWidget):
            ancestors.append(p)
        p = p.parentWidget()
    target = tabs
    for outer in reversed(ancestors):       # 外 → 内
        for i in range(outer.count()):
            w = outer.widget(i)
            if w is target or (w is not None and w.isAncestorOf(target)):
                outer.setCurrentIndex(i)
                target = w
                break


def scan_with_tabs(page, app) -> tuple[list[str], dict]:
    """扫一页，**并且逐页切换它内部的标签页**。

    `scan()` 会跳过 `isHidden()` 的控件 —— 而非当前标签页整页都是隐藏的，
    于是**所有标签页里的内容从来没被量过**（tweaks 的 6 个标签、
    设置页改成 4 个标签之后更是如此）。量不到的东西就等于没有判据，
    所以这里逐个切过去、activate、再扫一遍。
    """
    from PySide6.QtWidgets import QTabWidget

    def settle() -> None:
        for _ in range(3):
            app.processEvents()

    seen: set = set()
    problems, stats = scan(page, settle=settle, seen=seen)
    for tabs in page.findChildren(QTabWidget):
        _focus_tab_ancestors(tabs)      # 嵌套标签：先让祖先把它显示出来再量
        labels = [tabs.tabText(i) for i in range(tabs.count())]
        for i in range(tabs.count()):
            tabs.setCurrentIndex(i)
            inner = tabs.widget(i)
            _activate_all(inner)
            settle()
            p2, s2 = scan(inner, settle=settle, seen=seen)
            problems += [f"标签「{labels[i]}」：{x}" for x in p2]
            for k, v in s2.items():
                stats[k] = stats.get(k, 0) + v
            stats["标签页扫过"] = stats.get("标签页扫过", 0) + 1
        tabs.setCurrentIndex(0)
        _activate_all(page)
        app.processEvents()
    return problems, stats


def scan(root, settle=None, seen: set | None = None) -> tuple[list[str], dict]:
    """返回（问题清单，计数）。计数里"宽度为0未参与"必须被看见，否则分母是假的。

    `seen` 是**同一个页面内的去重集**（ISS-190 顺带修的口径问题）：`scan_with_tabs`
    先扫整页、再逐个切页签扫，而**当前页签的内容会被这两遍各算一次** —— 于是分母虚高、
    同一处缺陷报两遍（本版实测 9~11 个受害者报成 18 处）。非当前页签在整页那一遍里
    `isVisible()` 为假、在进入 `seen` 之前就被跳过，所以去重不会漏量任何控件。

    `settle` 是给**测量中间态**留的第二次机会（ISS-188）：面板里有一批文本是后台
    回调填进来的（电源页「当前推荐」、调度页的快照清单等）。如果回调正好落在本
    测量循环中间（全站 1500+ 个控件要量好几秒），那一刻 `sizeHint()` 已经按新文本
    变宽，而 `width()` 还停在"空文本时布局给的那几个像素"—— 报出来的就是
    `需 194px > 有 7px` 这种**用户根本没见过**的裁字。
    所以候选红点先跑一轮事件循环再量一次：真裁字在重排之后仍然放不下（父窗口就 40px，
    重排救不了它），中间态会自己消失。**放行的那些计入盲区数**，不静默吞掉。
    """
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QLabel

    from chudong_toolbox.core.ui import wrapped_need_height

    stats: dict = {}
    problems: list[str] = []
    for w in _texty(root):
        # `isHidden()` **只看控件自己的隐藏标志，不继承祖先**：非当前页签里的控件
        # 自身没被 hide 过，于是整页从未布局过的东西也被量了 —— 拿到的是 Qt 默认宽
        # 640 折算下来的 166px，报成"横向裁字"。用 `isVisible()`（含祖先链）才对，
        # 覆盖面不因此缩小：下面 `scan_with_tabs()` 会逐个切过去、布局稳定后再扫。
        if not w.text().strip() or not w.isVisible():
            continue
        if seen is not None:
            if id(w) in seen:
                continue
            seen.add(id(w))
        need, have = _need_px(w), _have_px(w)
        stats["可见带文本"] = stats.get("可见带文本", 0) + 1
        if have <= 0:
            stats["宽度为0未参与"] = stats.get("宽度为0未参与", 0) + 1
            continue
        if w.width() == DEFAULT_W:
            # 仍是 Qt 默认的 640x480 ⇒ 这块布局压根没跑过，量出来的"裁字"是假的。
            # 不参与判定，但**计入盲区数**，由覆盖面那条判据限制它的占比。
            stats["默认宽640未参与"] = stats.get("默认宽640未参与", 0) + 1
            continue
        if isinstance(w, QLabel) and w.wordWrap():
            #: 纵向判据（ISS-190）。wordWrap 标签横向不会裁（放不下就折行），
            #: 会出问题的是**高度**：布局给的高度装不下折出来的那几行，
            #: 最后一行被削掉底部 2~4px —— 中文是方块字，这一刀肉眼看得见。
            #: 「需要多高」用 `core.ui.wrapped_need_height`，**不用** `heightForWidth`：
            #: 后者会把当前高度回读成需求（实测压到 27px 时报 36、撑到 200 后报 200），
            #: 判据会随上一次布局的结果漂移。修法与判据共用这一个函数。
            #: 两道反误报闸：① `_laid_out()`（不在父布局里就不判，计入盲区数）；
            #: ② 与横向同源的 `settle` 第二次机会（ISS-188 那族"填字前/填字后"的中间态）。
            stats["wordWrap纵向已判"] = stats.get("wordWrap纵向已判", 0) + 1
            need_v, have_v = wrapped_need_height(w), w.height()
            if need_v <= 0 or have_v <= 0:
                stats["wordWrap纵向量不到"] = stats.get("wordWrap纵向量不到", 0) + 1
                continue
            if not _laid_out(w):
                stats["wordWrap纵向几何未交付"] = \
                    stats.get("wordWrap纵向几何未交付", 0) + 1
                continue
            #: 这里**故意不做**横向判定，而且不是"忘了"——本轮量过（三条独立证据见文件头
            #: "wordWrap 标签的横向"一节）：折行只发生在词边界，所以超长不可分片段理论上
            #: 会从右边切掉，但本工程里没有任何 wordWrap 标签的宽度被钉住，
            #: Qt 会把最小宽一路上抛 ⇒ 真实后果是"列被撑宽 / 出现横向滚动"，不是裁字。
            #: 判据因此不可达，按同一条规矩（写不出可构造失效形状的守卫等于没装）不加。
            if need_v <= have_v:
                continue
            if settle is not None:
                settle()
                need_v, have_v = wrapped_need_height(w), w.height()
                if need_v <= have_v:
                    stats["填字后重测放行(纵向)"] = \
                        stats.get("填字后重测放行(纵向)", 0) + 1
                    continue
                if not _laid_out(w):
                    stats["wordWrap纵向几何未交付"] = \
                        stats.get("wordWrap纵向几何未交付", 0) + 1
                    continue
            stats["纵向撑破"] = stats.get("纵向撑破", 0) + 1
            problems.append(
                f"{type(w).__name__} 纵向需 {need_v}px > 有 {have_v}px："
                f"「{w.text().strip()[:36]}」")
            continue

        #: 手写 `\n` 的多行文字同样占纵向高度，而上面那条管不到它们 ——
        #: `wordWrap` 是 **QLabel 独有**的属性（给 `QPushButton` 调 `.wordWrap()` 直接
        #: AttributeError），所以"变成几行"这件事在别的控件上只由 `\n` 决定。
        #: 这条是**下界**：只比「非空行数 × 行高」，不扣 QSS padding 与复选框指示器
        #: ⇒ 抓的是"连字都放不下"，不是"挤不挤"。
        #: 加入时全仓实测 22 个多行可见控件（16 按钮 + 6 不开折行的标签），违规 0 处 ——
        #: 这条不是来修 bug 的，是把"没人量过"变成"有人钉着"。
        vlines = [x for x in w.text().split("\n") if x.strip()]
        if len(vlines) > 1:
            stats["多行控件已判"] = stats.get("多行控件已判", 0) + 1
            need_v2 = len(vlines) * QFontMetrics(w.font()).lineSpacing()
            if need_v2 > w.height() and _laid_out(w):
                stats["纵向撑破"] = stats.get("纵向撑破", 0) + 1
                problems.append(
                    f"{type(w).__name__} 纵向需 {need_v2}px（{len(vlines)} 行）"
                    f" > 有 {w.height()}px：「{vlines[0].strip()[:28]}…」")
        if need > have:
            if settle is not None:
                settle()
                need, have = _need_px(w), _have_px(w)
                if need <= have:
                    stats["填字后重测放行"] = stats.get("填字后重测放行", 0) + 1
                    continue
                stats["重测后仍红"] = stats.get("重测后仍红", 0) + 1
            stats["横向裁字"] = stats.get("横向裁字", 0) + 1
            problems.append(
                f"{type(w).__name__} 需 {need}px > 有 {have}px："
                f"「{w.text().strip()[:36]}」")
    return problems, stats


def self_check() -> tuple[bool, str]:
    """三组对照：一定放不下的 / 放得下的 / **延迟填字的中间态**。

    第三组是 ISS-188 配的：门禁红过一次 `需 194px > 有 7px`（电源页「当前推荐」），
    而那个 7px 正是标签**还是空文本时布局分给它的那份宽度** —— 回调落在测量循环中间，
    `sizeHint` 已经按新文本变宽，`width` 还没重排。那不是产品的错，是量错了时刻。
    所以这里主动造出同一个形状，要求：①不跑事件循环时它确实是"假红"的形状
    （跑不出来就**报错**，不许让这条对照空转）；②`settle` 之后它消失；
    ③同一套 `settle` 之后，40px 的真裁字**仍然红**（否则"重测放行"就是把判据废了）。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                                   QSizePolicy, QVBoxLayout, QWidget)

    from chudong_toolbox.core.ui import wrapped_need_height

    long_text = "这是一定会被裁掉的一长串中文文字用于证明判据有牙"
    tight = QWidget()
    tight.resize(40, 30)
    a = QLabel(long_text, tight)
    a.resize(40, 30)
    wide = QWidget()
    wide.resize(900, 30)
    b = QLabel(long_text, wide)
    b.resize(900, 30)
    # 探针必须**真的显示出来**再量：判据现在要求 `isVisible()`（含祖先链），
    # 一个从没 show 的顶层 QWidget 及其子控件全部不可见 —— 那样这个对照会
    # "永远扫不到东西"从而假通过。反过来这也是在证明对照与真扫描走的是同一条判据。
    tight.show(); wide.show()
    _app = QApplication.instance()
    for _ in range(3):
        _app.processEvents()
    try:
        pa, _ = scan(tight)
        pb, _ = scan(wide)
    finally:
        tight.hide(); wide.hide()
    if not pa:
        return False, f"40px 宽的长文本没被判为溢出（need={_need_px(a)} have={_have_px(a)}）"
    if pb:
        return False, f"900px 宽的同一句话被判为溢出（need={_need_px(b)} have={_have_px(b)}）"

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    row = QHBoxLayout(host)
    row.addWidget(QPushButton("智能匹配"))
    late = QLabel("")                  # 面板建好时是空的，文本由后台回调填
    row.addWidget(late)
    row.addStretch(1)
    host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    host.resize(980, 120)
    host.show()
    for _ in range(3):
        app.processEvents()
    late.setText(long_text)            # 故意**不**跑事件循环：这就是那次误报的形状
    transient = _need_px(late) > _have_px(late)

    def settle() -> None:
        for _ in range(3):
            app.processEvents()

    pc, sc = scan(host, settle=settle)
    # `tight` 在上面那段对照结束后被 hide 了；判据现在要求 `isVisible()`，
    # 所以这条"真裁字必须重测后仍红"的对照要重新显示出来才测得到 ——
    # 否则它会以"什么都没测到"的形状假通过（本轮实测就是这么撞上的）。
    tight.show()
    for _ in range(3):
        app.processEvents()
    try:
        pd, sd = scan(tight, settle=settle)
    finally:
        tight.hide()
    if not transient:
        return False, ("延迟填字的中间态没造出来（填字后宽度立刻就对了）"
                       "⇒ settle 这条路径其实没被测到，本对照空转")
    if pc:
        return False, f"跑完事件循环仍判裁字：{pc}"
    if int(sc.get("填字后重测放行", 0)) != 1:
        return False, f"放行计数不对：{sc}"
    if not pd or int(sd.get("重测后仍红", 0)) != 1:
        return False, f"真裁字在重测后被放行了（判据被废）：{pd} {sd}"

    #: --- 纵向那一档的三向对照（ISS-190）-------------------------------------
    #: 三条各管一件事，缺一条就有一段判据从没被执行过：
    #: ①「真被压」必须红，**而且红的那句话必须自己写"纵向需"**（只断"输出了点问题"
    #:    会被横向的红顶掉 —— 断言要认判据自己的话术）；
    #: ②高度够的同一句话必须**被判过且判成放得下**（"没报错"不等于"判过了"，
    #:    所以这里数 `wordWrap纵向已判`，不是数"problems 为空"）；
    #: ③布局从没把几何交给它的标签必须**不判**、且落进"几何未交付"那一档
    #:    （这道闸没有对照，就等于没装 —— 第一版正是缺它才误报 3 处）。
    from PySide6.QtWidgets import QFrame

    wrap_text = "这段中文在三百像素宽下会折成三行用来证明纵向判据有牙且不误报"
    vsqueeze = QWidget()
    vv = QVBoxLayout(vsqueeze)
    vv.setContentsMargins(0, 0, 0, 0)
    vv.setSpacing(0)
    tight_lab = QLabel(wrap_text)
    tight_lab.setWordWrap(True)
    vv.addWidget(tight_lab)
    blocker = QFrame()                       # 纵向 Expanding：把高度吃掉
    blocker.setSizePolicy(blocker.sizePolicy().horizontalPolicy(),
                          QSizePolicy.Policy.Expanding)
    vv.addWidget(blocker)
    vsqueeze.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    vsqueeze.resize(300, 24)
    vsqueeze.show()

    vfit = QWidget()
    vf = QVBoxLayout(vfit)
    vf.setContentsMargins(0, 0, 0, 0)
    loose_lab = QLabel(wrap_text)
    loose_lab.setWordWrap(True)
    vf.addWidget(loose_lab)
    vfit.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    vfit.resize(300, 400)
    vfit.show()

    #: ③布局从没把几何交给它的标签必须**不判**、且落进"几何未交付"那一档
    #: （这道闸没有对照就等于没装 —— 第一版正是缺它才误报 3 处）。
    #: `_laid_out()` 有两条"不判"的路径，一条都不许只靠推理：
    #:   3a 标签是父控件的孩子、但**不在父布局里**（手动 resize 出来的浮层）；
    #:   3c 父控件**压根没有布局**。
    #: 第三条"在布局里但几何被改歪"造不出来（脏布局的 `itemAt().geometry()` 会现算，
    #: 与控件几何永远相等）⇒ 那半条判断已随 `_laid_out` 一起删掉，不留死闸。
    #: 两条各制造一次，要求 `wordWrap纵向几何未交付 == 2` 且一条红都不报。
    vstale = QWidget()
    vst = QVBoxLayout(vstale)                # 3a：布局里只有 spacer，标签不在其中
    vst.addStretch(1)
    orphan = QLabel(wrap_text, vstale)
    orphan.setWordWrap(True)
    orphan.resize(200, 10)                   # 手动定的小尺寸 ⇒ 一比就"撑破"，正是要防的误报

    naked = QWidget()                        # 3c：没有布局的父控件
    free_lab = QLabel(wrap_text, naked)
    free_lab.setWordWrap(True)
    free_lab.resize(200, 10)
    naked.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    naked.resize(300, 300)
    naked.show()

    vstale.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    vstale.resize(300, 300)
    vstale.show()
    for _ in range(4):
        app.processEvents()
    try:
        pv, sv = scan(vsqueeze)
        pv2, sv2 = scan(vfit)
        pv3, sv3 = scan(vstale)
        pv3c, sv3c = scan(naked)
    finally:
        vsqueeze.hide()
        vfit.hide()
        vstale.hide()
        naked.hide()
    v_reds = [x for x in pv if "纵向需" in x]
    if len(v_reds) != 1:
        return False, (f"纵向对照没红或红了多条（应恰好 1 条含「纵向需」）：{pv}")
    if int(sv.get("纵向撑破", 0)) != 1:
        return False, f"纵向红计数不对：{sv}"
    if pv2 or int(sv2.get("wordWrap纵向已判", 0)) != 1:
        return False, (f"高度够的同一句话被误判或压根没判（problems={pv2} "
                       f"已判={sv2.get('wordWrap纵向已判')}）")
    stale_total = (int(sv3.get("wordWrap纵向几何未交付", 0))
                   + int(sv3c.get("wordWrap纵向几何未交付", 0)))
    if (pv3 or pv3c) or stale_total != 2:
        return False, (f"几何交付闸失效（两条『不该判』的路径 3a/3c 现算 {stale_total}，"
                       f"须 2）：{pv3} {pv3c}")

    #: ④纵向那第二次机会（`settle`）也得有对照走过 —— 没有它，"把 settle 分支整段摘掉"
    #: 一样全绿，而 ISS-188 那一族误报就回来了（一条正判据只走一个失败分支的形状）。
    #: 形状要"填字前只有一行高、填字后需要三行"，所以必须留一个 Expanding 的占位件
    #: 把高度吃掉（第一版我没放它 ⇒ 标签一开始就占了整页 300px，中间态造不出来，
    #: 这条对照自己在那儿空转，是它把我自己的判据判红了才发现的）。
    vlate = QWidget()
    vl = QVBoxLayout(vlate)
    vl.setContentsMargins(0, 0, 0, 0)
    late_lab = QLabel("短")                  # 建好时只有一行，余下高度被占位件吃掉
    late_lab.setWordWrap(True)
    vl.addWidget(late_lab)
    late_block = QFrame()
    late_block.setSizePolicy(late_block.sizePolicy().horizontalPolicy(),
                             QSizePolicy.Policy.Expanding)
    vl.addWidget(late_block)
    vlate.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    vlate.resize(300, 300)
    vlate.show()
    for _ in range(4):
        app.processEvents()
    late_lab.setText(wrap_text)              # 故意**不**跑事件循环
    transient_v = (wrapped_need_height(late_lab) > late_lab.height())

    def settle_v() -> None:
        for _ in range(4):
            app.processEvents()

    pv4, sv4 = scan(vlate, settle=settle_v)
    vlate.hide()
    if not transient_v:
        return False, ("纵向中间态没造出来（填字后高度立刻就对了）"
                       "⇒ settle 这条路径没被测到，本对照空转")
    if pv4 or int(sv4.get("填字后重测放行(纵向)", 0)) != 1:
        return False, f"纵向中间态处理不对：problems={pv4} 计数={sv4}"

    #: ⑤「需要多高」这个量**不许依赖控件现在有多高**。
    #: 这条是本轮踩出来的：`QLabel::heightForWidth()` 会把当前高度回读成需求
    #: （实测压到 27px 报 36、撑到 200px 报 200），拿它当口径 ⇒ 判据随上一次布局漂移、
    #: 修法变成每 resize 一次长一截的单向棘轮。现用的 `wrapped_need_height` 必须
    #: 在"撑高 → 收回"前后给出同一个数；给不出就是口径又被人换回去了。
    probe_lab = QLabel(wrap_text)
    probe_lab.setWordWrap(True)
    probe_lab.resize(300, 20)
    n1 = wrapped_need_height(probe_lab)
    probe_lab.setMinimumHeight(200)          # 撑高
    n2 = wrapped_need_height(probe_lab)
    probe_lab.setMinimumHeight(0)            # 收回
    n3 = wrapped_need_height(probe_lab)
    probe_lab.resize(600, 20)                # 变宽 ⇒ 需求必须变小（不是恒等于某个数）
    n4 = wrapped_need_height(probe_lab)
    probe_lab.deleteLater()
    if not n1 or n1 != n2 or n1 != n3:
        return False, (f"「需要多高」随当前高度漂移（{n1} / 撑高 {n2} / 收回 {n3}）"
                       "⇒ 口径被换回 heightForWidth 了，纵向判据与修法两头都不可信")
    if not n4 or n4 >= n1:
        return False, f"变宽之后需求没下降（{n1} → {n4}）⇒ 这个量根本没在按宽度算"

    #: ⑥手写 `\n` 的多行控件走的是**另一支代码**（`wordWrap` 只有 QLabel 有），
    #: 没有对照就等于那条从没被执行过。两头都要：三行塞进一行高必须红，
    #: 给足高度必须**被判过且不红**（数 `多行控件已判`，不是数 problems 为空）。
    #: 形状要用 `setMaximumHeight` 压（第一版想用"矮宿主 + Expanding 占位件"，
    #: 结果按钮拿到自己的 sizeHint 60px、宿主被最小高顶回去 ⇒ 压不出来，对照当场报红给我看）。
    ml_tight = QWidget()
    mt = QVBoxLayout(ml_tight)
    mt.setContentsMargins(0, 0, 0, 0)
    tight_btn = QPushButton("第一行\n第二行\n第三行")
    tight_btn.setMaximumHeight(20)
    mt.addWidget(tight_btn)
    mt.addWidget(QLabel("下面的正常标签"))
    ml_roomy = QWidget()
    mr = QVBoxLayout(ml_roomy)
    mr.setContentsMargins(0, 0, 0, 0)
    mr.addWidget(QPushButton("第一行\n第二行\n第三行"))
    for host, h in ((ml_tight, 200), (ml_roomy, 200)):
        host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        host.resize(220, h)
        host.show()
    for _ in range(4):
        app.processEvents()
    try:
        p6, s6 = scan(ml_tight)
        p7, s7 = scan(ml_roomy)
    finally:
        ml_tight.hide()
        ml_roomy.hide()
    ml_reds = [x for x in p6 if "纵向需" in x and "3 行" in x]
    if len(ml_reds) != 1 or int(s6.get("纵向撑破", 0)) != 1:
        return False, (f"多行控件的判据没反应（三行塞进 20px 高的按钮该红）："
                       f"{p6} 计数={s6}")
    if p7 or int(s7.get("多行控件已判", 0)) != 1:
        return False, (f"多行控件的余量侧误判或压根没判：problems={p7} "
                       f"已判={s7.get('多行控件已判')}")

    return True, (f"40px 判溢出 / 900px 判正常（need={_need_px(a)}）；"
                  f"中间态重测放行 1 处、真裁字重测后仍红 1 处；"
                  f"纵向 6 条对照全过（被压判红 {v_reds[0][:18]} / 够高判绿 / "
                  f"几何未交付拒判 / 填字中间态放行 / 需求不随当前高度漂移，"
                  f"宽 300 需 {n1}px、宽 600 需 {n4}px / 多行按钮 3 行塞 20px 判红、"
                  f"给足判绿）")


#: ---------------- 产物分支：几何判据**读过**的资源必须逐字节进包 ----------------
#:
#: 这一节要补的洞（ISS-194）：本门禁过去只证明"源码那棵树的界面量得干净"，
#: 交付说明里长期写着"界面读数是源码态离屏渲染的"。产物与源码之间有三类输入，
#: 各自有各自的归宿：
#: * **代码**（QSS 是 `core/theme.py` 里的字面量，实测全仓没有 `.qss` 文件）
#:   —— 已由 `verify_artifact_ledger` 按字节签名核到"211 个包内模块同构"；
#: * **资源字节**（图标 SVG 由 `core/icons.py` 用 `open()` 读进来再交给 `QSvgRenderer`）
#:   —— **此前没有任何一道门禁核过**，就是这一节；
#: * **运行时环境**（字体库、系统缩放）—— 不属于产物，见文件头"已知看不见什么"。
#:
#: 为什么分母要**插桩量出来**而不是写一份 `assets/` 清单：判据要说的是
#: "我量到的那些东西在产物里字节相同"，不是"产物里的东西和我手抄的清单相同"。
#: 手抄清单从写下那刻就开始过期（UI 换图标 ⇒ 覆盖静默消失，而门禁照绿）。

_CODE_EXT = {".py", ".pyc", ".pyo", ".pyd", ".dll", ".so"}
_open_hits: list[tuple[str, str]] = []
_real_open: dict[str, object] = {}
_hook_depth = 0


class _RecordOpens:
    """把测量期间的读文件按 **(路径, 通道)** 记下来；可重入，退出时还原。

    为什么记两条通道：`builtins.open` 与 `io.open` 平时是同一个函数对象，但
    `pathlib.Path.read_bytes()` 走的是 `io.open` 那个**绑定** —— 只钩 `builtins.open`
    就会漏掉 pathlib 的读，而"漏读"在门禁上的表现是资源数变少（静默失去覆盖，
    正是本仓教训 39/50 抓过的形状）。两条各装一个带标签的包装，
    于是"钩子接在几条门上"这件事自己就是可断言的。
    """

    def __enter__(self):
        global _hook_depth, _real_open
        import builtins
        import io

        if _hook_depth == 0:
            def make(channel: str):
                def wrapped(file, *args, **kwargs):
                    try:
                        if isinstance(file, (str, os.PathLike)):
                            mode = kwargs.get("mode") or (args[0] if args else "r")
                            if isinstance(mode, str) \
                                    and "r" in mode and "+" not in mode:
                                _open_hits.append(
                                    (os.path.abspath(os.fspath(file)), channel))
                    except Exception:  # noqa: BLE001 — 记账失败绝不能改变 open 的行为
                        pass
                    return _real_open[channel](file, *args, **kwargs)
                return wrapped

            _real_open = {"builtins": builtins.open, "io": io.open}
            builtins.open = make("builtins")
            io.open = make("io")           # noqa: SIM910 — 两条绑定要各自可区分
        _hook_depth += 1
        return self

    def __exit__(self, *exc):
        global _hook_depth
        _hook_depth -= 1
        if _hook_depth == 0 and _real_open:
            import builtins
            import io

            builtins.open = _real_open["builtins"]
            io.open = _real_open["io"]
        return False


_recorder: "_RecordOpens | None" = None


def _start_open_recording() -> None:
    """开始记账（不套 with：测量段有 70 行、且崩溃时本进程就该带着真红退出，
    把 finally 塞进 main 只会让缩进改动盖住真正的判据变化）。"""
    global _recorder
    _recorder = _RecordOpens()
    _recorder.__enter__()


def _stop_open_recording() -> None:
    global _recorder
    if _recorder is not None:
        _recorder.__exit__(None, None, None)
        _recorder = None


def _under(path: str, root: str) -> bool:
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(os.path.abspath(root))
    return p == r or p.startswith(r + os.sep)


def geometry_resource_paths(hits: list[tuple[str, str]]) -> tuple[list[str], dict]:
    """把记到的打开切成「仓内资源」与三类噪声，噪声也要有数（分母得能自证）。"""
    repo = str(_A.REPO)
    stats: dict = {}

    def bump(key: str) -> None:
        stats[key] = stats.get(key, 0) + 1

    out: set[str] = set()
    for path, channel in hits:
        bump("打开次数")
        if not _under(path, repo):
            bump("仓外(不计)")
            continue
        if _under(path, os.path.join(repo, "dist")):
            bump("dist(不计)")
            continue
        if os.path.splitext(path)[1].lower() in _CODE_EXT:
            bump("代码/二进制(由 verify_artifact_ledger 核)")
            continue
        bump("通道:" + channel)
        out.add(path)
    return sorted(out), stats


def audit_geometry_resources(paths: list[str],
                             onefile_bytes, onedir_bytes) -> tuple[list[str], dict]:
    r"""逐个核对：源码里被读到的每个资源，在**两种产物**里都存在且字节相同。

    `onefile_bytes` / `onedir_bytes` 是"给我相对路径、还我字节（没有就 None）"的
    取数函数 —— 做成参数是为了让对照能喂假的产物（不许为了做对照去改 `dist/`）。

    ⚠ 「匹配不上」在这里是**失败**，不是"跳过"：产物条目名带反斜杠（实测
    `assets\icons\app.svg`），如果查表口径不一致，每个条目都会查不到，
    而那看起来正好像"产物里没有它的字节 ⇒ 不用比 ⇒ 通过"（教训 42）。
    """
    repo = str(_A.REPO)
    stats: dict = {"比对资源": 0, "onefile命中": 0, "onedir命中": 0}
    problems: list[str] = []
    if not paths:
        return (["采集器这次没量到任何仓内资源 ⇒ 本分支无从比较，"
                 "不许按「0 个问题」放行（要么 UI 真的不再读文件、要么钩子断了，"
                 "两者都要人看一眼）"], stats)
    for path in paths:
        rel = _A.norm_rel(os.path.relpath(path, repo))
        stats["比对资源"] += 1
        try:
            with open(path, "rb") as fh:      # 显式关：不靠 GC 回收 18 个句柄
                want = _A.sha256_bytes(fh.read())
        except OSError as exc:
            problems.append(f"源码侧读不到 {rel}（{exc.__class__.__name__}）")
            continue
        for form, getter in (("onefile", onefile_bytes), ("onedir", onedir_bytes)):
            try:
                got = getter(rel)
            except Exception as exc:  # noqa: BLE001 — 取数失败要说得出是谁、怎么失败
                problems.append(f"{form} 取 {rel} 失败：{exc.__class__.__name__}: {exc}")
                continue
            if got is None:
                problems.append(f"{form} 里没有 {rel}（几何判据在源码里读过它）")
                continue
            stats[form + "命中"] = stats.get(form + "命中", 0) + 1
            if _A.sha256_bytes(got) != want:
                problems.append(
                    f"{form} 里的 {rel} 与源码不同字节"
                    f"（{want[:12]}… ≠ {_A.sha256_bytes(got)[:12]}…）")
    return problems, stats


def collector_self_proof() -> tuple[bool, str]:
    """钩子必须**自己证明接在执行路径上**，否则"资源数 0"和"钩子断了"不可区分。

    三段，缺一段就有一段判据从没被执行过：
    ① 两条通道各打一次已知文件（`builtins.open` 与 `io.open`）；
    ② 与产物核对**共用同一个** `geometry_resource_paths`（对照不许另写一份解析，
       那是教训 52 的形状）；
    ③ 拿生产数据结构对账：`core.icons._cache` 的每个键都对应一次真读，
       它必须整个出现在采集结果里 —— 若哪天有人把图标读法换成钩子盖不到的通道，
       缓存照样满、采集照样空，这条会当场红。
    """
    from pathlib import Path

    from chudong_toolbox.core import icons as _icons

    marker = str(_A.REPO / "assets" / "icons" / "app.svg")
    if not os.path.isfile(marker):
        return False, f"对照用的样本自己不存在：{marker}"

    live = list(_open_hits)                      # 本次测量已经记到的东西
    globals()["_open_hits"] = probe = []
    try:
        with _RecordOpens():
            open(marker, "rb").read()            # builtins 通道（core/icons.py 走这条）
            Path(marker).read_bytes()            # pathlib 通道（只认 io.open 那条绑定）
    finally:
        globals()["_open_hits"] = probe          # 让下面的读数取 probe
    try:
        chans = {c for p, c in _open_hits if p == marker}
    finally:
        globals()["_open_hits"] = live

    if chans != {"builtins", "io"}:
        return False, (f"两条通道没都接通：样本只被 {sorted(chans) or '(没人)'} 记到"
                       "⇒ 采集面比真实读法窄，资源数不可信")

    cache = getattr(_icons, "_cache", None)
    if cache is None:
        return False, "core.icons._cache 不在了 ⇒ 第③段对账失去对象（口径要重定）"
    if len(cache) < MIN_ICONS:
        return False, (f"图标缓存只有 {len(cache)} 项（实测应 >= {MIN_ICONS}）"
                       "⇒ 本次界面几乎没加载图标，对账样本自己就不成立，锁是空的")
    candidates, _st = geometry_resource_paths(live)   # ← 与实跑共用同一个口径
    #: 对账也要走**同一把尺子** `norm_rel`：采集来的路径是绝对路径（`os.path.abspath`），
    #: 而这里派生的是相对路径；直接拿两种形状做成员判断，一旦大小写/分隔符有差
    #: 就会报成"绕过钩子的通道"（假红），或者更糟 —— 两边都改错时恒绿。
    cand_rel = {_A.norm_rel(os.path.relpath(c, str(_A.REPO))) for c in candidates}
    want_rel = sorted({_A.norm_rel(os.path.join("assets", "icons", f"{k[0]}.svg"))
                       for k in cache})
    missing = [r for r in want_rel if r not in cand_rel]
    if missing:
        return False, (f"图标缓存里 {len(missing)} 个文件没被采集到（例如 {missing[0]}）"
                       f"⇒ 有读取通道绕过了钩子；本次采到 {len(candidates)} 个资源")
    return True, (f"两通道各记到样本；图标缓存 {len(cache)} 项全部在采集结果里"
                  f"（本次共采到 {len(candidates)} 个仓内资源）")


def self_check_artifact() -> tuple[bool, str]:
    """产物核对的四格对照（全用假产物喂，绝不改 `dist/`）。"""
    rel = "assets/icons/app.svg"
    data = (_A.REPO / "assets" / "icons" / "app.svg").read_bytes()
    want = _A.sha256_bytes(data)
    path = str(_A.REPO / "assets" / "icons" / "app.svg")

    # ①采集为空 ⇒ 必须红（"0 个问题"是这节要防的第一号假绿）
    p0, _s0 = audit_geometry_resources([], lambda r: data, lambda r: data)
    if len(p0) != 1 or "无从比较" not in p0[0]:
        return False, f"采集为空时没判红、或红的不是「无从比较」那句：{p0}"

    # ②产物少一个条目 ⇒ 红，且**点名那个文件**（只断"有问题数"会让别的红替它作弊）
    p1, _s1 = audit_geometry_resources([path], lambda r: None, lambda r: data)
    if len(p1) != 1 or rel not in p1[0] or "onefile" not in p1[0]:
        return False, f"onefile 缺条目没红在对的地方：{p1}"

    # ③onedir 字节不同 ⇒ 红，且点名 onedir 与文件名
    p2, _s2 = audit_geometry_resources([path], lambda r: data,
                                       lambda r: data + b" ")
    if len(p2) != 1 or rel not in p2[0] or "onedir" not in p2[0]:
        return False, f"onedir 改一个字节没红在对的地方：{p2}"

    # ④条目名带反斜杠时必须还能匹配上（教训 42：匹配不上长得像"不用比"）
    arch = _A.OnefileArchive.__new__(_A.OnefileArchive)
    arch._by_norm = {_A.norm_rel("assets\\icons\\app.svg"): "assets\\icons\\app.svg"}
    arch._arch = type("_Fake", (), {"extract": lambda self, name: data})()
    arch.exe = "fake"
    if not arch.has(rel) or arch.bytes_for(rel) != data:
        return False, "OnefileArchive 的反斜杠条目名匹配不上 ⇒ 归一化这把尺子断了"
    p3, _s3 = audit_geometry_resources([path], arch.bytes_for, lambda r: data)
    if p3:
        return False, f"按真实条目形状能取到字节，核对却报问题：{p3}"

    # ⑤~⑨ 握手：三种"不该核"的形状各要说得出理由，而**真产物必须放行**。
    #    最后一格是这条对照里最要紧的一格：一个恒拦的握手会把"产物分支从没激活"
    #    伪装成"诚实的降级"，日志上全是 SKIP、SUMMARY 上永远是 0 失败（verify_cli
    #    文件头写的那类"静默永不激活"就长这样）。
    #    ⚠ 没有 `dist/` 时（干净树、或有人清了构建产物）**后两格不适用**：判"产物过旧"
    #    与"真产物放行"必须拿真产物才成立。按需执行、并在 summary 里说清楚，
    #    不能拿空目录假装 —— 实测过一次：副本删掉 dist 后这条门禁 fail=2，
    #    红的就是"真产物被握手拦住"这一格，那是我自己的 bug（无产物本该整体 SKIP）。
    from pathlib import Path
    import tempfile

    src_ver = _A.source_version()
    absent = artifact_handshake(_A.REPO / "no_such_artifact.exe",
                                _A.ONEDIR_EXE, src_ver, 0)
    if "缺" not in absent:
        return False, f"产物不存在时没给出可核的理由：{absent!r}"

    with tempfile.NamedTemporaryFile(suffix=".exe", delete=False) as fh:
        fake = Path(fh.name)          # 存在、但不是 PE ⇒ VERSIONINFO 读不到
    try:
        nosrc = artifact_handshake(fake, fake, "", 0)
        if "__version__" not in nosrc:
            return False, f"源码版本读不到时没拦下来：{nosrc!r}"
        wrong = artifact_handshake(fake, fake, src_ver, 0)
        if "版本握手" not in wrong:
            return False, f"版本不匹配时没拦下来：{wrong!r}"
    finally:
        os.unlink(fake)

    if _A.ONEFILE_EXE.is_file() and _A.ONEDIR_EXE.is_file():
        stale = artifact_handshake(_A.ONEFILE_EXE, _A.ONEDIR_EXE, src_ver,
                                   float("inf"))
        if "旧" not in stale:
            return False, f"产物比资源旧时没拦下来：{stale!r}"
        ready = artifact_handshake(_A.ONEFILE_EXE, _A.ONEDIR_EXE, src_ver, 0)
        if ready:
            return False, (f"真产物被握手拦住了 ⇒ 这节判据在本地**永远不会激活**："
                           f"{ready}")
        handshake_note = "握手四拦：缺产物·无源码版本·版本不符·产物过旧，真产物放行"
    else:
        handshake_note = ("握手三拦：缺产物·无源码版本·版本不符"
                          "（产物过旧/真产物放行这两格不适用：本机没有 dist，"
                          "本节整体 SKIP）")

    return True, (f"对照全过（采集为空判红 / onefile 缺条目点名 {rel} / "
                  f"onedir 改字节点名 {rel}（源 {want[:8]}…）/ 反斜杠条目名仍匹配 / "
                  f"{handshake_note}）")


def artifact_handshake(onefile, onedir, src_ver: str,
                       newest_asset_mtime: float) -> str:
    """返回 ""（可以核）或一条**说得出为什么不核**的理由（调用方据此显式 SKIP）。

    四条门槛按"从粗到细"排：产物在不在 → 版本对不对得上 → 产物有没有比被测资源旧。
    最后一条不是洁癖：拿 v1.2.104 的包去核 v1.2.105 的资源，字节必然不同，
    而红在那里会被读成"产物丢了资源"，实际是"我没重建"。
    ⚠ 反过来，**握手不许恒拦**：`self_check_artifact()` 里有一格专门用真产物验证
    它能返回 ""，否则"永远 SKIP"会伪装成"诚实的降级" indefinitely。
    ⚠ 只建了一种形态（例如只 `JIN_ONEDIR=1`）时本节整体 SKIP：宁可不核，
    也不把半套当全套 —— 这是刻意的保守，别改成"有哪个核哪个"。
    """
    #: 两种形态的 exe **同名**（`烬工具箱.exe`），所以只报 basename 会写成
    #: "缺 烬工具箱.exe、烬工具箱.exe" —— 看的人无法判断到底缺哪一种。
    named = (("onefile", onefile), ("onedir", onedir))
    missing = [f"{form}（{os.path.basename(str(p))}）"
               for form, p in named if not p.is_file()]
    if missing:
        return ("dist/ 里缺 " + "、".join(missing)
                + " ⇒ 先 tools/build.py --both 再核（无产物不构成失败，但必须可见）")
    if not src_ver:
        return "源码 `__version__` 读不到 ⇒ 没有可比的版本口径"
    vers = {p: _A.file_version(p) for p in (onefile, onedir)}   # 每个 PE 只解析一次
    bad = {str(p): v for p, v in vers.items()
           if not _A.versions_match(v, src_ver)}
    if bad:
        return (f"版本握手不过：源码 `__version__`={src_ver}，"
                + "；".join(f"{os.path.basename(k)} 的 VERSIONINFO={v or '(空)'}"
                            for k, v in bad.items())
                + " ⇒ 拿旧产物核资源字节只会得到假结论")
    stale = [f"{form}（{os.path.basename(str(p))}）"
             for form, p in named if p.stat().st_mtime < newest_asset_mtime]
    if stale:
        return (f"{'、'.join(stale)} 比被测资源还旧 ⇒ 产物里可能根本没有最新那份字节，"
                "核它等于核一个不存在的东西（重建后自动生效）")
    return ""


def artifact_arm(chk, skp) -> None:
    """跑产物分支：先自证采集，再核字节；没有可比产物就**显式 SKIP**。"""
    paths, stats = geometry_resource_paths(_open_hits)
    if "--assets" in sys.argv:      # 诊断用：把这轮量到的资源名原样打出来
        for p in paths:
            print("ASSET " + _A.norm_rel(os.path.relpath(p, str(_A.REPO))))
    ok, why = collector_self_proof()
    chk("产物采集器自证：读取钩子真接在执行路径上（两通道 + 图标缓存对账）", ok, why)
    ok2, why2 = self_check_artifact()
    chk("产物核对与握手对照", ok2, why2)
    if not ok or not ok2:
        return
    if not paths:
        skp("产物分支：几何判据读过的资源逐字节进包",
            "本次界面**没有读到任何仓内资源**（钩子自证是通的）⇒ 没有要核的东西，"
            "但这属于口径变了，要回来重定这节判据")
        return

    reason = artifact_handshake(
        _A.ONEFILE_EXE, _A.ONEDIR_EXE, _A.source_version(),
        max(os.path.getmtime(p) for p in paths))
    if reason:
        skp("产物分支：几何判据读过的资源逐字节进包", reason)
        return

    #: 读 CArchive 要 PyInstaller。缺它时**不许把门禁崩成一条 traceback**（那样前十条
    #: PASS 已经打出来了，而 SUMMARY 永远不出现，run_all 只能记个没头没尾的 FAIL）——
    #: 与「无 dist 假红」同族：环境缺件 ≠ 判据失败。显式 SKIP 并说清缺什么。
    try:
        from PyInstaller.archive.readers import CArchiveReader  # noqa: F401
    except Exception as exc:  # noqa: BLE001 — ImportError 之外也可能是装坏了
        skp("产物分支：几何判据读过的资源逐字节进包",
            f"读不了冻结包：PyInstaller 不可用（{type(exc).__name__}: {exc}）"
            "⇒ 本节 SKIP；先确认构建/门禁解释器里装了 PyInstaller")
        return

    arch = _A.OnefileArchive(_A.ONEFILE_EXE)
    problems, st = audit_geometry_resources(paths, arch.bytes_for, _A.onedir_bytes)
    chk(f"产物分支：几何判据读过的 {st['比对资源']} 个资源在两种产物里逐字节相同",
        not problems,
        "；".join(problems[:4]) + (f"（共 {len(problems)} 处）" if len(problems) > 4 else "")
        if problems else
        f"onefile TOC {arch.entry_count} 条里命中 {st['onefile命中']}、"
        f"onedir `_internal` 命中 {st['onedir命中']}；"
        f"采集噪声已排除：{stats.get('仓外(不计)', 0)} 次仓外读、"
        f"{stats.get('代码/二进制(由 verify_artifact_ledger 核)', 0)} 次代码文件、"
        f"{stats.get('dist(不计)', 0)} 次 dist 内")


#: `os._exit` 只接受 C `int` 范围（本机实测：`-2**31 … 2**31-1` 可行，
#: `2147483648` 起直接 `OverflowError: Python int too large to convert to C int`）。
_C_INT_MIN = -(2 ** 31)
_C_INT_MAX = 2 ** 31 - 1


def _relay_code(code: int) -> int:
    """把子进程的退出码折进 `os._exit` 接得住的范围，且**非零永远不许变成零**。

    为什么需要：Windows 上子进程可能以 NTSTATUS 退出（本门禁在满套件上下文里
    实测拿到过 `0xC0000409` = 3221226505，见 ISS-154），而 Python 把无符号退出码
    原样交回 ⇒ 它大于 C int 上限 ⇒ 旧代码 `os._exit(r.returncode)` 当场 OverflowError。
    后果不是"少一个好看的数字"：真实结论已经打在 stdout 上（`SUMMARY pass=7 fail=0`），
    却被一句 traceback 盖成"门禁自己坏了"，交付门禁就此假红。
    """
    if not isinstance(code, int) or isinstance(code, bool):
        return 1
    if _C_INT_MIN <= code <= _C_INT_MAX:
        return code
    return (code & _C_INT_MAX) or 1


def main() -> int:
    results: list[tuple[str, object, str]] = []

    def chk(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
              + (f" — {detail}" if detail else ""))

    def skp(name: str, detail: str = "") -> None:
        results.append((name, "skip", detail))
        print(f"  [SKIP] {name}" + (f" — {detail}" if detail else ""))

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])
    fams = _font_families(app)
    if not fams:
        if os.environ.get(REEXEC_MARK) == "1":
            chk("字体库可用（几何量的前提）", False,
                "已用 windows 平台重启过，字体族仍为 0 ⇒ 本机没有可用的桌面平台，"
                "本门禁无法工作（不许退化成「扫不到就当全绿」）")
            return _finish(results)
        import subprocess

        # JIN_ALLOW_MULTI=1：本进程是**测量**，不是"会写系统的正常实例"。2026-11-03 实测：
        # 单实例互斥（ISS-198）会把这里 spawn 的 GUI 子进程当成第二个实例挡住 ⇒ 弹模态框
        # ⇒ 父进程等子进程 ⇒ 600 秒超时（整条 --quick 变红）。测量必须显式放行。
        env = dict(os.environ, QT_QPA_PLATFORM="windows", REEXEC_MARK="1",
                   JIN_ALLOW_MULTI="1")
        print("[..] offscreen 平台字体库为空（量的会是替身字形）⇒ 用 windows 平台重跑自己")
        sys.stdout.flush()
        r = subprocess.run([sys.executable, os.path.abspath(__file__), *sys.argv[1:]],
                           env=env)
        sys.stdout.flush()
        code = r.returncode
        relayed = _relay_code(code)
        if relayed != code:
            print(f"[!] 子进程退出码 {code}（无符号 0x{code & 0xFFFFFFFF:08X}）超出 "
                  f"os._exit 的 C int 范围 ⇒ 接力为 {relayed}；"
                  f"真实结论看上面的 SUMMARY，本行只说明它没死在接力上")
            sys.stdout.flush()
        os._exit(relayed)

    chk("字体库可用（几何量的前提）", True, f"{len(fams)} 个字体族")

    ok, why = self_check()
    chk("双向对照：判据对'放不下'有反应且不误报", ok, why)
    if not ok:
        return _finish(results)

    from chudong_toolbox.core.app import MainWindow
    from chudong_toolbox.core.theme import apply

    #: 必须真的走一遍布局。第一版没有 `show()`，结果所有没被布局过的标签都拿到
    #: Qt 的默认尺寸 640x480 ⇒ 门禁报出"页4 有 4 处裁字（需 962px > 有 640px）"，
    #: 全是假的。640 这个整数就是"根本没算过"的形状证据。
    #: `WA_DontShowOnScreen` 是**控件级**属性（本 PySide6 没有应用级同名项，
    #: 写成 `Qt.ApplicationAttribute.*` 会 AttributeError）：设了它照常算布局但不映射窗口。
    from PySide6.QtCore import Qt

    apply(app)
    #: 从这一刻起记账"界面到底读了哪些文件"，直到测量结束 —— 产物分支的分母由它量出来。
    _open_hits.clear()
    _start_open_recording()
    win = MainWindow()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    min_w = max(win.minimumWidth(), win.minimumSizeHint().width())
    win.resize(min_w, 900)
    win.show()
    total: dict = {}
    bad_pages: list[str] = []
    bad_vpages: list[str] = []
    n_pages = 0
    for i in range(len(win._page_widgets)):
        win._switch_page(i, animate=False)
        for _ in range(3):
            app.processEvents()
        page = win._page_widgets[i]
        if page is None:
            continue
        n_pages += 1
        total["布局activate"] = total.get("布局activate", 0) + _activate_all(page)
        for _ in range(2):
            app.processEvents()
        probs, stats = scan_with_tabs(page, app)
        for k, v in stats.items():
            total[k] = total.get(k, 0) + v
        #: 横向与纵向分成两本账。合在一起报的话，"横向裁字 = 0"这条会被纵向的红
        #: 顶掉 —— 于是一句话被削掉最后一行时，日志上写的是"横向"，指向错的那一半
        #: （也正好让"纵向修好了没有"这件事读不出来）。分档按判据**自己那句话**切：
        #: 纵向的红一定含"纵向需"，横向的从不含。
        vh = [x for x in probs if "纵向需" not in x]
        vv = [x for x in probs if "纵向需" in x]
        if vh:
            bad_pages.append(f"页{i}：" + "；".join(vh[:3])
                             + (f"（共 {len(vh)} 处）" if len(vh) > 3 else ""))
        if vv:
            bad_vpages.append(f"页{i}：" + "；".join(vv[:3])
                              + (f"（共 {len(vv)} 处）" if len(vv) > 3 else ""))

    n640 = total.get("默认宽640未参与", 0)
    meas = total.get("可见带文本", 0)
    chk("覆盖面：真的扫到了整站控件",
        n_pages >= 7 and meas >= MIN_MEASURED and n640 * 20 <= meas,
        f"{n_pages} 页、{total.get('布局activate', 0)} 条布局、"
        f"标签页 {total.get('标签页扫过', 0)} 个、"
        f"可见带文本控件 {meas} 个（宽度 0 未参与 {total.get('宽度为0未参与', 0)} 个、"
        f"布局没跑过仍是默认宽 640 的 {n640} 个），窗口最窄 {min_w}px")
    chk("横向裁字 = 0", not bad_pages,
        " || ".join(bad_pages[:4]) if bad_pages else
        f"计数 {total.get('可见带文本', 0)} 个控件参与横向判定；盲区：几何未交付 "
        f"{total.get('默认宽640未参与', 0)} 个（默认宽 640）")
    #: 纵向这条要**同时**看"红=0"和"判到了多少"，所以拆成两条：只看前者的话，
    #: 判据被谁悄悄改成"一个都不判"也会照样绿（覆盖面与结论必须各自断言）。
    v_judged = (total.get("wordWrap纵向已判", 0) + total.get("多行控件已判", 0))
    chk(f"纵向判据覆盖面 >= {MIN_VERTICAL} 个控件"
        "（wordWrap 标签 + 手写换行的多行控件）",
        v_judged >= MIN_VERTICAL,
        f"wordWrap 标签判了 {total.get('wordWrap纵向已判', 0)} 个、"
        f"多行控件判了 {total.get('多行控件已判', 0)} 个"
        f"（量不到 {total.get('wordWrap纵向量不到', 0)} 个、"
        f"几何未交付不判 {total.get('wordWrap纵向几何未交付', 0)} 个）"
        + ("" if v_judged >= MIN_VERTICAL else " ⇒ 这道判据几乎没扫到东西，红不红都不可信"))
    chk("纵向撑破（最后一行被削）= 0", not bad_vpages,
        " || ".join(bad_vpages[:4]) if bad_vpages else
        (f"{v_judged} 个控件全部装得下；"
         f"填字后重测放行 {total.get('填字后重测放行(纵向)', 0)} 个"))

    # 侧栏以前**不在覆盖面里**（本门禁只扫 `win._page_widgets`）：于是顶栏那颗
    # 固定宽 30px 的收藏按钮把 ☆（要 10.7px）压到内容区 6px、屏幕上看着像个空按钮，
    # 也没有任何判据变红（ISS-138）。导航区自己也是一份 UI，必须一起量。
    _activate_all(win.nav)
    for _ in range(2):
        app.processEvents()
    nav_probs, nav_stats = scan(win.nav)
    chk("侧栏控件裁字 = 0", not nav_probs,
        "；".join(nav_probs[:4]) if nav_probs else
        f"侧栏参与测量 {nav_stats.get('可见带文本', 0)} 个控件"
        f"（宽度 0 未参与 {nav_stats.get('宽度为0未参与', 0)} 个）")

    # ISS-138：侧栏必须「不滚动就能看全所有分类」。默认窗口高度下内容高于视口，
    # 就意味着后面的组在屏幕外 —— 用户看不见"一共几类"，这比配色难看严重得多。
    # 判据取默认尺寸 1280x820（与 MainWindow.__init__ 的 resize 一致）。
    m = _nav_metrics(app, 820)
    chk("侧栏导航（不含收藏区）在默认窗口尺寸下不需要滚动", m is not None and m[1] <= m[0],
        "探针失效：#SideNav 里找不到 QScrollArea（这条判据没在量任何东西）"
        if m is None else
        f"内容 {m[1]}px / 视口 {m[0]}px / 可滚 {m[2]}px")
    # 灵敏度对照：同一个量压到 420px 高必须变红。数字不能动 = 判据是空的。
    ms = _nav_metrics(app, 420)
    chk("灵敏度对照：窗口压到 420px 高时这条判据会红",
        ms is not None and ms[1] > ms[0],
        "探针失效" if ms is None else f"内容 {ms[1]}px / 视口 {ms[0]}px（应大于视口）")
    _stop_open_recording()
    artifact_arm(chk, skp)
    return _finish(results)


def _finish(results: list[tuple[str, object, str]]) -> int:
    p = sum(1 for _n, ok, _d in results if ok is True)
    f = sum(1 for _n, ok, _d in results if ok is False)
    s = len(results) - p - f
    print(f"SUMMARY pass={p} fail={f} skip={s}")
    sys.stdout.flush()
    sys.stderr.flush()
    code = 0 if f == 0 else 1
    #: 结论已经打完，接下来只求"按这个码退"。
    #: `os._exit` 走的是 `ExitProcess`，**仍会给每个已加载 DLL 发 DLL_PROCESS_DETACH** ——
    #: 实测本门禁在满套件里被 teardown 的 `0xC0000005`/`0xC0000409` 盖掉过已经打印的
    #: `SUMMARY pass=12 fail=0`（ISS-151 同族）。`TerminateProcess` 不走 detach；
    #: 它若失败（极少数环境）再退回 os._exit，退出码语义不变。
    try:
        import ctypes

        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess.restype = ctypes.c_int
        k32.TerminateProcess(k32.GetCurrentProcess(), code)
    except Exception:  # noqa: BLE001 — 拿不到 kernel32 就退回老路
        pass
    # 离屏/真平台的 Qt 在拆除阶段可能把真实退出码盖掉（walk_pages 同因）
    os._exit(code)


if __name__ == "__main__":
    raise SystemExit(main())
