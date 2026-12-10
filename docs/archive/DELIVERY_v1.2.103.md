# 烬工具箱 v1.2.103 交付说明（2026-10-18）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性。
> §3 的数字跑完才填。**产物指纹的唯一权威是 `SHA256SUMS.txt`**。

## 0. 这一版装进了什么

两句**界面文案**，把 v1.2.102 关闭 ISS-137 时我自己留下的那条遗留补掉
（原文在 `DELIVERY_v1.2.102.md` §6.2：「遥测这一族在两页各有不同键的开关，
界面上缺一句话说明分工 —— 要补的是文案，不是搬卡」）。

| 位置 | 改前 | 改后 |
|---|---|---|
| 系统优化 → 系统设置 → 网络与隐私 →「关闭 Windows 遥测与诊断」卡描述 | 禁用诊断跟踪服务与遥测上报，减少后台网络与磁盘占用。 | 同前 + **写的是 AllowTelemetry 与 DiagTrack 两个总开关；逐项的广告 ID、兼容性遥测、错误报告等在「后台与遥测」页。** |
| 后台与遥测页副标题 | 隐私遥测 · 应用权限 · 后台计划任务裁剪（**隐私 + 计划任务合并**，全部可一键恢复） | 遥测与上云 · 应用权限 · 后台计划任务裁剪（两类合并成一页，全部可一键恢复） |

第二句是收尾：v1.2.102 把类别名从「隐私」改成「遥测与上云」，但页副标题里那句
"（隐私 + 计划任务合并）"没跟着改，于是**新名字和旧解释在同一行并存**。

**没有改任何行为**：两张卡写的注册表项、恢复逻辑、分页、导航全部未动。

## 1. 措辞是照实现写的，不是照印象

新文案里"两个总开关"这句先回去核了实现（`modules/tweaks/rt/_privacy.py:37`）：
`_TELEMETRY` 只有两项 —— `HKLM\...\DataCollector\AllowTelemetry=0` 与
`HKLM\...\DiagTrack\Start=4`，另外 `_telemetry_apply()` 成功后附带 `sc stop DiagTrack`
（服务启停是副作用，失败被忽略、不参与成败判定）。所以文案点名这两项是准确的，
不写"所有遥测"这种超出实现范围的承诺。

顺带一条：我第一版把强调写成了 markdown 的 `**总开关**` —— **QLabel 不渲染 markdown**，
那对星号会照字显示在界面上。全仓卡片描述没有一处用星号强调（grep 确认），已改成普通句子。

## 2. 验证方式与命令

```
PY="python"
QT_QPA_PLATFORM=windows "$PY" -B tmp_telemetry_text_check.py   # 文字放得下吗 + 成图
"$PY" tests/verify_ui_geometry.py
QT_QPA_PLATFORM=windows "$PY" tools/walk_pages.py --dead-ok
"$PY" tests/run_all.py --quick
"$PY" -B tools/build.py --both --selftest
"$PY" tests/verify_cli.py
"$PY" -B tmp_verify_artifacts_1303.py                          # 产物态：新文案在、旧文案不在
```

**为什么要专门量"放得下"**：卡片描述是 `wordWrap=True` 的 QLabel，而
`verify_ui_geometry` 对换行标签**只判横向、纵向明写未判**（它自己的输出里就有
"wordWrap 纵向未判 255 个"）。本版恰好把一句描述加长了 40 多个字 —— 也就是说
**这次改动落在现有门禁的盲区里**，不自己量就等于没验。
量法：`QFontMetrics.boundingRect(..., TextWordWrap)` 现算"这段字在这个宽度下需要多高"，
再与控件实际高度比（这是保守下界：需要的高度已经超过实际高度 ⇒ 一定被截断）。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前
- 文字适配（`tmp_telemetry_text_check.py`）：telemetry 卡描述 **需要 34px / 实有 133px**（2 行，宽 526），
  后台与遥测副标题 **需要 17px / 实有 19px**（1 行，宽 1232）⇒ 两处都没被竖向截断。
  同时断言新文案在、旧句"隐私 + 计划任务合并"不在、描述里不残留 markdown 星号。
  ⚠ 成图里卡片背景与按钮是黑块 —— 那是**控件级 `grab()` 不走 expose 事件**的渲染失真
  （v1.2.100 交付说明 §1 记过同源问题），文字本身清晰可读；主证据是上面那两个高度数，
  图只是辅证。
- `verify_ui_geometry` **7/7**：横向裁字 0、覆盖面 15 页 / 439 条布局 / 标签页 22 个 /
  1639 个可见带文本控件、侧栏「814 / 820 / 0」不变。
- `walk_pages --dead-ok` **`pages=15 built=15 failed=0 dead_button_pages=0`**。
- `run_all --quick` 读数见 §3.4。

### 3.2 构建（`tools/build.py --both --selftest`）

`rc = 0`：

- 前置闸 `✓ 交付说明存在：docs/DELIVERY_v1.2.103.md`；两形态各自启动的界面自检均
  `[SELFTEST] built=15 failed=0 failed_pages=[]`；快捷方式 `v1.2.102 → v1.2.103`，其余四项逐字未变。
- `SHA256SUMS.txt` 重写（`# 版本: v1.2.103 生成时间: 2026-10-18 14:31:10`）：
  onefile `dc9980cb8f4ce63f48031e5d703b2fa0db0c79a410ea8273c93b3d0e5f1d0d01` = 34 922 652 B；
  onedir `aef9107f372f98e34857d27f24a9f6eedfa7d3bfec0871308984eabca21a0ed5` = 3 574 958 B。
- 体积对照 v1.2.102：onefile **+574 B**、onedir 启动器 **+116 B**。本版只加了两段中文文案，
  方向对得上；onedir 那一笔仍然**不归因到应用代码**（v1.2.102 已记下两个数据点说明启动器体积
  不跟应用代码走）。

### 3.3 构建之后的产物态核对

`tmp_verify_artifacts_1303.py`（沿用 1302 那套递归 code object 核对 + 本版两句文案断言，
判据自证 **12 条合成全 True**）：

| 核对面 | onefile | onedir |
| --- | --- | --- |
| `FileVersion` / `ProductVersion` | 1.2.103.0 / 1.2.103.0 | 1.2.103.0 / 1.2.103.0 |
| 符号命中 | 14/14 | 14/14 |
| 字面量命中（含新描述整串 + 新副标题整串） | 36/36 | 36/36 |
| 反向锁（含旧描述整串、旧副标题整串都不在包里） | 29/29 | 29/29 |
| 字段命中（两处 `tab_groups` 关键字调用点） | 2/2 | 2/2 |
| manifest 扫过 / `modules/*` 扫过 | 15 / 177 | 15 / 177 |

两形态 `[SUMMARY] OK`。构建后另跑：`verify_cli` 105/105、`verify_frozen_bundle` 1/1、
`verify_feature_smoke` **27/27**（含 v1.2.103 前一笔补的 `card_pages_paged`）、
`verify_ledger_consistency` 28/28、`verify_service_manifest` 1/1、`verify_no_dead_symbols` 1/1、
`verify_test_file_shape` **8/8**。

**这一节差点是假的：重复字典键把新断言整批吞掉。** 我分两批往核对脚本的 `EXPECT` 里加
同一个模块的条目，写出两个同名键 ⇒ Python 字典字面量**静默保留后一份**，v1.2.103 新加的
两句文案断言**一条都没跑**。暴露它的信号是**"命中数与上一版一模一样"**（字面量 34、反向锁 27
都没涨），而我本来期望它们各 +2。合并成一条之后读数变成 36 / 29，才说明断言真在跑。
两个后果都记下来：

1. 给 `verify_test_file_shape` 加了第 8 条规则「同一个字典字面量里重复的常量键」，
   阳性对照含"不同字面量里的同名键必须不误报"；扫全仓 122 个测试文件**违规 0 处**
   —— 这个形状在库里没发生过，只在我没有门禁的沙箱脚本里发生过。
2. **取证脚本的"计数没变"本身就是可读的信号**：加断言却不涨命中数，要么断言没跑，
   要么被测面根本没变。以后凡是"补了判据"的一轮，都要把命中数与上一版对一眼。

另外一条作业纪律的实证：本轮补丁脚本用 heredoc 写，反斜杠被本机减半 ⇒ 模式串匹配不上，
第一条断言就退出 —— **幸好每条替换都断言"恰好命中 1 次"**，否则补丁"静默没生效"，
而我会以为规则已经加上了（与上面第 1 条是同一个失效方向）。

### 3.4 权威一轮全套
命令：`"$PY" tests/run_all.py --quick`（`$PY` = 工程解释器绝对路径），输出整份落盘后再读，
**rc=0**。

- 单元测试：**`Ran 1783 tests in 39.329s` / `OK (skipped=1)`**
- verify 门禁：**30 道全部 `[PASS]`，`[FAIL]` 0 条**；套件汇总「单元测试: PASS / verify 脚本: PASS」
- 隔离与 flake：`verify_tests_isolated` **pass=78 fail=0 flake=0**，且「本局无已知 fast-fail」
  （ISS-151 那两条出路仍归另一路会话）
- 逐扇读数：`verify_cli` **105**（实际跑过 3 种形态 = 源码 / 产物[onedir] / 产物[onefile]，SKIP 0 项）、
  `verify_feature_smoke` **27**、`verify_ui_geometry` **7**（侧栏 内容 814px / 视口 820px / 可滚 0px，
  外加"窗口压到 500px 高时这条会红"的灵敏度对照）、`verify_ledger_consistency` **28**、
  `verify_test_file_shape` **8**（扫 122 个 tests/ 脚本，违规 0 处）、`verify_drivers_readonly` 7/skip 1、
  `verify_frozen_bundle` 1、`verify_cli_imports_packaged` 1、`verify_service_manifest` 32 个模块、
  `verify_no_dead_symbols` 1。
- 契约棘轮**一行未动**：`R1 违规 0 / R2 实测==基线==391 / R2b==465 / R3==108`。
  这四个数是在套件之外单跑该门禁取的 —— `--quick` 里这扇只回显最后 3 行 PASS，
  棘轮读数不在其中，**照抄套件日志拿不到它**（台账数字一律取自真实输出，AGENTS.md 项目规则）。

### 3.5 本轮登记的一次作废读数（不是回归，是我自己的调用方式）
第一次"权威轮"我用 PATH 上的 `python` 起套件 —— 本机那个名字现在解析到
`~/.local/bin/python` → `AppData\Roaming\uv\python\cpython-3.13`（**uv 托管的裸解释器，没有 PySide6**）。
`run_all.py:308` 用 `sys.executable` 派生每一道子门禁，所以顶层解释器错 = **每一扇起 Qt 的门禁都错**：
`verify_ui_geometry` 直接 `ModuleNotFoundError: No module named 'PySide6'` 红给我看。

- 形状判定：**响红，不是假绿** —— 我 grep 过 `tests/*.py`，没有任何门禁吞 `ImportError`/
  `ModuleNotFoundError`，所以不存在"错解释器上跑出一片绿"这种更坏的情况。
- 处置：那一轮读数**整份作废**（杀掉重开），改用工程解释器绝对路径重跑 = 上面 §3.4。
- 因此本版 §2 的命令块把 `PY=` 写成绝对路径而不是 `python`。**给下一位的可复用判据**：
  跑这套门禁前先 `"$PY" -c "import sys, PySide6; print(sys.executable)"` 核身份 ——
  "命令起得来"不等于"起的是那个 venv"。

## 4. 交付形态与快捷方式
- 双形态都在 `dist/`，指纹见 `SHA256SUMS.txt`；快捷方式指向 onedir，描述同步到本版。
- **开机自启仍然关闭**（用户明确要求，功能保留为默认关的开关）。

## 5. 上一版产物指纹留证

```
# 版本: v1.2.102    生成时间: 2026-10-18 13:27:19
e00bc158a4f6f0cf24c18f95a687d8fca59a5489c11ac23855136461f8e1257d  dist/烬工具箱.exe   # onefile, 34922078 bytes
e7016a66600eeef4ac20c643b725db7e329e6cdc3d5590ac5eb3e5ff67d5772b  dist/烬工具箱/烬工具箱.exe   # onedir, 3574842 bytes
```

## 6. 已知边界与遗留

1. **换行标签的纵向适配仍是门禁盲区**：本版是自己量了一次，`verify_ui_geometry` 依然不判。
   要补的话得给它加一条"wordWrap 标签按 `boundingRect` 现算需要高度 vs 实际高度"的判据 ——
   那是几何门禁的活，不在本版顺手做（它需要三向对照证明有牙，另开一批）。
2. v1.2.102 §6.3 那条"audio 的 7 张卡能被恢复却不能被操作"仍未处理（要产品决定）。
3. `verify_ui_geometry` / `walk_pages` 没有产物分支；ISS-151 归另一路会话；ISS-177 是 blocked。
4. 本机零杀毒（Defender 被拆除），故本文件**不写**「已验证无杀软误报」。
