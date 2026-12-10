"""高风险工具首次启动声明的**规则与文案**（无 Qt，供面板/bootstrap 调用）。

为什么单独一层：声明的触发条件（是否首次）、文案内容、确认后的持久化键，
都是"输入配置、输出一句话/一个决定"的规则——放这里能用无 Qt 单测钉住，
不需要弹真窗口（本项目 GUI 真窗口属本机不可验盲区，见 ACCEPTANCE 三态）。

边界：
* 本模块不 import PySide6，也不碰系统设置；只输出文案与配置键。
* 持久化写在用户配置（`core.config.set_config`），不是系统设置——不违反 CLI 只读契约。
* 弹窗是否真的被所见即所得地渲染，本机无法验证；规则层可验，UI 层如实标注盲区。
"""
from __future__ import annotations

from ....core.log import get_logger

logger = get_logger()

#: 首次启动确认后写入用户配置的键。值为 True 表示"已确认，不再弹"。
ACK_KEY = "risk_notice_ack"

#: 配置里该键为真才算已确认；任何其它值（含缺失/False/字符串）都视为未确认。
TRUE_VALUES = frozenset({True, 1, "1", "true", "True"})

#: 静态卡片标题与正文（首页常驻，QLabel 可渲染，几何门禁可覆盖）。
CARD_TITLE = "⚠ 高风险工具 · 请先阅读"
CARD_BODY = (
    "本工具会真实修改注册表、电源计划、系统服务与网络设置。\n"
    "改动前请自行备份/创建系统还原点，确认理解每项操作后使用。\n"
    "使用者自行承担风险；一键恢复可回退大部分改动，但不保证覆盖所有边界情形。"
)

#: 首次启动模态弹窗文案（比卡片更短，只求明确知情）。
DIALOG_TITLE = "首次使用 · 风险告知"
DIALOG_BODY = (
    "星枢工具箱会真实修改 Windows 设置（注册表 / 电源 / 服务 / 网络），"
    "错误使用可能导致系统不稳定。\n\n"
    "· 使用前请备份或创建系统还原点\n"
    "· 逐项确认再应用，不要批量盲点\n"
    "· 大部分改动可用「一键恢复」回退\n\n"
    "点击「我已了解」表示你已知晓并愿意自行承担风险；此提示不再显示。"
)


def is_acknowledged(config: dict) -> bool:
    """配置里是否已确认过风险声明。缺失/异常值一律按"未确认"处理（fail-closed 口径）。"""
    try:
        return config.get(ACK_KEY) in TRUE_VALUES
    except Exception as exc:  # noqa: BLE001 - 配置结构异常时按未确认，宁可多提示一次
        logger.warning("读取风险告知确认状态失败：%s: %s", type(exc).__name__, exc)
        return False


def ack_update() -> dict:
    """返回要写进配置的增量（供调用方一次 set_config）。"""
    return {ACK_KEY: True}


def card_text() -> tuple[str, str]:
    """静态卡片 (标题, 正文)。"""
    return CARD_TITLE, CARD_BODY


def dialog_text() -> tuple[str, str]:
    """首次弹窗 (标题, 正文)。"""
    return DIALOG_TITLE, DIALOG_BODY
