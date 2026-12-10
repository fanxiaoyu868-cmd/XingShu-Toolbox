r"""电源页的**用例层**：频点、解锁、防漂移锁三族的渲染与文案规则（无 Qt）。

三期第三步"壳卡拆分"第四刀（settings 页三族收官后进 power 页）。抽的都是
"用户能看到的数字与声明"——它们此前混在 ``PowerPanel`` 的闭包与分支里，
想验证"读不到频率要说读不到"「没有备份就不还原」这些规则只能起窗口点按钮。

三族：

* **频点**：``freq_status_text``（三态：都读不到 / 正常值 / "不限制"）、
  ``freq_prefill``（以 AC 为准预填）；
* **解锁**：``unlock_scan_text``（改动规模 + 备份计数备注，含全角空格）、
  ``unlock_hidden_rows``（只列隐藏项，``resolve`` 由调用方注入避免 import 引擎）、
  ``unlock_apply_confirm``（模式与后果声明）、``unlock_restore_guard``；
* **防漂移锁**：``lock_interval_seconds``（5–60 秒夹取）、``lock_restore_view``、
  ``lock_status_badge``（纠正失败要改徽标，不能让"已开启"骗人）。

边界：不 import PySide6 / core.ui；不 import 本模块引擎（``resolve`` 注入）。
"""
from __future__ import annotations

#: 快照里没有这些键 = 读不到（与引擎 read_max_frequency 的返回形状一致）。
_FREQ_MISSING_TEXT = "无法读取最高频率（此电源计划可能不包含该设置）"

#: 防漂移锁复核间隔的合法秒数区间（与构建期一致）。
LOCK_INTERVAL_MIN = 5
LOCK_INTERVAL_MAX = 60


def _fmt_mhz(x) -> str:
    return "不限制" if x in (None, 0) else f"{x} MHz"


def freq_status_text(cur: dict) -> str:
    """频点状态文案。AC/DC 都读不到时**明说读不到**，不显示"不限制"冒充已读取。"""
    ac, dc = cur.get("ac"), cur.get("dc")
    if ac is None and dc is None:
        return _FREQ_MISSING_TEXT
    return f"当前：AC（插电）{_fmt_mhz(ac)} · DC（电池）{_fmt_mhz(dc)}"


def freq_prefill(cur: dict) -> int | None:
    """以 AC 值为准的预填值；AC 缺失或非正数时不预填（返回 None）。"""
    ac = cur.get("ac")
    return ac if ac and ac > 0 else None


def unlock_scan_text(result: dict, *, has_backup: bool, backup_count: int) -> str:
    """扫描结果文案：失败原样返回引擎消息；成功给"改动规模 + 备份备注"。"""
    if not result.get("ok"):
        return str(result.get("msg", "扫描失败"))
    backup_note = f"　已备份 {backup_count} 项" if has_backup else ""
    return (f"{result['msg']}\n"
            f"「解锁隐藏项」将改动 {result['clear_targets']} 项；"
            f"「强制全部可见」将改动 {result['force_targets']} 项。{backup_note}")


def unlock_hidden_rows(result: dict, resolve) -> list[str]:
    """只列被隐藏的项（``node.hidden``）；``resolve`` 是名称解析函数（注入）。

    非 ok 的结果不产出行——扫描失败时列表必须是空的，不能留上一次的行
    （与驱动盘点同一条纪律）。
    """
    if not result.get("ok"):
        return []
    rows: list[str] = []
    for node in result.get("nodes") or []:
        if not getattr(node, "hidden", False):
            continue
        subgroup = resolve(node.subgroup_alias)
        setting = resolve(node.setting_name)
        rows.append(f"{subgroup} / {setting}    (Attributes={node.attributes})")
    return rows


def unlock_apply_confirm(force_visible: bool) -> dict:
    """解锁确认框文案（模式 / 改动范围 / 回退路径 / 查看位置）。"""
    mode = "强制全部可见" if force_visible else "解锁隐藏项（清隐藏位）"
    detail = ("把所有非「可见」的电源项都写成可见（含原本未设置属性的项）"
              if force_visible else
              "只清掉显式隐藏位，不动其它项")
    return {
        "title": "确认解锁电源设置",
        "danger": True,
        "body": (f"模式：{mode}\n{detail}\n\n"
                 "写入前会逐条备份原值到本地，可用「还原可见性」完整回退。\n"
                 "解锁后需打开「控制面板 → 电源选项 → 更改计划设置 → 更改高级电源设置」查看。\n\n继续？"),
    }


def unlock_restore_guard(has_backup: bool) -> str:
    """还原前置：没有备份时给提示文本（非空 = 面板据此中止并显示）。"""
    return "" if has_backup else "没有解锁备份，无需还原。"


def lock_interval_seconds(state: dict) -> int:
    """从存档里还原复核间隔（秒），夹在 5–60。缺字段按默认 10000ms。"""
    raw = int(state.get("interval_ms", 10000))
    return max(LOCK_INTERVAL_MIN, min(LOCK_INTERVAL_MAX, raw // 1000))


def lock_restore_view(state: dict) -> dict:
    """防漂移锁的还原视图：是否要重新起引擎、按钮与徽标文案。"""
    if state.get("enabled") and state.get("scheme_guid") and state.get("snapshot"):
        return {"start": True, "btn_text": "关闭防漂移锁", "state_text": "已开启"}
    return {"start": False, "btn_text": "开启防漂移锁", "state_text": "未开启"}


def lock_status_badge(text: str) -> str | None:
    """纠正失败时把徽标改成「已开启（纠正失败）」；其它情况返回 ``None`` = **不动徽标**。

    为什么是 None 而不是"已开启"：普通状态文本（例如手动关闭锁时的提示）不该
    顺手把徽标刷成"已开启"——那会造出比原实现更糟的显示与事实不符
    （ISS-021 那族：显示与事实不符就是假成功）。原实现是"只在失败时改"，
    这里把这个不对称如实表达出来。
    """
    return "已开启（纠正失败）" if "纠正失败" in text else None
