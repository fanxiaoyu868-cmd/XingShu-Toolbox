# 交付说明 v1.2.79（2026-10-09）

> 上一版 `DELIVERY_v1.2.78.md`（同日 15:32 那次重建）。本笔含**产品代码**
> （设置页两块规则进用例层 + 审计卡片文案分句），按 ISS-071 那条铁律必须另开一版号。
>
> 源码提交三笔：`e913bae`（ISS-128，转接清单 T1 收尾）、`21f1fd6`（ISS-130）、
> `9a021fd`（ISS-129）。计数一律给现场数法：产物指纹以 `SHA256SUMS.txt` 与
> `dist/BUILD_INFO-<形态>.json` 为准。

## 1. 与 v1.2.78 的差别

| 层面 | 差别 |
|---|---|
| 设置页可测性（**ISS-128**，转接清单 T1） | 最后两块规则从 `SettingsPanel` 抽进用例层：新增 `modules/settings/usecases/audit_view.py`（审计时间线的占位与逐行渲染）与 `general_view.py`（GPU 索引回退、主题索引↔模式双向映射、备份目录回落、「进游戏自动应用」的管理员门、保存结果提示文案）。两者**都不 import PySide6 / core.ui**，引擎走惰性 `_engine()`；`module_bundle.py` 点名这两个子模块（只写包名过不了 `is_covered` 的子项证据推导）。用例层不 import `core.theme`（它顶层 import PySide6），改为复制常量 + 测试断言两份一致 —— **复制可以，漂移不行** |
| 审计卡片诚实性（**ISS-129**） | **「一条记录都没有」与「审计文件读不到」不再同一句**。抽取前（以及抽取后的第一版）异常与空列表都归到「（暂无变更审计记录）」—— 那等于对着一台审计文件读不出来的机器说"你什么都没改过"。现在异常路径出「（读不到变更审计：<原因>）」，原因只取首行并截到 120 字（异常串可能带堆栈与长路径，会把列表项撑成一段），**仍然不外抛**：设置页不该因为一张只读卡片崩掉。与 ISS-059 同一条纪律 |
| 门禁措辞（**ISS-130**） | `verify_tests_isolated.py` 的判据是**子进程退出码**，但红行打的是 unittest 末行 ⇒ 已知 flaky `test_exit_chain.py`（末行 `OK`、rc≠0）一发作，屏幕上就是 `[FAIL] tests/test_exit_chain.py 通过 — OK` —— 一行里同时出现 FAIL、「通过」、「OK」。判对了，读的人会以为门禁自己有 bug。现在同时打 `rc=` 与 `末行=` |
| 测试 | 单测 **1198 → 1200**。`test_settings_audit_usecases.py` 7 → 10 项、`test_settings_general_usecases.py` 22 项（两块用例层合计 32 项），含**干净子进程 import 不拉 Qt** + AST 级「模块内不许出现 Qt import 节点」双重判据、面板接线静态核对、`THEME_INDEX` 与 `core.theme.MODE_*` 的漂移钉 |

## 2. 两处**不是纯抽取**的行为变化（逐条声明，不混在"重构"里）

T1 的口径是等价抽取，但复核在途代码时发现两处与抽取前不等价 —— 都是往好的方向，
但**必须点名**，否则下一个人按"纯重构"读就会错判风险：

1. `_load_values` 里 GPU 列表为空时**不再往配置写 `None`**。原 else 分支无条件
   `set_config(gpu_monitor_index, currentData())`，无卡机器上把 `None` 落盘，
   下次启动又走一遍同样的回退。现在空列表 ⇒ 不动下拉、不写配置。
2. `_on_gs_auto_toggled`（勾选瞬间那道管理员门）的提示从默认 info 改为 `level=warn`，
   与保存路径那句对齐。

另外修掉**两处「docstring 比实现强」**（本仓最常登记的那族错，这次出现在刚写的代码里）：
`audit_view` 模块头声称「读不到要说读不到、两种事实分开」而实现是归一占位；
`general_view` 模块头把常量 `SCHEDULE_INVALID_ALERT` 写成函数名。
前者已随 ISS-129 变成**事实**（实现补上了），后者改成与实现一致。

## 3. 一条标签事故：`v1.2.78` 在本机指向过**两份字节**

| 时间 | onefile 指纹 | 构建自 | 记录它的提交 |
|---|---|---|---|
| 2026-10-08 19:38:44 | `1e30fb6a…`（34,810,728 B） | `cb30dbe`（据提交信息） | `482b6ea chore(sums): cb30dbe 构建产物指纹对齐` |
| 2026-10-09 14:58:43 | `c00a37b5…`（34,815,795 B） | `22567d9`（`BUILD_INFO.git_head` 实测） | **未入库**（留在工作树里） |

- 两份的文件版本资源都写 `1.2.78` ⇒ 用户看到「v1.2.78」无法确定拿到哪一份字节。
  这正是 v1.2.75/v1.2.76 撞过两次的那条（ISS-071）。
- **14:58 那份的指纹与工作树里的 `SHA256SUMS.txt` 逐字节吻合**（我按字节重算过两个 exe），
  所以那笔在途改动**不是脏数据、不能 revert** —— revert 会让入库指纹去描述已经不存在的文件。
  处置是：本笔重建后由构建脚本回写新指纹，一个号只对应一份字节。
- 第一份的 `BUILD_INFO` 已被第二次构建覆盖（每形态只有一个文件），
  所以它的构建号只能引提交信息为证，**不是**我读到的字段 —— 这一点如实标注。

## 4. 验证方式与命令

```bash
cd <repo-root>
PY="python"
QT_QPA_PLATFORM=offscreen "$PY" -m unittest discover -s tests -p "test_*.py"
QT_QPA_PLATFORM=offscreen "$PY" tests/run_all.py --quick
"$PY" tests/verify_ledger_consistency.py
"$PY" tests/verify_ledger_consistency.py --positive
"$PY" tools/build.py --both --selftest
```

| 判据 | 结果 |
|---|---|
| 全量单测 | **1200 项 OK**（skipped=1） |
| `run_all --quick` | 单元测试 PASS + verify 脚本 PASS |
| 台账门禁 | 21/21、rc=0（130 项 = P0×9 / P1×42 / P2×79，fixed 126 / wontfix 3 / open 1）；**阳性对照我亲手跑过**：注入改一个数字 → 变红、跑完逐字节还原 STATUS.md |
| ISS-130 的阳性对照 | 临时探针（打印 `OK` 后 `os._exit(1)`）被当场点名 `[FAIL] … — rc=1 末行=OK`、`fail=1`、rc=1；**删探针并核实文件不存在**后复跑 50/50、rc=0 |
| EOL 纪律 | `diff <(git diff --numstat) <(git diff --ignore-cr-at-eol --numstat)` 三笔各跑一次，全为空 |
| 双形态构建 | `tools/build.py --both --selftest` **rc=0**；两形态无头自检各 `built=14 failed=0`；`BUILD_INFO.git_head=9a021fd`；释放 0.49 GB（`%TEMP%` 8 份 + 旧 onedir 2 份，留 1 份 `烬工具箱_old_20261009_182827` 作回退点）；快捷方式描述回读确认 `v1.2.78 → v1.2.79`、其余四项逐字未变 |

## 5. 产物侧验收（实测结果，不是清单）

**payload 判据**：`CArchiveReader` 打开 exe → 开内嵌 PYZ → 按模块名取 code object，
解 `co_names` / 字符串常量 / 子函数名。**两形态各 12 条标记全中，未通过 0 项**：

| 标记 | 层 | 结果 |
|---|---|---|
| `audit_view.unreadable_line` | 子函数名 | 两形态 OK（ISS-129 的函数本体在包里） |
| `（读不到变更审计：` | 字符串常量 | 两形态 OK（新占位句） |
| `（暂无变更审计记录）` | 字符串常量 | 两形态 OK —— **反向：旧句不该被删**，它现在只代表「真的没有记录」 |
| `general_view.gpu_index_choice` / `unsaved_alert` | 子函数名 | 两形态 OK（ISS-128 的规则本体） |
| `设置未完全保存` | 字符串常量 | 两形态 OK（ISS-128 承接 ISS-105 那句） |
| `panel` 引用 `audit_view` / `general_view` | `co_names` | 两形态 OK（接线真的在） |
| bundle 声明含本笔两个模块 | 构建期声明层 | 2/2 OK；**全仓 20 个懒导入声明在两形态 PYZ 中缺 0** |
| 版本资源 UTF-16LE `1.2.79` | PE | 两形态 OK；`1.2.78` **不再出现** |

**双向反向对照**（让"新产物里有它"这件事有意义）：拿留档的上一版产物
`烬工具箱_old_20261009_182827` 同法解 —— `unreadable_line` 与 `（读不到变更审计：`
**都不在**（符合期望）。

**一条如实记录、不参与判定的发现**：旧产物里 `gpu_index_choice` **已经存在**。
这说明 10-09 14:58 那次 v1.2.78 构建是**从带着未提交 T1 在途代码的工作树**做的 ——
产物里有源码里还没入库的东西。本笔不重复这个做法：v1.2.79 的 `git_head` 是 `9a021fd`
（三笔源码全部入库之后），构建时工作树只剩文档与指纹。

**图标**（设计未改，产物是新的所以三层重验）：`ExtractIconExW` 大/小图标各 1 且**句柄非 NULL**、
九帧逐帧字节包含 **9/9**、源 16/32/256px 最强边 14.81 / 15.52 / 16.33（地板 ≥10）、
对深色任务栏 5.17 / 5.13 / 5.17（地板 ≥3）。

**CLI 门禁对产物复跑**：`verify_cli.py` **102 项全过、rc=0**，覆盖面 = 源码 + onedir +
onefile 三种形态、SKIP 0 项。

**没做到的一条**（不写成做到了）：ISS-129 那个「读不到」占位行只在**源码态**由测试驱动过
（`mock` 引擎抛异常）。冻结的 exe 里没法在不损坏用户审计文件的前提下造出"读不到"，
所以产物侧只证明了**函数与新文案在包里**，没证明"真出错时那行字出现在界面上"。

* `SHA256SUMS.txt` 为唯一指纹权威（本次由构建回写：onefile `88cc0388…`、onedir `17e16f8b…`）；
  `dist/BUILD_INFO-<形态>.json` 记 `git_head`。
  ⚠ 其中 `dirty` 字段**结构上恒为 true**（`record_sha()` 先写被跟踪的 `SHA256SUMS.txt`，
  `write_build_info()` 后读 `git status`）—— 见 `DELIVERY_v1.2.76.md` §4，别拿它当证据；
  要判断产物出自哪个提交，读 `git_head` 字段。

## 6. 诚实边界

- **`test_exit_chain.py` 的 flaky 没有归因，也没被"修"**：本会话内两次复跑均绿、
  未复现。ISS-130 修的是"红的时候读不出红在哪"，不是那条 flaky 本身。
- **ISS-127 仍是 open**：T3 那两族面板切 F6 管线的 patch 是**刻意不合并**的评审产物
  （`docs/patches/2026-10-09-…`，`git apply --check` 通过），等用户实机验证。
  本笔产物里**没有**那个切换，默认行为不变。
- **转接清单 T6（JIN_SLIM 实测）与 T7（插件式新增工具）本笔未做**：
  T6 要再出一份构建、且必须先有一份不被覆盖的常规产物；T7 的需求未定，
  清单明确禁止我自行设计。
- `ISSUES.md` 里 ISS-126/127 两行是**裸 LF**（别人入库时带进来的，全文件其余为 CRLF）。
  本笔刻意没动，理由是：在这里改会让 §4 那条 EOL 对比变成非空，把"合法归一化"与
  "行尾污染"混成同一个信号。**已紧随本笔单独收口**：给台账门禁加「协作文档行尾必须单一」
  一节（先看它当场拒绝，再归一化），登记为 **ISS-131**。
- `verify_ui_geometry` 的纵向盲区（wordWrap 标签）本笔仍未解决。
- 不写「已验证无杀软误报」（本机 Defender 是被拆除的，不是关闭的）；未跑 `--live`。
