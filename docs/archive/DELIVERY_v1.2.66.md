# 交付说明 v1.2.66（2026-10-02）

> 单主题版：用户数据目录收口——回滚快照差点被静默写到进程的工作目录。
> 结构见 `DELIVERY_v1.2.56.md` §2/§3，上一版见 `DELIVERY_v1.2.65.md`。

## 1. 修的是什么

v1.2.65 交付后我实地打开产物验收（正是为了看 ISS-055 那两行文案能不能显示）。
这个进程的环境里没有 `LOCALAPPDATA`，于是它把日志写到了：

```
%USERPROFILE%\烬工具箱\logs\jin.log        ← 家目录，不是 %LOCALAPPDATA%\烬工具箱
```

看似的表现只是"日志位置不对"。真正的根因在全仓 **34 处**这个写法：

```python
os.path.join(os.environ.get("LOCALAPPDATA", "") or "", "烬工具箱")
```

环境变量取不到时它**不报错**，而是拼出一个**相对路径** `烬工具箱\xxx.json`，
文件于是落到进程的当前工作目录。`core/log.py` 恰好有 `Path.home()` 兜底，所以我们只看到
日志跑偏；其余 33 处兜底是空字符串，它们的行为取决于启动时的 CWD 是什么。

**为什么这是 P1 而不是洁癖**：这个目录下放的是——

| 文件 | 谁写的 | 丢了会怎样 |
|---|---|---|
| `color_original.json` | 色彩页首次应用前的 Gamma 曲线 | 「恢复原始色彩」找不到原值，屏幕曲线回不去 |
| `services_backup.json` | 服务优化的原始启动类型 | 服务被改后无备份可还原 |
| `network_opt_backup.json` | HKLM 网络栈写入前的原值 | 自定义 TCP 参数永久丢失 |
| `vbs_backup.json` / `adapter_opt_backup.json` | VBS、网卡优化原值 | 同上 |
| `drs_snapshots\` | NVIDIA DRS  profile 快照 | 驱动设置无法回滚 |
| `change_audit.jsonl` | 变更审计时间线 | 设置页「变更审计」空白 |

写入落在 A 目录、恢复时按另一条路径去找 ⇒ 找不到 ⇒ 用户失去唯一一条还原路径，
而界面照样显示「已备份」。这正是 ISS-047/048/049 那一族（**拿不到原值却继续改系统**）的
第三种表现，只是这次是"原值存到了找不到的地方"。

双击桌面快捷方式不会触发（交互式登录会注入 `LOCALAPPDATA`）；服务、计划任务、
被别的进程带起都可能没有 ⇒ 属于「今天没事、换一种启动方式就出事」。

## 2. 改了什么

```
core/paths.py                   新增：唯一取值入口
  local_appdata()               兜底链 LOCALAPPDATA → %USERPROFILE%\AppData\Local
                                → %HOMEDRIVE%%HOMEPATH% → Path.home() → 临时目录
                                每一档都要求 os.path.isabs，绝不返回相对路径
  app_data_dir() / app_data_path(*parts)
  fallback_reason()             只记**最近一次**解析，不累加
27 个文件                        34 处取值点收口（脚本按括号配对重写）
core/log.py                     改用 local_appdata()
modules/gpu/nprofile.py         第三方候选路径同样收口（它读 LOCALAPPDATA\Programs）
modules/network/hypomux.py      原 `or expanduser("~")` 兜底统一到同一目录
modules/peripheral/engine.py    同上
modules/power/lock.py           Path 形式收口
modules/tweaks/cleanup.py       Path 形式收口
tests/test_paths.py             新增 6 项
tests/verify_user_data_absolute.py  新增门禁（入 SAFE）
tests/verify_log.py             修脚手架：按路径加载时模块名必须是完整点号名
```

**`fallback_reason()` 为什么不累加**：`local_appdata()` 会在 30 多个模块 import 期各调一次，
累加的话只要历史上落过一次，`fallback_reason()` 就永远非空——那又是一类
"比事实更强的结论"。同一进程内环境变量不会变，所以最近一次即当前事实。
（这不是设想：我自己的第一条测试就是这么抓红的。）

## 3. 验证记录（2026-10-02 实跑）

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 411 tests ... OK (skipped=1)`；verify 脚本全 PASS（含新门禁） |
| 新门禁 5 道 | 静态扫描 0 违规；**阳性对照**旧写法被抓 2 条；新写法不误报；子进程删掉 `LOCALAPPDATA` 后 import 全仓 **167/167** 模块；所有 `*_PATH`/`*_DIR`/`*_FILE` 常量绝对且不在 `cwd` 之下 |
| **反证** | 往 `color/engine.py` 加回一行旧写法 ⇒ **静态与动态两半同时红**（`SUMMARY pass=3 fail=2`），撤掉后归零。两半都有牙 |
| `tests/test_paths.py` | 6 项：正常取值 / 空串视为缺失 / 相对值被拒 / `USERPROFILE` 兜底 / 全缺失且 `Path.home()` 抛错时仍绝对 / 快照路径常量抽查 |
| 真实用户目录 | `verify_tests_isolated` PASS（单测前后逐字节不变）；我这次启动产物造成的 `%USERPROFILE%\烬工具箱\`（3 行日志）已删除 |
| 走查 | 14/14 页、0 未接线按钮 |
| 双形态产物 | 本版重建并部署，指纹见 `SHA256SUMS.txt`，快捷方式版本号自动同步 |

**两条方法论收获**（都记进了门禁注释与 AGENTS §9）：

1. `modules/` 没有 `__init__.py`（命名空间包），`pkgutil.walk_packages` 会**整棵跳过**它。
   我第一版冒烟脚本因此只覆盖 **27/167** 个模块却打印「全通过」——
   那种绿灯比红灯更危险。改成按文件枚举后才有证明力。
2. `verify_log.py` 用 `spec_from_file_location("jinlog", ...)` 按路径加载 `core/log.py`。
   log.py 一旦有相对导入就 `ImportError: attempted relative import with no known parent package`。
   脚手架必须用完整点号名。**这是被本次改动暴露出来的既有脆弱点，不是本次引入的**。

## 4. 仍未验证 / 已知限制

- **ADL 驱动写入本身**依然一次都没跑通过（需要一台 AMD 显卡的机器 + 人眼），从 v1.2.64 起未变。
- 门禁的静态半边只认 `os.environ.get("LOCALAPPDATA"` 与带 `"烬工具箱"` 的 `os.path.join` 两种形状。
  将来若有人用 `pathlib.Path(os.getenv("LOCALAPPDATA"))` 之类新写法绕开，静态扫描会漏，
  但**动态半边仍会红**（它看的是最终常量是否绝对、是否落在 `cwd` 之下）——这是故意留的双保险。
- 本版把 `hypomux` / `peripheral` 两处原本 `or expanduser("~")` 的兜底统一到了
  `%USERPROFILE%\AppData\Local`。正常机器上（`LOCALAPPDATA` 存在）两者路径本来就一致，
  所以**不影响任何现存数据**；只有在异常环境里才会落到不同地方，而那正是本次要修的场景。

## 5. 验收勾选表首次签字（同日追加）

`docs/ACCEPTANCE_v1.2.50.md` 底部那张「交付勾选」表从 v1.2.49 建表起 **11 行全空**——
一次没人签过。本轮把里面**本来就有引擎级判据、只是没人把它变成可复跑检查**的三行收掉：

新增 `tests/verify_acceptance_readonly.py`（8 项，已入 SAFE 组）覆盖 §9 SMART / §10 revkit 声明 /
§11A 桥校验，勾选表相应三行标 **PASS**，其余八行标 **SKIP 并写明为什么**（含一条硬事实：
§8 多卡监控在本机**做不出鉴别力**——RTX 4060 Laptop 枚举出 4 个 DISPLAY 但是同一张卡，
硬点一遍只会得到一个假 PASS）。

**反证**：把 `revkit/panel.py::DISCLAIMER` 里的「禁止用于未授权软件逆向」半句删掉 ⇒
§10 立即红；已逐字节还原（`git diff` 空）。

边界写在表下面了：这三行验的是引擎判据，**不等于有人在交付版 GUI 上逐键点过**；
§11A 的显示部分确实在交付版窗口里实机确认过（19:41 与 20:01 两次启动）。

## 6. 派工（本轮同时下发，尚未送达）

`docs/DISPATCH_20261002.md`：任务 F 给 Maintainer（独立复核 ISS-056 的 27 文件迁移，
重点是 `hypomux` / `peripheral` 两处兜底统一会不会让旧位置的备份"看起来消失"）、
任务 G 给 Maintainer（把剩余验收节在交付版上过一遍）。

**如实登记**：两张单**都还没送达**。写这份工单时 Maintainer 正在跑用户另派的
tREFI/PawnIO 研究且在流式输出（此时往它窗口里灌文本会被丢，见 2026-09-24 的教训），
Maintainer 的窗口不存在。工单正文在仓库里，等对方空闲时再真投递。

## 7. 遗留决定

- `revkit` 要不要变成真开关（等用户拍板）。
- `amd_color_bridge.dll` 分发渠道（维持"不入库、运行时可选加载"）。
- `dist/` 下累计 5 个 `*_old_*` 上一版目录未清（可回滚副本，删除属破坏性动作，等用户点头）。


