<div align="center">

<img src="assets/app.svg" width="84" height="84" alt="星枢工具箱 Logo" />

# 星枢工具箱 (XingShu Toolbox)

**面向 Windows 10/11 游戏玩家与开发者的轻量级、全流程可回滚系统优化工具箱**

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%20~%203.13-3776AB.svg)](pyproject.toml)
[![GUI](https://img.shields.io/badge/GUI-PySide6%20%2F%20Qt6-41CD52.svg)](requirements.txt)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6.svg)](#环境要求)
[![CI](https://img.shields.io/github/actions/workflow/status/fanxiaoyu868-cmd/XingShu-Toolbox/ci.yml?label=Windows%20CI)](.github/workflows/ci.yml)

[功能总览](#核心功能) · [界面预览](#界面预览) · [快速开始](#快速开始) · [安全与回滚](#安全与回滚机制) · [开源协议](#开源协议) · [English](README.en.md)

</div>

---

> [!IMPORTANT]
> **系统改动风险提示**：本工具箱会修改 Windows 注册表、电源计划、系统服务与网络协议栈参数。所有写入操作均遵循**「写前快照备份 + 事务回读校验 + 支持一键/逐项还原」**，但仍建议在首次全局调整前创建系统还原点，并在了解风险等级标签（`低` / `中` / `高`）后按需应用。

---

## 当前版本

当前版本：**v1.0.0**（对外显示 **v1.0**，极简 **3 组 7 页** 工作台聚合架构；完整演进记录见 [CHANGELOG.md](CHANGELOG.md)）。

## 简介

**星枢工具箱 (`v1.0.0`)** 基于 **Python 3.13 + PySide6 (Qt6)** 构建，零冗余商业授权捆绑、无后台遥测，专注于提供透明、模块化、可逆的 Windows 游戏性能与系统维护工作台。

v1.0.0 对产品导航与交互进行全面收敛，采用极简 **3 组 7 页** 工作台架构（原多级分散入口已统一聚合为页面标签或独立引擎），支持从任意本地克隆目录名直接运行、测试与 PyInstaller 构建。

---

## 界面预览

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/screenshots/dashboard.png" alt="首页总览" /><br/>
      <sub><b>首页总览</b> — 硬件环境监控、网络延迟实时探针与一键游戏模式</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/screenshots/network.png" alt="网络加速" /><br/>
      <sub><b>网络加速</b> — DNS / TCP 低延迟栈 / Hosts 预览 / 端口与代理备份</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="assets/screenshots/tweaks.png" alt="系统与去臃肿" /><br/>
      <sub><b>系统与去臃肿</b> — 安全去臃肿预设、性能调优、启动项与服务管理</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/screenshots/cleanup.png" alt="清理与大文件" /><br/>
      <sub><b>清理与大文件</b> — 白名单安全清理、C 盘大文件透视与反作弊缓存清理</sub>
    </td>
  </tr>
</table>

---

## 核心功能

当前版本共包含 **3 大分组、7 个页面**（由 `core/framework/registry.py::NAV_LAYOUT` 单一事实源声明派生）：

| 分组 | 页面 | 模块目录 | 主要能力 |
|---|---|---|---|
| **总览** | **首页总览** | `modules/dashboard` | 硬件/OS 摘要、NVML GPU 实时监控、ICMP 网络延迟监控瓦片、一键游戏模式、场景档（电竞/会议/静音）、只读诊断与 A/B 优化前后对比 |
| **硬件加速** | **显卡与游戏** | `modules/dlss`, `modules/gpu`, `modules/color`, `modules/champion` | Steam/Epic/GOG/Battle.net 游戏 DLSS DLL 扫描替换与 `.jinbak` 还原、NVIDIA DRS 驱动预设（`nvapi64.dll` 直连读写）、Windows Gamma Ramp 色彩校正、PSO/着色器清理 |
| **硬件加速** | **电源与调度** | `modules/power`, `modules/corex`, `modules/sched` | 4 套参数化电源方案 + 8 套精选 `.pow`（按 AMD/Intel × 台式/笔记本分级）、隐藏电源项解锁、防漂移锁、CoreX 智能场景调度向导与轻量帧抖动探测、进程亲和性 / AMD CCD / 优先级调度、MSI 中断建议 |
| **硬件加速** | **网络加速** | `modules/network` | 一键游戏网络加速、DNS 备份与一键恢复、TCP/AFD/NDIS 参数调优、Hosts 冲突预览与安全合并、QoS DSCP、只读端口占用监控、HypoMux 代理（严格写前双备份还原） |
| **系统维护** | **系统与去臃肿** | `modules/tweaks`, `modules/services`, `modules/system`, `modules/privacy`, `modules/desktop`, `modules/peripheral`, `modules/audio`, `modules/tasks` | 一键去臃肿预设工作台、分层风险（低/中/高）注册表调优、内存与工作集收缩、启动项/计划任务/右键菜单与文件健康检测、系统服务分组预设、外设/音频/隐私/桌面微调、VBS 与 Windows 更新策略管理 |
| **系统维护** | **清理与大文件** | `modules/cleanup` | 白名单安全缓存清理、C 盘大文件与目录透视扫描（含 NTFS junction / 重解析点防护）、WinSxS 组件商店清理、ACE/反作弊冗余缓存清理 |
| **系统维护** | **设置与装机** | `modules/settings`, `modules/health`, `modules/audit`, `modules/scheduler` | WinGet 常用运行库一键装机、外观与强调色/定时主题、配置备份导入导出、整机迁移配置档、系统健康探测（含 UAC/SMART/页面文件）、变更审计时间线与一键恢复入口 |

---

## 快速开始

### 环境要求

- **操作系统**：Windows 10 / Windows 11（64 位）
- **Python 版本**：Python **3.11 ~ 3.13**（推荐 3.13）
- **核心依赖**：`PySide6>=6.6`（运行时无额外第三方依赖）

### 1. 从源码运行

```bash
git clone https://github.com/fanxiaoyu868-cmd/XingShu-Toolbox.git
cd XingShu-Toolbox

python -m pip install -r requirements.txt
python main.py
```

> 支持任意本地克隆目录名（`XingShu-Toolbox/` 或 `chudong_toolbox/` 均可），入口脚本会自动建立包别名解析。

### 2. 无头只读 CLI 诊断

无需启动图形界面、不修改任何系统状态，即可执行只读环境巡检：

```bash
python main.py --version                  # 查看应用与构建版本
python main.py --doctor --json            # 汇总完整性与未完成事务状态
python main.py --integrity --json         # 校验受保护核心模块摘要
python main.py --rollback-report --json   # 统计本地 %LOCALAPPDATA% 回滚快照库存
python main.py --status --json            # 输出系统健康只读探测报告
```

### 3. 本地测试与验证

所有单元测试默认通过 `tests/_env_guard.py` 将 `%APPDATA%` 与 `%LOCALAPPDATA%` 重定向至独立沙箱，**不会写入或污染真实用户配置目录**：

```bash
python -m pip install -r requirements-dev.txt

# 校验核心模块 SHA-256 摘要
python tools/gen_integrity.py --check

# 运行全套单元测试 + 安全只读门禁
python tests/run_all.py --quick
```

### 4. 打包为独立 EXE（PyInstaller）

```bash
# 一键构建目录版（onedir）+ 单文件版（onefile），并运行无头自检
python tools/build.py --both --selftest
```

构建脚本自动将工作/临时目录导向 OS 临时路径、关闭 UPX 以减少启发式误报、写入标准 `VERSIONINFO`，并在部署后生成 `SHA256SUMS.txt` 与执行 `[SELFTEST] built=7 failed=0` 验收。

---

## 安全与回滚机制

1. **事务化写前备份 (`core/framework/write_txn.py`)**：系统写入按 `backup() -> write() -> commit()` 执行；无法写入备份则直接拒绝修改，写完进行回读校验，失败时按逆序自动回滚。
2. **明确二次确认 (`core/ui.py::confirm`)**：高危系统操作必须经过 `is_admin()` 权限核验与带显式风险说明的确认弹窗。
3. **重解析点防护 (`core/fsutil.py`)**：清理与空间扫描严格限制白名单与重解析点（`is_reparse_point`）检测，防止符号链接/目录联接穿透删除范围。
4. **本地透明存储**：所有备份、审计时间线（`change_audit.jsonl`）与配置均保存在用户本地 `%LOCALAPPDATA%\烬工具箱\`，不联网上传任何机器信息。

更多安全说明与漏洞反馈指引请参阅 [SECURITY.md](SECURITY.md)。

---

## 开源协议与致谢

- 本项目以 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 协议开源发布。
- 第三方依赖、动态加载驱动接口与架构参考致谢请参阅 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 欢迎参与贡献！提交 PR 前请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。
