# 交付说明 v1.2.72（2026-10-04 夜间批次）

> 这一版是**当前完整形态**：F1–F6 框架改造收口 + 已验证模块全部迁移保留 +
> 10-04 当天登记的 12 条缺陷（ISS-076 … ISS-087）修完。
> 上一版见 `DELIVERY_v1.2.71.md`（P3 无头 CLI）。
>
> **本文里的"计数"一律给出现场数法，不抄数字**（ISS-061/068 的教训：抄进第二份文档的数字必然滞后）。
> 唯一钉住的数字是**页面数 14**与**无头命令数**——它们由注册表与 `CLI_COMMANDS` 单一来源派生。

## 1. 这一版在整体路线里的位置

框架层（F1–F6）与产品层（14 页 + 备份/回滚/审计）都已经完成迁移，**没有留在半成品状态的功能**。
本轮的改动集中在三处：

| 主题 | 内容 | 台账 |
|---|---|---|
| 备份与回滚的可信度 | 备份键**归属表**（谁写的键谁能还），回滚报告里点名"无主键" | ISS-076 |
| 契约棘轮还债 | `Result` 口径补齐（宽 except 必须留痕、结果字面量走 `Result`） | ISS-068 等 |
| 按外部工具对照自家代码 | 调度页能效分档 + 一键方案；跨处理器组拒绝绑核；P/E 判据方向纠正 | ISS-085 / 086 / 087 |

对照对象的完整评估（能参考什么、逐项结论、**有意不做的四类及理由**）在
`docs/PEERS_BENCHMARK.md` §6，不在此重复。

## 2. 目录与文件结构

```
chudong_toolbox/
├── main.py                     打包入口（sys.path / 控制台隐藏，是打包承重结构，勿动）
├── __init__.py                 __version__ 的**唯一来源**（快捷方式、BUILD_INFO、--version 都读它）
├── core/                       框架层：不认识任何具体功能
│   ├── app.py                  QApplication + 主窗 + 导航（页面由 F1 注册表派生）
│   ├── framework/
│   │   ├── registry.py         F1 页面注册表：导航顺序的唯一声明处
│   │   ├── descriptor.py       PageDescriptor / NavGroup
│   │   ├── write_txn.py        F2 写事务：备份 → 写 → 回读比对 → 失败逆序回滚 → 落审计
│   │   ├── capability.py       F3 能力索引（这台机器上哪些事做得了，为什么做不了）
│   │   ├── lifecycle.py        F4 生命周期（会话进入/退出、退出回切）
│   │   ├── bootstrap.py        F5 启动装配 + CLI 分派入口
│   │   └── cli.py              F6 无头只读命令面（命令清单的权威 = CLI_COMMANDS）
│   ├── paths.py                用户数据目录：**永不返回相对路径**（取不到就抛，不猜）
│   ├── cpu_topology.py         CPU 拓扑（能效等级 / 处理器组），只读
│   ├── result.py               Result(ok,msg,noop,extra) + 边界校验
│   ├── restore_point.py        写系统前的还原点
│   ├── ui.py / taskrun.py / log.py / admin.py / jsonstore.py …
├── modules/                    功能层：一页一包，包内 manifest.py 声明页面元数据
│   ├── <页>/manifest.py        这一页是什么（标题/副标题/图标/搜索别名）
│   ├── <页>/engine.py           纯逻辑 + Win32/命令行调用（**不导入 Qt**）
│   ├── <页>/panel.py           界面：只做控件与回调，判据都在 engine
│   ├── backup_ownership.py     备份键归属表（AST 从各模块现推，不手抄）
│   └── tweaks/                 声明式 TweakDef（注册表/服务/视觉效果…）
├── tests/                      run_all.py（套件）+ test_*.py（单测）+ verify_*.py（门禁）
├── tools/                      build.py / sync_shortcut.py / walk_pages.py / agent 侧脚本
├── docs/                       交付说明、验收清单、同类对照、派工历史
├── ISSUES.md                   缺陷台账（唯一权威，含分级标准与执行禁令）
├── STATUS.md                   计划动作（只列"计划"，缺陷不在这里）
└── SHA256SUMS.txt              dist/ 双形态产物的指纹（入库）
```

**分层铁律**（改代码前必读，`AGENTS.md` §7）：`engine` 不得导入 Qt；`panel` 不得自己算判据；
任何改变机器状态的写必须走 F2 或自带备份 + 回读；读不回来的东西不许改。

## 3. 核心功能点与典型使用路径

14 页的清单以注册表为准：

```bash
"$PY" -c "import sys;sys.path.insert(0,'..');from chudong_toolbox.core.framework.registry import descriptors;[print(p.title,'—',p.subtitle) for p in descriptors()]"
```

下面按"**进哪页 → 做什么 → 看到什么 → 怎么回退**"列典型路径，只列有代表性的。

### 3.1 首页总览
看硬件与环境摘要（核/线程来自 `core/cpu_topology`）、监控显卡索引、
以及每次操作的**前后对照**（"这趟到底改成了什么"直接摆在结果里）。

### 3.2 显卡与游戏优化（DLSS / 驱动预设 / PSO / 显卡伪装）
- 扫游戏库（Steam / Epic / 注册表 / 固定盘）→ 选中游戏 → **换 DLSS DLL 版本**：
  写之前先备份原 DLL，界面上给"还原"入口；版本读自 DLL 的文件版本资源。
- **PSO 缓存清理**：两种模式分开措辞——勾选"移入回收站"与不勾（**永久删除**）
  的确认框文案不同，且永久删除走 `danger=True`（ISS-079 修的就是这里）。
- 驱动预设（NVIDIA DRS）：能写、能读回，但**落盘与否以"新会话读回"为准**，
  本机 DRS 第三方保存被驱动拒绝（`STATUS.md` §6.1，已定调不再投入）。

### 3.3 应用调度（本轮改动最多的一页）
1. 进程列表（可筛选）→ 选中目标进程 → 面板读它的**当前**优先级/亲和性并显示。
2. 核心网格：AMD 按 **CCD** 分组（同 CCD 共享 L3），Intel 混合架构按**能效等级**分组
   （数值大 = 性能核，判据出处见 `core/cpu_topology.classify_cores` 的文档引用）。
3. 一键方案：「只选性能核（等级 255）」/「…·腾出 CPU 0」——本机 AMD 显示为「只选CCD 0」。
   只有一组时按钮**禁用**并说明原因（不显示一个没有对应事实的动作）。
4. 优先级 / I/O 优先级 / 内存优先级各自可单独改；改前原值落盘，「恢复原始设置」按 pid 回写；
   进程已退出时**如实失败**，不假装恢复成功。
5. **跨处理器组（>64 逻辑线程）的机器不提供核心绑定**：网格不画，只显示理由
   （编号是组内编号 + 掩码读不回 ⇒ 绑的可能不是点的核）。见 `STATUS.md` §6.6。

### 3.4 显卡色彩
Gamma Ramp / 数字振动。**取不到每台设备的原始曲线就一台都不写**（ISS-048 的守卫），
且失败原因写成"没有恢复依据"而不是"失败"。

### 3.5 系统优化 / 系统服务 / 电源方案 / 系统清理 / 网络加速
- `tweaks`：声明式 TweakDef，每项自带"做什么/后果/是否需重启"，批量走场景档。
- `services`：分组预设 + 常见服务 + 完整列表；写 starttype 前先读回原值。
- `power`：方案列表/激活/导出导入/克隆 + 智能匹配 + 前后对照 + 隐藏项解锁（写前先建自己的备份）。
- `cleanup`：删除目标来自白名单，且**每一项都必须是绝对路径**（ISS-082：
  环境变量缺失时相对路径会让"清理 NuGet 缓存"删到运行目录）；取不到路径就**不清**，
  而不是猜一个。
- `network`：DNS / TCP / 网卡高级属性 / QoS，含网络重置；游戏会话退出时按开关回切。

### 3.6 体验微调 / 后台与遥测 / 逆向工具箱
键鼠与桌面细节、隐私与计划任务、以及自用向的解包/重打包（带"仅自用"免责说明）。

### 3.7 设置（备份、配置档、驱动盘点）
- **回滚报告**：列出每个备份存储里的条目；`--rollback-report` 同一份数据。
  报告现在会点名**无主键**（有备份记录但代码里找不到写它的模块）与"归属表读不出来"
  两种情况——读不出来时 `ok=False`，不静默当成"没有无主键"（ISS-076）。
- **驱动盘点与导出**：`pnputil /enum-drivers` 只读列出第三方包，选中后可导出驱动包
  （实测单个 NVIDIA 显示包 2.58 GiB ⇒ 不提供"全部导出"顺手动作，且写前查目标盘余量）。
- **配置档**：导出本机优化组合 → 对照别人给的档（分"会改动 / 已相同 / 本机没有 /
  需管理员 / 读不出依据"五桶）→ **只有对照过才允许应用**，应用只改"会改动"桶，
  单项失败不回滚已应用项（这条语义在结果里明说）。

### 3.8 无头只读命令面（不开界面、不导入 Qt）
命令清单的权威是 `core/framework/cli.py::CLI_COMMANDS`，现场数法：

```bash
"$PY" -c "import sys;sys.path.insert(0,'..');from chudong_toolbox.core.framework.cli import CLI_COMMANDS as C;print(len(C),C)"
```

要点：`--status --json` / `--list --json` / `--timer measure --json` / `--drivers --json` /
`--rollback-report --json` / `--profile-export|plan` / `--export-audit`。
`verify_cli` 门禁会**全枚举**这些命令逐条跑（含"不许导入 Qt"的判据），
并对每条 `--json` 断言 rc=0、纯 ASCII、可 `json.loads`（ISS-070 修的就是"只枚举顶层命令"的盲区）。

## 4. 交付形态

- **onedir 为正式形态**（`dist/烬工具箱/`），onefile 由 `JIN_ONEFILE=1` 显式点名，两种都构建。
- 关闭 UPX；带 Windows 版本资源（文件版本 = `__version__`）。
- 每次构建产出按形态隔离的 `BUILD_INFO-*.json`，并把双形态指纹写进 `SHA256SUMS.txt`。
- 桌面快捷方式只同步 Description（版本号唯一来源仍是 `__init__.py`）：
  `"$PY" tools/sync_shortcut.py --check` 用于门禁。

## 5. 验证记录（本轮）

| 层 | 命令 | 结果 |
|---|---|---|
| 全量套件 | `"$PY" tests/run_all.py --all` | SUITERC=0（单测与 verify 数量见输出尾行，勿抄进本文档） |
| HEAD 干净解包 | `"$PY" tools/verify_head_clean.py` | PASS（解包跑通全量单测 + 无未跟踪残留） |
| 界面遍历 | `"$PY" tools/walk_pages.py` | `pages=14 built=14 failed=0 dead_button_pages=0`，退出码真实（ISS-081 修的就是它以前恒 0xC0000409） |
| 测试文件形状 | `"$PY" tests/verify_test_file_shape.py` | 6 项 PASS，扫描 `tests/` 全部脚本、违规 0（ISS-084 扩了覆盖面） |
| 真机往返 | `"$PY" tests/verify_live_sched_color.py` | 全 PASS，含**真亲和性掩码往返**（本轮补，此前该门禁只写优先级却自称验过真 Win32） |
| 产物态 | `"$PY" tests/verify_cli.py`（对 `dist/` 双形态）+ `CHUDONG_SELFTEST=1` 两种形态 | 见 §6 |

**门禁的判别力怎么证明**：本轮每条新判据都配了"已知坏形状"的阳性对照，并做了
**12 处变异反证**（M1–M5、N1–N3、P1–P4，脚本留在会话侧未入库），每处先 `ast.parse`
校验变异合法、跑完按字节还原核对 SHA。其中两处值得单独记：

- **P2（`groups` 写死 1）只有合成拓扑抓得到**——本机是单处理器组，写死与推导结果相同；
- **M5（真机上掩码少算一位）是在 LIVE 门禁层变红的**，不是单测层。

## 6. 产物态验证与指纹

**构建**：`tools/build.py --both --selftest`（2026-10-04 21:55:44），两形态都成功并部署：

| 形态 | 入口 | 规模 | 构建期自检 |
|---|---|---|---|
| onedir（正式） | `dist/烬工具箱/烬工具箱.exe` | 3,321,203 bytes（目录 81 个文件 / 约 0.08 GB） | `[SELFTEST] built=14 failed=0` |
| onefile | `dist/烬工具箱.exe` | 34,697,523 bytes | `[SELFTEST] built=14 failed=0` |

`dist/BUILD_INFO-{onedir,onefile}.json` 均为 `version=1.2.72`、`built_at=2026-10-04T21:55:44`。
构建收尾清理旧残留，释放 0.48 GB（`dist/` 只保留最近一份）。

**指纹的唯一权威是仓库根的 `SHA256SUMS.txt`**（本次两条：onefile 与 onedir 各一条，含字节数）。
**文档一律引用该文件，不在此抄完整哈希**——重建即变，抄进第二份文档必然滞后
（ISS-061/068/086 同族教训）。

**产物态门禁**（源码态绿不代表产物绿，v1.2.71 那轮就吃过这个亏，见 ISS-062）：

| 门禁 | 结果 |
|---|---|
| `tests/verify_cli.py`（源码 + onedir 产物 + onefile 产物三形态） | **93 项 PASS / 0 FAIL，SKIP 0**；覆盖面行明写"实际跑过 3 种形态" |
| 构建期 `CHUDONG_SELFTEST`（两种形态各一次） | 均 `[SELFTEST] built=14 failed=0` |
| `tools/walk_pages.py` | `pages=14 built=14 failed=0 dead_button_pages=0`，退出码 0 |
| `tests/run_all.py --all` | SUITERC=0（全日志 `grep -c FAIL` = 0） |
| `tools/sync_shortcut.py --check` | 已指向 onedir 且标签为 v1.2.72 |

**冻结产物独有的一条实证**：`--drivers --json` 在产物里读到 44 个第三方驱动包、
`--rollback-report --json` 读到 12/12 个备份存储、`--list --json` 56 项能力
—— 这些数字来自**跑 exe**而不是跑源码，是"打包没漏模块"的直接证据。



## 7. 已知限制与 TODO

**限制（都是判定出来的，不是漏的）**

1. **跨处理器组的机器不提供核心绑定**（`STATUS.md` §6.6 / ISS-085）：读不回就不改。
2. **NVIDIA DRS 第三方写入被驱动拒绝**（§6.1）：预设能应用但不落盘，判定以"新会话读回"为准；
   已定调不再投入，接手者勿重复排查。
3. **nvapi 结构体偏移是本机标定值**（§6.2/§6.3）：换驱动版本需重标，`EnumSettings` 本机恒不可用。
4. **本机零杀毒**（Defender 被拆除）：因此**任何交付说明都不写"已验证无杀软误报"**——
   没有那个判据的观测面。打包产物是否被第三方杀软误报，只能由使用者在装有杀软的环境验。
5. **`docs/ACCEPTANCE_v1.2.50.md` 仍有若干 SKIP 行**：多为环境不具备（需长时间独占采样、
   需等到点触发、本机仅 1 张物理 GPU），以及**高风险路径没有逐项人工点检**——
   这一条必须由用户在可回滚环境执行，AI 不代跑 `--live`。
6. 配置档"应用"允许部分生效（失败步骤不自动回滚），语义写在结果与界面提示里。

**TODO（`STATUS.md` §5 是唯一清单，这里只说优先级）**

1. **调度预设持久化**（把"哪一组核心 + 三档优先级"存成命名方案）：分组口径已在
   `engine.preferred_group`，缺的是存储 + **拓扑指纹**（核心编号按机器变，换机照套就是绑错核）。
2. 「开机自动按方案绑核」的规则引擎：**有意不做**（进程级状态不落盘 ⇒ 自动改动没有恢复落点）。
3. 关内核隔离 / 内存时序电压 / PBO / 内置下载中心：**有意不做**，理由逐条写在
   `docs/PEERS_BENCHMARK.md` §6 与 `STATUS.md` §5。
4. 开机自启是否安装：等用户拍板（会写用户「启动」文件夹）。

## 8. 诚实边界（这一版哪些话我不能说）

- **P/E 判据方向**：本机是 AMD（EfficiencyClass 全 0、单组），方向对不对**在本机测不出来**；
  依据是微软文档原话 + 合成拓扑测试（ISS-087）。
- **跨组拒绝**：同上，没有真跨组硬件，只有合成拓扑证据。
- **`--timer scan` 的"原本不存在 ⇒ 创建后删除"分支**：只有 mock 证据（ISS-069）。
- **产物态**：`SHA256SUMS.txt` 只覆盖当次构建的两个产物；换机器重新构建不保证同指纹
  （PyInstaller 内嵌路径与时间戳）。
- 本轮**没有**为了赶交付放宽任何门禁：门禁变红时改的是代码或口径说明，不是基线数字
  （唯一一次动基线是 ISS-083 的 R3 110→109，收紧口径导致，同笔写明归因）。
