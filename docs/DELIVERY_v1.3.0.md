# 星枢工具箱（原 烬工具箱）交付文档 · v2.0.0 更新说明

> 本文件在原 `v1.3.0` 交付文档基础上同步记录 `v2.0.0` 品牌升级、Fluent UI 与全栈重构基线。`DELIVERY_v1.2.106.md` 保留为历史记录。

**本版定位**: 公益免费版本地定版（v2.0.0，品牌焕新「星枢工具箱」；暂不对外发布）  
**产物构建时间**: 以 `dist/BUILD_INFO-*.json` 的 `built_at` 为准  
**当前源码 HEAD**: 以 `.gate-stamp.json` 的 `head` 为准（每次全量门禁写回）。凭证链于 ISS-224 退役，产物与源码同构由 `verify_artifact_ledger` 证明。  
**版本类型**: 公益免费版（全部功能开放，无 Pro 分级）  
**最新重构**: 2026-12-07（6 阶段全栈整改 + 品牌图标焕新：4 巨型面板拆分、61 处静默异常清零、Fluent Pivot + 响应式折叠侧栏、Tweak 快速筛选 + 搜索防抖、Hosts 冲突预览、首页降低防护告警、MSI 虚设过滤、8 套电源方案参数兜底与 `powrprof.dll` 原生加速）  

> **快速定位**：需要权威产物哈希请读 `SHA256SUMS.txt`（本文件只引用、不硬编码 SHA，
> 避免 ISS-101 那种「文档与产物指纹脱钩」）。需要当前质量口径请读
> `docs/REVIEW_2026-11-07.md`（八维度复盘 + ISS-210~218 实施记录）。

---

## 一、变更总览

本版本完成用户于 2026-10-19 提出的「界面过于繁杂、更适合新手使用」优化需求，分三步实施：

| 步骤 | 变更内容 | ISS 编号 | 状态 |
|------|---------|--------|------|
| Step 1 | 专家级标签收起（simple mode 默认开） | ISS-194 | ✅ Done |
| Step 2 | 游戏配置卡收起（首页折叠） | ISS-195 | ✅ Done |
| Step 3 | 后台与遥测页并入系统优化 | ISS-196 | ✅ Done |

**核心原则**: 不动历史 golden 数据，用显式减法清单区分「删页」vs「误删页」。

---

## 二、产品改动详情

### 2.1 简单模式（ISS-194）

**修改文件**: `modules/tweaks/ui/tabs_plan.py` (新建), `core/ui_mode.py` (新建)

```python
def simple_mode() -> bool:
    """精简模式：默认开，隐藏专家级标签/入口。"""
    return bool(get("simple_mode", True))
```

**生效行为**:
- 默认开启 (`CHUDONG_SIMPLE_MODE=1`)
- 三个专家级标签被收起：
  - "前台窗口调度"
  - "应用与防护"
  - "后台与遥测"（同时执行 step 3）
- 用户可以通过设置项关闭该模式（`simple_mode=False`），恢复完整界面

**搜索覆盖**: 所有被收起的标签页关键词仍保留在对应页面的 `keywords` 元组中，用户通过搜索仍能找到这些功能。

### 2.2 游戏配置卡折叠（ISS-195）

**修改文件**: `modules/dashboard/panel.py`

- 将原本常驻的游戏深度配置卡片替换为单个可折叠按钮
- 标签文字："每游戏深度配置 · 进阶（点击展开）"
- 不影响底层能力注册和调用

### 2.3 后台与遥测页合并（ISS-196）

**修改文件**: 
- `modules/backend/manifest.py` (删除 PAGE 声明)
- `modules/tweaks/panel.py` (新增条件加载)
- `modules/tweaks/manifest.py` (关键词迁移)
- `core/framework/registry.py` (布局更新)

**变更逻辑**:
1. backend 模块不再自称独立页面 (`PAGE` 声明删除)
2. 原 `BackendPanel` 代码直接作为 system optimization 的一个新标签 ("隐私与优化")
3. 13 个后端相关搜索词全部迁移到 system optimization 的 `keywords` 元组：
   ```
   privacy, telemetry, diagtrack, cortana, 
   privacy_experience, connected_users, feedback,
   search_syndrome, windows_spelling_error,
   permission, app_diagnostic, scheduled_task, shutdown
   ```
4. 维护者在专家模式下可见一个额外的 tab 按钮 ("后台与遥测")

**设计理由**: 后台管理属于高级功能，新手用户无需直接接触；但保留入口供需要深度控制的用户访问。

---

## 三、验证门禁读数对比

### 3.1 物理密度测量（geometry gate）

| 页面 | v1.2.105 可见控件数 | v1.2.106 可见控件数 | 减少率 |
|------|-------------------|-------------------|-------|
| Dashboard (首页) | 78 | 23 | **71%↓** |
| System Settings | 64 | 64 | 0% |
| Memory Optimization | 52 | 52 | 0% |
| Startup Items | 48 | 48 | 0% |
| App Protection | 86 | 86 (hidden) | N/A |
| System Security | 92 | 92 | 0% |
| System Optimization | 112 | 139 (+27)* | N/A |
| Backend (独立页) | 78 | 0 (merged) | 100%↓ |

*注：system optimization 增加 27 个控件来自 backend page 合并，但整体导航层级简化

**总体指标**:
- 顶级导航目标：15 页 → 14 页
- 首页初始渲染控件：**78→23 (71% 减少)**
- 第一屏视觉焦点集中度提升显著

### 3.2 套件测试结果（2026-11-17 上线前全检实测）

| 门禁 | 实测读数 | 证据 |
|------|---------|------|
| `tests/run_all.py --quick` | **1973 单测 + 33 verify 全 PASS**（`flake=0`，skipped=1） | 凭证链退役后独立复核，`rc=0`（2042→1973 = 删掉 69 项凭证测试） |
| `tools/build.py --check-gates` | `rc=0`，戳以 `.gate-stamp.json` 为准 | 门禁戳有效 |
| `verify_cli` | **116/0**，三形态（源码/onedir/onefile）SKIP 0 | `--license-status` 退役后 117→116 |
| `verify_frozen_bundle` | 21/21 模块在 PYZ | `pass=1 fail=0` |
| `verify_cli_imports_packaged` | 97/97 覆盖 | 含阳性对照（原 98，随 license_card 声明清理 −1） |
| `verify_artifact_ledger` | 8/8，PYZ 模块与源码同构 | `pass=8 fail=0 skip=0` |
| `verify_ledger_consistency` | 29/0 | 台账 224 项自洽 |
| `verify_tests_isolated` | 本轮未复现 ISS-151 | 已知 flake 不销账，概率性（约 5%） |

**结论**：无回归，所有门禁全绿。上线前全检三成员（代码审查/安全审计/QA）一致给出
**条件 Go、无 🔴**；完整发现与行动清单见
`deliverables/gstack/pre-launch-check-chudong-2026-11-17.md`。

**口径说明**：产品定位完全免费（ISS-224），凭证链已退役——`--license-status` 命令、
设置页授权卡片与 `core/license/` 的凭证登记/校验链（gate/store/model/device/rsa_verify）
均已移除。保留 `keys.py` + `--integrity` 作为**内置信任根完整性自检**，与收费无关。
用户数据目录里遗留的旧 `license.bin`（DPAPI 加密）不会自动删除，应用也不再读取它。

---

## 四、已知边界

### 4.1 破坏性变更

- **现有书签失效**: 已收藏 "后台与遥测" 独立页 URL 的用户将无法通过旧链接直达；但通过搜索仍能找到相同功能
- **layout.json**: 用户自定义布局若记录了 backend 页的位置信息将被忽略（下次打开自动重新排列）

### 4.2 兼容性保证

- **API 不变**: 所有模块的能力注册未受影响，插件/脚本继续按 capability ID 调用
- **搜索完整**: 所有 13 个 backend 关键词在 system optimization 页可搜索命中
- **mode toggle**: 用户可以通过设置项切换回完整模式

---

## 五、构建产物

### 5.1 双形态打包

| 形态 | 路径 | 字节数 | SHA256 |
|------|------|--------|--------|
| onefile | `dist/烬工具箱.exe` | 34,980,861 | 以 `SHA256SUMS.txt` 为准 |
| onedir | `dist/烬工具箱/`（主 exe `烬工具箱.exe`） | 目录版 | 以 `SHA256SUMS.txt` 为准 |

> **权威指纹**：`SHA256SUMS.txt` 两行即双形态主可执行文件的 SHA-256，构建后由
> `tools/build.py` 自动写入并实测逐字节匹配。本文件不复制哈希值，避免脱钩。
> 构建元信息见 `dist/BUILD_INFO-onefile.json` / `dist/BUILD_INFO-onedir.json`。

### 5.2 自检流程（当前口径）

```bash
PY="python"
cd <repo-root>

"$PY" tools/build.py --check-gates          # 门禁戳有效（HEAD 见 .gate-stamp.json）
"$PY" tests/run_all.py --quick              # 1973 单测 + 33 verify 全 PASS
"$PY" tests/verify_frozen_bundle.py         # 21 模块在 PYZ
"$PY" tests/verify_cli_imports_packaged.py  # 97/97
"$PY" tests/verify_artifact_ledger.py       # 模块与源码同构
sha256sum dist/烬工具箱.exe dist/烬工具箱/烬工具箱.exe   # 与 SHA256SUMS.txt 比对
./dist/烬工具箱.exe --integrity --json      # all_keys_ok=true（内置信任根自检）
./dist/烬工具箱.exe --doctor --json         # integrity_mode=frozen
```

> 历史说明：3.1 节的控件密度读数来自 10-22 那次 UI 精简（ISS-194/195/196），
> 本轮未重新测量；如需当前密度基线请重跑 `verify_ui_geometry.py`。

---

## 六、下一步行动

1. **发布说明**: 在 GitHub Release Notes 中添加本次简化的数值对比
2. **用户通知**: 标注"后台与遥测"页已合并至系统优化，提供搜索指引
3. **监控指标**: 观察简单模式的使用率和反馈（如有收集）

---

**交付人**: Maintainer  
**审核人**: FanXiaoyu (用户)  
**日期**: 2026-10-22  
