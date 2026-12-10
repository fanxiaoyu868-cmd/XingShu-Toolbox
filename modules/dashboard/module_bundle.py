"""dashboard 的懒导入自声明（四期 P4 打包图机制）。

目标不叫 panel/engine（自动派生不覆盖），由所在模块在此点名认领；
build.spec 按同一 AST 规则收进 hiddenimports，`tests/verify_cli_imports_packaged.py`
按同一规则核对覆盖宇宙与死条目。声明了却无人懒导入 = 死条目（不许当注释用）。
⚠ 必须点名具体子模块：只声明 usecases 包名满足不了 is_covered 的子项证据推导。
"""
LAZY_IMPORTS = (
    "chudong_toolbox.modules.dashboard.tools_center",
    "chudong_toolbox.modules.dashboard.usecases.panel_view",
    "chudong_toolbox.modules.dashboard.usecases.quick_tools",
    "chudong_toolbox.modules.dashboard.usecases.risk_notice",
    "chudong_toolbox.modules.dashboard.usecases.rollback_view",
    "chudong_toolbox.modules.dashboard.ab_score",
    "chudong_toolbox.modules.dashboard.effect_ab",
    "chudong_toolbox.modules.dashboard.net_latency",
    "chudong_toolbox.modules.health.verify_audit",
    "chudong_toolbox.modules.scenes.preview_ui",
    "chudong_toolbox.modules.gamesession.library_scan",
)
