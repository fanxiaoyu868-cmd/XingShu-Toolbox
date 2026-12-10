"""验证服务域合并 + 电源能力迁移（临时脚本，不入库）。"""
import os
import subprocess
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jin_svc_")
os.environ["LOCALAPPDATA"] = TMP  # 必须在导入前设置（备份路径在导入期求值）

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

from chudong_toolbox.modules.tweaks import services as svc  # noqa: E402
from chudong_toolbox.modules.power import powercfg  # noqa: E402

results = []


def check(label, cond):
    results.append((label, bool(cond)))
    print(f"   [{'PASS' if cond else 'FAIL'}] {label}")


FAKE = "NonExistentSvc_JinTest_9X"

print("=" * 70)
print("1) sc 令牌修复验证（核心 Bug）")
# 关键区分：中文令牌 -> "无效 start= 域"；英文令牌 -> 进入服务查找，报"服务未安装"
# 判据与编码无关：1060 = "指定的服务未安装"。只有令牌被 sc 接受后才会走到
# OpenService 并返回 1060；令牌非法时会在解析阶段被拒、不含 1060。
# （控制台 GBK/UTF-8 转码会打乱中文提示，故不能用中文串做断言。）
try:
    print("   --- 旧行为（中文令牌）---")
    r_bad = subprocess.run(["sc", "config", FAKE, "start=", "禁用"],
                           capture_output=True, text=True, encoding="utf-8", errors="ignore")
    bad_out = (r_bad.stdout or "") + (r_bad.stderr or "")
    check("中文令牌未进入服务查找（复现旧 Bug）", "1060" not in bad_out)

    print("   --- 新行为（英文令牌）---")
    r_ok = subprocess.run(["sc", "config", FAKE, "start=", "disabled"],
                          capture_output=True, text=True, encoding="utf-8", errors="ignore")
    ok_out = (r_ok.stdout or "") + (r_ok.stderr or "")
    check("英文令牌进入服务查找（令牌已被接受）", "1060" in ok_out)
except Exception as exc:
    # 受限环境（沙箱 Program Blacklist、组策略、无权限）会禁止启动 sc.exe —— 这是
    # **环境问题，不是代码缺陷**。依本仓惯例（见 verify_nvdrs.py 处理驱动写入封锁：
    # 环境不支持时 SKIP 而非误报为 FAIL），此处降级为「命令构造验证」，
    # 仍覆盖该 Bug 的修复要点：拼装 sc 命令必须使用**英文**令牌。
    print(f"   [SKIP] 无法启动 sc.exe（{type(exc).__name__}）—— 环境限制，非代码缺陷")
    print("          降级为命令构造验证（仍覆盖『必须用英文令牌』这一修复要点）。")
    print("          如需真实往返验证：Security Center → Command Security →")
    print("          Program Blacklist 移除 sc.exe 后重跑本节。")
    _captured = {}
    _real_run_sc = svc._run_sc

    def _spy_run_sc(args):          # 捕获真实拼装结果，不落地执行
        _captured["args"] = list(args)
        return (1060, "", "")       # 伪造成「令牌已接受、服务未安装」

    svc._run_sc = _spy_run_sc
    try:
        svc._set_start_type(FAKE, "disabled")
    finally:
        svc._run_sc = _real_run_sc
    _args = _captured.get("args", [])
    _joined = " ".join(_args)
    check("拼装为 sc config <name> start= disabled（英文令牌）",
          _args == ["config", FAKE, "start=", "disabled"])
    check("拼装参数全为 ASCII（不含中文令牌「禁用」）", bool(_joined) and _joined.isascii())

print()
print("2) 数值 -> 令牌映射完整性")
check("_NUM_TO_MODE 覆盖 0-4", set(svc._NUM_TO_MODE) == {0, 1, 2, 3, 4})
check("4 -> disabled（禁用）", svc._NUM_TO_MODE[4] == "disabled")
check("2 -> auto（自动）", svc._NUM_TO_MODE[2] == "auto")
check("3 -> demand（手动）", svc._NUM_TO_MODE[3] == "demand")
# 非法数值应被拒绝且不拼出命令
msg = svc.set_start_type(FAKE, 99)
check("非法启动类型被拦截（不执行 sc）", "不支持" in msg)

print()
print("3) 单项服务备份持久化（修复『重启即丢失』）")
backup_file = os.path.join(TMP, "烬工具箱", "services_backup.json")
check("初始无备份文件", not os.path.exists(backup_file))


class _Fake:
    """用假后端模拟 _get_start_type，避免依赖真实服务。"""
    orig = "AUTO_START"

    @staticmethod
    def get(name):
        return _Fake.orig


real_get = svc._get_start_type
svc._get_start_type = lambda name: "AUTO_START"  # 模拟服务存在且为自动
try:
    svc.save_individual_original("FakeSvc")
    check("备份已落盘", os.path.exists(backup_file))
    import json

    with open(backup_file, encoding="utf-8") as fh:
        data = json.load(fh)
    check("单项桶存在", svc._INDIVIDUAL_BUCKET in data)
    check("记录原始值 AUTO_START",
          data[svc._INDIVIDUAL_BUCKET].get("FakeSvc") == "AUTO_START")
    # 重复保存不应覆盖（防止把禁用后的值记为原始值）
    svc._get_start_type = lambda name: "DISABLED"
    svc.save_individual_original("FakeSvc")
    with open(backup_file, encoding="utf-8") as fh:
        data2 = json.load(fh)
    check("重复保存不覆盖原始值（关键）",
          data2[svc._INDIVIDUAL_BUCKET].get("FakeSvc") == "AUTO_START")
finally:
    svc._get_start_type = real_get

print()
print("4) 分组接口保持不变（向后兼容）")
import inspect  # noqa: E402

for fn in ("get_group_states", "apply_group", "restore_group"):
    check(f"{fn} 仍存在", callable(getattr(svc, fn, None)))
# 注意：v1.2.36 新增了第 6 组「游戏机推荐精简」，
# 原「== 5」断言随之过期。改为分别验证「原有 5 组未丢（向后兼容）」与
# 「新增组在位」，语义比单一计数更稳。
check("SERVICE_GROUPS 仍含原有 5 组（向后兼容）",
      {"普通电脑通常用不到的服务", "打印、扫描和传真", "蓝牙设备",
       "VPN、拨号和自动代理", "局域网共享、投屏和热点"} <= set(svc.SERVICE_GROUPS))
check("SERVICE_GROUPS 共 6 组（含 v1.2.36 新增「游戏机推荐精简」）",
      len(svc.SERVICE_GROUPS) == 6 and "游戏机推荐精简" in svc.SERVICE_GROUPS)
sig = inspect.signature(svc.apply_group)
check("apply_group 签名未变 (group_name)", list(sig.parameters) == ["group_name"])

print()
print("5) 电源能力迁移")
check("ensure_ultimate 已迁入 powercfg", callable(getattr(powercfg, "ensure_ultimate", None)))
check("activate_plan 已迁入 powercfg", callable(getattr(powercfg, "activate_plan", None)))
check("ULTIMATE_GUID 常量存在", powercfg.ULTIMATE_GUID == "e9a42b02-d5df-448d-aa00-03f14749eb61")
check("HIGH_PERF_GUID 常量存在", powercfg.HIGH_PERF_GUID == "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c")
# 用不存在的 GUID 调用，应安全返回 ok=False 而不抛异常
res = powercfg.activate_plan("00000000-0000-0000-0000-000000000000")
check("activate_plan 失败时返回 dict 而非抛异常",
      isinstance(res, dict) and res.get("ok") is False and "msg" in res)
check("返回结构为 {ok, msg}", set(res) >= {"ok", "msg"})
check("list_schemes 仍可用", isinstance(powercfg.list_schemes(), list))

print()
print("=" * 70)
failed = [l for l, ok in results if not ok]
print(f"总计 {len(results)} 项，通过 {len(results) - len(failed)}，失败 {len(failed)}")
for l in failed:
    print("   失败:", l)
print("总判定:", "全部通过" if not failed else "存在失败项")
sys.exit(0 if not failed else 1)
