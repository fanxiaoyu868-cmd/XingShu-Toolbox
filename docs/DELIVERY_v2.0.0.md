# 星枢工具箱（原 烬工具箱）v2.0.0 交付文档

> 本文件是当前版本（v2.0.0）正式交付说明；`DELIVERY_v1.3.0.md` 与 `DELIVERY_v1.2.106.md` 保留为历史版本记录。

**本版定位**: 公益免费版本地定版（v2.0.0，品牌焕新「星枢工具箱」）  
**产物构建时间**: 以 `dist/BUILD_INFO-*.json` 的 `built_at` 为准  
**当前源码 HEAD**: 以 `.gate-stamp.json` 的 `head` 为准（每次全量门禁写回），产物与源码同构由 `verify_artifact_ledger` 证明  
**交付目录**: `dist/星枢工具箱/星枢工具箱.exe`（默认目录版 onedir）与 `dist/星枢工具箱.exe`（单文件版 onefile），桌面入口 `星枢工具箱.lnk`  
**产物校验和**: 权威指纹见仓库根 [SHA256SUMS.txt](../SHA256SUMS.txt)

---

## 一、v2.0.0 核心变更总览

1. **品牌与视觉徽标焕新**
   - 应用显示名升级为 **`星枢工具箱`**，版本号 **`v2.0.0`**（`__init__.py`、`core/app.py`、`tray/tray_manager.py`、`build.spec`、VersionInfo、`tools/build.py` 与 `tools/sync_shortcut.py` 统一派生；保留内部包名 `chudong_toolbox` 与 `%LOCALAPPDATA%\烬工具箱\` 用户数据目录以无缝兼容既有配置、日志与备份）。
   - 重新绘制 Win11 Fluent 风格矢量图标 [app.svg](../assets/icons/app.svg)（深空几何圆角矩形 + 钴青六边形枢环 + 四芒星核心），并多分辨率打包为 `assets/app.ico`（16–256px），同步嵌入 `exe` 与桌面快捷方式。

2. **P0/P1 缺陷修复与回退闭环**
   - 修复 `modules/health/verify_audit.py` 对 `tcp_global_status()` 的布尔返回值误用 `.get("optimized")` 崩溃缺陷。
   - 补齐 `modules/network/panel.py::_master_optimize` 管理员门禁与二次确认窗。
   - 新增 `modules/sched/msi_mode.py::restore_msi_backups()` 并将 `sched_msi_mode` 接入 `restore_all()` 与单模块 `"tweaks"` 回退。
   - 清理全仓 61 处静默 `except ...: pass` 至 **0 处**（`tools/audit_except.py`），并将 `verify_result_contract.py` 的 `R3` 棘轮基线收紧至 `73`。

3. **巨型面板拆解与索引收敛**
   - 将 `modules/dashboard/`、`modules/network/`、`modules/settings/`、`modules/power/` 四大巨型面板按 Mixin 模式拆解为聚焦子模块（每文件均保持 `<=350` 行），并严格维持 `verify_ui_confirm`、`TestPanelWiring` 与 `test_autostart_optin` 静态约束。
   - `modules/capabilities.py` 补充注册 `tweaks.registry_tweaks`（30 项）与 `tasks.engine`（16 项），能力注册表覆盖共 `107` 项 `TweakDef`。

4. **Fluent UI 与交互体验升级**
   - 暗/浅双主题引入无边框下划线 Fluent `Pivot` 页签，内联 `_InfoCard`/`_MonitorTile` 字号样式收归 QSS ID 槽位。
   - `MainWindow` 侧栏新增 `248px ↔ 72px` 手动折叠开关与 `<1180px` 自动响应式收折（悬停显示完整 Tooltip）。
   - `TweakPanel` 新增快捷状态筛选条（全部 / 已应用 / 未应用 / 高风险）与 150ms 搜索防抖；服务、网络端口、启动项与 Appx 列表全部接入 150ms `QTimer` 防抖；`MsiPanel` 全面切换 `SectionCard`。

5. **后端现代化（网络 / 系统 / 电源 / MSI）**
   - 网络：Netsh 拥塞控制默认采用 Win11 推荐 `cubic`；过时 `tcp_tweak` 与 `65535` 窗口标记 `[传统兼容]` 并默认移出 `master_optimize(include_legacy=False)`；DNS 测速改为 2 次并发采样取中位数；Hosts 写入前增加冲突条目预览确认。
   - 系统：批量优化与一键游戏模式新增「应用前建还原点」可选联动；明确 `fse` 全局禁用全屏优化的 Win11 DirectFlip/AutoHDR 警示；Appx 清理清单扩展 `WebExperience` / `CrossDevice` / `MixedReality.Portal` 等组件；首页新增「降低防护状态」只读轻量高亮条。
   - 电源 & MSI：为 8 套 `POW_PLANS` 全部补齐参数化 `PROFILES` 兜底；基于 `powrprof.dll` 原生读写替换重复 `powercfg` 子进程写入并扩充 `HETERO_POLICY` / Boost / ASPM 对比展示；MSI 设备列表自动过滤虚拟设备与桥片并显示推荐策略筛选。

---

## 二、验证基线要求

- `tests/run_all.py --quick` 全量单元测试与静态门禁全部通过（含 `verify_ui_confirm`、`verify_ui_geometry`、`verify_artifact_ledger`、`verify_result_contract`、`verify_no_dead_symbols`、`verify_backup_key_ownership`、`verify_cli_imports_packaged`）。
- `tools/audit_except.py` 报告 `silent = 0`。
- `tools/build.py --both --selftest` 产出双形态 `dist/星枢工具箱/` 与 `dist/星枢工具箱.exe` 并通过无头自检与桌面快捷方式同步。
