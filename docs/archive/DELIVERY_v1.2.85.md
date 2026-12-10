# 交付说明 v1.2.85（2026-10-11）

> 指纹权威：仓库根 `SHA256SUMS.txt`。数量一律引命令输出。

## 1. 这一版装了什么

一笔：ISS-149 —— 配置边界的**对象所有权**（用户点名"顺便把 `get_config` 嵌套那个也修了"）。

动手前先核形状，结果和上一版交付说明里我写的那句**不一样**，以实测为准：

- `get_config` 的 docstring 说"浅拷贝；嵌套 list/dict 若被原地修改会污染缓存"，
  而 `_copy_cfg` 其实**已经拷过一级容器** —— 文档比实现悲观，方向和大家常犯的那族相反，
  同样是"文档与代码各说各话"。
- 真正剩下的两条缝：① **二层**结构共享（`out[k] = list(v)` 里的元素仍是同一个 dict），
  默认配置 25 个键实测全部深度 1，但 `import_config` 可以把任意 JSON 从文件带进来；
  ② `set_config(key, value)` 把**调用方那个对象按引用**存进 `_cache` —— 调用方之后再改它，
  内存配置无声跟着变，而下一次 `set_config(别的键)` 会把改过的内容写上磁盘，
  等于"配置在没人写过它的情况下被改掉"。
- **当前没有在产故障**：仅有的两个容器调用点（`core/app.py:459` 的 `sorted(collapsed)`、
  `core/config.py:286` 的 `list(items)`）本来就各自拷过 —— 也就是说这个保证一直靠调用方记得拷。
  修在边界上，是不让下一个忘记拷的人写出静默的错。

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新回归 | `"$PY" -m unittest test_config_copy_isolation` | **9/9 OK**（`-W error::ResourceWarning` 下无未关闭句柄） |
| 全套 | `"$PY" tests/run_all.py --quick` | rc=0，`Ran 1249 tests / OK (skipped=1)`，31 个 SAFE verify 全 PASS |
| 契约棘轮 | `"$PY" tests/verify_result_contract.py` | R1 0 / R2 394 / R2b 468 / R3 109 **全等于基线** |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | 26/26（台账 149 项 = P0×9 / P1×43 / P2×97，fixed 144 / wontfix 3 / open 2） |
| 反证 M1（忠实还原改前：只拷一级 + set 存引用） | 独立 pyc 目录 + `inspect.getsource` 自证 | **5 条行为判据全红**；结构判据 `test_single_boundary_helper_used_both_ways` 也红 —— 那是它该红（M1 同时去掉了 `set_config` 里的那次拷贝调用） |
| 反证 M2（退化成完全不拷） | 同上 | 同样 5 条全红，无意外红 |

**反证过程里被抓出来的两条我自己的错，都留在账上**：

1. 第一版 `test_disk_is_untouched_by_caller_mutation` **没有牙**：它只断言"改完返回值后磁盘没变"，
   而污染要经"下一次写盘"才到磁盘 —— 两档变异都不红。按本仓规矩（新判据第一次不红先怀疑它是空的），
   改成 `test_pollution_reaches_disk_via_next_write`：改脏 → 再 `set_config(别的键)` → 检查那个
   **没人写过的键**有没有被带上去。
2. 第一版 M1 变异**不忠实**：只把 `_copy_cfg` 换回一级拷贝，忘了它现在还服务入站方向，
   于是 `favorites` 那条以与本题无关的方式红了。v2 忠实还原"改前状态"（一级拷贝 + `set_config` 存引用），
   意外红归零。
   （附带一条自查：M2 那行的 `inspect` 探针把 docstring 里复述的旧写法 `list(v)` 当成了"代码里有"，
   判断"执行到哪"要靠 `deepcopy` 这个真实调用名，不能靠任意子串 —— 同一个教训第四次出现。）

## 3. 交付形态与指纹

双形态已重建部署（`tools/build.py --both --selftest` rc=0），两形态自检都是 `[SELFTEST] built=14 failed=0 failed_pages=[]`；快捷方式 Description 由 `烬工具箱 v1.2.84` → `烬工具箱 v1.2.85`，其余四项逐字未变；旧目录自动改名为 `dist/烬工具箱_old_<时间戳>` 作回滚点。

- `dist/BUILD_INFO-*.json`：`git_head = 4b3e6d5`（含本笔全部源码与文档的提交）；`dirty=true` 的成因与 v1.2.83/v1.2.84 相同（未入库的 `handoff/` + 构建自身改写的 `SHA256SUMS.txt`），不是源码不可追溯。
- **字节码核对**：从 onefile 的 PYZ 取 `chudong_toolbox.core.config` 的 code 对象，递归 `co_names`/`co_consts` 验到 `deepcopy` 与 `_copy_cfg` 都在 ⇒ 深拷贝确实在 exe 里执行，不只是源码里。（`set_config` 是否**经过**这道拷贝由回归里的 AST 判据钉 —— 字节码层面看不出对本模块函数的调用归属，不在这里充当场据。）
- **ISS-143 未回退**：两条产物路径 × 三种启动方式（重定向文件 / 继承 stdio / `DETACHED_PROCESS`）共 6 条全部 rc=0，onedir 约 2.0~2.2 s、onefile 约 3.2~3.4 s。（核对脚本的形态标签打印有个小 bug：判形条件对两条路径都成立，于是都印成 onedir —— 两档耗时差足以说明是两份不同产物，此处按实际路径解读。）
- 指纹：`SHA256SUMS.txt` 头部 `# 版本: v1.2.85`，两条 SHA 现场复算 MATCH。

## 4. 未覆盖与后续项

- 深拷贝让"调用方持有的那份"与"配置里的那份"永久分家：如果有代码**故意**靠 `get_config()` 的返回值
  原地改配置再整体写回，那种写法现在静默失效（改完不落盘）。已扫过：全仓没有这种调用点，
  写配置一律走 `set_config` / `set_*`；但这是**扫描口径内的结论**，不是证明。
- 配置读取在热路径上（每帧/每次轮询若有 `get_config()`），深拷贝比浅拷贝多一次 `deepcopy`；
  25 个键的实测开销未单独量化（`--status` 的 7.4 s 瓶颈全在 PowerShell 探针，不在这），
  若日后出现卡顿这条要回头量。
- 其余 `core/` 文件仍未逐行审计；下一批 `subproc.py` / `worker.py`。
- 台账进包状态仍无判据（ISS-145 遗留）。

## 5. 回滚

`git revert` 本笔与源码笔 `57122af` 可回 v1.2.84；`dist/烬工具箱_old_<时间戳>` 是上一版目录。
