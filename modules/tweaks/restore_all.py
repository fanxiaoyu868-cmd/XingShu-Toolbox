"""One-click restore for every tweak category managed by the toolbox.

覆盖所有具备恢复能力的模块，每类均复用各自 apply 时写下的同一份备份：

1. 注册表优化（28 项）          6. 系统安全（VBS / Windows 更新暂停）
2. 前台窗口调度                   7. 启动项（重新启用被本工具禁用的项）
3. 服务组（全部分组，含 v1.2.36「游戏机推荐精简」）  8. 网络栈（TCP/AFD/NDIS 等 7 项 + Hosts + QoS + DNS）
4. 内存优化                     9. v1.2.2 五卡页（音频/外设/桌面/隐私/计划任务）
5. NVIDIA（P-State + DRS + 型号快照）
10. 多网卡代理（HypoMux）：运行中则停止并还原系统代理；含崩溃残留备份恢复
11. 游戏会话（gamesession）：按会话记录回切电源/网络/网卡（游戏中跳过；ISS-034 口径）
    —— 网卡仅还原本会话 apply 过 adapter_opt 的那些卡（adapter_before）。

不在范围内（无应用记录，恢复即盲目改写，见返回消息中的说明）：
- 电源计划：未记录原始激活项（保留原提示；gamesession 的 power_before 除外，
  见步骤 11）；
- 网络适配器高级属性（全局）：无「一键」全量还原——gamesession 会话记录内的
  网卡由步骤 11 按卡还原；其余需在网络页单独恢复，避免覆盖用户自定义配置。
"""
from __future__ import annotations

from ..gpu import nvidia
from . import registry_tweaks, services, win32sched
from ...core.admin import NEED_ADMIN_MSG, is_admin
from ...core.log import get_logger
from ...core.result import Result
from ...core.tweaks_kit import _load_backup

logger = get_logger()

#: 过渡期兜底用的消息关键词——**只在上游没给 `noop` 字段时才用**（见 :func:`_noop`）。
_NOOP_HINTS = ("无需恢复", "没有找到", "未找到", "尚未应用", "未安装", "无需还原")
#: 真失败关键词：消息里含这些时不得被当成「无需恢复」。
_FAIL_HINTS = ("失败", "错误", "拒绝", "超时", "denied", "error")


def _is_noop_msg(msg: str) -> bool:
    return any(h in msg for h in _NOOP_HINTS)


def _noop(r) -> bool:
    """「无需恢复」= 这次没动系统（没备份 / 没应用过），**不是**失败。

    字段优先（ISS-058）：返回值里有 `noop` 键就照它，**不看消息文本**。
    旧实现只匹配中文子串，于是"未找到 backup.json"这类真失败会被判成 noop ⇒
    一键恢复报"完成"而系统还改着。缺字段时仍退回匹配，但必须打 warning 点名，
    让"补字段"这件事可追、可被门禁收敛。
    """
    if not isinstance(r, dict):
        return False
    declared = r.get("noop")
    if declared is not None:
        return bool(declared)
    if r.get("ok"):
        return False
    msg = str(r.get("msg", ""))
    if not msg:
        return False
    if not _is_noop_msg(msg):
        return False
    if any(h.lower() in msg.lower() for h in _FAIL_HINTS):
        return False
    logger.warning("restore_all: 靠消息文本猜「无需恢复」，请给返回值补 noop 字段：%s",
                   msg[:80])
    return True


def summarize_results(results) -> dict:
    """把 ``[(name, result)]`` 汇总成结论。**纯函数，不碰系统**，便于单测钉住口径。

    口径：``failed = not ok and not noop``；noop 单独计数、不进 failed、也不算成功。
    抽出来的理由与 ISS-055 的 ``adl_state_text`` 一样——汇总本身是这段逻辑里
    唯一会决定"要不要骗用户"的部分，不该只能靠真跑一遍 :func:`restore_all` 才测得到。
    """
    failed = [name for name, r in results if not r.get("ok") and not _noop(r)]
    noop = [name for name, r in results if _noop(r)]
    done = [name for name, r in results if r.get("ok") and name not in noop]
    summary = "\n".join(f"{name}: {r.get('msg', '')}" for name, r in results)
    if noop:
        summary = f"（无需恢复：{'、'.join(noop)}）\n" + summary
    if failed:
        summary = f"（失败 {len(failed)} 项：{'、'.join(failed)}）\n" + summary
    return {"ok": not failed, "failed": failed, "noop": noop, "done": done,
            "msg": summary}


def _restore_defs(defs) -> dict:
    """恢复一个 TweakDef 列表，返回 {ok, msg}。

    真失败与「无需恢复」分开计数；判定统一走 :func:`_noop`（与汇总一致）。
    """
    ok_count = noop_count = fail_count = 0
    for tweak in defs:
        try:
            r = tweak.restore()
            if r.get("ok"):
                ok_count += 1
            elif _noop(r if isinstance(r, dict) else {"ok": False, "msg": str(r)}):
                noop_count += 1
            else:
                fail_count += 1
        except Exception:  # noqa: BLE001 - 单项失败不中断
            fail_count += 1
    if fail_count:
        return {"ok": False, "msg": f"恢复 {ok_count} 项成功，{fail_count} 项失败"}
    if noop_count:
        return {"ok": True, "msg": f"恢复 {ok_count} 项成功，{noop_count} 项无需恢复"}
    return {"ok": True, "msg": f"恢复 {ok_count} 项成功"}


def _restore_startup() -> dict:
    """重新启用所有被本工具禁用的启动项（注册表 Run + 启动文件夹）。"""
    from . import startup

    r = startup.list_startup()
    disabled = [it["key"] for it in r.get("items", []) if not it.get("enabled")]
    ok_count = fail_count = 0
    for key in disabled:
        try:
            rr = startup.set_enabled(key, True)
            ok_count += 1 if rr.get("ok") else 0
            fail_count += 0 if rr.get("ok") else 1
        except Exception:  # noqa: BLE001
            fail_count += 1
    return {"ok": fail_count == 0,
            "msg": f"重新启用 {ok_count} 项被禁用的启动项" + (f"，{fail_count} 项失败" if fail_count else "")}


def _restore_network_stack() -> dict:
    """还原网络栈优化：TCP/AFD/NDIS/FastOpen/等待延迟/Tcpip 窗口/netsh 全局 + Hosts + QoS + DNS。"""
    from ..network import hosts_opt, optimizer, qos_policy

    steps: list[tuple[str, bool]] = [
        ("TCP 低延迟", optimizer.tcp_tweak(False)),
        ("AFD 缓冲", optimizer.afd_tweak(False)),
        ("NDIS 开销", optimizer.ndis_tweak(False)),
        ("TCP Fast Open", optimizer.tcp_fastopen_tweak(False)),
        ("TcpTimedWaitDelay", optimizer.tcp_timed_wait_delay(False)),
        ("Tcpip 窗口", optimizer.tcp_windows_at_tcpip(False)),
    ]
    code, _ = optimizer.tcp_global_optimize(False)
    steps.append(("netsh 全局", code == 0))
    steps.append(("DNS", optimizer.restore_dns()))

    hr = hosts_opt.restore_hosts()
    steps.append(("Hosts", bool(hr.get("ok"))))
    qr = qos_policy.remove_game_qos()
    steps.append(("QoS 策略", bool(qr.get("ok"))))

    failed = [name for name, ok in steps if not ok]
    msg = "已还原 " + "、".join(name for name, ok in steps if ok)
    if failed:
        msg += f"；失败：{'、'.join(failed)}"
    return {"ok": not failed, "msg": msg or "无需恢复"}


def _restore_hypomux() -> dict:
    """停止多网卡代理（HypoMux）并还原系统代理设置。

    代理运行时系统代理被指向本地监听端口（有备份），属本工具对系统的修改，
    「一键恢复」必须一并还原，否则恢复后系统代理仍指向本工具的代理端口：

    * 代理运行中 → ``stop()``（内部还原系统代理并清理备份）；
    * 代理未运行但存在备份文件 → 上次会话崩溃/被强杀的残留，按备份还原（崩溃恢复）；
    * 两者皆无 → 从未使用过，无需恢复。
    """
    from ..network import hypomux

    try:
        proxy = hypomux.get_proxy()
        if proxy.status().get("running"):
            r = proxy.stop()
            return {"ok": bool(r.get("ok")),
                    "msg": r.get("msg", "已停止多网卡代理并还原系统代理")}
        # 未运行：检查是否有崩溃残留的备份（上次会话未正常退出，系统代理可能仍被占用）
        if hypomux.has_proxy_backup():
            ok = hypomux.restore_system_proxy()
            return {"ok": ok,
                    "msg": "已按残留备份还原系统代理（上次会话未正常退出）" if ok
                    else "按残留备份还原系统代理失败，请手动检查代理设置"}
        return {"ok": True, "msg": "多网卡代理未运行，无需恢复"}
    except Exception as exc:  # noqa: BLE001 - 单项失败不中断整体恢复
        return {"ok": False, "msg": f"还原多网卡代理失败：{exc}"}


def list_restore_items() -> list[dict]:
    """只读：枚举一键恢复将处理的类别（不执行任何写操作）。

    用于「恢复清单预览」（U2）：确认对话框前展示将影响的范围。
    """
    items: list[dict] = []

    def _add(name: str, present: bool, detail: str = "") -> None:
        items.append({"name": name, "present": present, "detail": detail})

    # 注册表
    try:
        n = len(registry_tweaks.REGISTRY_TWEAKS)
        _add("注册表优化", True, f"约 {n} 项可还原定义（按备份存在与否逐项执行）")
    except Exception:  # noqa: BLE001
        _add("注册表优化", False, "模块加载失败")

    _add("前台窗口调度", True, "前台优先等调度设置")

    for name in services.SERVICE_GROUPS:
        try:
            _add(f"服务组·{name}", True, services.SERVICE_GROUPS[name].get("desc", ""))
        except Exception:  # noqa: BLE001
            _add(f"服务组·{name}", False, "加载失败")
    _add("单项服务", True, "完整列表/常见服务中的单项备份")

    try:
        from . import memory

        _add("内存优化", True, "内存档位 + 附加池/SvcHost 项")
    except Exception:  # noqa: BLE001
        _add("内存优化", False, "加载失败")

    from ..network import hypomux

    proxy_hot = False
    try:
        proxy_hot = bool(hypomux.get_proxy().status().get("running") or hypomux.has_proxy_backup())
    except Exception as exc:
        logger.warning("restore_all 探测多网卡代理状态失败: %s", exc)
    _add("多网卡代理", proxy_hot, "运行中或存在备份时会停止/还原系统代理")
    _add("网络优化", True, "TCP/AFD/NDIS 等 + Hosts + QoS + DNS")

    try:
        _add("NVIDIA", True, "P-State / DRS 锁 / 注册表 P0 / 遥测")
    except Exception:  # noqa: BLE001
        _add("NVIDIA", False, "加载失败")

    # 电源计划：present 取决于**是否真有全局原值记录**（ISS-063），不再写死 False。
    try:
        from ..power import powercfg as _pc

        _pc_present = bool(_pc.has_active_record())
        _add("电源计划", _pc_present,
             "已记录改动前激活方案，可切回" if _pc_present
             else "无原始激活记录（本工具未记录过），需手动切回")
    except Exception as exc:  # noqa: BLE001 - 读不到就如实报"无记录"，不冒充有能力
        logger.warning("读取电源计划原值记录失败，按无记录处理: %s", exc)
        _add("电源计划", False, "无原始激活记录（读取失败）")

    try:
        from ..gamesession import engine as gs

        n_sess = len(gs.list_session_exes())
        _add("游戏会话", n_sess > 0,
             f"{n_sess} 条会话将按记录回切电源/网络/网卡（游戏中跳过）" if n_sess
             else "无 gamesession 会话记录，无需回切")
    except Exception:  # noqa: BLE001
        _add("游戏会话", False, "加载失败")
    return items


def _restore_sched_msi(bak: dict) -> dict:
    """还原已备份的 PCI 设备 MSI 中断与优先级配置。"""
    from ..sched import msi_mode

    return msi_mode.restore_msi_backups(bak.get("sched_msi_mode"))


def restore_all() -> dict:
    """Restore every tweak category to its first-backup state.

    Returns a summary with success/failure counts and per-category messages.
    """
    # 多数恢复项写 HKLM；非管理员时直接预检提示，避免"恢复 0 项成功，N 项失败"
    # 的满屏失败噪音（此前无预检，非管理员必得错误结论）。
    # 例外：系统代理还原走 HKCU **不需要管理员**——先单独执行这一项，
    # 否则"非管理员 + 上次崩溃"的用户既不能整包恢复、也无处自助还原代理（会断网）。
    if not is_admin():
        details: list[tuple[str, dict]] = []
        try:
            details.append(("多网卡代理", _restore_hypomux()))
        except Exception as exc:  # noqa: BLE001 - 单项失败不影响结论
            details.append(("多网卡代理", {"ok": False, "msg": str(exc)}))
        return {
            "ok": False,
            "msg": f"{NEED_ADMIN_MSG}（已先行尝试还原系统代理，其余项需管理员）",
            "details": details,
        }

    results: list[tuple[str, dict]] = []

    # 0. gamesession 会话回切（ISS-022/034）：power_before/network_before 属本工具
    # 改动，一键恢复应回收；与退出清理同口径 only_if_game_not_running=True，
    # 游戏仍在跑则跳过该会话、不打断优化。放在网络栈整体还原之前，先消费会话记录。
    try:
        from ..gamesession import engine as gs

        results.append(("游戏会话", gs.restore_all_sessions(only_if_game_not_running=True)))
    except Exception as exc:  # noqa: BLE001 - 单项失败不中断整体恢复
        results.append(("游戏会话", {"ok": False, "msg": f"回切游戏会话失败：{exc}"}))

    # 1. Registry tweaks（28 项；ok 按 fail_count 判定，不再硬编码）
    results.append(("注册表优化", _restore_defs(registry_tweaks.REGISTRY_TWEAKS)))

    # 2. Win32 scheduler
    try:
        results.append(("前台窗口调度", win32sched.restore()))
    except Exception as exc:  # noqa: BLE001
        results.append(("前台窗口调度", {"ok": False, "msg": str(exc)}))

    # 3. Service groups
    svc_ok = svc_fail = 0
    for name in services.SERVICE_GROUPS:
        try:
            r = services.restore_group(name)
            svc_ok += 1 if r.get("ok") else 0
            svc_fail += 0 if r.get("ok") else 1
        except Exception:  # noqa: BLE001
            svc_fail += 1
    results.append(("服务组", {"ok": svc_fail == 0,
                               "msg": f"恢复 {svc_ok} 组成功，{svc_fail} 组失败"}))
    # 3b. 单项服务（完整列表/常见服务里改过、不在分组内的）
    try:
        results.append(("单项服务", services.restore_all_individuals()))
    except Exception as exc:  # noqa: BLE001
        results.append(("单项服务", {"ok": False, "msg": str(exc)}))

    # 4. 内存优化（主优化；无备份=未应用过，无需恢复）
    try:
        from . import memory

        results.append(("内存优化", memory.restore()))
    except Exception as exc:  # noqa: BLE001
        results.append(("内存优化", {"ok": False, "msg": str(exc)}))

    # 4b. 附加内存优化：内核内存池上限 / SvcHost 拆分阈值。
    # memory.restore() 只还原主优化，这两项有各自独立的备份与还原入口，
    # 漏调会导致「一键恢复」之后系统仍残留这两处修改。
    # 两者都实现了「无备份则不触碰注册表」的保护，未应用过时调用是安全的。
    try:
        from . import memory as _mem_extra

        results.append(("内核内存池上限", _mem_extra.restore_pool_limits()))
        results.append(("SvcHost 拆分阈值", _mem_extra.set_svc_split(False)))
    except Exception as exc:  # noqa: BLE001
        results.append(("附加内存优化", {"ok": False, "msg": str(exc)}))

    # 5. v1.2.2 五卡页（音频 / 外设 / 桌面 / 隐私 / 计划任务，共 62 项）
    from ..audio import engine as audio_engine
    from ..desktop import engine as desktop_engine
    from ..peripheral import engine as peripheral_engine
    from ..privacy import engine as privacy_engine
    from ..tasks import engine as tasks_engine

    results.append(("音频优化", _restore_defs(audio_engine.TWEAKS)))
    results.append(("外设调优", _restore_defs(peripheral_engine.TWEAKS)))
    results.append(("桌面体验", _restore_defs(desktop_engine.TWEAKS)))
    results.append(("隐私保护", _restore_defs(privacy_engine.TWEAKS)))
    results.append(("计划任务", _restore_defs(tasks_engine.TWEAKS)))

    # 6. 系统安全（VBS / Windows 更新暂停）
    try:
        from ..system import vbs, windows_update

        # VBS：仅在有本工具备份时才恢复——vbs.restore() 在**无备份**时会默认
        # 启用 VBS + 内存完整性（那是「VBS 关闭页」的保守兜底），但塞进一键
        # 恢复会在用户从未用本工具关闭过 VBS 时擅自开启系统安全功能，违背
        # 「一键恢复只还原本工具改动」的语义。无备份一律不擅动系统。
        if vbs.status().get("backup_available"):
            results.append(("VBS", vbs.restore()))
        else:
            results.append(("VBS", {"ok": True, "noop": True,
                                    "msg": "VBS 无需恢复（本工具未关闭过 VBS，未改动系统设置）"}))
        # ISS-058：原先这里 `if _noop(wr): wr = {"ok": True, ...}` 是**用字符串匹配生产
        # 成功**——windows_update 自己声明 noop，我们只透传，不改写。
        results.append(("Windows 更新", windows_update.restore_original()))
    except Exception as exc:  # noqa: BLE001
        results.append(("系统安全", {"ok": False, "msg": str(exc)}))

    # 7. 启动项
    try:
        results.append(("启动项", _restore_startup()))
    except Exception as exc:  # noqa: BLE001
        results.append(("启动项", {"ok": False, "msg": str(exc)}))

    # 8. 多网卡代理（HypoMux）：运行中则停止并还原系统代理（含崩溃残留备份恢复）。
    # 放在网络栈还原之前：先把系统代理恢复为用户原值，再还原其余网络优化。
    results.append(("多网卡代理", _restore_hypomux()))

    # 9. 网络栈 + Hosts + QoS
    try:
        results.append(("网络优化", _restore_network_stack()))
    except Exception as exc:  # noqa: BLE001
        results.append(("网络优化", {"ok": False, "msg": str(exc)}))

    # 10. NVIDIA（P-State + DRS 锁 + 注册表 P0 + 遥测 + 型号快照）
    try:
        nv_subs = []
        nv_ok = True
        if nvidia.has_nvidia_gpu():
            pstate = nvidia.enable_pstate()
            nv_ok = nv_ok and bool(pstate.get("ok", False))
            nv_subs.append(f"P-State: {pstate.get('msg')}")
        if getattr(nvidia, "_DRS_DIR", None) and nvidia._DRS_DIR.exists():
            lock = nvidia.set_drs_readonly(False)
            nv_ok = nv_ok and bool(lock.get("ok", False))
            nv_subs.append(f"DRS 锁: {lock.get('msg')}")
        bak = _load_backup()
        if bak.get("gpu_reg_p0"):
            p0 = nvidia.restore_registry_p0_lock()
            nv_ok = nv_ok and bool(p0.get("ok", False))
            nv_subs.append(f"注册表 P0: {p0.get('msg')}")
        if bak.get("gpu_nv_telem"):
            tm = nvidia.restore_nv_telemetry()
            nv_ok = nv_ok and bool(tm.get("ok", False))
            nv_subs.append(f"NV 遥测: {tm.get('msg')}")
        if nv_subs:
            results.append(("NVIDIA", Result(ok=nv_ok, msg="; ".join(nv_subs)).as_dict()))
        else:
            results.append(("NVIDIA", Result(ok=True, noop=True, msg="未检测到 NVIDIA 优化或备份").as_dict()))
    except Exception as exc:  # noqa: BLE001
        results.append(("NVIDIA", {"ok": False, "msg": str(exc)}))

    # 10b. PCI 设备 MSI 中断（写入 tweaks_backup.json 的 sched_msi_mode 命名空间）
    try:
        results.append(("PCI 设备 MSI 中断", _restore_sched_msi(_load_backup())))
    except Exception as exc:  # noqa: BLE001
        results.append(("PCI 设备 MSI 中断", Result(ok=False, msg=str(exc)).as_dict()))

    # 11. 电源计划：B1 / ISS-063 —— 改激活方案的调用点已统一在写之前落一份
    # "本工具第一次改动前"的全局快照（`powercfg.record_active_before`），
    # 所以这里不再是"没记录、请手动切回"的硬编码 noop。
    # 仍要走 noop 的情形只剩"确实没记到"（例如老版本时期改的、或当时 /LIST 解析为空）。
    try:
        from ..power import powercfg as _pc

        results.append(("电源计划", _pc.restore_recorded_active()))
    except Exception as exc:  # noqa: BLE001 - 恢复器本身炸了要如实报失败，不能折成 noop
        logger.warning("电源计划恢复异常: %s", exc)
        results.append(("电源计划", {"ok": False, "msg": f"恢复异常：{exc}"}))

    # 12. 不在恢复范围：无应用记录，避免盲目改写用户配置。
    results.append(("网络适配器", {"ok": True, "noop": True,
                                   "msg": "适配器高级属性：gamesession 会话内网卡已随「游戏会话」按卡还原；"
                                          "其余无全局应用记录，可在网络页单独恢复"}))

    s = summarize_results(results)
    failed, noop = s["failed"], s["noop"]
    # T91：变更审计埋点（尽力而为）
    try:
        from ..audit.engine import log_change

        log_change("restore_all", "restore_all", f"failed={len(failed)} noop={len(noop)}",
                   s["ok"])
    except Exception as exc:
        logger.warning("restore_all 审计记录失败: %s", exc)
    return {
        "ok": s["ok"],
        "msg": f"一键恢复完成，失败 {len(failed)} 项\n{s['msg']}",
        "details": results,
    }


def restore_store(store_key: str) -> dict:
    """按备份存储键执行单模块精准还原（供「我的改动」回滚中心调用）。

    与 :func:`restore_all` 复用同一批底层还原函数；非管理员直接拒写，
    未知或不支持单模块还原的键返回失败，且成功/失败均落审计。
    """
    key = (store_key or "").strip()
    if not is_admin():
        return Result(ok=False, msg=NEED_ADMIN_MSG).as_dict()

    try:
        if key == "tweaks":
            from ..audio import engine as audio_engine
            from ..desktop import engine as desktop_engine
            from ..privacy import engine as privacy_engine

            sub = [
                ("注册表优化", _restore_defs(registry_tweaks.REGISTRY_TWEAKS)),
                ("前台窗口调度", win32sched.restore()),
                ("音频优化", _restore_defs(audio_engine.TWEAKS)),
                ("桌面体验", _restore_defs(desktop_engine.TWEAKS)),
                ("隐私保护", _restore_defs(privacy_engine.TWEAKS)),
            ]
            bak = _load_backup()
            if bak.get("gpu_reg_p0"):
                sub.append(("NVIDIA 注册表 P0", nvidia.restore_registry_p0_lock()))
            if bak.get("gpu_nv_telem"):
                sub.append(("NVIDIA 遥测", nvidia.restore_nv_telemetry()))
            if bak.get("sched_msi_mode"):
                sub.append(("PCI 设备 MSI 中断", _restore_sched_msi(bak)))
            s = summarize_results(sub)
            res = Result(ok=bool(s["ok"]), msg=str(s["msg"])).as_dict()
        elif key == "services":
            svc_ok = svc_fail = 0
            for name in services.SERVICE_GROUPS:
                try:
                    r = services.restore_group(name)
                    svc_ok += 1 if r.get("ok") else 0
                    svc_fail += 0 if r.get("ok") else 1
                except Exception as exc:  # noqa: BLE001 - 单组失败继续其余组
                    logger.warning("单模块还原服务组 %s 异常：%s", name, exc)
                    svc_fail += 1
            ind = services.restore_all_individuals()
            ok = svc_fail == 0 and bool(ind.get("ok"))
            msg = f"服务组恢复 {svc_ok} 组成功 / {svc_fail} 组失败；单项服务：{ind.get('msg', '')}"
            res = Result(ok=ok, msg=msg).as_dict()
        elif key == "memory":
            from . import memory

            res = memory.restore()
        elif key == "memory_extra":
            from . import memory as _mem_extra

            r1 = _mem_extra.restore_pool_limits()
            r2 = _mem_extra.set_svc_split(False)
            s = summarize_results([("内核内存池上限", r1), ("SvcHost 拆分阈值", r2)])
            res = Result(ok=bool(s["ok"]), msg=str(s["msg"])).as_dict()
        elif key == "power_unlock":
            from ..power import unlock as _power_unlock

            res = _power_unlock.restore_all()
        elif key == "network_opt":
            res = _restore_network_stack()
        elif key == "vbs":
            from ..system import vbs

            if vbs.status().get("backup_available"):
                res = vbs.restore()
            else:
                res = Result(ok=True, noop=True, msg="VBS 无需恢复（无本工具备份）").as_dict()
        elif key == "tasks":
            from ..tasks import engine as tasks_engine

            res = _restore_defs(tasks_engine.TWEAKS)
        elif key == "peripheral_spi":
            from ..peripheral import engine as peripheral_engine

            res = _restore_defs(peripheral_engine.TWEAKS)
        else:
            return Result(ok=False, msg=f"不支持单模块还原的存储键：{key}").as_dict()
    except Exception as exc:  # noqa: BLE001 - 兜底上报，不静默吞错
        logger.warning("单模块还原 %s 异常：%s: %s", key, type(exc).__name__, exc)
        res = Result(ok=False, msg=f"还原失败（{type(exc).__name__}）").as_dict()

    try:
        from ..audit.engine import log_change

        log_change("restore_store", key, str(res.get("msg", ""))[:120], bool(res.get("ok")))
    except Exception as exc:  # noqa: BLE001 - 审计失败不遮蔽还原结论
        logger.warning("restore_store 审计记录失败: %s", exc)
    return res
