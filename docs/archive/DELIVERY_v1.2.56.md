# 交付说明 v1.2.56（2026-09-28）

> 覆盖 **v1.2.53 → v1.2.56 四个版本**（上一份交付说明停在 `DELIVERY_v1.2.52.md`，
> 中间三版只留了提交信息与 `STATUS.md` 时间线，没有独立交付说明——本文件补齐）。
> 基线：HEAD `ecbc92c`，`__version__ = 1.2.56`，工作树干净。
> 作者：Maintainer（本模块负责人）。§4 的每一项都是**本次实跑输出**，不是转抄。

---

## 1. 这四版落到了什么

| 版本 | 提交 | 作者 | 内容 |
|---|---|---|---|
| **v1.2.53** | `ce07c8c` `84990da` `8ad3335` `af7e8c2` `f7bd246` `9e053c7` | Maintainer | **F3 能力索引**（`core/framework/capability.py` + `modules/capabilities.py`）接管 `oneclick.game_mode()` 步骤表；**ISS-045** netsh 全局档首次启用前落原文快照、关闭时不再谎称"已还原"；**ISS-046（P1）** 读回不符那一步改为必须回滚（此前错值永久留在系统里，44 个已迁站点共用该窗口）；**ISS-043** F2 记账键改 `(备份键, 别名)` 复合；**ISS-041** 存量清零；`run_all --all` 由反向选择改白名单；新增 `tools/walk_pages.py` |
| **v1.2.54** | `4b5c77f`（Maintainer）`536759e`（Contributor） | Maintainer / Contributor | 场景三档步骤表收口到能力索引（`scene_capability_ids`）；`diagnose` 推荐项与能力索引对齐并附 `capability_ids`；首页新增 **A/B 优化评分** `modules/dashboard/ab_score.py` |
| **v1.2.55** | `9416302`（Maintainer）`3de5602`（Contributor） | Maintainer / Contributor | `tweaks/gpu` 分层：`df_presets` 拆出数据表 `gpu/_tables.py`、`nvdrs` 拆 `_api` / `_nip_io`；新增**只读系统健康探针** `modules/health/engine.py` + 设置页入口；`dist/*_old*` 清理 |
| **v1.2.56** | `ecbc92c` | Maintainer | 三页 + 一解锁：`modules/sched`（应用亲和性 / 优先级 / CCD 调度）、`modules/color`（Gamma Ramp 亮度对比度伽马振动 + 可选 AMD ADL 饱和度）、`modules/revkit`（PyInstaller 解包 / 导出 / 重打包）、`modules/power/unlock.py`（隐藏电源项解锁，走 F2） |

**核心框架五层（F1~F5）现状**：`core/framework/` 下 `descriptor.py`(F1) / `write_txn.py`(F2) /
`capability.py`(F3) / `lifecycle.py`(F4) / `bootstrap.py`(F5)。F2 已被 v1.2.56 的新代码
自发采用（见 §4 的审查记录），说明这层的约束是**能被后来者顺着写对的**，不只是把旧账还清。

---

## 2. 最终目录与文件结构

```
chudong_toolbox/                 # 仓库根即 Python 包（上级目录作 pathex）
├── main.py                      # 只留 sys.path 与 hide_console_windows，其余交给 F5
├── build.spec                   # manifest 由 NAV_LAYOUT 派生；panel/engine 由磁盘派生；硬校验
├── __init__.py                  # __version__ = "1.2.56"
├── core/                        # 18 个顶层模块 + framework/ 五层
│   ├── framework/               # descriptor / registry / write_txn / capability / lifecycle / bootstrap
│   ├── app.py                   # 主窗口：导航/懒加载/搜索全部读 F1 注册表
│   └── tweak_panel.py admin.py registry.py config.py worker.py …
├── modules/                     # 27 个子包（14 个带 manifest 的页面 + 13 个支撑包）
│   ├── dashboard/ dlss/ sched/ color/ tweaks/ services/ power/ cleanup/
│   ├── network/ experience/ backend/ revkit/ settings/ feedback/   ← 14 页
│   ├── capabilities.py oneclick.py scenes/ diagnose/ health/ audit/ audio/
│   ├── desktop/ privacy/ peripheral/ gpu/ gamesession/ scheduler/ tasks/ system/
│   └── tweaks/rt/              # 注册表微调分组（_game/_system/_privacy/_common）
├── tray/tray_manager.py
├── assets/icons/ assets/network/
├── tests/                       # test_unit / test_framework / test_highrisk / test_v1256_modules
│                                #  + 18 个 verify_*（run_all.py 白名单编排）+ _env_guard.py
├── tools/                       # ai_lock.py build.py verify_head_clean.py walk_pages.py
├── docs/                        # 派工单 / 交付说明 / 实机验收清单 / 审查报告
├── ISSUES.md STATUS.md HANDOFF.md AGENTS.md README.md PLAYBOOK.md SHA256SUMS.txt
└── dist/                        # 产物（不入库）：烬工具箱.exe + 烬工具箱/；指纹见 SHA256SUMS.txt
```

Python 源码合计 **198 个文件 / 43,186 行**（不含 `dist/`、`__pycache__`、`.local-config/`）。

---

## 3. 核心功能要点与典型使用路径

1. **一键游戏模式**（首页）→ `oneclick.game_mode()` → F3 `steps_for(game_mode_capability_ids())`
   依次跑「电源方案 → Win32 调度 → 网络加速」，单项失败不影响其余，分步结果 + 一条审计。
2. **场景档**（首页场景卡片）→ `scenes` 三档步骤表同样由 `scene_capability_ids()` 给出；
   进入/离开游戏由 `gamesession` 自动应用与回切（F4 生命周期负责退出时的还原）。
3. **诊断 → 推荐**（首页「一键诊断」）→ `diagnose` 只读探针给出 `REC_*` 建议，
   建议项携带 `capability_ids`，点"应用推荐"即复用同一批能力，不再复制一份调用。
4. **A/B 优化评分**（首页）→ `dashboard/ab_score.py` 汇总优化前后指标，供判断某项是否值得留。
5. **电源项解锁**（电源方案页）→ `power/unlock.py`：先落持久备份（备份失败即**拒绝改动**），
   再逐项 `WriteTxn` 写 `Attributes` + 回读校验 + 失败逆序回滚；「恢复」按钮走同一事务形态。
6. **显卡色彩**（显卡色彩页）→ Gamma Ramp 路径全平台可用，写前存原始曲线、可完整还原；
   AMD 饱和度需用户自备桥 DLL（**仓库不内置第三方二进制**），缺 DLL 时如实显示"不可用"。
7. **应用调度**（应用调度页）→ 进程亲和性 / CCD / 优先级，只依赖 `ctypes` + 标准库。
8. **逆向工具箱**（逆向工具箱页）→ 选定 exe → 解析 CArchive → 导出条目 → 替换条目 → 重打包；
   **拒绝原地覆盖输入文件**，写完回读校验条目数。
9. **系统健康探针**（设置页）→ `modules/health/engine.py` 全部探测为只读（只读 PowerShell、`nvidia-smi --query-gpu`、注册表查询），不改系统。
10. **一键恢复**（设置页）→ `restore_all` 按 `(tweak_id, 别名)` 索引磁盘备份；
    这就是为什么 `GOLDEN_RT_KEYS` 要把这些键钉死——改一个键等于让用户已有备份失效。

---

## 4. 验证记录（2026-09-28 18:28–18:36 实跑）

```
PY="python"
cd <repo-root>
```

| 检查 | 命令 | 实测输出 |
|---|---|---|
| 全量门禁 | `"$PY" tests/run_all.py --all` | `Ran 332 tests ... OK`；`单元测试: PASS`；`verify 脚本: PASS` |
| 开发树无头自检 | `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 "$PY" main.py` | `[SELFTEST] built=14 failed=0 pages=[]` |
| **已部署产物**自检 | `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 ./dist/烬工具箱.exe` | `[SELFTEST] built=14 failed=0`，RC=0 |
| 产物自检的副作用 | 跑前后行数对比 | `change_audit.jsonl` **128 → 128（0 新增）**；`jin.log` 仅 +4 行（主题/启动/轮询/自检汇总），**无任何系统写入** |
| 逐页走查 | `"$PY" tools/walk_pages.py --dead-ok` | `WALK PASS pages=14 built=14 failed=0 dead_button_pages=0` |
| 产物指纹 | `SHA256SUMS.txt` 头部 | `版本: v1.2.56  生成时间: 2026-09-28 14:20:38`（**SHA 只在这一份文件里，文档不抄**） |
| 缺陷台账 | `grep -o '\*\*fixed\*\*\|\*\*open\*\*\|\*\*wontfix\*\*' ISSUES.md` | 42 fixed + 1 wontfix，**0 open** |
| 与游戏工程隔离 | `grep -rIn "造梦\|bahuang\|godot\|\.tscn\|res://" --include=*.py --include=*.spec --include=*.json --include=*.txt .` | **0 命中**（仅两份文档在陈述这条边界，不在扫描范围内） |
| 无第三方二进制入库 | `find . -iname '*.dll' -o -iname '*.exe' -o -iname '*.pyc'`（排除 dist/pycache） | **空** |

**对 v1.2.56 新代码的交叉审查结论**（负责人职责，逐文件读过写入路径）：
- `power/unlock.py`：**先落持久备份、备份失败即拒写**、复合护栏键 `("power_settings", path)`
  （沿用 ISS-043 约定）、逐项回读校验 + 回滚闭包；提权闸在面板层 `is_admin()`，
  符合 F2「不做 admin/confirm」的边界。
- `color/engine.py`：写 Gamma Ramp 前存原曲线；**找不到原值不猜默认**（注释写明传全 0 会黑屏）；
  第三方桥 DLL 不内置，只按「显式路径 → 配置项 → `%LOCALAPPDATA%`」查找，缺了就报不可用。
- `revkit/engine.py`：重打包 `src == dst` 直接拒绝；写完回读校验条目数。
- `sched/engine.py`：`ctypes` + 只读 `winreg` 查询，写入走 F2。

---

## 5. 已知限制（诚实清单）

1. **`revkit` 发布口径已定（T117，2026-09-29）**。保留为**自用与可回滚研究**工具，
   不作为对外主打能力；**禁止用于未授权软件逆向**。工程实现合规（不内置他人二进制、
   不原地覆盖）；页面顶部已有 Disclaimer，config `revkit_enabled` 默认 True。
2. **AMD 饱和度在多数机器上不可用**：依赖原作者编写的 `amd_color_bridge.dll`，仓库不内置。
   没有该 DLL 时该子功能显示"不可用"——这是设计选择，不是 bug，但用户预期需管理。
3. **`walk_pages.py` 的截图不验字形**：offscreen 平台无中文字体，PNG 里 CJK 全是方框。
   它验的是"页面能否构建 + 按钮是否接线"；字形渲染由产物无头自检与实机验收清单覆盖。
4. **ISS-045 残留**：本机 `netsh int tcp show global` 现为 Windows 默认值，
   09-27 事故前的自定义值**无快照可查**（快照机制是事故之后才加的）。用户若曾手工调过需自行确认。
5. **F3 与 TweakDef 两套并存**：`oneclick` / `scenes` / `diagnose` 已走能力索引，
   但单页的 tweak 卡片仍直调 `TweakDef.apply`（`core/tweak_panel.py:135`）。
   派生的 `tweak:<id>` 能力目前没有 UI 消费者——收敛是下一步，不是已完成。
6. **`dist/` 不入库**：产物本体只在本地，跨机会话之间**唯一可信的产物指纹是 `SHA256SUMS.txt`**。
7. **交付说明曾滞后三个版本**（本文件补的是 v1.2.53~56）；快捷方式 Description 曾停在 v1.2.55，
   已于 2026-09-28 刷新为 v1.2.56（Target / Arguments / WorkingDirectory / IconLocation 四项逐字未变）。

---

## 6. 后续待办（按价值排序）

1. ~~拍板 `revkit` 的去留与发布口径~~ **已定（T117）**：保留为自用/研究，禁止未授权逆向。
2. **把单页 tweak 卡片收敛到 F3 能力索引**：让 `tweak:<id>` 成为唯一执行入口，
   `TweakDef.apply` 退化为能力注册时的适配层——消掉 §5.5 的双轨。
3. **`color` 的 AMD 路径给一个可交付的桥**：要么由用户可获取的渠道提供 DLL 与校验值，
   要么在页面上把"需要自备桥 DLL"做成显式引导而不是不可用状态。
4. **`ab_score` 的指标来源补只读探针**：目前评分依赖的字段仍有 `health`/`gpu` 两套读法，
   统一到一个只读快照层可避免两处取值不一致。
5. **交付说明自动化**：`tools/build.py` 部署时顺带校验"当前版本是否已有 `DELIVERY_v<ver>.md`"，
   没有就报失败——把这次的人为滞后变成结构性不可能。
6. **`verify_write_txn_live` 扩到 rt/\* 与 power/unlock 的真实往返**：现在只覆盖探针键，
   新增的电源解锁是 HKLM 多键写入，值得有一条与它同形的真机回滚验证。

---

## 7. 交付后补记（同日 18:45，Maintainer）

§4 之后继续做交叉审查，撞出一个 **P1 真缺陷并已修复**：

**ISS-047** —— `modules/sched` 的「改动前快照」只在勾选 CPU 亲和性时才落盘，而
`restore(pid)` 完全依赖那份快照。用户只把进程调成「高」优先级时：写入生效、审计记录，
但没有任何原值落盘，此后点「恢复」得到「没有该进程的改动前快照（可能未用本工具改过）」
——工具改的东西，工具自己恢复不了，只能等进程退出。v1.2.56 为该模块写的 36 项测试
全是常量与只读枚举，没测 `apply()` 的快照路径，所以四条门禁当时全绿。

修法是让快照覆盖四种改动中的任意一种，并把「快照写失败」升级为**拒绝改动**
（与 `power/unlock.py` 同一条规矩）。回归 4 项**先红后绿**：修前 3 项红，修后 36/36。

同时把 v1.2.55 的 `tweaks/gpu` 分层做成**可证伪的等价性结论**（此前只有"测试没红"这种弱证据）：
AST 比对函数体逐字相同（`df_presets` 6/6、`nvdrs/_api` 10/10）、模块级常量完整值相同、
旧 import 路径下 14/14 与 11/11 个名字全部仍可解析 ⇒ 那次 739+159 行的拆分确认零行为变化。

同轮再撞出一个 **ISS-048（P1）**，与 ISS-047 同族：`color.apply()` 丢弃了
`snapshot_original()` 的返回值，于是 `read_original()` 被驱动拒绝或 `_save_state()` 落盘失败时
照样执行 `SetDeviceGammaRamp` ⇒ 用户得到一台被改过、本工具**恢复不了**的显示器，而同模块的
`restore()` 对没有快照的设备是明确拒写的——这条规矩只写在了恢复侧，没写在应用侧。
修法是两侧对齐：只写「`_load_state()` 里确认有原始曲线」的设备，其余如实报
「取不到原始曲线，已拒绝改动」。回归 3 项**并做反证**：临时把守卫改成 `no_backup = []`
⇒ 2 项立即红，恢复后 39/39（不反证的守卫等于没守卫）。
`modules/health` 与 `modules/dashboard/ab_score` 一并审过：前者三段 PowerShell 全是
`Get-*`、后者无写操作也无字符串判成功，两处干净。

### 7.1 升成一族来扫（ISS-049，P1）

前两个不是孤立事故，形状都是**「取不到原值 / 快照写失败，却照样改系统」**。
于是写脚本把全仓扫了一遍：列出「函数体内有硬写入原语（`write_value` / `SetValueEx` /
`DeleteValue` / `SetDeviceGammaRamp` / `SetPriorityClass` / `netsh` …）却没有任何备份动作」
的 **31 个函数**，逐个复核——多数是底层原语（备份在调用方，属预期命中），顶层动作函数
只剩一处：**DNS**。

`set_dns()` 原先直接 `netsh interface ip set dns … static`，改前不记录、`restore_all()` 的
网络栈七步里也没有 DNS ⇒ 用户手工配的企业/自建 DNS 一次误点就丢，只能靠记忆重建。
同模块的 `tcp_tweak` / `afd_tweak` / `ndis_tweak` 都有「首写为准 + 落盘失败抛错」的备份，
DNS 是唯一漏掉这条规矩的写路径。

补齐四件事：`get_dns()`（走 PowerShell 属性名，**不用** `netsh show dns`——它的列名随系统
语言变化，解析必中英二选一失败，而「读不到原值」就等于「改完无法恢复」）、`_backup_dns()`
（首写为准，读不到原值即**拒绝下发 netsh**）、`restore_dns()` 接入网络栈还原成为第八步
（只有写回成功的条目才消费备份，失败项留着重试）、成功文案显示「原为 x.x.x.x，已备份」。
另加网卡名的 PowerShell 元字符防线（名字会被拼进脚本，与 `gpu_registry._validate_display_name`
同一条道理）。回归 9 项，反证：删掉 `_backup_dns` 调用 ⇒ 4 failures + 2 errors。

台账现状改为 **45 fixed + 1 wontfix，0 open**（§4 那行的 42 是本节之前的数字，保留不改）。
复跑：`Ran 348 tests ... OK`、`run_all --all` 全 PASS、走查 14/14 页 0 死键。
本轮三笔产品代码修复（ISS-047/048/049）合计改变了行为，收尾按 **v1.2.57** bump 并重建双形态。

⚠ **产物漂移提醒**：`dist/` 仍是 09-28 14:20 那次构建（SHA 见 `SHA256SUMS.txt`），
**不含** ISS-047 / ISS-048 / ISS-049 三笔产品代码修复。桌面图标启动的是旧产物。
收尾会 bump 版本并重建双形态，届时以新的 `SHA256SUMS.txt` 为准。
