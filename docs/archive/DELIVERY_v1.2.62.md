# 交付说明 v1.2.62（2026-10-01）

> 单主题版：**把一枚僵尸配置键彻底清干净**，顺带修掉清理过程中暴露的测试副作用。
> 结构见 `DELIVERY_v1.2.56.md` §2/§3。

## 1. "彻底"分三层，前两版只做到了第一层

| 层 | 状态 |
|---|---|
| 源码默认值里删掉 `revkit_enabled` | v1.2.61（ISS-050）做了 |
| **用户磁盘上已落盘的僵尸键** | v1.2.61 **没做到** —— `get_config()` 是 `defaults.update(磁盘数据)`，磁盘多出来的键永久存活；实测本机 `%APPDATA%\JinToolbox\config.json` 里它还在 ⇒ 本版加 `_REMOVED_KEYS` 机制，加载时剪除并回写（ISS-051） |
| **清理动作本身不该有副作用** | 加机制时撞出来：verify 子进程跑在真实 `APPDATA` 下，"跑一遍测试套件"会改写玩家配置文件 ⇒ 加 `CHUDONG_NO_CONFIG_FLUSH` 环境闸（ISS-052） |

`revkit` 的发布口径**没有**因此改变：它仍由 `modules/revkit/panel.py::DISCLAIMER` 页内文案承载，
只是不再有那枚"看起来能开关、实际无读取点"的配置键。

## 2. 改了什么

```
core/config.py            + _REMOVED_KEYS{键: 废弃版本与原因}、_prune_removed()、_write_config()
                          + get_config() 剪除后按需回写一次；CHUDONG_NO_CONFIG_FLUSH 时只剪内存
                          * set_config() 改用抽出来的 _write_config（原子写不再有两份实现）
tests/_env_guard.py       + 置 CHUDONG_NO_CONFIG_FLUSH=1（沙箱之外的第二道闸）
tests/run_all.py          * _verify_env() 对子进程显式置该闸
tests/test_unit.py        + TestRemovedConfigKeys 7 项
docs/ACCEPTANCE_v1.2.50.md * 第 10 项步骤 ④ 更正（原文写着「config revkit_enabled 默认 True」已是假话）
ISSUES.md                 ISS-051 / ISS-052 两行 + 日志
```

## 3. 验证记录（2026-10-01 实跑）

| 检查 | 结果 |
|---|---|
| `tests/run_all.py --all` | `Ran 376 tests ... OK`；verify 全 PASS |
| 回归 7 项 | 只剪登记键 / 内存与磁盘双双消失且其余键原样 / 无需剪除时不写盘 / 每进程最多回写一次 / 回写抛错仍读得对 / 默认值不得复活该键 / 抑制闸下磁盘字节不变 |
| **反证** | 清空 `_REMOVED_KEYS` ⇒ 7 项里 4 项立即红 |
| **闸的有效性** | 同一份带僵尸键的临时 `APPDATA` 副本：加闸前 `verify_feature_smoke` / `verify_indicator_accent` / `verify_write_paths` / `verify_feedback_walkthrough` 四个都改写了它；加闸后复测 3 个全部未改 |
| 本机真实文件 | 10:06:36 被旧版机制改写过一次；对照备份逐键核对：**只少了 `revkit_enabled`，其余 24 键值一字未变**，备份留为 `config.json.bak-ISS051-20261001100806` |
| 双形态产物 | 本版重建并部署，指纹见 `SHA256SUMS.txt` |

## 4. 边界与遗留

1. 闸由 `run_all._verify_env()` / `_env_guard` 设置。**直接**单跑某个 verify 脚本仍会走生产路径
   写配置——要保隔离就走 `run_all --only <脚本>`。
2. 废弃键的回写发生在**第一次加载配置时**，只回写一次；若磁盘写失败（同步盘占用等）则本次会话
   内存里已剪干净但文件仍残留，下次启动会再试。
3. `DELIVERY_v1.2.59.md` / `v1.2.60.md` 里提到该键的两处**不改写**：那是当时版本的真实状态，
   改历史记录等于伪造。
4. AMD 桥 DLL 渠道、`revkit` 是否要做成**真开关**（需要 F1 导航门控 + 设置页复选框 + 回归）
   仍待用户决定。
