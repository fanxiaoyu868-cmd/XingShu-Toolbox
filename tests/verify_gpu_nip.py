"""验证 modules/gpu 的三角洲 K 模型 / 显卡优化内置预设与 nprofile 路径。"""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jin_nip_")
os.environ["LOCALAPPDATA"] = TMP  # 必须在导入前设置（目录在导入期求值）

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

from chudong_toolbox.modules.gpu import df_presets, nprofile  # noqa: E402

results = []


def check(label, cond):
    results.append((label, bool(cond)))
    print(f"   [{'PASS' if cond else 'FAIL'}] {label}")


print("=" * 70)
print("1) 内置预设表结构（重组后）")
print("   通用目录:", df_presets.nip_user_dir())
print("   K模型目录:", df_presets.df_nip_dir())
check("通用目录位于临时 LOCALAPPDATA 下", df_presets.nip_user_dir().startswith(TMP))
check("K模型目录位于临时 LOCALAPPDATA 下", df_presets.df_nip_dir().startswith(TMP))
check("显卡优化 BUILTIN_NIP 含 Dun极意", any("Dun极意" in n for n in df_presets.BUILTIN_NIP))
check("三角洲 K 模型在 DF_PRESETS（champion 专属）",
      any("K模型" in n for n in df_presets.DF_PRESETS)
      and any("原模型" in n for n in df_presets.DF_PRESETS))
check("K 模型已移出显卡优化通用列表",
      not any("K模型" in n for n in df_presets.BUILTIN_NIP))

print()
print("2) 落盘：显卡优化通用预设（Dun极意 / XOS-低延迟电竞）")
written = df_presets.materialize_builtin_nip()
check(f"写出 {len(written)} 个文件", len(written) == len(df_presets.BUILTIN_NIP))
check("文件确实存在", all(os.path.isfile(p) for p in written))
mtime_before = {p: os.path.getmtime(p) for p in written}
again = df_presets.materialize_builtin_nip()
check("重复调用不覆盖（幂等）", len(again) == len(df_presets.BUILTIN_NIP)
      and all(os.path.getmtime(p) == mtime_before[p] for p in again))

print()
print("3) 落盘：三角洲 K 模型专属预设（champion）")
df_written = df_presets.materialize_df_nip()
check(f"写出 {len(df_written)} 个文件", len(df_written) == 2)
check("K 模型文件落在 dfk 目录", all(os.path.dirname(p) == df_presets.df_nip_dir() for p in df_written))
check("K 模型目录与通用目录不重叠", df_presets.df_nip_dir() != df_presets.nip_user_dir())

print()
print("4) 扫描与解析（显卡优化通用列表）")
found = nprofile.scan_nprofiles()
check(f"扫描到 {len(found)} 个 .nip（>=1）", len(found) >= 1)
for item in found:
    print(f"   - {item['file']}: profiles={item['profiles']} settings={item['settings']}")
dun = next((i for i in found if "Dun极意" in i["file"]), None)
check("Dun极意被解析", dun is not None)
check("Dun极意为 Base Profile", dun is not None and dun["profiles"] == ["Base Profile"])
check("Dun极意含多项设置", dun is not None and dun["settings"] > 0)
check("K 模型不出现在显卡优化扫描列表",
      not any("K模型" in i["file"] for i in found))

print()
print("5) K 模型解析（从 champion 专属落盘读取）")
k_path = next((p for p in df_written if "K模型" in os.path.basename(p)), None)
k_info = nprofile.parse_nprofile(k_path) if k_path else {}
check("K 模型被解析", k_info.get("settings", 0) > 0)
check("K 模型含 14 项设置", k_info.get("settings") == 14)
check("K 模型 profile 名为 Delta Force", k_info.get("profiles") == ["Delta Force"])
b_path = next((p for p in df_written if "原模型" in os.path.basename(p)), None)
b_info = nprofile.parse_nprofile(b_path) if b_path else {}
check("原模型为 0 项设置（用于还原）", b_info.get("settings") == 0)

print()
print("6) 路径修复后的健壮性")
try:
    insp = nprofile.find_inspector()
    check(f"find_inspector 安全返回（本机结果: {insp!r}）", isinstance(insp, str))
except Exception as exc:  # noqa: BLE001
    check(f"find_inspector 不应抛异常（{exc}）", False)

check("扫描目录首项为用户目录", nprofile._NPROFILE_DIRS[0] == df_presets.nip_user_dir())

res = nprofile.apply_nprofile(os.path.join(TMP, "nonexistent.nip"))
check("apply 缺失文件返回结构化错误", res.get("ok") is False and "不存在" in res.get("msg", ""))

print()
print("=" * 70)
failed = [l for l, ok in results if not ok]
print(f"总计 {len(results)} 项，通过 {len(results) - len(failed)}，失败 {len(failed)}")
for l in failed:
    print("   失败:", l)
print("总判定:", "全部通过" if not failed else "存在失败项")
sys.exit(0 if not failed else 1)
