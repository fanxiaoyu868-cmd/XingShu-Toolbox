# 烬工具箱 v1.2.101 交付说明（2026-10-17）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。§3 的数字跑完才填。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

只有一件事：**关掉 ISS-189** —— 服务型声明 `ServiceDescriptor.title` 这个字段被删掉。

它是一个**必填、零消费方、门禁也不核**的字段，而且 15 个同时声明 `PAGE` 与 `SERVICE` 的模块里
有 **10 个两边名字不一样**：

| 模块 | 界面名（`PAGE.title`，保留） | 服务名（`SERVICE.title`，删除） |
|---|---|---|
| sched | 应用调度 | 进程调度 |
| cleanup | 系统清理 | 磁盘清理 |
| network | 网络加速 | 网络优化 |
| color | 显卡色彩 | 色彩管理 |
| dlss | 显卡与游戏优化 | DLSS / 图形 |
| backend | 后台与遥测 | 后台服务（聚合页） |
| experience | 体验微调 | 体验微调（聚合页） |
| feedback | 反馈与报告 | 问题反馈 |
| revkit | 逆向工具箱 | 逆向工具包 |
| services | 系统服务 | 服务优化 |

另外 5 个（`corex` / `dashboard` / `power` / `settings` / `tweaks`）两边同名。

**为什么这版动手而不是等拍板**：用户 10-17 说「继续未完成的任务」，没有指定选 ① 接消费方还是
② 删字段。我按 ② 做，三条理由与"反过来走 ① 随时可以"的说明都写在台账行里，不只写在这里。

## 1. 改动与判据形状

- `core/framework/descriptor.py`：删 `ServiceDescriptor.title` 字段；docstring 里补一段
  **"本声明不带人类可读名"** + 为什么（防止下一个人再把它加回来）。
- 32 份 `modules/*/manifest.py`：删 `SERVICE` 调用里的 `title=` 一行。
  按 AST 定位 `ServiceDescriptor(...)` 的行范围再删行，**不碰 `PAGE` 的 title**
  （复核：改后 `ServiceDescriptor` 32 个全部无 title、`PageDescriptor` 仍是 15 个）。
- `tests/test_service_manifest.py`：原来那条 `test_titles_are_non_empty` 断言
  `assertTrue(d.title.strip())` —— **给死字段断言非空不是消费方**，它是这个字段全仓唯一的读者。
  换成两条锁：
  1. `dataclasses.fields(ServiceDescriptor)` 里**不许**再有 `title`（反向锁）；
  2. `PAGE.title` 仍然存在、非空，且 **PAGE 声明数 == 15**（正向锁）。
     第二条不是凑数：只有第一条的话，"把界面名也一起删掉"会让它以前两处都"没有 title"的方式**通过**。
- `tests/verify_service_manifest.py` / 合成探针：5 处 `ServiceDescriptor(id=..., title=...)` 跟着改。
- 台账：ISS-189 `open → fixed`（`fixed 180 → 181`、`open 4 → 3`）；
  ISS-137 的剩余面**同日改口径** —— 它此前记为"= ISS-189"，现在换成一个还没判定的事实：
  类别「隐私」同时出现在体验微调（2 张）与后台与遥测（15 张）两页，
  **没判它算不算"同一能力散落"**。没判之前 ISS-137 不许关闭。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/test_service_manifest.py            # 22 条（含新两条锁）
"$PY" tests/verify_service_manifest.py          # 32 模块字段级双向核对
"$PY" tests/verify_ledger_consistency.py        # 台账计数与状态
"$PY" tests/run_all.py --quick
QT_QPA_PLATFORM=windows "$PY" tools/walk_pages.py --dead-ok
QT_QPA_PLATFORM=windows "$PY" tests/verify_ui_geometry.py
"$PY" -B tools/build.py --both --selftest
"$PY" tests/verify_cli.py
"$PY" -B tmp_verify_artifacts_1301.py           # 产物态：字段真的不在了 + PAGE 名仍在
```

**变异反证**（两条锁各配一个变异，证明它们不是恒真）：
`tmp_iss189_mutations.py` —— ① 把 `title` 加回 dataclass ⇒ 反向锁必须红；
② 把某个 `PAGE.title` 清空 ⇒ 正向锁必须红；③ 两条锁都在时必须是绿。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前
- **第一条权威读数就红了**：`Ran 1780 / FAILED (failures=1)`，红在
  `TestDocConsistency.test_no_stale_self_declared_current_version(doc='HANDOFF.md')` ——
  HANDOFF 有**两处**版本号（标题 + §1 版本行），我只改了标题。这是**我连犯第二次的同一个错**
  （上一版 v1.2.100 也栽在同一行）。判据抓得对，但它只报文件名、不报行号，所以每轮都要重跑一遍全套
  才知道是哪一行 ⇒ 顺手把工具修了：新增 `_current_version_claim_sites()`，
  失败信息现在带 `位置（行号, 值）`。
- 修完重跑：**rc=0**、`Ran 1780 tests in 38.207s` / **`OK (skipped=1)`**、verify 脚本全 PASS。
  条数与 v1.2.100 相同（1780）：本批是**换掉**一条断言（`test_titles_are_non_empty` → 两条锁），
  不是新增用例数 —— 这个"没变"本身是"没拿旧断言凑数"的旁证。
- `test_service_manifest.py` **22 条全绿**；`verify_service_manifest` **32 个模块**字段级双向核对一致；
  `verify_ledger_consistency` **28/28**（`fixed 181` / `wontfix 5` / `open 3`）。
- **两条锁的变异反证 6/6**（`tmp_iss189_mutations.py`，喂合成类与合成页面表给**判据自己的函数**）：
  干净态两条都为空；M1 把 `title` 加回 dataclass ⇒ 反向锁红；M2 一个 `PAGE.title` 是空白 ⇒ 正向锁红；
  M3 页面数 15→14 ⇒ 红；M4 界面名全删 ⇒ 红。
  脚本还打印了这条的关键证据：**M4 场景下反向锁仍然为空**（`True`）——
  这就是"只写反向锁会被『两边都删了』骗过去"的实测形状，不是修辞。
- 结构复核（AST，不靠 grep）：32 个 `ServiceDescriptor` 调用**全部无 `title`**、
  15 个 `PageDescriptor` 的 `title` 一处未少。

### 3.2 构建（`tools/build.py --both --selftest`）

`rc = 0`：

- 前置闸 `✓ 交付说明存在：docs/DELIVERY_v1.2.101.md`；两形态各自启动的界面自检均
  `[SELFTEST] built=15 failed=0 failed_pages=[]`；快捷方式 `v1.2.100 → v1.2.101`，其余四项逐字未变。
- `SHA256SUMS.txt` 重写（`# 版本: v1.2.101 生成时间: 2026-10-17 23:09:50`）：
  onefile `94032348d48591d0b4bcbec121d54c35c4c024576e96170f3d768b00176c6fb8` = 34 921 606 B；
  onedir `dd26b5f68c6f1082cf303177cc2361c6e59e846e8007caf435b88b5c07090d56` = 3 574 800 B。
- 体积对照 v1.2.100：onefile **−1 401 B**（方向与"删掉 32 个字符串常量 + 一个字段"一致，
  这是本版唯一能归因的一笔）；onedir 启动器 **+35 B**。
- **顺带把上一版留的那个"未归因"收了一点**：v1.2.100 我写过 onedir 启动器 +1 166 B 未归因。
  本版应用代码**变小** 1.4 KB，而 onedir 启动器只动了 +35 B —— 两个数据点合起来说明
  **onedir 启动器的体积不跟应用代码走**（它只是启动器 + 版本资源），所以那两笔 +3 339 / +1 166
  大概率是版本资源/对齐噪声。样本只有 2 次对照，写到这里为止，不当结论用。

### 3.3 构建之后的产物态核对

`tmp_verify_artifacts_1301.py`（同一套 code object 递归核对，判据自证 **12 条合成全 True**）：

| 核对面 | onefile | onedir |
| --- | --- | --- |
| `FileVersion` / `ProductVersion` | 1.2.101.0 / 1.2.101.0 | 1.2.101.0 / 1.2.101.0 |
| PYZ 模块条目 | 371 | 371 |
| 符号命中（含 v1.2.100 的全部断言：`build_card_grid`/`plan_card_tabs`/两张分组表/调用点/`collapse_state`/`health_rows`…） | 14/14 | 14/14 |
| 字面量命中（旧 16 项 + **15 个页面名各自出现在自己的 manifest 里**） | 31/31 | 31/31 |
| 反向锁（旧 13 项 + **10 个被删的服务名不再作为整串常量出现在 manifest 里**） | 23/23 | 23/23 |
| manifest 扫过 | 15 | 15 |

两形态 `[SUMMARY] OK`。构建后另跑：`verify_cli` 105/105（3 形态）、`verify_frozen_bundle` 1/1、
`verify_cli_imports_packaged` 1/1、`verify_feature_smoke` 26/26、`verify_ledger_consistency` 28/28、
`verify_service_manifest` 1/1、`verify_no_dead_symbols` 1/1。

**这条新判据第一版写错、被实跑打回，两处口径都是那么修回来的**（记下来，因为它比"删了什么"更值钱）：
第一版断言"这 10 个词不许再出现在 `modules/*` 的任何常量里"，按**子串**扫全部模块，
结果报了三条假红 —— 「进程调度」是 `sched/engine.py` 的 docstring 与一句失败文案、
「网络优化」是 `restore_all` 的**恢复步骤名**、「服务优化」在 `services/manifest.py` 的 `notes=` 散文里。
它们本来就该在包里；我删的是一个**字段**，不是这些中文词。
收窄成两条：① 只扫 `modules.*.manifest`（`SERVICE.title` 唯一住过的地方）；
② 按**整串常量**判（`has_lit`），藏在更长句子里不算残留。
正向那一半同时改严：15 个页面名必须出现在**各自那个** manifest 的常量里，
不是"在包里某处存在"——后者会被别的模块恰好写过同一个词蒙过去。
两处收窄都由 `teeth` 的第 12 条钉住（合成一份带 `title="进程调度"` 的 manifest 必须被抓到、
一份只在 `notes` 散文里含「服务优化」的必须放过，且证明子串口径会误判它）。

**口径边界**：本节证明"字段与那 10 个字面量真的不在产物里、15 个界面名真的在"，
不证明界面渲染正确（`verify_ui_geometry` / `walk_pages` 没有产物分支）。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. 上一版产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.100    生成时间: 2026-10-17 19:44:20
3a112105063657b4b44996c29f0ef67f633f8ecab5458eccd3c1696d0e3b36ac  dist/烬工具箱.exe   # onefile, 34923007 bytes
cab9aa383ce351e8bbde87a7d604904ab172bbe093bd87cd45ef813f3a97287c  dist/烬工具箱/烬工具箱.exe   # onedir, 3574765 bytes
```

## 6. 已知边界与遗留

1. **本版的"删字段"是可逆的，但反转不是免费的**：若以后要选 ①（CLI / 审计显示服务名），
   必须先把那 10 个第二名字与界面名对齐，否则用户在 CLI 里读到的名字和界面对不上 ——
   那正是 ISS-137 在治的病，得单独一批做。
2. **ISS-137 仍 open**，剩余面见 §1 最后一条（「隐私」类别两页并存，未判定）。
3. **ISS-151 仍 open 且属主是另一路会话**：本批不抬基线；它若在满套件里命中，照实写成红。
4. **ISS-177 是 blocked**（本机没有文档化写出口），不是"没做"。
5. `verify_ui_geometry` 与 `walk_pages` 仍**没有产物分支**：界面读数是源码态离屏渲染的。
6. 本机零杀毒（Defender 是被拆除的，不是关闭），故本文件**不写**「已验证无杀软误报」。
