# T6 实测：JIN_SLIM 到底省多少、代价是什么（2026-10-09）

> 任务来源：转接任务清单 T6（JIN_SLIM 构建 + 体积/冷启动/`--selftest` 对比表）。
> 本轮由 Maintainer 单路完成（2026-10-04 起用户定调「全部由你完成」，不再写派工单）。
> **所有数字都是本次实测**，不引用任何文档里的旧数；旧数与实测不符的地方见 §5。

## 1. 实验设置（怎么保证没有污染交付面）

- 代码副本：`<workspace>\烬工具箱\_slimlab-20261009\chudong_toolbox`（逐字节复制工作树，
  排除 `dist/`、`build/`、`.local-config/`、`__pycache__`，带上 `.git` 以便门禁能跑；
  HEAD = `aed3f44`，与主仓同一提交）。副本 9.1 MiB。
- 构建全部带 `--no-deploy`：产物留在 `%TEMP%\pp_dist`，**不写 `dist/`、不写
  `SHA256SUMS.txt`**。脚本首尾各取一次 mtime 并断言相等，末行打印
  `真实 dist mtime … 未变=True；SHA256SUMS … 未变=True`。
- 探针跑产物时把 `LOCALAPPDATA` / `APPDATA` 重定向到临时沙箱：冻结版 exe 不认
  `--user-data-dir`，不重定向就会读写玩家真实配置（本机已登记过一次同类事故）。
- 四个组合各建一次，严格串行：`onedir|onefile` × `baseline(JIN_SLIM 未设)|slim(JIN_SLIM=1)`。

驱动脚本：`t6_slim_matrix.py`（矩阵）、`t6_probe_onefile_toc.py`（归档层取证）、
`t6_timing2.py`（计时重做）—— 都在会话沙箱里，未入库。

## 2. 体积与内容

| 组合 | 包体积 | 文件数 | DLL 数 | `opengl32sw.dll` | 构建用时 |
|---|---|---|---|---|---|
| onedir / baseline | **83.5 MiB** | 81 | 31 | 在，`_internal/PySide6/opengl32sw.dll` = **19.7 MiB** | 23 s |
| onedir / slim | **63.8 MiB** | 80 | 30 | **不在** | 23 s |
| onefile / baseline | **33.2 MiB** | 1 | TOC 90 项 / 31 个 .dll | 在，TOC 项 `PySide6\opengl32sw.dll` | 30 s |
| onefile / slim | **25.9 MiB** | 1 | TOC 89 项 / 30 个 .dll | **不在** | 28 s |
| 已交付 v1.2.79 onedir | 83.5 MiB | 81 | 31 | 在（19.7 MiB） | — |
| 已交付 v1.2.79 onefile | 33.2 MiB | 1 | TOC 90 / 31 | 在 | — |

差值与口径：

- **onedir 少 19.7 MiB（-23.6%）**，文件数少 1、DLL 数少 1 —— 差异恰好就是那一个文件。
- **onefile 包体积只少 7.3 MiB（-22.0%）**，因为包里是压缩态；19.7 MiB 是**解压后**大小。
- 已交付 v1.2.79 与本次 baseline 在体积、文件数、DLL 数、TOC 条目数上逐项一致
  ⇒ 实验参数没有偏离交付基线，两态是同一台机器同一份源码的同机位 A/B。

onefile 的取证层值得一提：`CArchiveReader.toc` 是 **dict（键为名字）**，而我第一版探针按
「可迭代出元组」去遍历，于是把 onefile 的 `opengl32sw` 报成「不在包里」—— 那是探针的错，
不是产物的错。onedir 与 onefile 的真相在**不同的层**：onedir 的 DLL 散在 `_internal/` 里，
读 TOC 反而看不见；onefile 的 DLL 在归档 TOC 里，走目录反而看不见。判据必须分形态取层。

## 3. 冷启动与自检（噪声已经标在旁边）

计时重做过一次。第一次矩阵跑的时候别的项目正在吃机器，测量窗口内**其它进程**消耗了
10~214 CPU 秒，那种条件下取平均等于把噪声写进结论。下表是 `t6_timing2.py` 的
**min-of-10**（`--version`）与 min-of-3（无头自检），并把同窗口他人 CPU 秒一起给出：

| 组合 | `--version` min/med/max | 自检 min/med/max | `--version` 窗口他人 CPU | 自检窗口他人 CPU |
|---|---|---|---|---|
| onedir / baseline | 114 / 118 / 135 ms | 1713 / 1751 / 1811 ms | 31.5 s | 146.9 s |
| onedir / slim | 119 / 149 / 191 ms | 1827 / 1892 / 1894 ms | 37.5 s | 131.3 s |
| onefile / baseline | 802 / 828 / 879 ms | 2433 / 2631 / 2667 ms | 216.7 s | 217.9 s |
| onefile / slim | **679 / 736 / 775 ms** | 2349 / 2467 / 2505 ms | 200.7 s | 210.7 s |

读法：

- **onedir 无可测差**。min 114 vs 119 ms 在噪声里（两窗口他人 CPU 还不同），别当结论。
  这与预期一致：onedir 不解压，少一个磁盘上的 DLL 不影响启动路径。
- **onefile min 从 802 → 679 ms（-123 ms，约 -15%）**，自检也从 2433 → 2349 ms。
  方向可信（少 7.3 MiB 要自解压），但**绝对值虚高** —— 本机当时非独占，
  干净机器上的 onefile 自解压成本会更低（roadmap 早期量到 3.5 s 那次同样是负载机）。
- 四个产物的无头自检全部 `built=14 failed=0`，三次都是，没有一次红。

## 4. 这份数据**证明不了**什么（这是 T6 的关键诚实边界）

`JIN_SLIM=1` 拆掉的是 **Qt 初始化失败时的软件渲染兜底**。而：

1. **自检跑的是 `QT_QPA_PLATFORM=offscreen`** —— offscreen 平台不建立 OpenGL 上下文，
   所以「slim 自检也全绿」完全不能推出「slim 在无独显/驱动异常的机器上也能起」。
   这条绿灯的含义仅限于：拆掉它不影响本机的面板构造。
2. **我没有做 `windows` 平台的两态 A/B**，因为 `core/framework/bootstrap.py:116-120` 是
   `window = MainWindow(); window.show()` **在前**、`if CHUDONG_SELFTEST` 分支**在后** ——
   用 `QT_QPA_PLATFORM=windows` 跑产物会真的在你桌面上弹窗，并且先跑完 `startup()`
   （里面有开机自动应用游戏优化那条开关的消费方）。未经授权我不做这种事。
3. 可行的用户点检步骤（要看得见的窗口才算数，建议在确认可以弹窗的时候做）：
   对 `%TEMP%\pp_dist_old_1791547759\烬工具箱.exe`（onefile baseline）与
   `%TEMP%\pp_dist\烬工具箱.exe`（onefile slim）分别跑
   `set QT_QPA_PLATFORM=windows && set QT_OPENGL=software && <exe>`，
   预期 baseline 能起窗口、slim 起不来或崩（v1.2.31 那个 `0xC0000409` 的形状）。
   **两台对比才有意义**，单独跑一台说明不了什么。
4. `%TEMP%` 下这四个产物是我这次实验留下的，路径按构建顺序为
   `pp_dist_old_1791547689`（onedir/baseline）→ `pp_dist_old_1791547718`（onedir/slim）→
   `pp_dist_old_1791547759`（onefile/baseline）→ `pp_dist`（onefile/slim）。
   择机手动清理即可，主仓 `dist/` 没被碰过。

## 5. 实测推翻的一处旧数字（已修，见 ISS-135）

`build.spec` 里 JIN_SLIM 的注释原写「省 ~19.7MB，约占 onefile 的 58%」。
58% 是 `19.7 / 33.2` 得来的 —— **拿解压后的大小去除以压缩后的包体积**，两个口径混用。
实测：onedir 少 19.7 MiB（-23.6%），onefile 包体积少 7.3 MiB（-22.0%）。
数字已按实测改写，并把「19.7 是解压后大小」这个口径写进注释，免得下次再拿它算百分比。

## 6. 结论与建议

- **维持默认（不启用 JIN_SLIM）作为交付形态**。理由不是"没测"，而是：收益只有
  7.3 MiB（onefile）/ 19.7 MiB（onedir），而代价拆的是"驱动坏了还能起窗口"这条兜底，
  且这条代价**在本机无法验证**（§4）。v1.2.31 的教训本来就是为它写的。
- `JIN_SLIM=1` 的定位不变：**确认目标机有可用 GPU 驱动时的按需瘦身包**，
  本次给它配上了真实数字（onedir -23.6%、onefile -22.0%、onefile 冷启动 min -15%）。
- roadmap 里「无需任何代码变更」的结论**成立且不必重做**；T6 的产出是这张表 + 更正注释，
  不是新的裁剪开关。
- 与产物有效性无关的两笔（ISS-133/134）只动行尾与门禁；行尾经证明不改字节码
  （`compile(bytes)` 两态 marshal 逐字节相同），**v1.2.79 产物仍然有效、无需重建**。
