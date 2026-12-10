# 烬工具箱 · 回归验证脚本（tests/）

由历史临时验证脚本固化而来，
统一改为**仓库内相对路径推导**（不再依赖硬编码绝对路径），可在任意位置检出后直接运行。

## 运行方式

请使用已安装 `PySide6` 的 Python 3.11+ 环境：

```bash
PY="python"
cd chudong_toolbox
"$PY" tests/run_all.py                # 单元测试 + 列出可用 verify 脚本
"$PY" tests/run_all.py --quick        # 单元测试 + 安全组 verify（仅隔离临时对象/HKCU 探针，不改用户业务配置）
"$PY" tests/run_all.py --all          # 全部非 LIVE verify（不含状态变更与 LIVE）
"$PY" tests/run_all.py --live         # 显式 LIVE（改系统/驱动，慎用）
"$PY" tests/run_all.py --only verify_nvdrs,verify_log
```

亦可单独运行：

```bash
"$PY" -m unittest discover -s tests -p "test_*.py" -v   # 纯逻辑单元测试（零依赖，pytest 兼容）
"$PY" tests/verify_subproc.py          # subproc 幂等保护
"$PY" tests/verify_log.py              # 日志 task_id 关联 / 轮转
"$PY" tests/verify_worker.py           # worker 任务关联
"$PY" tests/verify_services_merge.py   # 服务写路径合并 + 备份恢复 (25 项)
"$PY" tests/verify_c1h2h3.py           # C1 常量闭环 / H2 显卡名校验 / H3 超时 (18 项)
"$PY" tests/verify_gpu_nip.py          # 三角洲 K/B 预设 + nprofile (23 项)
"$PY" tests/verify_h1m1.py             # hosts 合并写入 (hosts merge)
"$PY" tests/verify_write_paths.py      # 可逆写探针（HKCU Software\JinToolboxWriteProbe + 临时 JSON）
"$PY" tests/verify_tests_isolated.py   # 跑单测前后真实数据目录逐字节不变（ISS-038/039 门禁）
"$PY" tests/verify_nvdrs.py            # NvAPI DRS 原生引擎真实往返 (20 项；需 NVIDIA 驱动)
```

预期全部 `通过`、退出码 0。除 `verify_write_paths`（HKCU 探针）与 `verify_nvdrs`（临时驱动 profile）外，
其余脚本不改动真实系统配置（日志重定向到临时目录、Gamma 用 mock、hosts 用临时文件）。

## 约定

- 纯逻辑（解析 / 位运算 / 映射 / 纯函数）一律写 `test_*.py`（unittest 标准库，pytest 兼容）；
  涉及真实环境的回归写 `verify_<主题>.py`。
- 新验证脚本统一放本目录，命名 `verify_<主题>.py`。
- 路径一律用 `Path(__file__).resolve().parents[n]` 或 `os.path.join(os.path.dirname(__file__), ...)` 推导，禁止硬编码机器路径。
- 脚本要求可直接运行（`python tests/verify_x.py`），不依赖 pytest；
  套件入口 `run_all.py` 负责汇总与退出码判定。
- **`test_*.py` 必须在任何 `chudong_toolbox` 导入之前 `import _env_guard`**（ISS-038）。
  约 30 处用户数据路径在 import 期由 `%LOCALAPPDATA%` 求值，晚一步就是往玩家真实目录写
  （`change_audit.jsonl` 会被塞进伪造条目，而设置页「变更审计」直接展示它）。`_env_guard`
  被过晚导入时直接 `RuntimeError`，不会静默空跑。
- **要读真实用户目录的脚本不要采信 `LOCALAPPDATA`**（ISS-039）。`run_all._run_unit()` 在本进程内
  跑单测 ⇒ 该变量已被 `_env_guard` 改写，继承它的子进程就成了"沙箱对沙箱"。要么像
  `verify_tests_isolated.py` 一样由 `USERPROFILE` 推出真实目录，要么走 `run_all._verify_env()`。
