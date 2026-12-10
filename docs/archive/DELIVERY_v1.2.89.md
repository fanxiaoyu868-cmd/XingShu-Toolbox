# 烬工具箱 v1.2.89 交付说明（2026-10-14）

> 交付说明自动化：本文件由 `tools/build.py::verify_delivery_doc()` 在部署出口校验存在性，
> 缺失即构建失败（ISS 前身记录见 `DELIVERY_v1.2.56.md` §6.5）。
> **产物指纹的唯一权威是 `SHA256SUMS.txt`**（dist 未入库），本文件只引用、不另抄一份 SHA。

## 0. 这一版装进了什么

这一版是**六个源码批次的第一次出包**。它们此前都登记为「源码已合入，待进产物」——
不是拖延，而是当时工作树里有另一路会话在途未提交的文件，出包会把别人的在途改动
一起卷进交付（逐条理由见台账行）。现在那批文件仍未提交，但用户明确要求出包，
判据与本笔范围见 §1。

| 台账 | 内容 | 用户可感知的变化 |
|---|---|---|
| **ISS-156**（P2，fixed） | 「哪些键算核心键」原仓里有三份（正品 `CORE_KEYS`、`cli.py` 私有 `_CORE_KEYS`、四处干脆没过滤）→ 收成 `core/result.py::strip_core()` 一处，`cli.py` 六处 `extra=` 全走它 | 无（这是漂移防护：`Result` 加第四个核心键的那天，CLI 不会再静默 `rc=1`、stdout 全空） |
| **ISS-157**（P2，fixed） | CLI 取操作数收成 `_operand()` 一处，`--x` 与 `--x=v` 两种写法都认 | **`--timer=read --json` 现在真的跑 read**（v1.2.88 产物上它静默跑成 auto）；`--profile-export=<路径>`、`--export-audit=<路径>` 等号形式可用 |
| **ISS-158**（P2，fixed） | `assess_freshness()` 把「算出落后 0 次」和「根本没算出来」拆成两档，新增 `verdict="ahead"` | `--build-info` 在「产物比源码新」时不再谎称「算不出落后次数」 |
| **ISS-159**（P2，fixed） | 审计落点的成败收成 `WriteTxn.audit_ok`（注入回调与默认真实落点共用同一条捕获），F6 删掉自己那份只覆盖注入路径的 `_safe_audit` | **面板执行操作的 Result 里 `audit_ok` 第一次是真话**：变更时间线写不进去（磁盘满 / 目录不可写）时会明说「审计未落盘」，而不是照报已落 |
| **ISS-160**（P2，fixed） | `core/cpu_topology.py` 的 legacy 回退：`ctypes.c_dword` 这个符号根本不存在（进函数即 AttributeError，从 v1.1.5 躺到今天），且条目步长实测是 32 而不是 16 | 在 Ex API 不可用的机器上，首页/电源页的核数不再来自一条永远跑不通的回退；布局对不上时如实报「读不出」而不是给出错的核数 |
| **ISS-161**（P2，fixed） | `core/log.py` 的兜底从「包住了几乎不会失败的 handler 构造」改成「包住真正会失败的 `mkdir`」，并加二级降级（两条流都是 `None` ⇒ NullHandler） | **受限环境（AppData 不可写 / 磁盘满 / 权限被改）下应用能起来**：72 个产品文件在模块级 `get_logger()`，改前是导入期崩 |
| **ISS-163**（P2，fixed） | 删掉 `core/theme.py::_grad_end()` 里 `return c.name() if False else ...` 的死分支（全仓 AST 扫下来唯一一处常量条件分支） | 无（纯删除，改前改后 `_grad_end("#4a6cff")` 都是 `#5a7cff`） |
| **ISS-162**（P2，**open**） | 自定义强调色只替换 `#4a6cff` / `#5a6bff` 两个占位符，而 `#5b78ff`（12 处，含滑块 handle 填充）、`#5a7bff`（4 处 hover）、选中/激活背景等十余处次级色全部硬编码；连默认色下三组「渐变次端点」都互不相等 | **本笔不动视觉**，只把现状钉成断言（`tests/test_no_dead_constant_branches.py`）。修它需要改样式表 + 同机位 A/B 截图，留到下一批 |

## 1. 本笔的范围与「为什么不干净也敢出包」

- 出包时工作树里另有**非本会话**在途的三个文件：`SHA256SUMS.txt`（v1.2.88 的指纹，未入库）、
  `tests/verify_tests_isolated.py`、`tests/test_iss151_flake_accounting.py`。
- 后两个是**测试门禁**，不进 PyInstaller 归档（bundle 只收 `core/` `modules/` `tray/` 与
  显式声明的模块），所以**产物内容不受它们在途状态影响**——这是本笔敢出包的事实依据。
- `SHA256SUMS.txt` 会被构建覆写。它是 v1.2.88 那份**唯一**的产物指纹（从未入库），
  因此本文件 §5 先把那两个 SHA 原样抄录一份留证，再让构建把它替换成 v1.2.89 的。
- 本笔**不碰、不"顺手帮"、不清理**他路会话的未提交改动。

## 2. 验证方式与命令

```
PY="python"
cd <repo-root>
"$PY" tools/ai_lock.py status                      # 出包前确认无人在写 .git
"$PY" tools/run_all.py                             # 见下方实测数字（以命令输出为准，不手抄）
"$PY" tools/build.py --both --selftest             # 双形态 + 无头自检
```

构建后的产物态核对（每一项都要看见结果落进产物，不看"构建成功"本身）：

1. 两形态各自无头自检：`--selftest` 走 `CHUDONG_SELFTEST`，要求 `built=14 failed=0`
   （页面数 = 14，与 `TestRegistry` 的 `built=N` 同源）；
2. `tests/verify_cli.py` 的**产物分支**：直接对 `dist/烬工具箱.exe` 跑只读命令，
   含 ISS-157 的 `--timer=read` 与 `--profile-export=<路径>` 两种写法；
3. 字节码核对：从两形态的 PYZ 里确认本批关键改动在包内
   （`WriteTxn.audit_ok`、`cpu_topology._parse_legacy_records`、`log._fallback_handler`）；
4. `SHA256SUMS.txt` 由构建自动重写，文档只引用它。

## 3. 验证结果（数字均取自当轮命令输出）

### 3.1 出包前的全套（`tools/run_all.py --quick`）

- 退出码 **0**；单元 **`Ran 1368 / OK (skipped=1)`**（含本批新增 7 条
  `tests/test_no_dead_constant_branches.py`；`Ran` 里另含他路会话在途的判据，所以这个数
  不完全属于本笔）；`verify 脚本: PASS`。
- `verify_ledger_consistency` **28/28**（台账含批次 8 两行后为 **163 项** = P0×9 / P1×45 / P2×109，节标题与 STATUS 计数行同步改过；`open` 三条：ISS-137 / ISS-151 / ISS-162）。
- `verify_result_contract`：R1 **0** / R2 **394** / R2b **468** / R3 **108**
  （R3 由 109 降到 108 是 ISS-159 还掉的一处吞异常，不是放松基线）。
- `verify_layering` 6/6（等于棘轮基线）、`verify_service_manifest` 31 个模块、
  `verify_tests_isolated` **pass=65 fail=0 flake=0** 且真实用户目录逐字节不变。

### 3.2 构建（`tools/build.py --both --selftest`，退出码 0）

- onedir 与 onefile **各自无头自检都是 `[SELFTEST] built=14 failed=0 failed_pages=[]`**。
- 部署：`dist/烬工具箱/烬工具箱.exe`（onedir，快捷方式指向它）与 `dist/烬工具箱.exe`。
- 交付说明闸：`✓ 交付说明存在：docs/DELIVERY_v1.2.89.md`。
- 指纹：`✓ 已记录产物校验和 → SHA256SUMS.txt`（onefile `af76cde6…698ade`、
  onedir `d8b847b7…c43079e85155`，完整值以该文件为准）。
- 快捷方式：`[OK] Description: '烬工具箱 v1.2.88 · 超频与游戏系统优化工具箱' →
  '烬工具箱 v1.2.89 · 超频与游戏系统优化工具箱'；其余四项逐字未变`。
- 旧产物处置：`dist 删 2 份 … 留下 0 份（keep=0）`；`%TEMP% 删 8 份`；合计释放 **0.49 GB**。

### 3.3 构建之后的产物态核对

- `tests/verify_cli.py`（**必须在构建之后重跑**——上一次跑它时 dist 里还是 v1.2.88）：
  **`SUMMARY pass=102 fail=0`**，覆盖面 = `['源码', '产物[onedir]', '产物[onefile]']`、
  SKIP 0 项。两形态 `--version` 报的版本 == 源码 `__version__` = **1.2.89**，`frozen` 位
  如实；`--timer read --json` 在产物上 rc=0 且返回 read 形状（ISS-157 的等号/子命令写法
  在产物里真的生效）；`--profile-export --json` 无路径时 rc=1 明确拒绝。
- `tests/verify_frozen_bundle.py`：**`SUMMARY pass=1 fail=0`**，bundle 声明的 20 个模块
  全部在 PYZ 归档内。
- **PYZ 符号在场核对**（本批三处改动的落点）：两形态 PYZ 内 `chudong_toolbox` 模块各
  **204** 个；`core.framework.write_txn` 含 `audit_ok` ✓、`core.cpu_topology` 含
  `_parse_legacy_records` + `_legacy_empty` ✓、`core.log` 含 `_fallback_handler` ✓。
  ⚠ 这条核对本身踩了一次探针坑：第一版直接对 exe 明文 `count(b"audit_ok")`，得到 **0**——
  PYZ 里的模块代码是 zlib 压缩的，明文扫描**必然**报 0，那是探针错不是产物缺。改用
  PyInstaller 官方 `CArchiveReader` → `open_embedded_archive("PYZ.pyz")` → `extract()`
  拿到 code object 后递归收集 `co_names` / 嵌套 `co_name` 才量得对。
- VERSIONINFO（用 `tests/verify_cli.py::file_version`，读的是产物自带的固定文件信息）：
  onefile **`1.2.89.0`**、onedir **`1.2.89.0`**；`dist/BUILD_INFO-{onefile,onedir}.json`
  的 `version` 同为 1.2.89。
- `dist/BUILD_INFO-*.json` 记 `git_head=12a7ecd`、`dirty=true`：交付提交在构建之后，
  所以构建时 HEAD 是上一笔。**用户已拍板接受、不为此重建**（产物内容 == 本笔交付提交的
  内容：构建发生在批次 8 全部改动落盘之后，且测试文件不进归档）。
- `tests/verify_ui_geometry.py`（theme 改动之后重跑，`QT_QPA_PLATFORM=windows` 真显示）：
  **`SUMMARY pass=7 fail=0`** —— 14 页 / 415 条布局 / 可见带文本控件 1524 个 /
  横向裁字 0 / 侧栏内容 809px < 视口 820px / 灵敏度对照（压到 640px 视口时该条会红）。


## 4. 交付形态与快捷方式

- onefile：`dist/烬工具箱.exe`
- onedir：`dist/烬工具箱/烬工具箱.exe`
- 版本标签与产物一一对应（ISS-071 铁律）：`__version__ = 1.2.89`，
  README / AGENTS / HANDOFF 的「当前版本」四处同批更新，由
  `verify_docs_current_*` 判据核对。

## 5. v1.2.88 产物指纹留证（构建会覆写 `SHA256SUMS.txt`，故在此抄录）

```
# 版本: v1.2.88    生成时间: 2026-10-13 14:00:52
5795ddaa27bfee855b2d10bc2da59ad74d0a1c600b28664e85f91d16bcd94dc3  dist/烬工具箱.exe   # onefile, 34823220 bytes
633b503cbf25602ec24f6d1b9d512061039446aa7f3423c890d4333e889c6ff4  dist/烬工具箱/烬工具箱.exe   # onedir, 3449754 bytes
```

这两行在 2026-10-14 本笔构建**之前**只存在于工作树、从未入库；抄录于此以免随构建丢失。

## 6. 已知边界与遗留

1. **无常驻二进制回滚点**：`KEEP_OLD = 0`（2026-10-12 用户确认），构建会清掉
   `dist/烬工具箱_old_*`。要回退就按 §5 的指纹对应的提交重新构建。
2. **ISS-162 是 open**：强调色管道只覆盖两个占位符，本笔只钉现状不改视觉。
3. **ISS-151 是 open**：`tests/test_exit_chain.py` 在满套件顺序扫描里以 `0xC0000409`
   fast-fail（它自己印的是 `OK`），单独跑 8 次全绿，A/B 只做到「不能归因」。
   本笔不抬基线、不改门禁口径把它算成通过。
4. **ISS-137 是 open**：设置页分区后的页内密度与命名第二刀。
5. `core/app.py::_ensure_page` 面板构建失败时不缓存失败状态，每次切页都会重新 import
   一次坏模块（日志会重复刷 traceback，功能无碍）——本批查出、判定为可接受的降级，
   未登记为缺陷，留此备查。
6. `tweak_panel._on_result` 的 `result.get("ok", True)` 默认值经实测**不可达**
   （`TweakDef.__post_init__` 把 apply/restore 全包进 `coerce_result`，缺 `ok` 首次调用即抛
   `ResultError`），故本笔不动它。
