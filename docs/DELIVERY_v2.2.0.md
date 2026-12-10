# 星枢工具箱 v2.2.0 交付说明

> 版本：`v2.2.0` ｜ 架构：**3 组 7 页工作台聚合** ｜ 开源协议：**GNU GPL-3.0**

## 1. 本版核心变更

1. **开源合规与仓库工程化**：
   - 确立 **GNU GPL-3.0** 开源许可（`LICENSE`）与第三方声明（`THIRD_PARTY_NOTICES.md`）。
   - 移除闭源授权占位模块 `core/license/`，将 `core/integrity.py` 升级为开源核心模块摘要自检。
   - 支持**任意目录名克隆**（`XingShu-Toolbox` 等）直接运行 `main.py`、测试套件与 PyInstaller 打包。
   - 补齐 `README.md`、`SECURITY.md`、`CONTRIBUTING.md`、`CHANGELOG.md`、`pyproject.toml`、`requirements-dev.txt` 及 `.github/workflows/ci.yml` + Issue 模板。
2. **极简 3 组 7 页工作台与视觉精修**：
   - 导航收敛为 **总览 / 硬件加速 / 系统维护** 3 组 7 页，旧收藏页自动映射迁移。
   - 侧栏卡片（`#NavBrandCard`）、全局搜索（`Ctrl+K`）、高对比度边框与滚动贴合指示条、`FlowLayout`、`ToggleSwitch`、`EmptyStateWidget` 与待重启横幅队列。
3. **新增与升级能力**：
   - 系统与去臃肿页新增一键去臃肿工作台、启动项/计划任务/右键菜单与文件健康检测。
   - 清理页新增 C 盘大文件与目录透视扫描（含符号链接防护）。
   - 设置与装机页新增 WinGet 装机常用运行库面板。
   - CoreX 与电源调度集成场景向导及轻量帧抖动探测。

## 2. 目录结构与页面布局

- **总览**：`dashboard`（首页总览）
- **硬件加速**：`dlss`（显卡与游戏）、`power`（电源与调度）、`network`（网络加速）
- **系统维护**：`tweaks`（系统与去臃肿）、`cleanup`（清理与大文件）、`settings`（设置与装机）

## 3. 验证清单（以实测命令结果为准）

- 核心摘要检查：`python tools/gen_integrity.py --check`
- 测试与安全门禁：`python tests/run_all.py --quick`
- 构建与无头自检：`python tools/build.py --both --selftest`（预期 `[SELFTEST] built=7 failed=0`）
- 只读 CLI：`--version`、`--status --json`、`--integrity --json`、`--rollback-report --json`、`--doctor --json`

## 4. 已知限制

- 部分系统底层修改需 Windows 10/11 管理员权限（已统一由 `core/admin.py` 与 `core/ui.py::confirm` 拦截）。
- NVIDIA 驱动 DRS 数据库受新版驱动签名保护限制时，如实报告写入被拒并保留只读提示，不静默假报成功。
- 非 NVIDIA 显卡（AMD/Intel）仅提供硬件枚举与 Gamma 色彩调节，不写入厂商私有驱动参数。
