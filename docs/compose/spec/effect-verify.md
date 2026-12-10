---
feature: effect-verify
status: delivered
updated: 2026-09-15
branch: master
commits: 5dbc3bb^..2535b13
---

# 效果可验证（优化前后 A/B 对比）

## Report

### 交付摘要（2026-09-15，Maintainer）
- **T1** `modules/dashboard/effect_ab.py`：`capture_snapshot` / `save_last_compare` / `load_last_compare` / `format_summary` + 辅助 `build_baseline_payload` / `build_compare_payload`；落盘 `%LOCALAPPDATA%\烬工具箱\effect_ab.json`（`core.jsonstore.save_json_safe` 原子写）。
- **T2** `DashboardPanel` gamesession 卡：`记基线` / `复测对比` 按钮 + `_ab_result` 标签；采样走 `run_task`；`__init__` 异步 `load_last_compare` 回填；`_gs_on_select` 同步回填上次结果；复测成功后 after 顺延为下次基线（连续 A/B）。
- **T3** `_gs_apply_sel.on_done` 在 `apply_profile` 返回 `ok` 后调用 `_ab_auto_baseline_after_apply()`（后台 capture，失败静默忽略）。
- **T4** 单测 `TestEffectAb` 4 项（format_summary 全量/缺项持平、save/load 往返 mock `_DATA_DIR`、损坏文件返回 None）；`unittest discover` **82/82 OK**；源码级无头自检 `QT_QPA_PLATFORM=offscreen CHUDONG_SELFTEST=1 main.py` → **built=11 failed=0** RC=0。

### 审查修复（2026-09-15，Maintainer；已修审查项，status 仍 delivered）
- **C1 Critical**：`_gs_on_select` 此前把裸 `_ab_baseline_snap` 传给 `_ab_fill_from_store`（期望 `load_last_compare` 的 payload）→ 误判「无 before」清空内存基线。修复：选中游戏只经 `_ab_redraw_from_memory` 重绘文案（不改写 baseline_snap/t0）；store 回填只在 `load_last_compare` 的 payload 上走 `_ab_fill_from_store`；核心抽成纯函数 `effect_ab.apply_fill_result(baseline_snap, payload, baseline_t0)`——payload 为 None/非 dict/缺 before 时**不得清空**已有 baseline_snap（单测覆盖）。
- **M1 Major**：`_ab_auto_baseline_after_apply` 不再自带 worker，改走与手动采样同一入口 `_ab_start_capture(kind="baseline", auto=True)`，共享 `_ab_busy` 互斥（双 worker 不再竞写 baseline/store）；自动路径失败静默（不影响 apply 结果展示）。
- **Minor**：`capture_snapshot` 的 GPU 索引改读 `gpu_monitor_index`（与首页 `_gpu_tick` 一致，默认 0）；`format_summary` 浮点 GPU 差值用 `abs(d)<0.5` 判「持平」；删除未用 `typing.Any`；`build_compare_payload(before, after, t0=)` 保留基线时刻 t0（记基线/从 store 载入时记 t0；复测落盘不覆盖；after 顺延后新 t0=本次 t1）。
- **M2 语义说明**：**重启后以 last before/after 对为准**（启动 `load_last_compare` 预填上次对比）；**会话内复测后 after 可顺延为下次基线**（连续 A/B，不改大架构）。
- **验证**：`unittest discover` **86/86 OK**（新增 `apply_fill_result` 无 before 不清基线、payload 回填、t0 保留、GPU 浮点持平 4 项）；py_compile 过；selftest **built=11 failed=0** RC=0。

### 契约落地
```text
modules/dashboard/effect_ab.py
  capture_snapshot() -> {"ok", "ping_ms", "avail_mb", "gpu_util", "msg"}
  save_last_compare(payload: dict) -> bool
  load_last_compare() -> dict | None
  format_summary(before: dict, after: dict) -> str
```

## [S1] Problem
工具箱能改电源/网络/内存/游戏深配置，但用户无法在界面上回答「刚才这轮优化到底有没有用」。缺少可信的前后指标对比，信任停留在「改了」而不是「变好了」。

## [S2] Design
在首页 gamesession 卡片旁增加轻量「效果对比」：

- **指标（固定三项，失败显示 —）**：
  1. 网络延迟 `ping_latency(DEFAULT_HOST).latency_ms`（复用 `modules.dashboard.net_latency`）
  2. 可用物理内存 MB：`GlobalMemoryStatusEx` 的 `ullAvailPhys`（不复用 total GiB，另抽 `snapshot()` 内实现）
  3. GPU 利用率：`modules.gpu.gpu_monitor.query_gpu(0)` 的 util；NVML 失败则 —（绝不假 0）
- **基线**：用户点「记基线」或在 `apply_profile` 成功后自动记一次（异步 `run_task`）。
- **复测**：用户点「复测对比」→ 再采一次 → 展示 delta 文案，例如  
  `延迟 28→22ms（-6）· 可用内存 +180MB · GPU 占用 62%→48%（-14）`
- **持久化**：最近一次对比写入 `%LOCALAPPDATA%\烬工具箱\effect_ab.json`（原子 `jsonstore`）；启动卡片预填上次结果。
- **不改系统**：本功能只读指标 + 本地 JSON；不碰 DRS/电源/网络写路径。
- **UI 位置**：`DashboardPanel` 的 gamesession 卡片底部（`_gs_detail` 上方）增加一行按钮 + 结果标签；不新增导航页（避免 11 页三处对齐负担）。
- **线程**：采样走 `run_task` 后台，禁止 GUI 直跑 ICMP（与 ISS-030 同类约束）。

### 契约
```text
modules/dashboard/effect_ab.py
  capture_snapshot() -> {"ok": bool, "ping_ms": int|None, "avail_mb": int|None,
                         "gpu_util": float|None, "msg": str}
  save_last_compare(payload: dict) -> bool
  load_last_compare() -> dict | None   # {t0, t1, before, after, summary}
  format_summary(before: dict, after: dict) -> str
```

## [S3] Out of Scope
- FPS / 帧时间（需 overlay 或游戏内钩子）
- AMD 专有传感器
- 自动决定「优化是否值得」的评分算法
- 新导航页
- 任何系统写操作

## Tasks
- [x] T1: 新增 `effect_ab.py` 采样/存储/格式化 — acceptance: 纯函数单测覆盖 format_summary 与 load/save 往返（covers: S2）
- [x] T2: Dashboard 卡片接线（基线/复测/启动回填） — acceptance: 无管理员也可点；采样在 run_task；GUI 有结果文案（covers: S2; depends: T1）
- [x] T3: apply_profile 成功后可选自动记基线 — acceptance: 深配置应用完成后写 baseline，失败不影响 apply 结果（covers: S2; depends: T1）
- [x] T4: 验证 — acceptance: unit 全绿 + selftest built=11（covers: S2; depends: T1,T2,T3）
