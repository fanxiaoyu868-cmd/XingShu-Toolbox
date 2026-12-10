# 交付说明 v1.2.59（2026-09-29）

> 收敛版：一次做完 `DELIVERY_v1.2.56.md` §6 留下的三项工程债——**F3/TweakDef 双轨收敛**、
> **交付说明门禁**、**只读快照层**。结构与功能地图见 `DELIVERY_v1.2.56.md` §2/§3，
> 双轨与探针的来龙去脉见其 §5.5 / §6.4 / §6.5——本文件不复述。

## 1. 改了什么

```
core/tweak_panel.py            T110 + TweakCard._cap_exec()：apply/restore 优先取 F3 能力
                               tweak:<id> 的 cap.run / cap.undo；未注册/导入失败/无 undo
                               返回 None，由调用方回退 TweakDef.apply/restore（旧路径）
                               * 只解析、不执行——成败判定与备份语义仍归 TweakDef，对外不变
tools/build.py                 T111 + current_version() / verify_delivery_doc()：
                               部署出口校验 docs/DELIVERY_v<ver>.md 存在，缺失即 SystemExit
                               （非 0）——把「忘了写交付说明」变成结构性不可能
                               * SAFE：只读文件存在性，零系统写
modules/health/engine.py       T112 + snapshot_readonly()（别名 read_probes）：
                               ping / 可用内存 / GPU / CPU 各采一次的只读快照
modules/dashboard/effect_ab.py  capture_snapshot 改走 health.read_probes
modules/diagnose/engine.py     探针改走同一快照层
tests/test_unit.py             + 回归（T110 能力优先/回退、T111 门禁、T112 快照）
```

三个刻意的设计选择：

* **回退不是降级，是兼容**：`_cap_exec` 失败一律 `None` 并落到 `TweakDef`，所以未注册能力的
  旧卡片行为逐字不变；能力解析成功后**只换执行体**，`run_task` / `verdict_text` / 备份
  消费顺序全部不动。
* **门禁装在构建出口而不是文档流程里**：`verify_delivery_doc` 挂在 `record_sha()` 之前——
  缺交付说明就**不部署、不记 SHA**，而不是构建完了再提醒。本次交付顺序因此是
  「先写本文件，再构建」。
* **快照层只读、单项失败不假 0**：`snapshot_readonly()` 的失败字段为 `None` 并写入
  `errors`，`ok=True` 仅表示至少一项有效——避免 ab_score 与 diagnose 因两套读法
  给出不一致的瓶颈判定。

## 2. 验证记录（2026-09-29 实跑）

| 检查 | 结果 |
|---|---|
| 单元测试 | `tests/run_all.py` → `Ran 365 tests ... OK` |
| T110 回归 | 能力已注册时走 `cap.run`/`cap.undo`；未注册回退 `TweakDef.apply/restore`；对外语义不变 |
| T111 回归 | 缺 `DELIVERY_v<ver>.md` 时 `verify_delivery_doc` 抛 `SystemExit`；存在则返回路径 |
| T112 回归 | `read_probes` 各采一次、单项失败为 `None` 不假 0、`errors` 记因 |
| 双形态自检 | `tools/build.py --both --selftest` → 两形态均 `built=14 failed=0`，RC=0 |
| 交付说明门禁 | 构建出口打印 `✓ 交付说明存在：docs/DELIVERY_v1.2.59.md` |
| 双形态产物 | 见 `SHA256SUMS.txt`（本文件不抄 SHA） |

## 3. 已知限制

1. **开机自启未装**：`tools/apply_drs_now.py --install-autostart` 会写入用户「启动」文件夹，
   属系统行为变更，**等用户拍板**——工具不会自行安装。
2. **DRS 第三方写入仍被拒**（外部限制，**已决定不再投入**）：`NvAPI_DRS_SaveSettings` 恒
   返回 -175，K 模型/Dun极意写入成功但不落盘。判定只认「新会话读回」/ `saved` 字段；
   规避入口是 `tools/apply_drs_now.py` 抢重启后的可写窗口。见 `STATUS.md` §6.1。
3. **AMD 饱和度依赖用户自备桥**：`amd_color_bridge.dll` 仓库不内置；没有该 DLL 时
   `modules/color` 的 AMD 子功能显示「不可用」——设计选择，不是 bug，但用户预期需管理。
4. **`revkit` 发布口径已定（T117）**：保留为**自用与可回滚研究**工具，不作为对外主打
   能力；**禁止用于未授权软件逆向**。工程实现合规（不内置他人二进制、不原地覆盖）。
   页面顶部已加 Disclaimer；config `revkit_enabled` 默认 True（不影响使用）。
5. **实机点检未做**：高风险路径的人工验收入口是 `docs/ACCEPTANCE_v1.2.50.md`（含
   ISS-015 九类抽验），**须用户在可回滚环境执行**；AI 勿未经授权跑 `--live`。本版
   为收敛重构，无新系统写路径，但双轨收敛后的 apply/restore 仍建议实机抽验一遍。
