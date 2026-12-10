r"""模块间"结果"契约（P1 契约收口）。

## 为什么现在才做这件事

全仓产品代码里有 **394** 处结果字面量、**388** 处 `-> dict` 注解
（2026-10-03 实测。口径与门禁一致：`tests/verify_result_contract.py` 扫
`core`/`modules`/`tray` 三目录、**先抹掉注释与 docstring 再数** ok 字面量、
注解按正则 `->\s*dict\b` 同样只数代码。v1.2.71 之前的旧口径按裸子串数得 407，
差的那十几处是散文里在解释这个指标本身、不是代码欠的债）。
这个 dict 就是模块间的**协议**，但它没有任何地方
被声明过：谁都能少给一个键、把 `ok` 写成字符串、或者干脆返回 `None`，而调用方
`r.get("ok")` 一律静默接受。台账里 ISS-028 / ISS-035 / ISS-047 都是这一族。

**但换成强类型语言也买不到多少**：已登记的 11 例动态类型缺陷里，静态类型检查只能
提前发现 2 例（缺属性、缺 kwarg），其余是 `dict.get` 的条件语义、importlib 计算名、
环境变量取空拼出相对路径——都不是类型问题。所以这一层的收益在**边界校验**，
不在标注覆盖率；这也是不换语言这个结论的落地形式。

## 本模块提供什么

* :class:`Result` —— 结果的规范形态。`as_dict()` 输出与今天**逐键同形**，
  所以现有 UI 与 `r.get("ok")` 全部零改动。
* :func:`coerce_result` —— 边界校验。**只在模块边界用**（`TweakDef` 的三个回调、
  以及未来新增的编排入口），不对 394 处旧站点做批量改写：那正是"严禁大规模批量重写"
  这条硬约束要防的事，而且一次改 394 处的回归风险远大于收益。
* :class:`ResultError` —— 契约违例。刻意抛异常而不是返回一个"错误的结果"：
  契约违例是**程序 bug**，不是用户的操作失败；把它折成 `ok=False` 就等于
  用第二条谎掩盖第一条谎（ISS-058 那族的老毛病）。

`noop` 字段是 ISS-058 的直接产物：`ok` 只回答"有没有出故障"，
"这次根本没动系统"必须是**另一个显式字段**，不能靠消息文案去猜。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

__all__ = ["Result", "ResultError", "coerce_result", "checked", "CORE_KEYS", "strip_core"]

#: `as_dict()` 一定会产出的三个键。消费方把一份结果 dict 再塞进 `extra=` 时
#: 必须按这个集合过滤 —— 只过滤 `ok` 是不够的：本模块把 `msg`/`noop` 也总是写出来，
#: 于是"探针 → Result → 再包一层 Result"的链路上会撞 `ResultError`，
#: 而这条链路正是 CLI 的 `--gpu-compat` 走法（实测 rc=1、stdout 空）。
CORE_KEYS = frozenset({"ok", "msg", "noop"})


def strip_core(d: Mapping[str, Any] | None) -> dict:
    """去掉核心键，返回可以安全交给 ``Result(extra=...)`` 的**新** dict。

    "哪些键算核心键"这件事**只在这里实现一次**。站点各自抄一份过滤条件是两处事故的共同成因：
    * ISS-070 —— `--timer measure --json` 把带 `ok`/`msg` 的原 dict 直接塞进 `extra`，
      `as_dict()` 按"extra 不得覆盖核心键"抛 `ResultError` ⇒ CLI `rc=1`、stdout 全空；
    * ISS-155 —— `core/framework/cli.py` 在同文件已 `import CORE_KEYS` 的情况下又抄了一份
      私有 `_CORE_KEYS = ("ok", "msg", "noop")`，且不同命令各用一份 ⇒ 本模块再加第四个
      核心键时，抄的那几份不会跟着改，上面那个 `rc=1` 就地复发。
    """
    return {k: v for k, v in (d or {}).items() if k not in CORE_KEYS}


class ResultError(RuntimeError):
    """返回值不符合结果契约。消息里一定带**来源名**，便于一次定位。"""


@dataclass(frozen=True)
class Result:
    """一次操作的结果。

    `ok`：有没有出故障；`noop`：这次是否根本没触碰系统（无备份/未应用过/被护栏拦下）。
    两者组合出四种语义，缺 `noop` 会让调用方退回"读消息猜"，所以 :meth:`as_dict`
    **总是**输出 `noop`。
    """

    ok: bool
    msg: str = ""
    noop: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        """摊平成与历史一致的 dict（键序无关，形状必须兼容 `r.get("ok")` 用法）。"""
        out: dict = {"ok": self.ok, "msg": self.msg, "noop": self.noop}
        for k, v in (self.extra or {}).items():
            if k in out:
                # extra 覆盖核心键 = 用法错误，静默让位会造出"ok 是字符串"这种怪物
                raise ResultError(f"extra 里的键 {k!r} 与核心键冲突，拒绝覆盖")
            out[k] = v
        return out

    @classmethod
    def failure(cls, msg: str, **extra: Any) -> "Result":
        """失败。`msg` 必填——没有消息的失败等于没告诉用户该怎么办。"""
        if not msg:
            raise ResultError("Result.failure 必须给 msg（空消息的失败不可行动）")
        return cls(ok=False, msg=msg, noop=False, extra=extra)

    @classmethod
    def skipped(cls, msg: str = "", **extra: Any) -> "Result":
        """无需操作：没动系统，也不算失败。"""
        return cls(ok=False, msg=msg, noop=True, extra=extra)


def coerce_result(value: Any, source: str) -> dict:
    """校验并摊平一个结果值，返回 dict。`source` 是出错时报告的名字。

    只校验**会导致误判**的三件事：是不是 dict、有没有 `ok`、`ok` 是不是 bool。
    不强制 `msg` 存在——大量历史返回点是 `{"ok": True}` 就完事，强要 msg 会逼出
    一堆凑数文案；`ok=False` 缺消息交给静态门禁做棘轮，而不是在运行时炸。
    """
    if isinstance(value, Result):
        value = value.as_dict()
    if not isinstance(value, dict):
        raise ResultError(
            f"{source} 返回 {type(value).__name__}，契约要求结果 dict 或 Result")
    if "ok" not in value:
        raise ResultError(
            f"{source} 的返回值没有 'ok' 键（实际键：{sorted(map(str, value))}）⇒ 无法判定成败")
    if not isinstance(value["ok"], bool):
        raise ResultError(
            f"{source} 的 'ok' 是 {type(value['ok']).__name__}（{value['ok']!r}），"
            f"必须是 bool——真值判断会把 'false' 这种字符串当成成功")
    if "noop" in value and not isinstance(value["noop"], bool):
        raise ResultError(f"{source} 的 'noop' 必须是 bool")
    if "msg" in value and not isinstance(value["msg"], str):
        raise ResultError(
            f"{source} 的 'msg' 是 {type(value['msg']).__name__}，必须是 str")
    return value


def coerce_state(value: Any, source: str) -> dict:
    """校验 `read()` 一类**状态探针**的返回值。

    为什么和 :func:`coerce_result` 分开：`read()` 不是操作结果，它回答的是
    "这项现在是什么状态"，全仓 71 处返回的是 `{"state": ...}`，**本来就没有 `ok`**。
    我第一版把三种回调套了同一个契约，`verify_feature_smoke` 立刻在
    `tweak[mouse_accel].read` 上报"没有 ok 键"——那是我的假设错了，不是代码错了。

    要求：必须是 dict，且至少带 `state`（str）或 `ok`（bool）之一。
    少了 `state` 时 `core/tweak_panel.py:242` 会 `st.get("state", "未知")` 静默显示"未知"，
    又是一类"没有反馈的失效"，所以这里拦下来。
    """
    if isinstance(value, Result):
        value = value.as_dict()
    if not isinstance(value, dict):
        raise ResultError(
            f"{source} 返回 {type(value).__name__}，状态探针必须返回 dict（如 {{'state': '已优化'}}）")
    has_state = "state" in value
    has_ok = isinstance(value.get("ok"), bool)
    if not has_state and not has_ok:
        raise ResultError(
            f"{source} 的返回值既没有 'state' 也没有 'ok'（实际键：{sorted(map(str, value))}）"
            f"⇒ 卡片会静默显示「未知」，看不出是没读到还是没有这项")
    if has_state and not isinstance(value["state"], str):
        raise ResultError(
            f"{source} 的 'state' 是 {type(value['state']).__name__}，必须是 str（直接进 QLabel）")
    return value


def checked(fn: Callable[[], Any], source: str) -> Callable[[], dict]:
    """把 `fn` 包成"返回值过结果契约校验"的可调用对象（操作结果：apply/restore）。"""
    from functools import wraps

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict:
        return coerce_result(fn(*args, **kwargs), source)

    return wrapper


def checked_state(fn: Callable[[], Any], source: str) -> Callable[[], dict]:
    """同 :func:`checked`，但按**状态探针**的规则校验（给 `TweakDef.read` 用）。"""
    from functools import wraps

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict:
        return coerce_state(fn(*args, **kwargs), source)

    return wrapper

