# 交付说明 v1.2.75（2026-10-06）

> 上一版 `DELIVERY_v1.2.74.md`（同日 14:10 交付）。**这一版只为一个原因存在**：
> v1.2.74 的产物是 14:01 构建的，而 `8388e1c` 改了**产品代码**
> （`modules/aceclean/engine.py::running_ace` 的 tasklist 退出码守卫，ISS-102）。
> 本仓的铁律（ISS-071）是「版本标签只与这次重建出来的产物一一对应」——
> 同一天里 v1.2.73 已经被"重建但不 bump"用过一次，两份不同的产物共用一个标签，
> 结果就是那份交付说明的数字当场作废。**不重演第二次。**
>
> 计数一律给现场数法，不抄数字（产物指纹的唯一权威是 `SHA256SUMS.txt` 与
> `dist/BUILD_INFO-<形态>.json`）。

## 1. 与 v1.2.74 的差别

| 层面 | 差别 |
|---|---|
| **产物行为** | **只有一处**：ACE 页的进程枚举。`running_ace()` 原先只把「抛异常」算作读不到；`subprocess.run` 不带 `check=True` 时**非零退出不抛**，`stdout` 给空串 ⇒ 匹配全落空 ⇒ 依旧返回 `ok=True` + 空表 ⇒ 界面显示「正在运行：无 ACE 进程」。现在退出码非零 ⇒ `ok=False` + 「进程枚举失败（tasklist 退出码 N）」，界面画成「读不到进程表 —— …」 |
| 工具与测试（不进气包） | `tools/build.py::prune_old()` 的清理日志改成先点名结果、再报数量，并返回删除集合（ISS-101）；新增 `tests/test_build_retention.py` 9 项 |
| 文档 | `DELIVERY_v1.2.74.md` §6 那句「旧目录留着可手动删」按实测改成「已更正」；台账新增 ISS-101 / ISS-102（现 102 项） |

**为什么一处小改动值得单开一版而不是并入 1.2.74**：不是规模问题，是**标签与产物的对应关系**问题。
用户/排查看到「v1.2.74」时应当能确定拿到的是哪一份字节 —— 这正是本笔存在的唯一理由。

## 2. ISS-102 是怎么被撞出来的（形状值得留）

全量套件撞红，红的**不是**我新改的东西，而是我自己 `tests/test_aceclean_priority.py`
里那条正例的桩：`type('R', (), {'stdout': out})()` 没有 `returncode` 属性
⇒ `AttributeError`。也就是说我那条"读不到"的用例从来没覆盖过「命令跑通但非零退出」这条路径，
而补它的 8 行是**工作树里一段归属不明的未提交改动**（同期本机多会话在跑；Maintainer 当日 13:25 后停工）。

处理：先按文件名交集做归属判定（它只碰 `engine.py` 这一段，与我正在改的 `build.py`/三份文档零交集）
⇒ **不回退他人改动**，改成"验证后收下"：反证 R9（关掉守卫）/ R10（非零仍报 `ok=True`）
各自红在该用例上，再补桩（正例带 `returncode=0`，另加一条 `rc=1` 的用例）。

**归属诚实**：那 8 行不是我写的；台账记在我名下是因为由我复现、由我验证、由我提交。
署错名比不署名更贵。

## 3. 复核了停工方的两句"已完成"

- `19a3d43` 的提交信息写「全量单测 830/830 通过」：把该 commit `git archive` 解到临时目录
  真跑 `run_all --quick`，实测 **800/800**（30 项的差是我当时还未入库的测试文件，
  它在共享工作树里被一起数了进去）。数字没错，**归属错了**。
- 同一笔声称 `<workspace>/烬工具箱/.pyinstaller_cache`「全仓无代码引用」：全仓 grep 复核**成立**
  （命中的两处是文档里提到的 `%TEMP%\pp_pyinstaller_cache`，另一个名字）。

## 4. 验证记录

| 层 | 命令（现场跑） | 结果 |
|---|---|---|
| 全量套件 | `python tests/run_all.py --all` | SUITERC=0；单测 **847** 项，全日志 `grep -c FAIL` = 0 |
| 结果契约棘轮 | `python tests/verify_result_contract.py` | R1 违规 0、R2 394、R2b 468、R3 109 —— 等于基线（没抬） |
| 写前备份闸 | `python tests/verify_backup_before_write.py` | 3/3 |
| 隔离闸射程 | `python tests/verify_tests_isolated.py` | 现场枚举 23 个 `tests/test_*.py`，真实目录前后逐字节不变 |
| 测试文件形状 | `python tests/verify_test_file_shape.py` | 6/6（59 个脚本） |
| ACE 单元 | `python tests/test_aceclean_priority.py` | 38/38（含新增的 `rc=1` 用例） |
| 保留策略单元 | `python tests/test_build_retention.py` | 9/9 |
| 反证 | 三批：aceclean 13 处 + 归属 6 处 + 保留 8 处 + 退出码 2 处 = **29 处** | 全被抓；每条独立 `PYTHONPYCACHEPREFIX`、逐字节还原核对 SHA |
| 产物内容级核对（**带反向对照**） | 从 PYZ 取 `modules.aceclean.engine` 的 code object，在字节码里找 `returncode` | v1.2.75 的 onedir 与 onefile **都引用** `returncode`；被保留的上一版产物（`dist/烬工具箱_old_20261006_145307`，内容 mtime 14:00）**不引用** ⇒ 守卫确实进了产物，而不是只进了源码。分母 3 项、不合格 0。**为什么必须有反向对照**：只数模块数（339→339）看不见这次改动；而"名字存在"若没有阴性对照，可能只是别处也引用了 `returncode` |
| 文档命令被执行 | `python -c "import os;print([n for n in os.listdir('dist') if '_old_' in n] or '无可回退旧产物')"` | 真的跑过（ISS-086 的尺子：命令要被执行而不是被引用） |

## 5. 产物态验证与指纹

**不抄数字**，要核对自己跑：

```
python -c "import json,glob;[print(p, json.load(open(p,encoding='utf-8'))) for p in sorted(glob.glob('dist/BUILD_INFO-*.json'))]"
python -c "print(open('SHA256SUMS.txt',encoding='utf-8').read())"
python tests/verify_cli.py
python tools/walk_pages.py
python tools/sync_shortcut.py --check
python tools/verify_head_clean.py
```

- 构建出口会校验本文件存在（缺交付说明就拒绝部署）；`BUILD_INFO.dirty=true` 是流程固有形状
  （先构建才能把哈希与版本钉写进同一笔提交），它的存在就是为了让这件事可见。
- 产物里有没有某模块，**不能**用「`dist/` 里有没有 `.py`」判断（PyInstaller 不装源文件）；
  读归档索引：`CArchiveReader(exe).open_embedded_archive('PYZ.pyz').toc`。
- 清理日志现在会说清「删了哪些 / 留了哪份 / 没有就明说没有」——
  想确认有没有可回退的上一版，看那一行，或跑 §4 最后一条命令。

## 6. 已知限制与诚实边界

- v1.2.74 交付说明里的全部边界**原样适用**（ACE 的 IFEO 写路径没真写过本机、
  跨处理器组与 P/E 方向没有真机实测、NVIDIA DRS 属外部限制、本机零杀毒所以不写"无杀软误报"、
  `docs/ACCEPTANCE_v1.2.50.md` 仍需用户人工点检）。这里不重复抄第二份。
- **可回退产物（本笔实测，写文档时曾判断错过一次）**：`prune_old()` 新日志报 `旧产物处置：dist 删 0 份，留下 1 份（烬工具箱_old_20261006_145307）`，而该目录里 `烬工具箱.exe` 的内容 mtime 是 **10-06 14:00** ⇒ **磁盘上有一份可回退的 v1.2.74 onedir**。（本文件与 STATUS 那行初稿写的是「没有可回退产物」—— 那是按 14:3x 的状态写的，当时确实没有；14:53 这次重建把上一版改名留下了。这正是 ISS-101 说的「把时点状态写成永久结论」，改在文档里而不辩解。）要确认现在到底有没有，跑：
  `python -c "import os;print([n for n in os.listdir('dist') if '_old_' in n] or '无可回退旧产物')"`
  ⚠ 目录名里的时间是**挪走时刻**，内容 mtime 才是构建时刻（2026-10-03 就因按 mtime 排序删错版本踩过一次）—— 两者相反时以名字为准，`prune_old()` 也是这么排的。
- 那 8 行退出码守卫的**作者未知**。它今天被我验证有效（R9/R10），
  但"谁在什么机器状态下写的"这一栏是空的 —— 记在这里，别让后面的人以为这是本路的判断。

## 7. 下一步

1. `docs/ACCEPTANCE_v1.2.50.md` 的人工点检项（需用户）。
2. 生产审计 `%LOCALAPPDATA%\烬工具箱\change_audit.jsonl` 里累积的 `live_*` 行：
   方案已定（先备份，只删 `action` 以 `live_` 开头的行，报前后行数），**等用户点名才动**。
3. ACE 模块其余子能力（服务枚举 / 驱动安装状态）目前只是只读展示；继续做之前，
   先对着「写前备份 / 结果契约 / 读不到 ≠ 没有」这三把已有闸过一遍再进仓（ISS-097 那笔的根因）。
