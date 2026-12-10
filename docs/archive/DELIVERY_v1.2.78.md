# 交付说明 v1.2.78（2026-10-07）

> 上一版 `DELIVERY_v1.2.77.md`（同日白天）。本笔含**产品代码**四件事
> （ISS-105 / 106 / 107 / 108），按 ISS-071 那条铁律必须另开一版号。
>
> 计数一律给现场数法：产物指纹以 `SHA256SUMS.txt` 与 `dist/BUILD_INFO-<形态>.json` 为准。
> 四笔的源码提交分别是 `90d2811`（105）、`7c2cd1f`（106+107）、`0e967df`（108）。

## 1. 与 v1.2.77 的差别

| 层面 | 差别 |
|---|---|
| 设置页诚实性（**ISS-105**，差距报告 C4） | **配置没写进磁盘时不再弹「设置已保存」**。`core/config.set_config` 原来返回 `None`、写失败只 `logger.warning`，而 `_save_general` 里 12 个 `set_config` 的返回值**全部丢弃**，末句无条件 `alert("设置已保存")` ⇒ `%APPDATA%\JinToolbox` 不可写（同步盘接管 / 权限 / 磁盘满）时用户看到"已保存"、重启后 12 项全部回滚，且没有任何一处说过原因。现在 `_write_config`/`set_config` 返回 `bool`（**原子写与直接写两条路都失败**才算失败），设置页收集未落盘的键名并弹「设置未完全保存」点名是哪几项 |
| 首页网络瓦片（**ISS-106**，本笔最重要） | **v1.2.77 的交付态里这块瓦片根本读不出数**。上一笔加的字形探测写了 `from PySide6.QtCore import QChar` + `inFontQChar` —— PySide6 6.11 **既不导出 `QChar`、`QFontMetrics` 上也没有 `inFontQChar`**（可用的是 `inFontUcs4(int)`）；`ImportError` 又恰好发生在 `set_value()` **之前**、且落在被兜住的后台回调里 ⇒ 延迟永远显示"—"，界面零提示，915 项单测与 `walk_pages` 全绿（那条分支没人跑过）。修法三件：换 `inFontUcs4`、探测失败当作"不可渲染"（装饰不许外溢到数据）、**数据先于装饰** |
| 开机游戏优化（**ISS-107**，差距报告 A4） | **死开关接上了**。`game_optimize_on_boot` 此前只有默认表、勾选框、写入三处，**没有第四处消费方** ⇒ 勾上、看到"已保存"，之后什么都不会发生，而 tooltip 明写"登录后自动套用游戏模式、HAGS、关闭全屏优化"。新增 `lifecycle.start_game_optimize_boot`（判定在起线程之前；非管理员整批跳过并留一条 warning；逐项按 `applied`/`skipped` 计数记日志，**不看恒真的 `ok`**），`bootstrap.startup` 接线。默认值仍是关 |
| 删除路径防护（**ISS-108**，差距报告 B6） | **junction 判据收成一份**。同一句"这个路径自身是不是 reparse point"在产品代码里长成 4 份私有实现，其中 `champion/psocleaner.py` 写的是 `path.stat()` —— 本机真 junction 实测 `stat() & 0x400 = False`、`lstat() = True`、`islink = False` ⇒ **恒返回 False，守卫的代码在、守卫的眼睛没有**；`champion/graphics.py::shader_clear` 更是**一道防护都没有**。新增 `core/fsutil.is_reparse_point`（口径取自 `cleanup/scanner.py` 那次已修的版本），五处使用点全部指向它，并给 `shader_clear` 补上防护 |
| 测试 | 单测 **915 → 934**（+19）。新增 `tests/test_game_optimize_boot.py`(7)、`tests/test_qt_import_symbols.py`(2)、`tests/test_reparse_delete_guards.py`(6)；扩 `tests/test_autostart_optin.py`(+3)、`tests/test_dashboard_appearance.py`(+4) |

## 2. 这一版里有一条**我自己上一笔写错的因果**，留在这里

v1.2.77 交付说明 §1 网络瓦片那一格写着"本机首页字体没有这些字形 ⇒ 瓦片尾部长期挂着
一个方块"。**这句不成立**，而且是两次错误叠加：

* 那个方块是在 `QT_QPA_PLATFORM=offscreen` 下看到的，而本机离屏平台**字体库为空**
  （`QFontDatabase().families() == 0`），所有字形都是替身；
* 换到 `windows` 平台**真绘一遍并看图**（`ui_audit/spark_glyph_real.png`）：真主题、
  真字体（`Microsoft YaHei UI`，168 个家族）下 `▁▂▄█` 画出来是一段**正确的上升阶梯**，
  `inFontUcs4(0x2581)/(0x2588)` 均 True、advance 8/9 px。

⇒ 本机从来没有"把曲线画成方块"这回事。守卫作为**跨机器**兜底保留（别的字体确实可能
没有块字形，而"把乱码当指标读"这个代价是真的），但**不能拿它当"修掉了一个用户可见缺陷"
记账** —— 真正被修掉的用户可见缺陷是同一格代码把整块瓦片弄挂了（ISS-106）。
原文已在 `DELIVERY_v1.2.77.md` 就地加**带日期的更正标注**，不删。

## 3. 三条新机制（比"修好这一个"更值钱的部分）

| 机制 | 它拦的是什么形状 | 为什么不是又一条普通断言 |
|---|---|---|
| `tests/test_qt_import_symbols.py` | 产品代码里 `from PySide6.X import name` 引用了**不存在的符号** | 这类错**只在跑到那条分支时**才炸，而炸在后台回调里连累数据。本判据静态解出 **319 处**引用逐个 `hasattr`，不需要跑到。含阳性对照（自己造一个不存在的名，必须被自己抓到） |
| `tests/test_game_optimize_boot.py` 的全称判据 | **设置页能勾、产品代码无人消费**的死开关 | 现数：写入键 13 个 / 产品文件 181 个 / 死开关 0。口径两处必须排除，否则会把分母骗成"全绿"：`core/config.py`（默认表，每个键都在里面）、设置页自己的 `cfg.get()` 回填（自己读自己勾不算消费） |
| `tests/test_reparse_delete_guards.py` 的唯一性判据 | 安全原语**又长出一份私有副本** | `st_file_attributes` 在全产品代码只许出现在 `core/fsutil.py` 且必须是 `lstat`；五个别名必须 `is` 同一对象。只测"行为对"不够 —— 五份各自正确的副本，第六份照样可能瞎（本笔就是这么来的） |

## 4. 验证方式与命令

```bash
cd <repo-root>
PY="python"
QT_QPA_PLATFORM=offscreen "$PY" -m unittest discover -s tests -p "test_*.py"
QT_QPA_PLATFORM=offscreen "$PY" tests/run_all.py --all
QT_QPA_PLATFORM=windows   "$PY" tools/walk_pages.py
"$PY" tools/build.py --both --selftest
```

反证（沙箱脚本，逐个把产品代码改坏 → 看对应测试变红 → 还原 → 校 SHA）：

```bash
python falsify_c4.py          # 3 变异
python falsify_a4.py          # 6 变异
python falsify_sparkline.py   # 3 变异
python falsify_b6.py          # 5 变异
python ab_net_tile_pre.py     # 取 git show HEAD 的交付形状与工作树各跑同一探针
```

| 判据 | 结果 |
|---|---|
| 变异反证 | **17 个变异 17 个被抓**（C4 3/3、A4 6/6、sparkline 3/3、B6 5/5），全部还原后 SHA 一致、回到 GREEN |
| 网络瓦片 A/B | **交付形状**（`git show HEAD:modules/dashboard/panel.py`）：`CALLBACK-RAISED ImportError ... QChar` + 瓦片文字只有 `['网络延迟','—']`；**修复形状**：`12.0 ms` + `223.5.5.5 · 优 · █` ⇒ 缺陷是真的、判据也是真的 |
| junction 实测 | `os.stat() & 0x400 = False`、`os.lstat() & 0x400 = True`、`os.path.islink = False`（真 `mklink /J`）⇒ "旧实现恒假"是量出来的，不是推理 |
| 全量单测 | **934 项 OK**（skipped=1） |
| `run_all --all` | 单元测试 PASS + verify 脚本 PASS；契约棘轮 R2/R2b/R3 = 394/468/109 与基线逐相等 |
| 文档一致性 | `TestDocConsistency` 5 项 OK（台账计数行由 ISSUES.md **现数**算出：108 项 = P0×9 / P1×42 / P2×57，fixed 105 / wontfix 3 / open 0） |
| 产物侧 | 见 §5 |

## 5. 产物侧验收（实测结果，不是清单）

构建：`tools/build.py --both --selftest`，两形态各自无头自检 `built=14 failed=0`；
`commit d7f887f`；释放 0.24 GB（旧 onedir 留 1 份 `烬工具箱_old_20261007_153219` 作回退点）。

**payload 判据**（用 PyInstaller 自带 `CArchiveReader` 打开 exe → 开内嵌 PYZ →
按模块名取 code object，解 `co_names` / 字符串常量 / 子函数名）——
**两形态各 12 条标记全中，未通过 0 个**：

| 标记 | 判据种类 | 结果 |
|---|---|---|
| `core.config` 里的 `"配置项 %r 没能写入磁盘"` | 字符串常量 | 两形态 OK（ISS-105） |
| `settings.panel` 里的 `"设置未完全保存"` | 字符串常量 | 两形态 OK（ISS-105） |
| `lifecycle.start_game_optimize_boot` | 子函数名 | 两形态 OK（ISS-107） |
| `"game-optimize-boot"` | 字符串常量（线程名） | 两形态 OK —— 证明真起的是这条线程 |
| `bootstrap` 引用 `start_game_optimize_boot` | `co_names` | 两形态 OK（接线） |
| `dashboard.panel` 用 `inFontUcs4` | `co_names` | 两形态 OK（ISS-106） |
| `dashboard.panel` **不含** `inFontQChar` | 反向缺席 | 两形态 OK |
| `core.fsutil` 模块本体 | `co_names` + 子函数名 | 两形态 OK（ISS-108） |
| `graphics._children_to_delete` | 子函数名 | 两形态 OK（ISS-108） |
| `psocleaner` 引用 `is_reparse_point` | `co_names` | 两形态 OK（指向共享判据而非私有副本） |

**双向反向对照**（这才让"新产物里没有它"有意义）：拿留档的旧产物
`烬工具箱_old_20261007_153219` 同法解 —— `core.fsutil` **取不出**（新模块，旧包里没有）、
`inFontQChar` **命中**（v1.2.77 的病灶确实在旧包里）。两个方向都符合期望。

**版本资源**：两形态的 PE 版本资源里 UTF-16LE `1.2.78` 命中、`1.2.77` 不再出现。

**图标**（本次未改设计，但产物是新的，所以重验）：三层判据都过 ——
`ExtractIconExW` 大/小图标各 1 个且**句柄非 NULL**、`assets/app.ico` 九帧
逐帧字节包含 **9/9**、源文件 16/32/256px 可读性地板 14.81 / 15.52 / 16.33（≥10）、
对深色任务栏 5.17 / 5.13 / 5.17（≥3）。

**CLI 门禁对产物复跑**：`verify_cli.py` **96 项全过**，覆盖面 = 源码 + 产物[onedir] +
产物[onefile] 三种形态、SKIP 0 项。

**没做到的一条**（不写成做到了）：网络瓦片"读数真的显示出来了"这件事只在**源码态**
用 `windows` 平台驱动过（§4 的 A/B）。冻结的 exe 里没法在不弹窗的前提下把
`on_done` 回调驱动起来，所以产物侧只证明了两件事：
`inFontUcs4` 在包里、`inFontQChar` 不在包里。

* `SHA256SUMS.txt` 为唯一指纹权威（本次由构建自动写入）；
  `dist/BUILD_INFO-<形态>.json` 记 commit 与 built 时间。
  ⚠ 其中 `dirty` 字段**结构上恒为 true**（`record_sha()` 先写被跟踪的 `SHA256SUMS.txt`，
  `write_build_info()` 后读 `git status`）—— 见 `DELIVERY_v1.2.76.md` §4，别把它当证据。
* 快捷方式描述已由构建改为 `烬工具箱 v1.2.78 · …`（回读确认，其余四项逐字未变）。

## 6. 诚实边界

* **ISS-108 只测了"永久删除"那条路**：`shutil.rmtree` 在 junction 上抛
  `OSError: Cannot call rmtree on a symbolic link`（3.13 实测）⇒ 旧代码的代价是整批中途失败
  并回一句看不懂的"清理失败"，**不是**已发生的误删。**移入回收站那条路
  （`SHFileOperationW`）是否跟随 junction 本次未实测** ⇒ 不下结论。
* **A3（高危批处理前自动建还原点）在本机做不到**：本机 VSS / `swprv` / `SDRSVC` 均为停用态，
  `swprv` 是手动启动的依赖服务 ⇒ 自动建点会稳定失败。现在的处置是**如实显示**
  （体检第 6 项「回滚快照」会把"无法判定/没有凭据"说出来），而不是假装能做。
* `verify_ui_geometry` 的**纵向盲区**（194 个 wordWrap 标签）本笔仍未解决，
  门禁里以"声明的盲区"形式记着，不是悄悄跳过。
* `apply_tweak_set` 的 `ok` **恒为 True**（它只表达"这轮跑完了"）—— 本笔消费方绕开了它
  （读 `applied`/`skipped`），但**没有改它的契约**，因为改 `ok` 语义会牵动界面分支与
  棘轮基线。已登记为后续项，不当作已修。
* 不写「已验证无杀软误报」（本机 Defender 是被拆除的，不是关闭的）；未跑 `--live`。
