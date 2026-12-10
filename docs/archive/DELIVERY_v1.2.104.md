# 烬工具箱 v1.2.104 交付说明（2026-10-18）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性。
> §3 的数字跑完才填。**产物指纹的唯一权威是 `SHA256SUMS.txt`**。

本版关掉两条**别人（就是我）自己在上一版登记过的遗留**，各带一条新判据：

| 条目 | 一句话 |
|---|---|
| **ISS-190** | 换行卡片描述的**最后一行被削掉 2~4 像素**，而几何门禁明写着"纵向不判" —— 补判据 + 修产品 |
| **ISS-191** | 音频那 7 张卡能被 `restore_all` 恢复、能被配置档整批应用，**界面上却找不到任何一张** —— 挂上页面 |

## 0. 这一版装进了什么

### 0.1 ISS-190：纵向那一档从"盲区"变成"判据"

改前三处，改后三处，行为面只有一处是产品代码：

| 面 | 内容 |
|---|---|
| 产品 | `core/ui.py` 新增 `wrapped_need_height()`（全站唯一的"换行需要多高"口径）；`core/tweak_panel.py` 的 `TweakCard` 给描述标签装 Resize 事件过滤器，把需要的高度写进 `minimumHeight` |
| 判据 | `tests/verify_ui_geometry.py`：`wordWrap纵向未判` 这一档**取消**，换成「纵向撑破 = 0」+「纵向判据覆盖面 >= 60」两条（该门禁 7 项 → **9 项**）；`scan_with_tabs` 加**同页去重** |
| 锁 | `tests/test_unit.py` 新增 `TestWrappedHeightRoute` 3 条（修法/判据/口径自身），`ast_func_calls()` 把断言**限定到函数体内** |

受害面实测：980px 档全站 199 个可见 wordWrap 标签里 **10 个**被压（页8 一处、页10 九处），
其中 10 个的末行墨带紧贴控件底边（**像素级确证，不是公式偏高**）；980px 与 1280px 两档一致
—— 不是"拉到最窄才难看"，是用户天天用的尺寸上就这样。

**⚠ 这个 10 是挂音频卡之前量的，挂上去之后同一把尺子量出 17**（页8 八处、页10 九处）：
新挂的 7 张音频卡描述**全都有同一处被削**。摘掉产品修复复测抓到的第一条音频卡就是证据
（「关闭 Windows 音频增强效果（DisableSystemEffec…」需 36 / 有 27）。两件事撞在同一轮是运气：先修了共用实现 `TweakCard`，再往这一页挂卡，
所以那 7 张卡**没有以被削的样子出厂**；顺序反过来就是 7 个新缺陷出厂。
复测读数见 `tmp_count_victims.py`（隔离副本、工作树零写入）。

### 0.2 ISS-191：音频 7 张卡挂进「系统优化 → 性能与内存」

- 这一页的卡从 28 张变 **35 张**，三个页签变成 **22 / 7 / 6**（以前是 15 / 7 / 6）。
- 建卡清单与刷状态清单收成**同一份** `SETTINGS_TWEAKS`（`panel._refresh_registry_states` 以前硬写
  `registry_tweaks.REGISTRY_TWEAKS`，不改就会让新挂的 7 张永远停在「检测中…」）。
- 侧栏**没有**加页 —— 导航"一屏看得全"是不变量（内容 814px / 视口 820px / 可滚 0px），
  加一页就破，所以并进已有页。
- 新锁 `test_每张卡都必须有页面挂`：`all_defs()` 的 90 个 id 与三个页面挂出的 id **双向相等**，
  90 这个数在两边各钉一次（只断相等的话，"两边一起删小"能过去）。

**没有改任何写系统的行为**：7 张卡的注册表键、`_apply`/`_restore` 闭包、能力索引登记、
`restore_all` 的步骤、配置档导出导入的字段全部一字未动；本版也没有点过任何"应用"按钮
（非 `--live`，见 §2）。

## 1. 这一轮的取证链（结论翻转了两次，都记下来）

### 1.1 「需 36 / 有 27」到底是真裁还是量错时刻

1. 第一版探针按 `QFontMetrics.boundingRect` 现算需要高度，把 127 个标签分成"放得下 / 被压缩 / 高度像陈旧"
   三档 ⇒ **B（真被压缩）0 个**，9 个落在"高度像陈旧"。我当时准备据此判定"这是 `WA_DontShowOnScreen`
   的量测失真，不是缺陷"。
2. 去数像素（墨带）时**通道自己是死的**：`w.render()` 对未映射窗口里的子控件画不出任何东西，
   于是 9 个标签全报「0 条墨带 / 0 行有墨」——那句话字面上和"文字被切"一模一样。
   是"连一个高度充裕的对照标签都画不出墨带"暴露了它。加硬前置（对照必须 ≥1 条墨带，否则整轮作废、
   `rc=2` 退出）之后重测：**6/6 对照画得出**，而 10 个嫌疑里 **10 个末带贴边** ⇒ 真被切。
3. 结论：`boundingRect` 那个"需要 34px"是**下界**，它说"够"的时候不够看；要看的是"最后一行的墨
   有没有被控件底边切断"。

### 1.2 为什么压缩发生在"卡片"这一层，而四种 sizePolicy 改法读数一动不动

逐布局项点名量出来：卡片网格 `sizeHint.h = 1778/1812`，而它所在的标签页只有 **1647**；
受害卡所在行给了 195px，而该卡片 `totalHeightForWidth = 207`。
`card.adjustSize()` 一执行，描述标签立刻从 29px 回到 36px ⇒ **不是标签的错，是它上面那一层
（`QScrollArea` 的 widget 是 `QTabWidget`）没把换行需要的高度报上去**。

试过的改法与实测读数（全部只在内存里）：

| 改法 | 结果 |
|---|---|
| F1 描述标签纵向 `Minimum` | 仍被压 9/9，**一动不动** |
| F2 标签横向 `Ignored` + 纵向 `Minimum` | 仍被压 9/9 |
| F3 卡片 `sizePolicy.setHeightForWidth(True)` | 仍被压 9/9 |
| M1 网格 `setSizeConstraint(SetMinimumSize)` | 仍被压 9/9（页高仍是 1647） |
| M2 页面 `setMinimumHeight(totalHeightForWidth)` | 仍被压 9/9 |
| **M3 标签自己把需要的高度写进 `minimumHeight`** | **被压 9 → 0**，"余量 >20px"的标签数 6 → 6（没撑坏别人），还原后回到 9 |

### 1.3 中途翻掉的一个口径：`heightForWidth()` 会回读当前高度

A/B 第一次跑出来：修复前"需 36"，修复后"需 53"——同一句话、同一个 516px 宽，两个数。
专项探针（`tmp_probe_hfw_conflict.py`）：

```
标签 27px 高时  heightForWidth(516) = 36
把它撑到 200px 后问 = 200        ← 它把"我现在多高"当成"我需要多高"
收回来再问          = 36
```

⇒ 拿 `heightForWidth` 当判据，结论会随"上一次布局给了多少"漂移；拿它当修法，就是
**每 resize 一次长一截的单向棘轮**（实测卡片 191 → 224）。
所以口径换成 `boundingRect(..., TextWordWrap)` 现算，并给门禁加**第 ⑤ 条对照**：
同一个标签"撑高 → 收回"前后需求必须给出同一个数，且**变宽要变小**（300px 宽需 32px、600px 宽需 16px），
否则不许往下走。修完之后卡片是 191 → **207**，与 §1.2 独立量到的 `totalHeightForWidth=207` 对得上。

### 1.4 顺手修掉的第二个口径：`scan_with_tabs` 把默认页签扫了两遍

整页扫一遍 + 逐页签各扫一遍 ⇒ 当前页签（默认第 0 页）的内容被算两次：
可见带文本控件 **1639 → 1210**、wordWrap 已判 **255 → 199**、纵向的红 **18 处 → 10 处**。
不修的话，"10 个受害者"会被读成 18 个，而分母虚高会让"覆盖面够不够"那条判据松掉一档。

## 2. 验证方式与命令

```
PY="python"   # 见 §3.5 那条作废读数
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_wordwrap.py            # 分档：A/B/C 三档 + 逐页分母
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_wordwrap_ink.py        # 像素墨带 + 检测器自证（硬前置）
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_wordwrap_v3.py         # 980/1280 两档 + 末带是否贴边
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_card_height.py         # 一张受害卡的 195px 逐项点名
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_wordwrap_fix.py        # F1-F4 四种 sizePolicy 改法
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_card_fix2.py           # M1/M2 两种布局层改法
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_card_fix3.py           # M3 标签自报最小高（胜出）
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_hfw_conflict.py        # heightForWidth 回读当前高度
QT_QPA_PLATFORM=windows "$PY" -B tmp_ab_190.py                    # A/B 同机位两态截图 + 三项自证
"$PY" -B tmp_iss190_mutations.py                                  # 6 条变异反证（隔离副本）
"$PY" -B tests/verify_ui_geometry.py                              # 7 → 9 项
QT_QPA_PLATFORM=windows "$PY" -B tools/walk_pages.py --dead-ok
QT_QPA_PLATFORM=windows "$PY" -B tmp_probe_audio_cards.py         # 7 张音频卡状态刷得出来吗
"$PY" tests/run_all.py --quick
"$PY" -B tools/build.py --both --selftest
"$PY" tests/verify_cli.py
"$PY" -B tmp_verify_artifacts_1304.py                             # 产物态：新代码在、旧形状不在
```

**取证脚本一律不落进仓库**（沙箱目录），但**结论只认它们打印出来的数**；
写侧（点"应用"）本轮**一次都没跑** —— 项目规则禁止 `--live`，本版也不需要：
挂载只读状态 + 判据，写路径一行未动。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前（以下每一条都是当轮命令的真实输出）

**纵向判据本身：先红后绿**

| 读数 | 修前 | 修后 |
|---|---|---|
| `verify_ui_geometry` 汇总 | `SUMMARY pass=8 fail=1`（rc=1） | `SUMMARY pass=9 fail=0`（rc=0） |
| 纵向撑破 | **10 处**（挂音频卡前）→ **17 处**（挂完之后同一把尺子复测：页8 八处、页10 九处） | 0 处 |
| 纵向覆盖面 | 判了 199 个 wordWrap 标签（几何未交付不判 1 个） | 206 个标签 + 16 个多行控件 = 222 个 |
| 控件分母（去重后） | 可见带文本 1210 个 | 1259 个（+49 = 7 张音频卡各自的标题/徽标/状态/两按钮） |

- 5 条合成对照全过：`被压判红 QLabel 纵向需 32px > / 够高判绿 / 几何未交付拒判 /
  填字中间态放行 / 需求不随当前高度漂移（宽 300 需 32px、宽 600 需 16px）`。
  其中第④条**第一次就把判据自己判红**（「中间态没造出来 ⇒ 本对照空转」），
  修好形状（补 Expanding 占位件）后才通过 —— 这条记录留着，因为它证明对照不是摆设。
- 墨带检测器自证：同一句话给一行高 ⇒ 1 条墨带，给足两行 ⇒ 2 条（`grab` 通道）。
- **变异反证 6/6**（隔离副本、整文件快照还原、基线 `rc=0`）：
  M1 摘掉产品修复 ⇒ 红在「纵向撑破」且红话术含「纵向需」；
  M2a / M2b 把交付闸两条 `return False` 路径各改成恒真 ⇒ 各红在「双向对照」的
  「几何交付闸失效（3a/3c 现算 1，须 2）」；
  M3 纵向整块不判 ⇒ 红在对照①（被压的那个合成受害者不再报红）；
  M4 摘掉纵向 `settle` 第二次机会 ⇒ 红在「纵向中间态处理不对」。

**A/B 同机位两态**（`tmp_ab_190.py`，唯一变量 = 是否装修法）

| 态 | 描述标签 有/需 | `minimumHeight` | 卡片高 | 有墨行 | 末行贴边 | 卡片采样颜色 |
|---|---|---|---|---|---|---|
| A 修复前 | 27 / 36 | 0 | 191 | 25 | **1（被切）** | 116 |
| B 修复后 | 36 / 36 | 36 | **207** | 31 | 0（留白） | 124 |

- 卡片 207px 与 §1.2 独立量到的 `totalHeightForWidth=207` 对得上（两条不同通道同一个数）。
- 描述标签裁片的采样颜色只有 13/15 —— 那是"字 + 纯色底"的正常形状，
  ≥30 的空块阈值只适用于**卡片**那张；第一版把阈值套到裁片上得到过一次误报"图是空块"。
- 图：`ab_190_before_card.png` / `ab_190_after_card.png`（沙箱目录，不入库）。

**音频 7 张卡挂上之后**

- `verify_feature_smoke` **27/27**（`card_pages_paged` 的 tweaks 期望已换成页面实际清单
  `SETTINGS_TWEAKS` = 35 张；页签 22 / 7 / 6 现算自引擎）。
- `tools/walk_pages.py --dead-ok`：**WALK PASS pages=15 built=15 failed=0
  dead_button_pages=0 fonts=167**。
- 状态刷新（只读，没点任何"应用"）：**音频 7 张卡 7/7 刷出**
  （`audio_exclusive`/`audio_ducking` → 已优化，其余 5 张 → 系统默认，
  `audio_sample_rate` → 「系统默认 / 未启用」），实测等待 **1.7s**；
  对照的 3 张注册表卡同样刷出。
  ⚠ 第一版探针用 400 轮 `processEvents()` 等后台线程，而它不等待 ⇒ 不到 1 秒放弃，
  把 7 张新卡和 3 张对照卡一起误报成「永远停在检测中」；是对照组同样没刷出来
  才看出问题在探针，改成按墙钟等 60s。
- 新锁 `test_每张卡都必须有页面挂`：`all_defs()` 90 个 id 与三页挂出的 id 双向相等；
  分母表由「4 来源 / 90 张」改成「3 来源 / 90 张」（音频并入系统优化，总数不变）。

**全套与棘轮**

- `tests/run_all.py --quick` → **rc=0**：`Ran 1787 tests in 43.490s` / `OK (skipped=1)`，
  30 道 verify 全 `[PASS]`、`[FAIL]` 0 条；`verify_tests_isolated` pass=78 fail=0 **flake=0**。
- 契约棘轮**一行未抬**：`R1 违规 0 / R2 实测==基线==391 / R2b==465 / R3==108`
  （这四个数在套件之外单跑该门禁取 —— `--quick` 里那扇只回显最后 3 行 PASS）。
- 台账：191 项 = P0×9 / P1×49 / P2×133，fixed 184 / wontfix 5 / open 2；
  `verify_ledger_consistency` **28/28**（含"P2 小节标题 133 == 实有 133"这条，
  它在本轮先红过一次 —— 我加了 2 条 P2 却忘了改小节标题的计数）。
- 解释器身份：本轮所有读数都出自
  `python`
  （3.13.14 + PySide6 6.11.1）。v1.2.103 §3.5 记过的那次作废读数（PATH 上的 `python`
  是 uv 裸解释器、没有 PySide6）本轮没有重演，判据是每次跑之前核 `sys.executable`。

### 3.2 构建与产物态

`tools/build.py --both --selftest` → **rc=0**，两形态自检都是
`[SELFTEST] built=15 failed=0 failed_pages=[]`。

产物态核对 `tmp_verify_artifacts_1304.py`（沿用 1303 那套 code object 递归核对，
判据自证 12 条合成全 True）：

| 核对面 | onefile | onedir |
| --- | --- | --- |
| `FileVersion` / `ProductVersion` | 1.2.104.0 / 1.2.104.0 | 1.2.104.0 / 1.2.104.0 |
| PYZ 模块条目 | 371 | 371 |
| 符号命中（本版 +9：`wrapped_need_height`/`_sync_desc_height`/`eventFilter`/`installEventFilter`/`SETTINGS_TWEAKS`/`audio_engine`/…） | 23/23 | 23/23 |
| 字面量命中（本版 +1：分组键「音频」） | 37/37 | 37/37 |
| 反向锁（本版 +1：打包后的 `core.tweak_panel` 里 `heightForWidth` 一个都不许出现） | 30/30 | 30/30 |
| 字段命中（`tab_groups` 关键字调用点） | 2/2 | 2/2 |
| manifest 扫过 / `modules/*` 扫过 | 15 / 177 | 15 / 177 |

两形态 `[SUMMARY] OK`。**命中数与上一版逐项对过**（14→23 / 36→37 / 29→30 / 2→2），
每一项的增减都对得上本版加了哪几条断言 —— 上一版就是靠"计数没变"才发现断言被重复字典键吞掉。

构建后另跑（全部 rc=0）：`verify_cli` 105/105、`verify_frozen_bundle` 1/1、
`verify_feature_smoke` 27/27、`verify_ledger_consistency` 28/28、
`verify_service_manifest` 1/1、`verify_no_dead_symbols` 1/1、
`verify_test_file_shape` 8/8、`verify_ui_geometry` 9/9。

### 3.3 体积方向核对（只记方向与量级，不解释成因）

| 形态 | v1.2.103 | v1.2.104 | 差 |
|---|---|---|---|
| onefile | 34 922 652 B | 34 925 348 B | **+2 696 B** |
| onedir 启动器 | 3 574 958 B | 3 577 098 B | +2 140 B |

onefile 的量级与本版改动相符：新增一个函数 + 一个事件过滤器 + 一条 `SETTINGS_TWEAKS`
拼接 + 门禁侧若干行（门禁不入库）；音频引擎本来就在包里，这次只是多一条 import 边。
onedir 启动器不装应用代码（应用在 `_internal/`），v1.2.102 就记过"启动器体积不跟应用代码走"，
本版 +2 140 B 属同一观察范围内的漂移，**不当成结论**。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`，指纹见 `SHA256SUMS.txt`；快捷方式指向 onedir，描述同步到本版。
- **开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. 上一版产物指纹留证

```
# 版本: v1.2.103    生成时间: 2026-10-18 14:31:10
dc9980cb8f4ce63f48031e5d703b2fa0db0c79a410ea8273c93b3d0e5f1d0d01  dist/烬工具箱.exe   # onefile, 34922652 bytes
aef9107f372f98e34857d27f24a9f6eedfa7d3bfec0871308984eabca21a0ed5  dist/烬工具箱/烬工具箱.exe   # onedir, 3574958 bytes
```

## 6. 已知边界与遗留

1. **`_laid_out()` 只判"在不在父布局里"**，不做"布局项几何 == 控件几何"那层更严的比较 ——
   那半条**造不出反例**：对脏布局调 `QLayoutItem::geometry()` 会现算新值，两者永远相等，
   于是它是一条不可观察的死闸（本仓规矩：写不出对照的守卫等于没装，宁可删）。
   哪天有人能构造出"交付过又被改歪"的形状，再把它加回来，且必须带对照。
2. **纵向判据只在最窄档（980px）量一次**：与横向同源，是这套门禁一直以来的口径。
   本版取证时额外量了 1280px 一档（结论一致），但那属于探针，不是门禁 ——
   把两档都塞进门禁会让运行时间翻倍，留给下一次真有"只在宽档出问题"的证据时再说。
3. `verify_ui_geometry` / `walk_pages` 仍没有产物分支；ISS-151 归另一路会话；ISS-177 是 blocked。
4. 音频 7 张卡挂上的是「性能与内存」页签（22 张）。它现在**能看、能单独按**，
   但"音频"作为一个用户心智里的类别并没有自己的页 —— 侧栏装不下第 16 页（见 §0.2），
   所以这是**在不变量之下的放置**，不是"音频页回来了"。不同意这个放置只需要改
   `REGISTRY_TAB_GROUPS` 一行 + 那张分母表，判据会替你兜住漏掉的类别。
5. 本机零杀毒（Defender 被拆除），故本文件**不写**「已验证无杀软误报」。
