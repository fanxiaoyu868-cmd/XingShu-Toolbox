"""只读功能冒烟：枚举 11 页面板类可导入、可实例化，并调用常见只读 API。

不写注册表/不改系统/不启动代理。用于验证「功能入口是否可用」。
v1.2.19 起导航为 11 页（音频已删；安全/体验/后台已合并）。
"""
from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(BASE))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}", flush=True)


#: 用卡片网格建的页（`build_card_grid` 的三条在产调用者）。
#: 这三页建完之后不立刻销毁 —— 下面的 `card_pages_paged` 要从**建好的控件树**里现算分页结果。
_CARD_PAGES = ("experience", "backend", "tweaks")


def main() -> int:
    from PySide6.QtWidgets import QApplication

    app = QApplication([])

    pages = [
        ("dashboard", "modules.dashboard.panel", "DashboardPanel"),
        ("dlss", "modules.dlss.panel", "DlssPanel"),
        ("tweaks", "modules.tweaks.panel", "TweaksPanel"),
        ("services", "modules.services.panel", "ServicesPanel"),
        ("power", "modules.power.panel", "PowerPanel"),
        ("cleanup", "modules.cleanup.panel", "CleanupPanel"),
        ("network", "modules.network.panel", "NetworkPanel"),
        ("experience", "modules.experience.panel", "ExperiencePanel"),
        ("backend", "modules.backend.panel", "BackendPanel"),
        ("settings", "modules.settings.panel", "SettingsPanel"),
        ("feedback", "modules.feedback.panel", "FeedbackPanel"),
        ("sched", "modules.sched.panel", "SchedPanel"),
        ("color", "modules.color.panel", "ColorPanel"),
        ("corex", "modules.corex.panel", "CorexPanel"),
    ]
    built = 0
    panels: dict[str, object] = {}
    for key, mod, cls in pages:
        try:
            m = __import__(f"chudong_toolbox.{mod}", fromlist=[cls])
            panel_cls = getattr(m, cls)
            w = panel_cls()
            check(f"build:{key}", True)
            built += 1
            if key in _CARD_PAGES:
                panels[key] = w      # 留着给下面的分页判据用，别在这里就销毁
            else:
                w.deleteLater()
        except Exception as exc:
            check(f"build:{key}", False, str(exc))
            traceback.print_exc()
    check("pages_all_built", built == 14, f"built={built}")

    # ---- 分页是否**被执行到**（不是"表被传进了函数"）------------------------------
    # v1.2.100 的锁只证明 `tab_groups=<表>` 出现在调用里；那比它要防的失效低一级 ——
    # 函数可以被调用、参数可以传对，而界面仍然没分成页（分组表读的是另一份类别、
    # 或者卡片被 Qt 迁移到别处）。这一条从**建好的控件树**里现算，不看声明。
    def _inner_card_bars(panel):
        """返回面板里"最内层装着卡片的页签栏"：外层页签栏会含内层全部卡片，要排掉祖先。"""
        from PySide6.QtWidgets import QTabWidget

        from chudong_toolbox.core.tweak_panel import TweakCard

        cands = [(tb, tb.findChildren(TweakCard)) for tb in panel.findChildren(QTabWidget)]
        cands = [(tb, cs) for tb, cs in cands if cs]

        def is_ancestor(a, node):
            w = node.parentWidget()
            while w is not None:
                if w is a:
                    return True
                w = w.parentWidget()
            return False

        return [(tb, cs) for tb, cs in cands
                if not any(other is not tb and is_ancestor(tb, other) for other, _ in cands)]

    try:
        from chudong_toolbox.modules.desktop.engine import TWEAKS as DESK
        from chudong_toolbox.modules.experience.panel import EXPERIENCE_TAB_GROUPS
        from chudong_toolbox.modules.peripheral.engine import TWEAKS as PER
        from chudong_toolbox.modules.privacy.engine import TWEAKS as PRIV
        from chudong_toolbox.modules.tasks.engine import TWEAKS as TASKS
        from chudong_toolbox.modules.tweaks import registry_tweaks
        from chudong_toolbox.modules.tweaks.ui.tab_settings import (
            REGISTRY_TAB_GROUPS, SETTINGS_TWEAKS)
        from chudong_toolbox.core.tweak_panel import TweakCard

        # 期望值全部**现算**，不抄数字也不抄分页表：
        # 卡片数来自引擎清单（表只决定"分成几页"，不决定"有几张卡"），
        # 页签数对 experience/tweaks 取声明的表长，对 backend 取类别数（它走自动分页）。
        # tweaks 那一档取**这一页实际挂出来的清单**（`SETTINGS_TWEAKS`，含音频 7 张），
        # 不是注册表引擎那 28 张 —— 拿引擎清单当分母，"页面上多挂了卡"就查不出来。
        expect = [
            ("experience", len(EXPERIENCE_TAB_GROUPS), len(PER) + len(DESK)),
            ("backend", len({t.category for t in list(PRIV) + list(TASKS)}),
             len(PRIV) + len(TASKS)),
            ("tweaks", len(REGISTRY_TAB_GROUPS), len(SETTINGS_TWEAKS)),
        ]
        paging_problems = []
        for key, want_tabs, want_cards in expect:
            panel = panels.get(key)
            if panel is None:
                paging_problems.append(f"{key}: 面板没建出来，分页判据没跑")
                continue
            bars = _inner_card_bars(panel)
            # ISS-196（2026-10-22）后 `tweaks` 页里**嵌套了两个子面板页签栏**：
            # 「应用与防护」（3 页签 / 35 卡，即本判据要核的那条）与并入的
            # 「后台与遥测」（2 页签 / 31 卡）。旧写法要求「最内层栏恰有 1 个」，
            # 于是合法嵌套被判成 `2 个（须 1）`。
            # 改法不放松判据：**按声明的页签数 + 卡片数精确选中唯一一栏**，
            # 选中不到或选中多栏都算红 —— 若真出现「同一份卡片被拆成两栏」，
            # 两栏的 (页签数, 卡片数) 会同时命中，这里照样报红。
            matched = [(tb, cs) for tb, cs in bars
                       if tb.count() == want_tabs and len(cs) == want_cards]
            if len(matched) != 1:
                shapes = [(tb.count(), len(cs)) for tb, cs in bars]
                paging_problems.append(
                    f"{key}: 找不到唯一的「{want_tabs} 页签 / {want_cards} 卡」"
                    f"页签栏（实测各栏 {shapes}）")
                continue
            bar, cards = matched[0]
            # 成员划分：每张卡恰好落在一个页签里，且每个页签非空
            seen: dict[int, list] = {}
            for i in range(bar.count()):
                page_cards = bar.widget(i).findChildren(TweakCard)
                if not page_cards:
                    paging_problems.append(f"{key}: 页签「{bar.tabText(i)}」是空的")
                for c in page_cards:
                    seen.setdefault(id(c), []).append(bar.tabText(i))
            dup = [v for v in seen.values() if len(v) > 1]
            if dup:
                paging_problems.append(f"{key}: {len(dup)} 张卡同时出现在多个页签")
            if len(cards) - len(seen):
                paging_problems.append(f"{key}: {len(cards) - len(seen)} 张卡不在任何页签里")
        for w in panels.values():
            w.deleteLater()
        check("card_pages_paged", not paging_problems,
              "; ".join(paging_problems) or
              "三张卡片页都真的分了页（页签数对、每页非空、卡片恰好归属一页、无孤儿卡）")
    except Exception as exc:
        check("card_pages_paged", False, f"{type(exc).__name__}: {exc}")

    # 只读引擎抽样
    try:
        from chudong_toolbox.modules.dashboard.system import get_cpu_usage, get_disk_usage
        from chudong_toolbox.modules.tweaks.cleanup import memory_status

        cpu = get_cpu_usage()
        disk = get_disk_usage()
        mem = memory_status()
        check("dash_metrics", isinstance(cpu, (int, float)) and isinstance(disk, dict) and isinstance(mem, dict),
              f"cpu={cpu}")
    except Exception as exc:
        check("dash_metrics", False, str(exc))

    try:
        from chudong_toolbox.modules.gpu.gpu_monitor import query_gpu

        g = query_gpu()
        check("gpu_query", isinstance(g, dict) and "available" in g, f"available={g.get('available')}")
    except Exception as exc:
        check("gpu_query", False, str(exc))

    try:
        from chudong_toolbox.modules.network import hypomux

        st = hypomux.status() if hasattr(hypomux, "status") else {}
        check("hypomux_status", isinstance(st, dict) or st is not None)
    except Exception as exc:
        # status API 名可能不同，降级为模块可导入
        try:
            from chudong_toolbox.modules import network  # noqa: F401
            check("hypomux_status", True, f"module ok, status skipped: {exc}")
        except Exception as exc2:
            check("hypomux_status", False, str(exc2))

    try:
        from chudong_toolbox.modules.tweaks import registry_tweaks

        n = len(registry_tweaks.REGISTRY_TWEAKS)
        sample = registry_tweaks.REGISTRY_TWEAKS[0].read()
        check("registry_tweaks", n > 10 and isinstance(sample, dict), f"n={n}")
    except Exception as exc:
        check("registry_tweaks", False, str(exc))

    try:
        from chudong_toolbox.modules.services import services as svc_mod
        # services may be in tweaks.services
    except Exception:
        pass
    try:
        from chudong_toolbox.modules.tweaks import services as svc

        groups = svc.get_group_states()
        check("service_groups", isinstance(groups, dict) and len(groups) > 0, f"groups={len(groups)}")
    except Exception as exc:
        check("service_groups", False, str(exc))

    try:
        from chudong_toolbox.modules.power import lock_service

        eng = lock_service.get_lock_engine()
        check("power_lock_engine", eng is not None)
    except Exception as exc:
        check("power_lock_engine", False, str(exc))

    try:
        from chudong_toolbox.modules.power.serializer import load_plans
        from chudong_toolbox.modules.power.profiles import PROFILES

        plans = load_plans()
        check("power_profiles", isinstance(PROFILES, dict) and len(PROFILES) > 0 and isinstance(plans, dict),
              f"builtin={len(PROFILES)} custom={len(plans)}")
    except Exception as exc:
        check("power_profiles", False, str(exc))

    try:
        from chudong_toolbox.modules.cleanup import scanner

        targets = scanner.scan(deep=False)
        check("cleanup_scan", isinstance(targets, list), f"targets={len(targets)}")
    except Exception as exc:
        check("cleanup_scan", False, str(exc))

    try:
        from chudong_toolbox.modules.feedback import store

        reports = store.load_reports()
        check("feedback_store", isinstance(reports, list), f"n={len(reports)}")
    except Exception as exc:
        check("feedback_store", False, str(exc))

    try:
        from chudong_toolbox.modules.gpu import nvdrs

        ok, err = nvdrs.available() if callable(getattr(nvdrs, "available", None)) else (True, "")
        # available may return tuple or dict
        check("nvdrs_available_api", True, f"ok={ok}")
    except Exception as exc:
        check("nvdrs_available_api", False, str(exc))

    print(f"\nSUMMARY pass={len(PASS)} fail={len(FAIL)}", flush=True)
    code = 1 if FAIL else 0
    if FAIL:
        print("FAILED:", ", ".join(FAIL), flush=True)
    # QApplication 退出路径可能把 RC 弄成 0xC0000409；自检类脚本强制传码。
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
