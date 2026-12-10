"""定时器分辨率：读数 / 实测 / 扫描 / 应用 —— 权威口径版。

## 为什么要有这个模块

`modules/tweaks/rt/_game.py::_timer_*` 提供的开关只是"打开
``GlobalTimerResolutionRequests``（1）+ 重启生效"，用户看不到**当前系统到底
是几毫秒**，也不知道开关到底有没有起作用。

社区工具（timertool-rs / TimerResBenchmark）的思路是"给每台机器实测最优值"，
思路值得借鉴；但它们靠的是**微基准测量**（Rust + RDTSC 采样），
在 Python 里重写一套测不准的会给用户一个**假的最优值**。

本模块换了个**不牺牲可信度**的路径：

* **读内核的权威读数**——``ntdll!NtQueryTimerResolution`` 返回
  Minimum / Maximum / **Current** Resolution（单位 100ns）。这是**内核自己
  认定的当前生效分辨率**，不是我们猜的、也不是帧时间估算的。
* **多次采样看稳定性**——Current 值会被任何进程的 ``timeBeginPeriod`` 改动，
  单次读数可能撞上某个程序刚退出；采样 + 众数/极差能如实反映"稳不稳"。
* **扫描候选档位并读回验证**——写一次 ``GlobalTimerResolutionRequests``，
  再用 Current 读数确认内核**是否真的接受**了该档位（配合进程常驻才能生效）。
  扫描是**诊断**：结束时把改动前的状态复原，不在用户系统上留痕（见 :func:`scan`）。
* **建议值带来源标注**——给的是"基于读数与已知档位的启发式建议"，
  并在 ``caveat`` 里写清限制（见 :func:`recommend`），**不给假权威**。

## 口径（与项目其他模块一致）

* TweakDef 的**应用/还原**走 F2 事务层（``_common.run_txn_apply`` / ``run_txn_restore``），
  备份、审计、逆序回滚、读回校验全部复用，不另起一套。
* ``scan()`` **不**走 F2：它是"当场改、当场收回"的自包含诊断，若用
  ``backup_value`` 反而会把首次读数冻进用户的还原台账里（那个 API 语义是
  "同别名重复备份时保留首次"，与"每次运行各自复原"正好相反）。
  所以它用 :func:`snapshot_original` / :func:`restore_original` 就地存取。
* **读不到就是读不到**：``NtQueryTimerResolution`` 在个别环境不可用时返回
  ``None``，调用方据此显示"未知"，**绝不拿默认值冒充读数**。
  同理，``scan()`` 拿不到注册表原状时**拒绝写入**——"读不到"不等于"没有"，
  按"没有"处理会在复原时把一个原本存在的值删掉。
"""
from __future__ import annotations

import ctypes
import statistics
import time
from ctypes import wintypes

from ....core.registry import HKEY_LOCAL_MACHINE, probe_value, write_value
from ....core.result import Result

#: 常用档位（毫秒）。15.6 是 Win7 时代的默认值；Win10 之后桌面默认 15.625。
#: 注意：**这不是"性能排名"**，只是社区常用的几档；内核实际接受与否见扫描结果。
PRESETS_MS = (0.25, 0.5, 1.0, 2.0, 3.0, 15.6)

#: 应用建议的默认档（社区最常用的激进值）。
DEFAULT_PRESET_MS = 0.5

_KERNEL = r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel"
_REG_VALUE = "GlobalTimerResolutionRequests"


def _nt_query_resolution() -> tuple[int, int, int] | None:
    """调 ``ntdll!NtQueryTimerResolution``，返回 ``(min, max, current)``（100ns）。

    返回 ``None`` 表示**读不到**（API 不存在 / 调用失败）——调用方必须据此
    显示"未知"，不能拿别的东西顶替。
    """
    try:
        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.NtQueryTimerResolution
    except (AttributeError, OSError):
        return None
    fn.restype = ctypes.c_long
    fn.argtypes = [ctypes.POINTER(wintypes.ULONG), ctypes.POINTER(wintypes.ULONG),
                   ctypes.POINTER(wintypes.ULONG)]
    mn, mx, cur = wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
    try:
        status = fn(ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(cur))
    except OSError:
        return None
    if status != 0:                      # NTSTATUS 非 0 即失败
        return None
    return int(mn.value), int(mx.value), int(cur.value)


def _100ns_to_ms(v: int) -> float:
    return round(v / 10000.0, 4)


def read_current() -> dict:
    """读一次权威状态。

    返回 ``{available, coarsest_ms, finest_ms, current_ms, reg_enabled}``；
    ``available=False`` 时其余键为 ``None``（**未知就是未知**）。

    ⚠ 字段名用 ``coarsest``/``finest`` 而不是 min/max：``NtQueryTimerResolution``
    的两个出参语义是**最粗**（MinimumResolution，本机 15.625ms）与**最细**
    （MaximumResolution，本机 0.5ms），叫 min/max 会被读成"最小/最大"而**理解反了**。
    """
    out = {"available": False, "coarsest_ms": None, "finest_ms": None, "current_ms": None}
    raw = _nt_query_resolution()
    if raw is not None:
        mn, mx, cur = raw
        out.update(available=True, coarsest_ms=_100ns_to_ms(mn), finest_ms=_100ns_to_ms(mx),
                   current_ms=_100ns_to_ms(cur))
    # 注册表开关：1 = 允许应用在调用 timeBeginPeriod 后被提升（需相应程序配合）
    try:
        import winreg

        with winreg.OpenKey(HKEY_LOCAL_MACHINE, _KERNEL, 0, winreg.KEY_READ) as hk:
            v, _ = winreg.QueryValueEx(hk, _REG_VALUE)
        out["reg_enabled"] = int(v)
    except (OSError, FileNotFoundError):
        out["reg_enabled"] = None
    return out


def measure(rounds: int = 5, interval_ms: int = 120) -> dict:
    """连续采样 ``rounds`` 次，报告 Current 分辨率的稳定性。

    为什么不能只读一次：``CurrentResolution`` 由**任何进程**的
    ``timeBeginPeriod`` 改变，读的瞬间可能正好撞上某个程序刚启动/退出，
    单次读数会失真。这里给的是分布（众数 / 极差 / 是否稳定），
    **不替你下"最优"的结论**。
    """
    if not 1 <= rounds <= 60:
        return Result.failure(f"采样次数须在 1~60 之间（收到 {rounds}）").as_dict()
    samples: list[float] = []
    for i in range(rounds):
        raw = _nt_query_resolution()
        if raw is not None:
            samples.append(_100ns_to_ms(raw[2]))
        if i < rounds - 1:
            time.sleep(max(0, interval_ms) / 1000.0)
    if not samples:
        return Result.failure("NtQueryTimerResolution 不可用，无法实测（未知≠默认）").as_dict()
    cur = read_current()
    uniq = sorted(set(samples))
    spread = round(max(samples) - min(samples), 4)
    return Result(
        ok=True,
        msg=(f"实测 {rounds} 次：中位数 {statistics.median(samples):.3f}ms，"
             f"极差 {spread:.3f}ms，"
             + ("稳定" if spread < 0.05 else f"不稳定（{'/'.join(f'{u:g}' for u in uniq)} ms 之间跳动）")),
        extra={
            "samples": samples,
            "distinct": uniq,
            "median_ms": round(statistics.median(samples), 4),
            "spread_ms": spread,
            "stable": spread < 0.05,
            "reg_enabled": cur.get("reg_enabled"),
        },
    ).as_dict()


def recommend(measured_ms: float | None = None) -> dict:
    """给出建议档位 + **明确的限制说明**。

    刻意不叫"最优"：我们**没有**帧时间/输入延迟基准测试的能力
    （那需要 PresentMon 级 ETW hook 或 RDTSC 采样）。这里能说的是：

    1. 系统**当前**是多少（实测读数；内核支持区间见 ``read_current``）；
    2. 社区常用的档位有哪些；
    3. 更小的间隔意味着**更频繁的时钟中断**（功耗/发热上升），
       收益递减，0.5ms 以下多数机器感觉不到差别。

    返回里带 ``caveat``，UI 应当把它显示出来——**不给用户假权威**。
    """
    cur = read_current()
    current = measured_ms if measured_ms is not None else cur.get("current_ms")
    return {
        "current_ms": current,
        "reg_enabled": cur.get("reg_enabled"),
        "presets": list(PRESETS_MS),
        "suggested_ms": DEFAULT_PRESET_MS,
        "caveat": (
            "这是基于内核读数与社区常用档位的**启发式建议**，不是实测最优值："
            "真正的输入延迟/帧 pacing 收益需要 PresentMon 级测量才能得出。"
            "想要权威数字请用 timertool-rs / TimerResBenchmark 实测后手动填入。"
            "另：0.5ms 以下会显著增加时钟中断频率（功耗与温度上升），"
            "且需要常驻进程调用 timeBeginPeriod 并配合 GlobalTimerResolutionRequests 才会生效。"
        ),
    }


def preview_scan(presets_ms=None) -> dict:
    """逐档探测的**只读预演**：列出会尝试的档位与当前内核读数，不写任何系统状态。

    ISS-212（R-06）：无头 CLI 没有确认框、没有 UAC 提示，逐档写探测
    :func:`scan` 会临时改 HKLM 注册表，误触代价不对等。因此 CLI 只暴露本函数；
    ``scan()`` 保留为引擎 API，供将来带确认门与提权的界面/受控工具调用。
    """
    presets = tuple(presets_ms or PRESETS_MS)
    current = read_current()
    if not current.get("available"):
        return Result(False, "NtQueryTimerResolution 不可用，无法给出只读预演").as_dict()
    return Result(
        True, f"只读预演：{len(presets)} 个档位，未写入任何值",
        extra={"presets_ms": [float(v) for v in presets],
               "current_ms": current["current_ms"],
               "coarsest_ms": current["coarsest_ms"],
               "finest_ms": current["finest_ms"],
               "reg_enabled": current["reg_enabled"],
               "reg_enabled_known": current["reg_enabled"] is not None,
               "writes_system": False,
               "note": "逐档写探测需管理员且会临时改注册表，无头命令不提供；"
                       "请在带确认门的界面/受控工具中执行。"},
    ).as_dict()


def scan(presets_ms=None) -> dict:
    """逐档读取"内核是否真的接受"，**结束时把注册表复原**。

    这是本模块最有价值的部分：把"写了注册表就以为成功了"变成
    "**内核读数真的变了才算**"，与项目一贯的落盘判定口径一致。

    ⚠ 会写注册表，故需管理员；写完必须收回——诊断不该改变系统。
    实测口径：``GlobalTimerResolutionRequests`` 由 ``_game.py`` 的 TweakDef
    负责"长期启用"，本函数只是**临时启用一下看内核认不认**，
    所以启用键只在循环开始前写一次（原来的写法每个档位都判一次、
    判的又是循环前取的那个值，于是六个档位 = 六次同样的 HKLM 写，
    与函数里"少一次写"的注释正好相反）。

    返回带 ``restored``：复原失败时 ``ok=False`` 且 msg 里点名"系统仍停在启用态"，
    因为"扫描成功"和"没留下痕迹"是两件用户都需要知道的事。
    """
    presets = tuple(presets_ms or PRESETS_MS)
    if not presets:
        return Result.skipped("没有待测档位").as_dict()
    try:
        import winreg
    except ImportError:
        return Result.skipped("仅 Windows 可用").as_dict()
    if not _is_admin():
        return Result.skipped("扫描需要管理员权限（要写注册表）").as_dict()

    status, orig = snapshot_original()
    if status == "error":
        return Result.skipped(
            f"读不到 {_REG_VALUE} 的当前状态（权限或子键异常），拒绝改动系统").as_dict()

    rows: list[dict] = []
    wrote = False
    restore_ok, restore_msg = True, ""
    try:
        if orig != 1:
            # 现值已是 1 时一次都不用写：既少改动痕迹，也让审计里只留下真发生变更的项。
            ok, err = _write_reg(1)
            if not ok:
                return Result.failure(f"写入 {_REG_VALUE} 失败：{err}").as_dict()
            wrote = True
        for ms in presets:
            # 给内核一点时间更新 CurrentResolution
            time.sleep(0.12)
            cur = read_current().get("current_ms")
            # 判定规则（可解释，不用魔法数）：内核**当前间隔**已经细于等于请求档位
            # ⇒ 目标已达成或被更激进的设置覆盖 ⇒ 视为"接受"。
            # 反过来（当前比请求还粗）说明**没有任何程序在请求更细的间隔**，
            # 光改注册表不会让系统更灵敏——这正是本扫描要告诉用户的实话。
            rows.append({
                "requested_ms": ms,
                "current_ms": cur,
                "accepted": bool(cur is not None and cur <= ms + 1e-6),
                "note": "" if cur is not None else "读不到 CurrentResolution（未知）",
            })
    finally:
        if wrote:
            restore_ok, restore_msg = restore_original(status, orig)

    accepted = [r for r in rows if r["accepted"]]
    msg = ("内核实际接受的档位：" + "/".join(f"{v:g}" for v in
             [r["requested_ms"] for r in accepted]) if accepted
             else "**没有任何档位被内核接受**——说明没有进程在请求更细的间隔，"
                  "光改注册表不会让系统更灵敏（这不是故障）")
    if not restore_ok:
        back = orig if status == "ok" else "（原本不存在，需删除该值）"
        msg += f"；⚠ 原值没能写回（{restore_msg}），系统仍停在启用态，请手动把 {_REG_VALUE} 改回 {back}"
    return Result(
        ok=restore_ok,
        msg=msg,
        extra={
            "rows": rows,
            "accepted_ms": [r["requested_ms"] for r in accepted],
            "min_accepted_ms": (min(accepted, key=lambda r: r["current_ms"])["current_ms"]
                                 if accepted else None),
            "restored": restore_ok,
        },
    ).as_dict()


def snapshot_original() -> tuple[str, int | None]:
    """取改动前的注册表状态，返回 ``(status, value)``，status ∈ {ok, missing, error}。

    刻意区分 ``missing``（值本来就没有 ⇒ 复原 = 删掉它）与 ``error``
    （读不到 ⇒ 无从判断，调用方必须拒写）：把 error 当成 missing，
    复原时就可能把一个原本存在的值删了。
    """
    return probe_value(HKEY_LOCAL_MACHINE, _KERNEL, _REG_VALUE)


def restore_original(status: str, value) -> tuple[bool, str]:
    """把扫描期间的改动收回 :func:`snapshot_original` 取到的状态。

    返回 ``(是否复原成功, 说明)``。``error`` 分支不动系统——
    调用方在此之前就该因为 status=="error" 而拒绝写入。
    """
    if status == "missing":
        try:
            import winreg

            with winreg.OpenKey(HKEY_LOCAL_MACHINE, _KERNEL, 0, winreg.KEY_SET_VALUE) as hk:
                winreg.DeleteValue(hk, _REG_VALUE)
            return True, ""
        except OSError as exc:
            return False, f"{type(exc).__name__}: {exc}"
    if status != "ok":
        return True, ""
    import winreg

    # write_value 把 OSError 折成 False（不抛），所以这里必须看返回值：
    # "没抛异常"不等于"写回去了"，据此返回 True 就是谎报复原成功。
    if write_value(HKEY_LOCAL_MACHINE, _KERNEL, _REG_VALUE, int(value), winreg.REG_DWORD):
        return True, ""
    return False, "write_value 返回 False（权限或子键异常）"


def _write_reg(value: int) -> tuple[bool, str]:
    """写 GlobalTimerResolutionRequests（调用方已确认管理员）。

    调用方负责先 :func:`snapshot_original` 再在结束时 :func:`restore_original`；
    长期启用请走 ``_game.py`` 的 TweakDef（F2 事务层）。
    """
    try:
        import winreg

        with winreg.CreateKeyEx(HKEY_LOCAL_MACHINE, _KERNEL, 0, winreg.KEY_SET_VALUE) as hk:
            winreg.SetValueEx(hk, _REG_VALUE, 0, winreg.REG_DWORD, int(value))
        return True, ""
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False
