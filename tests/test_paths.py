r"""ISS-056：用户数据目录必须是绝对路径。

约定：本文件必须在任何 `chudong_toolbox` 导入**之前** `import _env_guard`
（AGENTS §3 硬约束 9）。
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401

from chudong_toolbox.core import paths  # noqa: E402


def _env(**over):
    """构造一个 env 字典：值为 None 表示"该变量不存在"。"""
    base = dict(os.environ)
    for k, v in over.items():
        if v is None:
            base.pop(k, None)
        else:
            base[k] = v
    return base


class TestLocalAppdata(unittest.TestCase):
    def test_uses_localappdata_when_present(self):
        from unittest import mock

        with mock.patch.dict(os.environ, _env(LOCALAPPDATA=r"C:\Users\u\AppData\Local"), clear=True):
            self.assertEqual(paths.local_appdata(), r"C:\Users\u\AppData\Local")
            self.assertEqual(paths.app_data_dir(), r"C:\Users\u\AppData\Local\烬工具箱")
            self.assertEqual(paths.fallback_reason(), "", "正常路径不该报兜底")

    def test_empty_value_is_not_a_path(self):
        """`LOCALAPPDATA=""` 是本缺陷最常见的形态——原代码 `or ""` 正好放它过去。"""
        from unittest import mock

        with mock.patch.dict(os.environ, _env(LOCALAPPDATA="", USERPROFILE=r"C:\Users\u"),
                             clear=True):
            v = paths.local_appdata()
        self.assertTrue(os.path.isabs(v), f"空值兜底后仍不是绝对路径：{v!r}")
        self.assertIn("LOCALAPPDATA 缺失", paths.fallback_reason())

    def test_relative_value_is_rejected(self):
        from unittest import mock

        with mock.patch.dict(os.environ, _env(LOCALAPPDATA=r"烬工具箱", USERPROFILE=r"C:\Users\u"),
                             clear=True):
            v = paths.local_appdata()
        self.assertTrue(os.path.isabs(v), f"相对值被照单全收：{v!r}")
        self.assertNotEqual(v, "烬工具箱")

    def test_falls_back_to_userprofile(self):
        from unittest import mock

        with mock.patch.dict(os.environ, _env(LOCALAPPDATA=None, USERPROFILE=r"C:\Users\u"),
                             clear=True):
            self.assertEqual(paths.local_appdata(), r"C:\Users\u\AppData\Local")

    def test_never_relative_even_with_nothing(self):
        """全缺失 + 家目录也取不到：仍必须是绝对路径，且绝不在 CWD 之下。"""
        from unittest import mock

        env = _env(LOCALAPPDATA=None, USERPROFILE=None, HOMEDRIVE=None, HOMEPATH=None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(paths.Path, "home", side_effect=RuntimeError("no home")):
            v = paths.local_appdata()
        self.assertTrue(os.path.isabs(v), f"返回了相对路径 ⇒ 数据会写进 CWD：{v!r}")
        cwd = os.path.realpath(os.getcwd())
        self.assertNotIn(os.path.realpath(v), (cwd, os.path.dirname(cwd)),
                         "数据目录落在工作目录里 ⇒ 换一种启动方式就找不到回滚快照")


class TestSnapshotPathsAbsolute(unittest.TestCase):
    """动态半边：抽查几个**回滚快照**的模块级路径常量。

    为什么抽查而不是只靠静态门禁：这些常量在 import 期求值，静态扫描看不出求值结果。
    快照路径是"改系统前存的原值"所在，写错目录等于丢掉唯一一条还原路径。
    """

    TARGETS = (
        ("chudong_toolbox.modules.color.engine", "_STATE_PATH"),
        ("chudong_toolbox.modules.network.optimizer", "_NET_BACKUP_PATH"),
        ("chudong_toolbox.modules.tweaks.services", "_BACKUP_PATH"),
        ("chudong_toolbox.modules.system.vbs", "_BACKUP_PATH"),
        ("chudong_toolbox.modules.audit.engine", "_DATA_DIR"),
        ("chudong_toolbox.modules.gpu.nvdrs._snapshot", "snapshot_dir"),
    )

    def test_module_level_paths_are_absolute(self):
        import importlib

        for mod_name, attr in self.TARGETS:
            with self.subTest(module=mod_name, attr=attr):
                mod = importlib.import_module(mod_name)
                value = getattr(mod, attr, None)
                self.assertIsNotNone(value, f"{mod_name} 没有 {attr}，属性改名了请同步本测试")
                if callable(value):
                    value = value()
                self.assertTrue(os.path.isabs(str(value)),
                                f"{mod_name}.{attr} 不是绝对路径：{value!r}")
                self.assertIn(paths.APP_DIR_NAME, str(value),
                              f"{mod_name}.{attr} 不在用户数据目录里：{value!r}")


class TestEnvDir(unittest.TestCase):
    """ISS-057：`LOCALAPPDATA` 那一族的其余成员（APPDATA / TEMP / ProgramData）。"""

    def test_every_known_var_is_absolute_when_missing(self):
        from unittest import mock

        env = _env(APPDATA=None, TEMP=None, TMP=None, ProgramData=None,
                   SYSTEMROOT=None, WINDIR=None, USERPROFILE=r"C:\Users\u")
        with mock.patch.dict(os.environ, env, clear=True):
            for name in ("APPDATA", "TEMP", "ProgramData", "SYSTEMROOT"):
                with self.subTest(var=name):
                    v = paths.env_dir(name)
                    self.assertTrue(os.path.isabs(v), f"{name} 兜底后不是绝对路径：{v!r}")

    def test_appdata_falls_back_under_userprofile_not_home(self):
        r"""危害点：`or expanduser("~")` 会把配置写到 `~/JinToolbox`，
        与正常位置 `%APPDATA%\JinToolbox` 不是同一个目录 ⇒ 用户以为设置全丢了。"""
        from unittest import mock

        with mock.patch.dict(os.environ,
                             _env(APPDATA=None, USERPROFILE=r"C:\Users\u"), clear=True):
            v = paths.env_dir("APPDATA")
        self.assertEqual(v, r"C:\Users\u\AppData\Roaming")
        self.assertNotEqual(v, r"C:\Users\u", "落到家目录就等于换了个配置位置")

    def test_programdata_uses_absolute_literal(self):
        from unittest import mock

        with mock.patch.dict(os.environ, _env(ProgramData=None, USERPROFILE=None), clear=True):
            self.assertEqual(paths.env_dir("ProgramData"), r"C:\ProgramData")

    def test_empty_string_is_not_a_path(self):
        from unittest import mock

        with mock.patch.dict(os.environ, _env(APPDATA="", USERPROFILE=r"C:\Users\u"),
                             clear=True):
            self.assertTrue(os.path.isabs(paths.env_dir("APPDATA")))

    def test_config_path_follows_env_dir(self):
        """`_config_path` 必须走 env_dir —— 这是本族里唯一"读错位置"而非"静默不生效"的一处。

        用 AST 而不是子串：函数上方的注释里合法地写着被禁的旧写法（解释为什么改），
        子串断言会打在散文上假红——这已经是本轮第三次踩同一个坑了。
        """
        import ast
        import inspect

        from chudong_toolbox.core import config as C

        src = inspect.getsource(C._config_path)
        tree = ast.parse(src)
        env_calls = [n for n in ast.walk(tree)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and n.func.attr == "get"
                     and isinstance(n.func.value, ast.Attribute)
                     and getattr(n.func.value.value, "id", "") == "os"]
        self.assertFalse(env_calls,
                         f"配置目录又用回裸 os.environ.get ⇒ ISS-057 复发：{env_calls}")
        names = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name)}
        self.assertIn("env_dir", names, "没走 env_dir")


class TestAppDataPathParts(unittest.TestCase):
    """ISS-202：拼接部件不许逃出用户数据目录。

    校验落在 ``app_data_path(*parts)`` 而不是 ``_abs()`` —— 后者同时被 ``env_dir()``
    用来读 ``C:\\ProgramData`` / ``C:\\Windows``，在那里拒绝对路径会打断既有功能。
    """

    def test_legal_parts_stay_under_app_data_dir(self):
        root = paths.app_data_dir()
        self.assertTrue(os.path.isabs(root))
        self.assertTrue(paths.app_data_path("color_original.json").startswith(root))
        self.assertTrue(paths.app_data_path("txn", "a.json").startswith(root))
        self.assertEqual(paths.app_data_path(), root)

    def test_rejects_traversal_absolute_drive_and_unc(self):
        bad = ("../evil", "a/../../evil", "..\\evil", "a\\..\\..\\evil",
               r"C:\evil", "C:evil", r"\\server\share\x", "//server/share/x", "")
        for part in bad:
            with self.subTest(part=part):
                with self.assertRaises(ValueError):
                    paths.app_data_path(part)

    def test_check_part_is_the_only_guard(self):
        """反证：把校验换成直通后逃逸不再抛 ⇒ 上面的红确实来自 ``_check_part``。"""
        from unittest import mock

        with mock.patch.object(paths, "_check_part", lambda s: s):
            p = paths.app_data_path("../evil")
        self.assertIn("..", p)

    def test_abs_still_accepts_system_paths(self):
        """回归：钉住把校验从 ``_abs`` 挪走后，系统目录能力没被误伤。"""
        self.assertEqual(paths._abs(r"C:\Windows"), r"C:\Windows")
        self.assertEqual(paths._abs(r"\\server\share"), r"\\server\share")
        self.assertEqual(paths._abs("relative"), "")
        self.assertEqual(paths._abs(None), "")


if __name__ == "__main__":
    unittest.main()
