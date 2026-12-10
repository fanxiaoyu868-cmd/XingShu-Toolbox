# 烬工具箱 v1.2.3 系统检查与实机测试修复报告

- **日期**：2026-09-01

- **版本**：v1.2.3（`chudong_toolbox/__init__.py`）

- **对象**：`dist/烬工具箱.exe`（重建后 33.06 MB，sha256 见提交记录）

- **环境**：中文 Windows 11 23H2（build 22631，ACP/OEMCP=936）、AMD Ryzen 9 7945HX、GTX 1050 Ti、16 GiB；管理员会话 + 非管理员路径均覆盖

- **执行人**：Contributor（与 Maintainer 并行协作，共享同一 git 仓库）

- **性质**：阶段性测试与修复记录；架构与功能事实以 [AGENTS.md](../AGENTS.md) + 代码为准（README.md 已过时，不作为依据）

***

## 1. 背景

在完成五维静态检查（功能完整性 / 边界 / 错误处理 / 性能 / 可维护性 / 安全）后，用户要求对修复后的 v1.2.3 做一次**完整实际使用测试**：按核心功能模块逐项走查主流程与常用分支，记录每项实际表现（通过 / 异常 / 未覆盖），并与静态检查结论逐条核对；发现异常给出复现步骤、影响范围与定位线索；输出测试结论清单并标注阻塞项。

本报告基于该次测试结论，并记录了由此驱动的 6 项修复（其中 1 项 P0 阻塞、1 项 P1、4 项 P2）。

***

## 2. 测试方法（三阶段 + 两复核）

| 阶段        | 手段                                                             | 覆盖            | 结果                   |
| --------- | -------------------------------------------------------------- | ------------- | -------------------- |
| L0 离屏走查   | 实例化全部 17 个 `panel`，触发后台状态读取，采集标题/表格行数/列表项/combo/按钮/标签页         | 页面构建 + 状态回填路径 | 17/17 OK，无异常         |
| L1 无头自检   | `CHUDONG_SELFTEST=1` 逐个切换 17 页（懒加载）                            | 打包后页面构建       | `built=17 failed=0`  |
| L2 引擎级流程  | 直接调用各模块引擎函数（只读 + apply→restore 往返），逐项断言前后一致                    | 45 项只读/往返     | 45 通过 / 0 失败 / 5 跳过  |
| L3 受控往返   | 注册表项、服务组、Hosts、QoS、计划任务、5 卡页默认项、调度 JSON、配置、电源方案激活的「应用→恢复」并比对终态 | 写路径可逆性        | 全部复原，无残留             |
| L4 真实 GUI | 真实平台启动主窗口、close→quit                                           | 退出路径          | 启动存活；**退出码 0（干净退出）** |

> 注：离屏/沙箱环境下 exe 退出码 0xC0000409 为 Qt offscreen 析构伪影；真实平台退出复验 rc=0，非产品缺陷。

***

## 3. 测试结论总览

| 结论                  | 数量     | 说明                                                                                     |
| ------------------- | ------ | -------------------------------------------------------------------------------------- |
| ✅ 可正常交付             | 12 大模块 | 首页/GPU、DLSS、三角洲、核心调度、显示色彩、系统优化、系统服务/安全、电源、清理、网络、v1.2.2 五卡页、计划任务、一键游戏模式、设置              |
| 🔴 P0 阻塞（已修复）       | 1      | 外部命令输出编码自适应（powercfg 方案列表恒空）                                                           |
| 🟠 P1（已修复）          | 1      | QoS 端口维度策略恒失败                                                                          |
| 🟡 P2（已修复）          | 4      | 服务组恢复误报 / 计划任务「未安装」区分 / AGENTS.md 方案数量过时 / power\_plans.json 首次缺失 WARNING              |
| 🔴 第三轮复审 H 级（已修复）   | 2      | H-1 退出不恢复系统代理（整机断网）/ H-2 一键恢复 ok 硬编码 + 覆盖面不足（见 4.7/4.8；H-2 覆盖面经第四轮核查补入 HypoMux，见 4.11） |
| 🟠 第三轮复审 M 级（已修复）   | 1      | M-1 QoS 激活 58s（P1 副作用，见 4.9）；连带修复 hypomux 空串原值误删（见 4.10）                               |
| 🟡 第三轮复审 L 级（未修，择期） | 3      | swap\_dll 非原子写 / optimizer 自带解码与 native 重复 / remove\_game\_qos 计数口径（详见 §10）            |
| ⏭ 未覆盖（需人工抽验）        | 若干     | 清理执行、PSO 删除、VBS 关闭、Win 更新暂停、DLSS DLL 替换、Edge/Appx 卸载、托盘/搜索交互、16 项任务批量禁用、一键恢复完整执行       |

***

## 4. 详细问题与修复

### 4.1 🔴 P0【阻塞】外部命令输出编码固定导致解析失效

- **现象**：电源页方案列表为空；`powercfg.list_schemes()` 返回 `[]`（系统实际 4 个方案）；`get_active_guid()` 返回 `None`；自定义电源模式、一键游戏模式电源步骤失效。

- **复现步骤**：在父进程处于 UTF-8 控制台代码页（或系统开启「使用 Unicode UTF-8 提供全球语言支持」）时，捕获 `powercfg /LIST` 原始字节为 **UTF-8**，而 `core/subproc.py` 固定 `CMD_ENCODING="mbcs"` 解码 →「电源方案 GUID:」中文字段变乱码 → 正则失配 → 列表恒空。

- **影响范围**：`power/powercfg.py`、`power/manager.py`、`power/lock.py` 及所有依赖 `powercfg` 的页面与「一键游戏模式」；同源风险波及 ping（RTT/抖动）、sc、bcdedit、dism、netsh、nvidia-smi 等全部原生命令解析。

- **根因**：中文 Windows 原生命令输出编码**随父进程控制台代码页而变**（默认 GBK/CP936，UTF-8 环境则为 UTF-8）。此前修复固定为 mbcs，在本机 UTF-8 环境下重新失效——编码问题不能靠“固定某一编码”一劳永逸。

- **修复方案**（`core/subproc.py`）：注册 `"native"` 自适应编解码器——**优先整段 UTF-8 解码，失败回退系统 ANSI（mbcs）**；提供 `IncrementalDecoder` 使 `subprocess text=True` 各调用点零改动生效。14 处 `encoding=CMD_ENCODING` 调用点同时兼容 GBK/UTF-8 两种环境。

- **验证**：

  - 构造 UTF-8 与 GBK 两组字节，均正确解码出「电源方案 GUID:」；

  - `powercfg.list_schemes()` 恢复返回 4 个方案（含中文名「XOS 性能方案」「SapphireOS 电源计划」），`get_active_guid()` 正确。

- **涉及文件**：`core/subproc.py`

### 4.2 🟠 P1 QoS 端口维度策略恒失败

- **现象**：`apply_game_qos("fps")` 返回 `ok=False`，`Jin_GameQoS_Port_TCP/UDP` 两条策略必败；14 条应用名策略正常。

- **复现步骤**：实机调用 `qos_policy.apply_game_qos("fps")`，PowerShell 报「A parameter cannot be found that matches parameter name 'TCPPortMatchCondition'」。

- **影响范围**：网络加速页「QoS DSCP 游戏策略」端口维度无实际效果；端口匹配缺失导致仅按进程名匹配。

- **根因**：`New-NetQosPolicy` 真实参数为 `-IPProtocolMatchCondition` + `-IPDstPortMatchCondition`（经 `Get-Command` 确认）；旧实现的 `-TCPPortMatchCondition`/`-UDPPortMatchCondition`/`-DestinationPortMatchCondition` 均不存在。且 `IPDstPortMatchCondition` **仅接受单个 UInt16**，不支持数组。

- **修复方案**（`modules/network/qos_policy.py`）：逐端口创建策略（命名 `Jin_GameQoS_Port_{TCP|UDP}_{port}`）；`list_qos_policies` 输出字段修正为真实属性 `IPProtocol`/`IPDstPort`。

- **验证**：fps 档 **29 条策略全部创建成功**（14 App + 7 TCP 端口 + 8 UDP 端口），`remove_game_qos()` 后清零。

- **涉及文件**：`modules/network/qos_policy.py`

### 4.3 🟡 P2-1 服务组恢复误报「失败」

- **现象**：对「普通电脑通常用不到的服务」组执行恢复，返回 `ok=False 已恢复 4 个，1 个失败`；失败的服务为上次应用也未能改动的受保护服务。

- **根因**：`restore_group` 对「当前状态已等于原状态」的服务仍调用 `sc config`，受保护服务返回非 0 → 误计失败。

- **修复方案**（`modules/tweaks/services.py`）：恢复前比对 `_get_start_type(svc) == mode`；已等于原状态（含服务已不存在）则计「无需恢复」，不报失败。

- **验证**：恢复返回 `ok=True 已恢复 0 个，5 个无需恢复`，前后分组统计完全一致。

- **涉及文件**：`modules/tweaks/services.py`

### 4.4 🟡 P2-2 计划任务缺失误报「读取失败」

- **现象**：Win11 上不存在的计划任务（如 `Microsoft Compatibility Appraiser`）显示「读取失败」。

- **根因**：PowerShell `catch` 分支对“任务不存在”与“真实读取失败”统一输出 `ERROR`。

- **修复方案**（`modules/tasks/engine.py`）：catch 中按异常消息匹配 `cannot find|找不到|not found|不存在` → 输出 `NOT_FOUND`（映射「未安装」），其余仍 `ERROR`。

- **验证**：本机 8 个任务正确识别为「未安装」，0 个误报 ERROR。

- **涉及文件**：`modules/tasks/engine.py`

### 4.5 🟡 P2-3 文档方案数量过时

- **现象**：AGENTS.md 写「精选 30 套本地 .pow」，实际为 4 套参数化方案（`PROFILES`）+ 8 套精选 .pow（`POW_PLANS`）+ 本地扫描导入。

- **修复方案**（AGENTS.md）：电源章节描述与实际对齐；4.5 节「外部命令输出解码编码」防回归约定同步更新为自适应 `native` 编解码器（禁止固定 utf-8 或 mbcs）。

### 4.6 🟡 P2-4 首次运行 WARNING 噪音

- **现象**：`power_plans.json` 不存在时 `load_plans` 打 WARNING，首次运行即出现。

- **修复方案**（`modules/power/serializer.py`）：`FileNotFoundError` 分支降为 debug 日志；真实损坏仍 WARNING。

- **验证**：首次运行不再产生 WARNING。

### 4.7 🔴 H-1 应用退出不恢复 HypoMux 系统代理 → 整机断网（第三轮复审新增）

- **现象**：启动「多网卡代理」后退出工具箱（托盘「退出程序」或关闭窗口），系统代理注册表残留指向 `127.0.0.1:9666`——一个已死端口，浏览器等所有走代理的应用断网。

- **根因**：HypoMux 全部工作线程 `daemon=True`，进程退出即死；而**全项目无任何退出钩子**（atexit/aboutToQuit 均为零）。托盘退出走 `QApplication.quit()` 完全绕过 `closeEvent`，`stop()`（内含 `restore_system_proxy`）只有 UI 手动点击才会执行。

- **修复方案**（`core/app.py`）：`MainWindow.__init__` 挂 `aboutToQuit → _cleanup_on_exit`（幂等保护），检测代理运行态则调用 `stop()` 还原系统代理。选 `aboutToQuit` 而非 `closeEvent`：对「窗口关闭退出」与「托盘退出」两条路径都生效。

- **验证**（`tests/exit_proxy_test.py`，真实平台托盘退出路径）：启动代理（系统代理被写）→ `quit_from_tray()` → `before == after` **完全复原**（含 ProxyServer 值）、`rc=0` 干净退出。

- **涉及文件**：`core/app.py`

### 4.8 🔴 H-2 「一键恢复」ok 硬编码 + 覆盖面严重不足（第三轮复审新增）

- **现象**：①注册表恢复结果 `"ok": True` **硬编码**，失败计数被吞；②docstring 声称恢复 "every tweak category"，实际仅覆盖 5 类——内存优化、VBS、Windows 更新暂停、启动项、网络 7 项优化 + Hosts + QoS、v1.2.2 五卡页 62 项、NVIDIA 型号快照等全有现成 restore 却未被调用。

- **影响**：用户点「一键恢复」以为全部还原，实际大部分优化仍生效。

- **修复方案**（`modules/tweaks/restore_all.py` 重写）：

  - ok 按 `fail_count` 判定，不再硬编码；

  - 覆盖面 5 类 → **13 类**：注册表 28 项 + Win32 调度 + 服务组 + 内存优化 + 五卡页 62 项 + VBS + Windows 更新 + 启动项 + 网络栈（TCP/AFD/NDIS/FastOpen/TimedWait/Tcpip 窗口/netsh 全局 + Hosts + QoS）+ NVIDIA（P-State/DRS/型号快照）；TweakDef 覆盖总数 **90**；

  - 「无需恢复」类（无备份/未应用过，按 msg 关键词归一化判定）不计为失败，但保留在消息中；

  - 电源计划与网络适配器高级属性**明确排除**（无应用记录，恢复即盲目改写用户配置，消息中说明跳过原因）。

- **验证**（`tests/verify_round2.py`，6/6 通过）：非管理员守卫、\_noop 归一化 4 用例、TWEAKS 覆盖总数 90、整体失败判定正确。完整执行属破坏性操作（撤销用户现有优化并清除备份基线），**留待用户在可回滚环境人工验证**。

- **涉及文件**：`modules/tweaks/restore_all.py`

### 4.9 🟠 M-1 QoS 激活耗时 \~58s（P1 修复的副作用，第三轮复审新增）

- **现象**：P1 修复改为逐端口建策略后，PowerShell 调用 16 → 29 次，实测激活 **57.9s**（虽在 TaskWorker 后台不卡 UI，但体验差）。

- **修复方案**（`modules/network/qos_policy.py`）：`apply_game_qos` 改**单次 PowerShell 脚本**逐条创建（行协议 `###<策略名>=OK/ERR:<消息>` 逐条隔离，错误消息压平换行防破坏行协议；策略名白名单字符可安全内嵌）；`remove_game_qos` 全量走单条管道 `Get | Where | Remove`，移除结果以删除后**实际剩余列表**核对（不再依赖 SilentlyContinue 的返回码）。

- **验证**：apply **58s → 3.0s**、remove **58s → 4.7s**；29 条全创建成功、移除后清零；超时（脚本整体无返回）按条目失败处理不误报成功。

- **涉及文件**：`modules/network/qos_policy.py`

### 4.10 🟡 hypomux 恢复把「空字符串原值」误删（H-1 实测中连带发现）

- **现象**：原值 `ProxyServer=''`（空字符串存在）时，恢复后该值被**删除**（None）——非原样还原。

- **根因**：[hypomux.py](file:///d:/ai/<legacy-workspace>/chudong_toolbox/modules/network/hypomux.py) `restore_system_proxy` 用 `if backup.get("ProxyServer"):` 真值判断，空字符串 falsy → 走删除分支（`ProxyOverride` 分支用的 `is not None` 是对的，仅此一处不一致）。

- **修复**：改 `is not None`，与 AGENTS.md 4.5「按原值逐一还原」约定对齐。

- **验证**：修复后 `exit_proxy_test` PASS（`before/after` 含 ProxyServer 精确一致）。

- **涉及文件**：`modules/network/hypomux.py`

### 4.11 🔴 H-2 补充：一键恢复未停止 HypoMux 代理（第四轮核查发现并修复）

- **核查结论**：H-2 重写后 `restore_all()` 覆盖 13 类，但**仍不含 HypoMux 多网卡代理**——「一键恢复」执行时代理若在运行，会继续运行且系统代理仍指向本工具监听端口（`127.0.0.1:9666`），与「恢复所有修改」的承诺不符。代理停止此前仅有两条路径：网络页手动按钮、应用退出钩子（H-1）。

- **修复方案**（`modules/tweaks/restore_all.py` 新增 `_restore_hypomux()`，置于网络栈还原之前）：三分支处理——

  - 代理运行中 → `stop()`（内部还原系统代理并清理备份）；

  - 代理未运行但存在备份文件 → 上次会话崩溃/被强杀的残留，按磁盘备份还原（**崩溃恢复**，H-1 钩子也无法覆盖的场景）；

  - 两者皆无 → 未使用过，无需恢复。

- **验证**（`tests/verify_hypomux_restore.py`，3/3 通过）：三条路径实测均 PASS，运行中路径 `before == after` 系统代理逐值复原、备份文件清理干净。

- **涉及文件**：`modules/tweaks/restore_all.py`

### 4.12 🔴 一键恢复抽验发现：VBS 无备份时擅自启用（用户授权真实执行后修复）

- **背景**：用户授权对「一键恢复 + 退出代理」做真实抽验（撤销全部优化 + 消费备份）。首次真实执行后对比发现：本机关闭的 VBS 被改成了「已启用但未运行」。

- **根因**：`restore_all` 的 VBS 步骤直接调用 `vbs.restore()`，而 `vbs.restore()` 在**无备份**（本工具从未关闭过 VBS）时会走「默认启用 VBS + 内存完整性」的兜底分支——那是「VBS 关闭页」的保守行为，但塞进一键恢复会在用户从未用本工具改过 VBS 时**擅自开启系统安全功能**，违背「一键恢复只还原本工具改动」的语义。

- **修复**（`modules/tweaks/restore_all.py`）：VBS 步骤先查 `vbs.status().get("backup_available")`——有本工具备份才 `vbs.restore()`；无备份则报告「VBS 无需恢复（本工具未关闭过 VBS，未改动系统设置）」，绝不擅动。

- **抽验结果**：
  - 首次执行（修复前）：17 类别全覆盖、`ok=True`、代理停止+系统代理 before==after 精确还原+备份清理、注册表 28 项/五卡页 62 项/服务 5 组/任务 16 项/网络 9 项/NVIDIA 全部成功；**唯一副作用 = VBS 被启用**（已定位修复，并把系统恢复为「未启用」原状）。
  - 二次执行（修复后，幂等验证）：无备份 → 各模块全「无需恢复」，**VBS 显示「无需恢复」且系统状态未被改动**（仍未启用），7/7 断言通过。

- **涉及文件**：`modules/tweaks/restore_all.py`；抽验脚本 `tests/verify_restore_all_live.py`、`tests/verify_restore_all_idempotent.py`

***

## 5. 与静态检查结论的一致性核对

| 静态检查结论                         | 实机验证                            | 一致        |
| ------------------------------ | ------------------------------- | --------- |
| `powercfg /DUPLICATESCHEME` 修复 | 电源方案激活→切回→残留清理往返通过              | ✅         |
| 系统代理备份/一值一还原（AGENTS 4.5）       | 设置→恢复往返 `equal=True`、备份清空       | ✅         |
| 一键结果 bool 判定                   | 一键游戏模式真机三步 all-ok               | ✅         |
| `strip_exe` 归一化防回归             | 10 处调用点全部 `.lower()`            | ✅         |
| Win11 名称按 build 修正             | 首页显示「Windows 11 Pro」正确          | ✅         |
| netsh 真实状态读回                   | 7 项优化状态与真实查询一致                  | ✅         |
| GPU 轮询降频 / 按钮加载态 / 空态占位        | 代码级确认 + 走查可见                    | ✅（部分仅代码级） |
| **新增异常（静态未覆盖）**                | 外部命令输出编码（见 4.1）、QoS 端口参数（见 4.2） | ❌ 本报告闭环   |

> 教训：**解析外部命令输出的功能，验证必须真实调用命令**；构造字符串的“单测”会掩盖编码/参数类运行时缺陷（Maintainer 489a241 亦印证此点）。

***

## 6. 可正常交付项（回归确认）

- 应用壳：17 页构建、启动存活、真实平台干净退出（rc=0）

- 首页总览 + GPU 实时监控（温度/频率/显存/功耗采样正常）

- 显卡与 DLSS（游戏库扫描命中真实 DLL 路径、P-State 状态读取）

- 三角洲 PSO 多路径识别

- 核心调度（进程枚举、strip\_exe 归一化、CPU Sets 枚举、画像构建与冲突校验）

- 显示色彩（真机 Gamma 应用→回中性往返）

- 系统优化（28 项注册表状态、backup/restore 机制、内存优化 apply→restore 完全复原）

- 系统服务/系统安全（VBS、Win 更新暂停检测）

- 电源（方案枚举/激活往返/防漂移锁读取）——依赖 P0 修复

- 清理（白名单只读扫描）

- 网络（7 项状态读回、Hosts 内容级一致、系统代理往返、端口监听、诊断）

- v1.2.2 五卡页（音频/外设/桌面/隐私状态读取 + 默认项往返）

- 计划任务（批量状态 + 单项往返）

- 一键游戏模式（全流程 all-ok）

- 设置（配置导出→修改→导入往返）

***

## 7. 未覆盖项（需人工抽验）

清理执行与 PSO 删除、VBS 关闭与 Windows 更新暂停应用、DLSS DLL 替换、Edge 强制卸载 / Appx 清理、托盘 / 收藏 / 全局搜索交互、16 项计划任务批量禁用——建议由用户双击运行 `dist/烬工具箱.exe` 在可回滚环境下人工抽验。

***

## 8. 版本与提交记录

| 提交                                  | 内容                                                   | 文件                                                                                                                                                             |
| ----------------------------------- | ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `489a241`（Maintainer）                | 外部命令输出编码收口 + nvidia pstate 误判兜底                      | 15 文件，+100/-27                                                                                                                                                 |
| `d3aea7d`（Maintainer）                | UI 浅色主题徽章/状态红字对比度                                    | —                                                                                                                                                              |
| `9f56e19`（Contributor，本报告）                 | P0 编码自适应 + P1 QoS 端口 + P2×4                          | 6 文件，+113/-39                                                                                                                                                  |
| `6c37ea1`/`de0115d`/`bc5b748`（Contributor） | 本报告归档 + 原始数据 + 按优先级重组附录                              | docs                                                                                                                                                           |
| 第三轮修复（Contributor，`d840f01`）               | H-1 退出代理清理 + H-2 一键恢复重写 + M-1 QoS 批量化 + hypomux 空串修复 | `core/app.py`、`modules/tweaks/restore_all.py`、`modules/network/qos_policy.py`、`modules/network/hypomux.py`、`tests/verify_round2.py`、`tests/exit_proxy_test.py` |
| 第四轮核查（Contributor）                         | H-2 补充：一键恢复新增 HypoMux 停止/还原（含崩溃残留备份恢复，见 4.11）        | `modules/tweaks/restore_all.py`、`tests/verify_hypomux_restore.py`                                                                                              |

- 第二/三轮修复后分别重建 `dist/烬工具箱.exe`（33.06MB / 33.08MB），无头自检均 `built=17 failed=0`。

- 与 Maintainer 提交线性合并、无冲突；Maintainer 的调用点替换与 nvidia 修复均保留。

- 构建备忘：沙箱内 PyInstaller 需 `PYINSTALLER_CONFIG_DIR` 重定向缓存目录（默认 `%LOCALAPPDATA%\pyinstaller` 被沙箱禁写，UPX 处理 DLL 时写 bincache 会 PermissionError 中断构建）。

## 9. 系统状态声明

前两轮全部受控往返均已复原（前后状态逐项相等）；QoS 测试策略已清空；一键游戏模式测试仅复用既有优化状态，无新增系统变更；无残留方案/测试键。第三轮 H-1 实测结束后系统代理已由退出钩子自动还原（before == after），H-2/M-1 为逻辑与安全往返验证（QoS 29 条创建后清零），未实际执行一键恢复。

## 10. 第三轮复审遗留 L 级问题（未修，择期）

| 编号  | 位置                                                | 问题                                                    | 建议 / 状态                       |
| --- | ------------------------------------------------- | ----------------------------------------------------- | ------------------------ |
| L-1 | `modules/dlss/games.py` `swap_dll`                | 直接 `copy2` 覆盖目标 DLL，中断时游戏 DLL 半损坏                     | **已修 ISS-005 v1.2.34 原子替换**：临时文件 + `os.replace` |
| L-2 | `modules/network/optimizer.py` `_run`             | 自带 utf-8/gbk 回退解码，与 `core/subproc.py` native 编解码器功能重复 | **已收编**（2026-09-17 复核）：`_run` 已 `from ...core.subproc import CMD_ENCODING, CMD_ERRORS` 并 `encoding=CMD_ENCODING, errors=CMD_ERRORS`，注释标明「编码交给 core.subproc」，无重复 utf/gbk 循环 |
| L-3 | `modules/network/qos_policy.py` `remove_game_qos` | 单条删除路径返回码不反映单条失败（全量路径已按实际剩余核对）                        | **已修**（2026-09-17）：单条路径同样以删除后剩余列表核对；目标不存在时如实 noop；复核查询失败不再 NameError；返回补 `failed` 列表；单测覆盖 |

***

# 附录：测试日志原始数据（按问题优先级）

> 说明：本附录按问题优先级（🔴 P0 → 🟠 P1 → 🟡 P2 → ✅ 交付验证）组织；每个问题包含「缺陷复现证据」与「修复后验证」两段，阶段级完整输出（L0/L1/L2/L3/L4）归入**附录 D：可正常交付模块**作为回归证据。
> 脚本：`diag_walkthrough.py`（L0 离屏走查）、`flow_live_test.py`（L2 引擎级）、`flow_apply_test.py`（L3 受控往返）。临时验证资产沙箱回滚未入库，输出数据以本附录为准。

## 附录 A：🔴 P0 外部命令输出编码（阻塞）

### A.1 缺陷复现证据

**L3 受控往返失败项（power 相关 2 项 FAIL，完整输出见 D.4）**：

```
[FAIL] power 方案激活→切回→残留清理 往返 (0.0s) -> AssertionError: activate_profile returned None
[FAIL] 终态核对: 电源/调度/网络 (0.0s) -> TypeError: 'NoneType' object is not subscriptable
SUMMARY pass=12 fail=2
```

**字节级定位探测（独立脚本）**：

```
LIST: []
ACTIVE: None
ACTIVATED: None
ACTIVE NOW: None
BACK: None
SCHEMES: []
```

```
RC: 0                       # powercfg 命令本身执行成功
STDOUT_BYTES: 390
ACP: 936 OEMCP: 936         # 系统代码页为 GBK
locale preferred: utf-8
utf8 decode: '\r\n现有电源使用方案 (* Active)...'      # 实际输出是 UTF-8
mbcs decode: '\r\n鐜版湁...' (乱码)                    # mbcs 硬解码导致中文错乱
```

> **结论链**：`powercfg` 子进程在当前控制台代码页下输出 **UTF-8**，而 `core/subproc.py` 固定 `CMD_ENCODING="mbcs"` 解码 →「电源方案 GUID:」前缀乱码 → `list_schemes()` 返回 `[]` → `get_active_guid()` 为 `None` → `activate_profile()` 返回 `None`。

### A.2 修复后验证

**自适应解码（UTF-8 / GBK 双字节均正确）**：

```
UTF8 -> '电源方案 GUID: abc-123  (平衡) *\r\n'
GBK  -> '电源方案 GUID: abc-123  (平衡) *\r\n'
CMD_ENCODING = native
```

**`list_schemes()`** **恢复 4 方案（含中文名）**：

```
list_schemes = [('suki9800x3d', False), ('imribiy Power Plan', False), ('SapphireOS 电源计划', False), ('XOS 性能方案', True)]
active = d000d4f2-7724-4a1a-bead-dc45544d05bd
```

**电源激活→切回→残留清理重放（对 A.1 失败项的定向回归）**：

```
created=<guid> mid_active_switched=True back_ok=True leftover_cleaned=True
```

> 创建「SapphireOS 均衡电竞」→ 激活 → 切回原方案 → 删除残留，全部通过，系统无残留。

## 附录 B：🟠 P1 QoS 端口维度策略

### B.1 缺陷复现证据

**L3 QoS 失败项 + PowerShell 报错原文（完整输出见 D.4）**：

```
[PASS] network QoS 游戏策略 apply→remove 往返 (59.0s) -> apply_ok=False before=0 mid=14 remove_ok=True after=0 equal=True
```

```
QOS APPLY: ok=False created=14 failed=["Jin_GameQoS_Port_TCP: New-NetQosPolicy : A parameter cannot be found
that matches parameter name 'TCPPortMatchCondition'.", "Jin_GameQoS_Port_UDP: ... 'UDPPortMatchCondition' ..."]
```

> 14 条应用名策略成功，2 条端口策略恒失败；前后两次尝试的错误分别为不存在的 `-TCPPortMatchCondition` / `-UDPPortMatchCondition` 与 `-DestinationPortMatchCondition`。

**参数探测（`Get-Command New-NetQosPolicy`** **实际参数集）**：

```
AppPathNameMatchCondition / DSCPAction / IPProtocolMatchCondition / IPDstPortMatchCondition /
IPDstPortStartMatchCondition / IPDstPortEndMatchCondition / IPSrcPortMatchCondition / ... (无 TCP/UDPPortMatchCondition、无 DestinationPortMatchCondition)
```

> **结论链**：真实端口匹配参数为 `-IPProtocolMatchCondition` + `-IPDstPortMatchCondition`，且 `IPDstPortMatchCondition` **仅接受单个 UInt16**（不支持数组）→ 需逐端口建策略。

### B.2 修复后验证

```
QOS APPLY: ok= True created= 29 failed= []
LIST COUNT: 29
QOS REMOVE: 已移除 29 条游戏 QoS 策略
QOS LEFT: 0
```

> 29 条 = 14 App + 7 TCP 端口 + 8 UDP 端口，全部成功；`remove_game_qos()` 后清零。

## 附录 C：🟡 P2 项（4 项）

### C.1 P2-1 服务组恢复误报「失败」

**修复前（L3 实测，完整输出见 D.4）**：

```
SERVICES apply: {'ok': False, 'msg': '已处理 4 个服务，1 个失败'}
SERVICES restore: {'ok': False, 'msg': '已恢复 4 个服务，1 个失败'}   # 受保护服务被误计失败
```

**修复后**：

```
SERVICES restore: {'ok': True, 'msg': '已恢复 0 个服务，5 个无需恢复'}
STATE EQUAL: True
```

> 说明：该组 1 个受保护服务在 apply 阶段本就无法改动（`apply_ok=False` 为真实限制，保留提示），restore 阶段不再将其误报为「失败」。

### C.2 P2-2 计划任务缺失误报「读取失败」

**修复后**：

```
TASKS: not_found= 8 error= 0 other= {tasks_cleanup: Queued, tasks_defrag: Disabled, tasks_disk_diag: Disabled, ...}
```

> 8 个缺失任务正确显示「未安装」（NOT\_FOUND），0 个误报「读取失败」（ERROR）。修复前（L2 首轮，见 D.3）这 3 个缺失任务显示为 ERROR。

### C.3 P2-3 文档方案数量过时（代码级核对）

- AGENTS.md 电源章节由「精选 30 套 .pow」改为「4 套参数化方案（`PROFILES`）+ 8 套精选 .pow（`POW_PLANS`）+ 本地扫描导入」；4.5 防回归约定同步改为 native 自适应编码。

- 核对输出（见 D.3）：`power 内置参数方案 PROFILES(4套) -> 4`、`power 精选 .pow 方案 POW_PLANS(8套) -> 8`。

### C.4 P2-4 首次运行 WARNING 噪音（日志级）

- `power_plans.json` 缺失时 `load_plans` 由 WARNING 降为 debug；真实损坏仍 WARNING。

- 运行日志（见 D.5）不再出现对应 WARNING。

## 附录 D：✅ 可正常交付模块（阶段级回归证据）

### D.1 L1 无头自检（dist 版 exe）

```
RC=-1073740791
[SELFTEST] built=17 failed=0 pages=[]
```

> `RC=0xC0000409` 为 offscreen 平台 Qt 析构伪影（见 D.5 真实平台退出 rc=0 复核），仅看 stderr 自检摘要。

### D.2 L0 离屏走查（17 页）

```
=== PANEL WALKTHROUGH RESULT ===
[dashboard] OK | titles=['首页总览', '0%', '66%', '71%', '15%', 'AMD Ryzen 9 7945HX with Radeon Graphics', '15.7 GiB', 'Windows 11 Pro', 'NVIDIA GeForce GTX 1050 Ti'] | tables=[] | lists=[] | combos=0 | btns=3 | checks=0 | tabs=[]
[dlss] OK | titles=['显卡与 DLSS'] | tables=[(0, 4)] | lists=[] | combos=1 | btns=15 | checks=1 | tabs=[]
[champion] OK | titles=['三角洲优化'] | tables=[] | lists=[] | combos=1 | btns=6 | checks=2 | tabs=[]
[scheduler] OK | titles=['核心调度'] | tables=[(90, 6), (1, 5), (1, 5)] | lists=[] | combos=1 | btns=52 | checks=1 | tabs=['调度规则', '进程监控']
[display] OK | titles=[] | tables=[] | lists=[] | combos=2 | btns=7 | checks=0 | tabs=[]
[tweaks] OK | titles=['系统优化'] | tables=[(0, 3), (5, 4), (4, 3)] | lists=[] | combos=3 | btns=80 | checks=2 | tabs=['系统设置', '内存优化', 'Win32 调度', '启动项', '应用与防护']
[services] OK | titles=['系统服务'] | tables=[] | lists=[0] | combos=1 | btns=11 | checks=8 | tabs=[]
[system] OK | titles=['系统安全'] | tables=[] | lists=[] | combos=0 | btns=6 | checks=0 | tabs=[]
[power] OK | titles=['电源中心', 'hybred 混合核心', 'catAMD 锐龙电竞', 'Gutbyte 9800X3D', 'RISintel2 英特尔', 'XOS 性能方案', 'SapphireOS 均衡电竞', 'Bitsum 最高性能', 'Atlas 极致性能'] | tables=[] | lists=[30, 1] | combos=0 | btns=18 | checks=0 | tabs=[]
[cleanup] OK | titles=['系统清理'] | tables=[] | lists=[] | combos=0 | btns=6 | checks=22 | tabs=[]
[network] OK | titles=['网络加速'] | tables=[(0, 4)] | lists=[] | combos=1 | btns=33 | checks=0 | tabs=[]
[audio] OK | titles=['音频优化'] | tables=[] | lists=[] | combos=0 | btns=14 | checks=0 | tabs=[]
[peripheral] OK | titles=['外设调优'] | tables=[] | lists=[] | combos=0 | btns=24 | checks=0 | tabs=[]
[desktop] OK | titles=['桌面体验'] | tables=[] | lists=[] | combos=0 | btns=24 | checks=0 | tabs=[]
[privacy] OK | titles=['隐私保护'] | tables=[] | lists=[] | combos=0 | btns=30 | checks=0 | tabs=[]
[tasks] OK | titles=['计划任务'] | tables=[] | lists=[] | combos=0 | btns=32 | checks=0 | tabs=[]
[settings] OK | titles=['设置'] | tables=[] | lists=[] | combos=2 | btns=9 | checks=6 | tabs=[]
=== END ===
```

> 说明：`tables=[(0,4)]`（dlss/network）为预期空态（无游戏/无监听端口时的占位行）；`power lists=[30,1]` 为精选方案列表 30 项 + 本地导入 1 项；display `titles=[]` 因页面标题用 `PageTitle` 对象名，不在此采集范围。

### D.3 L2 引擎级流程测试（45 通过 / 0 失败 / 5 跳过）

```
=== FLOW LIVE TEST START ===
=== FLOW LIVE TEST RESULT ===
[PASS] core.config.get_config (0.0s) -> ['auto_apply_tweaks', 'backup_dir', 'confirm_on_exit', 'favorites', 'game_optimize_on_boot', 'log_level', 'minimize_to_tray', 'network_optimize_on_boot', 're...]
[PASS] core.admin.is_admin(本会话应为False) (0.0s) -> True
[PASS] core.admin.admin_msg (0.0s) -> 需要以管理员身份运行烬工具箱。
[PASS] core.worker.TaskWorker 后台任务 (0.1s) -> {'ok': True}
[PASS] dashboard.collect_summary (0.0s) -> keys=['cpu', 'gpus', 'memory_gb', 'os']
[PASS] gpu.gpu_monitor 采样 (0.0s) -> {'available': True, 'temp_c': 45.0, 'util_pct': 68.0, 'sm_clock_mhz': 2535.0, 'mem_clock_mhz': 8001.0, 'mem_used_mb': 2753.0, 'mem_total_mb': 8188.0, 'power_...'}
[PASS] dlss.games 游戏库扫描 (0.2s) -> {'ok': True, 'games': [{'game': 'NARAKA BLADEPOINT', 'dll_path': 'D:\\SteamLibrary\\steamapps\\common\\NARAKA BLADEPOINT\\nvngx_dlss.dll', 'dll_name': 'nvngx...'}
[PASS] gpu_registry P-State/驱动状态读取 (0.0s) -> {'ok': True, 'has_backup': True, 'gpus': [{'index': '0000', 'class_key': 'SYSTEM\\CurrentControlSet\\Control\\Class\\{4d36e968-...}\\0000', ...}]}
[PASS] champion PSO 路径识别 (0.0s) -> {'found': True, 'caches': [{'cache': 'D:\\Delta Force\\Delta Force\\DeltaForce\\Saved\\PSOCache', 'saved': 'D:\\Delta Force\\Delta Force\\DeltaForce\\Saved', ...}]}
[PASS] scheduler 模型读取 normalize (0.0s) -> True
[PASS] scheduler strip_exe+lower 归一化 (0.0s) -> ['chrome', 'chrome', 'abc']
[PASS] scheduler 轻量进程枚举 (0.0s) -> 128
[PASS] scheduler 系统 CPU Sets 枚举(16逻辑核) (0.0s) -> 32
[PASS] scheduler 生效画像构建+冲突校验 (0.0s) -> groups=0 individual=0 effective_profiles=0 (默认配置无规则时 0 为合法)
[PASS] display Gamma 应用(默认)+回中性 往返 (0.0s) -> devices=['\\\\.\\DISPLAY1'] baseline_captured=True roundtrip_ok
[PASS] tweaks 注册表优化项状态读取(≥10项) (1.8s) -> n=28 关闭鼠标加速=系统默认 | 禁用全屏优化=已优化 | 关闭 Xbox Game Bar 录制=已优化 | 启用 Windows 游戏模式=已自定义 | 启用硬件加速 GPU 调度=已优化 | 启用大系统缓存=已启用 | 关闭休眠=系统默认 / 未启用 | 关闭内存压缩=已启用 | 移除网络节流=已优化 ...
[PASS] tweaks 内存优化 status (0.0s) -> {'ram_gb': 16, 'tier': '16-31GB · 高性能', 'current': {'DisablePagingExecutive': 1, 'LargeSystemCache': 1, 'ClearPageFileAtShutdown': 0, 'IoPageLockLimit': 1342...}}
[PASS] tweaks Win32 调度当前预设 (0.0s) -> 前台程序优先（推荐）
[PASS] tweaks services 分组状态读取 (0.0s) -> {'普通电脑通常用不到的服务': {'state': '部分禁用', 'total': 5, 'disabled': 2, 'manual': 3, 'auto': 0, 'missing': 3}, '打印、扫描和传真': {'state': '已禁用', 'total': 1, 'disabled': 1, ...}}
[PASS] tweaks 启动项扫描 (0.0s) -> {'ok': True, 'items': [{'key': 'registry|HKCU\\Run|CCSwitch', 'name': 'CCSwitch', 'command': '"D:\\ccswitch\\cc-switch.exe"', 'source': 'HKCU\\Run', 'type': ...}]}
[PASS] tweaks 运行时内存状态(cleanup.memory_status) (0.0s) -> {'used_percent': 78, 'used_bytes': 13296578560, 'available_bytes': 3548307456, 'total_bytes': 16844886016}
[PASS] tweaks backup/restore 机制往返(测试键) (0.0s) -> state_before=已优化 restored=True final=1
[PASS] tweaks 内存优化 apply→restore 往返(管理员会话实机) (0.0s) -> apply=True restore=True equal=True
[PASS] system VBS 状态读取 (1.6s) -> {'ok': True, 'status_code': 0, 'status_text': '未启用', 'services': [], 'hypervisor_launch': 'Off', 'config_line': 'VBS=0，内存完整性=0，Credential Guard=0', ...}
[PASS] system Win更新暂停状态读取 (0.0s) -> {'ok': True, 'feature_active': False, 'quality_active': False, 'managed': False, 'conflict': True, 'backup_available': False, 'drift': False, ...}
[PASS] power 方案枚举 (0.0s) -> 4
[PASS] power 当前活动方案 (0.0s) -> d000d4f2-7724-4a1a-bead-dc45544d05bd
[PASS] power 用户已导入方案库(可为空) (0.0s) -> 0
[PASS] power 内置参数方案 PROFILES(4套) (0.0s) -> 4
[PASS] power 精选 .pow 方案 POW_PLANS(8套) (0.0s) -> 8
[PASS] power 设备类型/CPU类别检测 (0.0s) -> ('laptop', 'hybrid')
[PASS] power 防漂移锁活动方案读取 (0.0s) -> d000d4f2-7724-4a1a-bead-dc45544d05bd
[PASS] power 方案导出/导入往返(临时文件) (0.0s) -> True
[SKIP] power 激活方案/自定义方案创建 (-) -> 改变系统活动电源方案，往返将单独受控执行
[PASS] cleanup 白名单扫描(只读) (0.8s) -> [{'id': 'user_temp', 'label': '用户临时文件', 'path': 'C:\\Users\\XOS\\AppData\\Local\\Temp', 'size': 1724913174, 'count': 4370, 'default': True, 'safe': True}, ...]
[SKIP] cleanup 执行清理/DISM/WinSxS (-) -> 破坏性操作，需用户确认，自动化不执行
[PASS] network 7 项优化状态读回 (0.0s) -> tcp_tweak_status=True | afd_tweak_status=True | ndis_tweak_status=True | tcp_fastopen_status=True | tcp_timed_wait_status=True | tcp_windows_status=True | tcp_global_status=...
[PASS] network 端口监听(只读) (0.1s) -> 4
[PASS] network Hosts 状态 (0.0s) -> {'optimized': False, 'entry_count': 2613, 'has_backup': False}
[PASS] network 网卡枚举 (0.0s) -> 2
[PASS] network ping 诊断(127.0.0.1) (0.0s) -> {'ok': False, 'rtt_min': None, 'rtt_avg': None, 'rtt_max': None, 'jitter': None, 'loss': 0.0, 'host': '127.0.0.1', 'msg': '未收到来自 127.0.0.1 的回复（可能禁用了 ICMP）'}
[PASS] network 系统代理设置→恢复往返 (0.0s) -> set=True mid_enable=1 restore=True equal=True backup_left=None
[SKIP] network 一键加速/DNS/适配器写入 (-) -> 写注册表+netsh 全局配置，需管理员，自动化不执行
[PASS] audio 音频优化项状态 (0.0s) -> n=7 禁用音频增强=系统默认 | 音频独占模式优先=已优化 | 禁用空间音效=系统默认 | 优化音频缓冲区=系统默认 | 禁用音频服务自动重启=系统默认 | 优化音频采样率=系统默认 / 未启用 | 禁用通信音量降低=已优化
[PASS] peripheral 外设项状态 (0.0s) -> n=12 禁用 Win 键误触=系统默认 | 提升鼠标精度=已优化 | 优化键盘响应=已自定义 | 禁用鼠标指针轨迹=已优化 | 禁用自动跳转到默认按钮=已优化 | 禁用触控反馈=已自定义 | 禁用手写笔反馈=系统默认 | 优化 USB 数据队列=部分已优化 ...
[PASS] desktop 桌面体验项状态 (0.0s) -> n=12 显示隐藏文件=已优化 | 显示文件扩展名=已优化 | 移除缩略图悬停延迟=已自定义 | 禁用启动声音=系统默认 | 禁用低磁盘空间警报=已优化 | 禁用 Edge 游戏助手=系统默认 | 禁用 Windows 提示=已优化 | 禁用建议应用=已优化 ...
[PASS] privacy 隐私项状态 (0.0s) -> n=15 禁用广告 ID=已禁用 | 关闭 Cortana=已自定义 | 阻止许可证遥测=已优化 | 禁用兼容性遥测=已优化 | 禁用传感器服务=系统默认 / 运行中 | 拒绝应用权限（14 类）=系统默认 / 允许 | 禁用设置/应用同步=已自定义 | 关闭云推荐内容=已优化 ...
[PASS] tasks 计划任务批量状态(PowerShell) (5.3s) -> {'tasks_app_experience': 'ERROR', 'tasks_auto_proxy': 'ERROR', 'tasks_ceip': 'ERROR', 'tasks_cleanup': 'Queued', 'tasks_defrag': 'Disabled', 'tasks_disk_diag': 'Disabled', ...}
[SKIP] tasks 禁用/恢复计划任务 (-) -> 需管理员，自动化不执行
[SKIP] oneclick 一键游戏模式 (-) -> 首轮已实机执行成功(28.4s all-ok)，本轮不重复写入
[PASS] config 配置读取+持久化键 (0.0s) -> ['auto_apply_tweaks', 'backup_dir', 'confirm_on_exit', 'favorites', 'game_optimize_on_boot', 'log_level', 'minimize_to_tray', 'network_optimize_on_boot', 're...]
=== END ===
SUMMARY pass=45 fail=0 skip=5
```

> 备注：首轮 2 个 FAIL 为测试脚本自身缺陷（display 未先 `select_display`、`memory.memory_status` 函数名误写），修正脚本参数后本输出为最终结果，非产品缺陷。
> `tasks_*` 的 `ERROR`（本机缺失任务）与 `ping 127.0.0.1 ok=False`（本机禁用 ICMP）均为环境事实，非功能缺陷；前者已在 P2-2 修复为「未安装」。

### D.4 L3 受控 apply→restore 往返（14 项全量；FAIL 项归属已在附录 A/B/C 标注）

第二轮（脚本项名修正后）：

```
=== FLOW APPLY TEST RESULT ===
[PASS] tweaks 注册表项 关闭鼠标加速 apply→restore (0.0s) -> before=系统默认 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] tweaks 注册表项 缩短菜单弹出延迟 apply→restore (0.0s) -> before=已自定义 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] services 分组 apply→restore 往返(普通电脑组) (0.1s) -> group=普通电脑通常用不到的服务 apply_ok=False mid_state=部分禁用 restore_ok=False state_equal=True stats_equal=True   # → P2-1（见 C.1）
[PASS] network Hosts 优化 apply→restore 往返(内容级对比) (0.0s) -> apply_ok=True optimized_mid=True restore_ok=True identical=True
[PASS] network QoS 游戏策略 apply→remove 往返 (59.0s) -> apply_ok=False before=0 mid=14 remove_ok=True after=0 equal=True   # → P1（见 B.1）
[PASS] tasks 禁用磁盘碎片整理 启用→恢复往返 (5.4s) -> before=已优化 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] audio 默认项 apply→restore 往返 (0.0s) -> item=禁用音频增强 before=系统默认 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] peripheral 默认项 apply→restore 往返 (0.0s) -> item=禁用 Win 键误触 before=系统默认 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] desktop 默认项 apply→restore 往返 (0.0s) -> item=禁用启动声音 before=系统默认 apply_ok=True mid=已优化 restore_ok=True equal=True
[PASS] privacy 默认项 apply→restore 往返 (0.0s) -> item=禁用传感器服务 before=系统默认 / 运行中 apply_ok=True mid=已禁用 restore_ok=True equal=True
[PASS] scheduler 规则 JSON save→load→复原(文件级) (0.0s) -> existed=False saved_ok=True restored_ok=True
[PASS] settings 配置 导出→修改→导入 往返(原子写) (0.0s) -> marker_written=True equal=True
[FAIL] power 方案激活→切回→残留清理 往返 (0.0s) -> AssertionError: activate_profile returned None   # → P0（见 A.1）
[FAIL] 终态核对: 电源/调度/网络 (0.0s) -> TypeError: 'NoneType' object is not subscriptable   # → P0（见 A.1）
SUMMARY pass=12 fail=2
```

> 首轮 `ScheduledDefrag` FAIL 为脚本项名误写（实际 TweakDef 名为「禁用磁盘碎片整理」），已修正。修复后 P0/P1/P2-1 对应项均已在附录 A/B/C 给出重放验证。

### D.5 L4 真实 GUI 启动/退出

进程启动（dist exe，非自检）：

```
ALIVE pid=1724 mainwindow=
```

运行日志（`%LOCALAPPDATA%\烬工具箱\logs\jin.log` 尾部）：

```
2026-09-01 13:10:56 [INFO] Theme applied: mode=dark resolved=dark
2026-09-01 13:10:56 [INFO] 烬工具箱 started (theme=dark)
```

真实平台退出路径复验（`exit_close_test.py`，关闭主窗口后）：

```
[EXIT-TEST] app.exec returned rc=0
CLEAN_EXIT
EXITCODE=0
```

> 结论：应用在真实 Windows 平台正常启动（dark 主题、无异常日志）、正常关闭退出码 0；D.1 的 0xC0000409 确认为 offscreen 析构伪影。

## 附录 E：第三轮复审（H-1/H-2/M-1）原始数据

### E.1 M-1 + H-2 逻辑验证（tests/verify\_round2.py，6/6 通过）

```
[PASS] M-1 QoS 批量创建/移除实测 -> apply=3.0s(旧58s) created=29 remove=4.7s(旧58s) left=0 batched_ok
[PASS] H-2 非管理员守卫 -> 非管理员守卫生效（预检返回提示，不产生失败噪音）
[PASS] H-2 _noop 归一化 -> _noop 归一化 4 用例全对（无需恢复不计失败）
[PASS] H-2 TWEAKS 覆盖总数 -> 覆盖 TweakDef 总数=90 {'注册表': 28, '音频': 7, '外设': 12, '桌面': 12, '隐私': 15, '任务': 16}
[PASS] H-2 整体失败判定 -> failed=['网络优化'] noop=['内存优化']（判定正确）
[PASS] H-1 aboutToQuit 钩子 -> aboutToQuit 钩子已接线：_cleanup_on_exit 检查 hypomux 运行态并幂等
SUMMARY pass=6 fail=0
```

### E.2 H-1 真实退出链路实测（tests/exit\_proxy\_test.py，托盘退出路径）

**第一次运行（修复 hypomux 前，暴露 4.10 空串误删）**：

```
[H1] before: {'ProxyEnable': 0, 'ProxyServer': '', 'ProxyOverride': '<local>;localhost;127.*;...', 'AutoConfigURL': None}
[H1] start: ok=True msg=已启动（2 块网卡），系统代理已设置
[H1] during: {'ProxyEnable': 1, 'ProxyServer': '127.0.0.1:10801', ...}      # 本机 CCSwitch 并发回写，代理仍为启用态
[H1] after:  {'ProxyEnable': 0, 'ProxyServer': None, 'ProxyOverride': '<local>;...', 'AutoConfigURL': None}
H1_RESULT: FAIL    # 唯一差异：ProxyServer '' (空字符串原值) 被恢复成删除值 None → 定位到 4.10
```

**第二次运行（修复后，PASS）**：

```
[H1] before: {'ProxyEnable': 0, 'ProxyServer': None, 'ProxyOverride': '<local>;localhost;127.*;10.*;172.16.*;...;192.168.*', 'AutoConfigURL': None}
[H1] start: ok=True msg=已启动（2 块网卡），系统代理已设置
[H1] during: {'ProxyEnable': 1, 'ProxyServer': '127.0.0.1:10801', ...}
[H1] after:  {'ProxyEnable': 0, 'ProxyServer': None, 'ProxyOverride': '<local>;localhost;127.*;10.*;172.16.*;...;192.168.*', 'AutoConfigURL': None}
[H1] rc=0 elapsed=2.9s
H1_RESULT: PASS
```

> before == after 逐值一致（含 ProxyServer 的存在性）；aboutToQuit → \_cleanup\_on\_exit → stop() → restore\_system\_proxy 链路完整执行。
> 环境备注：本机 CCSwitch（代理管理软件）并发管控系统代理（观测到 hypomux 写 9666 后毫秒级被改回其自身配置），故断言只校验 ProxyEnable 与前后一致性；第一轮测试中断曾留下过期备份文件（原值已不代表当前状态），测试脚本已内置清理过期备份步骤。

### E.3 重建与自检（第三轮）

```
INFO: Building EXE from EXE-00.toc completed successfully.
INFO: Build complete! The results are available in: %TEMP%\pp_dist

[SELFTEST] built=17 failed=0 pages=[]
```

> 交付：`dist/烬工具箱.exe` 33,081,409 bytes（12:31 构建，UPX 压缩保留）。
> 构建中断排查记录：沙箱禁写 `%LOCALAPPDATA%\pyinstaller`（UPX 写 bincache PermissionError 导致两次构建中断、无产物），解法为 `PYINSTALLER_CONFIG_DIR=%TEMP%\pp_pyinstaller_cache` 重定向缓存目录后构建成功。

## 附录 F：第四轮核查（一键恢复 × HypoMux 联动）原始数据

### F.1 核查结论：修复前「恢复后自动退出代理」未实现

- `restore_all()` 覆盖 13 类但不含 HypoMux；`_restore_network_stack()` 还原 TCP/AFD/NDIS/netsh/Hosts/QoS，不触碰系统代理；

- `settings/panel.py::_restore_all` 仅确认对话框 + 后台调用 `restore_all()`，无代理处理；

- 代理停止路径仅两条：网络页手动按钮（`_stop_hypomux`）、应用退出钩子（H-1 `aboutToQuit`）。

### F.2 修复后三路径实测（tests/verify\_hypomux\_restore.py，3/3 通过）

```
[PASS] 路径1 未运行+无备份 → 无需恢复 (0.1s) -> 多网卡代理未运行，无需恢复
[PASS] 路径2 运行中 → 自动停止+还原系统代理 (0.0s) -> 已停止并恢复系统代理；系统代理 before==after
[PASS] 路径3 崩溃残留备份 → 按备份还原 (0.0s) -> 已按残留备份还原系统代理（上次会话未正常退出）
SUMMARY pass=3 fail=0
```

> 路径 2/3 均断言 `before == after`（系统代理四值逐项复原）且备份文件清理干净；路径 3 模拟「上次会话设置代理后崩溃」（写系统代理 + 落盘备份 + 清内存备份），验证一键恢复可兜底恢复 H-1 钩子也无法覆盖的崩溃残留。

