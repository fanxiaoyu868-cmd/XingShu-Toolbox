# 同类项目对照（GitHub 借鉴评估）

> 2026-10-03 · Maintainer · 目的：**防止其他 AI 重复调研、盲目照搬，或误以为"缺功能"而去重复实现**

## 1. 对照对象

| 项目 | 星标/量级 | 定位 |
|---|---|---|
| [ChrisTitusTech/winutil](https://github.com/ChrisTitusTech/winutil) | 43k★ / 3000 万下载 | 综合：安装 + Tweaks + 修复 + 更新管理 |
| Sophia Script | 8.4k★ | 150+ 微粒度 tweak，"最细粒度调节器" |
| [Win11 Non-Touch Gaming Optimizer](https://github.com/theantipopau/windows11nontouchgamingoptimizer) | — | 游戏向：分级优化 + 报告 + 验证状态 |
| timertool-rs / TimerResBenchmark | — | 为**每台机器实测**最优定时器分辨率 |

## 2. 逐项对照结论

| 同类主流做法 | 本项目 | 位置 |
|---|---|---|
| Tweaks 分级（推荐 / 完整 / 高级） | ✅ | 场景 / oneclick 编排 + 风险徽标 |
| 应用前**自动建系统还原点** | ✅ | `core/restore_point.py` |
| Undo Selected / 一键全还原 | ✅ | `modules/tweaks/restore_all.py`（428 行，**8 类全覆盖**：startup/memory/power/service/network/tweaks/task/qos） |
| 每项写清「做什么 / 后果」 | ✅ | confirm 文案含"此操作不可恢复""需重启才生效"（31 个文件含重启/影响说明） |
| 查看优化报告 / 体检 | ✅ | `modules/diagnose/`、`modules/health/`、`network/diagnostics.py` |
| **验证优化是否真的生效** | ✅ | `modules/dashboard/effect_ab.py`（记基线/复测对比）、本轮新增 before/after 对照 |
| 网络重置等修复工具 | ✅ | `modules/network/` |
| 系统功能开关（Hyper-V/WSL/.NET） | ✅ | `modules/system/` |
| 更新策略（延迟功能/安全更新） | ✅ | `modules/tweaks/` |
| 视觉效果 / 动画 / 遥测 / Xbox 服务 | ✅ | `tweaks/rt/*`（TweakDef 声明式，28+ 项） |
| SSD/HDD 感知（TRIM/碎片整理/prefetch 分治） | ✅ | 多处 |
| 定时器分辨率 | ⚠ **只有开关** | `GlobalTimerResolutionRequests=1`，见 §3 |

**结论：主流做法 10/10 覆盖，功能与可逆性均不输同类。**

## 3. 唯一差距，以及**为什么不该照搬**

**差距**：timertool-rs / TimerResBenchmark 的做法是**为每台机器实测**最优定时器
分辨率（每机不同），而本项目只提供 `GlobalTimerResolutionRequests=1` 开关。

**不照搬的理由**：

1. **测不准就是有害的**。可靠测量帧时间/输入延迟需要 `PresentMon` 级的 ETW hook
   或高精度 RDTSC 采样；纯 Python 要么测不准、要么测不出来。
2. 测不准会给用户一个**假的"最优值"** —— 这与本项目一贯口径（`is_persisted`、
   `saved`、`DROPPED`、前后对照"缺数据就不显示"）**直接冲突**。
3. 本项目在 nvapi 偏移上已经吃过一次教训：**硬编码本机标定值换机器就废**。
   与其再标定一个测不准的值，不如不提供。

**若将来要做**：正确路径是**引导用户去用专门工具**（TimerResBenchmark /
timertool-rs），或直接调用其测量结果，而不是在 Python 里重写一套不准的。

## 4. 给其他 AI 的提醒

- **别重复实现**：本页列的能力都已存在。动手前先 `git grep` 确认（2026-10-03
  一天内就两次差点重复造轮子：游戏配置页的 A/B 机制、服务级对照）。
- **别盲目照搬**：TimerResBenchmark 类的"按机实测"不适合本项目的技术栈与口径。
- **真正待补的不是功能，是验证**：`docs/ACCEPTANCE_v1.2.50.md` 仍有 9 项 SKIP
  （多为环境不具备：需等到点触发、需机器长时间独占采样、本机仅 1 张物理 GPU）。
  同类项目靠海量社区反馈补这个短板，多 AI 项目只能靠**诚实的验收记录**。

## 5. 复核方法（本页结论可复现）

```bash
# 能力覆盖（逐条换 pattern 重跑）
git grep -l -i -E 'Hyper-V|WSL|OptionalFeature' -- modules/ core/
git grep -l -i -E 'winsock|重置网络' -- modules/
git grep -l -i -E 'MinAnimate|VisualEffect' -- modules/
# 可逆性：restore_all 覆盖范围
git grep -n -E 'startup|memory|power|service|network|qos' -- modules/tweaks/restore_all.py
```

---

## 6. 对照对象二：LaoYing Toolkit（2026-10-04，用户指定「接下来的优化完善全面参考这个」）

**先说清楚能参考什么（2026-10-05 用一手材料重写本段——上一版抄自第三方评测，三处是错的）**：
仓库 `Lypc233/LaoYing-Toolkit` 经 GitHub Trees API 实测**只有 4 个文件**：
`README.md`(2,975 B) / `README_EN.md`(3,544 B) / `assets/banner.png` / `assets/banner.svg`；
仓库 size 73 KB，最后推送 2026-10-03，**没有 LICENSE**，**没有一行源码**
（README 的下载步骤自己写着「从发布页的 Assets 下载 `.exe`，不要下载 `Source code`」）。
⇒ 可参考的只有**功能面、定位、交互与文案**；实现无从对照，且**无许可证 = 连文案和素材都不能搬**。

三条环境事实（免得下一个接手者重复我昨天的错误结论）：
① `api.github.com` 与 `github.com/.../blob/...` 在本机**可达**——我 10-04 记成「github.com:443 不通」，
   那次只是 WebFetch 瞬时失败；`raw.githubusercontent.com` 确实超时。
② Git Bash 里的 `curl` 走 schannel 会报 `CRYPT_E_NO_REVOCATION_CHECK`（取不到吊销列表），
   **不要用 `--ssl-no-revoke` 绕**，换一条能正常校验证书的通道。
③ 下载二进制仍被本机策略硬拦 ⇒ 「装上跑一遍看它怎么做」这条路不可得。
所以判据只能来自 **README 正文**，不来自第三方下载站：迅雷/UC/百度那些链接是镜像站自己加的，
写进我们的文档等于替陌生站引流。

| 它的能力 | 本项目现状 | 结论 |
|---|---|---|
| 进程 CPU 亲和性调度（游戏绑大核、腾出 0 号核） | ✅ `modules/sched`（核心卡片网格 + CCD + 优先级/I/O/内存 + 改前快照 + 恢复） | **本轮补**：按能效等级分组显示 + 「只选性能核」「…·腾出 CPU 0」一键方案 |
| 核心布局 / 十六进制掩码手输 | ⚠ 刻意不做掩码输入 | 掩码在跨组时会溢出且不可读；卡片网格 + 纯函数分组口径更可靠 |
| 要求关闭「内核隔离」（HVCI/Memory Integrity）才肯工作 | ❌ 不做 | 拿安全换帧数须用户本人拍板；本项目也没有"先关防护再优化"的路径 |
| 电源计划 / 启动项 / 服务管理 | ✅ `power` + `tweaks` + `services`（且多：方案导出导入、备份回滚、写前读回） | 已覆盖 |
| 规则配置（为**游戏实际运行的 EXE** 建规则：核心范围 + 优先核心 + 调度模式，默认「V4 模式」） | ✅ **已做（未发布）**：`modules/sched/enforce.py` 常驻轮询 + 规则存储，套用走自家 `engine.apply`（快照/回读/回滚/审计）；「调度模式 V4」这类它内部的算法我们没有对应物，也没有可对照的源码 | 用户 2026-10-05 拍板「做，常驻自动应用」。我们比它多的一道是**自动路径的系统进程名单**（它 README 未提是否有）；少的一道是没有「优先核心 / 调度模式」这种粗粒度抽象，只有核心集合 |
| DLSS 模型预设 + 画质模式 + 缩放比例，**无需替换游戏 DLL** | ⚠ 我们走的是**另一条路**：逐游戏换 DLL（`modules/dlss/games.py`，带备份/还原，版本读自文件资源） | 它的机制 README **没公开** ⇒ 「我们缺一个驱动级全局覆盖」这句话当时是没有依据的推断。能确定的只有一件事：本机 DRS 第三方保存被驱动拒绝（`STATUS.md` §6.1），所以任何「写进驱动配置」的做法在这台机器上**无法验证落盘** ⇒ 不换 DLL 这条路在本机不可验；现有换 DLL 路线反而是唯一能满足「写前拿到原文件、写后回读比对」的那种 |
| N 卡预设、显卡名称伪装 | ✅ `modules/gpu/nvdrs` + 伪装走注册表 | 已覆盖 |
| AMD 内存超频（频率/电压/时序 + 配置导入导出与备份恢复）、PBO（VID 对齐、分核心负压、CO/FMax 与记录管理） | ❌ 不做 | 写错会把机器弄到不开机；且这类写**只在重启后生效 ⇒ 无法回读校验**，直接撞本仓铁律（同 ISS-075）。**一手补充**：README 明写「PBO 所需工具按页面提示准备，**PawnIO 驱动需要单独安装**」⇒ 它的硬件写入挂在**第三方内核驱动**上。而本机对 PawnIO 安装包本身就有未决的信任问题（会话记忆：一个 PawnIO_setup 与冒名未签名壳 90.4% 逐块相同）⇒ 这条路在这台机器上连「依赖的是什么」都要先查清，已经不是加不加功能的问题 |
| 内置第三方小工具下载中心 | ❌ 不做 | 本机策略硬拦外网二进制；"落地一个文件就能被执行"已按 ISS-082 收口（`shutil.which` 先搜 CWD 那条） |

**这一轮真正的产出不新功能，而是三条自身缺陷**（这就是"全面参考"最划算的地方）：

1. **ISS-085（P1）**：为了写能效分档去读自家 `cpu_threads()`，才发现 `logical` 是**组内**编号
   ⇒ 跨处理器组（>64 线程）时按它建键的字典与卡片网格互相覆盖，而 `GetProcessAffinityMask`
   只能读回当前组的掩码 ⇒ **绑的不是用户点的那个核，而回读看不出来**。现在这类机器直接拒写。
2. **ISS-086（P2）**：`STATUS.md` 里那条"计数不要手写"的清点命令**本身从没跑通过**
   （少 import、正则少一个星号因而恒返回 0、解包数量不符）。现在测试会**真跑**它。
3. **ISS-087（P2）**：我新写的分档用 `max(EfficiencyClass)` 当性能核，与 `core/cpu_topology.py`
   既有的 `min(...)` 基线**直接冲突** —— 两处不可能同时对。查微软文档确认是**旧那份方向反了**
   （原文：higher numerical values … faster but less power-efficient），
   于是 Intel 混合架构机器上电源页显示的 `(P n / E m)` 两个数是对调的；同文件 `groups` 三处写死 1。
   该模块 233 行、喂两块界面，**此前一条测试都没有**。

**方法论（写给下一个接手的人，包括下一个我）**：对照外部工具时，**先按它的能力在自己代码里
找到对应实现并读一遍**，再决定要不要动。本轮三条缺陷全部出在"我要写一份新东西，于是撞上了
旧东西"的时刻——**重复实现是体检手段，不是产出**；但撞出来之后必须把两份口径用一条一致性测试
钉住（见 `tests/test_cpu_topology.py::test_two_modules_must_not_disagree_about_this_machine`），
否则只是把债复制了一遍。
