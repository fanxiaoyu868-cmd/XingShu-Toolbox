# 烬工具箱框架路线图（合并版）

> 合并自两份独立规划，**以 Claude 规划为主干**、GPT(Codex) 规划并入对应阶段：
> - Claude：《烬工具箱源码扫描与框架规划》（四期：分层棘轮 → 基础件下沉 → 模块契约 → 按需扩展）
> - GPT：《烬工具箱框架规划-v1.2.78》（`<workspace>/codex/烬工具箱框架规划-v1.2.78.md`：模块契约化 + F6 OperationRunner + core/platform 适配器 + 打包图）
>
> 状态：**一期已完成**（2026-10-07，提交 `261e0fb`，ISS-110）；二期进行中（ISS-111）。
> 本文档是下一步重构的**单一事实源**；执行每期后回填状态与验证证据，不在这里抄数字。

## 0. 共识（两份规划一致的结论，不重复论证）

1. **不重写**。F1 页面注册表 / F2 写事务 / F3 能力索引 / F4 生命周期 / F5 启动编排已存在且被门禁钉住，演进不推倒。
2. **strangler 式渐进**：每期独立交付、带门禁与回归，不做大爆炸目录搬迁。
3. 硬规则不变：写前备份、读不到≠不存在、回滚失败保留证据、结果契约（禁止恒真 `ok`）、AI 不跑 `--live`。
4. 不引入新 GUI/DI/ORM 框架（GPT §7，采纳）。

## 1. 分层目标（Claude 分层 + GPT 职责表合并）

```text
入口层    main.py / tray                      只做接线与组装
应用层    core/app, core/framework (F1–F6)    框架协议；禁止 import modules
页面层    modules/*/panel.py                  只收集输入/显示状态/投递任务
服务层    modules/*/engine.py 等编排           业务编排；禁止 import panel
基础层    core/（result/paths/registry/…）    通用件；禁止 import 任何上层
```

GPT 的两条补充并入使用：
- **core/platform（GPT P3，采纳进三期）**：Windows 适配器按资源组织（registry/services/power/process/filesystem/command/system_info），迁移条件 = 已被 ≥2 个模块复用的逻辑（GPT 的防过度设计闸，采纳）；`fsutil.is_reparse_point` 是既有正确样例。
- **domain/usecases 拆分（GPT P1）**：并入三期"壳卡拆分"，只对 dashboard/settings/power/network 五个大页执行，不全仓铺开。

## 2. 已完成：一期（Claude 第一期 + GPT E 的依赖方向部分）

| 项 | 内容 | 证据 |
|---|---|---|
| 分层棘轮 | `tests/verify_layering.py`：R1 base→上 = 0（零容忍）/ R2 app→svc = 2 / R3 app→entry = 1 / R4 svc→page = 3，只降不升 | 27 条实测违规边 → 6 条 |
| 依赖倒置 | `core/framework/hooks.py` + `modules/runtime_bindings.py`（20 绑定，惰性工厂，返回模块对象保 sys.modules 打桩语义）；lifecycle 12 处 / cli 7 处导入改走注册表 | test_highrisk 打桩用例零改动通过 |
| 打包派生 | `build.spec::_bindings_hiddenimports()`（AST 派生计算名 + 磁盘硬校验）；`verify_cli_imports_packaged` 目标集合同步扫 bindings | 冻结版 `--version` / `--rollback-report` rc=0 |
| 键闭合测试 | `tests/test_layering.py`：源码引用键 == 登记键，未登记报错可诊断，重复登记当场抛 | 4 项 |

## 3. 进行中：二期（Claude 第二期 + GPT P3 的适配器思想）

**目标**：库与业务分离。tweaks 不再同时是基础库和业务模块。

| 项 | 状态 | 说明 |
|---|---|---|
| `core/tweaks_kit.py`（TweakDef / backup_value / restore_value / reg_state / run_elevated_if_needed 下沉） | **本次交付** | 只依赖 base 层；`modules/tweaks/engine.py` 转为 re-export 兼容层（`rollback_report` 按属性名读 `_BACKUP_PATH`、旧路径 import 零改动）；页面动作 `open_device_manager`/`open_dxdiag` 留在 tweaks（属业务） |
| 5 个外部引擎改从 kit 导入（audio/desktop/peripheral/privacy/tasks） | **本次交付** | 入边方向改为向下；tweaks-internal（rt/、win32sched、ui/）暂留兼容层，随三期 manifest 收口再并 |
| 测试打桩目标迁移 | **本次交付** | `test_highrisk`(3) / `verify_write_paths`(1) / `test_unit`(1) 的桩从 shim 改打 kit——桩必须打在函数对象真正所在处 |
| Windows 适配器收敛（GPT core/platform） | 未开始 | 三期执行：先盘点 ≥2 模块复用的逻辑（powercfg/服务/子进程封装），只迁有第二消费者的 |

## 4. 三期（Claude 第三期 + GPT P0/P1/P2 合并）

按依赖顺序重排为三步（原 Claude 三期 + GPT 的 OperationRunner 在此合流）：

1. **F6 OperationRunner（GPT 首张任务卡，采纳为三期第一步）** —— ✅ **已完成（2026-10-07，ISS-112）**
   - `core/framework/operation.py`：`OperationDescriptor` + `OpStep`（before/read_before/do_write/restore/read_back+expect 成对）+ `execute()` 固定管线（管理员 → 确认 → dry-run → 委托 F2 WriteTxn 备份/写/读回/回滚 → 审计旁路 `audit_ok` 可见 → `Result`）+ 操作注册表（id 冲突即抛）。
   - 四结果（正常/拒绝/读回失败回滚/审计旁路）+ dry-run 三判据 + 注册表语义 = `tests/test_operation_runner.py` 16 项。
   - 样板：`win32sched` 预设操作声明式接入（与 `apply_preset` 逐点同构）——**只登记，无执行入口**；结果走 `Result`，零新增 R2b 契约债。
   - 后续迁移（GPT 阶段 B）：~~电源解锁~~ ✅（`power/unlock.py` 并行入口，动态步骤=构建期工厂）｜~~网络栈~~ ✅（2026-10-08：`optimizer.py` 六→五族注册表开关接入，**fastopen 刻意排除**——其状态函数不在 STATUS_FNS=游戏档可开关集合里，进操作等于悄悄扩集合；`test_network_operation.py` 8 项，步骤表即打桩缝）｜~~服务族~~ ✅（2026-10-08：`services.py` `build_group_operation`/`run_group_operation`，读回校验与失败回滚是旧 `apply_group` 没有的增量；`test_services_operation.py` 9 项，打桩缝=backup_store 落盘原语 `S.save_backup`）。**阶段 B 三族全部完成**；面板切换（解锁/网络/服务组改走 run_* 入口）属独立提交，待用户在真实使用中各验证一次。
   - 与 Claude 三期"统一模块契约"的关系：OperationDescriptor 就是那个契约的执行侧；TweakDef→Capability 收口在其上做视图（Claude 原案），`_RISK_MAP` 与回退路径随之消灭。
2. **manifest 统一** —— ✅ **已完成（2026-10-08，ISS-113）**：新增 `ServiceDescriptor`（`core/framework/descriptor.py`），31 个模块全部落地声明（17 新建 + 14 页面 manifest 追加 PAGE/SERVICE 并存）；门禁 `tests/verify_service_manifest.py` 把 **每条字段变成双向机器判据**（写原语/文件原语/外命令/备份/管理员/编排/操作注册表），命令式写走显式登记表；`build.spec` 的 manifest 数量硬校验口径随之改为"含 PAGE 声明的 manifest"。
   - 后续若让 CLI 或能力编排按 id 消费 `SERVICE`（例如 `--list-modules`），必须把服务型 manifest 也加进 hiddenimports（同一条 AST 派生规则），否则冻结版缺模块。
3. **壳卡拆分**（GPT P1 收窄版）：dashboard/settings/power/network/sched 五页，先抽无 Qt 的 domain/usecases，Panel 只留 UI；页面退出清理改注册 F4 具名钩子。
   - ✅ **第一刀（settings/调度族，2026-10-08，ISS-114）**：`modules/settings/usecases/scheduler_jobs.py`（渲染/载荷/总开关规则/增删启停编排，无 Qt），面板六方法改为控件 + 弹窗 + 渲染，文案与分支逐点一致；判据含**干净子进程导入不得多出 Qt 模块**。
   - 后续（同页其余族，按内聚度）：~~配置档导出/对照/应用的结果渲染~~ ✅ **第二刀（2026-10-08，ISS-115）**：`modules/settings/usecases/profiles_view.py`（三份渲染 + `apply_precheck` 三条规则含提示级别）+ 面板三方法改「取控件 → run_task → 循环 addItem」｜~~健康/自检/驱动三族~~ ✅ **第三刀（2026-10-08，ISS-116）**：`modules/settings/usecases/system_views.py`（`health_rows`/`compat_text`/`driver_row`/`driver_status_text`/`export_precheck`）+ 面板四方法；既有门禁当场抓到改写丢失 `published` 变量与一条因搬家而失效的判据（证据源跟着搬到渲染链路）。**settings 页三族拆分完成** → **第四刀（power 页第一族，2026-10-08，ISS-117）**：`modules/power/usecases/panel_view.py`（频点状态/预填、解锁扫描与确认文案、隐藏项列表、还原 guard、防漂移锁间隔夹取与还原视图、徽标规则）+ 面板六处改为控件赋值 + 用例层文案 → **第五刀（power 页方案应用族，2026-10-08，ISS-118）**：`modules/power/usecases/plan_apply.py`（`builtin_result_text` 失败忽略对照、`featured_route` 四路径路由、`smart_match_text`）+ 面板三处改执行与显示 → **第六刀（network 页状态视图，2026-10-08，ISS-119）**：`modules/network/usecases/status_views.py`（HypoMux 三分支/端口行/诊断多行，空态文案与前景色同源；单行 msg 透传刻意不抽——YAGNI 防扩）+ 面板三处 → **第七刀（sched 页，2026-10-08，ISS-120）**：`modules/sched/usecases/panel_views.py`（拓扑文本七判据/进程过滤/追踪行四态——「未核对」不许当「已退出」）+ 面板三处 → **第八刀（dashboard 页，2026-10-08，ISS-121）**：`modules/dashboard/usecases/panel_view.py`（摘要四卡/监控三瓦片/GPU 卡/网络瓦片；`num_text` 搬迁；两条铁律落到字面：绝不显示假 0、装饰不许连累数据——后者被 v1.2.77 事故钉子当场抓到改写时顺序反了）+ 面板五处。**壳卡拆分五页全部完成（第八刀收官）**，三期三步全部落地。

#### 4.3 三期收官核验（2026-10-08）

- **五页面板**（净 -168 行面板代码，渲染/规则迁入 8 个 usecases 模块）：dashboard 1668→1624、settings 1389→1334、power 1036→1025、network 841→821、sched 716→678；
- **usecases 清单**（8 模块）：`settings/{scheduler_jobs, profiles_view, system_views}`、`power/{panel_view, plan_apply}`、`network/status_views`、`sched/panel_views`、`dashboard/panel_view`——全部无 Qt（各配干净子进程判据）、不 import 引擎（注入点：resolve / find_file / efficiency_classes / quality）；
- **新增测试 112 项**（三期 14 个文件）：四项验收 3 套（操作契约迁移）、声明门禁 + 单测、八刀用例层判据；单测总量 995→1127；
- **门禁抓到的真实问题**（拆分全程零"改测试迁就实现"）：published 丢失（UI 挂载用例）、spark 顺序回退（v1.2.77 事故钉子）、build.spec manifest 口径冲突（14 vs 31）、fastopen 不在 STATUS_FNS、services 引擎真实住址、feedback 命名空间包漏出覆盖面、EOL 翻动 ×1（ISS-073 同族第六次）、子进程缺 encoding；
- **遗留与边界（如实）**：五页面板仍余布局/信号/薄透传（有意保留，抽它=伪用例）；三个资源族仍是并行入口（面板切换待真实使用验证）；服务型 manifest 无运行时消费方（将来有 CLI 按 id 列能力时必须加 hiddenimports）；
- **三期完成。四期按需启动。**

## 5. 四期（Claude 第四期 + GPT P4 合并，按需）

- 只读 CLI 之外的受限写命令：**维持拒绝**（两份规划一致 + 项目文档已明示理由），除非用户改决定。
- ~~打包图自动化（GPT P4，采纳）~~ ✅ **已完成（2026-10-08，ISS-122）**：`module_bundle.py` 自声明机制（8 模块落地 16 条声明，点名具体子模块）+ `build.spec::_bundle_hiddenimports` 派生（AST 取字面量 + 硬校验磁盘）+ `verify_cli_imports_packaged` 扫描范围从 cli.py 扩到**全 modules 源码**（`_walk_lazy_imports` 通用归一化；扩围当场暴露 21 处真实缺口并全部用 bundle 认领，88/88 覆盖、0 死条目）+ **冻结包侧验证** `verify_frozen_bundle.py`（CArchive→PYZ 逐条核对，双形态产物实测 16/16 在包内；无产物显式 SKIP）。
- ~~F6 能力 CLI 化（本次实测画像后的第一项）~~ ✅ **已完成（2026-10-08，ISS-123）**：只读命令 ``--op-dry-run <操作 id> [--json]``——dry_run=True 且 confirm=None（与「受限写命令维持拒绝」完全兼容）；三条 id 路由（静态/工厂/未知拒绝）；runtime_bindings 键复用原则（同一模块路径只能被一个键引用）。
- 插件式新增工具：以三期 manifest + module_bundle 为前提，后置。
- ~~--audit-tail（审计可见性 CLI 化）~~ ✅ **已完成（2026-10-08，ISS-124）**：只读命令 ``--audit-tail [N] [--json]``（默认 20、上限 1000、非法值如实拒绝、渲染与设置页同源、空历史如实写）。
- ~~冷启动/体积测量（先测量再动）~~ ✅ **已完成（2026-10-08）**：实测 onefile --version 1.5s / onedir 0.17s（~9 倍差，杠杆=产物形态），PySide6 60.1MB 占 onedir 72% 但 excludes+_QT_DROP 已裁尽（QtSvg 在用、Qt6Core/Gui/Widgets 必需）；`opengl32sw.dll` 19.7MB 默认不裁是 v1.2.31 教训（无独显 fail-fast），JIN_SLIM=1 可选机制已存在。**结论：无需任何代码变更**——冷启动杠杆已在 v1.2.70 用「默认交付目录版」解决（README 明文化）。
- ✅ **T6 已补测（2026-10-09）**：`JIN_SLIM=1` 的真实收益量出来了 —— onedir 83.5→63.8 MiB（-23.6%）、onefile 33.2→25.9 MiB（-22.0%，包内是压缩态），冷启动只有 onefile 有可测差（--version min 802→679 ms）。顺带改掉 `build.spec` 注释里「约占 onefile 的 58%」这个混用解压/压缩两个口径的数字（ISS-135）。默认形态不变，数据与「这份数据证明不了什么」的边界见 **`docs/MEASURE_JIN_SLIM_20261009.md`**。
- ~~C1 日志可见性 API 移交~~ ✅ **已完成（2026-10-08）**：`core/log.py` 的 log_dir/log_file/tail_lines/at_least/read_tail（另一 agent 的未提交工作）经审查验收，Maintainer 补 11 项测试移交入库（e739639）；设置页「日志查看」卡片面板接线属后续。
- ~~设置页「日志查看」卡片~~ ✅ **已完成（2026-10-08，ISS-125）**：C1 面板接线落地（a2212f1）；冻结包门禁当场抓到「旧产物缺新声明模块」并随重建对齐（18/18）——P4 机制的第一次真实增长验证。
- ~~面板切换 `run_*` 入口（三资源族）~~ ✅ **已完成（2026-10-13，ISS-127）**：power 与 services 两族 apply 入口切到 `run_unlock_operation` / `run_group_operation`（全有或全无 + 失败逆序回滚 + 读回 + 审计），`tests/test_panel_f6_switch.py` 9 项判据（阳性对照：只还原面板则 6/9 变红）。**刻意不切 network**：`master_optimize` 是 8+1 步而 F6 操作只覆盖 5 个注册表族，直切会静默缩减功能。补丁 `docs/patches/2026-10-09-f6-panel-switch-power-services.patch` 经用户确认后合并（41f0010）。
- ~~转接清单 T1–T6~~ ✅ **全部终结（2026-10-13）**：T2 冻结版 dry-run 全路径实测入账（ISS-123）；T4 ledger 新增 ISS 行路径引用判据（ISS-155）；T5 `apply_drs_now` 假阳性自然消解；T6 由 Maintainer 完成矩阵实测（`docs/MEASURE_JIN_SLIM_20261009.md`）；T1 评估后不做（settings 已由前人持续抽取，剩余与活跃维护者撞车）；T3 见上条。
- ISS-151（`test_exit_chain` fast-fail 豁免桶）✅ **已闭环（8c2e229 接手落库）**：具名+具值的已知 fast-fail 登记、`suite_key()` 归一化、`tally_exit()` 纯函数锁「flake 仍算失败」、15 条测试 + 6 档变异反证。接手时修掉了在途实现的两个真缺陷（判定函数从未用文件名 ⇒ 任何文件都被判成 `test_exit_chain` 的 flake；裸名 vs 路径查表永远落空）。
- 剩余（按需）：ISS-177（系统级「保留核心」无文档化写出口，blocked；路线②反向绑核 / 路线③ powercfg 核心停车各自需单开一批）→ 面板剩余可测性（按需）。

## 6. 每期质量门槛（GPT §8，全文采纳）

1. 纯领域/用例测试不导入 Qt；`_env_guard` 仍最先导入。
2. 系统写入必须有备份、可读回必读回、失败保留恢复证据。
3. 不跑 `--live`，除非用户明确授权。
4. 全量单测 + `run_all --quick` + 页面自检 + 双形态构建。
5. 新增懒导入必须有构建期校验与冻结包侧验证。
6. `NAV_LAYOUT`/manifest 改动保持页面数、导航、收藏、搜索同源。
7. 高风险行为"证据 + 结果"，不把未执行说成成功。

## 7. 变更记录

| 日期 | 事件 | 提交/台账 |
|---|---|---|
| 2026-10-07 | 一期完成：分层棘轮 + hooks 注册表 + 打包派生 | `261e0fb`，ISS-110 |
| 2026-10-07 | 二期完成：tweaks_kit 下沉 + 兼容层 + 5 引擎改向 | `cb5e0c7`+`2393233`，ISS-111 |
| 2026-10-07 | 三期第一步完成：F6 OperationRunner + 样板登记 | ISS-112 |
| 2026-10-09 | 三期第三步收尾：settings 最后两块（审计渲染 + 常规区规则）进用例层，并登记一处「docstring 声称已分开、实现仍归一」的遗留 | ISS-128 / ISS-129 |
