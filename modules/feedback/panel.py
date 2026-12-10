"""反馈与报告面板（v1.2.5）。

一个页面同时集成两大功能（用户要求「这两个在一起」）：

1. **记录错误报告**：录入并保存错误 / 异常 / 错位详情，本地 JSON 持久化
   （``%LOCALAPPDATA%\\烬工具箱\\feedback_reports.json``），支持可选截图路径。
2. **导出反馈**：将已记录的报告（或全部 / 仅选中）连同可选的自由反馈文字，
   导出为 JSON / Markdown / 纯文本文件，便于提交或分享。

UI 遵循项目约定：分组卡片（``QGroupBox``）、主题感知样式走 ``core/theme`` QSS、
对话框统一走 ``core.ui`` 的 ``confirm`` / ``alert``（不重复写 ``QMessageBox``）。
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ...core.paths import env_dir
from ...core.admin import is_admin
from ...core.theme import MODE_DARK, MODE_LIGHT, get_mode, resolve
from ...core.ui import alert, confirm
from ...core.widgets import PageHeader, SectionCard
from .store import (
    EXPORT_FORMATS,
    REPORT_TYPES,
    _DATA_DIR,
    add_report,
    clear_reports,
    delete_report,
    export_reports,
    export_support_bundle,
    load_reports,
    render_reports,
)

#: 导出格式 → 保存对话框过滤器（默认文件名后缀）。
_EXPORT_FILTERS = {
    "Markdown": ("Markdown 文件 (*.md)", ".md"),
    "JSON": ("JSON 文件 (*.json)", ".json"),
    "纯文本": ("文本文件 (*.txt)", ".txt"),
}


class FeedbackPanel(QWidget):
    def __init__(self, embedded: bool = False) -> None:
        super().__init__()
        self._embedded = embedded
        self._reports: list[dict] = []
        self._selected_id: str | None = None
        self._init_ui()
        self._refresh_list()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _init_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(8, 12, 8, 12) if self._embedded else root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        if not self._embedded:
            root.addWidget(PageHeader("反馈与报告", "记录错误 / 异常 / 错位详情，并导出反馈以便提交或分享"))

        root.addWidget(self._build_record())
        root.addWidget(self._build_list())
        root.addWidget(self._build_export())

        root.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)

    def _build_record(self) -> QFrame:
        box = SectionCard("记录错误报告")
        v = box.body_layout()

        type_row = QHBoxLayout()
        type_row.setSpacing(10)
        type_lbl = QLabel("类型")
        type_lbl.setMinimumWidth(56)
        type_row.addWidget(type_lbl)
        self._type_combo = QComboBox()
        self._type_combo.addItems(REPORT_TYPES)
        type_row.addWidget(self._type_combo, 1)
        v.addLayout(type_row)

        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText("简要标题，例如：启动工具箱时崩溃 / 显卡伪装失败")
        v.addWidget(self._title_edit)

        self._detail_edit = QTextEdit()
        self._detail_edit.setAcceptRichText(False)
        self._detail_edit.setPlaceholderText(
            "详细描述错误 / 异常 / 错位的复现步骤、现象、预期结果与环境信息…"
        )
        self._detail_edit.setMinimumHeight(110)
        v.addWidget(self._detail_edit)

        shot_row = QHBoxLayout()
        shot_row.setSpacing(10)
        shot_lbl = QLabel("截图")
        shot_lbl.setMinimumWidth(56)
        shot_row.addWidget(shot_lbl)
        self._shot_edit = QLineEdit()
        self._shot_edit.setReadOnly(True)
        self._shot_edit.setPlaceholderText("可选：附加一张截图路径（便于排查 GUI 问题）")
        shot_row.addWidget(self._shot_edit, 1)
        shot_btn = QPushButton("浏览…")
        shot_btn.setObjectName("ThemeBtn")
        shot_btn.clicked.connect(self._pick_screenshot)
        shot_row.addWidget(shot_btn)
        shot_clear = QPushButton("清除")
        shot_clear.setObjectName("ThemeBtn")
        shot_clear.clicked.connect(lambda: self._shot_edit.clear())
        shot_row.addWidget(shot_clear)
        v.addLayout(shot_row)

        save_btn = QPushButton("保存报告")
        save_btn.setObjectName("Primary")
        save_btn.clicked.connect(self._on_save)
        v.addWidget(save_btn)
        return box

    def _build_list(self) -> QFrame:
        box = SectionCard("已记录报告")
        v = box.body_layout()

        self._list = QListWidget()
        self._list.setMinimumHeight(120)
        self._list.currentItemChanged.connect(self._on_selected)
        v.addWidget(self._list)

        self._count_lbl = QLabel("暂无记录")
        self._count_lbl.setObjectName("SubTitle")
        v.addWidget(self._count_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        del_btn = QPushButton("删除选中")
        del_btn.setObjectName("DangerBtn")
        del_btn.clicked.connect(self._on_delete)
        clear_btn = QPushButton("清空全部")
        clear_btn.setObjectName("DangerBtn")
        clear_btn.clicked.connect(self._on_clear)
        btn_row.addWidget(del_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        v.addLayout(btn_row)
        return box

    def _build_export(self) -> QFrame:
        box = SectionCard("导出反馈")
        v = box.body_layout()

        hint = QLabel("可填可选反馈文字，与下方已记录报告一并导出；范围可选全部或仅选中项。")
        hint.setObjectName("ToolDesc")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self._feedback_edit = QTextEdit()
        self._feedback_edit.setAcceptRichText(False)
        self._feedback_edit.setPlaceholderText("可选：补充你想提交 / 分享的反馈，如改进建议、使用感受…")
        self._feedback_edit.setMinimumHeight(80)
        v.addWidget(self._feedback_edit)

        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(10)
        fmt_lbl = QLabel("格式")
        fmt_lbl.setMinimumWidth(56)
        fmt_row.addWidget(fmt_lbl)
        self._fmt_combo = QComboBox()
        self._fmt_combo.addItems(EXPORT_FORMATS)
        fmt_row.addWidget(self._fmt_combo, 1)

        scope_lbl = QLabel("范围")
        fmt_row.addWidget(scope_lbl)
        self._scope_combo = QComboBox()
        self._scope_combo.addItems(["全部报告", "仅选中报告"])
        fmt_row.addWidget(self._scope_combo, 1)
        v.addLayout(fmt_row)

        export_btn = QPushButton("导出为文件")
        export_btn.setObjectName("Primary")
        export_btn.clicked.connect(self._on_export)
        v.addWidget(export_btn)

        share_row = QHBoxLayout()
        share_row.setSpacing(10)
        copy_btn = QPushButton("复制到剪贴板")
        copy_btn.setObjectName("ThemeBtn")
        copy_btn.setToolTip("按所选格式与范围，把报告（含可选反馈文字）复制到系统剪贴板")
        copy_btn.clicked.connect(self._on_copy_clipboard)
        sub_btn = QPushButton("生成提交模板")
        sub_btn.setObjectName("ThemeBtn")
        sub_btn.setToolTip("生成含环境信息的 Markdown 提交模板并复制到剪贴板，便于贴到 Issue / 工单 / 聊天")
        sub_btn.clicked.connect(self._on_submission_template)
        bundle_btn = QPushButton("导出排障包 (.zip)")
        bundle_btn.setObjectName("ThemeBtn")
        bundle_btn.setToolTip("打包脱敏后的日志尾部、最近 50 条变更审计与错误报告，便于定位问题")
        bundle_btn.clicked.connect(self._on_export_bundle)
        share_row.addWidget(copy_btn)
        share_row.addWidget(sub_btn)
        share_row.addWidget(bundle_btn)
        share_row.addStretch(1)
        v.addLayout(share_row)
        return box

    # ------------------------------------------------------------------
    # 分享辅助
    # ------------------------------------------------------------------
    def _system_info_text(self) -> str:
        """采集轻量环境信息，用于提交模板（不依赖 WMI，启动无开销）。"""
        try:
            wv = sys.getwindowsversion()
            win = f"{wv.major}.{wv.minor}.{wv.build}"
        except Exception:
            win = sys.platform
        admin = "是" if is_admin() else "否"
        screen = "未知"
        try:
            scr = QApplication.primaryScreen()
            if scr is not None:
                g = scr.geometry()
                screen = f"{g.width()}x{g.height()} @ {scr.devicePixelRatio()}x"
        except Exception:  # noqa: BLE001 - 无显示器环境（如自检）跳过
            screen = "未知"
        now_mode = "深色" if resolve() == MODE_DARK else ("浅色" if resolve() == MODE_LIGHT else "系统/跟随")
        # ISS-057：这里只是展示给用户看的路径，取空时会显示成相对路径，
        # 用户照着去改配置就改到别处去了。
        cfg_dir = os.path.join(env_dir("APPDATA"), "JinToolbox")
        rows = [
            f"星枢工具箱版本：v{__version__}",
            f"Windows：{win}",
            f"管理员权限：{admin}",
            f"主屏分辨率：{screen}",
            f"主题模式：{get_mode()}（当前{now_mode}）",
            f"配置目录：{cfg_dir}",
            f"数据目录：{_DATA_DIR}",
        ]
        return "\n".join(rows)

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def _pick_screenshot(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择截图", "", "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if path:
            self._shot_edit.setText(path)

    def _on_save(self) -> None:
        title = self._title_edit.text().strip()
        detail = self._detail_edit.toPlainText().strip()
        if not title and not detail:
            alert(self, "无法保存", "请至少填写标题或详情，再保存报告。", level="warn")
            return
        try:
            rec = add_report(
                self._type_combo.currentText(),
                title,
                detail,
                self._shot_edit.text().strip(),
            )
        except Exception as exc:  # noqa: BLE001 - 写入失败（磁盘满/权限等）提示而非静默崩溃
            alert(self, "保存失败", f"写入报告时出错：{exc}", level="warn")
            return
        self._title_edit.clear()
        self._detail_edit.clear()
        self._shot_edit.clear()
        self._refresh_list()
        alert(self, "已保存", f"报告已记录：{rec['type']} · {rec['title'] or '(无标题)'}\n时间：{rec['created_at']}")

    def _refresh_list(self) -> None:
        self._reports = load_reports()
        self._list.blockSignals(True)
        self._list.clear()
        for r in self._reports:
            item = QListWidgetItem(
                f"[{r.get('type', '其他')}] {r.get('title', '') or '(无标题)'}  ·  {r.get('created_at', '')}"
            )
            item.setData(Qt.ItemDataRole.UserRole, r.get("id"))
            self._list.addItem(item)
        self._list.blockSignals(False)
        n = len(self._reports)
        self._count_lbl.setText(f"共 {n} 条记录" if n else "暂无记录")

    def _on_selected(self, current: QListWidgetItem | None, _previous) -> None:
        self._selected_id = current.data(Qt.ItemDataRole.UserRole) if current else None

    def _on_delete(self) -> None:
        if self._selected_id is None:
            alert(self, "未选择", "请先在列表中选择一条报告再删除。", level="warn")
            return
        rid = self._selected_id
        title = next((r.get("title", "") for r in self._reports if r.get("id") == rid), "")
        if not confirm(self, "删除报告", f"确定删除这条报告吗？\n[{title or '无标题'}]", danger=True):
            return
        try:
            delete_report(rid)
        except Exception as exc:  # noqa: BLE001 - 写盘失败提示，避免槽内异常逃逸
            alert(self, "删除失败", f"写入失败：{exc}", level="warn")
            return
        self._selected_id = None
        self._refresh_list()

    def _on_clear(self) -> None:
        if not self._reports:
            alert(self, "无需清空", "当前没有已记录的报告。")
            return
        if not confirm(
            self, "清空全部",
            f"确定清空全部 {len(self._reports)} 条报告吗？\n此操作不可恢复。",
            danger=True,
        ):
            return
        try:
            clear_reports()
        except Exception as exc:  # noqa: BLE001 - 写盘失败提示，避免槽内异常逃逸
            alert(self, "清空失败", f"写入失败：{exc}", level="warn")
            return
        self._selected_id = None
        self._refresh_list()
        alert(self, "已清空", "全部报告已清空。")

    def _on_export(self) -> None:
        if not self._reports:
            alert(self, "无法导出", "当前没有已记录的报告可导出。", level="warn")
            return
        fmt = self._fmt_combo.currentText()
        scope = self._scope_combo.currentText()
        if scope == "仅选中报告" and self._selected_id is None:
            alert(self, "未选择", "「仅选中报告」模式需先在列表选择一条报告。", level="warn")
            return

        if scope == "仅选中报告":
            reports = [r for r in self._reports if r.get("id") == self._selected_id]
        else:
            reports = self._reports

        filt, ext = _EXPORT_FILTERS.get(fmt, _EXPORT_FILTERS["纯文本"])
        default_name = f"星枢工具箱-反馈与报告{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "导出反馈", default_name, filt)
        if not path:
            return
        try:
            export_reports(reports, fmt, self._feedback_edit.toPlainText(), path)
        except Exception as exc:  # noqa: BLE001 - 文件写失败等，提示用户
            alert(self, "导出失败", f"写入文件失败：{exc}", level="warn")
            return
        alert(self, "导出成功", f"已导出 {len(reports)} 条报告到：\n{path}")

    def _selected_reports(self) -> list[dict] | None:
        """按当前范围返回待处理的报告列表；范围非法（无选中）时返回 None。"""
        scope = self._scope_combo.currentText()
        if scope == "仅选中报告" and self._selected_id is None:
            return None
        if scope == "仅选中报告":
            return [r for r in self._reports if r.get("id") == self._selected_id]
        return self._reports

    def _on_copy_clipboard(self) -> None:
        if not self._reports:
            alert(self, "无法复制", "当前没有已记录的报告可复制。", level="warn")
            return
        reports = self._selected_reports()
        if reports is None:
            alert(self, "未选择", "「仅选中报告」模式需先在列表选择一条报告。", level="warn")
            return
        text = render_reports(reports, self._fmt_combo.currentText(), self._feedback_edit.toPlainText())
        cb = QApplication.clipboard()
        if cb is None:
            alert(self, "复制失败", "无法访问系统剪贴板。", level="warn")
            return
        cb.setText(text)
        alert(self, "已复制到剪贴板", f"已复制 {len(reports)} 条报告（{self._fmt_combo.currentText()}）到剪贴板。")

    def _on_submission_template(self) -> None:
        reports = self._selected_reports()
        if not reports:
            alert(self, "无法生成", "当前没有已记录的报告，无法生成提交模板。", level="warn")
            return
        sys_info = self._system_info_text()
        body = render_reports(reports, "Markdown", self._feedback_edit.toPlainText())
        text = (
            "# 星枢工具箱 反馈 / Bug 报告\n\n"
            "## 环境信息\n"
            f"{sys_info}\n\n"
            f"{body}"
        )
        cb = QApplication.clipboard()
        if cb is None:
            alert(self, "复制失败", "无法访问系统剪贴板。", level="warn")
            return
        cb.setText(text)
        preview = "\n".join(text.splitlines()[:6])
        alert(self, "已生成提交模板", "已复制含环境信息的提交模板到剪贴板，可粘贴到 GitHub Issue / 工单 / 聊天。\n\n" + preview)

    def _on_export_bundle(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出排障包", "星枢工具箱-排障包.zip", "ZIP 压缩包 (*.zip)"
        )
        if not path:
            return
        res = export_support_bundle(path)
        ok = bool(res.get("ok"))
        alert(self, "导出成功" if ok else "导出失败", str(res.get("msg") or ""), warn=not ok)
