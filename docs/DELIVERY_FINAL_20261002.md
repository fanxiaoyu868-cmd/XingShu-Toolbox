# 烬工具箱 · 最终交付说明（2026-10-02 首发，2026-10-03 12:56 跟到 v1.2.70）

> 交付版本 **v1.2.70**。22:15 定版后连续落了 v1.2.67 / v1.2.68 / v1.2.69 / v1.2.70 四版（见 §9、§10）。**本文件只留不随版本漂移的事实**（目录结构、功能与使用路径、方法论、遗留决定）；单测数、门禁数、指纹一律以 `tests/run_all.py` 现场输出与 `SHA256SUMS.txt` 为准——同一份数字抄进第二份文档必然滞后，本轮已经为此改过三次。本轮（自 v1.2.52 新框架首批落地起）到 10-02 为止的全部工作。
> 单版本细节在 `DELIVERY_v1.2.56 ~ v1.2.66.md` 里，本文件是**总账**，不重复它们的推理。

---

## 1. 产物与指纹

| 形态 | 路径 | 用途 |
|---|---|---|
| onefile | `dist/烬工具箱.exe`（30,677,594 字节） | 单文件分发、拷走即用 |
| onedir | `dist/烬工具箱/烬工具箱.exe`（3,204,282 字节） | 启动更快、便于替换资源 |
| 指纹 | **`SHA256SUMS.txt`** | 产物指纹的**唯一权威来源**，文档一律引用它、不硬编码 SHA |
| 入口 | 桌面快捷方式 `烬工具箱.lnk` | Description 版本号由 `tools/build.py` 部署出口自动同步 |

两形态均离线自检 `built=14 failed=0`（offscreen + `CHUDONG_SELFTEST=1`）。

## 2. 最终目录结构

```
chudong_toolbox/
├── main.py / __init__.py（版本号唯一源）/ build.spec / requirements.txt
├── core/                    20 个模块：config log jsonstore backup_store registry
│   │                        admin subproc taskrun worker multistep restore_point
│   │                        tweak_panel ui theme icons cpu_topology app
│   └── framework/           新核心框架五层（本轮重写的地基）
│       ├── descriptor.py    F1 页面/能力描述符
│       ├── registry.py      F1 注册表（NAV_LAYOUT + manifest 派生打包清单）
│       ├── write_txn.py     F2 带原值备份的守卫写事务
│       ├── capability.py    F3 能力索引（一键游戏模式的步骤表来源）
│       ├── lifecycle.py     F4 退出回切 / 启动对切
│       └── bootstrap.py     F5 启动装配
├── modules/                 29 个功能模块目录，11 个成页（无 __init__.py，是命名空间包）
├── tray/                    托盘与 HypoMux
├── tests/                   6 套单测 + 25 个 verify_* 实测脚本 + run_all.py 入口
├── tools/                   build.py / ai_lock.py / walk_pages.py / sync_shortcut.py / …
├── docs/                    ACCEPTANCE / DELIVERY_v* / DISPATCH_* / REPORT
└── AGENTS.md HANDOFF.md STATUS.md ISSUES.md README.md PLAYBOOK.md SHA256SUMS.txt
```

规模：**206 个 .py / 46,352 行**（产品 167 文件，测试与工具 39）。

## 3. 核心功能要点与典型使用路径

| 功能 | 入口 | 关键实现 | 一条判据 |
|---|---|---|---|
| 一键游戏模式 | 首页 →「一键开启游戏模式」 | `modules/capabilities.py` 步骤表由 F3 `steps_for()` 给出 | 三步标题恒为 电源方案 / Win32 调度 / 网络加速 |
| 每游戏深度配置 | 首页 → 游戏模式卡 | `modules/gamesession` | 退出必回切（F4 + `restore_all`） |
| 显卡与游戏优化（DRS / K 模型 / 锁频） | 性能优化 → 显卡与游戏优化 | `modules/gpu/nvdrs`、`nprofile` | 写前必有原值快照，读不回原值就**拒绝写** |
| 应用调度（亲和性/优先级/CCD） | 性能优化 → 应用调度 | `modules/sched` | 只作用于自选进程，改前落 `sched_state.json` |
| 显卡色彩（Gamma Ramp + AMD 饱和度） | 性能优化 → 显卡色彩 | `modules/color` | 首次应用前自动存原始曲线；桥不合规**只报状态不假装成功** |
| 系统优化 / 服务 / 电源 / 清理 / 网络 | 系统优化分组 | `modules/tweaks` 等 | 全部走 F2 `WriteTxn`，失败步数不计入 `applied` |
| 场景档（电竞/会议/静音） | 首页 | `modules/scenes` | 复用原子能力，不另起实现 |
| 逆向工具箱 | 工具箱 → 逆向工具箱 | `modules/revkit` | 只做包结构解析，重打包永不原地覆盖；页顶有发布口径声明 |
| 变更审计 / 备份区 / 配置导出 | 设置 | `modules/audit`、`core/backup_store` | 每条写系统都留可导出时间线 |
| 系统健康（含 SMART） | 设置 → 系统健康 | `modules/health.read_probes` | 只读探测，任一失败降级 `unavailable` 不抛 |

**用户数据目录**（本轮收口，见 §5）：`%LOCALAPPDATA%\烬工具箱\`（快照/审计/日志/状态）
与 `%APPDATA%\JinToolbox\config.json`（配置）。

## 4. 验证总账（2026-10-02 实跑）

| 层 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `"$PY" tests/run_all.py` | **452/452 OK**（skipped=1，6 个 test_*.py） |
| 全部门禁 | `"$PY" tests/run_all.py --all` | 单元测试 PASS + **19 个 SAFE verify 全 PASS**（另 6 个 LIVE 需 `--live`；脚本共 25 个） |
| 干净解包 | `"$PY" tools/verify_head_clean.py` | HEAD `eb09498` 解包后跑通全量单测 |
| 页面走查 | `"$PY" tools/walk_pages.py` | 14/14 页、0 未接线按钮 |
| 交付版实机 | 双击 `烬工具箱.lnk`（ShellExecute 走 .lnk） | 起的是 onedir 版、**单进程**、标题栏 v1.2.70；色彩页两行状态实机确认 |
| 缺陷台账 | `ISSUES.md` | **59 项：fixed 57 / wontfix 2 / open 0** |

本轮新增的**防复发门禁**（每条都做过反证，即"故意把产品改坏，看它是否变红"）：

- `verify_backup_before_write.py` —— 有硬写原语却拿不到原值备份的函数，直接失败（收掉 ISS-047/048/049 那一族）。
- `verify_user_data_absolute.py` —— 用户数据目录**绝不许是相对路径**（静态 + 阳性对照 + 删掉 `LOCALAPPDATA` 后 import 全仓 167 模块 + 常量绝对性）。
- `verify_acceptance_readonly.py` —— 验收清单 §9/§10/§11A 三节首次有可复跑判据。
- `verify_tests_isolated.py` —— 单测前后真实用户目录逐字节不变。
- `build.py` 出口两道 —— 交付说明存在性、快捷方式标签同步（只替换版本段，不覆盖别人的标语）。

## 5. 本轮修掉的两个缺陷（细节见对应单版本说明）

- **ISS-055（v1.2.65）**：色彩页把「有没有 AMD 适配器」排在「桥合不合规」前面 ⇒
  非 AMD 机器上桥校验结论**永远不显示**，验收清单里"指错文件必须被拒"这条照做也做不出来。
  抽成不依赖 Qt 的纯函数，两行各自独立；验收第 11 节拆 A 段（任何机器可验）/ B 段（需 AMD 机器）。
- **ISS-056（v1.2.66）**：34 处 `os.environ.get("LOCALAPPDATA", "") or ""` 在变量缺失时拼出
  **相对路径** ⇒ 色彩/服务/网络/VBS/DRS 的**回滚快照**会静默落到进程工作目录。
  新增 `core/paths.py` 作唯一入口（兜底链每档要求绝对），全部收口。

## 6. 已知限制（不要当成已解决）

1. **AMD 驱动写入至今一次都没跑通过**（§11B）。本机 NVIDIA RTX 4060 Laptop，
   `has_amd_active()` 恒 False。已验的只有"桥缺失/不合规时如实拒绝"。**需要一台 AMD 机器 + 人眼**。
2. **验收勾选表 12 行里 8 行仍是 SKIP**，每行都写明了原因。其中 §8 多卡监控在本机
   **做不出鉴别力**（4 个 DISPLAY 是同一张卡），硬点只会得到假 PASS，所以宁可空着。
3. ~~ISS-057~~ **已于 v1.2.68 修复**：`env_dir` 收口 APPDATA/TEMP/ProgramData；删除类目标**刻意保留** `isabs` 守卫并进 allowlist，因为换成绝对兜底反而会扩大删除范围。
   已核实**非破坏性**（`startup.py:75`、`scanner.py:155/199` 都有 `is_dir` 守卫），
   最坏是"功能静默不生效 / 展示路径是假的"。发现于交付窗口内，不在最后一小时做跨模块改动。
4. 第三方桥 `amd_color_bridge.dll` **不入库**，运行时可选加载（Maintainer 的判断，我同意）。
5. `dist/` 下累计 5 个 `*_old_*` 旧产物目录未清（可回滚副本，删除属破坏性动作）。
6. 派工两张单（`docs/DISPATCH_20261002.md` 任务 F/G）**均未送达，且 G 已不可能送达**：
   写单时 Maintainer 正在跑用户另派任务且流式输出（此时灌文本会被丢），而 Maintainer 当晚被卸载。
   ⇒ 本轮核心开发全部由我完成，这点如实记；工单文件保留作审计，不再当作「已派出」。
7. **跑测试会动用户配置**仍是已知边界：verify 脚本按设计使用真实 `%APPDATA%`，
   23:22 那轮之后真实 `config.json` 从 24 键变 25 键（新增 `advanced_defender=False`）。
   写入的是新功能默认键、无破坏，但不粉饰。

## 7. 后续待办

| 优先级 | 事项 | 需要谁 |
|---|---|---|
| 高 | 一台 AMD 机器执行 §11B（驱动饱和度真变化 + 复位） | 用户/硬件 |
| 高 | ISS-057 收口（扩 `core/paths.py` 到 `env_dir()`，门禁扩到 APPDATA/TEMP 一组） | 我，或按任务 F 由 Maintainer 复核后我改 |
| 中 | 人工在交付版 GUI 上把 §1–§8 走一遍并签字 | 人手 |
| 中 | `revkit` 要不要真开关（需要 F1 导航门控 + 设置页复选框 + 回归，三件齐了才加键） | **用户拍板** |
| 低 | 清理 `dist/*_old_*`（保留最近一份作回滚） | **用户点头** |
| 低 | 投递任务 F/G 并评审两个 agent 的产出（别混进已定稿交付包） | 我 |

## 8. 与游戏开发产物的隔离

本轮全程未引用、未修改、未依赖 `<workspace>\造梦八荒\game` 的任何代码、依赖或资源；
两边目录、构建脚本、验证流程完全独立。烬工具箱的构建只走 `tools/build.py` + `build.spec`。

## 9. 22:15 之后又落的两个版本（交付窗口内继续开发）

| 版本 | 内容 | 提交 |
|---|---|---|
| **v1.2.67** | **P0 高危正确性债**：ISS-058（一键恢复用中文子串判成败 ⇒ 能报假成功）、ISS-059（"读不到"被渲染成"你还没优化"，根因在 `read_value` 吞掉所有 OSError）、新门禁 `verify_no_string_success`（R1/R2/R3 + 扫描生成的 allowlist + 阳性对照）、Defender 护栏（默认关、四处真实读取、fail-closed） | `d802ca8` `262925d` `37e106e` `67fb1f3` |
| **v1.2.68** | **ISS-057 同族收口**：`env_dir()` 覆盖 APPDATA/TEMP/ProgramData/SYSTEMROOT；其中 `_config_path` 是本族唯一"读错位置"而非静默不生效的点。台账回到 **0 open** | `6e728ae` `c72297b` `4a0fe97` |

**这一段的元教训已写进本机记忆（验证方法论第 19 条）**：给 STATUS/README 补版本行时，
脚本只断言了锚点唯一、没断言载荷非空，于是插入的是空行却打印了 `[OK]`——
v1.2.66 那一行因此在两张表里缺失、跟着发布了两个版本，直到本轮才被发现并补回。
现在补行脚本带载荷断言 + 文件字节增长量校验。

## 10. 下一轮主线（已批准的计划，未开工部分）

P1 契约收口（`core/result.py` 的 `Result` dataclass + `TweakDef.__post_init__` 运行时校验 +
AST 棘轮，基线 `{"ok":` 402 只许降）→ P2 交付形态（关 UPX / 补 VERSIONINFO / **onedir 转正**）
→ P3 无头 CLI（`--status --json` 先行，可把验收表 4 行变全自动、3 行半自动）→
P4 能力扩展（powercfg `.power` 导入导出 → pagefile → pnputil 只读先行）→
P5 配置档与全量回滚报告。

**引擎/语言结论：不换。** 依据与"何时该重议"的四个触发条件写在计划文件
`lunar-harbor-lamprey.md`（Maintainer 会话计划目录）里；一句话版：真正不可替代的是
实测标定的互操作布局（`_NvProfile` size=4116、`gpuSupport` 实占 4 字节而文档写 32）
与 433 项单测 + 25 个门禁，不是那 52 个 Qt 符号。
