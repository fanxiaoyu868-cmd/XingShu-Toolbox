# 交付说明 v1.2.60（2026-09-29）

> 收敛版：T117 revkit 口径落定 + T118 系统健康 SMART + T119 验收点检补条。
> 结构与功能地图见 `DELIVERY_v1.2.56.md`；上一版工程债见 `DELIVERY_v1.2.59.md`。

## 1. 改了什么

### T117 — revkit 发布口径（决策，无需用户再拍板）

**保留 revkit 为自用 / 可回滚研究工具，不作为对外主打能力。**
发布口径写死：**「自用与可回滚研究，禁止用于未授权软件逆向」**。

| 落点 | 内容 |
|---|---|
| `modules/revkit/panel.py` | 新增 `DISCLAIMER` 常量；页面标题下方橙色警示条展示全文 |
| `core/config.py` | `revkit_enabled` 默认 `True`（不影响使用，仅作口径占位） |
| `ISSUES.md` 执行禁令 §4 | 追加「口径已定」句 |
| `DELIVERY_v1.2.56/59.md` §已知限制 | 「口径未定 / 用途边界未定」→「已定：自用/研究」 |

工程约束不变：只做包结构解析、重打包永不原地覆盖、不执行被解析字节码、不加注入/联网。

### T118 — 系统健康 SMART

`modules/health/engine.py` 新增 `_probe_disk_smart()`：

* PowerShell **只读**：`Get-PhysicalDisk | Select FriendlyName,HealthStatus,OperationalStatus,Size`
* 全部 Healthy → `ok=True`；任一非 Healthy → `ok=False` + hint 提示备份
* PS 失败 / 输出不可解析 / 空列表 → `value=unavailable`，**绝不抛**
* `summarize()` 条目加入 `disk_smart`；设置页「系统健康」动态渲染 `items`，自动多一行
  （仅更新了 hint 文案，panel 列表逻辑未改）

### T119 — 验收点检

`docs/ACCEPTANCE_v1.2.50.md` 新增两条：

* **§9 系统健康 SMART**（T118 点检）
* **§10 revkit 自用免责声明**（T117 点检）

交付勾选表同步扩到 10 项；`STATUS.md` / `HANDOFF.md` 指向更新。

## 2. 验证记录（2026-09-29 实跑）

| 检查 | 结果 |
|---|---|
| 单元测试 | `tests/run_all.py` → `Ran 369 tests ... OK` |
| T118 回归 | shape / Healthy ok / 非 Healthy 不 ok / 失败 unavailable 不抛 / summarize 含 disk_smart |
| T117 回归 | `DISCLAIMER` 常量在 panel 模块；config 默认 `revkit_enabled=True` |
| 双形态自检 | `tools/build.py --both --selftest` → 两形态 `built=14 failed=0` |
| 交付说明门禁 | 构建出口打印 `✓ 交付说明存在：docs/DELIVERY_v1.2.60.md` |
| 桌面快捷方式 | Description `v1.2.59` → `v1.2.60`；Target/Args/WorkDir/Icon 四项逐字未变 |
| dist 清理 | `*_old*` 已清；双形态 `烬工具箱.exe` + `烬工具箱/` |
| 双形态产物 | 见 `SHA256SUMS.txt`（本文件不抄 SHA） |

## 3. 已知限制

1. **开机自启未装**：`tools/apply_drs_now.py --install-autostart` 会写入用户「启动」文件夹，
   属系统行为变更，**等用户拍板**——工具不会自行安装。
2. **DRS 第三方写入仍被拒**（外部限制，**已决定不再投入**）：`NvAPI_DRS_SaveSettings` 恒
   返回 -175。判定只认「新会话读回」/ `saved` 字段。见 `STATUS.md` §6.1。
3. **AMD 饱和度依赖用户自备桥**：`amd_color_bridge.dll` 仓库不内置；缺失时该子功能显示
   「不可用」——设计选择，不是 bug。
4. **`revkit` 发布口径已定：自用 / 可回滚研究**，禁止用于未授权软件逆向；不作为对外
   主打能力。见 `modules/revkit/panel.py::DISCLAIMER` 与 `ISSUES.md` 执行禁令 §4。
5. **SMART 探测依赖 Storage 模块**：部分精简系统 / 受限环境 `Get-PhysicalDisk` 不可用时
   该行显示 `unavailable`（不崩溃、不假 Healthy）。
6. **实机点检未做**：高风险路径的人工验收入口是 `docs/ACCEPTANCE_v1.2.50.md`
   （现含 10 项，含 SMART 与 revkit Disclaimer）；**须用户在可回滚环境执行**。
