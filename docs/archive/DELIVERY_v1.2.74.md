# 交付说明 v1.2.74（2026-10-06）

> 上一版 `DELIVERY_v1.2.73.md`（10-05 交付）。**注意**：v1.2.73 的产物在 10-06 11:52 被另一路会话
> 重建并替换过一次（`1e2c40d` 只更新了 `SHA256SUMS.txt`，版本标签没变），所以那份文档 §5 里抄的
> 一组数字（`built_at` / `git_describe` / 字节数）对**当前磁盘上的产物已经作废**。
> 本笔起交付说明**不再抄产物具体数字** —— 产物指纹的唯一权威是仓库根的 `SHA256SUMS.txt`
> 与 `dist/BUILD_INFO-<形态>.json`，要数字就现场读它俩（同族教训：ISS-061/068/086）。
>
> 计数一律给现场数法，不抄数字。

## 1. 为什么做这一版

三件事，重要性递减但都进了这一版：

1. **把今日进仓的 ACE 模块拉到本仓铁律上**。另一路会话 11:49 提交 `modules/aceclean`
   （RyanCleanAOE 的 Python 重写），11:52 就用它重建了产物。功能形状是对的
   （残留清理 = 移入隔离区而非删除、IFEO 优先级降级可恢复、不自动停反作弊服务），
   但它带着两条**会真实损坏用户配置**的缺陷，并把两道既有闸弄红：
   - ISS-097（P1）：写 HKLM 的 `IFEO\<exe>\PerfOptions\CpuPriorityClass` **从不读原值**，
     于是「恢复」只能无条件 `DeleteValue`，且**恒定返回 ok=True**。
   - ISS-098（P1）：隔离区只留裸文件名、不记原路径，于是「一键还原」把
     `<ACE>/logs/a.log` 放回 `<ACE>/a.log` 并报告「已还原 N 个文件」。
   用户拍板「我不知道，你帮助他们来」⇒ 本路会话接管修完（提交 `32b4ead`）。
2. **把 v1.2.73 之后所有「只在源码里、没进过产物」的收口一次落地**：托盘「退出并恢复调度状态」、
   `closeEvent → aboutToQuit → 统一回切`从静态断言变成真事件循环实测、改动前快照按**进程实例**
   归属（ISS-090）、快照回收（ISS-091）、退出侧改读磁盘（ISS-089）、调度页四态可区分（ISS-092）、
   拒绝文案按原因种类计数（ISS-093），以及三条闸的判据缺陷（ISS-094 单向 / ISS-095 存在量词 /
   ISS-096 射程只有 2/21）。
3. **一条只有拿真注册表跑一遍才看得见的缺陷**（ISS-100）：见 §6 第一条前面的取证。

## 2. 改了什么

| 文件 | 改动 |
|---|---|
| `modules/aceclean/engine.py` | IFEO 侧：三态读取（`registry.probe_value`）⇒ **任一个读不到就整批拒写**；原值快照 `aceclean_state.json` **先落盘**（落盘失败 ⇒ 一条都不写）；写入走 `WriteTxn`（`backup(target=("ifeo", exe))` + `read_back` + `expect=IDLE`，中途失败回滚本事务已写项）；恢复按快照逐条回写（`None` ⇒ 删除、有值 ⇒ **写回那个值**），失败条目留在快照里可重试，没快照走 `Result.skipped`（`noop=True`）。隔离区侧：搬之前先把 `文件名 → 原路径` 写进批次目录的 `aceclean_originals.json`，**记录失败就不搬**；还原默认读清单，缺清单的老批次如实标 `exact=False` / `relocated` / `ok=False`；同秒批次撞名时清单**合并不覆盖**。归属侧：`priority_status` 的「本工具改过」只认**改动前快照**，四档 `ours / other / unset / unreadable` 计数守恒；17 处裸结果字面量全转 `Result` |
| `modules/aceclean/panel.py` | 标签「优先级降级：」⇒「优先级状态：」；进程枚举失败画成「读不到进程表 —— …」而不是「无 ACE 进程」；批次行标出「缺原路径清单，还原位置不保证」；**「应用降级」的二次确认写出这次会覆盖谁的什么值**、以及「恢复时按原值写回、不是删除」 |
| `tests/test_aceclean_priority.py` | **新增 37 项**（IFEO 写前备份 / 事务回滚 / 按原值恢复 / 隔离区清单 / 归属四档 / 界面诚实性） |
| `tests/verify_backup_before_write.py` | `_write_cpu_priority` 按**底层原语**、`_restore_one_priority` 按**还原路径**逐条登记（带理由）。登记之后这道闸的 ∀ 判据（ISS-095）继续对新模块生效 |
| 调度侧（`modules/sched/{engine,enforce,panel}.py`、`core/framework/{lifecycle,bootstrap}.py`、`core/{app,config}.py`、`tray/tray_manager.py`） | v1.2.73 之后那批：快照按进程实例归属（`GetProcessTimes` + `snapshot_is_stale()` 三处共用一份判定）、`prune_dead()` 三道拒绝闸 + `sched_prune_on_boot`、`exit_targets()`（磁盘 ∪ 内存 + 存活筛）、托盘第三项递旗、调度页四态标注、拒绝文案两档 |
| `tests/run_all.py` + 三个闸 | 玩家时间线判据从单向改五向（存在?/行数/内容 SHA）+「本次没有参与判定」明写；备份闸调用方判据从 ∃ 改 ∀ + 新增 `CALLER_EXEMPT`；隔离闸射程从写死 2 个文件改成现场枚举 `tests/test_*.py` 并打印分母 |

## 3. 典型使用路径

1. **ACE 残留清理**：系统清理页底部 → 「扫描残留」→ 勾选（驱动默认不勾）→ 「移入隔离区」。
   还原时批次列表会写明这个批次**有没有**原路径清单；有 ⇒ 放回原目录，没有 ⇒ 只能放回 ACE 目录根
   且 `ok=False`（不会报成功）。
2. **优先级降级**：先看状态行「优先级状态：本工具改过 a/4 个；没动过 u/4 个；另有 o/4 个带着
   **不是本工具设的** CpuPriorityClass（实际值 …）」→ 点「应用降级」时确认框会把将被覆盖的那几个值
   列出来 → 应用 → 「恢复默认」按快照**写回原值**（不是删除）。
   没点过本功能时「恢复默认」会说「没有本工具的 IFEO 改动前快照」并标记为**没做**（`noop`），
   不会假装恢复过。
3. **调度页常驻规则**（v1.2.73 起的既有能力，本笔只是把它带进产物）：见 `DELIVERY_v1.2.73.md` §3。

## 4. 验证记录

| 层 | 命令（现场跑，不要抄结论） | 结果 |
|---|---|---|
| 全量套件 | `python tests/run_all.py --all` | SUITERC=0；单测 **837** 项 + 全部 verify 脚本，全日志 `grep -c FAIL` = 0 |
| 结果契约棘轮 | `python tests/verify_result_contract.py` | R1 违规 0、R2 394、R2b 468、R3 109 —— 三项**等于基线**（没抬） |
| 写前备份闸 | `python tests/verify_backup_before_write.py` | 3/3；25 个硬写入站点全部已复核，登记清单 25 条 |
| 二次确认 | `python tests/verify_ui_confirm.py` | 5/5，未确认 0 个 |
| 测试文件形状 | `python tests/verify_test_file_shape.py` | 6/6 |
| 隔离闸射程 | `python tests/verify_tests_isolated.py` | 打印「射程：现场枚举到 N 个」，N 随测试文件数自动变 |
| 界面遍历 | `python tools/walk_pages.py` | `pages=14 built=14 failed=0 dead_button_pages=0`，rc=0 |
| ACE 单元 | `python tests/test_aceclean_priority.py` | 37/37 |
| **反证** | 两批共 **19 处**（`M1–M11 + G1–G2` 共 13 处、归属判据 `M12–M17` 共 6 处） | 19/19 全被抓；每处先 `ast.parse` 校验合法、每次独立 `PYTHONPYCACHEPREFIX`、跑完逐字节还原核对 SHA |
| 只读取证 | 见 §6 第一条 | 四个 SGuard 键的现状、值内容与键写入时间 |
| **产物里到底有没有新模块** | 读归档索引，**不要**查 `dist/` 里有没有 `.py`（PyInstaller 不装源文件，那样查必然假阴性）：`CArchiveReader(exe).open_embedded_archive("PYZ.pyz").toc` | onedir 与 onefile **各 339 个模块**，`modules.aceclean.engine` / `.panel` / `modules.sched.enforce` / `.presets` / `core.cpu_topology` / `core.framework.write_txn` 六个点名**全在包内（缺 0 / 应含 6）**。两形态的 PYZ 模块数相同 ⇒ 形态差异不会藏住漏包 |
| 产物内界面自检 | `tools/build.py --both --selftest` 的构建期自检（在**打包后的 exe 里**跑 `CHUDONG_SELFTEST=1`） | 两形态都 `[SELFTEST] built=14 failed=0`。这条才是「装好的东西打得开、14 页建得出来」的证据 —— `walk_pages.py` 跑的是源码树，看不见漏包 |
| 产物态 | `python tools/build.py --both --selftest` + `tests/verify_cli.py` + `tools/sync_shortcut.py --check` + `tools/verify_head_clean.py` | 见 §5 |

## 5. 产物态验证与指纹

**不抄数字**。要核对自己跑：

```
python -c "import json,glob;[print(p, json.load(open(p,encoding='utf-8'))) for p in sorted(glob.glob('dist/BUILD_INFO-*.json'))]"
type SHA256SUMS.txt            # 或者 python -c "print(open('SHA256SUMS.txt',encoding='utf-8').read())"
python tests/verify_cli.py     # 源码 / onedir 产物 / onefile 产物 三种形态
python tools/walk_pages.py
python tools/sync_shortcut.py --check
```

- 权威顺序：`SHA256SUMS.txt`（产物哈希，含字节数注释）> `dist/BUILD_INFO-<形态>.json`
  （`built_at` / `version` / `git_head` / `git_describe` / `dirty`）> 本文。
- `dirty=true` 是**流程固有形状**：先构建才能把哈希与版本钉写进同一笔提交，构建时工作树必然带着
  本笔未提交的文档改动。这个字段存在的意义就是让这件事可见，不要把它改回"看起来干净"。
- 产物里到底有没有某个新模块，**不能**用"文件在不在 `dist/`"判断（PyInstaller 不装 `.py` 源文件，
  那样查必然假阴性）；读归档索引：`CArchiveReader` 取 `PYZ.pyz` ⇒ `ZlibArchiveReader` 解 TOC。

## 6. 已知限制与诚实边界

- **ISS-100 的本机取证（这是本笔最值得读的一条）**：`priority_status` 旧判据是
  「值非空 ⇒ 已设优先级降级」。拿真注册表跑一遍发现本机四个 `IFEO\SGuard*.exe\PerfOptions`
  上的 `CpuPriorityClass=1`（**REALTIME，最高**）根本不是本工具写的 —— 每个键带着
  `PagePriority / SchedulingCategory / IoPriority / MemoryPriority / IoReadPriority /
  IoWritePriority` 共 7 个值，键的 last-write 是 **2026-01-10 21:57:07** 与
  **2026-09-19 11:24:39**，都早于本模块进仓（10-06 11:49），而本工具只写一个值且写的是 5。
  所以「原本设过值 ⇒ 恢复时被删掉」在这台机器上**不是假设**；今天还没发生，
  因为 `aceclean_state.json` 与 `ace_quarantine` 都不存在（本工具从未被点过）。
  复现：仓库父目录跑
  `python -c "import sys;sys.path.insert(0,'.');from chudong_toolbox.modules.aceclean import engine as e;print(e.priority_status()['msg'])"`；
  键时间用 `winreg.QueryInfoKey`，⚠ 它返回**原始 FILETIME**，不换算就 `time.localtime()`
  在 Windows 上抛 `OSError: [Errno 22] Invalid argument`，看起来像"键打不开"
  （本笔第一版取证脚本就在这儿假红了一次）。
- **ACE 的 IFEO 写路径没有真在本机写过**。它需要管理员，而且会覆盖上面那四个真实存在的值 ——
  这不是"缺证据"，是**本笔刻意不做的破坏性动作**（台账禁令：AI 不代跑 `--live`）。
  判据来自 37 项单测 + 19 处反证 + 只读取证；`真写 HKLM 后读回`这一段仍未实测。
- **事故经过要留在这里**：另一路会话 10-06 11:52 用**带缺陷的** aceclean 重建了 v1.2.73 产物并部署，而版本标签没变、交付说明没提它 —— 也就是说那两个小时里桌面上装的是一份含 ISS-097/098 的产物。本笔（14:01 重建 + 版本钉 1.2.74 + `tools/sync_shortcut.py --check` 已指向新 onedir）把它顶掉了。
  **更正（同日 15:0x，ISS-101）**：本笔原先在这里写「旧目录被改名保留为 `dist/烬工具箱_old_20261006_140049`，确认可用后可手动删」—— 那句话**已经不成立**：现在 `os.listdir('dist')` 里没有任何 `_old_` 目录（14:02 还能列到，之后被谁删的无法归因，同期本机有多个会话在跑）。也就是说**磁盘上没有可回退的上一版产物**；要回退只能从 `c139e6e`/`dfab0ab` 重建。这不是新缺陷，而是那句错话的来源被登记成 ISS-101：`build.py` 的清理日志当时写的是策略（「保留最近 1 份」）而不是结果，所以没有任何输出能让人发现自己其实在说假话。**现场自查命令**（比本文任何数字都可靠）：
  `python -c "import os;print([n for n in os.listdir('dist') if '_old_' in n] or '无可回退旧产物')"`
- **跨处理器组的机器不提供核心绑定**（`STATUS.md` §6.6 / ISS-085）：读不回就不改。
  本机是 AMD 7945HX（32 线程单组、EfficiencyClass 全 0），所以「跨组拒绝」与「P/E 方向」
  两条判据只有合成拓扑 + 微软文档原文证据，**没有真跨组硬件实测**。
- **NVIDIA DRS 第三方保存被驱动拒绝**（§6.1）：外部限制，已定调不再投入。
- **本机零杀毒**（Defender 被拆除）：交付说明**不写**「已验证无杀软误报」—— 那个观测面不存在。
- `docs/ACCEPTANCE_v1.2.50.md` 仍有若干行需**用户人工点检**（高风险路径）。
- 参考对象的「优先核心 / 调度模式（默认 V4）」这类粗粒度抽象我们没有对应物。

## 7. 下一步

1. `docs/ACCEPTANCE_v1.2.50.md` 的人工点检项（需用户）。
2. 生产审计 `%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 里累积的 `live_*` 行（约 4 成体量）：
   方案已定（先备份，只删 `action` 以 `live_` 开头的行，报前后行数），**等用户点名才动**。
3. ACE 模块的其他子能力（服务枚举 / 驱动安装状态）目前是只读展示，未纳入本仓契约层；
   如果继续做，先按本笔的三把闸（写前备份 / 结果契约 / 读不到 ≠ 没有）过一遍再进仓。
