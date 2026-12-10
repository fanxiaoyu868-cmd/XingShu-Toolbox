# 交付说明 v1.2.86（2026-10-12）

> 指纹权威：仓库根 `SHA256SUMS.txt`。数量一律引命令输出，不手抄。

## 1. 这一版装了什么

一笔产品代码：ISS-150 —— **系统 ANSI 的口径收成 `core/subproc.NATIVE_ANSI` 一份**。
来源是用户上一轮的要求「审视一下底层代码是否有问题，删除重复多余的」，本批逐行读
`core/subproc.py` / `core/worker.py` / `core/taskrun.py`。

缺陷本体：`modules/gpu/nvdrs/_session.py` 的读侧（`:255`）与写侧（`:327`）把 `"gbk"`
写死，而本仓的铁律字面就写在 `modules/aceclean/engine.py:64`「统一编码（本仓铁律：
禁止写死 utf-8/mbcs）」；读侧的注释还写着「按 ANSI 解码」—— **声称与实现不一致**。
这正是 ISS-108 那次「把判据收成一份」没覆盖到的另一条边。

修法：`core/subproc.py` 新增 `NATIVE_ANSI`（Windows 上是 `mbcs`，跟随进程 ACP），
`_decode_native` 的 ANSI 回退改引用它而不再就地写表达式；nvdrs 读写两侧都走同一个常量
（读写同源 ⇒ 快照-还原自洽）。

### 本批同时**否证**掉的四条（差点被我写成缺陷，如实登记）

| 可疑形状 | 实测做法 | 结论 |
|---|---|---|
| `worker.py` 的 `_LIVE_WORKERS` 强引用挂在**结果信号**上而不是线程结束上，注释却承诺「线程跑完前不被回收」 | 第一版探针在 `finished.emit` 之后人为 `time.sleep(0.5)`，量到「槽触发时 `isRunning=True`」—— 那个 True 是**我的 sleep 造出来的被测特征**；换成真实 `TaskWorker`、target 正常返回的生产形态重测 ⇒ 槽在 `t=0.005s` 触发时 `isRunning=False / isFinished=True`；再把唯一强引用交还 + 反复 `gc.collect()`，也复现不出 `QThread: Destroyed while thread is still running`（PySide 在 `run()` 执行期自己持有 Python 侧引用） | **不是缺陷**，不登账 |
| `hide_console_windows()` 循环里定义函数 ⇒ 经典闭包晚绑定 | `_fn=fn` 是**默认参数**，在 `def` 求值期绑定 ⇒ 五个包装各自对自己的函数；这是该陷阱的正确写法而不是漏改 | 不动 |
| `kwargs.setdefault("creationflags", ...)` 会被调用方显式值顶掉 ⇒ 弹窗回来 | 全仓产品代码 `.py` 里 `creationflags` 出现 **0 处**（只有 `tests/verify_subproc.py` 故意传 `0` 来验这条行为） | 路径不可达，不加防御 |
| `_native_search` 的 `encode` 恒 UTF-8，与读侧的「UTF-8 优先、ANSI 回退」不对称 ⇒ 给子进程喂中文会错 | 全仓产品代码零处给 `subprocess` 传 `input=` | 不可达，不动 |

顺带把 `handoff/`（v1.2.82 那份诊断交接包）从仓库里挪到 `<workspace>\烬工具箱\handoff-v1.2.82-20261010\`：
它对应的是两个版本前的快照，留在工作树里只会让 `BUILD_INFO.dirty` 永远为真、
分不清「源码有未提交改动」和「只有一个导出目录」。桌面那份压缩包未动。

## 2. 验证方式与结果

| 判据 | 命令 | 结果 |
|---|---|---|
| 新回归 | `"$PY" -m unittest tests.test_ansi_encoding_single_source` | **10/10 OK**，四层齐（唯一性 / 行为 / 落点 / 门禁自证） |
| 唯一性射程 | 同上 `[den]` 行 | 扫 **227 个产品 `.py`**，ANSI 字面量命中 **0 处**、口径本体之外 **0 处** |
| 行为（机器相对） | 同上 | 本机 `GetACP=936`、`codecs.lookup("cp936").name=gbk`，`mbcs` 与它对 6 条语料**逐字节相同 6/6**；语料含越界字符（emoji）以覆盖 `errors=replace` 那条支 |
| 全套 | `"$PY" tests/run_all.py --quick` | 本笔交付前最后一次：**rc=0，单元测试 PASS（`Ran 1259 tests / OK (skipped=1)`）+ verify 脚本全 PASS**。但同一套在本轮**先后扫红过两次**（七次里 5 绿 2 红），红点固定在 `tests/test_exit_chain.py` 的 rc=3221226505（0xC0000409，而该文件自身末行 `OK`）—— 这是一条**已存在**的 flake，本笔没有改它、也没有为了让套件好看把它算成通过（详见下面的「全套绿否」小节） |
| 契约棘轮 | `"$PY" tests/verify_result_contract.py` | R1 0 / R2 394 / R2b 468 / R3 109 **全等于基线** |
| 台账一致性 | `"$PY" tests/verify_ledger_consistency.py` | 26/26（台账 151 项 = P0×9 / P1×43 / P2×99，fixed 145 / wontfix 3 / open 3） |
| 分层 | `"$PY" tests/verify_layering.py` | 现测 6 / 基线 6（新增的 `modules → core.subproc` 是允许方向） |
| 测试隔离 | `"$PY" tests/verify_tests_isolated.py` | 逐文件 55 条全 PASS，`SUMMARY pass=56 fail=0`（新测试文件被现场枚举自动纳入） |
| 反证 | 独立脚本，`PYTHONDONTWRITEBYTECODE=1`，跑完按 SHA256 逐字节还原 | **5 变异 5 抓，且各由对应的那颗牙抓到**（见下） |

反证明细（每一档只该红它该红的那条）：

| 变异 | 红在哪 |
|---|---|
| M1 读侧退回 `.decode("gbk")` | 唯一性 1 条 |
| M2 写侧退回 `.encode("gbk", ...)` | 唯一性 1 条 |
| M3 口径本体退回就地抄 `enc = "mbcs" if ...` | **只**红「口径在且只在那一处」—— 形状判据看不见它（`mbcs` 合法地住在那份文件里），是那条 AST 断言把它抓住的 |
| M4 写侧改 `.encode("utf-8", ...)`（形状上完全合规） | **只**红 3 条行为往返 ⇒ 证明落点判据量的是载荷不是形状 |
| M5 把解析器弄瞎（位置参数不再看） | 红在正对照「合成源码里写死 gbk 必须被抓」 |

M5 不是设计出来的对照，是我第一版**真把它写错了**：`bytes.decode` / `str.encode` 的编码是
`args[0]`（被解的字节在接收方、不在参数里），我却按「`args[0]` 是数据」从 `args[1:]` 起扫 ⇒
唯一性判据恒绿、`_decode_native` 的 AST 断言恒红。正对照当场把这两条一起抓出来 ——
本仓那条「新判据第一次不红，先怀疑它是空的」又一次兑现，只是这次是**反方向**。

### 全套到底绿没有（如实）

没有全绿，而且红点不在我改的东西上：`verify_tests_isolated` 顺序扫 55 个测试文件时，
`tests/test_exit_chain.py` 的子进程以 **rc=3221226505（0xC0000409，STATUS_FAIL_FAST_EXCEPTION）**
中止，而它自己打印的末行是 `OK`。做法与结论：

- 单独复跑该文件 **8 次全 rc=0** —— 5 次用 `-m unittest tests.test_exit_chain`，
  3 次**完全照门禁的方式** `python tests/test_exit_chain.py`（这两条 harness 不一样，
  所以都量了；只按 `-m unittest` 复跑不足以排除"门禁的调用方式触发的"）。
- A/B：把本笔新增的 `test_ansi_encoding_single_source.py` 临时移出仓库，隔离闸扫 2 次都绿（54 个文件）；
  放回后本轮共 7 次全套/隔离闸扫描是 **5 绿 2 红**（两次红都落在同一个文件上）。5/2 对 0/2
  在这个样本量上什么都证明不了 ⇒ **只能说"不能归因于本笔"，不能说"与本笔无关"**。
- 记账面：这条此前只以「已知 flaky」的身份活在 **ISS-130** 的单元格里面，而那句话写的依据
  「转接清单 §4.5 明确记过」在本仓 `docs/` 里**引不到**（`verify_ledger_consistency` 只核 `ISS-xxx`
  编号，文档小节引用不在射程内）。⇒ 补登 **ISS-151（open）**：只登记形状、复现口径与两条出路，
  不编根因；不抬基线、不改门禁口径把它算成通过。

## 3. 交付形态与指纹

双形态已重建部署：`tools/build.py --both --selftest` **rc=0**，两形态自检都是
`[SELFTEST] built=14 failed=0 failed_pages=[]`；快捷方式 Description
`烬工具箱 v1.2.85 · …` → `烬工具箱 v1.2.86 · …`，其余四项逐字未变；
旧目录自动改名 `dist/烬工具箱_old_20261012_122202` 作回滚点；`%TEMP%` 的构建临时目录清掉 4 份、释放 0.16 GB。

- **构建元信息**：两份 `dist/BUILD_INFO-*.json` 都是 `git_head = c95a9d1`
  （含本笔全部源码、测试与文档的提交）。`dirty=true` 的成因**本轮只剩一条**：
  构建自身改写 `SHA256SUMS.txt`。这是实测出来的 —— 构建后 `git status --porcelain`
  只有 ` M SHA256SUMS.txt` 一行；此前那个「未入库的 `handoff/`」成因已随本笔把它移出仓库而消失
  （移到 `<workspace>\烬工具箱\handoff-v1.2.82-20261010\`）。也就是说本笔之后 `dirty` 至少不再被导出目录污染，
  但它仍然**分不清**「源码有未提交改动」和「构建自己写了 SHA 文件」—— 这条限制继续挂在待办里，不假装解决。
- **字节码核对（不只看叙述）**：两条产物路径 × 两个模块都从 PYZ 取 code 对象递归 `co_names`/`co_consts`：

  | 形态 | 模块 | `NATIVE_ANSI` 在 `co_names` | `gbk` 常量 |
  |---|---|---|---|
  | onefile | `core.subproc` | 是（另有 `mbcs` 常量 = 口径本体） | 字面量 0；**含** "gbk" 字样的常量 1 个 = `_decode_native` 的 docstring 散文 |
  | onefile | `nvdrs._session` | 是 | 0 |
  | onedir | `core.subproc` | 是 | 同上 |
  | onedir | `nvdrs._session` | 是 | 0 |

  同时用与判据同一个 AST 口径复核源码：`_session.py` 里 `encode`/`decode` 的字面量参数 = `[]`。
  两个数分开报是故意的 —— 「字面量 0」与「文档里提到过 gbk」是两回事，合成一个数就会自欺。
- **ISS-143 未回退**：两条产物路径 × 三种启动方式共 6 条全部 rc=0；onedir 1.9~2.1 s、onefile 3.0~3.1 s。
  其中「继承 stdio」那条正是 v1.2.83 修前会挂 20~25 s 不退的形状，现在 1.9~3.0 s 就退，
  且 `redirect`/`detached` 两种都打出 `[SELFTEST] built=14 failed=0 failed_pages=[]`。
- **体积**：onefile `dist/烬工具箱.exe` 34,824,584 B；onedir 的 `烬工具箱.exe` 3,447,826 B、
  整目录 84,427,872 B，对比上一版回滚目录的 84,427,869 B ⇒ **+3 字节**
  （本笔只动一个常量与两处调用参数，没引新依赖，体积对得上这个改动量）。
- **指纹**：`SHA256SUMS.txt` 头部 `# 版本: v1.2.86`，两条 SHA 现场复算 **MATCH**。
  解析用 `^([0-9a-f]{64})\s+(\S+)` —— 第一版按 `split()` 取前两段直接 `ValueError`，
  因为每行尾还挂着 `# onefile, 34824584 bytes` 备注；又是「探针先错，读数才会错」。

## 4. 未覆盖与后续项

- **ISS-151（本轮补登，open）**：`test_exit_chain.py` 在满套件顺序扫描里 fast-fail。
  两条出路都要人拍板，前置条件已写在该行里；本笔既没查根因（复现率不支持稳定观察），
  也没给门禁加"末行 OK + rc=fastfail 算已知 flake"的豁免口径 —— 那是**豁免桶**，
  要加就得同时带反向锁，而且按本仓"信字节不信叙述"的口径，进程崩了本身就该算失败。

- **只统一了码页，没动结构判读**：`_setting_to_dict` 仍把 `_WSTRING` 强制折成 `_STRING`
  （那条「字符串值落在 `binaryCurrentValue` 原始字节区」是注释里的本机实测布局限制）。
  若哪天驱动真的按 UTF-16 存，读侧仍然会解错 —— 本次不碰，因为它需要另一台/另一版驱动的实测，
  而现在没有那份材料。
- 唯一性判据能被抓的绕过方式：把 `"gbk"` 塞进单元素元组再 `decode(enc)`。已写在台账行里，
  按「记着但不再加机制」处理。
- `core/` 其余仍未逐行：`result.py` / `paths.py` / `fsutil.py` / `cpu_topology.py` /
  `registry.py` / `framework/*`。
- 台账的「进包状态」仍无判据（ISS-145 遗留）；`dirty` 仍无法区分源码改动与构建自身改写的
  `SHA256SUMS.txt`。

## 5. 回滚

`git revert` 本笔与源码笔 `7d464ee` 可回到 v1.2.85 的代码状态；`dist/烬工具箱_old_<时间戳>` 是上一版目录。
