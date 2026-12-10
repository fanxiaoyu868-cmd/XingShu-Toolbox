# 交付说明 v1.2.57（2026-09-28）

> 本版是**修复版**：没有新页面、没有新能力，只收口一族三处 P1 缺陷。
> 目录结构与功能地图不在这里重复（复制一份必然滞后），见
> **`DELIVERY_v1.2.56.md` §2 结构 / §3 功能要点与典型使用路径**。

---

## 1. 修了什么：同一个形状的三个实例

三处的形状都是 **「取不到原值 / 快照写失败，却照样改系统」**——即"改之前没留下能改回去的东西"。

| 缺陷 | 现场 | 后果 |
|---|---|---|
| **ISS-047** | `sched.apply()` 只在**勾了 CPU 亲和性**时才落「改动前快照」，而 `restore(pid)` 完全依赖那份快照 | 只把进程调成「高」优先级：改动生效、审计记录，但没有任何原值落盘 ⇒ 点「恢复」得到「没有该进程的改动前快照（可能未用本工具改过）」，工具改的东西工具自己恢复不了，只能等进程退出 |
| **ISS-048** | `color.apply()` 丢弃 `snapshot_original()` 的返回值 | `GetDeviceGammaRamp` 被驱动/HDR 拒绝，或备份落盘失败时，照样对**全部**活动设备 `SetDeviceGammaRamp` ⇒ 得到一台被改过、本工具恢复不了的显示器。而同模块 `restore()` 对没有快照的设备是**明确拒写**的（规矩只写在恢复侧，没写在应用侧）；也不能猜默认值兜底——本模块 docstring 自己写着传全 0 会黑屏 |
| **ISS-049** | `network.set_dns()` 改前不记录，`restore_all()` 的网络栈七步里也没有 DNS | 用户手工配的企业/自建 DNS 一次误点就丢，只能靠记忆重建。同模块的 `tcp_tweak` / `afd_tweak` / `ndis_tweak` 都有「首写为准 + 落盘失败抛错」的备份，DNS 是唯一漏掉这条规矩的写路径 |

### 怎么找到第三个的（方法比结论值钱）

前两个是读代码撞见的；第三个是**扫出来的**。写脚本列出「函数体内有硬写入原语
（`write_value` / `SetValueEx` / `DeleteValue` / `SetDeviceGammaRamp` /
`SetPriorityClass` / `SetProcessAffinityMask` / `netsh` …）却没有任何备份动作」的函数，
`modules/` + `core/` 命中 **31 个**；逐个复核后绝大多数是底层原语（备份在调用方，属预期命中），
**顶层动作函数只剩 DNS 一处**。扫描脚本是本次性的（`%TEMP%`，未入库），
固化成常跑门禁是 §4 的待办。

## 2. 改动的文件

```
modules/sched/engine.py        快照条件去掉 logicals 依赖；快照写失败改为拒绝改动；首写为准显式化
modules/color/engine.py        写入前重新读备份，只写「确认有原始曲线」的设备；失败原因如实分列
modules/network/optimizer.py   新增 get_dns / _backup_dns / restore_dns / _apply_dns / 名字校验
modules/network/panel.py       DNS 成功文案带上原值（此前成功时只显示「已设为 X」）
modules/tweaks/restore_all.py  网络栈还原加第八步 DNS；三处口径文字同步
tests/test_v1256_modules.py    +7 项（sched 4 / color 3）
tests/test_unit.py             +9 项（DNS）
ISSUES.md                      ISS-047 / 048 / 049 三行 + 变更日志
__init__.py AGENTS.md README.md STATUS.md HANDOFF.md   版本号与时间线
```

## 3. 验证记录（2026-09-28 19:2x 实跑）

| 检查 | 结果 |
|---|---|
| 四套单测 | `Ran 348 tests ... OK` |
| `run_all.py --all` | 单元测试 PASS、verify 脚本全 PASS |
| **反证：sched** | 修前 3 项红（`'4321' not found in {}`），修后 36/36 |
| **反证：color** | 临时把守卫改成 `no_backup = []` ⇒ 2 项立即红；恢复后 39/39 |
| **反证：DNS** | 临时删掉 `set_dns` 里的 `_backup_dns` 调用 ⇒ 4 failures + 2 errors；恢复后 9/9 |
| **`get_dns` 本机真读** | `list_adapters() -> ['WLAN']`；`get_dns('WLAN') -> {'dhcp': True, 'servers': ['223.5.5.5', '223.6.6.6']}`，**非管理员可读**（否则 DNS 页会变成"永远拒绝修改"，这条必须真跑） |
| 双形态产物 | 见本文件末尾 `SHA256SUMS.txt`（不在这里抄 SHA，重建即变） |
| 逐页走查 | `tools/walk_pages.py --dead-ok` → 14/14 页、0 未接线按钮 |
| 新门禁 | `tests/verify_backup_before_write.py` → `SUMMARY pass=3 fail=0`（21 个站点全部登记且有理由）|
| **门禁反证** | 注入一个未登记的 `SetValueEx` 站点 ⇒ rc=1；塞一条代码里不存在的登记 ⇒ rc=1；抹掉某原语全部调用方的备份证据 ⇒ rc=1；复原后 rc=0 |
| 双形态重建并部署 | `tools/build.py --both --selftest` → 两形态 `built=14 failed=0`，`SHA256SUMS.txt` 记为 **v1.2.57 / 19:29:21** |
| 桌面快捷方式 | Description `v1.2.56` → `v1.2.57`；Target/Args/WorkDir/Icon 四项逐字未变 |

### 一条失败过的验证方法（别重复）

想确认「产物里真的含这批修复」时，先试了对 `dist/烬工具箱.exe` 做明文 grep（`restore_dns` / `取不到原始曲线` 等）⇒ 全部 [缺]。**这个判据本身不成立**：PyInstaller 的 PYZ 是压缩的，源码字符串不会以明文出现在 exe 里，全 [缺] 既不能证明没进去、也不能证明进去了。站得住的证据是时间关系与树状态：三笔修复分别在 19:25:54 / 19:28:02 提交，构建于 19:29:21 写出 `SHA256SUMS.txt`，且构建时工作树没有未提交的产品代码⇒ 构建输入就是含修复的 HEAD。另有一条独立证据：冻结版无头自检会构建全部 14 页，网络页 import 的就是带新函数的 `optimizer`，模块若不自洽构建就会红。

### 顺带把上一轮的重构做成可证伪结论

v1.2.55 的 `tweaks/gpu` 分层（739 + 159 行）此前只有"测试没红"这种弱证据。本次用 AST 比对
补成硬结论：**函数体逐字相同**（`df_presets` 6/6、`nvdrs/_api` 10/10）、**模块级常量完整值相同**、
旧 import 路径下 **14/14 与 11/11 个名字仍可解析** ⇒ 确认零行为变化。
另审过 `modules/health`（三段 PowerShell 全是 `Get-*`）与 `modules/dashboard/ab_score`
（无写操作、无字符串判成功），两处干净。

## 4. 已知限制与待办

1. ~~HKLM 写路径没有真机往返证据~~ **已补**：`tests/verify_live_hklm_dns.py`（LIVE 组，
   `--all` 不收）在 ``HKLM\SYSTEM\CurrentControlSet\Control\Power\JinToolboxWriteProbe``
   下真跑 13 项并写后即删：正常往返、**复合护栏键**（同路径不同备份键时缺自己那份备份的
   那一项被拒写，ISS-043）、**读回不符必须回滚**（错值 5 真的被删掉，ISS-046）、
   备份失败即拒写（ISS-044 形状）。复用 `power/unlock.py` 自己的三个路径参数化原语，
   验的是产品代码而不是复刻。DNS 侧两条不碰网络的断言：真实适配器 `get_dns` 形状、
   备份目录指向空临时目录时 `restore_dns()` 必须**零命令**（否则"没备份也去动网络"
   这类事故会在无人察觉时发生）。非管理员时如实 SKIP 并退出 0——不拿跳过冒充通过。
   ~~仍未覆盖：`sched`/`color`~~ **已于 10-01 补上**：`tests/verify_live_sched_color.py`（sched 只作用于脚本自己拉起的子进程；color 只验证「无原值即拒写」，真实改屏幕色彩仍归实机验收清单人工勾验）。14/14，含反证。
2. ~~扫描脚本没进门禁~~ **已固化**：`tests/verify_backup_before_write.py` 进门禁白名单，判据是「函数体内有硬写入原语、且**被调用的名字**里没有备份/快照/还原类函数」。
   刻意不看裸子串，否则函数里一句提到 `backup` 的注释就能把自己洗白。三类结果都算失败：未登记的新站点、登记项已与代码脱钩、登记为「底层原语」却找不到任何带备份的调用方。
   现有 21 个站点全部登记并**逐条写了理由**（后来人改到时会被迫读一遍「为什么这里可以不备份」）。踩过的两个坑记在这儿：
   ① 词表第一版太窄，把 `modules/system/windows_update.py::_delete`、`modules/tweaks/startup.py::_set_registry` 报成缺陷，实际它们用的是模块自己的存档函数名（`_save_extra_backup` / `_save_disabled`）——**门禁反咬了登记人**，说明清单必须跑出来而不是手写；
   ② 私有同名函数（audio/desktop/privacy 各有一个 `_write`）若按名字全仓找调用方会互相顶包，已改成下划线开头的名字只认同文件调用方。
3. **DNS 还原没有独立按钮**，只在「一键恢复」里；网络页只有"设为预设 / 自动获取"。
4. `revkit` 的用途边界与发布口径仍待拍板（见 `DELIVERY_v1.2.56.md` §5.1）。
5. `color` 的 AMD 饱和度仍依赖用户自备桥 DLL（§5.2）。
6. F3 与 TweakDef 双轨并存未收敛（§5.5）。
