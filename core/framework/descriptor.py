"""页面描述符与风险策略（新核心框架 F1 的数据基元）。

设计约束（**违反即破坏启动性能**，别改）：本模块与其消费方必须能在**不导入任何
panel** 的前提下完成装配——panel 模块路径/类名一律以**字符串**传递，页面在首次
切换时才 import（`core/app.py::_ensure_page` 的懒加载契约）。因此 `manifest.py`
里只准出现声明数据，**禁止 import panel 或 PySide6**。
"""
from __future__ import annotations

from dataclasses import dataclass, field

#: 风险等级（与 `core/tweak_panel.py` 的三色徽标同一语义；字符串而非枚举以便
#: 直接落进 JSON 审计与 QSS objectName）。
RISK_SAFE = "safe"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"

RISK_LEVELS = (RISK_SAFE, RISK_MEDIUM, RISK_HIGH)


@dataclass(frozen=True)
class PageDescriptor:
    """一页导航 + 一个懒加载面板的完整声明（唯一事实源）。

    `title` 同时是：导航按钮文本、收藏键（`core/config.py`）、全局搜索的字典键。
    改 title 等于改用户已存的收藏键，需一并考虑迁移。

    ⚠ 这里**故意不放** `risk` / `requires_admin`：同一页面里既有一步都不改系统的
    只读扫描，也有写 HKLM 的高危动作，页级标记必然要么失真要么被滥用。风险与提权
    属于**动作**级事实，由 F2 `write_txn` / F3 `capability` 逐个动作声明。
    """

    title: str
    subtitle: str
    icon: str
    module: str            # 相对 chudong_toolbox 的导入路径，如 "..modules.power.panel"
    cls: str               # 面板类名
    keywords: tuple[str, ...] = ()


#: 备份凭据形态：``disk`` = 落数据目录的标准备份原语（backup_value / save_backup /
#: WriteTxn）；``module`` = 模块自建凭据（如 gpu 的 drs_snapshots 快照目录）；
#: ``none`` = 没有恢复凭据（只读模块或纯临时文件操作）。
BACKUP_KINDS = ("disk", "module", "none")


@dataclass(frozen=True)
class ServiceDescriptor:
    """服务型模块的自描述声明（三期 manifest 统一，2026-10-08）。

    为什么需要它：页面型模块有 ``PAGE``（导航/懒加载/搜索的唯一事实源），但
    31 个模块里 17 个没有任何声明——"它会写系统吗？需要管理员吗？它登记了哪些
    F6 操作？"只能靠读代码回答。本声明的每条字段都配了**机器判据**
    （``tests/verify_service_manifest.py``），声明与代码不一致就红——没有判据的
    声明就是 ISS-050 那类"没人读的摆设"。

    字段语义与判据（判据见门禁，这里只写语义，避免两处描述漂移）：
    本声明**不带人类可读名**：界面名只有 `PAGE.title` 一个来源（ISS-189）。曾经有个必填的
    `title` 字段，全仓零消费方、门禁也不核它，而 15 个同时声明 PAGE 与 SERVICE 的模块里有
    10 个两边名字不一样 —— 那就是 10 个等着被某处 `print(SERVICE.title)` 引爆的错名字。
    现在由 `verify_service_manifest` 反向锁住：不许再往 `ServiceDescriptor` 里塞 title。

    * ``writes_system``：**自身**直接改系统状态（注册表 / 服务 / 电源 / 驱动设置）。
      命令式写（sc / schtasks / powercfg）静态原语看不见，由门禁的显式登记表收录。
    * ``deletes_files``：自身删除或移动文件（含缓存清理、隔离区搬移）。
    * ``requires_admin``：**自身写路径**需要管理员。只读探测里引用 ``is_admin``
      不算（那是"告诉你现在是只读还是可写"），所以门禁只在写/删为真时核对本字段。
    * ``uses_external_commands``：起外部命令（subprocess / core.subproc 封装）。
    * ``backup_kind``：见 :data:`BACKUP_KINDS`。
    * ``orchestrates``：**显式承认**经由其它模块改系统的目标模块 id 清单。
      非穷举（引用只读模块不算编排），门禁核对"列出的目标存在、会写、且确实被引用"。
    * ``operations``：本模块登记到 F6 操作注册表的 id **前缀**，运行时双向核对。
    """

    id: str                # = 模块目录名
    writes_system: bool = False
    deletes_files: bool = False
    requires_admin: bool = False
    uses_external_commands: bool = False
    backup_kind: str = "none"
    orchestrates: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("模块声明必须带 id")
        if self.backup_kind not in BACKUP_KINDS:
            raise ValueError(
                f"未知 backup_kind: {self.backup_kind!r}（合法值 {BACKUP_KINDS}）")
        if self.id in self.orchestrates:
            raise ValueError(f"{self.id} 不能把自己列为编排目标")


@dataclass(frozen=True)
class NavGroup:
    """导航分组；`title` 为空串表示无标题尾组（设置/反馈）。"""

    title: str
    pages: tuple[PageDescriptor, ...] = field(default_factory=tuple)
