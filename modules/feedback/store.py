"""错误报告与反馈存储层（v1.2.5 新模块：反馈与报告）。

数据目录：``%LOCALAPPDATA%\\烬工具箱\\feedback_reports.json``
（与 scheduler / power / tweaks 等模块保持一致的项目数据目录约定）。

职责：
* 录入并保存错误 / 异常 / 错位详情（本地 JSON 持久化）；
* 列出、删除、清空已记录报告；
* 将已记录报告（及可选的自由反馈文字）导出为 JSON / Markdown / 纯文本文件，
  便于提交给开发者或分享排查。

所有写入均走「临时文件 + ``os.replace``」的原子写，避免崩溃损坏 JSON。
"""
from __future__ import annotations

from ...core import paths
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from ...core.log import get_logger

logger = get_logger()

# 与项目其它模块一致：%LOCALAPPDATA%\烬工具箱
_DATA_DIR = paths.app_data_dir()
_REPORTS_FILE = "feedback_reports.json"

#: 报告类型下拉选项（错误 / 异常 / 错位 / 其他）。
REPORT_TYPES: tuple[str, ...] = ("错误", "异常", "错位", "其他")

#: 导出格式下拉选项。
EXPORT_FORMATS: tuple[str, ...] = ("Markdown", "JSON", "纯文本")


def reports_path() -> Path:
    """返回反馈报告 JSON 的完整路径。"""
    return Path(_DATA_DIR) / _REPORTS_FILE


def _ensure_dir() -> Path:
    p = Path(_DATA_DIR)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001 - 记录但不阻断上层
        logger.warning("创建反馈数据目录失败：%s", exc)
    return p


def _preserve_unreadable(p: Path) -> None:
    """把无法解析/损坏的报告文件移到带时间戳的 ``.bak`` 副本。

    防止「读失败 → 返回空列表 → 下一次保存把原文件整个覆盖」造成历史数据
    永久抹除（M-1）：宁可让文件先备份留底，也不静默丢弃。
    """
    try:
        backup = p.with_name(
            f"{p.stem}.bak-{datetime.now().strftime('%Y%m%d%H%M%S')}{p.suffix}"
        )
        os.replace(p, backup)
        logger.warning("反馈报告文件读取失败，原文件已备份到 %s，避免被后续写入覆盖。", backup)
    except Exception as exc:  # noqa: BLE001
        logger.warning("备份反馈报告文件失败：%s（后续写入可能覆盖原数据）", exc)


def load_reports() -> list[dict]:
    """读取全部已记录报告；文件缺失返回空列表。

    文件存在但**读取失败/内容非列表**时：先把原文件备份为 ``.bak-*`` 再返回空列表，
    ——保证后续任何写操作都不会抹除历史数据（损坏文件保留可人工恢复）。
    """
    p = reports_path()
    if not p.exists():
        return []
    try:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:
        logger.warning("读取反馈报告失败：%s", exc)
        _preserve_unreadable(p)
        return []
    if not isinstance(data, list):
        logger.warning("反馈报告文件内容不是列表（可能被外部改写），已备份原文件。")
        _preserve_unreadable(p)
        return []
    return data


def _save_all(reports: list[dict]) -> None:
    """原子写回全部报告（临时文件 + os.replace；失败时回退直接写）。"""
    p = reports_path()
    _ensure_dir()
    data = json.dumps(reports, ensure_ascii=False, indent=2)
    try:
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, p)
    except OSError:
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(data)


def add_report(type_: str, title: str, detail: str, screenshot: str = "") -> dict:
    """新增一条报告并持久化，返回新建的记录字典。"""
    reports = load_reports()
    rec = {
        "id": uuid.uuid4().hex[:12],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "type": type_ if type_ in REPORT_TYPES else "其他",
        "title": (title or "").strip(),
        "detail": (detail or "").strip(),
        "screenshot": (screenshot or "").strip(),
    }
    reports.append(rec)
    _save_all(reports)
    return rec


def delete_report(rid: str) -> None:
    """按 id 删除一条报告。"""
    reports = [r for r in load_reports() if r.get("id") != rid]
    _save_all(reports)


def clear_reports() -> None:
    """清空全部报告。"""
    _save_all([])


def render_reports(reports: list[dict], fmt: str, feedback_text: str) -> str:
    """把报告（及可选自由反馈文字）渲染为字符串，不写盘。

    ``fmt`` 为 ``EXPORT_FORMATS`` 之一：``JSON`` / ``Markdown`` / ``纯文本``。
    供「导出为文件」与「复制到剪贴板」复用同一套渲染逻辑。
    """
    fmt = fmt if fmt in EXPORT_FORMATS else "纯文本"
    if fmt == "JSON":
        payload = {
            "tool": "星枢工具箱",
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "feedback": (feedback_text or "").strip(),
            "reports": reports,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)
    if fmt == "Markdown":
        return _to_markdown(reports, feedback_text)
    return _to_plain(reports, feedback_text)


def export_reports(reports: list[dict], fmt: str, feedback_text: str, path: str) -> None:
    """把 ``render_reports`` 的结果写出到 ``path``。

    任何写入异常都原样抛出，由调用方（UI）捕获并提示。
    """
    text = render_reports(reports, fmt, feedback_text)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _to_markdown(reports: list[dict], feedback_text: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = []
    lines.append("# 星枢工具箱 反馈与错误报告")
    lines.append("")
    lines.append(f"- 导出时间：{now}")
    lines.append(f"- 报告数量：{len(reports)}")
    lines.append("")
    if (feedback_text or "").strip():
        lines.append("## 用户反馈")
        lines.append("")
        lines.append((feedback_text or "").strip())
        lines.append("")
    if reports:
        lines.append("## 错误报告")
        lines.append("")
        for r in reports:
            lines.append(
                f"### [{r.get('type', '其他')}] {r.get('title', '')} "
                f"（{r.get('created_at', '')}）"
            )
            lines.append("")
            if r.get("detail"):
                lines.append(r["detail"])
                lines.append("")
            if r.get("screenshot"):
                lines.append(f"- 截图：{r['screenshot']}")
                lines.append("")
    return "\n".join(lines)


def _to_plain(reports: list[dict], feedback_text: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = []
    lines.append("星枢工具箱 反馈与错误报告")
    lines.append(f"导出时间：{now}")
    lines.append(f"报告数量：{len(reports)}")
    lines.append("=" * 40)
    if (feedback_text or "").strip():
        lines.append("【用户反馈】")
        lines.append((feedback_text or "").strip())
        lines.append("=" * 40)
    for r in reports:
        lines.append(f"[{r.get('type', '其他')}] {r.get('title', '')}  ({r.get('created_at', '')})")
        if r.get("detail"):
            lines.append(r["detail"])
        if r.get("screenshot"):
            lines.append(f"截图：{r['screenshot']}")
        lines.append("-" * 40)
    return "\n".join(lines)


def _redact_text(text: str) -> str:
    """脱敏用户名与常见用户目录前缀，避免排障包外泄个人路径。"""
    import os
    import re

    out = str(text or "")
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if user and len(user) >= 2:
        out = re.sub(rf"(?i)(?:Users|用户)[\\/]{re.escape(user)}", r"Users\\<USER>", out)
    return out


def export_support_bundle(dest_zip_path: str) -> dict:
    """只读收集并脱敏环境、日志尾部、最近审计与反馈报告，打包写入 ``dest_zip_path``。"""
    import json
    import os
    import zipfile
    from ... import __version__
    from ...core.log import tail_lines
    from ...core.result import Result

    out_path = str(dest_zip_path or "").strip()
    if not out_path:
        return Result(ok=False, msg="未指定排障包保存路径").as_dict()

    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    meta = {
        "app": "星枢工具箱",
        "version": __version__,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    try:
        from ..audit.engine import list_changes

        audits = list_changes(limit=50)
    except Exception as exc:  # noqa: BLE001 - 审计读不到不影响其余排障项导出
        logger.debug("排障包读取审计失败：%s", exc)
        audits = [{"error": type(exc).__name__}]

    try:
        log_tail = "\n".join(_redact_text(line) for line in tail_lines(300))
    except Exception as exc:  # noqa: BLE001 - 日志读不到不影响导出
        logger.debug("排障包读取日志失败：%s", exc)
        log_tail = f"(日志不可用: {type(exc).__name__})"

    try:
        reports = load_reports()
    except Exception as exc:  # noqa: BLE001
        logger.debug("排障包读取反馈列表失败：%s", exc)
        reports = [{"error": type(exc).__name__}]

    tmp_path = out_path + ".tmp"
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
            zf.writestr("audit_recent.json", _redact_text(json.dumps(audits, ensure_ascii=False, indent=2)))
            zf.writestr("reports.json", _redact_text(json.dumps(reports, ensure_ascii=False, indent=2)))
            zf.writestr("jin_tail.log", log_tail)
        os.replace(tmp_path, out_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("排障包写入失败：%s: %s", type(exc).__name__, exc)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError as rm_exc:
            logger.debug("清理临时排障包失败：%s", rm_exc)
        return Result(ok=False, msg=f"排障包写入失败（{type(exc).__name__}）").as_dict()

    return Result(
        ok=True,
        msg=f"排障包已导出至：{out_path}",
        extra={"path": out_path, "audit_count": len(audits), "report_count": len(reports)},
    ).as_dict()
