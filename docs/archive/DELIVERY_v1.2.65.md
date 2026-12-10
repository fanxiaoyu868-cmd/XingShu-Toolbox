# 交付说明 v1.2.65（2026-10-02）

> 单主题版：把 v1.2.64 的桥校验结论**显示出来**——它原先在这台机器上永远不会出现。
> 结构见 `DELIVERY_v1.2.56.md` §2/§3，上一版见 `DELIVERY_v1.2.64.md`。

## 1. 修的是什么

v1.2.64 给色彩页加了分级文案（就绪 / 文件在但不合规 / 未找到文件），但
`modules/color/panel.py::_on_status` 的判断链是

```python
if not st["amd_active"]:      # ← 排在最前
    "当前没有活动的 AMD 显示适配器，本区不适用。"
elif chk["ok"]:  ...
elif st["bridge_available"]:  ...
```

本机是 NVIDIA RTX 4060 Laptop，`has_amd_active()` 恒 False ⇒ 状态行**永远**是第一句，
新文案一次也没出现过。后果不止难看：`docs/ACCEPTANCE_v1.2.50.md` 第 11 节把
「指错文件必须被拒」写成需要 AMD 机器的步骤，而在非 AMD 机器上**照做也做不出来**——
可那条校验（`pe_exports()` 只读文件字节）与显卡型号毫无关系。**修好了，但没人能看见它修好了。**

登记为 **ISS-055**。

## 2. 改了什么

```
modules/color/panel.py        + adl_state_text(st)：不依赖 Qt 的纯函数，两行各自独立
                                - _on_status 里那段 if/elif 链 → 一行调用
tests/test_v1256_modules.py   + TestAdlStateText 4 项（文案分支）
                              + TestStatusWiresBridgeCheck 2 项（生产端接缝）
docs/ACCEPTANCE_v1.2.50.md     第 11 节拆 A 段（任何机器可验，①–⑤）/ B 段（需 AMD 机器，⑥–⑧）
                                交付勾选拆 11A / 11B
ISSUES.md                      + ISS-055
__init__.py / AGENTS / STATUS / HANDOFF / README   版本号与计数同步
```

产品代码只动一个文件、只动显示，**不涉及任何系统写入路径**。

**为什么抽成纯函数**：面板分支的文本要靠 Qt 标签取回来才能测，而这个 bug 本身就是
"分支顺序"造成的——必须让它能被单测钉住。

**为什么再加一层"生产端接缝"测试**：只测 `adl_state_text` 留着一个洞。哪天
`status()` 里 `"bridge_check": bridge.check()` 那行被删，纯函数测试喂的是手搓字典，
照样全绿，而面板会静默退化成「桥不可用（未找到文件）」。第二层用 `_resolve_path()`
第一优先级的 `JIN_COLOR_BRIDGE` 环境变量指一个本机一定存在的**非桥** x64 文件
（`System32\shell32.dll`），不碰 config、也不往仓库塞第三方二进制。

## 3. 验证记录（2026-10-02 实跑）

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 405 tests ... OK (skipped=1)`；verify 脚本全 PASS |
| 四分支实测 | 一次性探针（跑完即删）在本机真调 `engine.status()`：无文件 → 「桥不可用（未找到文件）」；x86 `SysWOW64\shell32.dll` → 「不是本工具期望的桥（架构不是 x64（PE machine=0x014c））」；x64 `System32\shell32.dll` → 「缺少导出符号：AdlColor_Initialize、AdlColor_SetSaturation、AdlColor_GetLastError、AdlColor_Shutdown」；清空 → 回到未找到。**四条都在 NVIDIA 机器上可见** |
| 探针的隔离判据 | 真实 `%LOCALAPPDATA%\烬工具箱\` 目录清单与 `change_audit.jsonl` 的 md5 **前后一致**（探针把 `LOCALAPPDATA`/`APPDATA` 在 import 前重定向，同 `tests/_env_guard.py` 的理由：约 30 处用户路径在 import 期求值） |
| **反证 (a)** | 摘掉 `status()` 里那行 ⇒ `TestAdlStateText` 4 项**全绿**、`TestStatusWiresBridgeCheck` 红 ⇒ 证明这个洞确实只有新测试在守 |
| **反证 (b)**（本轮真正的收获） | 端到端测试的第一版只断言文案含「不是本工具期望的桥」，摘掉 `bridge_check` 后**仍然全绿**——`chk` 退化成空 dict 时文案变成「不是本工具期望的桥（None）」，那半句照样在。⇒ 必须**连原因一起断言**（`缺少导出符号：AdlColor_` + `assertNotIn("（None）")`）才咬得住。教训已写进该测试的 docstring |
| 走查 | `tools/walk_pages.py` 14/14 页、0 未接线按钮 |
| 文档一致性 | `TestDocConsistency` 3 项（四份协作文档均含 v1.2.65） |
| 双形态产物 | onefile + onedir 本版重建并部署，指纹见 `SHA256SUMS.txt`，快捷方式版本号由 `tools/build.py` 出口自动同步 |

顺带把 `STATUS.md` 两处**手写抄错的台账数**改成现场数得的：`ISSUES.md` 现 55 项
（P0×9/P1×23/P2×23，fixed 53 / wontfix 2 / open 0），原先还写着"38 项：P0×9/P1×17/P2×12"。

**关于测试数从 386 跳到 405**：其中 13 项是 Maintainer 的多卡回归（`b265cde`，test-only、
未 bump 版本），2 项是本轮新增，余量为更早的差值。本版产物把 HEAD 全部内容打进去。

## 4. 仍未验证

**ADL 驱动写入本身依然一次都没跑通过**——这条从 v1.2.64 起没变，本版也没能力改变：
需要一台 AMD 显卡的机器 + 人眼。区别是现在验收清单 **A 段（桥校验）任何机器都能签字**，
只有 B 段挂着。

## 5. 遗留决定

- `revkit` 要不要变成真开关（ISS-050 删的是**假**开关，做真开关需要 F1 导航门控 + 设置页复选框 + 回归）——等用户拍板。
- `amd_color_bridge.dll` 的分发渠道（进仓库 `assets/` vs 运行时可选加载）——维持现状，见 `DELIVERY_v1.2.64.md` §5。
