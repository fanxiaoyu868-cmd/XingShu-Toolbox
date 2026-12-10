# FlexCore 技术文档 → 烬工具箱 能力对账（2026-11-03）

> 输入：用户提供的《手把手教你了解并做出类似 FlexCore 的软件.docx》（调度与核心隔离技术分析）。
> 目的：**按文档决定接下来的工作**——先对账「文档要求的每一项，本仓到底有没有、够不够」，
> 再只补真实缺口，不重写已有实现。
> 结论先行：**文档第 1、2 节的实质要求本仓已覆盖（部分更严），唯一真实缺口是 §2.9 的多实例
> 互斥，已修（ISS-198）。** 三处差异是本仓有意的设计选择，理由见 §3。

## 1. 对账表

| 文档要求（§） | 本仓对应实现 | 状态 |
|---|---|---|
| §1.1 三层结构：模式目录 → 规则编译器 → Windows 控制器 | `presets.py`（intent v2 + knobs 目录）→ `compiler.py`（488 行）→ `threads.py` / `engine.py`（控制器：CPU Sets / Ideal Processor / affinity / 优先级） | ✅ 同构 |
| §1.2 模式参数（UseAffinity / UseCpuSets / IdealMainThread / ExcludeSmtSibling / PreserveCpuSetSubset / MainThreadPlacement / UseSecondaryThread） | `compiler.py` 的 intent flags + 错误码（`unknown_flag` / `flag_unmet`） | ✅ |
| §1.2「不要把 V1–V9 写成九个互相复制的函数」 | 单编译器 + 参数表（无九份复制） | ✅ |
| §1.13 §1.14 选核 → 主核 → 改写集合 → 掩码 → CPU Set 列表 → 主线程目标 | `compiler.compile_intent` 产出 `CompiledRule`（affinity mask / cpusets / main target） | ✅ |
| §1.15 V5 SMT 兄弟排除 | compiler 的 anchor 兄弟排除 + `CODE_SAME_CORE` | ✅ |
| §1.16 V6/V7 主线程放置（物理核 / 逻辑处理器） | `MainThreadPlacement` 等价实现（`soft` / 硬掩码两条） | ✅ |
| §1.17 V8/V9 双首核 + 副首核整核排除 + 「副首核不能与主核同物理核」 | `CODE_SECONDARY_IS_LEAD` + 同核拒绝 | ✅ |
| §1.18 线程创建时间防 PID 重用 | `threads.state_key(pid, process_start, tid, thread_start)` 四元组 + `snapshot_is_stale` | ✅ 更严（四元组 vs 文档二元组） |
| §2.2 状态机（Inactive / Active / RecoveryRequired / Unsupported + EffectiveMask / IsManaged / CanApply…） | `reserve.tracked_reserved()` 的 `phase`（captured / written / restore_pending / recovery_required）+ 面板全量清单 | ✅ 等价（见 §3.2 差异） |
| §2.3 九步流程：gate → 权限 → Capture → ValidateTopology → 全局所有权 → SaveBaseline → Apply → **写后复读** → 失败回滚 → RecoveryRequired | `reserve.apply_reserved`：护栏顺序 → `preview` 计划 → **快照先落盘** → `WriteTxn` 批量写 + `read_back` + `expect` → 逆序回滚 → `recovery_required` 标记 | ✅ 更严（批量事务 + 回滚失败单列） |
| §2.5 三类禁忌掩码（零 / 含不可用核 / 保留后无工作核） | `MIN_WORKING_CORES = 1` + `would_strand` / `unknown_current` 拒绝码 + 枚举可信度闸（`MIN_PLAUSIBLE_PROCESS_COUNT`）+ 无 PROTECTED 名单拒绝 | ✅ |
| §2.6 写后两次读取 | `read_back` + `expect`（不一致即回滚） | ✅ |
| §2.7 恢复日志 + RecoveryPhase + 启动优先恢复 | `phase` 标记 + 面板全量快照清单 + 「解除保留域」 | ⚠️ 差异：**不自动恢复**（§3.2） |
| §2.9 全局所有权（Named Semaphore）+ PID **与进程启动时间** | PID+启动时间 ✅（`proc_state_key`）；**命名互斥体原缺失** | ❌→✅ 本次补（ISS-198） |
| §2.10 拓扑限制（单组 / 2–64 LP / 编号 <64 / 不能保留全部 / 至少留 1 工作核） | 跨组拒绝（`CODE_CROSS_GROUP`）+ 编号校验 + `MIN_WORKING_CORES` + 空选拒绝 | ✅ |
| §2.11 保留域变更后重读拓扑、避免旧规则指向被摘的核 | 落地方式不同：本仓保留域**直接改写进程 affinity 本体**（`LANDING = setprocessaffinitymask`），不产生"掩码指向不可调度核"的悬空状态 | ✅ 结构上不需要（§3.1） |
| §2.12 实施顺序 8 步 | 快照 → 计划 → 事务 → 读回 → 回滚 → 恢复入口，顺序一致 | ✅ |

## 2. 唯一真实缺口（已修）

**ISS-198：两个实例能同时施加调度规则与保留域。**
文档 §2.9 用命名同步对象做「全局所有权」；本仓只有 PID+启动时间那半段，没有互斥体。
双击两次即两实例，各自改写同一批进程的 affinity，两份快照互相矛盾且都自称权威。

修法（`core/framework/single_instance.py` + `bootstrap.run` 接线）：`CreateMutexW` 命名互斥体，
**只约束 GUI 路径**（CLI 分派之后——窗口开着时 `--status` 仍可用）、失败一律放行（启动路径
宁松不紧）、`JIN_ALLOW_MULTI=1` 显式放行、拿不到所有权弹 `MessageBoxW`（windowed 无控制台）。
7 项判据见 `tests/test_single_instance.py`。

## 3. 三处有意差异（不是缺口）

### 3.1 保留域落地方式：逐进程摘核 vs 系统级保留域

文档方案（`SetSystemCpuSetInformation` 等）在本机 **kernel32 不存在**——ISS-177 已实测三个写侧
导出与读侧 `GetProcessCpuSet` 全部缺席，只有枚举侧 `GetSystemCpuSetInformation`。
所以本仓走**路线②反向绑核**：对每个非保护进程把保留核从允许集合里摘掉。

代价必须说清：**新启动的进程默认仍能使用这些核**（除非持续守护或再次施加）；文档的系统级
保留域则是全局生效。这不是实现偷懒，是 API 不存在下的最优等价物。

### 3.2 不自动恢复（文档「启动优先恢复」）

文档建议启动时若发现 `RestorePending` / `RecoveryRequired` 就先恢复。本仓**只全量列出 + 标注
phase + 提供一键解除**，不在启动时自动写系统。理由：启动阶段替用户改系统与"每次改动前确认"
的既有纪律冲突；且恢复本身也是写操作（可能失败），需要用户在场看到结果。
面板的「本工具改过的进程」清单即这条的可见面（含"不列出来就等于让读数说谎"的 ISS-091/092 教训）。

### 3.3 §2.11 的联动在本仓不需要

文档要求隔离后 `InvalidateProcessorTopology()` + 重应用规则，是因为系统级保留域会让**旧的
affinity 掩码指向不可调度的核**。本仓的保留域直接改写进程 affinity 本体，掩码始终等于真实
允许集合——不存在悬空。`reserve.preview` 的 `would_strand` 闸已挡住"摘完就没核可用"的进程。

## 4. 从文档里额外吸收的两条纪律（已在本仓存在，确认一致）

1. **PID 不够，要启动时间**：文档 §2.9/§1.18 反复强调 PID 重用；本仓 `proc_state_key(pid, start)`
   与线程四元组已同口径（ISS-090/187 的教训）。文档是独立佐证。
2. **写成功 ≠ 生效**：文档 §2.6「两次读取」；本仓 `read_back` + `expect` 逐条比对，不一致即回滚。

## 5. 结论

- 文档作为"类似软件怎么做"的参考，本仓在调度与保留域两块**已独立实现到同等甚至更严的程度**；
- 唯一可补的架构级缺口是多实例互斥，已修（ISS-198，198 项台账，open 仍只剩 ISS-177 一条 blocked）；
- 未做：文档 §3/§4（Pro 授权：服务端签发 + RSA 验签 + 设备绑定）——本仓是私仓非商业分发，
  无授权面，不引入。
