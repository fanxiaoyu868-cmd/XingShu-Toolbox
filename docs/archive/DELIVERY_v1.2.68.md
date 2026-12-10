# 交付说明 v1.2.68（2026-10-02）

> 单主题版：ISS-057（ISS-056 同族在其余环境变量上的残留）收口，**台账回到 0 open**。
> 上一版见 `DELIVERY_v1.2.67.md`。

## 1. 修的是什么

v1.2.66 收口了 `LOCALAPPDATA`，但同一族写法还有四个变量：`APPDATA` / `TEMP` /
`ProgramData` / `SYSTEMROOT`。它们在变量缺失时同样拼出相对路径。

本族里最疼的一处不是显示、也不是删除，而是**配置存到哪**：

```python
base = os.environ.get("APPDATA") or os.path.expanduser("~")   # 旧
```

`APPDATA` 缺失时配置落到 `~/JinToolbox`，而正常位置是 `%APPDATA%\JinToolbox` ——
两个不同目录。用户看到的现象是"我的设置凭空全丢了"，而程序没报错。

排查中还发现一个实物：`%USERPROFILE%\JinToolbox\config.json`，时间戳 **19:41:20**，
正是我启动 v1.2.66 产物做验收时按这个缺陷写出来的（和已清理的散落日志同一时刻）。
它是真实配置的严格子集（22 键、无任何独有键），已删除。

## 2. 改了什么

```
core/paths.py                 + env_dir(name)：环境变量(须绝对) → 家目录推出
                              → 系统目录字面量 → 临时目录，每档都保证绝对
core/config.py                _config_path 改走 env_dir("APPDATA")
modules/feedback/panel.py     展示给用户的配置目录路径
modules/tweaks/startup.py     启动文件夹枚举（原先相对路径被 is_dir 挡掉 ⇒ 静默空列表）
tests/verify_user_data_absolute.py  静态半边扩到整族变量 + allowlist 机制
tests/test_paths.py           + TestEnvDir 5 项
```

### 迁移范围按危害实测定，不是一刀切

**刻意不改**两处：`cleanup/scanner.py` 的 `user_temp`、`tweaks/cleanup.py` 的 TEMP/roaming。
它们后面跟着 `if temp and os.path.isabs(temp)` 与 `[t for t in targets if t.get("path")]`
守卫，取不到就**跳过该清理目标**——这是删除类功能的正确姿势（宁可不清理，也不能拿
CWD 当临时目录清）。换成 `env_dir` 反而会**扩大删除范围**，所以进 allowlist 而不是统一改掉。
门禁同时要求 allowlist 项**本轮必须仍然命中**：写了不生效等于免罪符。

### 只认「空串兜底」这一种形状

`r"C:\ProgramData"` 这类绝对字面量默认值、以及 `or expanduser("~")` 都是合法写法，
不该被拦。阳性对照因此专门加了一条"合法形状不得误报"——否则门禁会逼人写更丑的绕过。

## 3. 验证记录（2026-10-02 实跑）

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 433 tests ... OK (skipped=1)`；verify 全 PASS |
| `verify_user_data_absolute` | 6/6：静态 0 违规、allowlist 2 项均仍成立、阳性对照 5 条（覆盖四个变量）、合法形状不误报、删 `LOCALAPPDATA` 后 import 全仓 167 模块、常量全绝对 |
| `TestEnvDir` | 5 项：四档全缺失仍绝对 / APPDATA 不落到家目录 / ProgramData 走字面量 / 空串视为缺失 / `_config_path` 必须走 env_dir |
| 走查 | 14/14 页、0 未接线按钮 |
| 台账 | 59 项 = fixed 57 / wontfix 2 / **open 0** |

**第三次踩同一个坑，如实记**：`_config_path` 那条回归最初用子串断言
`assertNotIn('os.environ.get("APPDATA")', src)`，结果被**我自己的注释**打红——
注释里合法地写着旧写法用来解释为什么改。改用 AST 判"函数体里有没有 `os.environ.get` 调用"。
这与 ISS-058 的反洗钱回归、P0-4 的门禁是同一课：**判代码就用 AST，别拿子串猜语义，
尤其别打在散文上**。

**一处副作用披露**：本轮 `run_all --all` 之后，真实
`%APPDATA%\JinToolbox\config.json` 从 24 键变 25 键（新增 `advanced_defender=False`）。
来源是 verify 脚本按设计使用真实 APPDATA（ISS-039/052 那条线），写入的是新功能的默认键，
无破坏；但"跑测试会动用户配置"这件事本身仍是已知边界，不粉饰。

## 4. 已知限制

- 计划 P1 里剩下的 **契约收口**（`Result` dataclass + `TweakDef` 运行时校验 + AST 棘轮）
  尚未做，是下一轮的主线。
- §11B AMD 驱动写入、§12B Defender 真实暂停/恢复：仍是 **blocked**（外部硬件/杀软缺失）。
- 存量 allowlist 债务：`adapter_opt` / `qos_policy` 的 `ERR:` 前缀协议（同族，改造要
  把 8 个返回点换成结构化结论，单独一轮做）。
- `dist/` 下累计 6 个 `*_old_*` 旧产物目录未清（等用户点头）。
- **派工任务 G 已不可能送达**：Maintainer 于 2026-10-02 深夜被卸载（见本机记忆台账）。
  该单的内容（把剩余验收节在交付版上过一遍）要么由我承接，要么改派现役 agent；
  工单文件 `docs/DISPATCH_20261002.md` 保留作审计，但不再当作"已派出"。
  任务 F（Maintainer 复核 ISS-056）当时也未送达——它那一度因 `%TEMP%` 会话目录被删而报
  ENOENT，是否已恢复未核。
