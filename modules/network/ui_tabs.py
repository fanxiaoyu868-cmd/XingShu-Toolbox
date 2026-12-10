"""网络加速面板 UI 页签与协议栈行组件。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.ui import wrapped_need_height
from ...core.widgets import FlowLayout, SectionCard, StatusPill
from . import diagnostics
from .optimizer import (
    DNS_PRESETS,
    NETWORK_STACK_SPECS,
    flush_dns,
    release_renew,
    reset_tcpip,
    reset_winsock,
)


class _NetStackRow(QFrame):
    """结构化协议栈开关行：标题+说明+状态胶囊+可展开注册表/Netsh 核验抽屉+切换按钮。"""

    def __init__(self, spec: dict, on_toggle, parent: QWidget | None = None):
        super().__init__(parent)
        self.key = spec["key"]
        self.setObjectName("TweakRowCard")
        self.setProperty("applied", False)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)

        info = QVBoxLayout()
        info.setSpacing(2)
        self._title = QLabel(spec["title"])
        self._title.setObjectName("CardTitleCompact")
        self._title.setWordWrap(True)
        self._desc = QLabel(spec["desc"])
        self._desc.setObjectName("SubTitle")
        self._desc.setWordWrap(True)
        info.addWidget(self._title)
        info.addWidget(self._desc)
        top.addLayout(info, 1)

        self.pill = StatusPill("核验中…", "neutral")
        self.detail_btn = QPushButton("明细")
        self.detail_btn.setObjectName("CompactBtn")
        self.detail_btn.setCheckable(True)
        self.detail_btn.setVisible(False)
        self.detail_btn.toggled.connect(self._toggle_drawer)

        self.action_btn = QPushButton("启用")
        self.action_btn.setObjectName("CompactBtn")
        self.action_btn.clicked.connect(on_toggle)

        top.addWidget(self.pill)
        top.addWidget(self.detail_btn)
        top.addWidget(self.action_btn)
        root.addLayout(top)

        self._drawer = QFrame()
        self._drawer.setObjectName("VerifyDrawer")
        self._drawer.setVisible(False)
        dl = QVBoxLayout(self._drawer)
        dl.setContentsMargins(10, 8, 10, 8)
        dl.setSpacing(3)
        self._drawer_lbl = QLabel("")
        self._drawer_lbl.setObjectName("Mono")
        self._drawer_lbl.setWordWrap(True)
        dl.addWidget(self._drawer_lbl)
        root.addWidget(self._drawer)

    def _toggle_drawer(self, checked: bool) -> None:
        self._drawer.setVisible(bool(checked) and bool(self._drawer_lbl.text().strip()))
        self.detail_btn.setText("收起" if checked else "明细")
        if checked:
            need = wrapped_need_height(self._drawer_lbl)
            if need > 0:
                self._drawer_lbl.setMinimumHeight(need)

    def update_verify(self, enabled: bool, verify: dict, *, querying: bool = False) -> None:
        badge = "查询中…" if querying else str(verify.get("badge") or ("已应用" if enabled else "未应用(默认)"))
        tone = "neutral" if querying else str(verify.get("tone") or ("ok" if enabled else "neutral"))
        self.pill.set_status(badge, tone)

        if self.property("applied") != enabled:
            self.setProperty("applied", enabled)
            st = self.style()
            if st is not None:
                st.unpolish(self)
                st.polish(self)

        if querying:
            self.action_btn.setText("查询中…")
        else:
            self.action_btn.setText("恢复默认" if enabled else "立即启用")

        lines: list[str] = []
        note = str(verify.get("runtime_note") or "").strip()
        if note:
            lines.append(f"实测：{note}")
        for it in verify.get("items") or ():
            mark = "✓" if it.get("matched") else "✗"
            lines.append(
                f"{mark} {it.get('path', '')}\n   期望: {it.get('expected', '')} ｜ 实测: {it.get('actual', '')}"
            )
        txt = "\n".join(lines)
        self._drawer_lbl.setText(txt)
        self.detail_btn.setVisible(bool(txt))
        if not txt:
            self.detail_btn.setChecked(False)
            self._drawer.setVisible(False)


class NetworkTabsMixin:
    """由 ``NetworkPanel`` 继承的 4 个页签构建切片。"""

    def _make_tab_layout(self, page: QWidget) -> QVBoxLayout:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 12, 10, 12)
        lay.setSpacing(12)
        return lay

    def _make_kpi_tile(
        self, grid: QGridLayout, col: int, label: str, initial: str, accent: str
    ) -> QLabel:
        tile = QFrame()
        tile.setObjectName("MonitorTile")
        tile.setProperty("accent", accent)
        tl = QVBoxLayout(tile)
        tl.setContentsMargins(12, 10, 12, 10)
        tl.setSpacing(3)
        k_lbl = QLabel(label)
        k_lbl.setObjectName("SubTitle")
        v_lbl = QLabel(initial)
        v_lbl.setObjectName("CardTitleCompact")
        v_lbl.setWordWrap(True)
        tl.addWidget(k_lbl)
        tl.addWidget(v_lbl)
        grid.addWidget(tile, 0, col)
        return v_lbl

    def _build_fast_tab(self, lay: QVBoxLayout) -> None:
        master_box = SectionCard(
            "一键网络加速（竞技游戏档）",
            "逐项隔离应用：DNS 缓存清理 + AFD 缓冲 + NDIS 精简 + Netsh 全局游戏档 + TFO + TimedWait + 网卡优化，可随时一键还原。",
        )
        ml = master_box.body_layout()
        mrow = FlowLayout(spacing=10)
        self._master_btn = QPushButton("网络一键加速")
        self._master_btn.setObjectName("Primary")
        self._master_btn.clicked.connect(self._master_optimize)
        self._restore_net_btn = QPushButton("一键还原网络默认")
        self._restore_net_btn.setToolTip("撤销网络协议栈、Netsh 全局、DNS、Hosts 与游戏 QoS 优化，恢复系统默认")
        self._restore_net_btn.clicked.connect(self._restore_network_all)
        self._accel_btn = QPushButton("检测加速器冲突")
        self._accel_btn.setObjectName("CompactBtn")
        self._accel_btn.setToolTip("只读扫描本机 24 款主流游戏加速器，防止与 HypoMux/QoS 冲突")
        self._accel_btn.clicked.connect(self._detect_accelerators)
        mrow.addWidget(self._master_btn)
        mrow.addWidget(self._restore_net_btn)
        mrow.addWidget(self._accel_btn)
        ml.addLayout(mrow)
        lay.addWidget(master_box)

        dns_box = SectionCard(
            "DNS 智选与实时并发测速",
            "先探测全部公共 DNS 的真实 UDP/53 往返延迟，再点击网格卡片一键切换到当前网卡。",
        )
        dl = dns_box.body_layout()

        ah = QHBoxLayout()
        ah.setSpacing(8)
        ah.addWidget(QLabel("目标网卡："))
        self._adapter = QComboBox()
        self._adapter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._adapter.setMinimumContentsLength(14)
        self._adapter.currentTextChanged.connect(lambda _t: self._refresh_current_dns())
        ah.addWidget(self._adapter, 1)

        self._dns_bench_btn = QPushButton("并发 DNS 测速")
        self._dns_bench_btn.setObjectName("CompactPrimary")
        self._dns_bench_btn.setToolTip("并行测试全部内置公共 DNS 的 UDP/53 往返延迟（ms）")
        self._dns_bench_btn.clicked.connect(self._benchmark_dns)
        ah.addWidget(self._dns_bench_btn)

        self._dns_restore_btn = QPushButton("恢复原 DNS")
        self._dns_restore_btn.setObjectName("CompactBtn")
        self._dns_restore_btn.setToolTip("把改过 DNS 的网卡写回本工具记录的原始设置；只有本工具改过的才有记录")
        self._dns_restore_btn.clicked.connect(self._restore_dns)
        ah.addWidget(self._dns_restore_btn)
        dl.addLayout(ah)

        self._dns_current_lbl = QLabel("当前 DNS：读取中…")
        self._dns_current_lbl.setObjectName("SubTitle")
        self._dns_current_lbl.setWordWrap(True)
        dl.addWidget(self._dns_current_lbl)

        dns_grid = QGridLayout()
        dns_grid.setSpacing(8)
        for idx, (name, ips) in enumerate(DNS_PRESETS.items()):
            ip_hint = ips[0] if ips else "由路由器 DHCP 分配"
            btn = QPushButton(f"{name}\n{ip_hint}")
            btn.setMinimumHeight(46)
            btn.setToolTip(f"{name}：{' / '.join(ips) if ips else '自动获取 (DHCP)'}")
            btn.clicked.connect(lambda _=False, n=name: self._apply_dns(n))
            self._dns_buttons[name] = btn
            dns_grid.addWidget(btn, idx // 3, idx % 3)
        for c in range(3):
            dns_grid.setColumnStretch(c, 1)
        dl.addLayout(dns_grid)

        util_row = QHBoxLayout()
        util_row.setSpacing(8)
        self._flush_btn = QPushButton("刷新系统 DNS 缓存")
        self._flush_btn.setObjectName("CompactBtn")
        self._flush_btn.clicked.connect(lambda: self._run_cmd(flush_dns, "已刷新 DNS 缓存"))
        self._renew_btn = QPushButton("释放 / 续订网卡 IP")
        self._renew_btn.setObjectName("CompactBtn")
        self._renew_btn.clicked.connect(lambda: self._run_cmd(release_renew, "已释放并续订 IP"))
        util_row.addWidget(self._flush_btn)
        util_row.addWidget(self._renew_btn)
        util_row.addStretch(1)
        dl.addLayout(util_row)

        self._sync_dns_restore_btn()
        lay.addWidget(dns_box)
        lay.addStretch(1)

    def _build_stack_tab(self, lay: QVBoxLayout) -> None:
        stack_box = SectionCard(
            "TCP/IP 协议栈调优与双层核验",
            "每项均可展开「明细」核对期望注册表/Netsh 参数与本机实测值，彻底杜绝假优化。",
        )
        self._stack_pill = StatusPill("核验中…", "neutral")
        stack_box.add_header_widget(self._stack_pill)
        reverify_btn = QPushButton("重新核验")
        reverify_btn.setObjectName("CompactBtn")
        reverify_btn.clicked.connect(self._refresh_tcp_states)
        stack_box.add_header_widget(reverify_btn)

        sl = stack_box.body_layout()
        sl.setSpacing(6)
        toggle_map = {
            "tcp": self._toggle_tcp,
            "afd": self._toggle_afd,
            "ndis": self._toggle_ndis,
            "netsh": self._toggle_netsh,
            "tfo": self._toggle_tfo,
            "twt": self._toggle_twt,
            "win": self._toggle_tcpip_windows,
        }
        for spec in NETWORK_STACK_SPECS:
            key = spec["key"]
            row = _NetStackRow(spec, toggle_map[key])
            self._stack_rows[key] = row
            sl.addWidget(row)

        self._tcp_btn = self._stack_rows["tcp"].action_btn
        self._afd_btn = self._stack_rows["afd"].action_btn
        self._ndis_btn = self._stack_rows["ndis"].action_btn
        self._netsh_btn = self._stack_rows["netsh"].action_btn
        self._tfo_btn = self._stack_rows["tfo"].action_btn
        self._twt_btn = self._stack_rows["twt"].action_btn
        self._win_btn = self._stack_rows["win"].action_btn

        lay.addWidget(stack_box)

        mid_grid = QGridLayout()
        mid_grid.setSpacing(12)

        adapter_box = SectionCard(
            "网卡硬件级优化（需管理员）",
            "关闭网卡电源管理与 17 项 EEE 节能、放大收发缓冲至 2048、启用 RSS、关闭 LSOv2/中断调制并固定 MTU=1500。",
        )
        aol = adapter_box.body_layout()
        arow = QHBoxLayout()
        arow.setSpacing(8)
        self._adapter_apply = QPushButton("优化全部网卡")
        self._adapter_apply.setObjectName("Primary")
        self._adapter_apply.clicked.connect(self._apply_adapter)
        self._adapter_restore = QPushButton("恢复全部网卡")
        self._adapter_restore.clicked.connect(self._restore_adapter)
        arow.addWidget(self._adapter_apply)
        arow.addWidget(self._adapter_restore)
        arow.addStretch(1)
        aol.addLayout(arow)
        self._adapter_status = QLabel("应用前会自动快照原高级属性，可按快照恢复。")
        self._adapter_status.setObjectName("SubTitle")
        self._adapter_status.setWordWrap(True)
        aol.addWidget(self._adapter_status)
        mid_grid.addWidget(adapter_box, 0, 0)

        mtu_box = SectionCard(
            "最优路径 MTU 探测（只读）",
            "二分法探测当前链路最大不分片数据包载荷，定位运营商 PPPoE/隧道分片问题。",
        )
        ml2 = mtu_box.body_layout()
        m_row = QHBoxLayout()
        m_row.setSpacing(8)
        self._mtu_preset = QComboBox()
        for label, host in diagnostics.PING_PRESETS:
            self._mtu_preset.addItem(label, host)
        self._mtu_preset.currentIndexChanged.connect(
            lambda idx: self._mtu_host.setText(self._mtu_preset.itemData(idx) or "www.baidu.com")
        )
        self._mtu_host = QLineEdit("www.baidu.com")
        self._mtu_host.setPlaceholderText("输入探测目标主机")
        mtu_btn = QPushButton("开始探测")
        mtu_btn.setObjectName("Primary")
        mtu_btn.clicked.connect(self._run_mtu)
        m_row.addWidget(self._mtu_preset)
        m_row.addWidget(self._mtu_host, 1)
        m_row.addWidget(mtu_btn)
        ml2.addLayout(m_row)
        self._mtu_pill = StatusPill("未探测", "neutral")
        ml2.addWidget(self._mtu_pill)
        mid_grid.addWidget(mtu_box, 0, 1)

        mid_grid.setColumnStretch(0, 1)
        mid_grid.setColumnStretch(1, 1)
        lay.addLayout(mid_grid)
        lay.addStretch(1)

    def _build_flow_tab(self, lay: QVBoxLayout) -> None:
        top_grid = QGridLayout()
        top_grid.setSpacing(12)

        hosts_box = SectionCard(
            "Hosts 安全屏蔽与劫持清理（不写入 GitHub/CDN 静态 IP）",
            "仅使用 0.0.0.0 本地黑洞屏蔽遥测与广告，严禁写入过时静态 IP 劫持代理或 GitHub；支持一键清理陈旧污染条目。",
        )
        hl = hosts_box.body_layout()
        self._hosts_status = QLabel("")
        self._hosts_status.setObjectName("SubTitle")
        self._hosts_status.setWordWrap(True)
        hl.addWidget(self._hosts_status)
        hrow = FlowLayout(spacing=8)
        self._hosts_apply = QPushButton("写入安全屏蔽 Hosts")
        self._hosts_apply.setObjectName("Primary")
        self._hosts_apply.setToolTip("仅追加 0.0.0.0 遥测/广告黑洞规则，不会指向任何第三方公网 IP")
        self._hosts_apply.clicked.connect(self._apply_hosts)
        self._hosts_telem = QPushButton("屏蔽遥测域名")
        self._hosts_telem.setToolTip("在 Hosts 中追加/移除 0.0.0.0 遥测屏蔽规则（自动备份，可随时还原）")
        self._hosts_telem.clicked.connect(self._toggle_hosts_telem)
        self._hosts_clean_btn = QPushButton("清理 GitHub/CDN 陈旧 Hosts")
        self._hosts_clean_btn.setObjectName("CompactBtn")
        self._hosts_clean_btn.setToolTip("扫描并清除由其他工具写入的失效 GitHub/Google/CDN 公网静态 IP 映射")
        self._hosts_clean_btn.clicked.connect(self._clean_stale_hosts)
        self._hosts_restore = QPushButton("还原 Hosts")
        self._hosts_restore.clicked.connect(self._restore_hosts)
        hrow.addWidget(self._hosts_apply)
        hrow.addWidget(self._hosts_telem)
        hrow.addWidget(self._hosts_clean_btn)
        hrow.addWidget(self._hosts_restore)
        hl.addLayout(hrow)
        top_grid.addWidget(hosts_box, 0, 0)

        qos_box = SectionCard(
            "游戏 QoS（Windows 原生 DSCP 46 优先）",
            "无第三方驱动！通过 New-NetQosPolicy 为主流竞技游戏及自定义 .exe 标记 Expedited Forwarding。",
        )
        ql = qos_box.body_layout()
        qrow = FlowLayout(spacing=8)
        self._qos_fps = QPushButton("激活 FPS 游戏 QoS")
        self._qos_fps.setObjectName("Primary")
        self._qos_fps.clicked.connect(lambda: self._apply_qos("fps"))
        self._qos_mc = QPushButton("激活 Minecraft QoS")
        self._qos_mc.clicked.connect(lambda: self._apply_qos("minecraft"))
        self._qos_remove = QPushButton("移除全部 QoS")
        self._qos_remove.clicked.connect(self._remove_qos)
        qrow.addWidget(self._qos_fps)
        qrow.addWidget(self._qos_mc)
        qrow.addWidget(self._qos_remove)
        ql.addLayout(qrow)

        custom_qrow = QHBoxLayout()
        custom_qrow.setSpacing(8)
        self._qos_custom_edit = QLineEdit()
        self._qos_custom_edit.setPlaceholderText("自定义游戏进程名，例如 Game.exe")
        self._qos_custom_btn = QPushButton("添加单进程 QoS")
        self._qos_custom_btn.setObjectName("CompactBtn")
        self._qos_custom_btn.clicked.connect(self._apply_custom_qos)
        custom_qrow.addWidget(self._qos_custom_edit, 1)
        custom_qrow.addWidget(self._qos_custom_btn)
        ql.addLayout(custom_qrow)

        self._qos_status = QLabel("")
        self._qos_status.setObjectName("SubTitle")
        self._qos_status.setWordWrap(True)
        ql.addWidget(self._qos_status)
        top_grid.addWidget(qos_box, 0, 1)

        top_grid.setColumnStretch(0, 1)
        top_grid.setColumnStretch(1, 1)
        lay.addLayout(top_grid)

        adv_box = SectionCard(
            "高级网络工具（多网卡代理 / 底层组件重置）",
            "多网卡代理适合同时连接有线+Wi-Fi 的电脑；底层 Winsock/TCP-IP 重置用于修复断网疑难杂症。",
        )
        adv_grid = QGridLayout()
        adv_grid.setSpacing(14)

        hm_col = QVBoxLayout()
        hm_col.setSpacing(8)
        hm_title = QLabel("多网卡带宽聚合代理（HypoMux · 127.0.0.1:10801）")
        hm_title.setObjectName("CardTitleCompact")
        hm_note = QLabel("按连接轮询多张在线网卡分流出站，会备份并修改当前系统代理；单网卡场景无需开启。")
        hm_note.setObjectName("SubTitle")
        hm_note.setWordWrap(True)
        hm_row = QHBoxLayout()
        hm_row.setSpacing(8)
        self._hm_start = QPushButton("启动代理")
        self._hm_start.clicked.connect(self._start_hypomux)
        self._hm_stop = QPushButton("停止并恢复代理")
        self._hm_stop.clicked.connect(self._stop_hypomux)
        hm_row.addWidget(self._hm_start)
        hm_row.addWidget(self._hm_stop)
        hm_row.addStretch(1)
        self._hm_status = QLabel("")
        self._hm_status.setObjectName("SubTitle")
        self._hm_status.setWordWrap(True)
        hm_col.addWidget(hm_title)
        hm_col.addWidget(hm_note)
        hm_col.addLayout(hm_row)
        hm_col.addWidget(self._hm_status)
        hm_col.addStretch(1)

        rst_col = QVBoxLayout()
        rst_col.setSpacing(8)
        rst_title = QLabel("底层网络堆栈重置（需重启电脑）")
        rst_title.setObjectName("CardTitleCompact")
        rst_warn = QLabel("⚠ 将重置系统 LSP/Winsock 或 TCP/IP 配置，用于排障修复，执行前需二次确认并重启生效。")
        rst_warn.setObjectName("WarnLabel")
        rst_warn.setWordWrap(True)
        rst_row = QHBoxLayout()
        rst_row.setSpacing(8)
        self._winsock_btn = QPushButton("重置 Winsock 目录")
        self._winsock_btn.setObjectName("DangerBtn")
        self._winsock_btn.clicked.connect(
            lambda: self._confirm_run(reset_winsock, "已重置 Winsock，请重启电脑生效")
        )
        self._tcpip_btn = QPushButton("重置 TCP/IP 堆栈")
        self._tcpip_btn.clicked.connect(
            lambda: self._confirm_run(reset_tcpip, "已重置 TCP/IP，请重启电脑生效")
        )
        rst_row.addWidget(self._winsock_btn)
        rst_row.addWidget(self._tcpip_btn)
        rst_row.addStretch(1)
        rst_col.addWidget(rst_title)
        rst_col.addWidget(rst_warn)
        rst_col.addLayout(rst_row)
        rst_col.addStretch(1)

        adv_grid.addLayout(hm_col, 0, 0)
        adv_grid.addLayout(rst_col, 0, 1)
        adv_grid.setColumnStretch(0, 1)
        adv_grid.setColumnStretch(1, 1)
        adv_box.add_layout(adv_grid)
        lay.addWidget(adv_box)
        lay.addStretch(1)

    def _build_read_tab(self, lay: QVBoxLayout) -> None:
        diag_box = SectionCard(
            "网络路径综合测试（只读 · 延迟 / 抖动 / 丢包 / MTU / 吞吐）",
            "支持一键切换国内外主流节点与测速源，不写入系统任何设置。",
        )
        dgl = diag_box.body_layout()
        dhost = QHBoxLayout()
        dhost.setSpacing(8)
        self._diag_preset = QComboBox()
        self._diag_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._diag_preset.setMinimumContentsLength(10)
        for label, host in diagnostics.PING_PRESETS:
            self._diag_preset.addItem(label, host)
        self._diag_preset.currentIndexChanged.connect(
            lambda idx: self._diag_host.setText(self._diag_preset.itemData(idx) or "www.baidu.com")
        )
        self._diag_host = QLineEdit("www.baidu.com")
        self._diag_host.setPlaceholderText("测试目标主机")

        self._speed_preset = QComboBox()
        self._speed_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._speed_preset.setMinimumContentsLength(10)
        for label, url in diagnostics.SPEED_URL_PRESETS:
            self._speed_preset.addItem(label, url)
        self._speed_preset.setCurrentIndex(1)
        self._speed_preset.currentIndexChanged.connect(
            lambda idx: self._diag_speed_url.setText(self._speed_preset.itemData(idx) or "")
        )
        self._diag_speed_url = QLineEdit(diagnostics._DEFAULT_SPEED_URL)
        self._diag_speed_url.setPlaceholderText("测速文件 URL（留空则跳过测速）")

        diag_btn = QPushButton("开始全项测试")
        diag_btn.setObjectName("Primary")
        diag_btn.clicked.connect(self._run_diagnostics)

        dhost.addWidget(QLabel("节点："))
        dhost.addWidget(self._diag_preset)
        dhost.addWidget(self._diag_host, 1)
        dhost.addWidget(diag_btn)
        dgl.addLayout(dhost)

        dspeed = QHBoxLayout()
        dspeed.setSpacing(8)
        dspeed.addWidget(QLabel("测速源："))
        dspeed.addWidget(self._speed_preset)
        dspeed.addWidget(self._diag_speed_url, 1)
        dgl.addLayout(dspeed)

        diag_pills = QHBoxLayout()
        diag_pills.setSpacing(8)
        self._diag_rtt_pill = StatusPill("延迟：未测", "neutral")
        self._diag_jitter_pill = StatusPill("抖动：未测", "neutral")
        self._diag_loss_pill = StatusPill("丢包：未测", "neutral")
        self._diag_mtu_pill = StatusPill("MTU：未测", "neutral")
        for p in (self._diag_rtt_pill, self._diag_jitter_pill, self._diag_loss_pill, self._diag_mtu_pill):
            diag_pills.addWidget(p)
        diag_pills.addStretch(1)
        dgl.addLayout(diag_pills)

        self._diag_out = QTextEdit()
        self._diag_out.setReadOnly(True)
        self._diag_out.setObjectName("Mono")
        self._diag_out.setMinimumHeight(110)
        self._diag_out.setMaximumHeight(160)
        dgl.addWidget(self._diag_out)
        lay.addWidget(diag_box)

        port_box = SectionCard(
            "本机 TCP / UDP 端口监听（只读）",
            "排查端口占用、确认游戏或聚合代理监听状态；支持协议筛选与关键字快速过滤。",
        )
        pl = port_box.body_layout()
        port_bar = QHBoxLayout()
        port_bar.setSpacing(8)
        self._port_proto = QComboBox()
        self._port_proto.addItems(["全部", "TCP", "UDP"])
        self._port_proto.currentTextChanged.connect(lambda _t: self._apply_port_filter())
        self._port_filter = QLineEdit()
        self._port_filter.setPlaceholderText("按端口、IP、PID 或进程名过滤…")
        self._port_filter.textChanged.connect(lambda _t: self._schedule_port_filter())
        self._port_refresh = QPushButton("刷新端口列表")
        self._port_refresh.setObjectName("Primary")
        self._port_refresh.clicked.connect(self._refresh_ports)
        port_bar.addWidget(self._port_proto)
        port_bar.addWidget(self._port_filter, 1)
        port_bar.addWidget(self._port_refresh)
        pl.addLayout(port_bar)

        self._port_table = QTableWidget(0, 4)
        self._port_table.setHorizontalHeaderLabels(["协议", "本地地址", "PID", "进程名"])
        hdr = self._port_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._port_table.setMinimumHeight(220)
        self._port_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._port_table.setAlternatingRowColors(True)
        pl.addWidget(self._port_table)

        self._port_status = QLabel("点击「刷新端口列表」读取当前活动端口。")
        self._port_status.setObjectName("SubTitle")
        self._port_status.setWordWrap(True)
        pl.addWidget(self._port_status)
        lay.addWidget(port_box)
