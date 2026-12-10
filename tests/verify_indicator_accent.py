"""指示条强调色跟随验证：自定义强调色后 #Indicator 规则应被替换，指示条无内联样式。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from chudong_toolbox.core import theme  # noqa: E402
from chudong_toolbox.core.app import MainWindow  # noqa: E402

app = QApplication([])
theme.set_accent("#ff8800")  # 自定义橙色强调色
theme.apply(app)  # 注入 QSS（含强调色替换）——主流程在 main.py 中先于 MainWindow 调用
win = MainWindow()
win.show()
app.processEvents()

qss = app.styleSheet()
ind = win._indicator
ok_rule = "#Indicator" in qss and "#ff8800" in qss.split("#Indicator")[1][:120]
ok_inline = not ind.styleSheet()  # 无内联硬编码 → 走 QSS
# 默认占位符不应残留在 QSS（apply 应已全部替换）
ok_placeholder = "#4a6cff" not in qss

print(f"QSS 含 #Indicator 规则且为自定义色: {ok_rule}", flush=True)
print(f"指示条无内联样式: {ok_inline}", flush=True)
print(f"QSS 无默认色残留: {ok_placeholder}", flush=True)
# 还原默认强调色，避免污染用户配置
theme.set_accent(theme.DEFAULT_ACCENT)
theme.apply(app)
ok = ok_rule and ok_inline and ok_placeholder
print("RESULT:", "PASS" if ok else "FAIL", flush=True)
sys.stdout.flush()
os._exit(0 if ok else 2)