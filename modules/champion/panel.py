"""三角洲优化面板：三角洲行动 PSO 缓存清理 · 着色器缓存管理。

功能来源：
* 上传样本「DeltaForcePSOCleaner.exe」——三角洲行动 PSO 缓存清理；
* 着色器 = NVIDIA/DirectX 着色器缓存管理（系统滤镜功能已移除）。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.admin import admin_msg, is_admin
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from ...core.widgets import PageHeader, SectionCard, StatusPill
from . import df_readiness, graphics, k_model, psocleaner


class ChampionPanel(QWidget):
    def __init__(self, embedded: bool = False):
        super().__init__()
        self._embedded = embedded
        self._init_ui()
        self._refresh()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 10, 8, 10) if self._embedded else root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        if not self._embedded:
            root.addWidget(PageHeader("三角洲优化", "三角洲行动 PSO 缓存清理 · 着色器缓存管理 · K 模型驱动预设"))

        if not is_admin():
            tip = QLabel("提示：清理缓存与系统级设置需写系统目录/注册表，请以管理员身份运行。")
            tip.setObjectName("Card")
            root.addWidget(tip)

        grid = QGridLayout()
        grid.setSpacing(14)
        grid.addWidget(self._build_psocache(), 0, 0)
        grid.addWidget(self._build_shaders(), 0, 1)
        grid.addWidget(self._build_k_model(), 1, 0, 1, 2)
        grid.addWidget(self._build_readiness_card(), 2, 0, 1, 2)
        grid.addWidget(self._build_defender_excl_card(), 3, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        # 底部汇总状态：默认隐藏「就绪」噪音，有真实消息时再显示
        self._status = QLabel("")
        self._status.setObjectName("SubTitle")
        self._status.setWordWrap(True)
        self._status.setVisible(False)
        root.addWidget(self._status)
        root.addStretch(1)

    def _set_status(self, text: str) -> None:
        """统一状态栏：空/「就绪」隐藏，避免与各卡片徽标重复。"""
        self._status.setText(text or "")
        self._status.setVisible(bool(text) and text.strip() not in {"", "就绪"})

    # --- 三角洲 PSO 清理 ------------------------------------------------
    def _build_psocache(self) -> QFrame:
        box = SectionCard("三角洲行动 · PSO 缓存清理")
        self._pso_state = StatusPill("检测中…", "neutral")
        box.add_header_widget(self._pso_state)
        v = box.body_layout()

        self._pso_info = QLabel("正在检测游戏缓存目录…")
        self._pso_info.setObjectName("SubTitle")
        self._pso_info.setWordWrap(True)
        v.addWidget(self._pso_info)

        hint = QLabel(
            "清理后游戏会重新编译 PSO，首次进图可能暂时更卡；仅建议在游戏更新后持续卡顿时使用。"
            "会自动保留 UserSystemSettingHD.ini 等配置文件。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addSpacing(4)

        self._pso_recycle = QCheckBox("移入回收站（不勾选则永久删除）")
        self._pso_recycle.setChecked(True)
        v.addWidget(self._pso_recycle)
        v.addSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(10)
        clean_btn = QPushButton("清理 PSO 缓存")
        clean_btn.setObjectName("Primary")
        clean_btn.clicked.connect(self._clean_pso)
        pick_btn = QPushButton("选择目录")
        pick_btn.clicked.connect(self._pick_pso_dir)
        self._pso_find_btn = QPushButton("重新检测")
        self._pso_find_btn.clicked.connect(lambda: self._refresh())
        row.addWidget(clean_btn)
        row.addWidget(pick_btn)
        row.addWidget(self._pso_find_btn)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _on_pso_status(self, st: dict) -> None:
        if not st.get("found"):
            self._pso_state.set_status("未找到", "neutral")
            self._pso_info.setText("未自动识别到 PSOCache。可点击「选择目录」手动定位游戏 Saved 目录。")
        else:
            caches = st.get("caches") or [{"cache": st["cache"], "size_mb": st["size_mb"]}]
            if len(caches) == 1:
                self._pso_state.set_status("已找到", "ok")
                self._pso_info.setText(f"缓存位置：{caches[0]['cache']}　·　约 {caches[0]['size_mb']} MB")
            else:
                self._pso_state.set_status(f"已找到 {len(caches)} 处", "ok")
                lines = [f"共约 {st['total_mb']} MB，共 {len(caches)} 处："]
                for c in caches:
                    lines.append(f"· {c['cache']}（约 {c['size_mb']} MB）")
                self._pso_info.setText("\n".join(lines))

    def _pick_pso_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择《三角洲行动》Saved 或游戏目录")
        if not path:
            return
        res = psocleaner.set_custom_dir(path)
        self._set_status(res["msg"])
        self._refresh()

    def _clean_pso(self) -> None:
        if not is_admin():
            self._set_status(admin_msg())
            return
        to_recycle = self._pso_recycle.isChecked()
        # 不勾选回收站时这是**永久删除**用户的游戏缓存文件，一次点击就没了：
        # 按 AGENTS.md §4，不可逆动作必须二次确认，而且措辞必须说清是哪一种删除，
        # 否则确认框本身就成了"帮我把危险操作说成安全"的道具。
        if not confirm(
            self,
            "确认清理 PSO 缓存",
            ("将把 PSO 缓存移入回收站（之后还能从回收站还原）。是否继续？"
             if to_recycle else
             "将永久删除 PSO 缓存文件（不进回收站，删掉就找不回来）。是否继续？"),
            danger=not to_recycle,
            confirm_text="移入回收站" if to_recycle else "永久删除",
        ):
            return
        self._set_status("正在清理…")
        run_task(
            lambda: psocleaner.clean(to_recycle),
            lambda r: (self._set_status(r.get("msg", "完成")), self._refresh()),
            on_err=lambda e: self._set_status(f"清理失败：{error_tail(e)}"),
        )

    # --- 着色器缓存 -----------------------------------------------------
    def _build_shaders(self) -> QFrame:
        box = SectionCard("着色器缓存管理")
        self._shd_stats = StatusPill("检测中…", "neutral")
        box.add_header_widget(self._shd_stats)
        v = box.body_layout()

        self._shd_info = QLabel("…")
        self._shd_info.setObjectName("SubTitle")
        self._shd_info.setWordWrap(True)
        v.addWidget(self._shd_info)

        hint = QLabel(
            "着色器缓存能加速游戏加载，占大会慢；游戏更新后可清理让其重新编译。"
            "涉及 NVIDIA 与 DirectX 三处缓存目录。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addSpacing(4)

        self._shd_recycle = QCheckBox("移入回收站（不勾选则永久删除）")
        self._shd_recycle.setChecked(True)
        v.addWidget(self._shd_recycle)
        v.addSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(10)
        clear_btn = QPushButton("清理全部着色器缓存")
        clear_btn.setObjectName("Primary")
        clear_btn.clicked.connect(self._shd_clear)
        row.addWidget(clear_btn)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _on_shader_status(self, st: dict) -> None:
        details = []
        for r in st["rows"]:
            details.append(
                f"{r['label']}：{'约 ' + str(r['size_mb']) + ' MB' if r['exists'] else '未创建'}")
        mb = st["total_mb"]
        self._shd_stats.set_status(f"共 {mb} MB", "accent" if mb > 0 else "neutral")
        self._shd_info.setText("　·　".join(details) if details else "未发现着色器缓存目录")

    def _shd_clear(self) -> None:
        if not is_admin():
            self._set_status(admin_msg())
            return
        self._set_status("正在清理着色器缓存…")
        run_task(
            lambda: graphics.shader_clear(self._shd_recycle.isChecked()),
            lambda r: (self._set_status(r.get("msg", "完成")), self._refresh()),
            on_err=lambda e: self._set_status(f"清理失败：{error_tail(e)}"),
        )

    # --- 三角洲 K 模型（驱动预设） --------------------------------------
    def _build_k_model(self) -> QFrame:
        box = SectionCard("三角洲 K 模型（驱动预设）")
        self._k_state = StatusPill("核验中…", "neutral")
        box.add_header_widget(self._k_state)
        v = box.body_layout()

        self._k_info = QLabel(
            "Delta Force 专属驱动级预设（垂直同步、DLSS-SR/RR 性能模式与预设、"
            "DLSS 帧生成开关等）。"
        )
        self._k_info.setObjectName("SubTitle")
        self._k_info.setWordWrap(True)
        v.addWidget(self._k_info)

        hint = QLabel(
            "说明：新版 NVIDIA 驱动可能拦截第三方写 DRS（返回 -175 拒绝写入），"
            "若写入未落盘将如实提示未生效；应用前自动快照，「还原原模型」可精确恢复。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(10)
        apply_btn = QPushButton("应用 K 模型")
        apply_btn.setObjectName("CompactPrimary")
        apply_btn.clicked.connect(self._apply_k_model)
        restore_btn = QPushButton("还原原模型")
        restore_btn.setObjectName("CompactBtn")
        restore_btn.clicked.connect(self._restore_k_model)
        row.addWidget(apply_btn)
        row.addWidget(restore_btn)
        row.addStretch(1)
        v.addLayout(row)

        self._k_status = QLabel("就绪")
        self._k_status.setObjectName("SubTitle")
        v.addWidget(self._k_status)
        return box

    def _apply_k_model(self) -> None:
        if not is_admin():
            self._k_status.setText(admin_msg("应用 K 模型"))
            return
        if not confirm(
            self,
            "确认应用 K 模型",
            "将写入 NVIDIA 驱动数据库（Delta Force 专属预设）。应用前自动生成快照，未落盘会如实报失败。是否继续？",
            danger=True,
        ):
            return
        self._k_status.setText("正在准备 K 模型预设…")
        run_task(
            self._do_apply_k_model,
            lambda r: (self._k_status.setText(r.get("msg", "完成")), self._refresh_k_model()),
            on_err=self._on_k_error,
        )

    def _do_apply_k_model(self) -> dict:
        """原生应用 K 模型（委派至无 Qt 的 k_model 业务层）。"""
        return k_model.apply_k_model()

    def _restore_k_model(self) -> None:
        if not is_admin():
            self._k_status.setText(admin_msg("还原 K 模型"))
            return
        if not confirm(
            self,
            "确认还原 K 模型",
            "将按快照/删除设置把 Delta Force 驱动预设还原到应用前状态。是否继续？",
        ):
            return
        self._k_status.setText("正在还原 K 模型…")
        run_task(
            self._do_restore_k_model,
            lambda r: (self._k_status.setText(r.get("msg", "完成")), self._refresh_k_model()),
            on_err=self._on_k_error,
        )

    def _do_restore_k_model(self) -> dict:
        """还原 K 模型（委派至无 Qt 的 k_model 业务层）。"""
        return k_model.restore_k_model()

    def _on_k_error(self, err: object) -> None:
        self._k_status.setText(error_tail(err))

    def _refresh_k_model(self) -> None:
        run_task(
            k_model.probe_k_model,
            lambda st: (
                self._k_state.set_status(st["badge"], st["tone"]),
                self._k_status.setText(st["detail"]),
            ),
            on_err=lambda e: self._k_state.set_status("读取失败", "warn"),
        )

    # --- 三角洲备战合规体检 & Overlay 排查 ----------------------------
    def _build_readiness_card(self) -> QFrame:
        box = SectionCard("三角洲备战合规体检 & Overlay 排查")
        self._ready_pill = StatusPill("待体检", "neutral")
        box.add_header_widget(self._ready_pill)
        v = box.body_layout()

        note = QLabel(df_readiness.COMPLIANCE_NOTE)
        note.setObjectName("SubTitle")
        note.setWordWrap(True)
        v.addWidget(note)

        row = QHBoxLayout()
        row.setSpacing(10)
        self._ready_btn = QPushButton("一键备战体检")
        self._ready_btn.setObjectName("CompactPrimary")
        self._ready_btn.clicked.connect(self._run_readiness)
        row.addWidget(self._ready_btn)
        row.addStretch(1)
        v.addLayout(row)

        self._ready_list = QListWidget()
        self._ready_list.setWordWrap(True)
        self._ready_list.setMinimumHeight(140)
        self._ready_list.setMaximumHeight(220)
        self._ready_list.setVisible(False)
        v.addWidget(self._ready_list)
        return box

    def _run_readiness(self) -> None:
        self._ready_btn.setEnabled(False)
        self._ready_pill.set_status("体检中…", "accent")
        run_task(
            df_readiness.run_readiness_check,
            self._on_readiness_done,
            on_err=self._on_readiness_err,
        )

    def _on_readiness_done(self, res: dict) -> None:
        self._ready_btn.setEnabled(True)
        checks = res.get("checks") or []
        ok_n = int(res.get("ok_count", 0))
        warn_n = int(res.get("warn_count", 0))
        self._ready_pill.set_status(
            f"{ok_n} 就绪 / {warn_n} 关注",
            "ok" if warn_n == 0 else "warn",
        )
        self._ready_list.clear()
        tag_map = dict(ok="[OK]", warn="[!]", accent="[i]", neutral="[-]")
        for c in checks:
            tag = tag_map.get(c.get("tone", "neutral"), "[-]")
            line = f"{tag} {c['label']}：{c['state']}  —  {c['detail']}"
            if c.get("tone") == "warn" and c.get("advice"):
                line += f"\n      建议：{c['advice']}"
            self._ready_list.addItem(line)
        self._ready_list.setVisible(bool(checks))
        self._set_status(res.get("msg", "备战体检完成"))

    def _on_readiness_err(self, err: object) -> None:
        self._ready_btn.setEnabled(True)
        self._ready_pill.set_status("读取失败", "danger")
        self._set_status(f"备战体检失败：{error_tail(err)}")

    # --- Defender 游戏目录排除项（可选） ---------------------------------
    def _build_defender_excl_card(self) -> QFrame:
        box = SectionCard("Defender 游戏目录排除项（可选 · 仅限特定游戏文件夹）")
        self._excl_pill = StatusPill("未读取", "neutral")
        box.add_header_widget(self._excl_pill)
        v = box.body_layout()

        hint = QLabel(
            "对标 PC-Optimization-Hub：仅建议将明确的游戏安装目录加入 Defender 排除项以降低读盘扫盘抖动；"
            "自动拒绝盘符根目录、系统目录与符号链接，修改后经 Get-MpPreference 读回核验。"
        )
        hint.setObjectName("SubTitle")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self._excl_list = QListWidget()
        self._excl_list.setMaximumHeight(110)
        self._excl_list.setVisible(False)
        v.addWidget(self._excl_list)

        row = QHBoxLayout()
        row.setSpacing(10)
        ref_btn = QPushButton("刷新列表")
        ref_btn.setObjectName("CompactBtn")
        ref_btn.clicked.connect(self._refresh_exclusions)
        add_btn = QPushButton("添加游戏目录…")
        add_btn.setObjectName("CompactBtn")
        add_btn.clicked.connect(self._add_exclusion)
        rem_btn = QPushButton("移除选中项")
        rem_btn.setObjectName("CompactBtn")
        rem_btn.clicked.connect(self._remove_exclusion)
        for b in (ref_btn, add_btn, rem_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)

        self._excl_status = QLabel("")
        self._excl_status.setObjectName("SubTitle")
        self._excl_status.setWordWrap(True)
        self._excl_status.setVisible(False)
        v.addWidget(self._excl_status)
        return box

    def _refresh_exclusions(self) -> None:
        self._excl_pill.set_status("读取中…", "accent")
        run_task(
            df_readiness.list_defender_exclusions,
            self._on_exclusions_loaded,
            on_err=lambda e: (
                self._excl_pill.set_status("读取失败", "warn"),
                self._set_excl_status(error_tail(e)),
            ),
        )

    def _set_excl_status(self, text: str) -> None:
        t = (text or "").strip()
        self._excl_status.setText(t)
        self._excl_status.setVisible(bool(t))

    def _on_exclusions_loaded(self, res: dict) -> None:
        if not res.get("ok"):
            self._excl_pill.set_status("不可用", "neutral")
            self._excl_list.setVisible(False)
            self._set_excl_status(res.get("msg", ""))
            return
        paths_list = res.get("paths") or []
        tracked = {p.lower() for p in (res.get("tracked") or [])}
        self._excl_list.clear()
        for p in paths_list:
            prefix = "[星枢添加] " if p.lower() in tracked else "[现有] "
            self._excl_list.addItem(prefix + p)
        self._excl_list.setVisible(bool(paths_list))
        self._excl_pill.set_status(f"{len(paths_list)} 条", "ok" if paths_list else "neutral")
        self._set_excl_status(res.get("msg", ""))

    def _add_exclusion(self) -> None:
        if not is_admin():
            self._set_excl_status(admin_msg("添加 Defender 排除项"))
            return
        folder = QFileDialog.getExistingDirectory(self, "选择要加入 Defender 排除项的游戏目录")
        if not folder:
            return
        if not confirm(
            self,
            "确认添加 Defender 排除目录",
            f"将把以下目录加入 Windows Defender 排除列表（跳过实时扫描）：\n{folder}\n\n"
            "仅建议添加可信游戏安装目录，添加后可随时移除。确定继续吗？",
            danger=True,
        ):
            return
        self._set_excl_status("正在添加并读回核验…")
        run_task(
            lambda: df_readiness.add_defender_exclusion(folder),
            lambda r: (self._set_excl_status(r.get("msg", "")), self._refresh_exclusions()),
            on_err=lambda e: self._set_excl_status(error_tail(e)),
        )

    def _remove_exclusion(self) -> None:
        if not is_admin():
            self._set_excl_status(admin_msg("移除 Defender 排除项"))
            return
        cur = self._excl_list.currentItem()
        if cur is None:
            self._set_excl_status("请先在列表中选中一条排除路径。")
            return
        raw = cur.text()
        path = raw.split("] ", 1)[1].strip() if "] " in raw else raw.strip()
        if not confirm(
            self,
            "确认移除 Defender 排除目录",
            f"将从 Windows Defender 排除列表移除：\n{path}\n\n确定继续吗？",
            danger=True,
        ):
            return
        self._set_excl_status("正在移除并读回核验…")
        run_task(
            lambda: df_readiness.remove_defender_exclusion(path),
            lambda r: (self._set_excl_status(r.get("msg", "")), self._refresh_exclusions()),
            on_err=lambda e: self._set_excl_status(error_tail(e)),
        )

    # --- 统一刷新 -------------------------------------------------------
    def _refresh(self) -> None:
        self._refresh_pso()
        self._refresh_shaders()
        self._refresh_k_model()

    def _refresh_pso(self) -> None:
        run_task(
            psocleaner.detect,
            self._on_pso_status,
            on_err=lambda e: (
                self._pso_state.set_status("读取失败", "danger"),
                self._pso_info.setText(error_tail(e)),
            ),
        )

    def _refresh_shaders(self) -> None:
        run_task(
            graphics.shader_status,
            self._on_shader_status,
            on_err=lambda e: (
                self._shd_stats.set_status("读取失败", "danger"),
                self._shd_info.setText(error_tail(e)),
            ),
        )