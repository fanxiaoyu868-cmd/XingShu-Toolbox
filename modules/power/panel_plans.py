"""Power panel plans, profiles, and .pow import Mixin split from ``power/panel.py``."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QListWidgetItem

from ...core.admin import admin_msg, is_admin
from ...core.cpu_topology import get_cpu_topology
from ...core.taskrun import run_task
from ...core.ui import confirm, error_tail
from .detector import detect_cpu_class, detect_device_type
from .lock import get_active_scheme
from .manager import activate_pow, activate_profile
from .powercfg import get_active_guid
from .profiles import POW_PLANS, PROFILES, RECOMMEND, pow_tag
from .serializer import export_plan, import_plan, save_plans
from .ui_widgets import (
    _EditorDialog,
    _dev_label,
    _fmt_scheme,
    _power_contrast,
)


class PowerPlansMixin:
    """精选方案、自定义模式及本地 .pow 文件管理动作。"""

    def _refresh(self) -> None:
        def work():
            topo = get_cpu_topology()
            dev = detect_device_type()
            cls = detect_cpu_class(any(c.get("is_e_core", False) for c in topo.get("cores", [])))
            active = get_active_scheme() or get_active_guid()
            return topo, dev, cls, active

        run_task(
            work,
            self._on_info,
            on_err=lambda err: self._info.setText(f"硬件检测失败：{error_tail(err)}") or self._status.setText("硬件检测失败"),
        )
        self._rebuild_plan_list()
        self._rebuild_pow_list()
        self._freq_refresh()

    def _on_info(self, info) -> None:
        topo, dev, cls, active = info
        e_cores = sum(1 for c in topo.get("cores", []) if c.get("is_e_core"))
        p_cores = sum(1 for c in topo.get("cores", []) if not c.get("is_e_core"))
        rec = RECOMMEND.get(cls if dev == "desktop" else "laptop") or RECOMMEND["unknown"]
        if cls == "hybrid":
            rec = RECOMMEND["hybrid"]
        partial = topo.get("partial_group_view")
        note = "" if partial is False else (
            "\n核数只读到每个处理器组的第一组，跨组机器请以任务管理器为准"
            if partial is True else
            "\n核数走的是不支持处理器组的旧接口，未能判断是否完整")
        self._info.setText(
            f"当前设备：{_dev_label(dev)} · 架构：{cls} · 物理核：{topo.get('physical_cores',0)} "
            f"(P {p_cores} / E {e_cores}) · 逻辑线程：{topo.get('logical_threads',0)}{note}\n"
            f"当前 Power Plan GUID：{active or '读取失败'} · PowerCfg 状态：Windows 官方电源管理接口"
        )
        if hasattr(self, "_active_pill"):
            self._active_pill.set_status(
                f"当前：{_fmt_scheme(active)}" if active else "计划读取失败",
                "ok" if active else "warn",
            )
        self._rec_label.setText(f"当前推荐：{rec}")
        self._recommend = rec

    def _apply_builtin(self, name: str) -> None:
        cfg = PROFILES[name]
        self._status.setText("正在优化…")
        prefix = self._pp_scheme_prefix()

        def work(n=name, d=cfg["desc"], p=cfg, pfx=prefix):
            before = self._pp_power_snapshot()
            guid = activate_profile(pfx + n, d, p)
            return guid is not None, before, self._pp_power_snapshot()

        def on_done(payload) -> None:
            from .usecases import plan_apply as pa

            ok, before, after = payload
            text = _power_contrast(before, after) if ok else ""
            self._status.setText(pa.builtin_result_text(ok, text))
            if ok:
                self._status.setWordWrap(True)
                self._refresh()
                self._freq_refresh()

        run_task(
            work,
            on_done,
            on_err=lambda e: self._status.setText(f"电源模式操作失败：{error_tail(e)}"),
        )

    def _smart_match(self) -> None:
        from .usecases import plan_apply as pa

        rec = getattr(self, "_recommend", "SapphireOS 均衡电竞")
        self._apply_featured(rec)
        self._status.setText(pa.smart_match_text(rec))

    def _find_pow_file(self, filename: str) -> str:
        for path, name in self._scan_pow_files():
            if name == filename:
                return path
        return ""

    def _apply_featured(self, name: str) -> None:
        from .usecases import plan_apply as pa

        route = pa.featured_route(name, pow_plans=POW_PLANS, profiles=PROFILES,
                                  find_file=self._find_pow_file)
        if route["action"] == "pow":
            self._apply_pow_path(route["path"])
            return
        if route["action"] == "builtin":
            self._apply_builtin(name)
            return
        self._status.setText(route["text"])

    def _rebuild_plan_list(self) -> None:
        self._plan_list.clear()
        if not self._plans:
            self._plan_list.addItem(QListWidgetItem(
                "（暂无自定义模式，可点击上方「＋ 创建自定义模式」添加）"
            ))
            return
        for name in self._plans:
            self._plan_list.addItem(QListWidgetItem(name))

    def _scan_pow_files(self) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for d in self._pp_ref_dirs():
            if not os.path.isdir(d):
                continue
            try:
                entries = sorted(os.listdir(d))
            except OSError:
                continue
            for fn in entries:
                if fn.lower().endswith(".pow"):
                    p = os.path.join(d, fn)
                    if os.path.isfile(p) and p not in seen:
                        seen.add(p)
                        found.append((p, fn))
        return found

    def _rebuild_pow_list(self) -> None:
        if not hasattr(self, "_pow_list"):
            return
        self._pow_list.clear()
        files = self._scan_pow_files()
        if not files:
            self._pow_list.addItem(QListWidgetItem("（未在参考文件夹中发现 .pow 文件，可点击上方「导入 .pow 文件…」手动添加）"))
            return
        for path, name in files:
            item = QListWidgetItem(f"[{pow_tag(name)}] {name}")
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(f"{path}\n适配：{pow_tag(name)}")
            self._pow_list.addItem(item)

    def _import_pow_file(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "导入电源计划 (.pow)", "", "电源计划 (*.pow)")
        if path:
            self._apply_pow_path(path)

    def _apply_pow_file(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            self._apply_pow_path(path)

    def _apply_pow_path(self, path: str) -> None:
        if not is_admin():
            self._status.setText(admin_msg("导入并激活电源计划"))
            return
        if not confirm(
            self, "确认应用电源计划",
            f"将导入并激活：\n{path}\n\n这会修改系统当前电源方案。是否继续？",
            danger=True,
        ):
            return
        self._status.setText("正在导入电源计划…")

        def work(p=path):
            before = self._pp_power_snapshot()
            guid = activate_pow(p)
            if not guid:
                return False, before, None
            act = get_active_scheme() or get_active_guid()
            return act == guid, before, self._pp_power_snapshot()

        def on_done(payload) -> None:
            ok, before, after = payload
            self._pow_import_btn.setEnabled(True)
            msg = "已导入并启用该电源计划" if ok else "导入失败（可能已存在或文件损坏）"
            if ok:
                text = _power_contrast(before, after)
                self._status.setText(msg + ("\n" + text if text else ""))
                self._status.setWordWrap(True)
                self._refresh()
                self._freq_refresh()
            else:
                self._status.setText(msg)

        def on_error(e: str) -> None:
            self._pow_import_btn.setEnabled(True)
            self._status.setText(f"导入失败：{error_tail(e)}")

        self._pow_import_btn.setEnabled(False)
        run_task(work, on_done, on_err=on_error)

    def _persist_plans(self) -> bool:
        if not save_plans(self._plans):
            self._status.setText("保存电源方案失败（磁盘写入异常）")
            return False
        return True

    def _create(self) -> None:
        dlg = _EditorDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            plan = dlg.result_plan()
            self._plans[plan["name"]] = plan
            if self._persist_plans():
                self._rebuild_plan_list()

    def _edit(self) -> None:
        item = self._plan_list.currentItem()
        if not item:
            self._status.setText("请先选中要编辑的模式。")
            return
        plan = self._plans[item.text()]
        dlg = _EditorDialog(self, plan)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new = dlg.result_plan()
            self._plans.pop(item.text(), None)
            self._plans[new["name"]] = new
            if self._persist_plans():
                self._rebuild_plan_list()

    def _delete(self) -> None:
        item = self._plan_list.currentItem()
        if not item:
            self._status.setText("请先选中要删除的预设。")
            return
        name = item.text()
        self._plans.pop(name, None)
        if not self._persist_plans():
            return
        self._rebuild_plan_list()
        self._status.setText(f"已删除预设：{name}")

    def _apply_custom(self, item: QListWidgetItem) -> None:
        plan = self._plans.get(item.text())
        if not plan:
            return
        self._status.setText("正在优化…")
        self._plan_list.setEnabled(False)
        prefix = self._pp_scheme_prefix()

        def work(pl=plan, pfx=prefix):
            before = self._pp_power_snapshot()
            guid = activate_profile(pfx + pl["name"], pl.get("desc", ""), pl["params"])
            return guid is not None, before, self._pp_power_snapshot()

        def on_done(payload) -> None:
            ok, before, after = payload
            self._plan_list.setEnabled(True)
            msg = "已应用" if ok else "应用失败"
            if ok:
                text = _power_contrast(before, after)
                self._status.setText(msg + ("\n" + text if text else ""))
                self._status.setWordWrap(True)
                self._refresh()
                self._freq_refresh()
            else:
                self._status.setText(msg)

        def on_error(err: str) -> None:
            self._plan_list.setEnabled(True)
            self._status.setText(f"应用失败：{error_tail(err)}")

        run_task(work, on_done, on_err=on_error)

    def _import(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "导入电源模式", "", "JSON 配置 (*.json)")
        if not path:
            return
        plan = import_plan(path)
        if not plan:
            self._status.setText("导入失败：文件格式不正确。")
            return
        self._plans[plan["name"]] = plan
        if self._persist_plans():
            self._rebuild_plan_list()
            self._status.setText(f"已导入 {plan['name']}")

    def _export(self) -> None:
        item = self._plan_list.currentItem()
        if not item:
            self._status.setText("请先创建一个自定义电源模式。")
            return
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getSaveFileName(self, "导出电源模式", "", "JSON 配置 (*.json)")
        if not path:
            return
        ok = export_plan(self._plans[item.text()], path)
        self._status.setText(f"已导出 {item.text()}" if ok else "导出失败")
