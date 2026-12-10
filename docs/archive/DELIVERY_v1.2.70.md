# 交付说明 v1.2.70（2026-10-03 12:50）

> 单主题版：P2 交付形态。一次重建带上三件——关 UPX、补版本资源、onedir 转正。
> 上一版见 `DELIVERY_v1.2.69.md`（它提交于 10-02 23:52，本版是隔天中午继续做的）。

## 1. 为什么做

v1.2.69 之后产物是：**未签名 + 30 MB 单文件 + UPX 压缩 + 文件属性一片空白**。
这四件事叠加起来，正是一个"容易被杀软和 Windows 标记"的形状。
本机没装任何杀毒软件（Defender 已被拆除），所以**误报率这件事在本机测不出来**——
但"关掉免费的可疑信号"不依赖测量结果就成立，而"已验证无误差"这种话我不会写。

## 2. 三件改动

### ① 关 UPX

`C:\ProgramData\chocolatey\bin\upx.exe` 在 PATH 上，`build.spec` 三处都是 `upx=True`。
实测产物 **29/61** 个 dll/pyd 带 `UPX!` 签名。UPX 是启发式误报的头号放大器
（大量恶意软件用它打包），而未签名分发经不起任何额外可疑信号。

关掉只多几 MB。**改完实测 0/61。**

### ② 补 VERSIONINFO

spec 里原先**没有任何 `version=`**（只有 `icon=`），产物文件属性空白。
新增 `_write_version_file()`，版本号**从 `__init__.py` 现场解析**——不抄第二份，
抄了必滞后（这是本项目反复强调的那条）。

实测：`FileVersion=1.2.70`、`ProductVersion=1.2.70`、
`FileDescription=烬工具箱 - 超频与游戏系统优化工具箱`、`CompanyName=Jin Toolbox`、
`OriginalFilename=jin-toolbox.exe`。

⚠ 用 PowerShell 直接看这些中文会显示乱码——那是 **GBK 控制台渲染**问题，不是数据问题。
加 `[Console]::OutputEncoding = [Text.Encoding]::UTF8` 复验即正常。别把渲染当缺陷。

### ③ onedir 转正（用户拍板）

onefile 每次启动把 39 个 DLL 解压到 `%TEMP%`，是第二号典型触发行为；
onedir 免解压、启动更快。

- `build.spec` 默认翻成 onedir，单文件版改 `JIN_ONEFILE=1` 显式构建；
- `tools/build.py` 的 env 契约同步反转，并**显式清空外部残留的 `JIN_ONEDIR`**——
  否则有人在 shell 里 export 过旧开关，就会出现"以为在建 onedir、其实建的是 onefile"；
- 桌面快捷方式用新加的 `sync_shortcut.py --repoint onedir` 改指。
  **刻意要求显式 flag**：转正是有决定的动作，不能顺手发生。
  该工具原本专门断言"除 Description 外四项逐字未变"（护的是另一路会话加的标语尾巴），
  现在改成"只允许 `--repoint` 授权的那几项变，其余仍视为异常"。

**端到端验证**：用 ShellExecute 走 `.lnk`（等同双击）起来的是**单个进程**、
路径 `dist\烬工具箱\烬工具箱.exe`、窗口标题 `烬工具箱 v1.2.70`。
单进程本身就证明不是 onefile 的"引导器 + 子进程"结构。

## 3. 为什么另起一个版本号

v1.2.69 的产物指纹**已经提交**（`29e889c`，那是带 UPX 的字节）。
同一版本号对应两份不同产物，会破坏"版本号 ↔ 指纹"的一一映射——
而 `SHA256SUMS.txt` 是产物指纹的唯一权威来源，这条映射不能烂。
另外版本资源里的 `FileVersion` 来自 `__init__.py`，本身也要求重编。

## 4. 过程中被工具纠正两次：都是"凭记忆猜 API"

1. `filevars` / `prodvars` 与 `os` / `type` 连炸两次 PyInstaller
   （`TypeError: FixedFileInfo.__init__() got an unexpected keyword argument`）。
   第二次后停止猜，直接 `inspect.signature()` 读已安装 `versioninfo` 的类签名，
   真名是 `filevers` / `prodvers` / `OS` / `fileType`。
2. `setattr(lnk, "Target", …)` 抛 `AttributeError: Property '<unknown>.Target' can not be set.`
   —— WScript.Shell 的 COM 属性名是 `TargetPath` / `WorkingDirectory` / `IconLocation`，
   与 `fields()` 里的展示名**不是一套**。补了 `_COM_ATTR` 映射表。

两处异常都发生在 `Save()` 之前，快捷方式没被改坏（复验确认）。

## 5. 验证记录

| 检查 | 结果 |
|---|---|
| `run_all.py --all` | `Ran 452 tests ... OK`；19 个 SAFE verify 全 PASS（另有 6 个 LIVE 需 `--live`；脚本共 25 个） |
| 两形态自检 | 构建出口各 `built=14 failed=0` |
| UPX | 部署产物扫描 61 个二进制，含 `UPX!` 签名 **0** 个（改前 29） |
| VERSIONINFO | `FileVersion=1.2.70` / `FileDescription` / `CompanyName` 均可读 |
| 快捷方式 | `--check --repoint onedir` 报"已指向 onedir 且标签为 v1.2.70" |
| 双击路径 | ShellExecute 走 .lnk → 单进程、onedir 路径、标题 v1.2.70 |
| 指纹 | `sha256sum` 现场重算与 `SHA256SUMS.txt` 逐字节一致 |

## 6. 已知限制

- **杀软误报率本机不可测**（Defender 被拆除）。以上只是"去掉已知的可疑信号"，
  不是"验证过无误报"。要拿到后者需要外部多引擎扫描通道。
- 仍未签名。签名需要证书，属花钱决定，不在本轮。
- **自更新通道不做**：未签名二进制上装自替换更新是最强的供应链信号，
  且它无法验证自己要替换的东西。
- `dist/` 下累计 7 个 `*_old_*` 旧产物目录未清（等用户点头）。
