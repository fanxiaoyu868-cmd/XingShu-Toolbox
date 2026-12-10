"""「内存优化」tab：内存档位 / 附加优化 / 运行时清理。"""
from __future__ import annotations

import shiboken6
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ....core.admin import admin_msg, is_admin
from ....core.taskrun import run_task
from ....core.ui import error_tail
from ....core.widgets import SectionCard, StatusPill
from .. import cleanup, memory


class MemoryTabMixin:
    """由 ``TweaksPanel`` 继承；``self`` 即主面板。"""

    def _build_memory_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 12, 0, 0)
        outer.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        # 概览
        info = SectionCard("内存容量与推荐档位")
        self._mem_badge = StatusPill("检测中…", "accent")
        info.add_header_widget(self._mem_badge)
        iv = info.body_layout()
        self._mem_info = QLabel("检测内存容量…")
        self._mem_info.setObjectName("SubTitle")
        iv.addWidget(self._mem_info)
        iv.addWidget(QLabel(
            "根据本机物理内存容量推荐「档位」，写入 Session Manager\\Memory Management 注册表并自动备份，"
            "可一键恢复；部分值需重启后生效。"
        ))
        layout.addWidget(info)

        # 档位说明表（含极致性能）
        tier_box = SectionCard("档位说明（按内存容量推荐）")
        tv = tier_box.body_layout()
        self._tier_table = QTableWidget(0, 3)
        self._tier_table.setHorizontalHeaderLabels(["档位", "适用内存", "说明"])
        self._tier_table.horizontalHeader().setStretchLastSection(True)
        self._tier_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tier_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._tier_table.verticalHeader().setVisible(False)
        self._tier_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tier_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self._tier_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for name, (fit, desc) in memory._PRESET_DESC.items():
            r = self._tier_table.rowCount()
            self._tier_table.insertRow(r)
            self._tier_table.setItem(r, 0, QTableWidgetItem(name))
            self._tier_table.setItem(r, 1, QTableWidgetItem(fit))
            self._tier_table.setItem(r, 2, QTableWidgetItem(desc))
            if name == "极致性能":
                accent = QColor(90, 120, 255, 40)
                for c in range(3):
                    self._tier_table.item(r, c).setBackground(accent)
        tv.addWidget(self._tier_table)
        layout.addWidget(tier_box)

        # 选择与操作
        mode_box = SectionCard("选择档位并应用")
        mv = mode_box.body_layout()
        row = QHBoxLayout()
        row.addWidget(QLabel("档位"))
        self._mem_combo = QComboBox()
        for mode in memory._PRESETS:
            self._mem_combo.addItem(mode)
        self._mem_combo.currentIndexChanged.connect(self._mem_desc_changed)
        row.addWidget(self._mem_combo, 1)
        mv.addLayout(row)
        self._mem_desc = QLabel()
        self._mem_desc.setObjectName("SubTitle")
        self._mem_desc.setWordWrap(True)
        mv.addWidget(self._mem_desc)

        btns = QHBoxLayout()
        apply_btn = QPushButton("应用当前档位")
        apply_btn.setObjectName("Primary")
        apply_btn.clicked.connect(self._mem_apply)
        restore_btn = QPushButton("恢复首次修改前")
        restore_btn.clicked.connect(self._mem_restore)
        refresh_btn = QPushButton("刷新检测")
        refresh_btn.clicked.connect(self._mem_refresh)
        btns.addWidget(apply_btn)
        btns.addWidget(restore_btn)
        btns.addWidget(refresh_btn)
        btns.addStretch(1)
        mv.addLayout(btns)
        layout.addWidget(mode_box)

        # 即时释放内存
        free_box = SectionCard("即时释放内存（无需重启）")
        fv = free_box.body_layout()
        fv.addWidget(QLabel(
            "清空系统待机/已修改内存列表，立即可用内存提升；系统需要时会自动重新填充，无副作用。"
            "（原理同社区 EmptyStandbyList 工具）"
        ))
        fh = QHBoxLayout()
        clear_btn = QPushButton("清空待机缓存")
        clear_btn.setObjectName("Primary")
        clear_btn.clicked.connect(self._mem_clear_standby)
        chk_w = QCheckBox("连同工作集一起清空（更激进）")
        fh.addWidget(clear_btn)
        fh.addWidget(chk_w)
        fh.addStretch(1)
        fv.addLayout(fh)
        self._mem_clear_chk = chk_w
        layout.addWidget(free_box)

        # 运行时内存与缓存清理（工作集收缩 + 缓存删除 + 自动阈值）
        runtime_box = SectionCard("运行时内存与缓存清理")
        rv = runtime_box.body_layout()
        usage_row = QHBoxLayout()
        usage_row.addWidget(QLabel("当前内存使用"))
        self._cleanup_usage = QLabel("检测中…")
        self._cleanup_usage.setObjectName("ToolName")
        usage_row.addWidget(self._cleanup_usage)
        usage_row.addStretch(1)
        self._cleanup_auto_chk = QCheckBox("自动清理")
        self._cleanup_auto_chk.toggled.connect(self._cleanup_save_opts)
        usage_row.addWidget(self._cleanup_auto_chk)
        usage_row.addWidget(QLabel("阈值"))
        self._cleanup_threshold = QComboBox()
        for t in cleanup.THRESHOLDS:
            self._cleanup_threshold.addItem(f"{t}%", t)
        self._cleanup_threshold.currentIndexChanged.connect(self._cleanup_save_opts)
        usage_row.addWidget(self._cleanup_threshold)
        rv.addLayout(usage_row)
        rv.addWidget(QLabel(
            "普通清理：删除过期临时文件、D3D/缩略图/网络缓存与旧崩溃转储，并收缩无窗口后台进程的工作集；"
            "深度清理：额外删除 Chrome / Edge / Firefox 浏览器缓存并收缩更多进程。"
            "不会删除密码、Cookie、历史或收藏夹。"
        ))
        btn_row = QHBoxLayout()
        simple_btn = QPushButton("普通清理")
        simple_btn.setObjectName("Primary")
        simple_btn.clicked.connect(lambda: self._cleanup_run(False))
        deep_btn = QPushButton("深度清理")
        deep_btn.clicked.connect(lambda: self._cleanup_run(True))
        btn_row.addWidget(simple_btn)
        btn_row.addWidget(deep_btn)
        btn_row.addStretch(1)
        rv.addLayout(btn_row)
        self._cleanup_status = QLabel("就绪")
        self._cleanup_status.setObjectName("SubTitle")
        self._cleanup_status.setWordWrap(True)
        rv.addWidget(self._cleanup_status)
        layout.addWidget(runtime_box)

        # 附加内存优化（参考 ZyperWinOptimize）
        extra_box = SectionCard("附加内存优化（参考 ZyperWinOptimize）")
        evl = extra_box.body_layout()
        evl.addWidget(QLabel(
            "针对大内存机器补充的可逆调优项，独立于上方档位，均需重启后生效、可一键恢复。"
        ))
        e1 = QHBoxLayout()
        self._pool_status = QLabel("内核内存池上限：检测中…")
        self._pool_status.setObjectName("SubTitle")
        e1.addWidget(self._pool_status, 1)
        pool_on = QPushButton("扩充池上限")
        pool_on.setObjectName("Primary")
        pool_on.clicked.connect(lambda: self._mem_extra_apply("pool"))
        e1.addWidget(pool_on)
        pool_off = QPushButton("恢复")
        pool_off.clicked.connect(lambda: self._mem_extra_restore("pool"))
        e1.addWidget(pool_off)
        evl.addLayout(e1)

        e2 = QHBoxLayout()
        self._svc_status = QLabel("SvcHost 拆分阈值：检测中…")
        self._svc_status.setObjectName("SubTitle")
        e2.addWidget(self._svc_status, 1)
        svc_on = QPushButton("设置拆分阈值")
        svc_on.setObjectName("Primary")
        svc_on.clicked.connect(lambda: self._mem_extra_apply("svc"))
        e2.addWidget(svc_on)
        svc_off = QPushButton("恢复")
        svc_off.clicked.connect(lambda: self._mem_extra_restore("svc"))
        e2.addWidget(svc_off)
        evl.addLayout(e2)
        layout.addWidget(extra_box)

        # 当前值
        cur_box = SectionCard("当前值")
        cvl = cur_box.body_layout()
        self._mem_cur = QLabel("读取中…")
        self._mem_cur.setObjectName("Mono")
        self._mem_cur.setWordWrap(True)
        cvl.addWidget(self._mem_cur)
        layout.addWidget(cur_box)

        layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        self._mem_refresh()
        self._mem_extra_refresh()
        self._cleanup_restore_opts()
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(10000)
        self._cleanup_timer.timeout.connect(self._cleanup_tick)
        # 不在构造时启动：页面从未可见也在后台跑定时器是浪费，
        # 由 showEvent / hideEvent 控制启停。
        return page

    def _mem_desc_changed(self) -> None:
        if not hasattr(self, "_mem_desc"):
            return
        name = self._mem_combo.currentText()
        fit, desc = memory._PRESET_DESC.get(name, ("", ""))
        ram = getattr(self, "_ram_gb", 0)
        rec = self._recommend(ram)
        hint = "（推荐档位）" if name == rec else ""
        self._mem_desc.setText(f"{fit}：{desc}{hint}")

    @staticmethod
    def _recommend(ram: int) -> str:
        if ram >= 32:
            return "极致性能"
        if ram >= 16:
            return "高性能"
        return "均衡（推荐）"

    def _alive(self) -> bool:
        return shiboken6.isValid(self)

    def _safe_set(self, widget, text: str) -> None:
        if self._alive() and widget is not None and shiboken6.isValid(widget):
            widget.setText(text)

    def _mem_refresh(self) -> None:
        def work():
            return memory.status()

        run_task(
            work,
            self._on_mem_status,
            on_err=lambda e: self._safe_set(self._mem_info, f"读取失败：{error_tail(e)}"),
        )

    def _on_mem_status(self, st: dict) -> None:
        if not self._alive():
            return
        ram = st.get("ram_gb", 0)
        tier = st.get("tier", "未知")
        self._ram_gb = ram
        self._safe_set(self._mem_info, f"系统内存：{ram:.0f} GB · {tier}" if ram else "无法读取内存容量")
        # 自动选中并标记推荐档位（≥32G 极致性能，≥16G 高性能，否则均衡）
        rec = self._recommend(ram)
        self._safe_set(self._mem_badge, f"推荐：{rec}")
        idx = self._mem_combo.findText(rec, Qt.MatchFlag.MatchExactly)
        if idx >= 0:
            self._mem_combo.setCurrentIndex(idx)
        self._mem_desc_changed()
        cur = st.get("current") or {}
        joined = []
        for name, desc in memory._FIELDS.items():
            joined.append(f"· {name}：{cur.get(name, '—')}　—　{desc}")
        self._safe_set(self._mem_cur, "\n".join(joined))

    def _mem_clear_standby(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        working = self._mem_clear_chk.isChecked()
        self._status.setText("正在清空内存缓存…")
        run_task(
            lambda: memory.clear_standby(working=working),
            lambda r: (self._status.setText(r.get("msg", "")), self._mem_refresh()),
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}"),
        )

    def _mem_apply(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        mode = self._mem_combo.currentText()
        self._status.setText(f"正在应用内存优化「{mode}」…")
        run_task(
            lambda m=mode: memory.apply(m),
            lambda r: (self._status.setText(r.get("msg", "")),
                       self._mem_refresh()),
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}"),
        )

    def _mem_restore(self) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        self._status.setText("正在恢复内存设置…")
        run_task(
            memory.restore,
            lambda r: (self._status.setText(r.get("msg", "")),
                       self._mem_refresh()),
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}"),
        )

    def _mem_extra_apply(self, kind: str) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        label = "内核内存池上限" if kind == "pool" else "SvcHost 拆分阈值"
        self._status.setText(f"正在应用{label}…")
        fn = memory.set_pool_limits if kind == "pool" else memory.set_svc_split
        run_task(
            lambda f=fn: f(True),
            lambda r: (self._status.setText(r.get("msg", "")), self._mem_extra_refresh()),
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}"),
        )

    def _mem_extra_restore(self, kind: str) -> None:
        if not is_admin():
            self._status.setText(admin_msg())
            return
        label = "内核内存池上限" if kind == "pool" else "SvcHost 拆分阈值"
        self._status.setText(f"正在恢复{label}…")
        fn = memory.restore_pool_limits if kind == "pool" else memory.set_svc_split
        run_task(
            lambda f=fn: f(False),
            lambda r: (self._status.setText(r.get("msg", "")), self._mem_extra_refresh()),
            on_err=lambda e: self._status.setText(f"操作失败：{error_tail(e)}"),
        )

    def _mem_extra_refresh(self) -> None:
        if not hasattr(self, "_pool_status"):
            return
        self._safe_set(self._pool_status, "内核内存池上限：" + memory.pool_limits_status())
        self._safe_set(self._svc_status, "SvcHost 拆分阈值：" + memory.svc_split_status())

    # ------------------------------------------------------------------
    # 运行时内存与缓存清理
    # ------------------------------------------------------------------

    def _cleanup_restore_opts(self) -> None:
        opts = cleanup.load_options()
        self._cleanup_auto_chk.setChecked(bool(opts.get("enabled")))
        threshold = int(opts.get("threshold", 80))
        idx = self._cleanup_threshold.findData(threshold)
        if idx >= 0:
            self._cleanup_threshold.setCurrentIndex(idx)
        self._cleanup_refresh_usage()

    def _cleanup_save_opts(self) -> None:
        opts = cleanup.load_options()
        opts["enabled"] = self._cleanup_auto_chk.isChecked()
        opts["threshold"] = int(self._cleanup_threshold.currentData() or 80)
        cleanup.save_options(opts)

    def _cleanup_refresh_usage(self) -> None:
        st = cleanup.memory_status()
        if st["total_bytes"] <= 0:
            return
        text = (
            f"{st['used_percent']}% · 已用 {cleanup.format_bytes(st['used_bytes'])} / "
            f"可用 {cleanup.format_bytes(st['available_bytes'])}"
        )
        self._safe_set(self._cleanup_usage, text)

    def _cleanup_run(self, deep: bool) -> None:
        if not is_admin():
            self._status.setText(admin_msg("内存清理"))
            self._safe_set(self._cleanup_status, admin_msg())
            return
        mode = "深度" if deep else "普通"
        self._safe_set(self._cleanup_status, f"正在执行{mode}清理，请稍候…")
        self._cleanup_run_deep = deep

        def work(d=deep):
            return cleanup.run_cleanup(d)

        def on_done(result: dict) -> None:
            self._safe_set(self._cleanup_status, cleanup.summarize(result))
            self._status.setText(cleanup.summarize(result))
            if result.get("ok"):
                opts = cleanup.load_options()
                opts["last_cleanup"] = time.time()
                cleanup.save_options(opts)
            self._cleanup_refresh_usage()

        run_task(
            work,
            on_done,
            on_err=lambda e: (
                self._safe_set(self._cleanup_status, f"清理失败：{error_tail(e)}"),
                self._status.setText("清理失败"),
            ),
        )

    def _cleanup_tick(self) -> None:
        if not self._alive():
            return
        self._cleanup_refresh_usage()
        if not self._cleanup_auto_chk.isChecked():
            return
        st = cleanup.memory_status()
        threshold = int(self._cleanup_threshold.currentData() or 80)
        if st["used_percent"] < threshold:
            return
        opts = cleanup.load_options()
        if time.time() - float(opts.get("last_cleanup", 0)) < 600:
            return
        if not is_admin():
            return
        self._cleanup_run(False)
