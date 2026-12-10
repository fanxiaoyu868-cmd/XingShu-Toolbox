"""反馈模块走查（v1.2.5+）：引擎级功能验证（临时目录，不触碰真实数据）。

覆盖：增/查/删/清空往返、三格式渲染、原子写残留、损坏 JSON 行为、
     面板离屏实例化冒烟（导入链 + 控件构建）。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

PASS, FAIL = [], []
log = lambda *a: print(*a, flush=True)


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    log(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


from chudong_toolbox.modules.feedback import store  # noqa: E402

# --- 重定向数据目录到临时目录（绝不触碰真实 %LOCALAPPDATA%\烬工具箱）---
tmp = tempfile.mkdtemp(prefix="fb_walk_")
store._DATA_DIR = tmp
log(f"数据目录重定向: {tmp}")

# 1. 增 + 查往返
r1 = store.add_report("错误", "测试崩溃", "复现步骤：启动→点刷新→闪退", "C:/shots/a.png")
r2 = store.add_report("异常", "", "")  # 无标题无详情也允许（面板已拦截，引擎层宽容）
r3 = store.add_report("非法类型", "x", "y")  # 非法类型应归为「其他」
loaded = store.load_reports()
check("增+查往返（3 条落盘）", len(loaded) == 3, f"n={len(loaded)}")
check("id 唯一", len({r["id"] for r in loaded}) == 3)
check("非法类型归「其他」", r3["type"] == "其他", r3["type"])
check("空标题保留空串", r2["title"] == "")
check("字段齐全", all(set(r) >= {"id", "created_at", "type", "title", "detail", "screenshot"} for r in loaded))

# 2. 三格式渲染
md = store.render_reports(loaded, "Markdown", "希望增加暗色主题记忆")
js = store.render_reports(loaded, "JSON", "希望增加暗色主题记忆")
plain = store.render_reports(loaded, "纯文本", "")
check("Markdown 含标题与反馈", "# 星枢工具箱 反馈与错误报告" in md and "## 用户反馈" in md and "测试崩溃" in md)
check("Markdown 含截图路径", "C:/shots/a.png" in md)
try:
    payload = json.loads(js)
    check("JSON 可解析且结构完整", payload["tool"] == "星枢工具箱" and len(payload["reports"]) == 3 and payload["feedback"])
except Exception as exc:  # noqa: BLE001
    check("JSON 可解析且结构完整", False, str(exc))
check("纯文本分隔符渲染", "=" * 40 in plain and "[错误] 测试崩溃" in plain)
check("非法格式回退纯文本", "反馈与错误报告" in store.render_reports(loaded, "Bogus", ""))

# 3. 原子写：无 .tmp 残留
check("无 .tmp 残留", not any(f.endswith(".tmp") for f in os.listdir(tmp)), str(os.listdir(tmp)))

# 4. 删除单条 + 清空
store.delete_report(r1["id"])
after_del = store.load_reports()
check("删除指定 id", len(after_del) == 2 and r1["id"] not in {r["id"] for r in after_del})
store.clear_reports()
check("清空", store.load_reports() == [])

# 5. 损坏 JSON 行为（已知风险路径演示：损坏→[]→下次保存覆盖）
p = store.reports_path()
with open(p, "w", encoding="utf-8") as fh:
    fh.write("{corrupted!!")
check("损坏 JSON → 空列表（不抛异常）", store.load_reports() == [])
store.add_report("错误", "after-corrupt", "")
check("损坏后新增会覆盖旧文件（已知数据抹除路径）",
      len(store.load_reports()) == 1 and store.load_reports()[0]["title"] == "after-corrupt")

# 6. 面板离屏实例化冒烟（导入链 + 控件构建 + 私有名 _DATA_DIR 引用）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from chudong_toolbox.modules.feedback.panel import FeedbackPanel
    store._DATA_DIR = tmp  # 面板构建即 load_reports
    panel = FeedbackPanel()
    labels = [w.text() for w in panel.findChildren(type(panel)) if False]  # noqa
    from PySide6.QtWidgets import QLabel, QListWidget, QComboBox, QPushButton
    n_lbl = len(panel.findChildren(QLabel))
    n_list = len(panel.findChildren(QListWidget))
    combos = [c.currentText() for c in panel.findChildren(QComboBox) if c.currentText()]
    btns = [b.text() for b in panel.findChildren(QPushButton)]
    check("面板离屏实例化", n_lbl > 0 and n_list == 1)
    check("类型/格式/范围三个下拉", len(combos) >= 3, str(combos))
    check("按钮齐全（保存/删除/清空/导出/复制/模板）",
          any("保存" in b for b in btns) and any("删除" in b for b in btns)
          and any("清空" in b for b in btns) and any("导出" in b for b in btns)
          and any("复制" in b for b in btns) and any("模板" in b for b in btns))
    info = panel._system_info_text()
    check("环境信息采集（含版本/权限/目录）", info.startswith("星枢工具箱版本：v") and "管理员权限" in info and "数据目录" in info, info.replace("\n", " | "))
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check("面板离屏实例化", False, str(exc))

# 清理
import shutil
shutil.rmtree(tmp, ignore_errors=True)

log(f"\nSUMMARY pass={len(PASS)} fail={len(FAIL)}")
sys.exit(0 if not FAIL else 2)
