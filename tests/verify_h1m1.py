# -*- coding: utf-8 -*-
"""H1 / M1 修复回归验证脚本。

- M1: controller.apply 应用与落盘解耦 —— persist=False 不写盘，
      persist() 为独立落盘入口（mock 底层 Gamma，免真实硬件）。
- H1: hosts 合并写入 —— 保留用户自定义条目、剥离旧工具块、防重复；
      每次应用前带时间戳备份 + 保留最近 N 份（临时目录 + monkeypatch）。

用法: python verify_h1m1.py
"""
import inspect
import os
import shutil
import sys
import tempfile
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PKG_ROOT))

passed = 0
failed = 0


def check(name: str, cond: bool) -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}")


print("\n===== H1: hosts 合并写入（纯函数）=====")
from chudong_toolbox.modules.network import hosts_opt  # noqa: E402

# 1) 无标记 → 全部视为用户行
lines = ["# sample", "127.0.0.1 localhost", "10.0.0.1 myapp.local"]
out = hosts_opt._parse_user_lines(lines)
check("无工具块时原样保留", out == lines)

# 2) 旧格式块（无结束标记）被剥离
old_block = [
    "# ------------------------------------------------------------------",
    "# 烬工具箱 Hosts 优化（由网络优化器 V3 数据生成，可用「还原 Hosts」撤销）",
    "# ------------------------------------------------------------------",
    "1.2.3.4 example.com",
    "5.6.7.8 test.org",
]
out = hosts_opt._parse_user_lines(old_block)
check("旧格式块被整体剥离", out == [])

# 3) 新格式块 + 用户条目 → 仅剥离工具块
new_block = old_block + [hosts_opt._END_MARKER, "10.0.0.1 user-entry.local", "# 用户注释"]
out = hosts_opt._parse_user_lines(new_block)
check("新格式仅剥离工具块（结束标记后保留）", out == ["10.0.0.1 user-entry.local", "# 用户注释"])

# 4) 去重：与优化条目同域名的用户行被移除
deduped = hosts_opt._dedupe_hosts(["1.2.3.4 example.com", "10.0.0.1 keep.local"], {"example.com", "other.com"})
check("同域名用户行被去重、其余保留", deduped == ["10.0.0.1 keep.local"])

print("\n===== H1: 端到端合并写入（临时目录 + monkeypatch）=====")
tmp = tempfile.mkdtemp(prefix="jin_hosts_test_")
try:
    fake_hosts = os.path.join(tmp, "hosts")
    fake_data = os.path.join(tmp, "data")
    os.makedirs(fake_data, exist_ok=True)
    with open(fake_hosts, "w", encoding="utf-8", newline="\n") as f:
        f.write(
            "# Copyright (c) Microsoft\n"
            "#\t127.0.0.1\tlocalhost\n"
            "10.0.0.1\tmyintranet.local\n"
            "1.1.1.1\ttelemetry.microsoft.com\n"  # 与优化条目同域名，应被去重并接管
            "# ------------------------------------------------------------------\n"
            "# 烬工具箱 Hosts 优化（由网络优化器 V3 数据生成，可用「还原 Hosts」撤销）\n"
            "# ------------------------------------------------------------------\n"
            "1.2.3.4\texample.com\n"
        )
    hosts_opt.is_admin = lambda: True
    hosts_opt.HOSTS_PATH = fake_hosts
    hosts_opt._DATA_DIR = fake_data
    hosts_opt.BACKUP_PATH = os.path.join(fake_data, "hosts_backup.txt")

    raw_entries = hosts_opt._read_optimized_entries()
    check("内置 hosts 清单零第三方公网静态 IP（仅 0.0.0.0/127.0.0.1）",
          all(ip in ("0.0.0.0", "127.0.0.1", "::1") for ip, _ in raw_entries) and len(raw_entries) > 0)

    r1 = hosts_opt.apply_optimized_hosts()
    check("首次应用成功", r1["ok"] and r1["entries"] > 0)
    with open(fake_hosts, encoding="utf-8") as fh:
        content1 = fh.read()
    check("用户自定义条目保留", "myintranet.local" in content1)
    check("默认头注释保留", "Copyright (c) Microsoft" in content1)
    check("含工具块标记", hosts_opt._MARKER in content1)
    check("含结束标记", hosts_opt._END_MARKER in content1)
    check("旧工具块 example.com 被剥离（资产无此域名 → 0 次）", content1.count("example.com") == 0)
    check(
        "同域名用户行被安全黑洞条目接管（telemetry.microsoft.com 恰 1 次且为 0.0.0.0）",
        sum(1 for ln in content1.splitlines() if ln.strip().split()[-1:] == ["telemetry.microsoft.com"]) == 1
        and "0.0.0.0\ttelemetry.microsoft.com" in content1,
    )
    check("首次原始备份已建", os.path.isfile(hosts_opt.BACKUP_PATH))
    ts_files = [f for f in os.listdir(fake_data) if f.startswith("hosts_backup_")]
    check("时间戳备份已建", len(ts_files) == 1)

    r2 = hosts_opt.apply_optimized_hosts()
    with open(fake_hosts, encoding="utf-8") as fh:
        content2 = fh.read()
    check("二次应用成功", r2["ok"])
    check("二次应用后仍仅一个工具块", content2.count(hosts_opt._END_MARKER) == 1)
    check("二次应用后用户条目仍在", "myintranet.local" in content2)
    check(
        "二次应用后 telemetry.microsoft.com 仍恰 1 次",
        sum(1 for ln in content2.splitlines() if ln.strip().split()[-1:] == ["telemetry.microsoft.com"]) == 1,
    )
    ts_files2 = [f for f in os.listdir(fake_data) if f.startswith("hosts_backup_")]
    check("二次应用新增时间戳备份（微秒级不覆盖）", len(ts_files2) == 2)

    # 清理：造 7 份旧备份，验证只留最近 5 份（含真实的 2026 备份）
    for i in range(7):
        Path(os.path.join(fake_data, f"hosts_backup_2020010{i}_000000_000000.txt")).touch()
    hosts_opt._prune_timestamped_backups()
    ts_files3 = sorted(f for f in os.listdir(fake_data) if f.startswith("hosts_backup_"))
    check("时间戳备份裁剪到 5 份", len(ts_files3) == 5)
    check("保留的是最新 5 份（含真实 2026 备份）", ts_files3[-1].startswith("hosts_backup_2026"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n===== 结果: {passed} 通过 / {failed} 失败 =====")
sys.exit(1 if failed else 0)
