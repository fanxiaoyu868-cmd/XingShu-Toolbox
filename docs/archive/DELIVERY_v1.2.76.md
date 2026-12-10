# 交付说明 v1.2.76（2026-10-07）

> 上一版 `DELIVERY_v1.2.75.md`（2026-10-06）。**这一版存在的理由仍然是"标签与产物一一对应"**
> （ISS-071 那条铁律第四次被触发）：v1.2.75 这个号在本机已经指向**两次**构建 ——
> 10-06 23:38（`git_head=7a9af39`）与 10-07 10:17（`git_head=2b23296`）。
> 10:17 那次的字节其实**已经包含**本轮全部修复（见 §4 的逐标记核对），
> 但它的文件版本资源里写的还是 `1.2.75` —— 用户/排查看到「v1.2.75」无法确定拿到哪一份。
> 本笔把版本钉到 1.2.76 并重建，让标签重新只对应一份产物。
>
> 计数一律给现场数法，不抄数字：产物指纹的唯一权威是 `SHA256SUMS.txt` 与
> `dist/BUILD_INFO-<形态>.json`。

## 1. v1.2.75 之后进了产物的改动

| 提交 | 层面 | 内容 |
|---|---|---|
| `83e4831` | 产品代码 | ACE 区段三个状态探针全部移出 GUI 线程。判据是实测：`running_ace()` 跑 `tasklist` 88.5 ms、`find_ace_dirs()` 枚举全盘 18 ms、`priority_status()` 读 4 个 HKLM 键 16 ms，而这段嵌在「系统清理」页里 ⇒ 每次进页界面停约 **0.12 秒**。探针异常时三个标签画「读不到」，不折成「未检测到 / 无 ACE 进程」 |
| `2b23296` | 产品代码（**归属见 §3**） | 环境能力体检第 6 项「回滚快照」+ 非 N 卡不再提前结束体检（ISS-104）；同笔连带了本轮对 `_probe_restore_point` 的**正确性修复**：`read_value` 把所有 `OSError` 折成 default ⇒ 注册表读不到时体检说「可用（未见禁用标记）」，换成三态 `probe_value` 后多出一个 `na` 分支「无法判定（注册表读不到）」；admin 与显卡两处同样把「读不到」与「没有」分开（显卡枚举失败不再报「未枚举到显示适配器」）；8 处吞异常补日志 |
| `b27e786` | 产品代码 | 清 14 个全仓零引用符号（AST 口径，分母 1059 个产品公开符号）。**其中三处不是死代码**：`_WEGAME_SUBDIR` 是使用点重复写了字面量（改为引用常量）、`_REG_EA` 是**没接线的功能**（EA/Origin 库从未被 DLSS 扫描，本机没装 Origin 无法实测注册表语义 ⇒ 不猜，改由 `tests/test_dlss_launcher_lists.py` 钉住并给一条过期即失败的具名豁免）、`_FALLBACK_START` 是 ISS-009 已否决的旧设计 |
| `34bbdf4` | 产品代码 | `--gpu-compat` 在源码态 **rc=1 且 stdout 零字节**。起因是我把 `probe_compat()` 从手写 `{"ok": ...}` 改成 `Result(...).as_dict()`，而 `as_dict()` 总多产 `msg`/`noop`，CLI 那句 `if k != "ok"` 只滤 `ok` ⇒ 核心键冲突被拒。修法：`core/result.py` 公布 `CORE_KEYS`，消费方按集合过滤 |
| `ced99de` | 工具（不进气包） | `tools/walk_pages.py` 自报「离屏平台字体库为空」并在结论行打 `fonts=<族数>` |
| `2a10181` | 行尾 | 把 `b27e786` 误写成 CRLF 的 3 个文件改回 LF（第四次踩同一条坑，判据与教训登记在 `AGENTS.md §9`） |

## 2. 验证方式与命令

```bash
cd <repo-root>
PY="python"
QT_QPA_PLATFORM=offscreen "$PY" -m unittest discover -s tests -p "test_*.py"   # 903 项
QT_QPA_PLATFORM=offscreen "$PY" tests/run_all.py --all                          # 不含 --live
"$PY" tests/verify_result_contract.py                                           # R2/R2b/R3 等于基线
QT_QPA_PLATFORM=windows "$PY" tools/walk_pages.py                               # fonts=167，14 页
"$PY" tools/build.py --both --selftest                                          # 双形态 + 无头自检
```

| 判据 | 结果 |
|---|---|
| 全量单测 | **903 / 903 OK**（skipped=1） |
| `verify_result_contract` | R2 **394** / R2b **468** / R3 **109** —— 三项**等于基线**，本轮还清 10 处 R3 与 2 处 ok 字面量，**没有抬基线** |
| `verify_cli` | 95 PASS/1 FAIL ⇒ **96 / 0**（那 1 条 FAIL 就是 §1 里的 `--gpu-compat`，是它抓出来的） |
| `verify_tests_isolated` | 24 PASS/1 FAIL ⇒ **26 / 0**（`test_effect_contrast` 修好后归位；分母现场枚举 26 个 `test_*.py`） |
| `verify_test_file_shape` / `verify_ui_confirm` / `verify_backup_before_write` | 6/0、5/0、3/0 |
| 新增判据的反证 | 启动器清单接线 3 处变异全抓（含"改名绕开判据"由分母那条兜住）；`CORE_KEYS` 那笔 3 处变异全抓；「读不到 ⇒ na」分支 1 处变异被抓 |
| UI 几何量测 | 真实平台（本机 DPR 1.25）下 **1130** 个可见带文本控件，横纵两向裁字/溢出 **0 命中**（含探测器自证） |

## 3. 归属披露（这条必须写在交付说明里，不能只留在 commit message）

`2b23296`（作者记作 `Contributor <dev@local>`，10-07 10:16）把本轮**另一路会话正在改的**
`modules/diagnose/engine.py`、`modules/settings/panel.py`、`tests/test_effect_contrast.py`
连带提交了 —— 那笔的 message 只提 ISS-104，没提这些。具体属于本轮的 hunk：
三态 `probe_value` 改造与 `na` 分支、admin/显卡两处「读不到」与「没有」分开、
8 处吞异常补日志、3 条测试改打桩目标 + 新增 `test_unreadable_is_na_not_ok`。
复核办法：`git show 2b23296 -- modules/diagnose/engine.py` 里能搜到
「无法判定（注册表读不到）」与「读不到不等于」，`tests/test_effect_contrast.py` 里能搜到
`test_unreadable_is_na_not_ok`。

**没有回改历史**（不 amend、不 reset —— 本仓纪律），只在这里把事实钉住。
顺带一条流程结论：**两路会话在同一棵树上写，`git add -A` 式提交一定会互相吞**，
这类"归属"只能靠事后披露，靠自觉不成。

## 4. 产物核对（逐标记读 PYZ，带反向对照）

只数模块数没有意义（本轮没加模块）。做法是从 `PYZ.pyz` 里取出对应模块的 code object，
在字节码的名字表与字符串常量里找标记；**同时读一份更早的产物做反向对照** ——
如果旧产物也命中，说明标记不区分构建，本次结论作废。

| 标记 | v1.2.76 onedir | v1.2.76 onefile | 10:17 那份（保留的回退点） | 23:37 旧产物（反向对照，**已被保留策略删掉**） |
|---|---|---|---|---|
| `cli` 里的 `CORE_KEYS` | 命中 | 命中 | 命中 | **不命中** |
| `diagnose.engine` 里的「无法判定（注册表读不到）」 | 命中 | 命中 | 命中 | 不命中 |
| `diagnose.engine` 里的 `probe_value` | 命中 | 命中 | 命中 | 不命中 |
| `aceclean.panel` 里的 `shiboken6` | 命中 | 命中 | 命中 | 不命中 |

⇒ 10:17 那两次构建**内容就是对的**，问题只在标签（文件版本资源仍写 `1.2.75`）；
本次重建后 `FileVersion` / `ProductVersion` 实测均为 **1.2.76**。

**最后一列现在跑不出来了，如实说明**：那次反向对照用的 `dist/烬工具箱_old_20261006_233736`
已在 10:35 被 `tools/build.py::prune_old(KEEP_OLD=1)` 删除（这正是 ISS-101/S-JIN-019
要的自动清理在起作用）。所以那一列是**一次已测事实的记录**，不是一条可复跑的判据 ——
下次要复现"标记确实区分构建"，得先留一份改动前的产物再测，不能拿这份文档当证据。

**顺带纠正一处我自己写错的判据（值得留在交付说明里）**：本文初稿把
`BUILD_INFO.dirty=true` 说成"产物里有源码没写的东西"的证据。**这个读法是错的**：
`tools/build.py` 的顺序是 `record_sha()` 先写 **入库文件** `SHA256SUMS.txt`，
`write_build_info()` 后取 `git status --porcelain` 判脏 ⇒ **只要走完整交付流程，
`dirty` 恒为 `true`**。一个恒真的字段不能当判据 —— 我等于拿它论证过一次"两次构建可疑"。
两次构建真正可疑的地方不是 `dirty`，而是**同一个版本号被用了两次**，
以及 10:17 那次打包了另一路会话**当时未提交、作者本人也不知道会被打包**的改动
（见 §3）。要真把"产物 == 某个 commit"变成可核对的事实，需要的是
"构建前工作树除生成物外干净"这种**能变红**的判据，而不是 `dirty` 这个恒真位；
本轮没做，登记在这里，不当已解决。

## 5. 诚实边界

- **不写「已验证无杀软误报」**：这台机器的 Defender 是被拆除的（不是关闭），没有可读的杀软日志。
- **未跑 `--live`**：`tests/run_all.py --live` 会真实执行 `restore_all`，未经用户点名不跑。
- 需要人眼/真机确认的条目仍归 `docs/ACCEPTANCE_v1.2.50.md`，AI 不代勾。
- **EA/Origin 游戏库从未被 DLSS 扫描**（`_REG_EA` 未接线）这条**本轮没修**：本机没装 Origin，
  该读哪个值名无法实测确立，凭空接一条路径就是把猜测写进扫描范围。已用门禁钉住并留具名豁免，
  豁免在有人真接线的那天自动过期变红。
- 图标（`assets/app.ico` 与 `assets/icons/app.svg`）**本轮未动**，方案与量测数据另见评审。
