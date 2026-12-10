r"""端到端回归：用户数据目录**永远不得是相对路径**（ISS-056）。

背景：交付版 v1.2.65 在一个没有 `LOCALAPPDATA` 的上下文里启动后，日志写到
`C:\Users\<user>\烬工具箱\logs\jin.log`。当时全仓 34 处写成
`os.path.join(os.environ.get("LOCALAPPDATA", "") or "", "烬工具箱")` ——
环境变量缺失时它不报错，而是安静拼出**相对路径**，于是文件落到进程的当前工作目录。
对日志只是难看；对 `color_original.json` / `services_backup.json` / `drs_snapshots\`
这些"改系统前存的原值"是致命的：写入落在 A 目录、恢复时按另一条路径去找 ⇒ 找不到 ⇒
用户失去唯一一条还原路径，而界面还显示"已备份"。

现在取值一律走 `core/paths.py`。本脚本三道检查，缺一不可：

1. **静态**：产品代码里不得再出现裸 `os.environ.get("LOCALAPPDATA"`，也不得出现
   以 `"烬工具箱"` 为参数、却没经过 `paths` 的 `os.path.join`。
2. **阳性对照**：把已知的错误写法喂给同一个检查器，它必须报错。
   （没有这一条，"0 处违规"可能只是扫描器瞎了。）
3. **动态**：子进程里删掉 `LOCALAPPDATA` 再 import 全仓模块，断言所有模块级
   `*_PATH` / `*_DIR` / `*_FILE` 常量仍是绝对路径、且不在 `cwd` 之下。

    "$PY" tests/verify_user_data_absolute.py       # 单独跑
    "$PY" tests/run_all.py --quick                 # 已入 SAFE 组

零系统写入：只 import 与读源码，子进程的数据目录指向临时沙箱。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent      # chudong_toolbox/
SKIP_DIRS = {"__pycache__", "build", "dist", "_internal", ".git", ".venv", "venv",
             "tests", "tools", "docs"}

checks = 0
failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global checks, failures
    checks += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}"
          + (f" — {detail}" if detail else ""))
    if not ok:
        failures += 1


#: 只认「空串/None 兜底」这一种形状——它才会拼出相对路径。
#: 给绝对字面量默认值（`r"C:\ProgramData"`）或 `or expanduser("~")` 的属于合法写法。
ENV_READ = re.compile(
    r'os\.environ\.get\(\s*"(LOCALAPPDATA|APPDATA|TEMP|TMP|ProgramData|SYSTEMROOT|WINDIR|USERPROFILE|ProgramFiles(?:\(x86\))?)"'
    r'\s*,\s*(?:r?""|None)\s*\)')
JOIN_OURS = re.compile(r'os\.path\.join\((?P<args>[^()]*?"烬工具箱"[^()]*?)\)', re.S)

#: 有意保留的存量点：读完后立刻用 `isabs` / 真值过滤守卫，取不到就**跳过该清理目标**。
#: 这是删除类功能的正确姿势（宁可不清理，也不能拿 CWD 当临时目录清）；
#: 换成 `env_dir` 反而会**扩大删除范围**，所以登记保留而不是统一改掉。
ENV_ALLOW = {
    "modules/cleanup/scanner.py":
        "取值仍是裸读（TEMP / USERPROFILE 缺失时会拼出相对路径），但消费侧有 "
        "`_is_usable_target()` 要求 os.path.isabs ⇒ 相对路径既不列入 scan 也不被 clean 删 "
        "（ISS-082）。刻意不改成 env_dir：那会在变量缺失时凭空造出一个删除目标。",
    "modules/tweaks/cleanup.py":
        "TEMP 有 `if temp and os.path.isabs(temp)` 守卫，注释写明是防误删运行目录下的过期文件",
}


def strip_comments(text: str) -> str:
    """把 `#` 注释抹成空白，**保留行号与列位置**。

    为什么必须抹：静态匹配是按行的裸正则，我在 `modules/gpu/nprofile.py` 的注释里
    引用了一句旧写法（`os.environ.get("ProgramFiles", "")`）来解释为什么要改，
    门禁就把这句**散文**算成一处真实违规——一个会因"我写了什么说明"而变动的指标
    没有判别力（ISS-061 同族）。
    用 tokenize 而不是 `line.split("#")[0]`：后者会把字符串里的 `#` 也当注释切掉，
    那就可能把**真代码**抹没（低估比高估危险）。
    """
    import io
    import tokenize

    lines = text.splitlines(keepends=True)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, tokenize.TokenError, ValueError, IndentationError):
        # 解析不过就退回整行匹配，并**明确告知**：宁可暂时按旧口径也不能静默放行
        print("  [!] strip_comments 无法解析该源码，退回按行匹配（可能把注释算成代码）")
        return text
    for tok in toks:
        if tok.type != tokenize.COMMENT:
            continue
        sr, sc = tok.start
        if not (1 <= sr <= len(lines)):
            continue
        line = lines[sr - 1]
        for tail in ("\r\n", "\n", "\r"):
            if line.endswith(tail):
                body = line[: -len(tail)]
                break
        else:
            body, tail = line, ""
        if sc <= len(body):
            body = body[:sc] + " " * (len(body) - sc)
        lines[sr - 1] = body + tail
    return "".join(lines)


def scan_source(text: str) -> list[str]:
    """返回违规描述列表。供真实源码与阳性对照共用同一份逻辑（**先抹注释**）。"""
    bad = []
    for i, line in enumerate(strip_comments(text).splitlines(), 1):
        m = ENV_READ.search(line)
        if m:
            bad.append(f":{i} {m.group(1)} 用空串兜底 ⇒ 变量缺失时拼出相对路径")
    for m in JOIN_OURS.finditer(text):
        args = m.group("args")
        if "LOCALAPPDATA" in args or "local_appdata" not in args:
            head = " ".join(args.split())[:70]
            bad.append(f" os.path.join({head}) 未经过 core.paths")
    return bad



def product_files():
    for dirpath, dirnames, filenames in os.walk(BASE):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(".py"):
                yield Path(dirpath) / fn


def static_scan():
    """返回 (违规列表, 命中的 allowlist 项集合)。

    allowlist 里的写法**消失**也要报"过期"——否则清单会越积越长，
    变成一批没人敢删的免罪符（本项目已有过一次手写清单被代码打脸）。
    """
    viol, hit_allow = [], set()
    for p in product_files():
        rel = str(p.relative_to(BASE)).replace("\\", "/")
        if rel == "core/paths.py":
            continue                      # 兜底链本体，唯一合法读者
        text = p.read_text(encoding="utf-8", errors="replace")
        found = scan_source(text)
        if rel in ENV_ALLOW:
            if found:
                hit_allow.add(rel)
            else:
                viol.append(f"{rel}: allowlist 已过期（该写法不在了，请删掉这条登记）")
            continue
        for v in found:
            viol.append(f"{rel}{v}")
    return viol, hit_allow



def module_files():
    out = []
    for p in product_files():
        rel = p.relative_to(BASE)
        parts = [BASE.name] + list(rel.parts)     # 必须带包名，否则相对导入找不到上级
        mod = ".".join(parts[:-1] + [parts[-1][:-3]])
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
        out.append(mod)
    return sorted(set(out))


DYNAMIC_PROBE = r"""
import os, sys, importlib, tempfile
from pathlib import Path
sb = Path(tempfile.mkdtemp(prefix="jin-abs-probe-"))
(sb / "Local").mkdir(parents=True, exist_ok=True)
# 关键：造出"LOCALAPPDATA 不存在"的环境，只留一个假的 USERPROFILE
os.environ.pop("LOCALAPPDATA", None)
os.environ["USERPROFILE"] = str(sb / "Local")
os.environ["APPDATA"] = str(sb / "Roaming")
os.environ["CHUDONG_NO_CONFIG_FLUSH"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
mods = __import__("json").loads(sys.argv[2])
cwd = os.path.realpath(os.getcwd())
bad = []
ok = 0
for m in mods:
    try:
        mod = importlib.import_module(m)
        ok += 1
    except Exception as exc:
        bad.append("%s: import %s: %s" % (m, type(exc).__name__, str(exc)[:90]))
        continue
    for attr in dir(mod):
        if not (attr.endswith("_PATH") or attr.endswith("_DIR") or attr.endswith("_FILE")):
            continue
        v = getattr(mod, attr)
        if not isinstance(v, (str, Path)) or "烬工具箱" not in str(v):
            continue
        s = str(v)
        if not os.path.isabs(s):
            bad.append("%s.%s 是相对路径: %r" % (m, attr, s))
        elif os.path.realpath(s).startswith(cwd + os.sep):
            bad.append("%s.%s 落在 cwd 之下: %r" % (m, attr, s))
        elif str(sb / "Local") not in os.path.realpath(s):
            bad.append("%s.%s 没走 USERPROFILE 兜底: %r" % (m, attr, s))
print("IMPORTED=%d" % ok)
print("BAD=%d" % len(bad))
for b in bad[:12]:
    print("  " + b)
"""


def main() -> int:
    print("== 1. 静态扫描产品代码 ==")
    viol, hit_allow = static_scan()
    check(f"无空串兜底的已知目录变量 / 未收口的数据目录拼接（{len(viol)} 处违规）",
          not viol, "；".join(viol[:4]))
    missing = sorted(set(ENV_ALLOW) - hit_allow)
    check(f"allowlist {len(ENV_ALLOW)} 项全部仍然成立（删除类站点的 isabs/真值守卫）",
          not missing, ("本轮未命中：" + "、".join(missing)) if missing else "")

    print("== 2. 阳性对照：检查器必须认得旧写法 ==")
    known_bad = (
        '_DIR = os.path.join(os.environ.get("LOCALAPPDATA", "") or "", "烬工具箱")\n'
        '_P = os.path.join(base, "烬工具箱", "x.json")\n'
        'roaming = os.environ.get("APPDATA", "")\n'
        'temp = os.environ.get("TEMP", "")\n'
        'pd = os.environ.get("ProgramData", "")\n'
        'home = os.environ.get("USERPROFILE", "")\n'
        'p86 = os.environ.get("ProgramFiles(x86)", "")\n'
    )
    hits = scan_source(known_bad)
    check(f"旧写法被抓住（{len(hits)} 条，须覆盖六个目录变量："
          f"LOCALAPPDATA/APPDATA/TEMP/ProgramData/USERPROFILE/ProgramFiles(x86)",
          len(hits) >= 7, "；".join(hits[:3]))
    legit = (
        'X = Path(os.environ.get("ProgramData", r"C:\\ProgramData")) / "NVIDIA"\n'
        'base = os.environ.get("APPDATA") or os.path.expanduser("~")\n'
        'Y = paths.env_dir("APPDATA")\n'
        '_D = paths.app_data_path("x.json")\n'
    )
    fp = scan_source(legit)
    check("合法写法不误报（绝对字面量默认值 / or expanduser / env_dir / app_data_path）",
          not fp, "；".join(fp[:3]))

    # 注释里的旧写法**不得**算成违规：这条专抓"指标被自己的散文扰动"。
    comment_only = (
        "# 旧写法 os.environ.get(\"LOCALAPPDATA\", \"\") 已经废弃\n"
        "X = paths.local_appdata()\n"
    )
    hits_comment = scan_source(comment_only)
    check("注释里引用旧写法不算违规（抹注释生效）",
          not hits_comment, "；".join(hits_comment[:3]))
    code_and_comment = (
        "# 说明\n"
        'X = os.environ.get("LOCALAPPDATA", "")\n'
    )
    hits_code = scan_source(code_and_comment)
    check("同一份文本里的**代码**写法仍被抓到（抹注释没把代码一起抹掉）",
          len(hits_code) == 1, "；".join(hits_code[:3]))

    print("== 3. 动态：删掉 LOCALAPPDATA 后 import 全仓 ==")
    import json
    mods = module_files()
    r = subprocess.run(
        [sys.executable, "-c", DYNAMIC_PROBE, str(BASE.parent), json.dumps(mods)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(BASE), timeout=600,
    )
    out = (r.stdout or "") + (r.stderr or "")
    imported = re.search(r"IMPORTED=(\d+)", out)
    badn = re.search(r"BAD=(\d+)", out)
    detail = "\n".join(ln for ln in out.splitlines() if ln.strip().startswith("烬工具箱")
                       or "Error" in ln or "Traceback" in ln)[:400]
    check(f"子进程 import 了 {len(mods)} 个模块",
          bool(imported) and int(imported.group(1)) == len(mods),
          f"实际 {imported.group(1) if imported else '?'}；{detail}")
    check("无相对路径 / 无落在 cwd 之下的数据目录常量",
          bool(badn) and int(badn.group(1)) == 0 and r.returncode == 0,
          "\n" + "\n".join(out.splitlines()[-12:]) if badn and int(badn.group(1)) else "")

    print("== 4. 行为级：删除白名单的每一项都必须是绝对路径 ==")
    # 静态正则只认一种写法，而"相对路径进删除白名单"这个**结果**可以由很多写法造出来。
    # 这里不问它怎么拼的，直接问清空变量后它交出什么。
    import json as _json
    BEHAVIOR_PROBE = r"""
import os, sys, json
os.environ["USERPROFILE"] = ""
os.environ["TEMP"] = ""
os.environ["TMP"] = ""
sys.path.insert(0, sys.argv[1])
from chudong_toolbox.modules.cleanup import scanner as sc
bad = [t for t in sc._candidate_targets() if not os.path.isabs(str(t.get("path") or ""))]
print("TARGETS=%d" % len(sc._candidate_targets()))
print("RELATIVE=%d" % len(bad))
for t in bad[:6]:
    print("  %s -> %r" % (t.get("id"), t.get("path")))
"""
    br = subprocess.run([sys.executable, "-c", BEHAVIOR_PROBE, str(BASE.parent)],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", cwd=str(BASE), timeout=300)
    bout = (br.stdout or "") + (br.stderr or "")
    m_tot = re.search(r"TARGETS=(\d+)", bout)
    m_rel = re.search(r"RELATIVE=(\d+)", bout)
    if not m_tot or not m_rel:
        check("行为级探针跑通了", False, bout[:300])
    else:
        check(f"清空 USERPROFILE/TEMP 后白名单 {m_tot.group(1)} 项里相对路径为 0",
              int(m_rel.group(1)) == 0,
              "；".join(ln.strip() for ln in [l for l in bout.splitlines()
                                             if l.strip().startswith(("  ", "Traceback"))][:4]))

    print(f"SUMMARY pass={checks - failures} fail={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
