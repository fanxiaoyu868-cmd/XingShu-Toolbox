# 交付说明 v1.2.84（2026-10-11）

> 指纹权威：仓库根 `SHA256SUMS.txt`（本文件不抄 SHA/字节数）。
> 单测/门禁数量一律引命令输出。

## 1. 这一版装了什么（底层审计三批，全部是 `core/` 基础设施）

| 条目 | 级别 | 一句话 |
|---|---|---|
| ISS-146 | P2 | `jsonstore.save_json_safe` 的 docstring 承诺「不抛」，实现只捕 `OSError`；`TypeError`（不可序列化）与 `UnicodeEncodeError`（落单代理字符）实测都会穿出去，而调用方含 GUI 线程槽函数 |
| ISS-147 | P2 | `load_json_cached` 把缓存内部对象按引用交出 ⇒ 调用方就地改就污染缓存（内存说"已改"、盘上没改）。**当前无活的错误行为**，是共享内层 dict 的埋雷 |
| ISS-148 | P2 | `config.py` 抄了三份私有原子写，比公共原语少了**随机临时名**与 **fsync**；三处全部收敛到 `jsonstore.save_json` |

要点不是"改了三个小地方"，而是这三条都在**所有备份/配置/状态文件的必经路径**上：
`save_json_safe` 是全仓写盘兜底、`load_json_cached` 是三个页面的读盘入口、`_write_config` 是
`config.json` 唯一的落盘出口（而它恰恰是 ISS-105「没能落盘也别说已保存」那条链的终点）。

### 1.1 有意的行为变化（逐条登记，不藏在 diff 里）

- `reset_config` / `import_config` 写盘失败的提示：从"底层异常字符串原样返回"（多为英文 WinError）
  改成统一中文「×失败：配置没能写进磁盘（详见日志）」。**成败判断不变**，只是不再把内部串端给用户。
- `import_config` 的异常边界从"整个函数一把 try"收窄成"读文件与解析"和"写盘"两段，
  避免写盘失败被显示成格式错误。
- `get_config` 的嵌套对象共享（docstring 自己写着"浅拷贝，原地改会污染缓存"）**本笔未动** ——
  它属于同一族，但改它要先把"谁在原地改嵌套值"数清楚，登记为后续项（见 §4）。

### 1.2 扫描的否证（这些不是问题，写下来免得下一个人重查）

`core/**` 机械扫出来的候选，逐条回代码判定后：

| 形状 | 结果 |
|---|---|
| `open()` 文本模式未指定 encoding | **0 处**（两处命中都是 `rb`，是本机 GBK 码页下的正当写法） |
| `subprocess.run` 未带 timeout | **0 处** |
| ctypes 调用点缺 `restype` / `argtypes` | **0 处** |
| `core/paths.py` 之外裸读环境变量拼路径 | **0 处**（3 处命中读的是 `CHUDONG_SELFTEST` / `CHUDONG_NO_CONFIG_FLUSH` 开关） |
| `cli.py` 两处 `encoding="utf-8"` 的子进程 | **不成立**：跑的是 `git rev-parse` / `git rev-list --count`，输出不是控制台码页产物，`AGENTS §4.5` 那条不适用 |
| 逐字重复的函数体（≥15 行、归一化哈希相同） | 全仓 **0 组**（近似重复未量化，这是扫描口径的边界） |

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新增回归 | `"$PY" -m unittest test_jsonstore_isolation test_config_atomic_write` | 9 + 10 = **19/19 OK**（后者在 `-W error::ResourceWarning` 下跑，无未关闭句柄） |
| 全套 | `"$PY" tests/run_all.py --quick` | rc=0，`Ran 1240 tests / OK (skipped=1)`，31 个 SAFE verify 全 PASS、0 FAIL |
| 契约棘轮 | `"$PY" tests/verify_result_contract.py` | R1 违规 0；**R2 394 / R2b 468 / R3 109 全等于基线** |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | 26/26（台账 148 项 = P0×9 / P1×43 / P2×96，fixed 143 / wontfix 3 / open 2） |
| 隔离闸射程 | `"$PY" tests/verify_tests_isolated.py` | 两个新测试文件被现场枚举自动纳入；真实用户数据目录前后逐字节不变 |
| 反证 ISS-146 | 装回 `except OSError` | 恰好那 3 条 safe 用例红（`inspect.getsource` 先证明执行到变异后的代码） |
| 反证 ISS-147 | 装回缓存按引用返回 | 恰好那 3 条隔离用例红 |
| 反证 ISS-148 | 装回一份私有原子写 | 6 条红：2 条结构判据 + 4 条行为判据（缺 fsync、定名 `.tmp` 残留、兜底路径改变各自独立被抓） |
| 双形态构建 + 自检 | `"$PY" tools/build.py --both --selftest` | 见 §3 |

三次反证都从干净原文出发、每轮独立 `PYTHONPYCACHEPREFIX`（第一版把两次变异叠着跑，读数混了，已重做）。

## 3. 交付形态与指纹

双形态均已重建部署（`tools/build.py --both --selftest` rc=0）：onedir 与 onefile 的无头自检都是
`[SELFTEST] built=14 failed=0 failed_pages=[]`；桌面快捷方式 Description 由 `烬工具箱 v1.2.83` → `烬工具箱 v1.2.84`，其余四项逐字未变；旧目录自动改名为 `dist/烬工具箱_old_<时间戳>` 作回滚点。

- `dist/BUILD_INFO-*.json`：`git_head = b03fc37`（**包含本笔全部源码与文档**的那个提交），`dirty` 仍为 `true` —— 原因与 `DELIVERY_v1.2.83` §3 相同（未入库的 `handoff/` 与构建自身改写的 `SHA256SUMS.txt`），不是源码不可追溯。
- **产物级核对**：从 onefile 的 PYZ 取 code 对象，递归 `co_names` / `co_consts` 验证 —— `core.config` 里 `save_json`、`_disk_fail` 在、`os.replace` **不在**；`core.jsonstore` 里 `_clone`、`fsync`、`mkstemp` 在。⇒ 三笔修复确实在 exe 字节里，不是只在源码里。
- **ISS-143 未回退**：两条产物路径 × 三种启动方式（重定向文件 / 继承 stdio / `DETACHED_PROCESS`）共 6 条全部 rc=0（onedir 约 2.2 s、onefile 约 3.2~3.4 s）。
- 指纹：`SHA256SUMS.txt` 头部 `# 版本: v1.2.84`，两条 SHA 现场复算 MATCH。
- **未做的产物级验证（如实）**：三笔修复的**行为**（配置写入真的走 fsync、缓存副本隔离、`save_json_safe` 吞掉 `TypeError`）只在源码态测过；在产物态做行为验证需要让 exe 真去写用户配置目录，本仓的纪律是不未经授权动 `%APPDATA%\烬工具箱` ⇒ 停在字节码核对这一层。

## 4. 未覆盖与后续项

- **`get_config` 的嵌套对象共享**未动（与 ISS-147 同族，但它自己已在 docstring 里承认，
  且改动会影响每个面板的读取路径）；要收口得先数清"谁在原地改嵌套值"。
- **台账进包状态没有判据**（ISS-145 遗留）：本轮三笔都是"源码已合入 → 本笔才真正进产物"，
  全靠人盯；需要一条"状态写已进产物 ⇄ 产物 PYZ 能命中符号"的门禁。
- `dirty` 布尔分不出"源码有改动"与"树上有未入库目录"（`DELIVERY_v1.2.83` §3 已提，未做）。
- `test_exit_chain` 在全套上下文里偶发 `0xC0000409`（10-10 观测 4 次全套 3 绿 1 红），未修。
- 其余 `core/` 文件（`registry.py` / `subproc.py` / `worker.py` / `taskrun.py` / `result.py` /
  `fsutil.py` / `cpu_topology.py` / `framework/*`）本轮只做了形状扫描 + 抽查阅读，
  未逐行审计 —— 下一批从 `subproc.py` 与 `worker.py` 开（子进程与线程是所有真实故障的入口）。

## 5. 回滚

`git revert` 本笔与源码笔 `f0d04d8` / `5198bc8` 可回到 v1.2.83；
`dist/烬工具箱_old_<时间戳>` 是构建脚本自动留下的上一版目录。
