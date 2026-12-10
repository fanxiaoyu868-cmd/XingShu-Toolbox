"""系统安全面板：VBS 关闭/恢复 + Windows 更新暂停/恢复。

两个区块均为高风险系统写操作，遵循烬铁律：is_admin() + 二次确认 + 可恢复备份。
所有耗时操作走 run_task，避免阻塞 UI。无定时轮询，仅显式刷新。
"""
from __future__ import annotations

import shiboken6
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, SectionCard
from . import vbs, windows_update


class SystemSecurityPanel(QWidget):
    def __init__(self, embedded: bool = False):
        """``embedded=True``：作为「系统优化」页 tab 时去掉整页标题与大边距。"""
        super().__init__()
        self._embedded = embedded
        self._status_loaded = False
        self._init_ui()
        # 构造时不做昂贵查询；首次 show/refresh 再查（避免打开系统优化页就跑 bcdedit）。
        if not embedded:
            self.refresh_all()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        if self._embedded:
            layout.setContentsMargins(0, 8, 0, 0)
            layout.setSpacing(14)
        else:
            layout.setContentsMargins(24, 20, 24, 20)
            layout.setSpacing(14)

        if not self._embedded:
            layout.addWidget(PageHeader("系统安全", "VBS 关闭 / 恢复 + Windows 更新长期暂停 / 恢复，均为高风险写操作，可逆、可备份"))
        else:
            sub = QLabel("VBS 关闭/恢复 · Windows 更新长期暂停/恢复（高风险写操作，可逆、可备份）")
            sub.setObjectName("SubTitle")
            sub.setWordWrap(True)
            layout.addWidget(sub)

        # ---------- VBS ----------
        vbs_box = SectionCard("VBS 基于虚拟化的安全（关闭 / 恢复）")
        vv = vbs_box.body_layout()

        vwarn = QLabel(
            "⚠ 关闭 VBS 会降低内核与凭据防护（内存完整性 / Credential Guard / Hyper-V 保护），"
            "并可能使 Hyper-V、WSL 2、Windows Sandbox 暂时不可用。工具会先备份原配置，"
            "且不会覆盖组织策略或 UEFI 锁。修改需重启后生效。"
        )
        vwarn.setWordWrap(True)
        vwarn.setObjectName("WarnLabel")
        vv.addWidget(vwarn)

        self._vbs_status = QLabel("检测中…")
        self._vbs_status.setObjectName("CardTitle")
        self._vbs_status.setWordWrap(True)
        vv.addWidget(self._vbs_status)

        self._vbs_detail = QLabel()
        self._vbs_detail.setObjectName("Mono")
        self._vbs_detail.setWordWrap(True)
        vv.addWidget(self._vbs_detail)

        self._vbs_block = QLabel()
        self._vbs_block.setWordWrap(True)
        self._vbs_block.setObjectName("WarnLabelHigh")
        self._vbs_block.setVisible(False)
        vv.addWidget(self._vbs_block)

        self._vbs_backup = QLabel()
        self._vbs_backup.setObjectName("SubTitle")
        vv.addWidget(self._vbs_backup)

        vb = QHBoxLayout()
        self._vbs_off = QPushButton("关闭 VBS")
        self._vbs_off.setObjectName("Primary")
        self._vbs_off.clicked.connect(self._vbs_disable)
        self._vbs_on = QPushButton("恢复 / 启用 VBS")
        self._vbs_on.clicked.connect(self._vbs_restore)
        self._vbs_refresh = QPushButton("刷新状态")
        self._vbs_refresh.clicked.connect(self.refresh_all)
        vb.addWidget(self._vbs_off)
        vb.addWidget(self._vbs_on)
        vb.addWidget(self._vbs_refresh)
        vb.addStretch(1)
        vv.addLayout(vb)
        layout.addWidget(vbs_box)

        # ---------- Windows 更新 ----------
        wu_box = SectionCard("Windows 更新暂停（长期，约 10 年）")
        wv = wu_box.body_layout()

        wuwarn = QLabel(
            "⚠ 长期暂停将错过关键安全修复与功能更新，且并非微软公开保证的策略，"
            "系统更新后可能失效。此操作只写入固定白名单注册表项，可随时一键恢复原值。"
        )
        wuwarn.setWordWrap(True)
        wuwarn.setObjectName("WarnLabel")
        wv.addWidget(wuwarn)

        self._wu_status = QLabel("检测中…")
        self._wu_status.setObjectName("CardTitle")
        self._wu_status.setWordWrap(True)
        wv.addWidget(self._wu_status)

        self._wu_detail = QLabel()
        self._wu_detail.setObjectName("SubTitle")
        self._wu_detail.setWordWrap(True)
        wv.addWidget(self._wu_detail)

        wb = QHBoxLayout()
        self._wu_pause = QPushButton("暂停更新（长期）")
        self._wu_pause.setObjectName("Primary")
        self._wu_pause.clicked.connect(self._wu_apply)
        self._wu_restore = QPushButton("恢复原值")
        self._wu_restore.clicked.connect(self._wu_do_restore)
        self._wu_refresh = QPushButton("刷新状态")
        self._wu_refresh.clicked.connect(self.refresh_all)
        wb.addWidget(self._wu_pause)
        wb.addWidget(self._wu_restore)
        wb.addWidget(self._wu_refresh)
        wb.addStretch(1)
        wv.addLayout(wb)
        layout.addWidget(wu_box)

        layout.addStretch(1)

    # ------------------------------------------------------------------
    # 刷新（run_task）
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 内嵌 tab 或独立页：每次可见时刷新（防抖：已在途则跳过）。
        if not getattr(self, "_refreshing", False):
            self.refresh_all()

    def refresh_all(self) -> None:
        if getattr(self, "_refreshing", False):
            return
        self._refreshing = True
        self._vbs_status.setText("检测中…")
        self._wu_status.setText("检测中…")

        def work():
            return {"vbs": vbs.status(), "wu": windows_update.inspect()}

        def on_done(data: dict) -> None:
            self._refreshing = False
            if not (shiboken6.isValid(self)):
                return
            self._status_loaded = True
            self._render_vbs(data.get("vbs", {}))
            self._render_wu(data.get("wu", {}))

        def on_err(e: str) -> None:
            self._refreshing = False
            if not shiboken6.isValid(self):
                return
            self._vbs_status.setText(f"状态读取失败：{error_tail(e)}")
            self._wu_status.setText(f"状态读取失败：{error_tail(e)}")

        run_task(work, on_done, on_err=on_err)

    def _render_vbs(self, st: dict) -> None:
        self._vbs_status.setText("VBS 状态：" + st.get("status_text", "无法读取"))
        lines = [
            "正在运行的安全服务：" + ("、".join(st.get("services", [])) if st.get("services") else "无"),
            "虚拟机监控程序启动项：" + str(st.get("hypervisor_launch", "默认值")),
            "配置值：" + st.get("config_line", ""),
        ]
        self._vbs_detail.setText("\n".join(lines))
        block = st.get("management_block", "")
        self._vbs_block.setText(block)
        self._vbs_block.setVisible(bool(block))
        self._vbs_backup.setText(
            "已保存关闭前配置，可原样恢复。" if st.get("backup_available")
            else "当前没有待恢复的 VBS 配置备份。"
        )
        self._vbs_off.setEnabled(not block and is_admin())

    def _render_wu(self, st: dict) -> None:
        if not st.get("ok"):
            self._wu_status.setText("状态读取失败")
            return
        parts = []
        if st.get("feature_active"):
            parts.append("功能更新已暂停")
        if st.get("quality_active"):
            parts.append("质量更新已暂停")
        if st.get("managed"):
            self._wu_status.setText("当前由本工具管理：已暂停（长期）")
        elif st.get("drift"):
            self._wu_status.setText("⚠ 状态已漂移：注册表被其他程序改动，需先恢复原值。")
        elif st.get("conflict"):
            self._wu_status.setText("检测到已有的暂停值（非本工具管理）。")
        elif parts:
            self._wu_status.setText("当前已暂停：" + "、".join(parts) + "。")
        else:
            self._wu_status.setText("当前未暂停更新。")
        self._wu_detail.setText("\n".join(st.get("details", [])))
        self._wu_pause.setEnabled(not st.get("drift") and is_admin())

    # ------------------------------------------------------------------
    # VBS 操作
    # ------------------------------------------------------------------
    def _vbs_disable(self) -> None:
        if not is_admin():
            self._vbs_status.setText(admin_msg())
            return
        if not confirm(
            self, "确认关闭 VBS",
            "关闭 VBS 会降低内核与凭据防护，并可能使 Hyper-V、WSL 2、Windows Sandbox 暂时不可用。\n"
            "工具会先备份原配置，且不会覆盖组织策略或 UEFI 锁。是否继续？",
            danger=True,
        ):
            return
        self._run(vbs.disable, self._on_vbs_done, self._vbs_status)

    def _vbs_restore(self) -> None:
        if not is_admin():
            self._vbs_status.setText(admin_msg())
            return
        if not confirm(
            self, "确认恢复 VBS",
            "将按备份恢复 VBS 配置；若没有备份，则启用 VBS 与内存完整性（不启用 UEFI 锁或 Credential Guard）。\n"
            "修改需重启后生效。是否继续？",
        ):
            return
        self._run(vbs.restore, self._on_vbs_done, self._vbs_status)

    def _on_vbs_done(self, res: dict) -> None:
        self._vbs_status.setText(res.get("msg", "完成"))
        self._prompt_restart_if_needed(res)
        self.refresh_all()

    # ------------------------------------------------------------------
    # Windows 更新操作
    # ------------------------------------------------------------------
    def _wu_apply(self) -> None:
        if not is_admin():
            self._wu_status.setText(admin_msg())
            return
        if not confirm(
            self, "确认暂停 Windows 更新",
            "将暂停 Windows 更新约 10 年。暂停期间会错过关键安全修复与功能更新，风险自负。\n"
            "仅写入固定白名单注册表项，可随时一键恢复。是否继续？",
            danger=True,
        ):
            return
        self._run(lambda: windows_update.apply_long_pause(allow_override=False), self._on_wu_done, self._wu_status)

    def _wu_do_restore(self) -> None:
        if not is_admin():
            self._wu_status.setText(admin_msg())
            return
        if not confirm(
            self, "确认恢复更新设置",
            "将恢复本工具暂停前的 Windows 更新设置（仅还原白名单内的值）。是否继续？",
        ):
            return
        self._run(windows_update.restore_original, self._on_wu_done, self._wu_status)

    def _on_wu_done(self, res: dict) -> None:
        self._wu_status.setText(res.get("msg", "完成"))
        self.refresh_all()

    # ------------------------------------------------------------------
    # 通用
    # ------------------------------------------------------------------
    def _run(self, fn, on_done, status: QLabel) -> None:
        self._set_op_buttons(False)
        status.setText("执行中…")

        def _finish(*_args, **_kw):
            self._set_op_buttons(True)

        def _done(res: dict) -> None:
            _finish()
            on_done(res)

        def _err(e: str) -> None:
            _finish()
            status.setText(f"操作失败：{error_tail(e)}")

        run_task(fn, _done, on_err=_err)

    def _set_op_buttons(self, enabled: bool) -> None:
        """操作执行期间禁用/恢复 VBS 与更新相关按钮，防止重复触发。"""
        for b in (self._vbs_off, self._vbs_on, self._wu_pause, self._wu_restore):
            b.setEnabled(enabled)
        # 按钮可用性还受管理员权限影响，重新刷新状态
        if enabled:
            self.refresh_all()

    def _prompt_restart_if_needed(self, res: dict) -> None:
        if not res.get("needs_restart"):
            return
        if confirm(
            self, "需要重启",
            "修改需重启电脑后才能生效。请先保存所有工作。\n是否立即重启？",
        ):
            import subprocess
            # /t 30 给用户 30 秒缓冲（可被再次 shutdown /a 取消）；timeout 防 UI 卡死。
            subprocess.run(["shutdown", "/r", "/t", "30"], check=False, timeout=10)
