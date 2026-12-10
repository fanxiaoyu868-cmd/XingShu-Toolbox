---
feature: f3-closeout-and-ab-score
status: delivered
updated: 2026-09-27
branch: master
commits: 9e053c7..536759e
---

# F3 收口 + 优化评分

## Report
**What was built** — F3 能力索引收口：`scenes` 三档、`diagnose` 推荐 key、`scheduler` 执行路径均对齐 `scene_capability_ids` / `network.master_optimize`；对外 API 不变，game_mode 三步文案逐字不动。新增 `modules/dashboard/ab_score.py`：`score_compare` 给出 better/worse/flat/insufficient，`suggest_undo` 给出保持/回切建议；A/B 结果追加结论行。

**Verification** — unittest **294/294**；`verify_head_clean` 双 PASS；`tools/build.py --both --selftest` 双形态 `built=11 failed=0`；v1.2.54 交付。

**Journey log** — 场景编排测试必须 mock 全部原子（含 `services.apply_group`）否则真改系统；GPU 维只贡献 0/+1 保证「延迟更好不能判 worse」；`Capability` 为 frozen dataclass，测试 mock 用 `capability.get`。

## [S1] Problem
1. F3 能力索引只接管 `oneclick.game_mode`；`scenes` / `diagnose` / `scheduler` 仍各自写死步骤与原子调用，改一处漏一处（与 game_mode 历史重复同型）。
2. effect-verify A/B 只给出 raw delta 文案，用户无法快速判断「变好了还是变差了」，也无撤销建议。

## [S2] Design
### F3 收口
- `modules/capabilities.py`：为 **电竞/会议/静音** 三档注册能力 id（如 `scene.esports.*`），或导出 `scene_capability_ids(key)`；步骤表统一经 `core.framework.capability.steps_for()`。
- `scenes.engine.apply_scene`：内部改用 `steps_for(scene_capability_ids(key))`；对外 `apply_scene`/`restore_scene`/`list_scenes` 签名与返回 `{"ok","msg","steps"}` **不变**。
- `diagnose.apply_recommendation` / `scheduler` 执行体：优先引用 capability id；无能力项时仍可调用原子（诊断里的 `net_optimize` 等），但文案/审计与 F3 label 对齐。
- 禁止在 `core.framework.capability` 顶层 import `modules.*`（既有分层约束）。

### 优化评分
- `modules/dashboard/effect_ab.py` 或新 `modules/dashboard/ab_score.py`：
  - `score_compare(before, after, weights=None) -> {verdict, score, details[]}`  
    verdict ∈ `better|worse|flat|insufficient`。
  - 启发式（只读，不做硬件基准假象）：
    - 延迟：after < before-2ms → better 贡献 +；after > before+2ms → worse −
    - 可用内存：after > before+50MB → +；after < before-50MB → −
    - GPU util：若 before 高 after 低且延迟未恶化 → +（负载下降）；两者接近 → 0
    - 任一指标缺失 → 该维不计入；全部缺失 → `insufficient`
  - `suggest_undo(verdict, scene_key=None) -> str`：worse 时建议「一键恢复 / 场景还原」。
- UI：A/B 结果标签追加 verdict 行（如 `结论：更好（+2）· 建议：保持`）。
- 单测：score_compare 表驱动；缺失指标；不倒挂（延迟更好不能判 worse）。

## [S3] Out of Scope
- FPS / 帧时间 overlay
- 硬件微基准（烧机）
- AMD/Intel 驱动写入
- 改动 F2 事务语义
- 新导航页（11 页约束保持）

## Tasks
- [x] T1: capabilities 补 scene 三档 id + steps_for — acceptance: scene 步骤标题与现引擎一致，game_mode 回归不变（covers: S2）
- [x] T2: scenes/diagnose/scheduler 改为引用 capability — acceptance: 公开 API 不变；单测覆盖三档（covers: S2; depends: T1）
- [x] T3: score_compare + suggest_undo — acceptance: 表驱动单测（covers: S2）
- [x] T4: Dashboard A/B 展示 verdict — acceptance: UI 文案含结论与建议（covers: S2; depends: T3）
- [x] T5: 全量单测 + 文档一句 + bump 重建 — acceptance: unittest 全绿；TestDocConsistency 过（covers: S2）
