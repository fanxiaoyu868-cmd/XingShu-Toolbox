"""新核心框架（`core/framework/`）回归。

F1 迁移的正确性判据不是"看起来一样"，而是**与原 `core/app.py` 的字面量逐项相等**：
本文件用 AST 直接读 `app.py` 源码里的 `NAV_GROUPS` / `_page_specs` / `_SEARCH_EXTRA`
三个字面量做等值比对（不导入 `app.py`，避开 PySide6）。

跑法：python tests/test_framework.py ；或经 tests/run_all.py 收集。
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _env_guard  # noqa: E402,F401  # 必须早于任何 chudong_toolbox 导入（ISS-038）

from chudong_toolbox.core.framework import (  # noqa: E402
    RISK_LEVELS,
    PageDescriptor,
    descriptors,
    nav_groups,
    page_count,
    page_specs,
    search_extra,
)

REPO = Path(__file__).resolve().parents[1]
APP_PY = REPO / "core" / "app.py"

# --- golden：2026-10-04 F1 迁移时 app.py 的原始布局（由 AST 从 e21aa49 机械提取，非手抄）---
# ⚠ 2026-10-09 起（ISS-136 重排分组）它**不再断言"当前布局"**，而是「身份守恒」的参照物：
#    重排只许改"怎么分组、什么顺序"，不许顺手改"有哪几页、每页叫什么、副标题与图标
#    是什么、模块类名是什么"。分组本身的契约见 test_nav_group_contract / 布局不变量。
LEGACY_NAV_GROUPS_20261004 = (('总览', (('首页总览', '硬件信息 · 环境摘要', 'dashboard'),)),
 ('性能优化',
  (('显卡与游戏优化', 'DLSS · 驱动预设 · PSO · 显卡伪装', 'dlss'),
   ('应用调度', '亲和性 · 优先级 · CCD', 'sched'),
   ('显卡色彩', 'Gamma Ramp · 数字振动', 'color'))),
 ('系统优化',
  (('系统优化', '注册表 · 内存 · 启动项 · 系统安全', 'tweaks'),
   ('系统服务', '分组预设 · 常见服务 · 完整列表', 'utilities'),
   ('电源方案', '电源中心 · 智能匹配', 'power'),
   ('系统清理', '安全清理临时与缓存', 'cleanup'),
   ('网络加速', 'DNS · TCP · 网卡 · QoS', 'network'))),
 ('体验优化', (('体验微调', '键鼠 · 桌面 · 资源管理器', 'experience'), ('后台与遥测', '隐私 · 权限 · 计划任务', 'backend'))),
 ('工具箱', (('逆向工具箱', '解包 · 导出 · 重打包', 'revkit'),)),
 ('', (('设置', '备份、配置、关于', 'settings'), ('反馈与报告', '记录错误报告 · 导出反馈', 'feedback'))))

#: 2026-10-04 之后**新增**的页面，逐条显式登记（标题 / 副标题 / 图标）。
#: 为什么不直接往上那份 golden 里加一行：那份是从 `e21aa49` 机械提取的**历史事实**，
#: 改它等于伪造历史（同 ISS-133 / ISS-144 的处置：现行事实改成新断言，历史一字不动）。
#: 加一页就往这里加一行；顺手改掉任何一页的标题/副标题/图标，身份守恒那条断言照样红。
ADDED_PAGES_AFTER_20261004 = (
    ('显卡与游戏', 'DLSS · 驱动预设 · 游戏专项 · 色彩', 'dlss'),
    ('电源与调度', '电源方案 · CoreX 智能调度 · MSI 中断与进程锁', 'power'),
    ('系统与去臃肿', '开箱去臃肿 · 系统性能 · 外设桌面 · 启动与右键 · 服务安全', 'tweaks'),
    ('清理与大文件', '安全清理缓存 · C盘大文件透视 · ACE 清理', 'cleanup'),
    ('设置与装机', 'WinGet 装机运行库 · 外观与行为 · 备份与整机迁移', 'settings'),
)

GOLDEN_PAGE_SPECS = (('..modules.dashboard.panel', 'DashboardPanel'),
 ('..modules.corex.panel', 'CorexPanel'),
 ('..modules.dlss.panel', 'DlssPanel'),
 ('..modules.sched.panel', 'SchedPanel'),
 ('..modules.color.panel', 'ColorPanel'),
 ('..modules.tweaks.panel', 'TweaksPanel'),
 ('..modules.services.panel', 'ServicesPanel'),
 ('..modules.power.panel', 'PowerPanel'),
 ('..modules.cleanup.panel', 'CleanupPanel'),
 ('..modules.network.panel', 'NetworkPanel'),
 ('..modules.experience.panel', 'ExperiencePanel'),
 ('..modules.backend.panel', 'BackendPanel'),
 ('..modules.revkit.panel', 'RevKitPanel'),
 ('..modules.settings.panel', 'SettingsPanel'),
 ('..modules.feedback.panel', 'FeedbackPanel'))

GOLDEN_SEARCH_EXTRA = {'显卡与游戏': ['dlss',
             '驱动',
             'nvidia',
             '预设',
             'dll',
             '恢复',
             '游戏',
             'pso',
             '缓存',
             '着色器',
             '三角洲',
             '伪装',
             '显卡型号',
             'K模型',
             'nip',
             '色彩',
             '颜色',
             'gamma',
             '伽马',
             '亮度',
             '对比度',
             '饱和度',
             '数字振动',
             'vibrance',
             'adl',
             'amd',
             '显示器',
             '色温'],
 '电源与调度': ['电源', 'pow', '频率', '计划', '锁', '防漂移', '电池',
            'corex', '调度', '绑核', '大小核', 'msi', '中断'],
 '系统与去臃肿': ['注册表',
            '去臃肿',
            'debloat',
            'copilot',
            'recall',
            '内存',
            '启动项',
            '右键菜单',
            'autoruns',
            '服务',
            '遥测',
            '隐私',
            '外设',
            '键鼠',
            '桌面',
            'defender',
            'appx',
            'edge',
            'win32',
            '清理缓存',
            'vbs',
            '更新',
            '暂停更新',
            'windows update',
            '内存完整性',
            '凭据防护',
            '安全'],
 '清理与大文件': ['清理', '临时', 'winsxs', '回收站', '垃圾',
             '大文件', 'c盘', '磁盘占用', 'wiztree', 'windows.old'],
 '网络加速': ['dns', 'tcp', 'hosts', 'qos', '代理', 'mtu', '网卡', '加速', '延迟', 'hypomux', '聚合'],
 '设置与装机': ['装机',
           'winget',
           '运行库',
           'vc++',
           'directx',
           '.net',
           '主题',
           '日志',
           '备份',
           '还原点',
           '自启动',
           '托盘',
           '重置',
           '反馈',
           '报告',
           '错误',
           '异常',
           '错位',
           'bug',
           '导出',
           '提交',
           'feedback',
           '崩溃',
           'xshub',
           '迁移',
           'pyinstaller',
           'onefile',
           '解包',
           '反编译',
           '重打包',
           'carchive',
           'pyz',
           'pyc',
           'mei',
           'exe',
           '逆向',
           '字节码',
           '拆包',
           '改包'],
 '首页总览': ['gpu', '显卡', '温度', '监控', '导出', '报告', '刷新', '硬件']}

#: v2.2 极简 3 组 7 页导航重构（侧栏收敛，内部按工作台/子页签聚合）。
CURRENT_GROUP_TITLES = ["总览", "硬件加速", "系统维护"]
CURRENT_PAGE_ORDER = ["首页总览",
                      "显卡与游戏", "电源与调度", "网络加速",
                      "系统与去臃肿", "清理与大文件", "设置与装机"]

#: 主动并入中心页签及升级更名的历史页面（保持收藏迁移闭环）。
REMOVED_PAGES_AFTER_20261004 = (
    ('显卡色彩', 'Gamma Ramp · 数字振动', 'color'),
    ('应用调度', '亲和性 · 优先级 · CCD', 'sched'),
    ('反馈与报告', '记录错误报告 · 导出反馈', 'feedback'),
    ('逆向工具箱', '解包 · 导出 · 重打包', 'revkit'),
    ('显卡与游戏优化', 'DLSS · 驱动预设 · PSO · 显卡伪装', 'dlss'),
    ('核心调度台', '意图 · 软绑 · 主线程定核', 'corex'),
    ('电源方案', '电源中心 · 智能匹配', 'power'),
    ('体验微调', '键鼠 · 桌面 · 资源管理器', 'experience'),
    ('系统优化', '注册表 · 内存 · 启动项 · 系统安全', 'tweaks'),
    ('系统服务', '分组预设 · 常见服务 · 完整列表', 'utilities'),
    ('后台与遥测', '隐私 · 权限 · 计划任务', 'backend'),
    ('系统清理', '安全清理临时与缓存', 'cleanup'),
    ('设置', '备份、配置、关于', 'settings'),
)
REMOVED_PAGE_SPECS_AFTER_20261004 = (
    ('..modules.corex.panel', 'CorexPanel'),
    ('..modules.color.panel', 'ColorPanel'),
    ('..modules.sched.panel', 'SchedPanel'),
    ('..modules.experience.panel', 'ExperiencePanel'),
    ('..modules.services.panel', 'ServicesPanel'),
    ('..modules.backend.panel', 'BackendPanel'),
    ('..modules.feedback.panel', 'FeedbackPanel'),
    ('..modules.revkit.panel', 'RevKitPanel'),
)

#: 2026-10-09（ISS-136）那一版布局，固定成**本轮新三条规则的阳性对照**。
#: 它对旧四条全合规（组名唯一、都有标题、不与页名撞、首页在首组），所以当时
#: "旧判据全绿"确实成立 —— 但它仍然有单页组「工具箱」、5 页杂物袋「系统」，
#: 而且把三张 CPU 页拆在两组里。这正是 ISS-137 登记的原话：分类层重排治不了它。
#: 与 `LEGACY_NAV_GROUPS_20261004` 一样是**历史事实**，只许追加、不许改。
LAYOUT_20261009 = (
    ("总览", ("首页总览",)),
    ("游戏与显卡", ("显卡与游戏优化", "显卡色彩", "应用调度", "核心调度台")),
    ("系统", ("系统优化", "系统服务", "电源方案", "系统清理", "后台与遥测")),
    ("网络与体验", ("网络加速", "体验微调")),
    ("工具箱", ("逆向工具箱",)),
    ("偏好与反馈", ("设置", "反馈与报告")),
)

#: 话题簇：簇内页面改的是同一个大域，必须落在同一组里且中间不许插第三页。
TOPIC_CLUSTERS = (
    ("显卡与游戏", "电源与调度", "网络加速"),
    ("系统与去臃肿", "清理与大文件", "设置与装机"),
)
#: 一个组最多装几页。「系统」5 页装了注册表 / 服务 / 电源 / 磁盘清理 / 隐私五种对象，
#: 那就是"不整洁"的量化来源之一（ISS-137 原文）。
MAX_PAGES_PER_GROUP = 4
#: 允许只有一个页的组：只有「总览」—— 首页本来就是独立一屏，不是"没分组"。
SINGLE_PAGE_GROUPS_ALLOWED = ("总览",)


def _as_layout(groups):
    """把任意一份布局收成 `((组标题, (页标题, ...)), ...)`。

    真扫描传 `nav_groups()`（三元组），阳性对照传历史上那份布局的字面量——**两种形状
    先归一再进同一个判据函数**，不然对照与真扫描各走一套逻辑，对照绿就说明不了什么
    （ISS-154 的教训）。
    """
    out = []
    for item in groups:
        title, pages = item[0], item[1]
        names = tuple(p[0] if isinstance(p, tuple) else p for p in pages)
        out.append((title, names))
    return tuple(out)


def layout_violations(groups) -> list[tuple[str, str]]:
    """布局不变量的**唯一判据函数**：返回 `(种类, 明细)` 清单，空 = 合规。

    种类名会被打印出来，对照用例按种类断言（"红点必须点到名字"）。
    """
    layout = _as_layout(groups)
    hits: list[tuple[str, str]] = []
    titles = [g for g, _ in layout]
    flat = [t for _g, items in layout for t in items]
    sizes = {g: len(items) for g, items in layout}

    if not all(str(g).strip() for g in titles):
        bad = [repr(g) for g in titles if not str(g).strip()]
        hits.append(("空组标题", f"侧栏上那几页没有归属：{bad}"))
    if len(titles) != len(set(titles)):
        hits.append(("组名重复",
                     str(sorted({g for g in titles if titles.count(g) > 1}))))
    clash = sorted(set(titles) & set(flat))
    if clash:
        hits.append(("组名撞页名", f"侧栏会出现两行一样的字：{clash}"))
    if not titles or titles[0] != "总览":
        hits.append(("首页组错位", f"第一组是 {titles[:1]}"))
    oversize = {g: n for g, n in sizes.items() if n > MAX_PAGES_PER_GROUP}
    if oversize:
        hits.append(("组过大", f"超过 {MAX_PAGES_PER_GROUP} 页就成了杂物袋：{oversize}"))
    solo = sorted(g for g, n in sizes.items()
                  if n < 2 and g not in SINGLE_PAGE_GROUPS_ALLOWED)
    if solo:
        hits.append(("单页组", f"一个页独占一组等于没分组：{solo}"))
    idx = {t: n for n, t in enumerate(flat)}
    for cluster in TOPIC_CLUSTERS:
        missing = [t for t in cluster if t not in idx]
        if missing:
            hits.append(("簇缺页", f"话题簇 {cluster} 里这些页不见了：{missing}"))
            continue
        pos = sorted(idx[t] for t in cluster)
        if pos[-1] - pos[0] != len(pos) - 1:
            hits.append(("簇被拆", f"话题簇 {cluster} 位置 {pos} 不连续（跨组或被插页）"))
    return hits


def _app_module_names():
    """app.py 里的模块级赋值名（用来确认旧字面量真的没被加回来）。"""
    tree = ast.parse(APP_PY.read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            out.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return out


class TestRegistryGolden(unittest.TestCase):
    """注册表派生的视图：**页身份守恒 + 分组布局契约**。

    golden 由 AST 从提交 e21aa49（切换前的最后一版）机械提取，非手抄：
    手抄真的漏过「首页总览」的 "刷新" 关键词并被当场抓到，所以宁可生成。

    **v1.2.56 重新基线**：新增 sched / color / revkit 三页后，本文件的三个 golden
    与 page_count 已按注册表现值重新生成（仍为机械生成，不手抄）。

    **2026-10-09（ISS-136）分工改了**：分组被重排，所以 golden 不再断言"当前布局"，
    改为断言**重排没有动页身份**；布局本身由下面的契约与不变量守住。
    这样"改分类"和"改页面是什么"两件事各有各的红线，不会互相掩护。
    """

    def test_regroup_kept_page_identity(self):
        """重排只许改"怎么分组 / 什么顺序"，不许改有哪几页、每页叫什么。"""
        def identity(groups):
            return sorted((t, sub, icon)
                          for _g, items in groups for t, sub, icon in items)

        expected = sorted(identity(LEGACY_NAV_GROUPS_20261004)
                          + list(ADDED_PAGES_AFTER_20261004)
                          + list(REMOVED_PAGES_AFTER_20261004))
        expected = sorted(set(expected) - set(REMOVED_PAGES_AFTER_20261004))
        self.assertEqual(identity(nav_groups()), expected,
                         "页的标题/副标题/图标被一次分组重排顺手改掉了 —— "
                         "分组与页身份是两件事，要分开提")
        specs = sorted(set(GOLDEN_PAGE_SPECS)
                       - set(REMOVED_PAGE_SPECS_AFTER_20261004))
        self.assertEqual(sorted(page_specs()), specs,
                         "页的模块/类名被分组重排顺手改掉了")

    def test_nav_group_contract(self):
        self.assertEqual([g for g, _ in nav_groups()], CURRENT_GROUP_TITLES)
        flat = [t for _g, items in nav_groups() for t, _s, _i in items]
        self.assertEqual(flat, CURRENT_PAGE_ORDER)

    def test_nav_layout_invariants(self):
        """现行布局必须零违规；违规种类由 `layout_violations` 点名。"""
        hits = layout_violations(nav_groups())
        self.assertEqual(hits, [], "布局不变量违规：" + "; ".join(f"{k}:{d}" for k, d in hits))

    def test_阳性对照_旧布局必须被同一份判据抓到(self):
        """判据不是装饰：两版历史布局各自必须红，且红的必须是**它当年真违反的那一类**。

        `LEGACY_NAV_GROUPS_20261004`（ISS-136 之前）与 `LAYOUT_20261009`（ISS-136 那一版）
        共用 `layout_violations`，与真扫描同一套逻辑（ISS-154 的教训：对照另写一份
        判断，对照绿了就说明不了真判据有牙）。
        """
        kinds_04 = {k for k, _ in layout_violations(LEGACY_NAV_GROUPS_20261004)}
        # 那一版当年真做错了四件事：空标题尾组、组名与页名逐字相同、5 页杂物袋、单页组
        self.assertLessEqual({"空组标题", "组名撞页名", "组过大", "单页组"}, kinds_04,
                             f"2026-10-04 那版只抓到 {sorted(kinds_04)} —— 判据失明")
        self.assertIn("簇缺页", kinds_04, f"旧版命名未对齐新簇应被抓：{sorted(kinds_04)}")

        kinds_09 = {k for k, _ in layout_violations(LAYOUT_20261009)}
        self.assertLessEqual({"组过大", "单页组", "簇缺页"}, kinds_09,
                             f"2026-10-09 那版实抓 {sorted(kinds_09)}")
        # 反过来说：旧四条它全合规 —— 所以"旧判据全绿"曾经骗过一次"分组已经不乱了"
        self.assertFalse(kinds_09 & {"空组标题", "组名重复", "组名撞页名", "首页组错位"},
                         "旧四条也被违反过 = 这份对照的前提不成立，判据该重写")

    def test_每条规则都要能为它那一类单独红(self):
        """逐条摘掉一条规则看会不会漏 —— 漏了说明那条规则形同虚设。

        与 `verify_test_file_shape` 的"阳性对照必须被同一份解析抓到"同源做法：
        每条合成布局只违反一条，断言违规集合恰好等于它。
        """
        base = _as_layout(nav_groups())
        cases = (
            (("空组标题",), lambda: base[:-1] + (("", base[-1][1]),)),
            (("组名重复",), lambda: base[:-1] + ((base[-2][0], base[-1][1]),)),
            (("组名撞页名",),
             lambda: tuple(("系统与去臃肿", p) if g == "系统维护" else (g, p)
                           for g, p in base)),
            (("首页组错位",), lambda: base[1:] + base[:1]),
            (("单页组",),
             lambda: (("总览", ("首页总览",)),
                      ("硬件加速", ("显卡与游戏", "电源与调度")),
                      ("独立网络", ("网络加速",)),
                      ("系统维护", ("系统与去臃肿", "清理与大文件", "设置与装机")))),
            (("组过大",),
             lambda: (("总览", ("首页总览",)),
                      ("全量大杂烩", ("显卡与游戏", "电源与调度", "网络加速", "系统与去臃肿", "清理与大文件", "设置与装机")))),
            # 互换「网络加速」与「系统与去臃肿」：两组皆满 3 项，但两个簇均被拆开
            (("簇被拆",),
             lambda: (("总览", ("首页总览",)),
                      ("硬件加速", ("显卡与游戏", "电源与调度", "系统与去臃肿")),
                      ("系统维护", ("网络加速", "清理与大文件", "设置与装机")))),
        )
        for expected, build in cases:
            with self.subTest(rule=expected[0]):
                layout = build()
                flat = [t for _g, items in layout for t in items]
                # 合成布局必须只是"同一批页的另一种分法"：少一页/多一页都会让
                # 对照红在错误的理由上（验证回路自己把被测对象过滤掉 = 假绿）。
                self.assertEqual(sorted(flat), sorted(CURRENT_PAGE_ORDER),
                                 f"这份合成对照改动了页面集合，不是纯重排：{flat}")
                got = {k for k, _ in layout_violations(layout)}
                self.assertEqual(got, set(expected),
                                 f"这条合成违规应当只红在 {expected}，实红 {sorted(got)}")

    def test_search_extra(self):
        self.assertEqual(search_extra(), GOLDEN_SEARCH_EXTRA)

    def test_page_count(self):
        #: v2.2 极简 3 组 7 页重构。
        self.assertEqual(page_count(), 7)

    def test_app_py_holds_no_page_literals(self):
        """F1 的绞杀已完成：app.py 只准 import 派生，不得再加回页面字面量。"""
        names = _app_module_names()
        for name in ("NAV_GROUPS", "_SEARCH_EXTRA"):
            src = APP_PY.read_text(encoding="utf-8")
            literal = src.find("%s = {" % name) if name == "_SEARCH_EXTRA"                 else src.find("%s = (" % name)
            with self.subTest(name=name):
                self.assertEqual(literal, -1,
                                 f"app.py 又出现了 {name} 的字面量定义：三处手工对齐会复活")
        self.assertIn("NAV_GROUPS", names)   # 派生绑定仍在（消费点零改动）


class TestRegistryStructure(unittest.TestCase):
    def test_flatten_order_matches_nav(self):
        flat = [p for _g, items in nav_groups() for p in items]
        self.assertEqual([p.title for p in descriptors()], [f[0] for f in flat])

    def test_titles_unique(self):
        titles = [p.title for p in descriptors()]
        self.assertEqual(len(titles), len(set(titles)))

    def test_every_page_declares_real_module_and_class(self):
        """module/cls 不能写错到运行时才炸——但**不许 import 面板**（那会连带拉进
        PySide6 并破坏懒加载），所以用 AST 在源码里找类定义。"""
        base = REPO
        for page in descriptors():
            rel = page.module.lstrip(".")
            self.assertTrue(rel.startswith("modules."), f"{page.title}: {rel}")
            src = base.joinpath(*rel.split(".")).with_suffix(".py")
            self.assertTrue(src.is_file(), f"{page.title}: 模块文件不存在 {src}")
            tree = ast.parse(src.read_text(encoding="utf-8"))
            defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
            self.assertIn(page.cls, defined,
                          f"{rel} 里没有 class {page.cls}（实有 {sorted(defined)[:6]}）")


class TestNoPanelImportAtRegistryTime(unittest.TestCase):
    """F1 的懒加载契约：装配注册表不得把面板（连带 Qt）拉进内存。

    **必须在干净子进程里测**：合跑时 discover 会先 import 兄弟测试模块
    （`test_unit` → `core.theme` → PySide6），本进程 sys.modules 早已含 Qt，
    在进程内断言只会得到假绿/假红（同 ISS-039 的教训：门禁要量对东西）。
    """

    PROBE = (
        "import sys, json;"
        "from chudong_toolbox.core import framework;"
        "framework.page_count();"
        "print(json.dumps({"
        "'panels': [m for m in sys.modules if m.startswith('chudong_toolbox.modules.') "
        "and m.endswith('.panel')],"
        "'qt': [m for m in sys.modules if m.startswith('PySide6')]}))"
    )

    def test_registry_import_pulls_in_no_panels_or_qt(self):
        import json
        import subprocess

        root = REPO.parent                      # 包 chudong_toolbox 的父目录
        r = subprocess.run([sys.executable, "-c", self.PROBE], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", cwd=str(root))
        self.assertEqual(r.returncode, 0, f"探针进程失败：{r.stderr[-400:]}")
        got = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(got["panels"], [], f"registry 导入了面板，启动会变慢：{got['panels']}")
        self.assertEqual(got["qt"], [], f"装配注册表就拉进了 PySide6：{got['qt'][:4]}")


class TestDescriptorGuards(unittest.TestCase):
    """描述符只承载**已核实**的展示事实；风险/提权属动作级，不放页级（见 F2/F3）。"""

    def test_page_has_no_unverified_risk_fields(self):
        for name in ("risk", "requires_admin"):
            with self.subTest(field=name):
                self.assertFalse(
                    hasattr(PageDescriptor, name) or name in PageDescriptor.__dataclass_fields__,
                    f"页级 {name} 字段又回来了：同页混有只读与高危动作，页级标记必然失真")

    def test_risk_levels_known(self):
        self.assertEqual(RISK_LEVELS, ("safe", "medium", "high"))

    def test_keywords_are_hashable_tuples(self):
        for page in descriptors():
            with self.subTest(page=page.title):
                self.assertIsInstance(page.keywords, tuple)
                self.assertTrue(all(isinstance(k, str) and k for k in page.keywords))


class TestWriteTxn(unittest.TestCase):
    """F2 事务层：台账里一整族"假成功 / 无备份写 / 回滚丢备份"缺陷的结构化防线。

    反向验证已做：`test_guard_is_what_refuses_the_write` 证明拦住写入的确实是备份守卫
    本身（同一段代码补上 backup 就照常执行），而不是测试写死的断言。
    """

    def _txn(self, **kw):
        from chudong_toolbox.core.framework.write_txn import WriteTxn

        # 默认注入空审计汇：单测绝不允许落到生产 change_audit.jsonl（ISS-038 教训）。
        kw.setdefault("audit", lambda *a: True)
        return WriteTxn("unit", "probe", **kw)

    def test_guard_is_what_refuses_the_write(self):
        calls = []
        t = self._txn()
        self.assertFalse(t.write("a", lambda: calls.append(1) or True).ok)
        self.assertEqual(calls, [], "未备份却执行了写函数：护栏失效")

        t.backup("a", "original")
        self.assertTrue(t.write("a", lambda: calls.append(1) or True).ok)
        self.assertEqual(calls, [1], "已备份却被拒绝：护栏过严，会误伤正常路径")

    def test_failed_write_rolls_back_applied_in_reverse_order(self):
        events = []
        t = self._txn()
        for name in ("a", "b"):
            t.backup(name, f"orig-{name}")
        t.write("a", lambda: True, restore=lambda: events.append("rb-a") or True)
        t.write("b", lambda: False, restore=lambda: events.append("rb-b") or True)
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertEqual([e.name for e in res.failed], ["b"])
        self.assertEqual(events, ["rb-a"], "只应回滚已成功项，且按逆序")
        self.assertEqual(res.rolled_back, 1)

    def test_read_back_mismatch_is_not_success(self):
        """写进去了但读回不符 = 未落盘，必须报失败（ISS-004/007 同族）。"""
        t = self._txn()
        t.backup("k", 0)
        out = t.write("k", lambda: True, read_back=lambda: 0, expect=1,
                      restore=lambda: True)
        self.assertFalse(out.ok)
        self.assertIn("未落盘", out.detail)
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertEqual(res.applied, 0, "读回不符的项不得计入 applied")

    def test_write_raising_is_counted_not_propagated(self):
        t = self._txn()
        t.backup("k", 0)
        out = t.write("k", lambda: (_ for _ in ()).throw(OSError("disk full")))
        self.assertFalse(out.ok)
        self.assertIn("OSError", out.detail)
        self.assertFalse(t.commit().ok)

    def test_rollback_failure_reported_and_backup_kept(self):
        """回滚失败必须上报且**不清备份**（ISS-026 先写后 pop 的同一口径）。"""
        t = self._txn()
        t.backup("a", 1)
        t.backup("b", 2)
        t.write("a", lambda: True, restore=lambda: False)      # 回滚失败
        t.write("b", lambda: False)                            # 本身失败 → 触发回滚
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertEqual(res.rollback_failed, ["a"])
        self.assertTrue(t.has_backup("a"), "回滚失败后备案被丢：用户再没有恢复路径")
        self.assertIn("回滚失败", res.msg)

    def test_backup_first_value_wins(self):
        """重跑/重启时不得把"上一次改过的值"记成原值（ISS-020 同族）。"""
        t = self._txn()
        t.backup("p", "ORIGINAL")
        t.backup("p", "GAME_PROFILE")
        self.assertEqual(t._backups["p"], "ORIGINAL")

    def test_audit_gets_bool_and_reports_failure(self):
        seen = []
        t = self._txn(audit=lambda c, a, d, ok: seen.append((c, a, d, ok)) or True)
        t.backup("a", 1)
        t.write("a", lambda: True)
        t.commit()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "unit")
        self.assertTrue(seen[0][3])

        seen.clear()
        t2 = self._txn(audit=lambda c, a, d, ok: seen.append(ok) or True)
        t2.backup("a", 1)
        t2.write("a", lambda: False)
        t2.commit()
        self.assertEqual(seen, [False], "失败必须如实落审计，不得假报成功")

    def test_audit_failure_never_changes_write_result(self):
        """审计是旁路：落盘失败不得改写写入结果（也不得把异常抛给面板槽）。"""
        from chudong_toolbox.modules.audit import engine as au

        t = self._txn(audit=None)          # 走默认真实审计路径
        t.backup("a", 1)
        t.write("a", lambda: True)
        with mock.patch.object(au, "log_change",
                               side_effect=OSError("disk full")):
            res = t.commit()
        self.assertTrue(res.ok, "审计失败不应把成功写入改成失败")
        self.assertEqual(res.applied, 1)

    def test_success_msg_preserved_only_on_success(self):
        """`success_msg` 只在全成功时生效：失败时不得再拿它盖住真相。

        存在这个参数是因为很多模块原文案带"只有作者知道的操作后果"（生效时机等），
        迁移时不该被生成式文案吃掉。
        """
        t = self._txn()
        t.backup("a", 1)
        t.write("a", lambda: True)
        res = t.commit(success_msg="已禁用 MPO 多平面叠加，需注销/重启生效")
        self.assertTrue(res.ok)
        self.assertEqual(res.msg, "已禁用 MPO 多平面叠加，需注销/重启生效")

        t2 = self._txn()
        t2.backup("a", 1)
        t2.write("a", lambda: False)
        res2 = t2.commit(success_msg="已禁用 MPO 多平面叠加")
        self.assertFalse(res2.ok)
        self.assertNotIn("已禁用 MPO", res2.msg, "失败时仍把成功文案塞给用户")
        self.assertIn("1 项失败", res2.msg)

    def test_commit_without_failure_applies_all(self):
        t = self._txn(audit=lambda *a: True)
        for n in ("a", "b", "c"):
            t.backup(n, 0)
            t.write(n, lambda: True)
        res = t.commit()
        self.assertTrue(res.ok)
        self.assertEqual(res.applied, 3)
        self.assertEqual(res.rollback_failed, [])
        d = res.as_dict()
        self.assertIsInstance(d["ok"], bool, "返回结构的 ok 必须是布尔（铁律 7）")

    def test_rollback_on_failure_false_skips_rollback(self):
        """`rollback_on_failure=False`：有失败也不回滚已写项（仍如实报 ok=False）。"""
        events = []
        t = self._txn()
        for name in ("a", "b"):
            t.backup(name, 0)
        t.write("a", lambda: True, restore=lambda: events.append("rb-a") or True)
        t.write("b", lambda: False, restore=lambda: events.append("rb-b") or True)
        res = t.commit(rollback_on_failure=False)
        self.assertFalse(res.ok)
        self.assertEqual(res.applied, 1, "已写入项仍计入 applied")
        self.assertEqual(res.rolled_back, 0)
        self.assertEqual(events, [], "rollback_on_failure=False 时不得调用 restore")
        self.assertEqual(res.rollback_failed, [], "未尝试回滚就不得报回滚失败")

    def test_restore_none_counts_as_rollback_failed(self):
        """restore=None 的步：回滚时必须计入 rollback_failed，不得静默跳过。"""
        t = self._txn()
        t.backup("a", 0)
        t.backup("b", 0)
        t.write("a", lambda: True)               # 无 restore 回调
        t.write("b", lambda: True, restore=lambda: True)
        t.backup("fail", 0)
        t.write("fail", lambda: False)           # 失败触发回滚
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertIn("a", res.rollback_failed, "restore=None 的成功项必须进 rollback_failed")
        self.assertNotIn("b", res.rollback_failed, "有 restore 且成功的项不得进 rollback_failed")
        self.assertEqual(res.rolled_back, 1)

    def test_read_back_raising_fails_step_and_excludes_applied(self):
        """read_back 自身抛异常 → 该步失败，不得计入 applied。"""
        t = self._txn()
        t.backup("k", 0)

        def boom():
            raise OSError("read probe exploded")

        out = t.write("k", lambda: True, read_back=boom, expect=1, restore=lambda: True)
        self.assertFalse(out.ok)
        self.assertIn("读回抛错", out.detail)
        self.assertIn("OSError", out.detail)
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertEqual(res.applied, 0, "读回抛错的步不得计入 applied")

    def test_cross_step_same_target_backup_first_wins(self):
        """同 target 跨 step 重复 backup()：以首次为准，后写不得覆盖原值。"""
        t = self._txn()
        t.backup("p", "ORIGINAL")
        # 第二步又对同一 target 备份"已被改过的值"——必须忽略
        t.backup("p", "AFTER_FIRST_WRITE")
        t.write("p", lambda: True, restore=lambda: True)
        self.assertEqual(t._backups["p"], "ORIGINAL")
        t.backup("p", "EVEN_LATER")
        self.assertEqual(t._backups["p"], "ORIGINAL")

    def test_read_back_without_expect_does_not_compare(self):
        """expect 缺省（_UNSET）时：给了 read_back 也不做比对——钉住当前语义防改。"""
        t = self._txn()
        t.backup("k", 0)
        out = t.write("k", lambda: True, read_back=lambda: 999)  # 与任何 expect 都不等
        self.assertTrue(out.ok, "无 expect 时 read_back 结果不得参与成败判定")
        res = t.commit()
        self.assertTrue(res.ok)
        self.assertEqual(res.applied, 1)

    def test_backup_failure_mid_loop_still_rolls_back_written(self):
        """备份中途失败：本项拒写，但此前已写入的项必须被 commit 回滚。

        若让 backup_value 的 OSError 逃出循环，commit() 不会被调用，已写项
        就泄漏在系统里——这正是迁移时容易漏的洞。
        """
        events = []
        t = self._txn()
        t.backup("a", 0)
        t.write("a", lambda: True, restore=lambda: events.append("rb-a") or True)
        t.reject("b", "备份失败，已拒绝写入：OSError: disk full")
        res = t.commit()
        self.assertFalse(res.ok)
        self.assertEqual(events, ["rb-a"], "备份失败后仍须回滚此前已写项")
        self.assertEqual(res.rolled_back, 1)
        self.assertIn("备份失败", res.failed[0].detail)


class TestPrivacyOnWriteTxn(unittest.TestCase):
    """首个生产调用方：`modules/privacy/engine.py` 迁移到 F2 后的行为锁。

    迁移修的是三个真实毛病（原实现逐项手写，此处钉住不回退）：
    ① 多项写入中途失败不回滚已写项；② `msg` 硬编码"已应用"与 ok=False 自相矛盾
    （面板会拼成「操作失败：已应用」）；③ 无读回校验、无审计。
    """

    def setUp(self):
        from chudong_toolbox.modules.audit import engine as au
        from chudong_toolbox.modules.privacy import engine as pe

        self.pe = pe
        # 单测绝不落生产 change_audit.jsonl（ISS-038）
        p = mock.patch.object(au, "log_change", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def test_tweaks_contract_preserved(self):
        """迁移不得增删改名或改风险/需管理员标记（面板、备份键、一键恢复都按 id 索引）。"""
        got = [(t.id, t.name, t.risk, t.check_admin) for t in self.pe.TWEAKS]
        self.assertEqual(len(got), 27)
        self.assertEqual(len({g[0] for g in got}), 27)
        self.assertIn(("privacy_deny_caps", "拒绝应用权限（14 类）", "中风险", False), got)
        self.assertIn(("privacy_cortana", "关闭 Cortana", "低风险", True), got)
        ids = {g[0] for g in got}
        self.assertTrue({
            "privacy_ai_24h2", "privacy_paint_ai", "privacy_notepad_ai",
            "privacy_wsai_fabric", "privacy_activity_history",
            "privacy_location", "telemetry", "websearch",
        } <= ids)
        self.assertTrue(all(t.read and t.apply and t.restore for t in self.pe.TWEAKS))

    def _run(self, read_back_value, fail_at=None):
        """驱动一次三项写入。

        `read_back_value` 给标量则三步同值；给 **list** 则按调用顺序逐个返回
        （用来只让某一步读回不符 —— 若三步全不符则一步都没成功，本就没有可回滚项，
        那样断言回滚数会测到一件没发生的事）。
        `fail_at` = 第几步写入返回假值。
        """
        pe = self.pe
        calls = {"write": [], "restore": []}

        def fake_write(hive, subkey, name, value, vtype):
            idx = len(calls["write"])
            calls["write"].append(name)
            return not (fail_at is not None and idx == fail_at)

        read = (mock.Mock(side_effect=list(read_back_value))
                if isinstance(read_back_value, list)
                else mock.Mock(return_value=read_back_value))
        with mock.patch.object(pe, "_write", side_effect=fake_write), \
                mock.patch.object(pe, "backup_value", return_value=None), \
                mock.patch.object(pe, "restore_value",
                                  side_effect=lambda t, a: calls["restore"].append(a) or True), \
                mock.patch.object(pe, "read_value", read):
            out = pe._apply("privacy_probe", [
                ("e1", 1, "sub", "A", 1),
                ("e2", 1, "sub", "B", 1),
                ("e3", 1, "sub", "C", 1),
            ])
        return out, calls

    def test_all_ok(self):
        from chudong_toolbox.modules.privacy import engine as pe
        with mock.patch.object(pe, "_write", return_value=True), \
                mock.patch.object(pe, "backup_value", return_value=None), \
                mock.patch.object(pe, "read_value", return_value=1):
            out = pe._apply("privacy_probe", [("e1", 1, "s", "A", 1), ("e2", 1, "s", "B", 1)])
        self.assertTrue(out["ok"])
        self.assertEqual(out["msg"], "已应用 2 项")

    def test_partial_failure_rolls_back_previous_writes(self):
        """第 3 项写失败 ⇒ 前 2 项必须被还原（原实现会留在半应用状态却说"操作失败"）。"""
        out, calls = self._run(1, fail_at=2)
        self.assertFalse(out["ok"])
        self.assertEqual(calls["write"], ["A", "B", "C"])
        self.assertEqual(sorted(calls["restore"]), ["e1", "e2"],
                         f"已写项未回滚，系统被留在半应用状态：{calls['restore']}")

    def test_read_back_mismatch_is_not_success(self):
        out, calls = self._run([1, 1, 999])
        self.assertFalse(out["ok"])
        self.assertIn("未落盘", out["msg"])
        # e3 也在回滚名单里：写入函数说"我动了"，只是动成了错值（读回 999≠1）。
        # 把它留在错值上等同放弃可恢复性 —— ISS-046 修的就是这个。
        self.assertEqual(sorted(calls["restore"]), ["e1", "e2", "e3"],
                         "读回不符的那一项同样已经动过系统，必须与已写项一起还原")
        self.assertEqual(out["msg"].count("未落盘"), 1)

    def test_all_steps_failing_has_nothing_to_roll_back(self):
        """三步都"没成"：读回不符意味着值确实被动过一次，三项都得还原（ISS-046）。

        原断言 `restore == []` 写于 F2 早期实现，那时读回不符被当成"什么都没发生"，
        错值就此留在系统里；改为要求三项还原。真正"没动过系统"的情形见下一测试。
        """
        out, calls = self._run([999, 999, 999])
        self.assertFalse(out["ok"])
        self.assertEqual(sorted(calls["restore"]), ["e1", "e2", "e3"])
        self.assertIn("3 项失败", out["msg"])
        self.assertIn("已回滚 3 项", out["msg"])

    def test_writes_that_never_landed_have_nothing_to_roll_back(self):
        """写入函数自己返回假值 = 系统未被动过：不回滚（也不报成功）。"""
        from chudong_toolbox.modules.privacy import engine as pe

        calls = []
        with mock.patch.object(pe, "_write", return_value=False), \
                mock.patch.object(pe, "backup_value", return_value=None), \
                mock.patch.object(pe, "restore_value",
                                  side_effect=lambda t, a: calls.append(a) or True), \
                mock.patch.object(pe, "read_value", return_value=1):
            out = pe._apply("privacy_probe", [("e1", 1, "s", "A", 1), ("e2", 1, "s", "B", 1)])
        self.assertFalse(out["ok"])
        self.assertEqual(calls, [], "系统没被动过却假装回滚")
        self.assertIn("已回滚 0 项", out["msg"])

    def test_msg_never_claims_applied_on_failure(self):
        """回归：面板会把 msg 直接拼进「操作失败：」后面，msg 不得再自称"已应用"。"""
        out, _ = self._run(999)
        self.assertFalse(out["ok"])
        self.assertNotIn("已应用 3 项", out["msg"])
        self.assertTrue(out["msg"].startswith("1 项失败") or "未落盘" in out["msg"])

    def test_admin_gate_blocks_before_any_write(self):
        from chudong_toolbox.modules.privacy import engine as pe
        with mock.patch.object(pe, "run_elevated_if_needed",
                               return_value={"ok": False, "msg": "需要管理员"}), \
                mock.patch.object(pe, "_write") as w, \
                mock.patch.object(pe, "backup_value") as b:
            out = pe._apply("privacy_probe", [("e1", 1, "s", "A", 1)], need_admin=True)
        self.assertFalse(out["ok"])
        w.assert_not_called()
        b.assert_not_called()


class TestBuildSpecDerivesManifests(unittest.TestCase):
    """打包侧的懒加载契约：动态 import 的 manifest 必须进 hiddenimports。

    回归背景（2026-09-25，真实交付事故）：`registry` 用计算名动态导入 manifest，
    PyInstaller 静态分析看不见；我在 build.spec 里派生时只找 `ast.Assign`，而
    `NAV_LAYOUT: tuple[...] = (...)` 是 **AnnAssign** —— 于是**静默得到 0 个模块**，
    冻结版启动即 `ModuleNotFoundError: chudong_toolbox.modules.dashboard.manifest`，
    而开发态 236 项测试全绿。只有真跑一次 exe 才暴露，所以这里补断言把派生函数钉住。
    """

    def _derive(self):
        import ast

        spec = REPO / "build.spec"
        tree = ast.parse(spec.read_text(encoding="utf-8"))
        fn = next((n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == "_manifest_hiddenimports"),
                  None)
        self.assertIsNotNone(fn, "build.spec 里没有 _manifest_hiddenimports 了？")
        ns = {"os": os, "app_dir": str(REPO)}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<spec>", "exec"), ns)
        return ns["_manifest_hiddenimports"]()

    def test_all_manifests_derived(self):
        """名字里不带页数：方法名写死数字，加一页时就有人只改断言不改名（或反过来）。"""
        got = self._derive()
        self.assertEqual(len(got), 7, "派生出的 hiddenimports 数量不对（0 就是静默失效）")
        self.assertTrue(all(g.endswith(".manifest") for g in got))

    def test_derivation_matches_registry(self):
        got = {g.split(".")[-2] for g in self._derive()}
        want = {p.module.split(".")[-2] for p in descriptors()}
        self.assertEqual(got, want, "打包清单与注册表页面清单脱钩")

    def _derive_panel_engine(self):
        import ast

        spec = REPO / "build.spec"
        tree = ast.parse(spec.read_text(encoding="utf-8"))
        fn = next((n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == "_panel_engine_hiddenimports"),
                  None)
        self.assertIsNotNone(fn, "build.spec 里没有 _panel_engine_hiddenimports 了？")
        ns = {"os": os, "app_dir": str(REPO)}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "<spec>", "exec"), ns)
        return ns["_panel_engine_hiddenimports"]()

    def test_panel_engine_derived_from_disk(self):
        got = self._derive_panel_engine()
        self.assertGreater(len(got), 0, "panel/engine 派生结果为空——静默失效")
        on_disk = set()
        for py in (REPO / "modules").rglob("*.py"):
            if py.name in ("panel.py", "engine.py"):
                rel = py.relative_to(REPO).with_suffix("")
                on_disk.add("chudong_toolbox." + ".".join(rel.parts))
        self.assertEqual(set(got), on_disk, "panel/engine 派生与磁盘文件脱钩")
        # 手抄时代漏掉的 gamesession.engine 必须被收进来
        self.assertIn("chudong_toolbox.modules.gamesession.engine", got)

    def test_panel_engine_hard_check_rejects_missing_file(self):
        """硬校验：派生名映射不到真实文件必须 SystemExit（ISS-042 同族）。"""
        import ast
        import tempfile
        import pathlib

        spec = REPO / "build.spec"
        tree = ast.parse(spec.read_text(encoding="utf-8"))
        fn = next((n for n in tree.body
                   if isinstance(n, ast.FunctionDef) and n.name == "_panel_engine_hiddenimports"),
                  None)
        # 假 app_dir：只有空 modules，派生应为空并 raise
        with tempfile.TemporaryDirectory() as td:
            (pathlib.Path(td) / "modules").mkdir()
            ns = {"os": os, "app_dir": td}
            exec(compile(ast.Module(body=[fn], type_ignores=[]), "<spec>", "exec"), ns)
            with self.assertRaises(SystemExit):
                ns["_panel_engine_hiddenimports"]()

    def test_f3_capability_module_is_hiddenimport(self):
        """ISS-042 同族：`capability.ensure_loaded()` 用计算名懒导入 `modules.capabilities`。

        静态分析看不见计算名，冻结版必须显式收到它 —— 这条守的是"那行别被删掉/改名失配"。
        """
        spec = (REPO / "build.spec").read_text(encoding="utf-8")
        self.assertIn('"chudong_toolbox.modules.capabilities"', spec,
                      "build.spec 少了 modules.capabilities 的 hiddenimports（懒导入对静态分析不可见）")
        self.assertTrue((REPO / "modules" / "capabilities.py").is_file(),
                        "build.spec 列的 modules/capabilities.py 在磁盘上不存在")


class TestMigratedModules(unittest.TestCase):
    """已迁 F2 模块的永久守卫：备份键（tweak id / 别名）不得被改名。

    `tweaks/restore_all.py` 与用户磁盘上**已存在的备份**都按 id 索引；改一个 id 就等于
    让用户此前的恢复路径失效。迁移本身是纯结构调整（写入参数逐项等价，迁移时已用
    mock 记录新旧 apply 实际发出的备份/写入调用逐项比对过），所以这里只需钉住标识。
    """

    #: 模块 → (TweakDef id 有序清单)
    GOLDEN_IDS = {
        "chudong_toolbox.modules.privacy.engine": [
            "privacy_advertising_id", "privacy_cortana", "privacy_license_telemetry",
            "privacy_compat_telemetry", "privacy_sensor_services", "privacy_deny_caps",
            "privacy_app_sync", "privacy_cloud_content", "privacy_tailored",
            "privacy_error_reporting", "privacy_inventory", "privacy_handwriting",
            "privacy_cloud_speech", "privacy_onedrive", "privacy_app_impact",
            "privacy_copilot", "privacy_recall", "privacy_edge_debloat", "privacy_store_autoupdate",
            "privacy_ai_24h2", "privacy_paint_ai", "privacy_notepad_ai",
            "privacy_wsai_fabric", "privacy_activity_history", "privacy_location",
            "telemetry", "websearch",
        ],
        "chudong_toolbox.modules.desktop.engine": [
            "desk_hidden_files", "desk_file_ext", "desk_thumb_delay",
            "desk_startup_sound", "desk_low_disk", "desk_edge_assist", "desk_tips",
            "desk_suggested_apps", "desk_clipboard", "desk_focus_assist",
            "desk_end_task", "desk_classic_menu", "desk_search_ads",
            "desk_taskbar_left", "desk_hide_search", "desk_hide_taskview",
            "desk_hide_widgets", "desk_explorer_thispc", "desk_compact_explorer",
        ],
        "chudong_toolbox.modules.audio.engine": [
            "audio_enhancements", "audio_exclusive", "audio_spatial", "audio_buffer",
            "audio_srv_restart", "audio_sample_rate", "audio_ducking",
        ],
        "chudong_toolbox.modules.peripheral.engine": [
            "per_win_mistouch", "per_mouse_precision", "per_keyboard_response",
            "per_pointer_trails", "per_snap_to", "per_touch_feedback",
            "per_pen_feedback", "per_usb_queue", "per_sticky_keys",
            "per_filter_keys", "per_toggle_keys",
        ],
    }

    #: 只经 rt helper（run_txn_apply / run_txn_restore）迁移、本身没有 TWEAKS 表的文件。
    #: 这些文件的标识守卫见 `test_rt_backup_keys_frozen`。
    HELPER_ONLY_FILES = (
        "modules/tweaks/rt/_system.py",
        "modules/tweaks/rt/_privacy.py",
        "modules/tweaks/rt/_common.py",
    )

    #: 文件 → 磁盘备份记账键 (category, tweak_id) 全集。
    #: `restore_all` 按这对键找用户已有备份，改名 = 恢复路径静默失效。
    GOLDEN_RT_KEYS = {
        "modules/tweaks/rt/_system.py": {
            ("rt_system", "delivery_opt"), ("rt_system", "fastboot"),
            ("rt_system", "gpu_tdr_delay"), ("rt_system", "lanman_throttling_off"),
            ("rt_system", "lastaccess"),
            ("rt_system", "maintenance"), ("rt_system", "maxuserport"),
            ("rt_system", "no_lazy"),
            ("rt_system", "ntfs_8dot3_off"), ("rt_system", "nvme_apst_off"),
            ("rt_system", "power_throttling_off"), ("rt_system", "tcp1323"),
            ("rt_system", "usb"), ("rt_system", "vbs"),
            ("rt_system", "wpad_off"),
        },
        "modules/tweaks/rt/_privacy.py": {
            ("rt_privacy", "telemetry"), ("rt_privacy", "websearch1"),
        },
        # _common 的 tweak_id 是 `"svc_" + 服务名`（动态），只能钉住前缀
        "modules/tweaks/rt/_common.py": {("rt_common", "<dyn>")},
    }

    #: rt/_privacy 的 websearch 用两个历史备份键（别名同为 HKCU），合并会让
    #: 用户磁盘上已有备份失效 —— 单独钉住，防止后人"顺手统一"。
    GOLDEN_EXTRA_BACKUP_KEYS = {
        "modules/tweaks/rt/_privacy.py": ["websearch1", "websearch2"],
    }

    def test_ids_and_metadata_frozen(self):
        import importlib

        for name, ids in self.GOLDEN_IDS.items():
            mod = importlib.import_module(name)
            with self.subTest(module=name):
                got = [t.id for t in mod.TWEAKS]
                self.assertEqual(got, ids, "TweakDef id 清单变了：用户已有备份会失效")
                self.assertEqual(len({g for g in got}), len(got))

    def _assert_routed(self, src: str, label: str) -> None:
        import ast

        with self.subTest(module=label):
            # 两条合法路线：直接用 WriteTxn，或经 rt helper（内部同样是 WriteTxn）。
            self.assertTrue("WriteTxn" in src or "run_txn_apply" in src,
                            f"{label} 不再走 F2 事务层")
            tree = ast.parse(src)
            bodies = "\n".join(
                ast.get_source_segment(src, n) or ""
                for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
            )
            self.assertNotIn("ok &= write_value", bodies)
            self.assertNotIn('return {"ok": ok, "msg": "已应用"}', bodies)

    def test_migrated_modules_route_through_txn(self):
        """迁移不可回退成手写 ok &=：源里必须仍引用 WriteTxn，且函数体内不再出现手写与运算。

        只扫**函数体**：模块 docstring 会引用旧写法来说明修了什么，全文 grep 会被
        自己的文档打红（第一版就犯了这个错）。
        """
        import importlib
        import inspect

        for name in self.GOLDEN_IDS:
            self._assert_routed(inspect.getsource(importlib.import_module(name)), name)
        for rel in self.HELPER_ONLY_FILES:
            self._assert_routed((REPO / rel).read_text(encoding="utf-8"), rel)

    def test_rt_backup_keys_frozen(self):
        """rt 三个文件的磁盘备份键不得改名（`restore_all` 按这对键找用户已有备份）。"""
        import ast

        for rel, want in self.GOLDEN_RT_KEYS.items():
            tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
            got = set()
            for n in ast.walk(tree):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                        and n.func.id in ("run_txn_apply", "run_txn_restore")
                        and len(n.args) >= 2):
                    continue
                cat, tid = n.args[0], n.args[1]
                if not isinstance(cat, ast.Constant):
                    continue
                if isinstance(tid, ast.Constant):
                    got.add((cat.value, tid.value))
                else:
                    got.add((cat.value, "<dyn>"))
            with self.subTest(file=rel):
                self.assertEqual(got, want, f"{rel} 的备份键集合变了")

    def test_websearch_keeps_two_history_backup_keys(self):
        """websearch 必须继续用 websearch1 + websearch2 两个历史备份键（合并即失效）。"""
        import ast

        tree = ast.parse((REPO / "modules/tweaks/rt/_privacy.py").read_text(encoding="utf-8"))
        listed = []
        for n in ast.walk(tree):
            if (isinstance(n, ast.Assign) and isinstance(n.value, ast.List)
                    and all(isinstance(e, ast.Constant) for e in n.value.elts)):
                listed.append([e.value for e in n.value.elts])
        want = self.GOLDEN_EXTRA_BACKUP_KEYS["modules/tweaks/rt/_privacy.py"]
        self.assertIn(want, listed, "websearch 的两个历史备份键被改动了")



class TestWin32SchedOnWriteTxn(unittest.TestCase):
    """ISS-041 收尾：`tweaks/win32sched.py` 迁 F2 后的逐项等价性锁。

    迁移前它是"备份 → 写 → 无条件声称已应用"，既无读回也不回滚；迁到 WriteTxn 后
    这三条都得钉住，同时备份键/别名（win32sched / HKLM）与成功文案必须一字不变，
    否则用户磁盘上已有的备份与 `restore_all` 会失配。
    """

    def setUp(self):
        from chudong_toolbox.modules.audit import engine as au
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self.ws = ws
        p = mock.patch.object(au, "log_change", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(ws, "run_elevated_if_needed", return_value=None)
        p2.start()
        self.addCleanup(p2.stop)
        self.events = []

    def _patch_io(self, *, backup_ok=True, write_ok=True, read_value=None):
        ws = self.ws
        events = self.events

        def fake_backup(key, alias, hive, subkey, name, vt):
            events.append(("backup", key, alias, name))
            if not backup_ok:
                raise OSError("备份文件写不下去")

        def fake_write(hive, subkey, name, value, vtype):
            events.append(("write", name, value))
            return write_ok

        def fake_restore(key, alias):
            events.append(("restore", key, alias))
            return True

        def fake_read(hive, subkey, name, default):
            return read_value

        for target, fn in (("backup_value", fake_backup), ("write_value", fake_write),
                           ("restore_value", fake_restore), ("read_value", fake_read)):
            p = mock.patch.object(ws, target, new=fn)
            p.start()
            self.addCleanup(p.stop)

    def test_success_reports_constant_message(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(read_value=0x26)
        r = ws.apply_preset(ws.PRESET_FOREGROUND)
        self.assertTrue(r["ok"], r["msg"])
        self.assertEqual(r["msg"], f"已应用 {ws.PRESET_FOREGROUND} (0x26)")
        self.assertIn(("backup", "win32sched", "HKLM", "Win32PrioritySeparation"), self.events)
        self.assertIn(("write", "Win32PrioritySeparation", 0x26), self.events)

    def test_write_failure_rolls_back_and_says_so(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(write_ok=False, read_value=0x26)
        r = ws.apply_preset(ws.PRESET_FOREGROUND)
        self.assertFalse(r["ok"])
        self.assertNotIn("已应用", r["msg"], "失败文案不得再自称已应用")
        # 写入函数自己说没成功 ⇒ 系统未被动过，不该假装回滚（也不该报成功）。
        self.assertNotIn(("restore", "win32sched", "HKLM"), self.events)

    def test_read_back_mismatch_is_a_failure(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(read_value=0x02)      # 写进去了但读回是旧值
        r = ws.apply_preset(ws.PRESET_FOREGROUND)
        self.assertFalse(r["ok"])
        self.assertIn("未落盘", r["msg"])
        self.assertIn(("restore", "win32sched", "HKLM"), self.events)

    def test_backup_failure_refuses_the_write(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(backup_ok=False, read_value=0x26)
        r = ws.apply_preset(ws.PRESET_FOREGROUND)
        self.assertFalse(r["ok"])
        self.assertNotIn(("write", "Win32PrioritySeparation", 0x26), self.events,
                         "没有可恢复原值就不该执行写入（F2 的存在理由）")

    def test_unknown_preset_touches_nothing(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(read_value=0x26)
        r = ws.apply_preset("不存在的预设")
        self.assertFalse(r["ok"])
        self.assertEqual(self.events, [])

    def test_restore_message_and_flag(self):
        from chudong_toolbox.modules.tweaks import win32sched as ws

        self._patch_io(read_value=0x26)
        r = ws.restore()
        self.assertTrue(r["ok"])
        self.assertEqual(r["msg"], "已恢复 Win32PrioritySeparation")
        self.assertIn(("restore", "win32sched", "HKLM"), self.events)

class TestRunAllWhitelist(unittest.TestCase):
    """`run_all --all` 是白名单：新脚本没分类就进不了套件（反向选择靠记性，记性会失手）。"""

    def setUp(self):
        import run_all

        self.ra = run_all

    def test_nothing_unclassified_on_disk(self):
        stray = self.ra.unclassified_verifies()
        self.assertEqual(stray, [], f"这些 verify_ 脚本没被分类：{stray}")

    def test_all_set_is_whitelist_superset_of_safe(self):
        self.assertTrue(set(self.ra.SAFE_VERIFIES) <= set(self.ra.ALL_VERIFIES))
        self.assertFalse(set(self.ra.ALL_VERIFIES) & set(self.ra.LIVE_SCRIPTS))
        self.assertFalse(set(self.ra.ALL_VERIFIES) & set(self.ra.STATE_CHANGING_SCRIPTS))

    def test_live_scripts_excluded_from_all(self):
        names = set(self.ra._all_verifies())
        for live in self.ra.LIVE_SCRIPTS:
            self.assertNotIn(live, names, f"{live} 会真实改系统/驱动，不得进 --all")

    def test_unclassified_detection_is_not_blind(self):
        """反证：往临时目录扔一个未登记的 verify_ 脚本，必须被点名。"""
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "verify_something_new.py").write_text("pass\n", encoding="utf-8")
            for f in self.ra.ALL_VERIFIES + list(self.ra.LIVE_SCRIPTS):
                (Path(td) / f).write_text("pass\n", encoding="utf-8")
            with mock.patch.object(self.ra, "HERE", td):
                self.assertEqual(self.ra.unclassified_verifies(), ["verify_something_new.py"])
                self.assertEqual(self.ra._all_verifies(), sorted(self.ra.ALL_VERIFIES))

    def test_missing_script_raises_instead_of_silently_shrinking(self):
        """登记了但文件被删 ⇒ 必须炸，不能悄悄少跑几个脚本还报 PASS。"""
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(self.ra, "HERE", td), \
                    mock.patch.object(self.ra, "ALL_VERIFIES", ["verify_gone.py"]):
                with self.assertRaises(SystemExit):
                    self.ra._all_verifies()

class TestTailMsgSitesFollowOk(unittest.TestCase):
    """ISS-041 收尾（restore_all / hypomux）：失败时 msg 不得再自称「已…」。"""

    def setUp(self):
        from chudong_toolbox.modules.audit import engine as au

        p = mock.patch.object(au, "log_change", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def _hypomux(self, *, running, backup_exists, restore_ok):
        from chudong_toolbox.modules.network import hypomux
        from chudong_toolbox.modules.tweaks import restore_all as ra

        proxy = mock.Mock()
        proxy.status.return_value = {"running": running}
        with mock.patch.object(hypomux, "get_proxy", return_value=proxy), \
                mock.patch.object(hypomux, "has_proxy_backup", return_value=backup_exists), \
                mock.patch.object(hypomux, "restore_system_proxy", return_value=restore_ok):
            return ra._restore_hypomux()

    def test_crash_residual_restore_failure_says_so(self):
        r = self._hypomux(running=False, backup_exists=True, restore_ok=False)
        self.assertFalse(r["ok"])
        self.assertNotIn("已按残留备份还原", r["msg"])

    def test_crash_residual_restore_success_wording_unchanged(self):
        r = self._hypomux(running=False, backup_exists=True, restore_ok=True)
        self.assertTrue(r["ok"])
        self.assertIn("已按残留备份还原系统代理", r["msg"])

class TestGuardKeyComposite(unittest.TestCase):
    """ISS-043：F2 护栏的记账键必须是 (备份键, 别名)，同别名不得互相顶过。

    回归动机：`run_txn_apply` 支持 `backup_keys` 后，一个事务里会出现两项共用别名
    `HKCU`、但磁盘备份键不同（websearch1 / websearch2）的站点。裸别名登记时第二项
    「有没有备份」会被第一项的记录满足 —— 护栏漏判。
    """

    def _txn(self):
        from chudong_toolbox.core.framework.write_txn import WriteTxn

        return WriteTxn("probe", "act", audit=lambda *a: True)

    def test_composite_targets_do_not_cross_satisfy(self):
        ran = []
        txn = self._txn()
        txn.backup(("k1", "HKCU"), "orig")
        out = txn.write("n2", lambda: ran.append("k2") or True, target=("k2", "HKCU"))
        self.assertFalse(out.ok, "k2 自己没有备份，却被 k1 的记录顶过护栏")
        self.assertEqual(ran, [], "被拒的一步不得执行写入函数")
        # 同键正常放行（证明不是一律拒绝）
        txn.backup(("k2", "HKCU"), "orig2")
        out2 = txn.write("n2b", lambda: ran.append("k2b") or True, target=("k2", "HKCU"))
        self.assertTrue(out2.ok)
        self.assertEqual(ran, ["k2b"])

    def test_bare_alias_is_the_blind_spot_this_fix_removes(self):
        """反证：裸别名登记时同别名两项确实会互相顶过（钉住问题本身，而非只钉修复）。"""
        ran = []
        txn = self._txn()
        txn.backup("HKCU", "orig")
        txn.write("n1", lambda: ran.append("n1") or True, target="HKCU")
        txn.write("n2", lambda: ran.append("n2") or True, target="HKCU")
        self.assertEqual(ran, ["n1", "n2"], "裸别名本该漏判；若这条变了说明语义又改回去了")

    def _record(self):
        """替身 WriteTxn：只记录 backup/write 用了什么记账键。"""
        from chudong_toolbox.core.framework import write_txn as wt

        events = []

        class Recorder:
            def __init__(self, category, action, **kw):
                events.append(("new", category, action))

            def backup(self, target, before):
                events.append(("backup", target))

            def reject(self, name, detail):
                events.append(("reject", name))

            def write(self, name, do_write, **kw):
                events.append(("write", name, kw.get("target")))
                return wt.StepOutcome(name, True, "")

            def commit(self, **kw):
                return wt.TxnResult(ok=True, applied=1, msg="ok")

        return Recorder, events

    def test_rt_helpers_pass_composite_keys(self):
        from chudong_toolbox.core.framework import write_txn as wt
        from chudong_toolbox.core.registry import HKEY_CURRENT_USER
        from chudong_toolbox.modules.tweaks.rt import _common as rc

        recorder, events = self._record()
        entries = [
            ("HKCU", HKEY_CURRENT_USER, "sub1", "n1", 1),
            ("HKCU", HKEY_CURRENT_USER, "sub2", "n2", 2),
        ]
        with mock.patch.object(wt, "WriteTxn", recorder):
            out = rc.run_txn_apply("probe_cat", "k1", entries, backup_keys=["k1", "k2"])
        self.assertTrue(out["ok"])
        self.assertIn(("backup", ("k1", "HKCU")), events)
        self.assertIn(("backup", ("k2", "HKCU")), events,
                      "第二项没按自己的备份键登记 ⇒ 护栏会串")
        self.assertIn(("write", "n2", ("k2", "HKCU")), events)

        recorder, events = self._record()
        with mock.patch.object(wt, "WriteTxn", recorder):
            rc.run_txn_restore("probe_cat", "k1", ["HKCU", "HKCU"], backup_keys=["k1", "k2"])
        self.assertIn(("backup", ("k1", "HKCU")), events)
        self.assertIn(("backup", ("k2", "HKCU")), events)

class TestCapabilities(unittest.TestCase):
    """F3 能力索引：协议、注册表与"列步骤不得执行动作"这条要命的性质。"""

    def _cap(self, **kw):
        from chudong_toolbox.core.framework.capability import Capability

        base = dict(id="t.probe", label="探针", category="probe",
                    run=lambda: {"ok": True, "msg": "x"})
        base.update(kw)
        return Capability(**base)

    def test_steps_for_does_not_execute(self):
        """构建步骤表**绝不能**顺手把动作跑一遍（只是列一下清单就改了用户系统）。"""
        from chudong_toolbox.core.framework import capability as cap

        calls = []
        probe = self._cap(id="probe.only", label="L",
                          run=lambda: calls.append(1) or {"ok": True, "msg": "m"})
        cap.register(probe)
        try:
            steps = cap.steps_for(["probe.only"])
            self.assertEqual(calls, [], "steps_for 在构建清单时就执行了能力")
            self.assertEqual(steps[0][0], "L")
            steps[0][1]()
            self.assertEqual(calls, [1], "返回的第二个元素必须可调用且真的跑一次")
        finally:
            cap._REGISTRY.pop("probe.only", None)

    def test_duplicate_id_rejected_unless_explicit(self):
        from chudong_toolbox.core.framework import capability as cap

        p = self._cap(id="probe.dup")
        cap.register(p)
        try:
            with self.assertRaises(ValueError):
                cap.register(self._cap(id="probe.dup"))
            cap.register(self._cap(id="probe.dup"), replace=True)   # 显式覆盖允许
        finally:
            cap._REGISTRY.pop("probe.dup", None)

    def test_unknown_risk_rejected(self):
        with self.assertRaises(ValueError):
            self._cap(risk="yolo")

    def test_unknown_id_raises_with_known_list(self):
        from chudong_toolbox.core.framework.capability import get

        with self.assertRaises(KeyError) as cm:
            get("no.such.capability")
        self.assertIn("no.such.capability", str(cm.exception))

    def test_game_mode_labels_match_history(self):
        """oneclick 迁移到能力索引后，步骤标题与顺序必须和迁移前逐字一致。"""
        from chudong_toolbox.core.framework.capability import labels
        from chudong_toolbox.modules.capabilities import game_mode_capability_ids

        self.assertEqual(game_mode_capability_ids(),
                         ("power.default_plan", "win32.foreground", "network.master_optimize"))
        self.assertEqual(labels(game_mode_capability_ids()),
                         ["电源方案", "前台窗口调度", "网络加速"])

    def test_scene_capability_ids_match_pre_migration(self):
        """三档步骤数/顺序与迁移前 scenes._build_steps 一致（含可选两档）。"""
        from chudong_toolbox.core.framework.capability import labels
        from chudong_toolbox.modules.capabilities import scene_capability_ids
        from chudong_toolbox.modules.power.profiles import DEFAULT_PLAN
        from chudong_toolbox.modules.scenes.engine import (
            BALANCED_PLAN,
            ESPORTS_SERVICE_GROUP,
        )
        from chudong_toolbox.modules.tweaks.win32sched import PRESET_FOREGROUND

        power_esports = f"电源·{DEFAULT_PLAN}"
        power_balanced = f"电源·{BALANCED_PLAN}"
        win32 = f"Win32·{PRESET_FOREGROUND}"
        svc = f"服务·{ESPORTS_SERVICE_GROUP}（可选）"

        # 默认（不含可选）＝迁移前 apply_scene(include_optional=False)
        self.assertEqual(
            scene_capability_ids("esports"),
            ("scene.esports.power", "scene.esports.win32", "scene.esports.network"),
        )
        self.assertEqual(
            labels(scene_capability_ids("esports")),
            [power_esports, win32, "网络加速"],
        )
        self.assertEqual(scene_capability_ids("meeting"), ("scene.meeting.power",))
        self.assertEqual(labels(scene_capability_ids("meeting")), [power_balanced])
        self.assertEqual(scene_capability_ids("silent"), ("scene.silent.power",))
        self.assertEqual(labels(scene_capability_ids("silent")), [power_balanced])

        # 含可选＝迁移前 include_optional=True
        self.assertEqual(
            scene_capability_ids("esports", include_optional=True),
            ("scene.esports.power", "scene.esports.win32",
             "scene.esports.network", "scene.esports.services"),
        )
        self.assertEqual(
            labels(scene_capability_ids("esports", include_optional=True)),
            [power_esports, win32, "网络加速", svc],
        )
        self.assertEqual(
            scene_capability_ids("meeting", include_optional=True),
            ("scene.meeting.power",),
            "会议档没有可选步骤，两档应同长",
        )
        self.assertEqual(
            scene_capability_ids("silent", include_optional=True),
            ("scene.silent.power", "scene.silent.working_set"),
        )
        self.assertEqual(
            labels(scene_capability_ids("silent", include_optional=True)),
            [power_balanced, "工作集清理（可选）"],
        )
        self.assertEqual(scene_capability_ids("不存在"), ())

    def test_scene_steps_for_does_not_execute(self):
        """列场景步骤表不得顺手执行能力（与 game_mode 同一条要命的性质）。"""
        from chudong_toolbox.core.framework.capability import steps_for
        from chudong_toolbox.modules import capabilities as regs

        calls: list[int] = []
        probe = self._cap(
            id="scene.probe.only", label="P",
            run=lambda: calls.append(1) or {"ok": True, "msg": "m"},
        )
        from chudong_toolbox.core.framework import capability as cap

        cap.register(probe)
        regs._SCENE_CAP_IDS["probe"] = ("scene.probe.only",)
        try:
            steps = steps_for(regs.scene_capability_ids("probe"))
            self.assertEqual(calls, [], "steps_for 在构建清单时就执行了场景能力")
            self.assertEqual(steps[0][0], "P")
            steps[0][1]()
            self.assertEqual(calls, [1])
        finally:
            regs._SCENE_CAP_IDS.pop("probe", None)
            cap._REGISTRY.pop("scene.probe.only", None)

    def test_tweak_capabilities_derived_from_existing_tables(self):
        """能力由既有 TWEAKS 表派生（不重复造轮子），元数据必须逐项对应。"""
        import importlib

        from chudong_toolbox.core.framework import capability as cap
        from chudong_toolbox.modules import capabilities as regs

        cap.ensure_loaded()
        total = 0
        for suffix in regs._TWEAK_MODULES:
            mod = importlib.import_module(f"chudong_toolbox.modules.{suffix}")
            for t in mod.TWEAKS:
                total += 1
                c = cap.get(f"tweak:{t.id}")
                self.assertEqual(c.label, t.name)
                self.assertEqual(c.requires_admin, bool(t.check_admin))
                self.assertIs(c.run, t.apply, "run 必须是转调，不是复制实现")
                self.assertIs(c.undo, t.restore)
        self.assertGreaterEqual(total, 40)

    def test_core_does_not_import_modules_at_import_time(self):
        """core/framework/capability.py 不得在模块级 import modules.*（分层约束）。"""
        import subprocess

        probe = (
            "import sys;"
            "import chudong_toolbox.core.framework.capability as c;"
            "print(any(m.startswith('chudong_toolbox.modules')"
            " and m.endswith('capabilities') for m in sys.modules))"
        )
        root = str(REPO.parent)
        r = subprocess.run([sys.executable, "-c", probe], cwd=root, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        self.assertEqual(r.stdout.strip().splitlines()[-1], "False",
                         "core 层静态导入了 modules.capabilities")
if __name__ == "__main__":
    unittest.main(verbosity=2)
