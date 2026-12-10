# 烬工具箱 v1.2.100 交付说明（2026-10-17）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。**§3 的数字在跑完之后才填**，构建只要求文件在。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

ISS-137 的**密度第三刀**：系统优化页「系统设置」那一整列 28 张注册表卡不再一屏滚到底。
这一刀顺带把"卡片网格 + 分页规则"收成一份实现，并补上分页规则此前**完全没有判据**的洞。

| 面 | 改了什么 | 为什么是这个形状 |
|---|---|---|
| 共用实现 | `core/tweak_panel.py` 新增 `build_card_grid()`（建卡→分组→分页→滚动区）与纯函数 `plan_card_tabs()`；`TweakCardsPanel._setup` 改为调用它 | 系统优化页此前**自己手搓**一份 `i//2, i%2` 网格：没有 `setColumnStretch`（就是 v1.2.99 那 166px 假裁字的上游形状）、没有分页、没有"类别不许漏"的校验。两份网格实现必然分叉 |
| 系统优化页 | 「系统设置」28 张卡合成 3 个页签：性能与内存（15）/ 游戏与操作（7）/ 网络与隐私（6） | 引擎侧 7 个类别（系统 14 / 网络 4 / 显示 3 / 输入 2 / 游戏 2 / 隐私 2 / 多媒体 1）机械分页就是 7 个页签、5 个只装 ≤4 张 = 碎片化。按"用户来改什么"合并，每页都够一站到底 |
| 契约变更 | 给了 `tab_groups` 就**照它分**，不再被自动阈值（2~4 类且每类 ≥5）否决 | 原形状下"调用方辛苦合好的分组"只要有一页缩到 4 张就整体退回单页，而界面上只看得到"分页没生效"，没人知道是阈值把它吞了 |
| 新校验 | 同一类别被写进**两个**页签 ⇒ 构建期直接抛 | Qt 的 `addWidget` 是**迁移**不是复制：重复收纳会让前一个页签静默变空，和漏类别是同一类事故 |
| 判据 | `tests/test_unit.py` 新增 `TestPlanCardTabs` 8 条 + 两个模块级 AST helper；`verify_test_file_shape` 新增第 7 条规则「同一个类里同名方法重复定义」 | 见 §1 与 §6 —— 同名方法那条是这一刀**自己撞出来的**：我先写出一对同名 `test_` 方法，前一份被静默吞掉 |
| 顺带修 | `tests/test_aceclean_priority.py` 删掉一份逐字重复的 `test_proc_label_shows_enum_failure`（`83e4831`，10-07 引入） | 新规则第一次跑就抓到它。两份方法体逐字相同、名字仍在 ⇒ 收集数不变，这条删除不减少任何覆盖 |

**没有删任何功能**：28 张卡一张不少（§3.1 有逐页签的可见卡数），只是不再堆在同一页里。

## 1. 本笔的范围与两处"判据自己先错"

- 分页判据此前**一条都没有**：v1.2.99 那批（体验微调 3 页 / 后台与遥测 2 页）上线时只有出包那轮的
  A/B 与几何读数，`grep tab_groups tests/` 命中 0。本笔补 `TestPlanCardTabs`，并用 11 条变异证明它有牙。
- **两处是我自己的工具错，不是产品错**，都记在这里，因为它们都会变成下一轮的假绿：
  1. **A/B 的量测对象没验证就开量**：第一版子进程里 `win._switch_page(8)` 之后直接量，
     而首次切页会**当场同步建页**，建页期间 `run_task` / `showEvent` 跑嵌套事件循环把 stack 索引
     又打回 0 ⇒ 量的是首页。表现是"逐页签可见卡数全 0"+"两张截图只差 0.001"，
     而脚本一路绿到底。修法是把「我量的到底是哪一页」写成硬前置断言
     （`_ensure_page` → `_switch_page` → `assert stack.currentIndex == idx` → `assert page.isVisible()`）。
  2. **取证照拍到没重绘的中间态**：刚切完页签就 `grab()`，QSS 背景还没重绘
     （`WA_DontShowOnScreen` 没有 expose 事件），改后那张图上是黑块 + 被拉长的风险徽标竖条。
     修法是多跑 40 轮事件循环再拍，并加一条"抽样不同颜色数 < 30 即判失真"的自检
     （实测改前 242 / 改后 235）。
- 工作树里另有**另一路会话在途未提交**的 `tests/verify_tests_isolated.py`（M）与
  `tests/test_iss151_flake_accounting.py`（??），本笔**不碰、不代提**。
- `run_all --live` **未跑**（需用户点名）。本批零系统写。
- 台账：189 项不变（本批不新增条目；ISS-137 仍 open，剩余面是页面标题的第二个名字 = ISS-189）。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick
"$PY" tests/test_unit.py TestPlanCardTabs          # 分页规则 8 条
"$PY" tests/verify_test_file_shape.py              # 7 条（含新增的同名方法规则）
"$PY" tests/verify_ui_geometry.py                  # 覆盖面必须真的进到内层页签
QT_QPA_PLATFORM=windows "$PY" tools/walk_pages.py --dead-ok
QT_QPA_PLATFORM=windows "$PY" tmp_iss137_tab_mutations.py   # 11 条变异，只在内存里改源码
QT_QPA_PLATFORM=windows "$PY" tmp_ab_grid.py                # HEAD vs 工作树，同机位两态
"$PY" -B tools/build.py --both --selftest
"$PY" tests/verify_cli.py
"$PY" -B tmp_verify_artifacts_1300.py                       # 产物态核对
```

> `tmp_*.py` 住在本轮会话的沙箱目录（`Documents\Maintainer\2026-09-24\26178883`），**不入库**：
> 它们是一次性取证工具，判据本体在 `tests/` 里。判据的**形状与失效方式**誊进 §1/§3。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前
- `run_all --quick` **rc=0**、单元 **`Ran 1780 tests in 42.216s` / `OK (skipped=1)`**，
  verify 脚本全 PASS、`[FAIL]` 计数 **0**（v1.2.99 是 1772，本批 +8 = `TestPlanCardTabs`）。
  这一条是**在 ISS-137 台账追加更正之后**重跑的（台账行是门禁要读的文件，改完必须重取读数）。
- 这条绿是**第三次**才拿到的：第一次 `Ran 1780 / FAILED (failures=1)`，红在
  `TestDocConsistency.test_no_stale_self_declared_current_version(doc='HANDOFF.md')` ——
  我只改了 HANDOFF 的标题行，漏了第 20 行 `| 版本 | v1.2.99 |`。
  **文档自称判据按它设计的样子抓到了我的漏改**（这条判据是 v1.2.99 那轮补的洞）。
  连带红：`verify_tests_isolated.py` 跑 `test_unit.py` 拿到同一个 `rc=1`（一条根因、两处红）。
  第二轮全绿之后我又改了 ISSUES.md（追加更正），于是再重跑第三轮 —— 上一版刚把这条纪律
  写进 AGENTS §9，这一版立刻又用了一次。
- `TestPlanCardTabs` **8/8**；变异反证 **11/11**（`tmp_iss137_tab_mutations.py`，只在内存里改源码）。
  其中 M4 第一版**没红**，成因是我给的输入每页都 ≥5 张、走不到"阈值否决显式分组"那一支 ——
  改成"一页只放 4 张 + 页签名取反字典序"后一条输入同时钉住两件事（同 v1.2.95 的 M7）。
- `verify_test_file_shape` **7/7**（规则 6→7）。新增那条第一次跑就抓到既存缺陷：
  `test_aceclean_priority.py::PanelHonestyCase.test_proc_label_shows_enum_failure` 定义两次
  （`83e4831`，10-07）。两份方法体逐字相同 ⇒ 删掉后该文件仍 `Ran 40 / OK`，
  **这个"不变"就是它从没执行过的证据**。阳性对照同步 5→6 形状，含"干净对照必须不误报"。
- `verify_ui_geometry` **7/7**：覆盖面 15 页 / **439 条布局** / **标签页 22 个** / **1639 个可见带文本控件**
  （v1.2.99 是 433 / 16 / 1562 —— 涨的正是新的内层 3 页被真的切进去量了），
  横向裁字 0，侧栏「内容 814px / 视口 820px / 可滚 0px」不变，`布局没跑过仍是默认宽 640` 仍为 0。
- `walk_pages --dead-ok` **`WALK PASS pages=15 built=15 failed=0 dead_button_pages=0`**（系统优化页文本 186 处）。
- **"没丢卡"是数出来的**：A/B 里逐页签真切换后 `isVisible()` 计数 =
  性能与内存 15 + 游戏与操作 7 + 网络与隐私 6 = **28**，与 `REGISTRY_TWEAKS` 条数相等。
- A/B（`git archive HEAD` 副本 vs 工作树，同机位 1280×860）：
  改前 `QTabWidget=1 / 内层页签栏=0 / 卡片 28 张在一列`；
  改后 `QTabWidget=2 / 内层页签栏=1 / 标签 [性能与内存（15）, 游戏与操作（7）, 网络与隐私（6）] / 卡片 28 张`；
  截图抽样 35 266 点、差异像素 **15.6%**。
- **取取证工具的两处失真**（都产出一路绿的假结论，见 §1）：切页没生效导致量到首页；
  刚切页签就 `grab()` 拍到 QSS 未重绘的黑块。加硬前置 + "抽样不同颜色数 <30 判失真"后，
  实测改前 242 / 改后 235 色。
- `verify_ledger_consistency` **28/28**（台账 189 项 = P0×9 / P1×49 / P2×131，
  fixed 180 / wontfix 5 / open 4，本批不新增）；契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108**
  与基线逐字相等（**一行未抬**）。

### 3.2 构建（`tools/build.py --both --selftest`）

`rc = 0`，双形态都出：

- 前置闸：`✓ 交付说明存在：docs/DELIVERY_v1.2.100.md`。
- 界面自检（两形态各跑一次、跑的是 exe 自己）：`[SELFTEST] built=15 failed=0 failed_pages=[]`。
- 快捷方式同步：`Description: '烬工具箱 v1.2.99 · …' -> '烬工具箱 v1.2.100 · …'`，其余四项逐字未变。
- 旧产物处置：`dist` 删 1 份、`%TEMP%` 删 4 份，合计释放 0.24 GB。
- `SHA256SUMS.txt` 由构建重写（`# 版本: v1.2.100 生成时间: 2026-10-17 19:44:20`）：
  onefile `3a112105063657b4b44996c29f0ef67f633f8ecab5458eccd3c1696d0e3b36ac` = 34 923 007 B；
  onedir `cab9aa383ce351e8bbde87a7d604904ab172bbe093bd87cd45ef813f3a97287c` = 3 574 765 B。
- 体积对照 v1.2.99：onefile **+1 149 B**、onedir 启动器 **+1 166 B**。
  两个数同向、量级相近，但**我没有把 onedir 那笔归因**：onedir 的应用代码在
  `_internal/PYZ-001.pyz` 里，exe 只是启动器 + 版本资源，而上一版同一处也是"涨了没解释"
  （v1.2.99 那轮记过 +3 339 B 未归因）。要归因得留分文件基线，本批没留 ⇒ 写清楚比编一个理由有用。

### 3.3 构建之后的产物态核对

取 code object 递归核对（`tmp_verify_artifacts_1300.py`；明文扫 exe 无效）。
**判据自证 11 条合成全 True**：摊平 / 深层摊平 / 符号 / 资源 basename / 反向锁子串 /
旧精确口径确实漏 / 裸名整串判 / 形参走 `co_varnames` / 调用点走发起方 `co_consts` /
**函数存在 ≠ 被调用** / **标识名不在常量池里**。

| 核对面 | onefile | onedir |
| --- | --- | --- |
| `FileVersion` / `ProductVersion` | 1.2.100.0 / 1.2.100.0 | 1.2.100.0 / 1.2.100.0 |
| PYZ 模块条目 | 371 | 371 |
| 符号命中（`build_card_grid`、`plan_card_tabs`、两个阈值常量、`REGISTRY_TAB_GROUPS`、`EXPERIENCE_TAB_GROUPS`、`collapse_state` + 两处调用点、`health_rows`/`summarize`/`value_text`） | 14/14 | 14/14 |
| 字面量命中（新内层 3 页签名 + 体验微调 3 页签名 + 网络页 4 页签名 + 6 个新组名） | 16/16 | 16/16 |
| 反向锁（5 旧组名 + 「诊断」 + 5 死符号 + 1 死图） | 13/13 | 13/13 |
| 字段命中（`SettingsTabMixin._build_settings_tab` 与 `ExperiencePanel.__init__` 的关键字调用点） | 2/2 | 2/2 |
| `modules/*` 扫过 / 含「前台窗口调度」 | 177 / 7 | 177 / 7 |
| `app_preview.png` | 不在（CArchive TOC 179 条目） | 不在（TOC + `_internal` 102 条目） |

两形态 `[SUMMARY] OK`。构建之后另跑：`verify_cli` **105/105**（3 形态）、
`verify_frozen_bundle` 1/1、`verify_cli_imports_packaged` 1/1、`verify_feature_smoke` **26/26**、
`verify_ledger_consistency` **28/28**、`verify_no_dead_symbols` 1/1（死符号/死方法/过期豁免 0 条）。

**本版核对脚本自己错了一处，值得单独记**：我先把 `MIN_CARDS_PER_TAB` / `REGISTRY_TAB_GROUPS` /
`EXPERIENCE_TAB_GROUPS` 当**字面量**断言，两形态一起报"缺字面量"——看着像产物没落地，
实际是模块级**标识名不进常量池**（`X = {...}` 只把值放进 `co_consts`，名字在 `co_names`）。
挪到符号面后 4 条一起绿，并把这条形状补成 `teeth` 的第 11 条（合成一份 `MY_TABLE = {...}`，
断言它**不在** `flat_consts` 里、**在** `symbols_of` 里）。与 v1.2.99 §3.3 的 b) 同源：
**字节码里"名字"分三个字段，查错字段就恒假**。

**口径边界**：这一节证明"本版的源码改动进了 exe 的字节码"，不证明"界面在 exe 里长对了"；
后者仍取自源码态离屏渲染（`verify_ui_geometry` 没有产物分支，§6.2）。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. 上一版产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.99    生成时间: 2026-10-17 15:34:16
b08e332a10fb1f18e31c0c9841959dcaaaa364f31eb30c553b03ac3e1ec4bbda  dist/烬工具箱.exe   # onefile, 34921858 bytes
b101831660d099782e6228e674f5444cb263a5a766abfd3dba6f444514e9ef82  dist/烬工具箱/烬工具箱.exe   # onedir, 3573599 bytes
```

## 6. 已知边界与遗留

1. **系统优化页现在有两层页签**（外层 6 个 + 「系统设置」里内层 3 个）。这是刻意的取舍：
   外层再加 3 个页签会让页签条本身挤，而内层只包住卡片网格那一段。
   如果后面判下来"页中页"不可接受，改法是**把卡片按对象拆成外层页签**并同步 `NAV_LAYOUT`，
   不是把内层页签删掉退回长滚动。
2. **分页规则只在源码态被测**：`plan_card_tabs` 的 8 条判据 + 11 条变异都是源码态；
   产物侧只核到"分组表与调用点在 exe 的字节码里"（§3.3），界面长什么样仍靠 `verify_ui_geometry`
   的源码态离屏渲染（它没有产物分支）。
3. **页面标题仍有第二个名字**（`sched` 页面叫「应用调度」、服务型声明叫「进程调度」，10/15 同形）
   = ISS-189，需拍板"接上消费方还是删字段"。
4. **ISS-151（`test_exit_chain.py` 在套件里间歇 `0xC0000409`）仍 open**，属主是另一路会话；
   本批不抬基线，它红就照实写红。
5. 本机零杀毒（Defender 是被拆除的，不是关闭），故本文件**不写**「已验证无杀软误报」。
