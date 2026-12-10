# 烬工具箱 v1.2.99 交付说明（写于 2026-10-16，构建与提交 2026-10-17）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

本包 = `3940d5c`（v1.2.98 交付）之后的 **7 笔已入库提交**：6 笔改动 + 1 笔纯台账登记，
再加本笔（版本钉、四份协作文档、体验页把分组传进共用壳）。全部来自用户 2026-10-16 的
三连指令（「合并功能、精简 UI、确认每个功能都能用、删除死代码」）。**没有一项是删功能**：
合并 = 一个能力一处入口，精简 = 同一页内的分区/分页，删除 = 只删零引用的符号与资源。

| commit | 内容 | 用户可感知 |
|---|---|---|
| `198f323` | 删 8 处零引用符号 + 一枚僵尸配置键 `startup_launch`；新门禁 `verify_no_dead_symbols` | 无（`app_preview.png` 29 188 B 以前随 `assets/icons` 整目录**打进每个 exe**，现在不进了） |
| `6a1b975` | 系统健康并入首页诊断卡（一次点击同时给瓶颈推荐 + 七项体检 + 健康分）；设置页那张卡改成去向说明；网络页全部用户可见文案去掉「诊断」二字（它是逐主机路径测试，与体检对象不同）；新判据 `TestDiagnosisSurface` 四条 | 首页一次点击看完"该改什么 + 现在是什么"；「诊断」不再指两件事 |
| `81928ba` | 纯台账登记 ISS-189（`SERVICE.title` 无消费方且 10/15 与页面名不一致） | 无 |
| `ac95903` | 设置页「场景档调度」→「场景档定时（应用内轮询）」8 处 | 「调度」不再指四件事中的两件 |
| `933d1bf` | 全仓 19 处「Win32 调度」→「前台窗口调度」；新判据 `TestOneObjectOneName` | 恢复清单里的步骤名说得清改的是什么了 |
| `1dfbdeb` | 网络加速页 11 组 → 4 个标签页 | 改 MTU 不再要滚过五屏 |
| `2862f0a` | 卡片网格页按类别分页（后台与遥测 31 张 → 2 页）；修掉 `verify_ui_geometry` 用 `isHidden()` 判可见性的缺陷 | 31 张卡各自成页；判据不再量"从未布局过的控件" |
| 本笔 | `TweakCardsPanel._setup` 加 `tab_groups`（合并分页 + 漏类别直接抛）；体验微调 6 类 → 3 页（24 张）；版本钉与文档 | 体验微调不再一屏滚到底 |

## 1. 本笔的范围

- 工作树里另有**另一路会话在途未提交**的 `tests/verify_tests_isolated.py`（已修改）与
  `tests/test_iss151_flake_accounting.py`（未跟踪），本笔**不碰、不代提**。
- `run_all --live` **未跑**（需用户点名）。本批零系统写。
- **未做**：系统优化页（6 个标签页 + 28 张注册表卡）的密度。它不是共用壳
  `TweakCardsPanel` 建的卡，改它需要单独一刀并先量那 28 张卡的宽度分布 ——
  不在重建前塞半个改动进去。
- 台账：**189 项**（新增 ISS-189），open 4 条。

## 2. 验证方式与命令

```
PY="python"
"$PY" tests/run_all.py --quick
"$PY" tests/verify_ui_geometry.py                  # 三向对照必须仍全绿
"$PY" tests/verify_no_dead_symbols.py --positive   # 注入死符号必须变红
"$PY" -B tools/walk_pages.py --dead-ok             # 逐页真建 + 未接线按钮
"$PY" tests/test_unit.py TestDiagnosisSurface TestOneObjectOneName
QT_QPA_PLATFORM=windows "$PY" tmp_ab_nav.py        # 侧栏 A/B
QT_QPA_PLATFORM=windows "$PY" tmp_ab_diag.py       # 诊断合并 A/B
QT_QPA_PLATFORM=windows "$PY" tmp_iss137_mutations.py       # 5 条变异
QT_QPA_PLATFORM=windows "$PY" tmp_nav_collapse_mutations.py # 4 条变异
"$PY" -B tools/build.py --both --selftest
"$PY" tests/verify_cli.py
"$PY" -B tmp_verify_artifacts_1299.py                       # 产物态：取 code object 核对
```

> 上面 `tmp_*.py` 都住在本轮会话的沙箱目录（`Documents\Maintainer\2026-09-24\26178883`），
> **不入库**：它们是一次性取证工具，判据本体在 `tests/` 里。产物态核对的**判据与读数**
> 全部誊在 §3.3，包含它自己写错的四处处方，以便下一轮不必重新踩。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前
- `run_all --quick` **rc=0**、单元 **`Ran 1772 tests`**（v1.2.98 是 1757，本批 +15）。
  ⚠ 这一节是**出包前**那轮的读数；构建与文档定稿之后又跑了三轮，其中**两轮作废**
  （原因与最终权威读数见 §3.4）。
- `verify_ui_geometry` **7/7**：覆盖面 15 页 / **433 条布局** / **标签页 16 个** /
  **1562 个可见带文本控件**，横向裁字 0，侧栏「内容 814px / 视口 820px / 可滚 0px」；
  三向对照全绿（40px 判溢出 / 900px 判正常 / 中间态重测放行 1 处、真裁字重测后仍红 1 处）。
  **`布局没跑过仍是默认宽 640` 从 1 → 0** —— 这是把 `isHidden()` 换成 `isVisible()` 的直接后果：
  以前"从未显示过的页签"里的控件也被量了，拿到 Qt 默认宽折算出来的 166px，报成假裁字。
- `walk_pages --dead-ok` **`WALK PASS pages=15 built=15 failed=0 dead_button_pages=0`**。
- `verify_no_dead_symbols` 正常态 **0 条**、`--positive` 注入符号**被抓到**。
- 分页"没丢卡"是量出来的：体验微调 24 张 = 9+10+5、后台与遥测 31 张 = 15+16，
  逐页签真切换数过；网络页 AST 对比 HEAD 与工作树控件计数，
  QGroupBox 11→11（标题逐字相同）、QPushButton 26→26、QLabel 18→18，
  唯一差异 QWidget 1→5 = 四个页签容器。
- 合并分页的映射带硬校验：`tab_groups` 漏掉任何一个类别 ⇒ `_setup` 直接抛
  （"某张卡在所有页签都找不到"等于功能静默消失，不许静默）。
- 变异反证：分组 5/5、折叠死键 4/4、"一个对象一个名字" 3/3。
- A/B 截图：侧栏两侧组名序列断言**不相等**且各 15 页可见、裁字 0；
  诊断合并两侧断言"改前健康列表在设置页、改后在首页"（第一版把改过的面板覆盖进
  "改前"副本 ⇒ 两侧读数相同、差异 0，被这条对照抓到）。
- `verify_ledger_consistency` **28/28**（189 项 = P0×9 / P1×49 / P2×131，
  fixed 180 / wontfix 5 / **open 4**）；契约棘轮 **R1 0 / R2 391 / R2b 465 / R3 108**
  与基线逐字相等（**一行未抬**）。

### 3.2 构建（`tools/build.py --both --selftest`）

`rc = 0`，双形态都出。构建出口的闸与自检读数：

- 前置闸：`✓ 交付说明存在：docs/DELIVERY_v1.2.99.md`（顺序仍是"先写说明 → bump → 构建"，
  说明里 §3.2/§3.3 空着是允许的，构建只要求文件存在）。
- 界面自检（**两形态各跑一次，跑的是 exe 自己**，不是源码）：
  `[SELFTEST] built=15 failed=0 failed_pages=[]` —— `built=15` 要和 F1 注册表第二刀后的
  页数对上才算数；只断言 `failed=0` 的话，一页没建出来也能绿。
- 快捷方式同步：`v1.2.98 → v1.2.99`，指向 onedir。
- `SHA256SUMS.txt` 由构建重写（`# 版本: v1.2.99 生成时间: 2026-10-17 15:34:16`）：
  onefile `b08e332a10fb1f18e31c0c9841959dcaaaa364f31eb30c553b03ac3e1ec4bbda` = 34 921 858 B；
  onedir `b101831660d099782e6228e674f5444cb263a5a766abfd3dba6f444514e9ef82` = 3 573 599 B。
- 体积对照 §5 的 v1.2.98：onefile **−25 200 B**，onedir 的 exe **+3 339 B**。
  - onefile 这一笔能归因：本版删掉的 `assets/icons/app_preview.png`（29 188 B）不再进包，
    §3.3 的资源核对是从包内条目读的、不是从源码树推的。
  - onedir exe 的 +3 339 B **未归因**：onedir 的应用代码在 `_internal/PYZ-001.pyz` 里，
    exe 只是启动器 + 版本资源；而 v1.2.98 的 `_internal` 已被这次构建覆写，
    手上只有它的 SHA、没有它的分文件体积，所以这个差我没有对照物可拆。
  ⚠ 这两个数**不要相减成一个"净变化"**：onefile 把 `_internal` 打进单 exe，onedir 是散装目录，
    同一份改动在两种口径下的体积贡献不同源，相减得到的是没有对应物的数字。

### 3.3 构建之后的产物态核对

明文扫 exe 扫不到（PYZ 是 zlib 压缩的），所以取 code object：`CArchiveReader` → 抽出 PYZ →
`ZlibArchiveReader.extract(模块名)` → 递归走 `co_consts` / `co_names` / `co_varnames`。

**判据自证 9 条**（`teeth()`，合成源码编译后验"抓得到该抓的、放过该放过的"）：
摊平 / 深层摊平 / 符号 / 资源 basename 匹配 / 反向锁子串口径 / 旧精确口径确实漏 /
裸旧名必须整串判 / 形参走 `co_varnames` / 调用点关键字走发起方 `co_consts` —— 9 项全 `True`。

| 核对面 | onefile | onedir |
| --- | --- | --- |
| `FileVersion` / `ProductVersion` | 1.2.99.0 / 1.2.99.0 | 1.2.99.0 / 1.2.99.0 |
| PYZ 模块条目 | 371 | 371 |
| 符号命中（`collapse_state` + 两处调用点 + 首页/`health.views` 的 `health_rows`/`summarize`/`value_text`） | 7/7 | 7/7 |
| 字面量命中（网络页 4 标签 + 体验页 3 标签 + 6 个新组名） | 13/13 | 13/13 |
| 反向锁（5 个旧组名 + 「诊断」 + 5 个死符号 + 1 张死图） | 13/13 | 13/13 |
| 字段命中（`TweakCardsPanel._setup` 形参表、`ExperiencePanel.__init__` 关键字调用点） | 2/2 | 2/2 |
| `modules/*` 扫过 / 含新名「前台窗口调度」 | 177 / 7 | 177 / 7 |
| `app_preview.png` 是否在包内 | 不在（CArchive TOC 179 条目） | 不在（TOC + `_internal` 文件系统 102 条目） |

两形态 `[SUMMARY] OK`。构建之后另跑的门禁：`verify_cli` 105 条 × 3 形态 `pass=105 fail=0`、
`verify_frozen_bundle pass=1`、`verify_cli_imports_packaged pass=1`、`verify_feature_smoke pass=26`、
`verify_ledger_consistency pass=28`。

**口径边界**：这一节证明的是"本版的源码改动确实进了 exe 的字节码"，不是"界面在 exe 里长对了"。
后者的 A/B 截图与覆盖面量测都取自**源码态**离屏渲染（`verify_ui_geometry` 没有产物分支，见 §6.4）。

**这一节写下来之前，判据自己有四处错、都是 `teeth()` 和实跑抓出来的**（记在这里，
因为它们每一个都对应一种"能绿但不能证明任何东西"的形状）：

1. 反向锁原先按**集合精确成员**判 `'诊断' in consts`，于是它藏在更长的字面量（「网络诊断」）里
   照样绿 ⇒ 改子串口径；`teeth` 里同时断言"旧口径确实抓不到"，否则这条自证本身是空的。
2. 但裸旧名**不能**跟着换子串：`系统` 是替换名「系统与后台」的子串、`工具箱` 是「烬工具箱」的子串
   ⇒ 子串口径会因为改名成功而恒红（恒红的门禁和恒绿的同样没用）。
   收成两档：复合旧名（`游戏与显卡`/`网络与体验`/`偏好与反馈`）按子串追、裸名按整串判。
3. 形参名不在 `co_names` 里：`tab_groups` 在 `_setup` 的 `co_varnames`，而调用点的关键字名是
   **发起调用那个函数**自己 `co_consts` 里的元组。按"整模块常量扫"判调用点会把定义处的
   注解元组（`('tab_groups', "dict | None", …)`）当成"有人传了它"——
   那正是"壳加了形参、没有一个页面真的传过"这种假接线的绿法。断言因此限定成
   `函数限定名 + 字段`，且 `scope_names` 一律返回列表，命中 0 个或重名多个都报问题（不取第一个）。
4. 两条"模块缺席"是我把 `threads.py` / `presets.py` 记成在 `core/framework/`、`core/` 下，
   真路径是 `modules/sched/`。**这条算判据做对了**：路径写错时报的是"缺席"而不是静默通过。
   另外 `PRESET_VERSION` 删掉后旁边还活着一个近名的 `PRESET_VERSION_INTENT`，
   所以死符号判据必须按**整名集合成员**、不能按子串（子串会自己把自己判红）。

上一轮那个一次性内联探针打印的 `新组名齐=False` / `collapse_state 在=False` 是同一类探针错
（元组只摊了一层、`co_names` 只扫了顶层），不是产物问题；本节的专用核对脚本重跑后两形态全绿。

### 3.4 文档定稿之后的权威一轮（这一节的读数才代表本版）

四份协作文档与两份产品文件全部定稿后重跑 `tests/run_all.py --quick`（输出落盘，不接管道）：

- 单元测试：**`Ran 1772 tests in 40.328s` / `OK (skipped=1)`**。
- verify 脚本：**FAIL 1 项** —— `verify_tests_isolated.py` `SUMMARY pass=77 fail=1 flake=1`。
  红的那条是 **ISS-151 已登记**的 `tests/test_exit_chain.py` `rc=0xC0000409`
  （断言全过、进程在 Qt 拆除阶段崩；属主是另一路会话，本批不动、**不抬基线**）。
- **这条红为什么可以带着提**（三条独立实证，不是"我觉得不相关"）：
  ① 报红的这个脚本自己就是**另一路会话在途未提交**的文件（`M tests/verify_tests_isolated.py`），
     它把该 flake 明写成"仍按失败计（信字节不信叙述）" ⇒ 这条红是它的**设计行为**、不是新信号；
  ② 交集实测：`test_exit_chain.py` 里 `tweak_panel` / `experience` 命中 **0 次**；
  ③ 离屏建一个 `MainWindow` 之后 `core.tweak_panel` 与 `modules.experience.panel`
     **都不在 `sys.modules`**（页面是懒加载的，只有 dashboard 早建）⇒ 本笔未提交的两个文件
     不在这次崩溃进程的 import 路径上。
- **间歇性取证**：`test_exit_chain.py` 单跑 3 次全 `rc=0`、`Ran 19 / OK`；只有套件环境里才撞 `0xC0000409`。
  样本 3 次，所以这句只支持"单跑没复现"，**不支持**"已经修好了"。
- **本轮之前有两条作废轮次**（写下来，因为"跑了三轮只有一轮能用"本身就是读数的一部分）：
  第一轮在后台跑的同时我还在改 `DELIVERY` / `STATUS` / `HANDOFF`，而文档类判据读的就是这几份文件；
  第二轮起跑前我又补了 `AGENTS` §9 与 `STATUS` 时间线行 ⇒ 两轮对文档判据都不成立，丢弃。
  顺带一条：`python … | tail -35` 的退出码是 `tail` 的，所以第一眼看似的"rc=0"是假的 ——
  这就是本轮把输出落盘再单独取 `$?` 的原因。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`：`烬工具箱.exe`（onefile）与 `烬工具箱/烬工具箱.exe`（onedir），指纹见 `SHA256SUMS.txt`。
- 桌面快捷方式指向 onedir，描述同步到本版；**开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. v1.2.98 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.98    生成时间: 2026-10-16 18:25:34
264c7c140cd745c2ff13af442427c3a5f7894b5b5559ffa22c6e5d5b2cf0a07e  dist/烬工具箱.exe   # onefile, 34947058 bytes
70576efb25bafbfeee8b89b5f73e7dcdc5708400265d57595d02e654a43df90a  dist/烬工具箱/烬工具箱.exe   # onedir, 3570260 bytes
```

## 6. 已知边界与遗留

1. **系统优化页的密度未做**（6 tab + 28 张注册表卡）：它不走共用壳，需要单独一刀。
2. **体验微调与后台与遥测都有「隐私」类别**（2 张 / 15 张）—— 同一类别名出现在两页，
   是分页时才暴露出来的；本批只是把它并进「辅助与隐私」，**没有**判定它算不算散落。
3. **页面标题仍未统一**：`sched` 的页面叫「应用调度」、服务型声明叫「进程调度」，
   10/15 个模块有这种第二名字（ISS-189，需拍板"接上消费方还是删字段"）。
4. **`verify_ui_geometry` 没有产物分支**：A/B 与覆盖面数字都是**源码态**渲染的，
   不是 onedir exe 的界面；exe 侧只核到符号/常量/调用点在包里。
5. ISS-137 仍 open：诊断已合一处、命名已统一两处，页内密度剩系统优化一页。
6. 本机零杀毒（Defender 是被拆除的，不是关闭），故本文件**不写**「已验证无杀软误报」。
