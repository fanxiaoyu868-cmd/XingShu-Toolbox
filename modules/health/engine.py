"""系统健康只读探测引擎（T107）。

公开 API：

* :func:`summarize` — 汇总四项探测，返回
  ``{"items": [{"key","label","value","ok","hint"}, ...], "score": float | None}``

探测项：

* ``gpu_driver``     — NVIDIA 驱动版本（nvidia-smi → 注册表兜底）；非 N 卡 = unknown
* ``restore_points`` — 最近系统还原点（PowerShell Get-ComputerRestorePoint）
* ``windows_update`` — 待重启更新 / 上次安装补丁（注册表 + Get-HotFix 只读）
* ``vbs``            — 复用 :func:`modules.system.vbs.status`（不复制实现）
* ``disk_smart``     — 磁盘 SMART 健康（PowerShell Get-PhysicalDisk 只读）；失败 = unavailable

探测纪律（强制）：

* **绝不写系统**：注册表 / 文件 / 服务 / 计划任务一律只读。
* 任一探测失败**不得抛出**——返回 ``ok=False`` + ``hint`` 说明原因。
* 子进程统一走 ``core/subproc`` 的 ``CMD_ENCODING``/``CMD_ERRORS``（无弹窗 + 编码自适应）。
"""
from __future__ import annotations

import contextlib
import json
import subprocess
import time
import winreg

from ...core.log import get_logger
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

logger = get_logger()

#: 探测子进程超时（秒）。还原点枚举偶发偏慢，给到 30s。
_PROBE_TIMEOUT_S = 30


def _item(key: str, label: str, value: str, ok: bool, hint: str = "") -> dict:
    """统一探测条目结构：``{key,label,value,ok,hint}``。"""
    return {"key": key, "label": label, "value": value, "ok": ok, "hint": hint}


def _ms_date_text(v: object) -> str:
    """PowerShell 的 MS JSON 日期 `/Date(1751904000000)/` → `YYYY-MM-DD`（本地时区）。

    读不到形状就返回空串，让调用方去说"日期未知" —— **宁可承认读不出，也不猜**。
    另一条 `DateTime` 字段是随系统语言变的中文串（本机是 `2025年7月8日 0:00:00`），
    换台英文系统就另一个形状，所以不拿它当判据。
    """
    s = str(v or "").strip()
    if not s.startswith("/Date(") or not s.endswith(")/"):
        return ""
    body = s[len("/Date("):-2]
    # 允许带时区偏移：1751904000000+0800
    for cut in ("+", "-"):
        if cut in body[1:]:          # 首位可能是负号，从第二位开始找偏移分隔
            head = body[:body.index(cut, 1)]
            if head.lstrip("-").isdigit():
                body = head
                break
    if not body.lstrip("-").isdigit():
        return ""
    try:
        return time.strftime("%Y-%m-%d", time.localtime(int(body) / 1000))
    except (OverflowError, OSError, ValueError):
        return ""


def _hotfix_text(data: object) -> str:
    """``Get-HotFix | ConvertTo-Json`` 的结果 → 给用户看的一行；解析不出给 ``—``。

    ⚠ 本机实测（2026-10-09）真实形状是
    ``{"HotFixID":"KB5062552","InstalledOn":{"value":"/Date(1751904000000)/",
    "DateTime":"2025年7月8日 0:00:00"}}`` —— `InstalledOn` 是 **CIM 包装对象**，
    里面还套一层 MS JSON 日期。旧代码直接 `str(...)[:10]`，
    于是界面出现过 `上次安装：KB5062552（{'value': ）`。
    拆成纯函数是为了能在不碰 PowerShell 的情况下把这条真实形状钉住。
    """
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        return "—"
    hid = str(data.get("HotFixID") or "").strip()
    if not hid:
        return "—"
    ion = data.get("InstalledOn")
    if isinstance(ion, dict):
        ion = ion.get("value")
    text = str(ion or "").strip()
    head = text[:10]
    if head[4:5] == "-" and head[7:8] == "-" and head[:4].isdigit():
        date = head                                  # ISO：2025-07-08T...
    else:
        date = _ms_date_text(text)                   # /Date(ms)/
    return f"{hid}（{date or '日期未知'}）"


def _run_ps(script: str) -> tuple[bool, str]:
    """执行一段只读 PowerShell，返回 (成功, 输出)。失败不抛。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=_PROBE_TIMEOUT_S, check=False,
        )
        out = (r.stdout or "").strip()
        if r.returncode != 0 and not out:
            return False, (r.stderr or "").strip()
        return True, out
    except Exception as exc:  # noqa: BLE001 — 探测失败不得向上抛
        return False, str(exc)


# ---------------------------------------------------------------------------
# 各项探测
# ---------------------------------------------------------------------------

def _probe_gpu_driver() -> dict:
    """NVIDIA 驱动版本：nvidia-smi 优先，注册表兜底；非 N 卡 = unknown。"""
    label = "显卡驱动"
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True, text=True,
            encoding=CMD_ENCODING, errors=CMD_ERRORS,
            timeout=_PROBE_TIMEOUT_S, check=False,
        )
        ver = (r.stdout or "").strip().splitlines()
        if r.returncode == 0 and ver and ver[0].strip():
            return _item("gpu_driver", label, ver[0].strip(), True, "NVIDIA 驱动版本")
    except Exception as exc:  # noqa: BLE001 - 尽力而为：PowerShell 查不到就走下面的注册表兜底
        logger.debug("nvidia-smi driver probe failed: %s", exc)

    # 注册表兜底：显示类适配器 0000 的 DriverVersion（只读）
    try:
        import winreg

        path = (
            r"SYSTEM\CurrentControlSet\Control\Class"
            r"\{4d36e968-e325-11ce-bfc1-08002be10318}\0000"
        )
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            val, _ = winreg.QueryValueEx(k, "DriverVersion")
        if val:
            return _item("gpu_driver", label, str(val), True, "注册表读取")
    except Exception as exc:  # noqa: BLE001 - 尽力而为：两条只读探测都失败时如实返回 unknown，不猜驱动版本
        logger.debug("registry gpu driver probe failed: %s", exc)

    return _item(
        "gpu_driver", label, "unknown", True,
        "非 NVIDIA 显卡或驱动信息不可读",
    )


def _probe_restore_points() -> dict:
    """最近系统还原点：PowerShell Get-ComputerRestorePoint；失败 = unavailable。"""
    label = "系统还原点"
    ok, out = _run_ps(
        "Get-ComputerRestorePoint -ErrorAction Stop | "
        "Select-Object -First 5 SequenceNumber,Description,CreationTime | "
        "ConvertTo-Json -Compress"
    )
    if not ok or not out:
        return _item("restore_points", label, "unavailable", False,
                     "无法枚举还原点（系统保护未开启或命令不可用）")
    try:
        data = json.loads(out)
    except ValueError:
        return _item("restore_points", label, "unavailable", False,
                     "还原点输出无法解析")
    if isinstance(data, dict):  # 单条时 ConvertTo-Json 不包数组
        data = [data]
    if not isinstance(data, list) or not data:
        return _item("restore_points", label, "0 个", True, "暂无还原点")
    latest = data[0] if isinstance(data[0], dict) else {}
    desc = str(latest.get("Description", "") or "")
    when = str(latest.get("CreationTime", "") or "")
    return _item(
        "restore_points", label,
        f"最近 {len(data)} 个（最新：{desc or '—'} {when[:19]}）",
        True,
    )


def _probe_windows_update() -> dict:
    """待重启更新 / 上次安装补丁：注册表 + Get-HotFix 只读；失败 = unavailable。"""
    label = "Windows 更新"
    try:
        import winreg

        pending = False
        for path, name in (
            (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing",
             "RebootPending"),
            (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update",
             "RebootRequired"),
        ):
            with contextlib.suppress(OSError):
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
                    winreg.QueryValueEx(k, name)
                pending = True

        ok, out = _run_ps(
            "Get-HotFix -ErrorAction Stop | "
            "Sort-Object InstalledOn -Descending | "
            "Select-Object -First 1 HotFixID,InstalledOn | "
            "ConvertTo-Json -Compress"
        )
        last = "—"
        if ok and out:
            with contextlib.suppress(ValueError):
                last = _hotfix_text(json.loads(out))

        state = "有更新待重启" if pending else "无需重启"
        return _item(
            "windows_update", label,
            f"{state}；上次安装：{last}",
            not pending,
            "有待重启更新时建议尽快重启完成安装" if pending else "",
        )
    except Exception as exc:  # noqa: BLE001
        return _item("windows_update", label, "unavailable", False,
                     f"查询失败：{exc}")


def _probe_vbs() -> dict:
    """VBS 状态：复用 modules.system.vbs.status()，不复制实现。"""
    label = "VBS / 内存完整性"
    try:
        from ..system import vbs

        st = vbs.status()
        text = st.get("status_text", "无法读取")
        services = st.get("services") or []
        if services:
            text = f"{text}（{'，'.join(services[:3])}）"
        return _item("vbs", label, text, bool(st.get("ok")),
                     "" if st.get("ok") else "VBS 状态读取失败")
    except Exception as exc:  # noqa: BLE001
        return _item("vbs", label, "unavailable", False, f"探测失败：{exc}")


def _fmt_size(n) -> str:
    """字节数 → 可读容量；失败返回空串。"""
    try:
        b = int(n)
    except (TypeError, ValueError):
        return ""
    if b <= 0:
        return ""
    tb = b / (1024 ** 4)
    if tb >= 1:
        return f"{tb:.1f}TB"
    gb = b / (1024 ** 3)
    return f"{gb:.0f}GB"


def _probe_pagefile() -> dict:
    """页面文件 / 虚拟内存现状（B2 只读先行）。**绝不写注册表、绝不改页面文件**。

    数据源是实测选出来的，不是"看起来最正规"的那个（本机 v1.2.71+ 实测）：

    * ✅ `HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Memory Management`
      的 `PagingFiles`（REG_MULTI_SZ，type=7）—— 本机值 `["?:\\\\pagefile.sys"]`，
      `?:` 这种写法表示"由系统托管、放在系统盘"，**不是**占位符没展开。
    * ✅ `Win32_PageFileUsage`（真机有数：AllocatedBaseSize / CurrentUsage / PeakUsage，单位 MB）。
    * ❌ **不信** `Win32_PageFileSetting`：本机返回**空数组**；
      ❌ 也不信 `Win32_ComputerSystem.AutomaticManagementPageFile`：本机返回 **null**。
      拿这两个当判据会把"有 9.2GB 页面文件在用"报成"未配置页面文件"——
      一个看起来合理、实际是假事实的判断，比读不到更糟。
    * `GlobalMemoryStatusEx` 的 `ullTotalPageFile` 是**提交额度**（物理内存 + 页面文件），
      不是页面文件大小，措辞上不许写成"页面文件总量"。

    判定：读不到注册表 ⇒ unavailable/ok=False；`PagingFiles` 为空 ⇒ 页面文件被禁用，
    这在小内存玩大游戏时会直接崩，所以是**如实的 ok=False**，不是"没问题"。
    """
    from ...core.registry import probe_value

    label = "虚拟内存 / 页面文件"
    key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"
    status, paging = probe_value(winreg.HKEY_LOCAL_MACHINE, key, "PagingFiles")
    if status == "error":
        return _item("pagefile", label, "unavailable", False,
                     "读不到（需管理员，或该子键异常）")
    if status == "missing":
        return _item("pagefile", label, "未配置", False,
                     "注册表里没有 PagingFiles 值，通常等于页面文件被禁用")
    if not (isinstance(paging, list) and paging):
        return _item("pagefile", label, "已禁用", False,
                     "PagingFiles 为空 ⇒ 系统没有页面文件；内存吃紧时进程会直接崩溃")

    managed = any(str(p).strip().lower().startswith("?:") for p in paging)
    names = [str(p).split()[0] for p in paging if str(p).strip()]
    desc = "系统托管" if managed else "自定义"
    # 用量走 Win32_PageFileUsage；PowerShell 不可用时**只少一段后缀**，不影响主判定
    usage_txt = ""
    try:
        okc, text = _run_ps(
            "@(Get-CimInstance Win32_PageFileUsage | "
            "ForEach-Object {\"$($_.Name)|$($_.AllocatedBaseSize)|$($_.CurrentUsage)"
            "|$($_.PeakUsage)\"}) -join ';'"
        )
        if okc and text.strip() and text.strip().lower() != "null":
            parts = []
            for seg in text.strip().split(";"):
                cols = seg.split("|")
                if len(cols) != 4:
                    continue
                nm, alloc, cur, peak = (c.strip() for c in cols)
                try:
                    alloc_mb, cur_mb, peak_mb = int(alloc), int(cur), int(peak)
                except ValueError:
                    continue
                parts.append(
                    f"{nm.rsplit('\\\\', 1)[-1] or nm} 分配{_fmt_mb(alloc_mb)}"
                    f" 用{_fmt_mb(cur_mb)} 峰{_fmt_mb(peak_mb)}"
                )
            if parts:
                usage_txt = "；" + "，".join(parts)
    except Exception as exc:  # noqa: BLE001 — 用量只是补充信息，不阻断主判定
        logger.debug("读取页面文件用量失败（只影响后缀文本）: %s", exc)
    return _item("pagefile", label,
                 f"{desc}：{len(names)} 个条目{usage_txt}", True,
                 "改页面文件需重启才生效，本探测只读不写")


def _fmt_mb(n: int) -> str:
    """MB 数 → 可读容量（WMI 那几个字段单位就是 MB，别再当字节处理）。"""
    if n >= 1024:
        return f"{n / 1024:.1f}GB"
    return f"{n}MB"


def _probe_disk_smart() -> dict:
    """磁盘 SMART 健康：PowerShell Get-PhysicalDisk 只读；失败 = unavailable。

    T118：只读探测（HealthStatus / OperationalStatus），绝不写磁盘或存储栈。
    """
    label = "磁盘健康 (SMART)"
    ok, out = _run_ps(
        "Get-PhysicalDisk -ErrorAction Stop | "
        "Select-Object FriendlyName,HealthStatus,OperationalStatus,Size | "
        "ConvertTo-Json -Compress"
    )
    if not ok or not out:
        return _item("disk_smart", label, "unavailable", False,
                     "无法读取物理磁盘健康（Storage 模块不可用或权限不足）")
    try:
        data = json.loads(out)
    except ValueError:
        return _item("disk_smart", label, "unavailable", False,
                     "磁盘健康输出无法解析")
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not data:
        return _item("disk_smart", label, "unavailable", False,
                     "未发现物理磁盘")
    parts: list[str] = []
    all_healthy = True
    for d in data:
        if not isinstance(d, dict):
            continue
        name = str(d.get("FriendlyName", "") or "磁盘")
        health = str(d.get("HealthStatus", "") or "未知")
        op = str(d.get("OperationalStatus", "") or "")
        size = _fmt_size(d.get("Size"))
        seg = f"{name}:{health}"
        if size:
            seg += f" {size}"
        if op and op not in ("0", "OK", "ok"):
            seg += f"（{op}）"
        parts.append(seg)
        if health.lower() not in ("healthy", "健康"):
            all_healthy = False
    if not parts:
        return _item("disk_smart", label, "unavailable", False,
                     "磁盘健康条目为空")
    hint = "" if all_healthy else "存在非 Healthy 磁盘，请备份重要数据"
    return _item(
        "disk_smart", label,
        "；".join(parts[:4]),
        all_healthy,
        hint,
    )


# ---------------------------------------------------------------------------
# 只读指标快照（T112：ab_score 与 health 共用，ping/内存/GPU/CPU 只采一次）
# ---------------------------------------------------------------------------

def _read_mem() -> tuple[int | None, float | None]:
    """GlobalMemoryStatusEx 一次读出 (可用物理内存 MB, 可用%)；失败 (None, None)。"""
    import ctypes

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_uint32),
            ("dwMemoryLoad", ctypes.c_uint32),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None, None
        if stat.ullTotalPhys <= 0:
            return None, None
        mb = int(stat.ullAvailPhys // (1024 * 1024))
        pct = round(100.0 * stat.ullAvailPhys / stat.ullTotalPhys, 1)
        return mb, pct
    except Exception as exc:  # noqa: BLE001
        logger.debug("health read_mem failed: %s", exc)
        return None, None


def _read_ping_ms() -> tuple[int | None, str]:
    """一次 ICMP 延迟（ms）；失败 (None, 错误说明)。"""
    try:
        from ..dashboard.net_latency import DEFAULT_HOST, ping_latency

        r = ping_latency(DEFAULT_HOST)
        if r.get("ok"):
            ms = r.get("latency_ms")
            return (int(ms) if ms is not None else None), ""
        return None, f"延迟:{r.get('msg') or '失败'}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("health read_ping failed: %s", exc)
        return None, f"延迟异常:{exc}"


def _read_gpu_util() -> tuple[float | None, str]:
    """GPU 占用%（index=config gpu_monitor_index）；不可用 (None, 说明)。"""
    try:
        from ...core.config import get as get_cfg
        from ..gpu.gpu_monitor import query_gpu

        index = int(get_cfg("gpu_monitor_index", 0) or 0)
        g = query_gpu(index)
        if g.get("available"):
            util = g.get("util_pct")
            return (float(util) if util is not None else None), ""
        return None, "GPU:不可用"
    except Exception as exc:  # noqa: BLE001
        logger.debug("health read_gpu failed: %s", exc)
        return None, f"GPU异常:{exc}"


def _read_cpu_util() -> float | None:
    """当前 CPU 占用%；首拍/失败 None（不假 0）。"""
    try:
        from ..dashboard.system import get_cpu_usage

        return float(get_cpu_usage())
    except Exception as exc:  # noqa: BLE001
        logger.debug("health read_cpu failed: %s", exc)
        return None


def snapshot_readonly() -> dict:
    """T112 只读快照：ping / 可用内存 / GPU / CPU **各采一次**。

    供 ``ab_score``（经 ``effect_ab.capture_snapshot``）与 health/诊断共用——
    此前 effect_ab 与 diagnose 各自实现了一套 ping/内存/GPU 读法（字段名还不同），
    两处取值可能不一致。本函数是唯一采集入口；**绝不写系统**。

    返回::

        {"ok", "ping_ms", "avail_mb", "avail_pct",
         "gpu_util", "cpu_util", "errors": [...]}

    单项失败该字段为 ``None``（勿假 0），原因记入 ``errors``；
    ``ok=True`` 表示至少采到一项有效指标。耗时项（ICMP/NVML）由调用方走
    ``run_task`` 后台执行（与 ISS-030 同类约束）。
    """
    errors: list[str] = []
    ping_ms, ping_err = _read_ping_ms()
    if ping_err:
        errors.append(ping_err)
    avail_mb, avail_pct = _read_mem()
    if avail_mb is None:
        errors.append("内存:读取失败")
    gpu_util, gpu_err = _read_gpu_util()
    if gpu_err:
        errors.append(gpu_err)
    cpu_util = _read_cpu_util()
    ok = any(v is not None for v in (ping_ms, avail_mb, gpu_util, cpu_util))
    return {
        "ok": ok,
        "ping_ms": ping_ms,
        "avail_mb": avail_mb,
        "avail_pct": avail_pct,
        "gpu_util": gpu_util,
        "cpu_util": cpu_util,
        "errors": errors,
    }


#: 降级口径导出名（DELIVERY_v1.2.56 §6.4）：ab_score 侧调用 ``health.read_probes``。
read_probes = snapshot_readonly


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------

_UAC_SUBKEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"


def _probe_uac() -> dict:
    """UAC 现状（**只读**，本工具不提供任何写入）。第七项探测，随 v1.2.72 交付。

    三条口径都是为了不替用户下判断：

    * `ok` 回答的是「**读到事实了吗**」，**不是**「这台机器安不安全」。
      UAC 关闭在游戏/兼容机上是常见的主观选择，把它算成「不健康」等于替用户定性，
      也会让健康分莫名其妙地掉一分。风险表述放在 hint 里，不下判决。
    * **滑杆档位名不猜**。档位由系统按 (EnableLUA, ConsentPromptBehaviorAdmin,
      PromptOnSecureDesktop) 合成，本机只有一组样本，不足以反推整张表；
      所以报**原始值**，把「要看滑杆请开 UserAccountControlSettings.exe」写进 hint。
    * `missing`（值不存在 = 走系统默认）与 `error`（读不到 = 权限/hive 问题）分开，
      **后者绝不渲染成「已关闭」**（ISS-059 那一族：把读不到当成一个具体结论）。
    """
    from ...core.registry import probe_value

    hive = None
    try:
        import winreg

        hive = winreg.HKEY_LOCAL_MACHINE
    except ImportError:  # pragma: no cover - 仅 Windows 有此模块
        return _item("uac", "UAC 账户控制", "unavailable", False, "仅 Windows 可用")

    lua_status, lua = probe_value(hive, _UAC_SUBKEY, "EnableLUA")
    admin_status, admin_behavior = probe_value(hive, _UAC_SUBKEY, "ConsentPromptBehaviorAdmin")
    sd_status, secure_desktop = probe_value(hive, _UAC_SUBKEY, "PromptOnSecureDesktop")
    errs = [n for n, s in (("EnableLUA", lua_status),
                           ("ConsentPromptBehaviorAdmin", admin_status),
                           ("PromptOnSecureDesktop", sd_status)) if s == "error"]
    if errs:
        return _item("uac", "UAC 账户控制", "unavailable", False,
                     f"读不到：{ '、'.join(errs) }（权限或子键异常，不代表任何状态）")

    if lua_status == "missing":
        value = "未设置（走系统默认；本工具不猜默认值）"
    elif int(lua or 0) == 0:
        value = "已关闭（EnableLUA=0）"
    else:
        bits = []
        bits.append("提升提示=" + ("未设置" if admin_status == "missing" else str(admin_behavior)))
        bits.append("安全桌面=" + ("未设置" if sd_status == "missing"
                                   else ("开" if int(secure_desktop or 0) == 1 else "关")))
        value = "开启（" + "，".join(bits) + "）"

    hint = "本工具只读不改；要看/改滑杆请开 %SystemRoot%\\System32\\UserAccountControlSettings.exe"
    if int(lua or 0) == 0 and lua_status == "ok":
        hint = "提权无提示（性能/兼容向配置，属玩家常见主动选择）。" + hint
    elif int(secure_desktop or 0) == 0 and sd_status == "ok" and int(lua or 0) == 1:
        hint = "同意提示不走安全桌面：普通窗口可伪造提示，属已知风险面。" + hint
    return _item("uac", "UAC 账户控制", value, True, hint)


def _probe_gaming_readiness() -> dict:
    """只读探测低延迟与电竞系统特性就绪状态（HAGS / 游戏模式 / MPO / 电源节流 / 定时器 / Secure Boot）。"""
    from ...core.registry import probe_value
    from ..tweaks.rt import timer_engine

    try:
        import winreg
        hklm = winreg.HKEY_LOCAL_MACHINE
        hkcu = winreg.HKEY_CURRENT_USER
    except ImportError:  # pragma: no cover - 仅 Windows 可用
        return _item("gaming_readiness", "低延迟特性就绪", "unavailable", False, "仅 Windows 可用")

    _, hags = probe_value(hklm, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
    _, drv_mpo = probe_value(hklm, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "DisableOverlays")
    _, dwm_mpo = probe_value(hklm, r"SOFTWARE\Microsoft\Windows\Dwm", "OverlayTestMode")
    _, gmode = probe_value(hkcu, r"Software\Microsoft\GameBar", "AllowAutoGameMode")
    _, pthr = probe_value(hklm, r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff")
    _, sb = probe_value(hklm, r"SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled")
    tm = timer_engine.read_current()

    flags = [
        f"HAGS={'开' if hags == 2 else '默认/关'}",
        f"游戏模式={'开' if gmode != 0 else '关'}",
        f"MPO={'已禁' if (dwm_mpo == 5 or drv_mpo == 1) else '默认开启'}",
        f"电源节流={'已禁' if pthr == 1 else '默认'}",
        f"安全启动={'开' if sb == 1 else ('关' if sb == 0 else '未知')}",
    ]
    if tm.get("available") and tm.get("current_ms") is not None:
        flags.append(f"定时器={tm['current_ms']}ms")

    tips = []
    if hags != 2:
        tips.append("可启用 HAGS 降低 GPU 调度延迟")
    if pthr != 1:
        tips.append("桌面端可禁用 PowerThrottling 防后台限频")
    hint = "；".join(tips) if tips else "关键低延迟调度与显示特性均已就绪"
    return _item("gaming_readiness", "低延迟特性就绪", " · ".join(flags), True, hint)


#: 只读探测注册表（**函数名**，不是函数对象）。加一项只往这里追加一个名字。
#:
#: 为什么存名字：先前改成存函数对象时踩到一次**静默失效的测试**——
#: 存对象等于在 import 那一刻把实现绑死，`mock.patch.object(he, "_probe_xxx")`
#: 再也影响不到 `summarize()` 实际调用的东西，于是"让 6 个探测全炸掉"的
#: 那条断言只对**真实探测**跑了一遍（真的都能返回结果），却依然绿着。
#: 存名字 + 调用点 getattr ⇒ 打桩回到有效，测试重新有牙。
PROBES = (
    "_probe_gpu_driver",
    "_probe_restore_points",
    "_probe_windows_update",
    "_probe_vbs",
    "_probe_disk_smart",
    "_probe_pagefile",
    "_probe_uac",
    "_probe_gaming_readiness",
)

def summarize() -> dict:
    """汇总七项只读探测（v1.2.71+ 加 pagefile，未发布批次加 uac）。任一探测失败不抛出，仅在条目内标注。

    返回 ``{"items": [...], "score": float | None}``；
    ``score`` 为 0-100 的粗略健康分（ok 条目占比），无条目时 None。
    """
    items: list[dict] = []
    for name in PROBES:
        fn = globals()[name]          # 按名字现取，保证 mock 能打中（见 PROBES 注释）
        try:
            items.append(fn())
        except Exception as exc:  # noqa: BLE001 — 兜底：绝不让汇总崩溃
            name = getattr(fn, "__name__", None) or "probe"
            logger.exception("health probe %s failed", name)
            items.append(_item(
                name.removeprefix("_probe_") if isinstance(name, str) else "probe",
                "探测异常", "unavailable", False, str(exc),
            ))
    score = round(100.0 * sum(1 for i in items if i.get("ok")) / len(items), 1) if items else None
    return {"items": items, "score": score}
