"""列出注册表 28 项当前状态，供判断「补充哪些注册表优化」。
对比基准：抽验前快照非默认 20 项（前 6 已知：禁用全屏优化/关闭Xbox Game Bar/
启用游戏模式/启用HAGS/启用大系统缓存/关闭内存压缩）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

from chudong_toolbox.modules.tweaks import registry_tweaks  # noqa: E402

print("=== 注册表 28 项当前状态 ===")
for d in registry_tweaks.REGISTRY_TWEAKS:
    print(f"  {d.name}: {d.read().get('state')}")

# 已知的抽验前非默认前 6 项
known_prev = {"禁用全屏优化", "关闭 Xbox Game Bar 录制", "启用 Windows 游戏模式",
              "启用硬件加速 GPU 调度", "启用大系统缓存", "关闭内存压缩"}
print("\n=== 抽验前已知非默认项当前状态 ===")
for d in registry_tweaks.REGISTRY_TWEAKS:
    if d.name in known_prev:
        print(f"  {d.name}: {d.read().get('state')}")

# 当前所有非默认项
nondef = [d.name for d in registry_tweaks.REGISTRY_TWEAKS
          if any(k in str(d.read().get("state", ""))
                 for k in ("已优化", "已自定义", "已禁用", "已启用"))]
print(f"\n当前非默认共 {len(nondef)} 项:")
print("  " + " | ".join(nondef))