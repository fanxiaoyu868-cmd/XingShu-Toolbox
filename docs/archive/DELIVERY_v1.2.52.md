# 交付说明 v1.2.52（2026-09-25）

> 面向：接手本项目的其他 AI（Contributor / Maintainer / Maintainer / Maintainer）与用户本人。
> 权威事实源仍是 `AGENTS.md`；本文件只回答"这次交付了什么、怎么用、还差什么"。
> 深度状态见 `STATUS.md`，快速入口见 `HANDOFF.md`，缺陷台账见 `ISSUES.md`。

---

## 1. 本轮做了什么

在**不推倒可用产品**的前提下，用 strangler（绞杀式增量）落地了新核心框架的前四件套，
并把已验证可运行的既有模块逐个接上去。**没有丢弃任何既有实现**：`core/` 13 个基础件
（原子写、子进程编码自适应、任务线程、确认弹窗、主题、备份存储…）全部原样保留并被新框架调用。

| 组件 | 文件 | 解决的问题 |
|---|---|---|
| **F1 描述符注册表** | `core/framework/descriptor.py` + `registry.py` + 11 份 `modules/<id>/manifest.py` | 铁律 2「`NAV_GROUPS`/`_page_specs`/`_SEARCH_EXTRA` 三处顺序必须 1:1」原先靠人记，现由**一份声明派生三个视图**，结构上不可能错。`app.py` 删掉 41 行手工字面量 |
| **F2 受保护写入事务层** | `core/framework/write_txn.py` | 台账 39 项里**至少 9 项属同一族**（无备份即写、写失败假报成功、回滚丢备份、未落盘也报成功）。现强制：未备份→**拒绝执行写函数**；成功只认返回值/读回比对；失败逆序回滚且回滚失败**保留备份**；统一落审计 |
| **F4 生命周期** | `core/framework/lifecycle.py` | 退出回切的**顺序即口径**（stop → wait_idle → 仅游戏未运行时回切），原先埋在 Qt 槽里没法测，现可断言调用顺序 |
| **F5 启动编排** | `core/framework/bootstrap.py` | `main.py` 223 行 → 31 行，只留必须在导入业务包之前做的两件事（sys.path、隐藏子进程窗口） |

**已迁到 F2 的生产模块**（44 项写入）：`privacy` 15、`desktop` 12、`rt/_game` 10、`audio` 7。
每次迁移都用 mock 记录新旧实际发出的备份/写入/还原调用做**逐项等价比对**（不是"看起来一样"），
确保用户磁盘上已有的备份仍然可用——别名与 tweak id 一字未改。

**修掉的缺陷**（均已登记 `ISSUES.md`）：
- **ISS-038**：两套单测每跑一轮就往真实 `%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 追加 9 行
  伪造条目（设置页「变更审计」直接展示/导出），并写 `jin.log`。⇒ 该文件 145 行全是测试噪声，
  **T91 变更审计此前零条真实记录**。现由 `tests/_env_guard.py` 在导入期一处收口。
- **ISS-039**：上一条的修复自身引入——`run_all` 在本进程内跑单测，被改写的 `LOCALAPPDATA`
  会传给后续 verify 子进程 ⇒ 门禁"沙箱对沙箱"恒 PASS、"列真实备份清单"类脚本静默空跑。
- **ISS-040**：`backend`/`experience` 两个聚合页的包 `__init__` 即时 import 面板 ⇒ 懒加载名存实亡。
- **ISS-042**：冻结版缺 manifest 导致 **exe 启动即 `ModuleNotFoundError`**，且首版修法
  **静默返回 0 个模块名**（`NAV_LAYOUT` 是带注解赋值 = `ast.AnnAssign`）。开发态 236 项全绿而
  产物一打开就崩，只有真跑 exe 才暴露。

---

## 2. 最终目录与文件结构

```
<repo-root>\           ← 与游戏仓完全隔离（实测零交叉引用）
├─ main.py                    31 行   入口：sys.path + 隐藏控制台，其余交给 bootstrap
├─ __init__.py                        版本 / 包说明（含"新增页面只需两步"的新契约）
├─ build.spec                         打包配置；manifest 的 hiddenimports 由 NAV_LAYOUT 派生
├─ core/
│  ├─ framework/            【新建】 新核心框架
│  │   ├─ descriptor.py                PageDescriptor / NavGroup / 风险常量
│  │   ├─ registry.py                  唯一事实源：nav_groups() / page_specs() / search_extra()
│  │   ├─ write_txn.py                 F2 事务层（含 success_msg 保住原文案信息）
│  │   ├─ lifecycle.py                 F4 启动动作 + 退出回切（顺序可测）
│  │   └─ bootstrap.py                 F5 应用编排 + 无头自检
│  ├─ app.py                          MainWindow（现为注册表的**消费方**；退出清理委托 lifecycle）
│  └─ (13 个既有基础件)                  config/log/jsonstore/subproc/taskrun/worker/ui/icons/
│                                       theme/admin/backup_store/registry/winreg/restore_point/
│                                       cpu_topology/tweak_panel —— 全部保留，未重写
├─ modules/<24 个>/                    功能模块；11 个成页的各有 manifest.py
├─ tests/
│  ├─ _env_guard.py           【新建】 导入期把 LOCALAPPDATA/APPDATA 指向临时沙箱
│  ├─ test_framework.py       【新建】 框架回归 29 项（等价性 golden / 懒加载 / F2 / 打包派生）
│  ├─ verify_tests_isolated.py【新建】 门禁：跑单测不得写真实用户目录
│  ├─ verify_write_txn_live.py【新建】 门禁：真注册表探针键跑 F2 往返 + 失败回滚
│  ├─ test_unit / test_highrisk / verify_* / run_all.py
├─ tools/
│  ├─ verify_head_clean.py    【新建】 门禁：不依赖工作树验证 HEAD（防"提交里引用了不存在的代码"）
│  ├─ build.py / ai_lock.py / apply_drs_now.py
├─ docs/
│  ├─ DELIVERY_v1.2.52.md     【本文件】
│  ├─ DISPATCH_20260925.md    【新建】 派工书（可粘贴给 Maintainer / Maintainer）
│  └─ ACCEPTANCE_v1.2.50.md            实机点检清单（仍适用）
└─ dist/烬工具箱.exe + dist/烬工具箱/     双形态产物，SHA 见 SHA256SUMS.txt
```

---

## 3. 核心功能要点与典型使用路径

11 页导航（顺序即索引）：

| 页 | 典型路径 |
|---|---|
| 首页总览 | 启动即见 CPU/内存/GPU/磁盘/网络延迟瓦片 → 「一键诊断」给瓶颈推荐 → 场景档（电竞/会议/静音）一键应用 → 「记基线/复测对比」看优化前后 A/B |
| 显卡与游戏优化 | 扫描游戏 → DLSS 模型替换/还原；驱动预设（K 模型/Dun极意）应用（**注意 §5 外部限制**）；显卡型号伪装；PSO/着色器缓存清理 |
| 系统优化 | 注册表优化项、内存优化、启动项、服务、Win32 调度、一键恢复（含变更清单预览） |
| 系统服务 / 电源方案 / 系统清理 / 网络加速 | 分组预设精简；电源方案与防漂移锁；白名单清理 + WinSxS；DNS/TCP/网卡/Hosts/QoS + 诊断与端口 |
| 体验微调 / 后台与遥测 | 键鼠响应、资源管理器、桌面提示；隐私遥测/权限/计划任务 |
| 设置 | 主题、自启动、监控显卡选择、备份管理、**变更审计**时间线与导出、应用内定时调度 |
| 反馈与报告 | 本地错误报告，导出 Markdown/JSON/纯文本 |

**典型完整路径（游戏前→游戏后）**：首页「一键诊断」→ 选电竞档 → 首页「游戏模式（一键编排）」→
进游戏（若开了自动侦测，命中进程自动应用深配置）→ 退出工具箱时按 §F4 顺序**只在游戏未运行时回切**。

**首次启动**：非管理员也能打开（页面会给出提权提示）；系统级写操作一律
`is_admin()` + `core/ui.confirm` 二次确认 + 备份可还原（铁律 3）。

---

## 4. 验证记录（本轮全部实跑，非引用）

| 项 | 命令 | 结果 |
|---|---|---|
| 单测合跑 | `python -m unittest discover -s tests -p "test_*.py"` | **241/241 OK** |
| 单测分跑 | `test_unit` / `test_highrisk` / `test_framework` | 177 / 23 / 41 全 OK |
| 无头自检（源码） | `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 python main.py` | `built=11 failed=0` rc=0 |
| **无头自检（产物）** | 直接跑 `dist/烬工具箱.exe` 与 `dist/烬工具箱/烬工具箱.exe` | 各自 `built=11 failed=0`，**rc=0** |
| 逐页渲染审计 | 离屏实例化 11 页并截图 | 11/11 构建、335 个按钮、**无可疑未接线按钮** |
| 安全组套件 | `python tests/run_all.py --quick` | 单元测试 PASS / verify 脚本 PASS |
| 越界写入门禁 | `python tests/verify_tests_isolated.py` | 真实用户目录逐字节不变（38 项）**0 泄漏** |
| F2 真机往返 | `python tests/verify_write_txn_live.py` | 10/10（含"失败项前两条被真实回滚"） |
| HEAD 自洽门禁 | `python tools/verify_head_clean.py` | 干净解包跑通全量单测 |
| 打包派生 | `TestBuildSpecDerivesManifests` | 11 个 manifest，与注册表一致 |
| 资源告警 | `python -W default -m unittest discover ...` | ResourceWarning **0 条** |
| 与游戏仓隔离 | `grep -rIn "造梦\|bahuang\|godot\|\.tscn\|res://"` | **0 命中** |

---

## 5. 已知限制（诚实清单）

1. **NVIDIA 驱动预设（DRS）无法落盘** —— 本机驱动 581.08 对第三方进程 `SaveSettings`
   恒返回 -175，官方 Profile Inspector 同样失败。**用户 2026-09-10 已决定不再投入**。
   界面已按 `saved` 如实报"未生效"，不会假报成功。K 模型/Dun极意属此限制范围内。
2. **AMD/Intel 显卡仅探测降级**：能枚举适配器名，但温度/频率/功耗等指标只支持 NVIDIA，
   非 N 卡显示「—」是预期行为，**不做 Adrenalin 级驱动写入**。
3. **`nvdrs/_bindings.py` 结构体偏移是实测标定值**（PROFILE=4116 / SETTING=12320 /
   `u32CurrentValue`@8220），换驱动版本需重新标定；本轮刻意未碰。
4. **ISS-041 存量 40 处**：`rt/_system` 24、`peripheral` 5、`rt/_privacy` 4、
   `win32sched` 2、`rt/_common` 2、`gpu_registry` 1、`powercfg` 1、`restore_all` 1
   仍是手写 `{"ok": ok, "msg": "已…"}` 形状。**显示层已统一**（失败时"已…"渲染为"未能…"），
   所以用户可见矛盾已消除；缺的是"多值写入中途失败不回滚"——`rt/_system` 24 处**全是单值写入**，
   实际回滚收益低，故本轮未动，已写成可派工条目（`docs/DISPATCH_20260925.md`）。
5. **ISS-015 实机人工点检未做**：高风险路径（场景档/审计/诊断/调度/退出回切/
   effect-verify/九类抽验/多卡索引）需**你在可回滚环境**逐项点检，步骤在
   `docs/ACCEPTANCE_v1.2.50.md`。AI 未获授权跑 `--live` 或真实 `restore_all`，本轮亦然。
   ⇒ 本轮所有写入路径验证都是 mock 或**自建探针键**，没有改你任何一条真实设置。
6. **开机自启是否安装仍待你拍板**（`--install-autostart` 会写用户「启动」文件夹）。
7. **变更审计从空开始**：旧的 154 行测试噪声已移开归档
   （`%LOCALAPPDATA%\烬工具箱\change_audit.jsonl.purge-20260924-noise` 及同名 `.bak-*`，可删），
   所以设置页现在看不到历史——那是假的，不是丢了。

---

## 6. 后续待办（按价值排序）

| 优先级 | 事项 |
|---|---|
| P1 | 继续把 F3 capability 落地（动作级风险与能力索引），让 `scenes`/`diagnose`/`scheduler` 的编排由声明驱动 |
| P2 | 按 `docs/DISPATCH_20260925.md` 清 ISS-041 剩余 40 处（helper 已在 `rt/_common.run_txn_apply`，迁移=填表） |
| P2 | 用户执行 `docs/ACCEPTANCE_v1.2.50.md` 实机点检；拍板开机自启 |
| P3 | `modules/tweaks`（4,596 行）与 `modules/gpu`（3,669 行）内部再分层，降低单文件体量 |
| P3 | 把 `build.spec` 手抄的 panel hiddenimports 也改由注册表派生（manifest 已做，panel 尚未） |
