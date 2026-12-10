"""tweaks 的懒导入自声明（四期 P4 打包图机制）。

目标不叫 panel/engine（自动派生不覆盖），由所在模块在此点名认领；
build.spec 按同一 AST 规则收进 hiddenimports，`tests/verify_cli_imports_packaged.py`
按同一规则核对覆盖宇宙与死条目。声明了却无人懒导入 = 死条目（不许当注释用）。
"""
LAZY_IMPORTS = (
    "chudong_toolbox.modules.tweaks.cleanup",
    "chudong_toolbox.modules.tweaks.system_tools",
    "chudong_toolbox.modules.backup_ownership",
    "chudong_toolbox.modules.experience.panel",
    "chudong_toolbox.modules.backend.panel",
    "chudong_toolbox.modules.services.panel",
)
