"""通用「优化项面板」基类（Optimizer / WPD / ZyperWin++ 风格紧凑卡片流 + 批量操作）。

v1.2.2 新增功能页（audio / privacy / desktop / peripheral / tasks）复用本基类，
v2.0 升级为高密度分类视图：
* 顶部统一过滤与批量工具栏：实时搜索、状态筛选、一键勾选推荐、批量应用/恢复；
* 按 ``category`` 分隔显示区块标题，告别几十张卡片无分隔混堆；
* ``TweakCard`` 收紧内边距与状态栏合并行，并支持 ``applied`` 视觉高亮边线。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .admin import admin_msg, is_admin
from .log import get_logger
from .reboot_queue import record_pending, remove_pending
from .result import Result
from .taskrun import run_task
from .tweaks_meta import get_tweak_meta
from .ui import build_risk_legend, confirm, risk_object_name, wrapped_need_height
from .verify_probe import summarize_verify
from .widgets import FlowLayout, PageHeader, StatusPill, ToggleSwitch

logger = get_logger()

#: 失败时模块仍自称"已…"的开头字样（全仓 76 处 `"ok": ok, "msg": "已…"` 的形状）
_CLAIM_PREFIXES = ("已", "成功")

_DEFAULT_STATE_HINTS = ("默认", "未启用", "未禁用", "未应用", "未优化", "未拦截", "未移除", "运行中")
_UNKNOWN_STATE_HINTS = ("检测中", "未知", "读不到")


def classify_tweak_state(state: str) -> str:
    """将卡片可读状态文本归类为 ``'applied'`` / ``'default'`` / ``'unknown'``。"""
    s = (state or "").strip()
    if not s or any(k in s for k in _UNKNOWN_STATE_HINTS):
        return "unknown"
    if any(k in s for k in _DEFAULT_STATE_HINTS):
        return "default"
    return "applied"


def matches_tweak_filter(tweak, state_text: str, query: str, mode: str) -> bool:
    """判断 ``TweakDef`` 是否命中当前搜索词与状态筛选（纯函数，可脱离 Qt 单测）。"""
    q = (query or "").strip().lower()
    if q:
        hay = " ".join((tweak.name, tweak.desc, tweak.category, tweak.id)).lower()
        for token in q.split():
            if token not in hay:
                return False
    m = (mode or "all").strip().lower()
    if m == "low":
        return tweak.risk == "低风险"
    if m == "high":
        return tweak.risk == "高风险"
    if m == "todo":
        return classify_tweak_state(state_text) == "default"
    if m == "done":
        return classify_tweak_state(state_text) == "applied"
    return True


def batch_confirm_needed(tweaks: list) -> list:
    """批量应用时需二次确认的非低风险项列表。"""
    return [t for t in tweaks if getattr(t, "risk", "") != "低风险"]


def _declaim(msg: str) -> str:
    """把开头一句「已禁用 X」改写成「未能禁用 X」。**只动开头的断言词**。

    不改正文：`"已禁用 A；但 B 失败"` 这种串里的"但 B 失败"必须留着，
    所以只匹配 startswith，不做全文替换。
    """
    for pfx in _CLAIM_PREFIXES:
        if msg.startswith(pfx):
            body = msg[len(pfx):].lstrip()
            if body:
                return "未能" + body
            break
    return msg


def verdict_text(ok: bool, msg: str) -> str:
    """把执行结果拼成界面一行。判定**只来自 `ok`**，措辞在这里统一。

    背景：大量模块写的是 `return {"ok": ok, "msg": "已应用"}`——失败时 msg 仍是
    完成时态，面板原样拼接就会显示「操作失败：已禁用 XX 服务」，结论对但读起来自相
    矛盾，用户无法判断系统到底动没动。逐模块改属 F2 事务层迁移的活（`tweaks/rt/*`
    44 处、`desktop` 11 处、`audio`/`peripheral` 各 5 处）；这里先把**显示层**统一，
    当场消除全仓可见矛盾。注意：本函数不参与成败判定，不构成"字符串匹配判成功"
    （那条铁律禁的是用文案决定 ok）。
    """
    if ok:
        return msg
    return f"操作失败：{_declaim(msg)}"


#: 自动分页的下限：一个页签少于这个数就是碎片化（不如不分，一屏滚到底）。
MIN_CARDS_PER_TAB = 5
#: 自动分页的页签数上限。
MAX_AUTO_TABS = 4


def plan_card_tabs(by_cat: "dict[str, list]", tab_groups=None,
                   where: str = "") -> "dict[str, list]":
    """决定卡片怎么分页。**纯函数**：不建控件、不碰 Qt，所以能被单测和变异直接打。

    两条规则来自实测，不是设计稿：

    * 给了 ``tab_groups`` 就**照它分**（调用方是按"用户来这页要改什么"合并的，比引擎侧的
      ``category`` 更贴近意图），但必须**恰好覆盖**全部类别 —— 漏一个类别等于那张卡在
      任何页签里都不出现，是**功能静默消失**，构建期直接抛而不是"少显示一张"；
    * 没给 ``tab_groups`` 才用自动规则：类别 2~``MAX_AUTO_TABS`` 个且每类 ≥ ``MIN_CARDS_PER_TAB``
      张才分，否则退回单页。体验微调那 6 个类别里 3 个只装 2 张卡，机械分页就是碎片化。

    :param by_cat: ``{类别: 条目列表}``（条目类型未知，本函数只数不碰）。
    :returns: ``{页签名: 条目列表}``；返回空 dict 表示"不要分页"。
    """
    if tab_groups:
        real = set(by_cat)
        covered = [c for cats in tab_groups.values() for c in cats]
        # 同一类别写进两个页签：覆盖检查照样过，但 Qt 里 addWidget 会把控件**迁移**而不是复制，
        # 于是前一个页签静默变空 —— 和漏类别是同一类事故，必须一起挡在构建期。
        dup = sorted({c for c in covered if covered.count(c) > 1})
        missing = sorted(set(covered) - real)
        uncovered = sorted(real - set(covered))
        if dup or missing or uncovered:
            raise ValueError(
                f"{where} 的 tab_groups 与实际类别不符："
                f"未被任何页签收纳的类别={uncovered}；"
                f"页签里写了但不存在的类别={missing}；被多个页签重复收纳的类别={dup}")
        return {name: [item for cat in cats for item in by_cat[cat]]
                for name, cats in tab_groups.items()}

    if 2 <= len(by_cat) <= MAX_AUTO_TABS and all(
            len(v) >= MIN_CARDS_PER_TAB for v in by_cat.values()):
        return dict(by_cat)
    return {}


def _run_batch_tweaks(tweaks: list, restore: bool = False, *, create_rp: bool = False) -> dict:
    """串行执行一批优化项的 apply/restore，返回统一 ``Result.as_dict()`` 汇总。"""
    rp_note = ""
    if create_rp and not restore:
        from .restore_point import create_restore_point

        rp = create_restore_point("星枢工具箱-批量优化前")
        rp_note = f"（还原点：{rp.get('msg', '')}）"
        if not rp.get("ok"):
            return Result(ok=False, msg=f"取消批量应用：{rp.get('msg', '还原点创建失败')}").as_dict()
    ok_cnt = 0
    fail_msgs: list[str] = []
    verb = "恢复" if restore else "应用"
    for tw in tweaks:
        try:
            fn = tw.restore if restore else tw.apply
            try:
                from .framework import capability as cap_mod

                cap = cap_mod.get(f"tweak:{tw.id}")
                fn = (cap.undo if restore else cap.run) or fn
            except Exception:
                logger.debug("batch fallback for %s", tw.id)
            res = fn()
            if isinstance(res, dict) and not res.get("ok", True):
                fail_msgs.append(f"{tw.name}：{res.get('msg', '失败')}")
            else:
                ok_cnt += 1
        except Exception as exc:
            logger.exception("batch %s failed: %s", verb, tw.id)
            fail_msgs.append(f"{tw.name}：{exc}")
    if fail_msgs:
        summary = f"批量{verb}完成：成功 {ok_cnt} 项，失败 {len(fail_msgs)} 项（{fail_msgs[0]}）{rp_note}"
        return Result(ok=False, msg=summary).as_dict()
    return Result(ok=True, msg=f"批量{verb}完成：共 {ok_cnt} 项已生效{rp_note}").as_dict()


def build_card_grid(tweaks: list, panel, cards_sink: dict, *,
                    tab_groups=None, where: str = "") -> QWidget:
    """建卡 → 顶部搜索/筛选/批量工具栏 → 按类别区块分组 → 返回容器。"""
    by_cat: dict[str, list] = {}
    all_cards: list[TweakCard] = []
    for tweak in tweaks:
        card = TweakCard(tweak, panel)
        cards_sink[tweak.id] = card
        all_cards.append(card)
        by_cat.setdefault(tweak.category, []).append(card)

    container = QWidget()
    root = QVBoxLayout(container)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(8)

    # --- Optimizer / WPD 风格：过滤 + 推荐 + 批量执行工具条 ---
    bar = QFrame()
    bar.setObjectName("SectionCard")
    bv = QVBoxLayout(bar)
    bv.setContentsMargins(12, 10, 12, 10)
    bv.setSpacing(6)

    row_filter = QHBoxLayout()
    row_filter.setSpacing(8)
    search_edit = QLineEdit()
    search_edit.setObjectName("TweakSearchEdit")
    search_edit.setPlaceholderText("搜索本页优化项（名称 / 描述 / 分类）…")
    search_edit.setClearButtonEnabled(True)
    row_filter.addWidget(search_edit, 1)

    filter_combo = QComboBox()
    filter_combo.addItem("全部状态", "all")
    filter_combo.addItem("推荐（低风险）", "low")
    filter_combo.addItem("未应用（系统默认）", "todo")
    filter_combo.addItem("已应用优化", "done")
    filter_combo.addItem("高风险项", "high")
    filter_combo.setVisible(False)

    quick_chips: list[tuple[QPushButton, str]] = []
    for label, mode_val in (
        ("全部", "all"),
        ("推荐", "low"),
        ("已应用", "done"),
        ("未应用", "todo"),
        ("高风险", "high"),
    ):
        chip = QPushButton(label)
        chip.setObjectName("CompactBtn")
        chip.setCheckable(True)
        chip.setChecked(mode_val == "all")
        row_filter.addWidget(chip)
        quick_chips.append((chip, mode_val))

    stat_lbl = QLabel(f"共 {len(all_cards)} 项")
    stat_lbl.setObjectName("ToolDesc")
    row_filter.addWidget(stat_lbl)
    bv.addLayout(row_filter)

    row_batch = QHBoxLayout()
    row_batch.setSpacing(6)
    btn_pick_low = QPushButton("勾选推荐")
    btn_pick_low.setToolTip("自动勾选当前可见的「低风险」推荐优化项")
    btn_pick_all = QPushButton("全选可见")
    btn_pick_none = QPushButton("清空勾选")
    btn_batch_apply = QPushButton("批量应用")
    btn_batch_restore = QPushButton("批量恢复")
    for b in (btn_pick_low, btn_pick_all, btn_pick_none, btn_batch_apply, btn_batch_restore):
        b.setObjectName("CompactPrimary" if b is btn_batch_apply else "CompactBtn")
        row_batch.addWidget(b)
    chk_restore_pt = QCheckBox("应用前建还原点")
    chk_restore_pt.setToolTip("批量应用前调用 Windows 原生系统保护创建还原点（需管理员且系统盘已开启保护）")
    row_batch.addWidget(chk_restore_pt)
    row_batch.addStretch(1)
    bv.addLayout(row_batch)
    root.addWidget(bar)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    sections: list[tuple[QLabel | None, QGridLayout, list[TweakCard]]] = []

    def _fill_grid(grid: QGridLayout, cards: list[TweakCard]) -> None:
        while grid.count():
            grid.takeAt(0)
        vis = [c for c in cards if not c.isHidden()]
        for i, card in enumerate(vis):
            grid.addWidget(card, i // 2, i % 2)

    def _page(cards: list[TweakCard]):
        page = QWidget()
        pv = QVBoxLayout(page)
        pv.setContentsMargins(4, 8, 4, 8)
        pv.setSpacing(10)

        grouped: dict[str, list[TweakCard]] = {}
        for c in cards:
            grouped.setdefault(c._tweak.category, []).append(c)

        multi_cat = len(grouped) > 1
        for cat, cat_cards in grouped.items():
            hdr: QLabel | None = None
            if multi_cat:
                hdr = QLabel(f"{cat}（{len(cat_cards)}）")
                hdr.setObjectName("CategoryDivider")
                pv.addWidget(hdr)
            grid = QGridLayout()
            grid.setSpacing(10)
            grid.setContentsMargins(0, 2, 0, 4)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            for i, card in enumerate(cat_cards):
                grid.addWidget(card, i // 2, i % 2)
            pv.addLayout(grid)
            sections.append((hdr, grid, cat_cards))
        pv.addStretch(1)
        return page

    pages = plan_card_tabs(by_cat, tab_groups=tab_groups, where=where)
    if not pages:
        scroll.setWidget(_page(list(cards_sink.values())))
    else:
        tabs = QTabWidget()
        for name, cards in pages.items():
            tabs.addTab(_page(cards), f"{name}（{len(cards)}）")
        scroll.setWidget(tabs)
    root.addWidget(scroll, 1)

    def _apply_filter() -> None:
        query = search_edit.text()
        mode = filter_combo.currentData() or "all"
        shown = 0
        applied_cnt = 0
        checked_cnt = 0
        for c in all_cards:
            st_txt = c._state.text()
            if classify_tweak_state(st_txt) == "applied":
                applied_cnt += 1
            hit = matches_tweak_filter(c._tweak, st_txt, query, mode)
            c.setVisible(hit)
            if hit:
                shown += 1
            if c.select_chk.isChecked():
                checked_cnt += 1
        for hdr, grid, cat_cards in sections:
            vis_in_cat = [c for c in cat_cards if not c.isHidden()]
            if hdr is not None:
                hdr.setVisible(bool(vis_in_cat))
                hdr.setText(f"{cat_cards[0]._tweak.category}（{len(vis_in_cat)}）")
            _fill_grid(grid, cat_cards)
        stat_lbl.setText(f"显示 {shown}/{len(all_cards)} · 已优化 {applied_cnt} · 已选 {checked_cnt}")

    def _pick(predicate) -> None:
        for c in all_cards:
            if not c.isHidden():
                c.select_chk.setChecked(bool(predicate(c)))
        _apply_filter()

    def _run_batch(restore: bool) -> None:
        selected = [c._tweak for c in all_cards if c.select_chk.isChecked()]
        if not selected:
            if getattr(panel, "_status", None) is not None:
                panel._status.setText("请先勾选要批量处理的优化项（也可点击「勾选推荐」）。")
            return
        if any(getattr(t, "check_admin", False) for t in selected) and not is_admin():
            if getattr(panel, "_status", None) is not None:
                panel._status.setText(admin_msg("批量优化"))
            return
        verb = "恢复" if restore else "应用"
        risky = batch_confirm_needed(selected)
        if restore or risky:
            msg = (
                f"确认批量恢复选中的 {len(selected)} 项设置至改前/默认状态吗？"
                if restore
                else f"选中项中包含 {len(risky)} 项中高风险改动（如：{risky[0].name}），确认继续批量应用共 {len(selected)} 项吗？"
            )
            if not confirm(container, f"确认批量{verb}", msg, danger=bool(restore or any(t.risk == "高风险" for t in risky))):
                return
        if not panel._begin_operation():
            return
        create_rp = (not restore) and chk_restore_pt.isChecked()
        if getattr(panel, "_status", None) is not None:
            hint = "并创建系统还原点" if create_rp else ""
            panel._status.setText(f"正在批量{verb} {len(selected)} 项{hint}，请稍候…")
        err_cb = getattr(panel, "_on_worker_error", None) or getattr(panel, "_on_error", None)
        run_task(
            lambda: _run_batch_tweaks(selected, restore=restore, create_rp=create_rp),
            panel._on_result,
            on_err=err_cb,
        )

    filter_timer = QTimer(container)
    filter_timer.setSingleShot(True)
    filter_timer.setInterval(150)
    filter_timer.timeout.connect(_apply_filter)

    def _select_filter_mode(mode_val: str) -> None:
        idx = filter_combo.findData(mode_val)
        if idx >= 0:
            filter_combo.setCurrentIndex(idx)
        for ch, mv in quick_chips:
            ch.setChecked(mv == mode_val)

    def _on_combo_changed() -> None:
        cur_m = filter_combo.currentData() or "all"
        for ch, mv in quick_chips:
            ch.setChecked(mv == cur_m)
        _apply_filter()

    for ch, mv in quick_chips:
        ch.clicked.connect(lambda _=False, m=mv: _select_filter_mode(m))
    search_edit.textChanged.connect(lambda _t: filter_timer.start())
    filter_combo.currentIndexChanged.connect(_on_combo_changed)
    btn_pick_low.clicked.connect(lambda: _pick(lambda c: c._tweak.risk == "低风险"))
    btn_pick_all.clicked.connect(lambda: _pick(lambda _c: True))
    btn_pick_none.clicked.connect(lambda: (
        [c.select_chk.setChecked(False) for c in all_cards],
        _apply_filter(),
    ))
    btn_batch_apply.clicked.connect(lambda: _run_batch(False))
    btn_batch_restore.clicked.connect(lambda: _run_batch(True))
    for c in all_cards:
        c.select_chk.toggled.connect(_apply_filter)
        c._on_state_updated = _apply_filter

    _apply_filter()
    return container


def format_dry_run_preview(tweak, verify_info: dict | None = None,
                           meta: dict | None = None) -> str:
    """生成优化项 Dry-Run 执行前预览文本（纯函数，不碰系统与 Qt）。"""
    m = meta if isinstance(meta, dict) else get_tweak_meta(getattr(tweak, "id", ""))
    lines: list[str] = [
        f"名称：{tweak.name}  （ID: {tweak.id}）",
        f"分类：{tweak.category}  ｜  风险等级：{tweak.risk}  ｜  管理员：{'需要' if getattr(tweak, 'check_admin', False) else '可选'}",
    ]
    if isinstance(verify_info, dict) and verify_info.get("requires_reboot"):
        lines.append("生效时机：写入后需重启或重新登录生效")
    lines.append("")
    lines.append("【说明】")
    lines.append(tweak.desc)

    impact = str(m.get("impact") or "").strip()
    if impact:
        lines.extend(["", "【兼容性与副作用提醒（Xbox / Store / 反作弊 / HDR）】", impact])

    advice = str(m.get("advice") or "").strip()
    if advice:
        lines.extend(["", "【保守建议】", advice])

    lines.extend(["", "【预计触及的注册表键 / 系统项（Dry-Run）】"])
    items = (verify_info or {}).get("items") if isinstance(verify_info, dict) else None
    if items:
        for it in items:
            mark = "✓ 已符合" if it.get("matched") else "→ 待修改"
            lines.append(
                f"- {it.get('path', '')}\n"
                f"  当前: {it.get('actual', '<未知>')}  |  目标: {it.get('expected', '<未知>')}  [{mark}]"
            )
    elif m.get("refs"):
        for r in m.get("refs") or ():
            lines.append(f"- {r}")
    else:
        lines.append("（尚未读取底层明细，或此项通过命令行/系统 API 执行；写前仍会自动执行备份。）")

    rollback = str(m.get("rollback") or "写前自动记录改前原值快照；随时将卡片开关拨回或使用「一键恢复」即可还原。").strip()
    lines.extend(["", "【回滚方案】", rollback])
    return "\n".join(lines)


class _DryRunPreviewDialog(QDialog):
    """只读 Dry-Run 变更预览弹窗：先看影响与键值，再决定是否应用/恢复。"""

    def __init__(self, tweak, verify_info: dict | None, *, is_applied: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"变更预览（Dry-Run）— {tweak.name}")
        self.setMinimumSize(580, 440)
        self.action: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel(f"{tweak.name}")
        title.setObjectName("CardTitle")
        head.addWidget(title, 1)
        risk = QLabel(tweak.risk)
        risk.setObjectName(risk_object_name(tweak.risk))
        head.addWidget(risk)
        lay.addLayout(head)

        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(format_dry_run_preview(tweak, verify_info))
        lay.addWidget(view, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("CompactBtn")
        btn_close.clicked.connect(self.reject)
        btns.addWidget(btn_close)

        if is_applied:
            btn_act = QPushButton("恢复默认")
            btn_act.setObjectName("CompactBtn")
            btn_act.clicked.connect(lambda: self._pick("restore"))
        else:
            btn_act = QPushButton("立即应用")
            btn_act.setObjectName("CompactPrimary")
            btn_act.clicked.connect(lambda: self._pick("apply"))
        btns.addWidget(btn_act)
        lay.addLayout(btns)

    def _pick(self, action: str) -> None:
        self.action = action
        self.accept()


class TweakCard(QFrame):
    """现代优化项卡片：批选框 + 标题 + 风险徽标 + 精简描述 + 双层核验胶囊 + 查验抽屉。"""

    def __init__(self, tweak, parent_panel):
        # 宿主按鸭子类型约定：需要 `_status`(QLabel)、`_begin_operation()`、`_on_result()`，
        # 以及错误回调 `_on_worker_error` 或 `_on_error` 之一。
        super().__init__()
        self._tweak = tweak
        self._parent = parent_panel
        self._on_state_updated = None
        self._acted_this_session = False
        self._last_verify: dict | None = None
        self.setObjectName("TweakRowCard")
        self.setProperty("applied", False)
        self.setToolTip(tweak.desc)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.select_chk = QCheckBox()
        self.select_chk.setToolTip("勾选用于批量应用 / 批量恢复")
        top.addWidget(self.select_chk)
        title = QLabel(tweak.name)
        title.setObjectName("CardTitle")
        title.setWordWrap(True)
        self._title = title
        title.installEventFilter(self)
        top.addWidget(title, 1)
        risk = QLabel(tweak.risk)
        risk.setObjectName(risk_object_name(tweak.risk))
        top.addWidget(risk)
        layout.addLayout(top)

        desc = QLabel(tweak.desc)
        desc.setWordWrap(True)
        desc.setObjectName("SubTitle")
        self._desc = desc
        #: 换行描述按当前宽度要回所需最小高度（ISS-190），防止 QTabWidget 内裁切最后一行。
        desc.installEventFilter(self)
        layout.addWidget(desc)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self._pill = StatusPill("检测中…", "neutral")
        self._state = self._pill
        bottom.addWidget(self._pill)
        bottom.addStretch(1)

        self._preview_btn = QPushButton("预览")
        self._preview_btn.setObjectName("CompactBtn")
        self._preview_btn.setToolTip("Dry-Run 预览：查看目标键值、兼容性影响与回滚方案")
        self._preview_btn.clicked.connect(self._open_preview_dialog)

        self._inspect_btn = QPushButton("明细")
        self._inspect_btn.setObjectName("CompactBtn")
        self._inspect_btn.setCheckable(True)
        self._inspect_btn.setToolTip("展开注册表多键比对与运行态核验明细")
        self._inspect_btn.toggled.connect(self._toggle_drawer)

        self._switch = ToggleSwitch()
        self._switch.setToolTip("开启/关闭此优化项（可随时拨回默认）")
        self._switch.toggled.connect(self._on_switch_toggled)
        bottom.addWidget(self._preview_btn)
        bottom.addWidget(self._inspect_btn)
        bottom.addWidget(self._switch)
        layout.addLayout(bottom)

        self._drawer = QFrame()
        self._drawer.setObjectName("VerifyDrawer")
        dl = QVBoxLayout(self._drawer)
        dl.setContentsMargins(10, 8, 10, 8)
        dl.setSpacing(4)
        self._verify_detail = QLabel("点击「查验」读取底层核验明细")
        self._verify_detail.setObjectName("ToolDesc")
        self._verify_detail.setWordWrap(True)
        self._verify_detail.installEventFilter(self)
        dl.addWidget(self._verify_detail)
        self._drawer.setVisible(False)
        layout.addWidget(self._drawer)

    def _toggle_drawer(self, checked: bool) -> None:
        self._drawer.setVisible(bool(checked))
        if checked:
            self._sync_wrapped_label(self._verify_detail)

    def _open_preview_dialog(self) -> None:
        dlg = _DryRunPreviewDialog(
            self._tweak,
            self._last_verify,
            is_applied=bool(self.property("applied")),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.action == "apply":
                self._apply()
            elif dlg.action == "restore":
                self._restore()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            if obj is self._desc:
                self._sync_desc_height()
            elif obj in (self._title, self._verify_detail):
                self._sync_wrapped_label(obj)
        return super().eventFilter(obj, event)

    @staticmethod
    def _sync_wrapped_label(lbl: QLabel) -> None:
        need = wrapped_need_height(lbl)
        if need > 0 and need != lbl.minimumHeight():
            lbl.setMinimumHeight(need)

    def _sync_desc_height(self) -> None:
        """把描述标签需要的高度按**当前宽度**要回来（统一走 ``wrapped_need_height``）。"""
        need = wrapped_need_height(self._desc)
        if need > 0 and need != self._desc.minimumHeight():
            self._desc.setMinimumHeight(need)

    def update_state(self, state) -> None:
        """更新状态胶囊、核验抽屉详情与高亮样式。"""
        verify_info: dict | None = None
        if isinstance(state, dict):
            payload = state.get(self._tweak.id, state) if "state" not in state else state
            if isinstance(payload, dict):
                txt = str(payload.get("state", "未知"))
                raw_vf = payload.get("verify")
                if isinstance(raw_vf, dict):
                    verify_info = raw_vf
            else:
                txt = str(payload)
        else:
            txt = str(state)

        cls_state = classify_tweak_state(txt)
        self._last_verify = verify_info
        if verify_info is not None:
            badge = str(verify_info.get("badge") or txt)
            tone = str(verify_info.get("tone") or "neutral")
            self._pill.set_status(badge, tone)
            self._verify_detail.setText(summarize_verify(verify_info))
            v_status = verify_info.get("status")
            if v_status == "verified_live":
                cls_state = "applied"
            elif v_status == "reboot_pending":
                cls_state = "applied"
            elif v_status == "default":
                cls_state = "default"
        else:
            fallback_tone = "ok" if cls_state == "applied" else ("warn" if cls_state == "unknown" else "neutral")
            self._pill.set_status(txt, fallback_tone)
            self._verify_detail.setText(f"当前读取状态：{txt}")

        if self._drawer.isVisible():
            self._sync_wrapped_label(self._verify_detail)

        is_app = cls_state == "applied"
        if hasattr(self, "_switch"):
            self._switch.blockSignals(True)
            self._switch.setChecked(is_app)
            self._switch.blockSignals(False)
        if self._acted_this_session and verify_info is not None:
            reb_id = f"tweak:{self._tweak.id}"
            if verify_info.get("status") == "reboot_pending" or (is_app and verify_info.get("requires_reboot")):
                record_pending(reb_id, self._tweak.name)
            elif verify_info.get("status") in ("default", "verified_live") and not is_app:
                remove_pending(reb_id)
        if bool(self.property("applied")) != is_app:
            self.setProperty("applied", is_app)
            self.style().unpolish(self)
            self.style().polish(self)
        if callable(self._on_state_updated):
            self._on_state_updated()

    def _on_switch_toggled(self, checked: bool) -> None:
        if checked:
            self._apply()
        else:
            self._restore()

    def _err_cb(self):
        """返回主面板的错误回调。

        兼容两种命名：tweaks 页为 ``_on_worker_error``，其它面板为 ``_on_error``。
        """
        return (
            getattr(self._parent, "_on_worker_error", None)
            or getattr(self._parent, "_on_error", None)
        )

    def _cap_exec(self, action: str):
        """优先经 F3 能力索引取执行体（``tweak:<id>``）；取不到返回 ``None``。

        * ``action="apply"`` → ``cap.run``；``action="restore"`` → ``cap.undo``。
        * 未注册 / 注册表导入失败 / restore 能力无 ``undo`` 时返回 ``None``，
          由调用方回退 ``TweakDef.apply/restore``（旧路径）。
        * **只解析、不执行**——成败判定与备份语义仍归 TweakDef 自身，对外不变。
        """
        try:
            from .framework import capability as cap_mod

            cap = cap_mod.get(f"tweak:{self._tweak.id}")
        except Exception:
            return None
        if action == "apply":
            return cap.run
        if action == "restore":
            return cap.undo
        return None

    def _apply(self) -> None:
        if self._tweak.check_admin and not is_admin():
            self._parent._status.setText(admin_msg(self._tweak.name))
            if hasattr(self, "_switch"):
                self._switch.blockSignals(True)
                self._switch.setChecked(bool(self.property("applied")))
                self._switch.blockSignals(False)
            return
        if not self._parent._begin_operation():
            if hasattr(self, "_switch"):
                self._switch.blockSignals(True)
                self._switch.setChecked(bool(self.property("applied")))
                self._switch.blockSignals(False)
            return
        self._acted_this_session = True
        self._parent._status.setText(f"正在应用 {self._tweak.name}…")
        run_task(
            self._cap_exec("apply") or self._tweak.apply,
            self._parent._on_result,
            on_err=self._err_cb(),
        )

    def _restore(self) -> None:
        if self._tweak.check_admin and not is_admin():
            self._parent._status.setText(admin_msg(self._tweak.name))
            if hasattr(self, "_switch"):
                self._switch.blockSignals(True)
                self._switch.setChecked(bool(self.property("applied")))
                self._switch.blockSignals(False)
            return
        if not self._parent._begin_operation():
            if hasattr(self, "_switch"):
                self._switch.blockSignals(True)
                self._switch.setChecked(bool(self.property("applied")))
                self._switch.blockSignals(False)
            return
        self._acted_this_session = True
        self._parent._status.setText(f"正在恢复 {self._tweak.name}…")
        run_task(
            self._cap_exec("restore") or self._tweak.restore,
            self._parent._on_result,
            on_err=self._err_cb(),
        )


class TweakCardsPanel(QWidget):
    """由 :class:`TweakCard` 网格 + 图例 + 状态栏组成的基础面板。

    子类在 ``__init__`` 中调用 :meth:`_setup` 传入标题/副标题/优化项定义即可。
    """

    def __init__(self) -> None:
        super().__init__()
        self._cards: dict[str, TweakCard] = {}
        self._tweaks: list = []
        self._status: QLabel | None = None
        self._admin_warn: QLabel | None = None
        self._busy = 0  # in-flight 操作计数：>0 时禁用全部卡片按钮，防并发写共享备份

    def _setup(self, title_text: str, subtitle_text: str, tweaks: list,
               tab_groups: "dict[str, tuple[str, ...]] | None" = None,
               embedded: bool = False) -> None:
        """构建界面（子类构造时调用）。``tweaks`` 为 :class:`TweakDef` 列表。"""
        self._tweaks = tweaks
        root = QVBoxLayout(self)
        if embedded:
            root.setContentsMargins(0, 8, 0, 0)
            root.setSpacing(10)
        else:
            root.setContentsMargins(24, 20, 24, 20)
            root.setSpacing(14)

        self._summary_pill = StatusPill("核验中…", "neutral")
        if not embedded:
            header = PageHeader(title_text, subtitle_text)
            header.add_action(self._summary_pill)
            root.addWidget(header)
        else:
            sub_row = QHBoxLayout()
            sub_lbl = QLabel(subtitle_text)
            sub_lbl.setObjectName("SubTitle")
            sub_lbl.setWordWrap(True)
            sub_row.addWidget(sub_lbl, 1)
            sub_row.addWidget(self._summary_pill)
            root.addLayout(sub_row)

        self._admin_warn = QLabel(
            "当前未以管理员身份运行，部分优化项无法应用。请关闭程序后右键 → 以管理员身份运行。"
        )
        self._admin_warn.setObjectName("WarnLabel")
        self._admin_warn.setWordWrap(True)
        self._admin_warn.setVisible((not embedded) and (not is_admin()))
        root.addWidget(self._admin_warn)

        # 安全等级图例（与 tweaks 页共用 core/ui.build_risk_legend）
        if not embedded:
            root.addWidget(build_risk_legend())

        # 卡片网格与分页规则都在 build_card_grid 里（系统优化页共用同一份，见 plan_card_tabs）
        root.addWidget(
            build_card_grid(tweaks, self, self._cards,
                            tab_groups=tab_groups, where=title_text),
            1,
        )

        self._status = QLabel("就绪")
        root.addWidget(self._status)

        self._refresh_states()

    # ------------------------------------------------------------------
    # 状态读取与刷新
    # ------------------------------------------------------------------
    def _refresh_states(self) -> None:
        def work():
            return {t.id: t.read() for t in self._tweaks}

        run_task(work, self._on_states, on_err=self._on_error)

    def _on_states(self, states: dict) -> None:
        applied_n = 0
        for tid, card in self._cards.items():
            card.update_state(states)
            st = states.get(tid, {})
            if isinstance(st, dict):
                txt = st.get("state", "未知")
                vf = st.get("verify")
                if isinstance(vf, dict) and vf.get("status") in ("verified_live", "reboot_pending"):
                    applied_n += 1
                    continue
            else:
                txt = str(st)
            if classify_tweak_state(txt) == "applied":
                applied_n += 1
        total_n = len(self._cards)
        if hasattr(self, "_summary_pill") and self._summary_pill is not None:
            tone = "ok" if total_n and applied_n == total_n else ("accent" if applied_n > 0 else "neutral")
            self._summary_pill.set_status(f"已生效 {applied_n}/{total_n}", tone)
        if self._status is not None:
            self._status.setText(f"已核验 {total_n} 项状态（{applied_n} 项生效）")

    # ------------------------------------------------------------------
    # 操作生命周期（in-flight 保护 + 结果/异常处理）
    # ------------------------------------------------------------------
    def _begin_operation(self) -> bool:
        """开始一次应用/恢复操作；已有操作在跑时拒绝并提示。"""
        if self._busy > 0:
            if self._status is not None:
                self._status.setText("上一项操作仍在进行，请稍候…")
            return False
        self._busy = 1
        for card in self._cards.values():
            for btn in card.findChildren(QPushButton):
                btn.setEnabled(False)
        return True

    def _end_operation(self) -> None:
        # 仅当本面板确有 in-flight 时复位，避免其它路径（内存/Win32 等）
        # 误调本方法把 busy 清零、打开并发闸门。
        if self._busy <= 0:
            return
        self._busy = 0
        for card in self._cards.values():
            for btn in card.findChildren(QPushButton):
                btn.setEnabled(True)

    def _on_error(self, traceback_text: str) -> None:
        """后台任务抛异常：复位状态栏并提示，避免卡片永久停留在"进行中"。

        不在此处自动重查状态——若失败源是状态读取本身，会形成
        error → refresh → error 无限循环。
        """
        self._end_operation()
        if self._status is not None:
            # traceback 可能为空串，直接 splitlines()[-1] 会抛 IndexError
            lines = (traceback_text or "").strip().splitlines()
            detail = lines[-1] if lines else "未知错误"
            self._status.setText(f"操作失败：{detail}")
        from .log import get_logger

        get_logger().error("tweak task raised: %s", traceback_text)

    def _on_result(self, result) -> None:
        self._end_operation()
        # 后台任务可能返回 None 或非 dict，直接 .get 会抛 AttributeError
        if not isinstance(result, dict):
            result = {}
        ok = bool(result.get("ok", True))
        msg = result.get("msg", "操作完成")
        if self._status is not None:
            self._status.setText(verdict_text(ok, msg))
        self._refresh_states()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._admin_warn is not None:
            self._admin_warn.setVisible(not is_admin())
        # 操作进行中或页面刚构造（_setup 已首查）时不重复刷新
        if self._busy == 0 and self._status is not None and self._tweaks:
            self._refresh_states()

    def apply_search_query(self, query: str) -> bool:
        """从全局搜索/体检跳转定位时，自动填入搜索词筛选对应优化卡。"""
        edits = self.findChildren(QLineEdit, "TweakSearchEdit")
        if not edits:
            return False
        for ed in edits:
            ed.setText(str(query or ""))
        return True
