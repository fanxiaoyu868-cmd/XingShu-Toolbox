"""首页装机快捷工具与系统信息报告模块。"""
from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ...core.ui import error_tail
from .system import collect_summary


def _render_report(summary: dict, adapters: list[str]) -> str:
    """把首页总览 + 网络适配器渲染成纯文本报告。"""
    from ... import __app_name__, __version__

    lines = [
        f"{__app_name__} v{__version__} 系统信息报告",
        f"生成时间：{__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "=" * 48,
        "",
        "【处理器】",
    ]
    cpu = summary.get("cpu", {})
    lines.append(f"  {cpu.get('name', 'Unknown')}")
    lines.append(f"  {cpu.get('cores', 0)} 核 / {cpu.get('threads', 0)} 线程")
    lines.append("")
    lines.append("【内存】")
    lines.append(f"  {summary.get('memory_gb', 0):.1f} GiB")
    lines.append("")
    lines.append("【操作系统】")
    os_info = summary.get("os", {})
    lines.append(f"  {os_info.get('caption', 'Windows')}")
    lines.append(f"  版本 {os_info.get('version', '')}")
    lines.append("")
    lines.append("【显卡】")
    gpus = summary.get("gpus", [])
    if gpus:
        for g in gpus:
            name = g.get("driver_desc") or g.get("description") or "未知显卡"
            lines.append(f"  {name}")
            detail = []
            if g.get("vram_mb"):
                detail.append(f"显存 {g['vram_mb'] / 1024:.0f} GB")
            if g.get("driver_version"):
                detail.append(f"驱动 {g['driver_version']}")
            if g.get("pci_id"):
                detail.append(f"PCI {g['pci_id']}")
            if detail:
                lines.append("    " + " · ".join(detail))
    else:
        lines.append("  未检测到独立显卡")
    lines.append("")
    lines.append("【网络适配器】")
    if adapters:
        for a in adapters:
            lines.append(f"  {a}")
    else:
        lines.append("  无（或读取失败）")
    lines.append("")
    lines.append("=" * 48)
    lines.append("由星枢工具箱生成，用于故障排查 / 配置分享。")
    return "\n".join(lines) + "\n"


class DashboardToolsMixin:
    """由 ``DashboardPanel`` 继承的报告导出与装机工具切片。"""

    def _export_report(self) -> None:
        from . import panel as dp

        def work():
            summary = collect_summary()
            try:
                from ..network.optimizer import list_adapters
                adapters = list_adapters()
            except Exception:  # noqa: BLE001
                adapters = []
            return {"summary": summary, "adapters": adapters}

        def on_done(data: dict) -> None:
            if not shiboken6.isValid(self):
                return
            path, _ = QFileDialog.getSaveFileName(
                self, "导出系统信息报告", "系统信息报告.txt", "文本文件 (*.txt)"
            )
            if not path:
                return
            text = _render_report(data["summary"], data.get("adapters", []))
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                dp.alert(self, "导出完成", f"已导出到：\n{path}")
            except OSError as exc:
                dp.alert(self, "导出失败", f"写入失败：{exc}", level="warn")

        def on_error(e: str) -> None:
            if not shiboken6.isValid(self):
                return
            dp.alert(self, "导出失败", f"读取系统信息失败：{error_tail(e)}", level="warn")

        dp.run_task(work, on_done, on_err=on_error)

    def _build_quick_tools_card(self) -> QFrame:
        from .usecases.quick_tools import discover_quick_tools

        box = QFrame()
        box.setObjectName("SectionCard")
        v = QVBoxLayout(box)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("装机检测与系统工具（参考图吧工具箱）")
        title.setObjectName("CardTitle")
        head.addWidget(title)
        head.addStretch(1)
        hint = QLabel("内置外设/屏幕测具零依赖 · 系统原生工具与已检出便携包一键直达")
        hint.setObjectName("SubTitle")
        head.addWidget(hint)
        v.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        items: list[tuple[str, str, object]] = [
            ("WinGet 装机运行库", "一键检测并部署 VC++ / .NET / DirectX / 7-Zip / Everything",
             lambda: self._jump_tool_nav("settings", "tab:winget")),
            ("C盘大文件透视", "扫描系统盘 Top 大体积目录与 Windows.old 并精准定位清理",
             lambda: self._jump_tool_nav("cleanup", "tab:space")),
            ("Win11 去臃肿工作台", "批量精简预装 Appx、Copilot、Recall 与右键菜单广告",
             lambda: self._jump_tool_nav("tweaks", "tab:debloat")),
            ("鼠标连击检测", "内置微动连击与响应间隔测试（<80ms 预警）", self._open_mouse_tester),
            ("屏幕坏点检测", "全屏纯红/绿/蓝/白/黑/灰阶坏点与漏光检查", self._open_screen_tester),
        ]
        for tool in discover_quick_tools():
            items.append((tool.label, tool.tip, lambda _=False, tgt=tool.target: self._launch_quick_tool(tgt)))

        cols = 5 if (len(items) > 8 and len(items) % 5 == 0) else 4
        for i, (label, tip, cb) in enumerate(items):
            btn = QPushButton(label)
            btn.setObjectName("CompactBtn")
            btn.setToolTip(tip)
            btn.clicked.connect(cb)
            grid.addWidget(btn, i // cols, i % cols)
        for col in range(cols):
            grid.setColumnStretch(col, 1)
        v.addLayout(grid)

        self._qt_status = QLabel("")
        self._qt_status.setObjectName("ToolDesc")
        self._qt_status.setVisible(False)
        v.addWidget(self._qt_status)
        return box

    def _jump_tool_nav(self, page_id: str, query: str = "") -> None:
        win = self.window()
        nav = getattr(win, "navigate_to", None)
        if callable(nav):
            nav(page_id, query)

    def _open_mouse_tester(self) -> None:
        from .tools_center import MouseTestDialog

        MouseTestDialog(self).exec()

    def _open_screen_tester(self) -> None:
        from .tools_center import ScreenTestDialog

        dlg = ScreenTestDialog(self)
        dlg.showFullScreen()
        dlg.exec()

    def _launch_quick_tool(self, target: str) -> None:
        from .tools_center import launch_system_tool

        res = launch_system_tool(target)
        self._qt_status.setVisible(True)
        self._qt_status.setText(res.get("msg", ""))
