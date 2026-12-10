"""可逆写路径实测：备份→改→还原→再读回（隔离临时对象，不碰用户关键设置）。

覆盖：
1. tweaks.backup_value / restore_value（HKCU 测试键）
2. jsonstore 原子写往返
3. power.serializer.save/load_plans（临时路径 monkeypatch）
4. core.config.set/get（临时 config 路径）

退出码 0=全部通过。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import winreg
from pathlib import Path

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)

PASS, FAIL = [], []
log = lambda *a: print(*a, flush=True)


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    log(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")


def _reg_sub() -> str:
    return r"Software\JinToolboxWriteProbe"


def test_backup_restore_registry() -> None:
    from chudong_toolbox.core import tweaks_kit as engine

    sub = _reg_sub()
    value_name = "ProbeValue"
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub) as hk:
            winreg.SetValueEx(hk, value_name, 0, winreg.REG_DWORD, 111)
    except OSError as exc:
        check("reg_backup", False, f"create key failed: {exc}")
        return

    old_path = engine._BACKUP_PATH
    tmp = Path(tempfile.mkdtemp(prefix="jin_wprobe_")) / "tweaks_backup.json"
    engine._BACKUP_PATH = str(tmp)
    try:
        # 清理可能存在的旧备份条目
        engine._BACKUP_LOCK.acquire()
        try:
            b = engine._load_backup()
            b.pop("probe_tweak", None)
            engine._save_backup(b)
        finally:
            engine._BACKUP_LOCK.release()

        engine.backup_value("probe_tweak", "pv", winreg.HKEY_CURRENT_USER, sub, value_name, winreg.REG_DWORD)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as hk:
            winreg.SetValueEx(hk, value_name, 0, winreg.REG_DWORD, 222)
        ok = engine.restore_value("probe_tweak", "pv")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as hk:
            restored = winreg.QueryValueEx(hk, value_name)[0]
        check("reg_backup_restore", ok and restored == 111, f"restored={restored}")
    except Exception as exc:
        check("reg_backup_restore", False, str(exc))
    finally:
        engine._BACKUP_PATH = old_path
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except OSError:
            pass


def test_serializer_roundtrip() -> None:
    from chudong_toolbox.modules.power import serializer

    tmp = Path(tempfile.mkdtemp(prefix="jin_plan_")) / "power_plans.json"
    old = serializer._PLAN_PATH
    serializer._PLAN_PATH = str(tmp)
    try:
        plans = {"探测模式": {"name": "探测模式", "desc": "t", "params": {"x": 1}}}
        check("plan_save", serializer.save_plans(plans) is True)
        loaded = serializer.load_plans()
        check("plan_load", "探测模式" in loaded)
    except Exception as exc:
        check("plan_roundtrip", False, str(exc))
    finally:
        serializer._PLAN_PATH = old


def test_config_roundtrip() -> None:
    from chudong_toolbox.core import config

    tmp = Path(tempfile.mkdtemp(prefix="jin_cfg_"))
    old_cache = config._cache

    def _path():
        return tmp / "config.json"

    config._config_path = _path  # type: ignore
    config._cache = None
    try:
        config.set_config("accent", "#ff0000")
        check("cfg_set", config.get("accent") == "#ff0000")
        r = config.reset_config()
        check("cfg_reset", r.get("ok") and config.get("accent") != "#ff0000")
        check("cfg_atomic_file", _path().is_file())
    except Exception as exc:
        check("cfg_roundtrip", False, str(exc))
    finally:
        config._cache = old_cache


def test_hosts_backup_exists_or_safe() -> None:
    """hosts 真实写路径风险高：只验证模块可导入 + 原子写辅助可用。"""
    from chudong_toolbox.core.jsonstore import load_json, save_json
    from chudong_toolbox.modules.network import hosts_opt

    d = Path(tempfile.mkdtemp(prefix="jin_hosts_"))
    p = str(d / "t.json")
    save_json(p, {"ok": 1})
    check("hosts_module_and_json", load_json(p) == {"ok": 1} and hasattr(hosts_opt, "apply_optimized_hosts"))


def test_services_backup_roundtrip() -> None:
    """服务分组备份：临时路径读写往返（不碰真实 scm）。"""
    from chudong_toolbox.core.jsonstore import load_json, save_json
    from chudong_toolbox.modules.tweaks import services as svc

    tmp = Path(tempfile.mkdtemp(prefix="jin_svc_")) / "services_backup.json"
    old = svc._BACKUP_PATH
    svc._BACKUP_PATH = str(tmp)
    try:
        data = {"测试组": {"Spooler": "auto"}}
        save_json(str(tmp), data)
        check("svc_backup_load", svc._load_backup() == data)
    except Exception as exc:
        check("svc_backup_roundtrip", False, str(exc))
    finally:
        svc._BACKUP_PATH = old


def test_startup_disabled_roundtrip() -> None:
    """启动项禁用记录：临时文件往返。"""
    from chudong_toolbox.core.jsonstore import load_json, save_json
    from chudong_toolbox.modules.tweaks import startup

    tmp_dir = Path(tempfile.mkdtemp(prefix="jin_start_"))
    tmp = tmp_dir / "startup_disabled.json"
    old = startup._DISABLED_FILE
    startup._DISABLED_FILE = str(tmp)
    try:
        rec = {"registry|HKCU\\Run|Probe": {"name": "Probe", "command": "x", "source": "HKCU\\Run"}}
        save_json(str(tmp), rec)
        loaded = startup._load_disabled()
        check("startup_disabled_roundtrip", loaded.get("registry|HKCU\\Run|Probe", {}).get("name") == "Probe")
    except Exception as exc:
        check("startup_disabled_roundtrip", False, str(exc))
    finally:
        startup._DISABLED_FILE = old


def test_memory_backup_roundtrip() -> None:
    """内存优化备份：临时文件往返。"""
    from chudong_toolbox.core.jsonstore import load_json, save_json
    from chudong_toolbox.modules.tweaks import memory

    tmp = Path(tempfile.mkdtemp(prefix="jin_mem_")) / "memory_backup.json"
    old = memory._BACKUP_FILE
    memory._BACKUP_FILE = str(tmp)
    try:
        memory._BACKUP_DATA = {"large_cache": 0}
        save_json(str(tmp), memory._BACKUP_DATA)
        memory._load_backup()
        check("memory_backup_roundtrip", memory._BACKUP_DATA.get("large_cache") == 0)
    except Exception as exc:
        check("memory_backup_roundtrip", False, str(exc))
    finally:
        memory._BACKUP_FILE = old
        memory._BACKUP_DATA = {}


def main() -> int:
    log("== 可逆写路径探针（隔离临时对象）==")
    test_backup_restore_registry()
    test_serializer_roundtrip()
    test_config_roundtrip()
    test_hosts_backup_exists_or_safe()
    test_services_backup_roundtrip()
    test_startup_disabled_roundtrip()
    test_memory_backup_roundtrip()
    log(f"\nSUMMARY pass={len(PASS)} fail={len(FAIL)}")
    if FAIL:
        log("FAILED:", ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
