# 交付说明 v1.2.67（2026-10-02）

> 单主题版：**P0 高危正确性债**——规划下一轮时复查出来的两个未登记缺陷，加三道防复发护栏。
> 结构见 `DELIVERY_v1.2.56.md` §2/§3，上一版见 `DELIVERY_v1.2.66.md`。

## 1. 修的是什么

刚交付 v1.2.66 后我去做"下一轮该干什么"的复查，本来是要评估引擎选型和能力缺口，
结果在同一份代码里核出两个**十几轮迭代都没发现**的缺陷。共同点是：都落在
"界面说的比实现强"这一族，但落点比既往任何一处都危险。

### ISS-058：一键恢复能报假成功

`modules/tweaks/restore_all.py` 用中文关键词猜"这次恢复算不算失败"：

```python
_NOOP_HINTS = ("无需恢复", "没有找到", "未找到", "尚未应用", "未安装", "无需还原")
```

"未找到"在关键词表里 ⇒ 一条**含"未找到"的真失败**（例如 `未找到 backup.json` 背后的
`WinError 5`）会被判成"无需恢复"，`failed` 为空，界面报"一键恢复完成"，而系统还改着。

同文件里还有两处更直接的伪造：

| 位置 | 干了什么 |
|---|---|
| `:352-354` | `if _noop(wr): wr = {"ok": True, ...}` —— 字符串匹配**直接生产成功** |
| `:389-392` | 电源计划 / 网络适配器硬编码 `ok: True`，把"我们没记录所以还原不了"渲染成"已处理" |

这条路径是**出问题后的最后一道救命绳**。它的判据却押在"没人改过那句文案"上。

### ISS-059：读不到被说成"你还没优化"

`modules/tweaks/engine.py::reg_state()` 把 HKLM 读失败显示成"系统默认"。
**根因在下一层**：`core/registry.py` 的 `read_value()` 把所有 `OSError` 一律折成 `default`，
所以 `reg_state` 里那个 `except Exception` 是**永远不会触发的死代码**——
权限错误在它返回的那一刻就已经和"值不存在"长得一样了。只改上层文案是化妆。

影响面：75 张 TweakCard 的状态行（实测 `core/tweak_panel.py:87` 是纯文本 QLabel，
**没有颜色分级**，所以用户更难看出不对）。

### 顺带：Defender 护栏（用户拍板「保留但加护栏」）

工具箱能关掉本机实时防护、也能删 Defender 隔离历史。留在包里有真实用途
（排查误报/兼容），但它同时是"工具箱自己让机器失去防护"的来源，不该默认摆在页面上。

## 2. 改了什么

```
modules/tweaks/restore_all.py    noop 升为显式字段（字段优先；缺字段才猜且 logger.warning 点名）
                                 拆掉三处伪造；汇总抽成纯函数 summarize_results()
core/registry.py                 + probe_value()：ok / missing / error 三态，按 winerror 判档
                                 read_value 旧语义一字未改（31 处调用者依赖它）
modules/tweaks/engine.py         reg_state 改走 probe_value；error 给可行动文案
core/config.py                   + advanced_defender（默认 False）
modules/tweaks/system_tools.py   + defender_guard_off()；引擎层拒绝 + 每次执行落审计
modules/tweaks/ui/tab_apptools.py护栏关闭时不构造那组按钮
modules/cleanup/scanner.py       护栏关闭时连 defender_quar 目标都不列
modules/settings/panel.py        开启入口复选框（含 load/save 接线）
tests/test_highrisk.py           + TestRestoreAllNoopField 6 / TestRegStateHonesty 6 / TestDefenderGuard 5
tests/verify_no_string_success.py + 新门禁（入 SAFE）
docs/ACCEPTANCE_v1.2.50.md       + 第 12 节；§1 与 §11B 从 SKIP 改 blocked
```

**`restore_all()` 没有 dry-run、会真改系统**，所以汇总逻辑必须抽成纯函数才测得到——
与 ISS-055 的 `adl_state_text` 是同一个手法。

**Defender 护栏的四处读取**（引擎 / UI / 清理扫描 / 设置页）不是装饰：
`TestDefenderGuard` 里有一条回归专门断言"这个键必须被 ≥3 处读到"，
防止它退化成 ISS-050 那枚"有默认值、无读取点"的撒谎键。
**读不到配置时 fail-closed**——默认放行等于没有护栏。

## 3. 验证记录（2026-10-02 实跑）

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 428 tests ... OK (skipped=1)`；verify 脚本全 PASS（含新门禁） |
| 红先 | 三组用例共 17 项，实现前分别 6 红 / 5 红 1 绿 / 未落地；用例刻意让**字段与消息文本互相矛盾**（旧实现只看文本必然答错） |
| **反证 (a)** | 往 `memory.py` 加一行 `"拒绝" in r["msg"]` ⇒ 新门禁精确报 `memory.py:436 R1` 并翻红；还原归零 |
| **反证 (b)** | 把 `fail-closed` 改成默认放行 ⇒ `配置异常时放行了` 立即红 |
| **反证 (c)** | 把 `5`(ACCESS_DENIED) 错归进 `_MISSING_WINERRORS` ⇒ `missing != error` 立即红 |
| 门禁的阳性对照 | **第一版就抓到 R2 有洞**：`any(h in msg for h in _NOOP_HINTS)` 里关键词常量挂在推导式的 `iter` 上、不在比较操作数里 ⇒ 只看 operands 会漏。**门禁差点在它专为其而生的那段代码上失明** |
| 反洗钱回归用 AST | 判据是"`_noop` 分支里出现 `Assign`"。改用 AST 是因为我**连着三次被自己的字符串断言假红**：注释里合法提到旧写法、列表推导里的 `if` 过滤器、合法的 `noop_count += 1` 计数分支——而"用子串猜语义"正是本次要消灭的那类错误 |
| UI 两条分支 | 离屏实测：`advanced_defender=True` → 86 个按钮（含 2 个 Defender）；`False` → 84 个（按钮消失） |
| 走查 | 14/14 页、0 未接线按钮 |
| 双形态产物 | 本版重建并部署，指纹见 `SHA256SUMS.txt` |

## 4. 一处我自己造成的文档缺陷（如实记）

`v1.2.66` 的更新日志行在 `STATUS.md` 与 `README.md` 两张表里**根本不存在**。
成因：补行脚本的 payload 解析器把"`KEY=` 独占一行、内容写在下一行"的载荷**整行丢掉**，
于是插入的是一个空行；而脚本只断言了**锚点唯一**、没断言**载荷非空**，所以它照样打印了 `[OK]`。

已补回 1.2.66 / 1.2.67 两行，并把断言补成"载荷必须非空且以 `|` 开头"。
教训与"断言要连原因一起钉"、"扫描必须打印分母"同源：
**别只验你要改的那个位置，也要验你塞进去的东西。**

## 5. 仍未验证 / 已知限制

- **§11B AMD 驱动写入**：从 v1.2.64 起未变，需要一台 AMD 显卡机器 + 人眼。本版按用户决定标 **blocked** 而非 SKIP/wontfix。
- **§12B Defender 真实暂停/恢复**：本机 Defender 是**被拆除**的（WinSxS / Program Files / DISM 三处均查不到），不是关闭 ⇒ ⑥⑦ 无处可验。**不得据此写"已验证无杀软误报"**。
- **§1 场景档**：需要 `confirm(danger=True)` 弹窗的人工交互，标 blocked；计划里的无头 CLI 落地后可绕开重验。
- **存量债务 3 条已 allowlist**：`adapter_opt` / `qos_policy` 的 `ERR:` 前缀协议（同族，改造要把 8 个返回点换成结构化结论，单独一轮做）、`restore_all` 的过渡兜底（收敛路径 = 补完 noop 字段后删掉它）。
- **ISS-057 仍 open**（`APPDATA`/`TEMP` 同族残留 5 处，已核实非破坏性），排在 P1-4。

## 6. 下一步（按计划顺序）

P1 契约收口（`Result` + `TweakDef` 运行时校验 + AST 棘轮 + ISS-057）→
P2 交付形态（关 UPX / 补 VERSIONINFO / onedir 转正）→ P3 无头 CLI（吞掉验收表）→
P4 能力扩展（powercfg 导入导出 → pagefile → pnputil 只读先行）→ P5 配置档与回滚报告。

派工任务 F/G 仍未送达（Maintainer 在跑用户另派任务、Maintainer 窗口不存在），
ISS-058/059 已追加进任务 F 的复核范围。
