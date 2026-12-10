# 交付说明 v1.2.64（2026-10-01）

> 单主题版：AMD ADL 饱和度桥从"文件在不在"升级成"是不是那个桥"，并补上版本握手。
> 结构见 `DELIVERY_v1.2.56.md` §2/§3。

## 1. 修的是什么

`AmdBridge.available()` 的实现是 `os.path.isfile(dll_path)`，而色彩页把它显示成
**「桥已就绪」**。用户把配置项指到一个 x86 版、一个改名的无关 DLL、或一个损坏文件上，
页面照样报"就绪"，直到点「仅应用 AMD 饱和度」才在 `ctypes.WinDLL` 那步抛
`[WinError 193]` —— 那是普通用户没法自查的错误串。

另一半：静态解析本机那份真桥得到 **5** 个导出符号，引擎从不调
`AdlColor_GetApiVersion`，也就是**没有任何版本握手**，桥升级后契约漂移不会提前暴露。

## 2. 改了什么

```
modules/color/engine.py   + pe_exports()：只读文件字节解析 PE 命名导出表（绝不 LoadLibrary）
                          + verify_bridge()：未找到文件 / 不是 PE / 不是 x64（附 machine）
                                              / 缺哪些符号（点名）/ 齐备（注明有无版本符号）
                          + AmdBridge.check()、_handshake()、_load() 前置校验
                          + status()["bridge_check"]；补 get_logger（原先模块里没有 logger）
modules/color/panel.py     状态文案改成分级：就绪只在校验通过时说；文件在但不合规时点名原因
tests/test_v1256_modules.py + TestBridgeStaticVerification 9 项
docs/ACCEPTANCE_v1.2.50.md  + 第 11 节「AMD ADL 饱和度桥」+ 交付勾选行
```

**为什么不 `LoadLibrary` 来校验**：那是执行第三方二进制的 `DllMain`。校验阶段
只该读字节。

**为什么不对版本号设门槛**：没有 AMD 机器就确立不了"期望版本"是多少，凭空写
`if v != 1` 是编造契约。握手只保证两件事——符号可调用、版本号被记录并展示；
失败判定沿用**同一个桥**已有的「负数即错误」约定（`SetSaturation` 就是这么判的），
这个推断写在 docstring 里而不是当成官方规范。

## 3. 验证记录（2026-10-01 实跑）

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 386 tests ... OK`；verify 全 PASS |
| 正向夹具 | 解析 CPython 自己的 `_ctypes.pyd` 读出 `PyInit__ctypes` ⇒ 证明解析器不瞎，且**不往仓库塞第三方二进制** |
| 拒绝路径 | 空文件 / 随机字节 / `MZ` + 全废 → `pe_exports` 返回 None；真 PE 但不是桥（同一个 `.pyd`）→ 点名缺哪 4 个符号 |
| 判定表 | 架构非 x64、符号不全、齐备、无版本符号四分支各断言 |
| 握手 | 记值 / 负数失败且释放句柄 / 调用抛错 / 旧桥无符号 四分支 |
| `_load` 门序 | 校验不过时 `WinDLL` 必须**没被调用**（用会 `AssertionError` 的桩证明） |
| **真桥实证** | 设 `JIN_TEST_BRIDGE_DLL` 指向本机那份：`ok=True`、`has_version=True`、导出恰为那 5 个符号；文件 138,240 字节、SHA256 `ecff5d66…9bfd`（现场重算，与 Maintainer 的 README 一致） |
| **三处反证** | 削弱解析器 → 红 4；符号判定永远放行 → 红 4；握手去掉负数门限 → 红 1；复原后 0 红 |
| 走查 | 14/14 页、0 未接线按钮 |
| 双形态产物 | 本版重建并部署，指纹见 `SHA256SUMS.txt` |

## 4. 仍未验证（重要）

**ADL 驱动写入本身一次都没跑通过。** 本机是 NVIDIA RTX 4060 Laptop，
`has_amd_active()` 恒 False。本版把"无法验证"的范围从整条 ADL 路径缩小到只剩
"驱动参数真的改变显示器"这一步，但**没有消除**它。
`docs/ACCEPTANCE_v1.2.50.md` 第 11 节是为这件事写的逐步验收（含"故意指错文件必须被拒"
这条反向检查），需要一台 AMD 机器上的人眼确认。

## 5. 遗留决定

把 `amd_color_bridge.dll` 纳入仓库 `assets/`（默认路径直接命中，代价是随产物分发
第三方闭源二进制）还是维持现状（运行时可选加载）——**维持现状是 Maintainer 的判断，
我同意**，本版没有改动这一点。
