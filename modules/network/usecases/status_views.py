r"""网络页**状态视图**用例层：HypoMux 状态、端口列表行、诊断多行文本（无 Qt）。

三期第三步"壳卡拆分"第六刀（network 页第一族）。抽的都是"读引擎结果 → 拼给
用户看的行"，此前内联在 ``NetworkPanel`` 的 ``on_done`` 闭包里。

刻意**不抽**的东西（YAGNI，别扩）：QoS 应用/移除、HypoMux 启停、一键加速的
状态行都是 ``r.get("msg", "完成")`` 一行薄透传——抽出来只是把一行 ``get`` 挪个
位置，凑不出任何规则，那是伪用例。

边界：不 import PySide6 / core.ui；不 import 本模块引擎（输入是引擎返回的 dict）。
"""
from __future__ import annotations

#: 端口表为空时的占位文案（明确提示无监听端口，而非空白表格）。
PORT_EMPTY_PLACEHOLDER = "（暂无监听端口）"

#: 端口表空态占位的前景色（面板用；放在这里与文案同源，改一处不至于色文脱节）。
PORT_EMPTY_COLOR = "#6b6f7c"


def hypomux_status_text(st: dict, has_backup: bool) -> str:
    """HypoMux 状态三分支：运行中 / 未运行但有备份（上次异常退出）/ 未运行。"""
    if st.get("running"):
        nics = ", ".join(n["name"] for n in st.get("nics") or [])
        return f"运行中（监听 {st['listening']}），参与网卡：{nics}"
    if has_backup:
        return ("未运行，但检测到系统代理备份文件（上次会话可能异常退出）。"
                "点「停止并恢复代理」可还原原值。")
    return "未运行。"


def port_rows(r: dict) -> list[tuple[str, dict]]:
    """端口列表行：TCP 在前 UDP 在后，每行带协议标签（表格单元格由面板填）。"""
    rows: list[tuple[str, dict]] = [("TCP", e) for e in r.get("tcp") or []]
    rows += [("UDP", e) for e in r.get("udp") or []]
    return rows


def diagnostics_lines(r: dict) -> list[str]:
    """诊断结果 → 多行文本（ping 两行 / 失败一行、MTU、测速可选）。

    ping 成功时才展示最小/平均/最大与抖动丢包；失败给一行引擎消息——
    绝不用「0 ms」冒充测不出来的东西。
    """
    lines: list[str] = []
    ping = r.get("ping") or {}
    if ping.get("ok"):
        lines.append(
            f"延迟：最小 {ping['rtt_min']} / 平均 {ping['rtt_avg']} / "
            f"最大 {ping['rtt_max']} ms"
        )
        lines.append(
            f"抖动：{ping['jitter']} ms    丢包：{ping['loss']}%"
            f"    （样本 {ping.get('samples')}）"
        )
    else:
        lines.append(f"Ping：{ping.get('msg', '失败')}")
    mtu = r.get("mtu") or {}
    lines.append(f"MTU：{mtu.get('msg', '未知')}")
    sp = r.get("speed")
    if sp:
        lines.append(f"测速：{sp.get('msg', '未知')}")
    return lines


def dns_status_text(dns_info: dict | None, adapter: str) -> str:
    """格式化指定网卡当前 DNS 状态文本。"""
    if not adapter or adapter.startswith("（"):
        return "尚未选择有效网络适配器。"
    if dns_info is None:
        return f"当前网卡「{adapter}」：暂无法读取当前 DNS。"
    servers = dns_info.get("servers") or []
    mode = "自动获取 (DHCP)" if dns_info.get("dhcp") else "手动静态 DNS"
    addr = " / ".join(servers) if servers else "未配置"
    return f"当前网卡「{adapter}」· {mode}：{addr}"


def filter_port_rows(
    rows: list[tuple[str, dict]],
    proto_filter: str = "全部",
    query: str = "",
) -> list[tuple[str, dict]]:
    """按协议与关键字（端口/IP/进程名/PID）筛选端口监听列表。"""
    p_want = (proto_filter or "全部").upper()
    q = (query or "").strip().lower()
    out: list[tuple[str, dict]] = []
    for proto, entry in rows:
        if p_want in ("TCP", "UDP") and proto.upper() != p_want:
            continue
        if q:
            hay = " ".join(
                str(entry.get(k, "")) for k in ("local", "pid", "name")
            ).lower()
            if q not in hay:
                continue
        out.append((proto, entry))
    return out


def network_stack_summary(probe: dict) -> tuple[str, str]:
    """根据 ``probe_network_stack()`` 返回顶部状态胶囊文案与 tone。"""
    active = int(probe.get("active") or 0)
    total = int(probe.get("total") or 7)
    if active == total and total > 0:
        return f"协议栈 {active}/{total} 已优化", "ok"
    if active > 0:
        return f"协议栈 {active}/{total} 生效中", "accent"
    return f"协议栈 {active}/{total}（默认）", "neutral"
