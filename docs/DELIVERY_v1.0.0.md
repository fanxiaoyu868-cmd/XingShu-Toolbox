# 星枢工具箱 v1.0.0 交付说明

> 版本：`v1.0.0`（对外 **v1.0**） ｜ 架构：**3 组 7 页工作台聚合** ｜ 开源协议：**GNU GPL-3.0**

## 1. 本版核心变更

1. **版本体系统一为 v1.0（`1.0.0`）**：
   - 本地 `__init__.py`、`pyproject.toml`、协作文档及 GitHub Release 标签统一收敛至 `v1.0.0`（SemVer 兼容 PyInstaller `VERSIONINFO` 四段与文档一致性门禁）。
2. **代码清理与卫生修复**：
   - 清除 26 个文件共 47 处向纯文本 Qt 控件裸露的 `**...**` Markdown 标记。
   - `tests/_env_guard.py` 增加 `atexit` 自动清理测试沙箱；删除零引用 `assets/icons/utilities.svg`；更新旧 `JinToolbox/1.0` User-Agent 为 `XingShu-Toolbox/1.0`。
   - 清理旧品牌遗留构建产物（`dist/烬工具箱*`，117.67 MB）与 `%TEMP%` 泄漏缓存（68.65 MB）。
3. **UI 布局精修与截图刷新**：
   - 首页修正「4 步引导」文案、取消伪高亮主按钮、底排 Bento 调至 `5:4:4` 伸展比、装机工具改 `5×2` 均分布局、补健康列表空态引导。
   - 清理页去除 `"Clean"` 文本占位并消除扫描文案矛盾；去臃肿页收敛重复筛选下拉框至芯片条；自动隐藏空/`就绪` 冗余状态行。
   - 使用真实 Windows 字体重新渲染 `assets/screenshots/*.png`。
4. **《三角洲行动》合规优化与 CPUSetSetter 风格单核监控**：
   - 新增 `modules/champion/df_readiness.py`（严格遵守 ACE/SGuard 红线，不改 `.ini`、不读写内存、不注入）：10 项一站式备战合规体检、Overlay/录屏进程排查及安全 Defender 游戏目录排除项管理（读回核验 + 审计）。
   - 新增 `modules/sched/core_load.py` 与 `core_load_widget.py`：基于 `NtQuerySystemInformation(8)` 零依赖实时单核负载/停泊（Parked）可视柱图。
   - `core/tweaks_meta.json` 扩展至 26 项游戏与系统关键元数据。
5. **含 post-v2.2.0 全部已入库升级**：
   - WinGet 升级预览/批量静默升级与 JSON 清单导入导出、Win11 Paint/Notepad AI 与 `WSAIFabricSvc` 去臃肿、Dry-Run 预览弹窗、`release.yml` 自动发布工作流、`README.en.md`。

## 2. 验证清单

- `python tools/gen_integrity.py --check`
- `python -m unittest discover -s tests -p "test_*.py"`
- `python tests/verify_cli.py` / `verify_ui_geometry.py` / `verify_ledger_consistency.py` / `verify_result_contract.py` / `verify_no_dead_symbols.py`
- `python tools/build.py --both --selftest`（预期 `built=7 failed=0`）
