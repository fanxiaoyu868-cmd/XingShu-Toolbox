# -*- coding: utf-8 -*-
r"""审计落点「落没落下」必须可追，而且只许有一处实现（底层审计第 6 批，ISS-159）。

`core/framework/operation.py` 的 docstring 明写：

    审计是**旁路记录**：审计落点抛错或返回假值记 ``audit_ok=False`` 并在 msg 里说一句……
    但必须可见，不许静默吞掉（ISS-059/092 同族纪律）。

改前这个承诺**只在测试注入的路径上成立**。F6 自己写了一个 `_safe_audit` 包装去捕获
异常与返回值，但它挂上去的条件是 `audit=_safe_audit if audit else None` ——
生产里没人注入：面板点一次按钮走的是 `run_group_operation(...)`（`audit=None`），
于是 F6 那个 `audit_ok` 局部变量从头到尾没被赋过值，恒为初值 `True`；
而真正落审计的 `WriteTxn._log()` 默认分支是

    try:
        log_change(...)      # 返回值直接丢弃
    except Exception:
        pass                 # 异常直接吞掉

⇒ **`log_change` 返回 False（时间线写不进去）或抛错时，用户拿到的 Result 仍然写着
`audit_ok: True`——「已记入变更时间线」这句话是编的。** 本机实测（改前三档）：

    A log_change->False   : ok=True audit_ok=True      # 假绿
    B log_change->raise   : ok=True audit_ok=True      # 假绿
    C log_change->True    : ok=True audit_ok=True      # 恰好对，但没人证明它凭什么对

这与 ISS-150/156 是同一条病的第三个位置：**规矩写在文档里，实现散成两份，而生效的那一份
恰好不是生产走的那一条**（前两次分别是 ANSI 码页与核心键集合）；判据形状又与 ISS-059/092
同族：**拿「我这儿没出错」去证明「那件事成了」**。

修法不是给 F6 的包装补一个默认分支（那还是两份捕获），而是**把可见性收到落点那一处**：
`WriteTxn._log()` 接住返回值/异常，结果记进 `WriteTxn.audit_ok`；F6 删掉自己的包装，
改读 `txn.audit_ok`。

判据四层：

① **落点必须接住结果**（AST，`core/framework/write_txn.py`）：`_log` 里对
   `log_change(...)` / `self._audit(...)` 的调用不得是裸表达式语句（丢弃返回值 = 假绿）；
   每个 `except` 分支必须给 `self.audit_ok` 记 `False`；正常路径给它记的值**必须由那个
   调用的结果导出**（硬编码 `True` 同样红）。
② **只有一个消费方**（AST，`core/framework/operation.py`）：`execute` 里的 `audit_ok`
   必须取自 `*.audit_ok`；本文件不得再定义名字含 audit 的函数、`execute` 内不得再嵌套
   函数——第二份捕获就是这么长出来的。
③ **行为**：F2 与 F6 各覆盖「返回假值 / 抛错 / 成功 / 未提交（None）」四档，并钉住
   **旁路语义**——审计失败永远不改写 `ok`。单测一律打桩假落点，绝不往生产
   `change_audit.jsonl` 写东西（ISS-088）。
④ **默认落点确实是生产路径**（AST，`modules/**`）：所有转发给 F6 管线的入口，`audit`
   形参默认值必须是 `None`。这条是 ①② 的**覆盖率前提**——哪天有人给某个入口硬塞一个
   假回调，①② 再对也测不到真实路径。

变异反证（M1-M5）用**同一个**判据函数跑改过的源码字符串（ISS-154 的教训：对照另写一份
解析就等于没做对照）。
"""
import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import _env_guard  # noqa: E402,F401  必须早于任何 chudong_toolbox 导入

REPO = Path(BASE) / "chudong_toolbox"
WRITE_TXN = REPO / "core" / "framework" / "write_txn.py"
OPERATION = REPO / "core" / "framework" / "operation.py"

#: 生产真实落点的签名：返回 bool（False = 没写进去）
SINK_FALSE = False


# --- 判据纯函数（真文件与合成变异共用这一份实现） ---------------------------


def _parents(tree):
    m = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            m[ch] = node
    return m


def _is_audit_call(node):
    """`log_change(...)` 或 `self._audit(...)`——把改动落进时间线的那一下。"""
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    if isinstance(f, ast.Name):
        return f.id == "log_change"
    return isinstance(f, ast.Attribute) and f.attr == "_audit"


def _is_audit_ok_target(t):
    return (isinstance(t, ast.Attribute) and t.attr == "audit_ok"
            and isinstance(t.value, ast.Name) and t.value.id == "self")


def _handler_records_false(body):
    for st in body:
        for node in ast.walk(st):
            if isinstance(node, ast.Assign) and any(
                    _is_audit_ok_target(t) for t in node.targets):
                v = node.value
                if isinstance(v, ast.Constant) and v.value is False:
                    return True
    return False


def _names_bound_from_audit_call(fn):
    """`landed = log_change(...)` 这类赋值里的目标名集合。"""
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and _is_audit_call(node.value):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
    return names


def _in_handler(node, fn, par):
    cur = par.get(node)
    while cur is not None and cur is not fn:
        if isinstance(cur, ast.ExceptHandler):
            return True
        cur = par.get(cur)
    return False


def _landing_issues(src):
    """判据①：`WriteTxn._log` 必须接住落点结果并记进 `self.audit_ok`。"""
    tree = ast.parse(src)
    fn = None
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef) and cls.name == "WriteTxn":
            for sub in cls.body:
                if isinstance(sub, ast.FunctionDef) and sub.name == "_log":
                    fn = sub
    if fn is None:
        return ["找不到 WriteTxn._log（判据的定位对象已不存在）"]
    issues = []
    par = _parents(tree)
    derived = _names_bound_from_audit_call(fn)

    for node in ast.walk(fn):
        # (a) 落点调用不得退化成裸表达式语句（返回值被丢弃）
        if _is_audit_call(node) and isinstance(par.get(node), ast.Expr):
            issues.append(f"第 {node.lineno} 行的落点调用是裸语句（返回值被丢弃）")
        # (b) 每个 except 都要把失败记下来
        if isinstance(node, ast.Try):
            for h in node.handlers:
                if not _handler_records_false(h.body):
                    issues.append(f"第 {h.lineno} 行的 except 没把 self.audit_ok 记成 False")

    normal = [n for n in ast.walk(fn)
              if isinstance(n, ast.Assign) and any(_is_audit_ok_target(t) for t in n.targets)
              and not _in_handler(n, fn, par)]
    if not normal:
        issues.append("_log 没有任何正常路径给 self.audit_ok 记结果")
    for n in normal:
        ok = _is_audit_call(n.value) or any(
            (isinstance(v, ast.Name) and v.id in derived) or _is_audit_call(v)
            for v in ast.walk(n.value))
        if not ok:
            issues.append(f"第 {n.lineno} 行给 self.audit_ok 赋的不是落点结果"
                          "（硬编码常量 = 用「我这里没出错」证明「事情落下了」）")
    return issues


def _consumer_issues(src):
    """判据②：F6 只许读 `txn.audit_ok`，不得再有第二份捕获。"""
    tree = ast.parse(src)
    ex = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "execute":
            ex = node
    if ex is None:
        return ["找不到 operation.execute（判据的定位对象已不存在）"]
    issues = []
    reads_attr = False
    for node in ast.walk(ex):
        if isinstance(node, ast.Attribute) and node.attr == "audit_ok":
            reads_attr = True
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "audit_ok" and not any(
                        isinstance(v, ast.Attribute) and v.attr == "audit_ok"
                        for v in ast.walk(node.value)):
                    issues.append(f"第 {node.lineno} 行的 audit_ok 没有取自 *.audit_ok")
    if not reads_attr:
        issues.append("execute 从不读取 *.audit_ok ⇒ 报告的是本地编出来的数")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and "audit" in node.name.lower():
            issues.append(f"operation.py 里又出现一份审计包装：{node.name}"
                          f"（第 {node.lineno} 行）")
    for node in ast.walk(ex):
        if node is not ex and isinstance(node, ast.FunctionDef):
            issues.append(f"execute 内部又嵌了一层函数：{node.name}"
                          f"（第 {node.lineno} 行）——捕获只许在落点那一处")
    return issues


def _sink_sites_in_core():
    """core 层里出现 `log_change` 的导入/调用点（唯一落点棘轮）。"""
    hits = []
    files = 0
    for p in sorted((REPO / "core").rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        files += 1
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and \
                    any(a.name == "log_change" for a in node.names):
                hits.append(f"{p.relative_to(REPO)}:{node.lineno} 导入")
            elif _is_log_change_call(node):
                hits.append(f"{p.relative_to(REPO)}:{node.lineno} 调用")
    return hits, files


def _is_log_change_call(node):
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id == "log_change") or \
           (isinstance(f, ast.Attribute) and f.attr == "log_change")


#: 形参根本没有默认值（= 必填，调用方每次都自己给落点）
_ABSENT = object()


def _audit_default_ok(node):
    """合格形状只有一种：`audit` 形参存在，且默认值是字面量 `None`。"""
    return node is not _ABSENT and isinstance(node, ast.Constant) and node.value is None


def _param_defaults(fn):
    a = fn.args
    names = list(a.args)
    d = list(a.defaults)
    out = {}
    pad = len(names) - len(d)
    for i, nm in enumerate(names):
        j = i - pad
        out[nm.arg] = d[j] if j >= 0 else None
    for nm, dv in zip(a.kwonlyargs, a.kw_defaults):
        out[nm.arg] = dv
    return out


def _operation_entries(src):
    """模块里「转发给 F6 管线」的入口函数：[(函数名, audit 形参默认值节点)]。"""
    out = []
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.FunctionDef):
            continue
        forwards = any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                       and c.func.id in {"_execute_operation", "execute"}
                       for c in ast.walk(node))
        if forwards:
            out.append((node.name, _param_defaults(node).get("audit", _ABSENT)))
    return out


def _sink_patch(behavior):
    """把 F2 的默认真实落点换成假 sink：**绝不碰生产 change_audit.jsonl**（ISS-088）。"""
    from chudong_toolbox.modules.audit import engine as au
    return mock.patch.object(au, "log_change", **behavior)


def _probe_op():
    from chudong_toolbox.core.framework.operation import OpStep, OperationDescriptor
    return OperationDescriptor(
        id="probe.audit.op", module="modules.probe", title="审计落点探针操作",
        steps=(OpStep(name="a", do_write=lambda: True,
                      restore=lambda: True, read_before=lambda: "old"),))


class TestLandingCaptured(unittest.TestCase):
    """判据①③：F2 落点结果可追，且旁路语义不变。"""

    def _txn(self, **kw):
        from chudong_toolbox.core.framework.write_txn import WriteTxn
        t = WriteTxn("unit", "probe", **kw)
        t.backup("a", 1)
        t.write("a", lambda: True)
        return t

    def test_默认落点返回假值时记False而写入结果不变(self):
        t = self._txn()
        with _sink_patch({"return_value": SINK_FALSE}):
            res = t.commit()
        self.assertFalse(t.audit_ok, "落点返回 False 必须记下来（改前根本看不见）")
        self.assertTrue(res.ok, "旁路语义：审计失败不得改写写入结果")

    def test_默认落点抛错时记False且不外抛(self):
        t = self._txn()
        with _sink_patch({"side_effect": ValueError("sink exploded")}):
            res = t.commit()          # 不得把异常抛给面板槽
        self.assertFalse(t.audit_ok)
        self.assertTrue(res.ok)

    def test_默认落点成功时记True且真的被调用(self):
        seen = []

        def _ok(cat, act, detail, ok):
            seen.append((cat, act, detail, ok))
            return True

        t = self._txn()
        with _sink_patch({"side_effect": _ok}):
            res = t.commit()
        self.assertIs(True, t.audit_ok)
        self.assertTrue(res.ok)
        self.assertEqual(len(seen), 1, "默认真实落点必须真的被调用一次")
        self.assertEqual(seen[0][0], "unit")
        self.assertTrue(seen[0][3], "审计的 ok 位必须反映写入结果")

    def test_注入回调返回假值同样记False(self):
        t = self._txn(audit=lambda c, a, d, ok: False)
        res = t.commit()
        self.assertFalse(t.audit_ok)
        self.assertTrue(res.ok)

    def test_注入回调返回None视为成功(self):
        """钉住 None≠失败：多数注入方以 append 收尾、没有返回值。"""
        seen = []
        t = self._txn(audit=lambda c, a, d, ok: seen.append(ok))
        t.commit()
        self.assertTrue(t.audit_ok)
        self.assertEqual(seen, [True])

    def test_未提交时为None三态可区分(self):
        t = self._txn()
        self.assertIsNone(t.audit_ok, "None=还没落 不得与 False=落失败 混为一谈")

    def test_告警走logger且不吞掉失败种类(self):
        """失败必须留痕：抛错与返回假值各打一条 warning，文案里带上落点标识。"""
        t = self._txn()
        with _sink_patch({"side_effect": ValueError("boom")}), \
                mock.patch("chudong_toolbox.core.framework.write_txn.logger") as lg:
            t.commit()
        self.assertTrue(lg.warning.called, "改前这里是 pass：什么痕迹都不留")
        text = " ".join(str(c) for c in lg.warning.call_args_list)
        self.assertIn("ValueError", text)
        self.assertIn("unit", text, "告警要能定位是哪一笔审计（category/action）")

        t2 = self._txn()
        with _sink_patch({"return_value": False}), \
                mock.patch("chudong_toolbox.core.framework.write_txn.logger") as lg2:
            t2.commit()
        text2 = " ".join(str(c) for c in lg2.warning.call_args_list)
        self.assertTrue(lg2.warning.called)
        self.assertIn("返回假值", text2, "两种失败形状要用不同措辞分开")
        self.assertNotIn("抛错", text2)


class TestConsumerReadsLanding(unittest.TestCase):
    """判据③（F6 面）：结果里的 audit_ok 必须来自落点，而不是本地初值。"""

    def test_默认路径落点失败时结果点名而操作仍成功(self):
        from chudong_toolbox.core.framework.operation import execute
        with _sink_patch({"return_value": False}):
            r = execute(_probe_op(), admin_ok=True)
        self.assertTrue(r.ok, "审计失败不得影响操作结果")
        self.assertFalse(r.extra.get("audit_ok"), "改前这里是 True（假绿）")
        self.assertIn("审计未落盘", r.msg)

    def test_默认路径落点抛错时结果点名(self):
        from chudong_toolbox.core.framework.operation import execute
        with _sink_patch({"side_effect": OSError("jsonl locked")}):
            r = execute(_probe_op(), admin_ok=True)
        self.assertTrue(r.ok)
        self.assertFalse(r.extra.get("audit_ok"))
        self.assertIn("审计未落盘", r.msg)

    def test_默认路径落点成功时不提告警(self):
        from chudong_toolbox.core.framework.operation import execute
        with _sink_patch({"return_value": True}):
            r = execute(_probe_op(), admin_ok=True)
        self.assertTrue(r.extra.get("audit_ok"))
        self.assertNotIn("审计未落盘", r.msg)

    def test_注入路径语义未回退(self):
        """收敛成一份实现之后，注入回调的抛错/假值仍然可见。"""
        from chudong_toolbox.core.framework.operation import execute

        def _boom(*a):
            raise OSError("audit sink blocked")

        for fn in (_boom, lambda *a: False):
            r = execute(_probe_op(), admin_ok=True, audit=fn)
            self.assertTrue(r.ok)
            self.assertFalse(r.extra.get("audit_ok"))
            self.assertIn("审计未落盘", r.msg)


class TestCriteriaBite(unittest.TestCase):
    """判据 ①②④ 的 AST 面 + 变异反证（同一个函数跑合成源码）。"""

    def test_write_txn判据对真文件为绿(self):
        self.assertEqual(_landing_issues(WRITE_TXN.read_text(encoding="utf-8")), [])

    def test_operation判据对真文件为绿(self):
        self.assertEqual(_consumer_issues(OPERATION.read_text(encoding="utf-8")), [])

    def test_变异M1_丢弃返回值必须红(self):
        src = WRITE_TXN.read_text(encoding="utf-8")
        mut = src.replace("                landed = log_change(self.category, "
                          "self.action, detail, res.ok)",
                          "                log_change(self.category, self.action, "
                          "detail, res.ok)")
        self.assertNotEqual(mut, src, "变异没落地，谈不上红")
        self.assertTrue(_landing_issues(mut), "回到 ISS-159 改前的形状却判绿 = 判据没牙")

    def test_变异M2_except不记False必须红(self):
        src = WRITE_TXN.read_text(encoding="utf-8")
        mut = src.replace("            self.audit_ok = False\n", "            pass\n", 1)
        self.assertNotEqual(mut, src)
        self.assertTrue(_landing_issues(mut))

    def test_变异M3_硬编码True必须红(self):
        src = WRITE_TXN.read_text(encoding="utf-8")
        mut = src.replace("self.audit_ok = True if landed is None else bool(landed)",
                          "self.audit_ok = True")
        self.assertNotEqual(mut, src)
        self.assertTrue(_landing_issues(mut))

    def test_变异M4_F6把audit_ok写死必须红(self):
        src = OPERATION.read_text(encoding="utf-8")
        mut = src.replace("audit_ok = txn.audit_ok is True", "audit_ok = True")
        self.assertNotEqual(mut, src)
        self.assertTrue(_consumer_issues(mut))

    def test_变异M5_F6再包一层捕获必须红(self):
        src = OPERATION.read_text(encoding="utf-8")
        # 用 AST 定位插入点，不再硬编码 `txn = WriteTxn(...)` 整行：
        # C2 给该调用加了 journal_dir 参数并折成两行，旧锚点会静默失配
        # ⇒ mut == src ⇒ 本条正确地报「变异没生效」。判据要随源码形状演进，
        # 但钉的语义不变：execute 里再长出一第二份审计捕获就必须红。
        tree = ast.parse(src)
        ex = next((n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == "execute"), None)
        self.assertIsNotNone(ex, "找不到 operation.execute ⇒ 判据空转")
        insert_at = ex.body[0].end_lineno     # docstring 之后，函数体内
        lines = src.splitlines(keepends=True)
        lines.insert(insert_at,
                     "    def _safe_audit(cat, act, det, ok):\n"
                     "        return audit(cat, act, det, ok)\n\n")
        mut = "".join(lines)
        self.assertNotEqual(mut, src, "变异没生效，下面会假绿")
        self.assertTrue(_consumer_issues(mut))

    def test_落点唯一性棘轮(self):
        hits, files = _sink_sites_in_core()
        print(f"[den] core/*.py 共 {files} 个，log_change 触点 {len(hits)} 处：{hits}")
        only = "core" + os.sep + "framework" + os.sep + "write_txn.py"
        odd = [h for h in hits if not h.startswith(only + ":")]
        self.assertEqual(odd, [], "core 层再开第二个审计落点 = 第二份真相")
        self.assertGreaterEqual(files, 25, "扫描面太小 = 判据空转")
        self.assertGreaterEqual(len(hits), 2, "一个触点都没找到 = 判据空转")

    def test_生产入口确实走默认落点(self):
        """判据④：这是 ①② 的覆盖率前提，不是装饰。

        形状比对（AST）而不是真调用——真调用就要真改系统，那是 LIVE 脚本的领地
        （`tests/_live_gate.py`，ISS-152：默认拒绝）。
        """
        entries = []
        bad = []
        scanned = 0
        for p in sorted((REPO / "modules").rglob("*.py")):
            if "__pycache__" in str(p):
                continue
            scanned += 1
            for name, default in _operation_entries(p.read_text(encoding="utf-8")):
                entries.append((str(p.relative_to(REPO)), name,
                                "（无默认值=必填）" if default is _ABSENT
                                else ast.dump(default) if isinstance(default, ast.AST)
                                else repr(default)))
                if not _audit_default_ok(default):
                    bad.append(entries[-1])
        print(f"[den] modules/*.py 共 {scanned} 个，转发 F6 的入口 {len(entries)} 个："
              f"{[(e[0], e[1]) for e in entries]}")
        self.assertGreaterEqual(len(entries), 3, "一个都没找到 = 判据空转")
        self.assertEqual(bad, [],
                         "这些入口的 audit 形参不是「默认值 = None」⇒ 生产路径不再走"
                         "默认真实落点，判据①②的覆盖面失效（改法要么给回 None，"
                         "要么把判据①②扩到那条注入路径上）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
