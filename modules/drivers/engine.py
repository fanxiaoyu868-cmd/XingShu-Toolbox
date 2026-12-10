"""第三方驱动存储：只读盘点 + 导出备份（P4 / B3，**只读先行**）。

公开 API：

* :func:`list_drivers` — `pnputil /enum-drivers` 解析成结构化清单（**只读**）
* :func:`export_driver` — 把一个驱动包导出成目录（`/export-driver`），备份的原值形态
* :func:`default_backup_dir` — 默认备份根目录（本工具数据目录，绝对路径）

本机实测（2026-10-04，管理员 PowerShell 之外的直接 subprocess）：

* `/enum-drivers` 输出 **44** 条记录、**GBK 码页**、字段是中文标签：
  发布名称 / 原始名称 / 提供程序名称 / 类名 / 类 GUID / 驱动程序版本 / 签名者姓名，
  可选 扩展 ID（本机 3 条有）。
* `/export-driver oem1.inf <dir>` rc=0，stdout 是中文"驱动程序包已成功导出"，
  落地 **210 个文件 / 2,777,005,467 字节（约 2.58 GiB）**——一个 NVIDIA 显示驱动包就这么大。

三条纪律由这些实测决定：

1. **成败不信 rc、也不信中文成功文案**（换语言系统那句就不存在，与 ISS-062 同族），
   改判"目标子树里真的出现 `.inf` 且非空"——与 `power/powercfg.py::export_scheme` 同一口径。
2. **导出前先查可用空间**并回报真实落盘字节数：2.6 GiB 这种量级不能盲写，
   更不能"导出所有"不打招呼（默认**只导出点名那一个**，没有 `export_all` 的隐式全量）。
3. **字段认不出来就说不认得**：中/英标签表之外的系统（如德/法语）走**值形态兜底**，
   只能确定 发布名称 / 原始名称 / 类 GUID / 版本，其余文本进 `unassigned` 原样带出，
   并把 `labels_recognized=False` 交给调用方显示——**不把陌生标签猜成 provider/class/signer**。

本轮刻意**不做** `/delete-driver`：删除驱动包不可逆，且它是"导出成功才谈得上"的动作；
先只把"看得见 + 备份得下来"落地，删除等 UI 与二次确认就位后再议（AGENTS.md §4 铁律）。
"""
from __future__ import annotations

import re
import subprocess

from ...core.log import get_logger
from ...core.paths import app_data_path
from ...core.result import Result
from ...core.subproc import CMD_ENCODING, CMD_ERRORS

#: 本机 `/enum-drivers` 约 44 条，实测毫秒级；给足余量但别无限等。
_TIMEOUT = 120

#: 已复核的标签→键映射。zh 那组是**本机实测字面**；en 那组来自微软文档，
#: 本机（中文系统）无法实测，认不上时会落到值形态兜底，不会错分配。
_LABEL_KEYS: dict[str, dict[str, str]] = {
    "zh": {
        "发布名称": "published",
        "原始名称": "original",
        "提供程序名称": "provider",
        "类名": "class_name",
        "类 GUID": "class_guid",
        "类GUID": "class_guid",
        "驱动程序版本": "driver_version",
        "签名者姓名": "signer",
        "扩展 ID": "extended_id",
        "扩展ID": "extended_id",
    },
    "en": {
        "Published Name": "published",
        "Original Name": "original",
        "Provider Name": "provider",
        "Class Name": "class_name",
        "Class GUID": "class_guid",
        "Driver Version": "driver_version",
        "Signer Name": "signer",
        "Extended ID": "extended_id",
    },
}

_PUBLISHED_RX = re.compile(r"^oem\d+\.inf$", re.I)
_INF_RX = re.compile(r"^[^\s]+\.inf$", re.I)
_GUID_RX = re.compile(r"^\{[0-9a-fA-F-]{36}\}$")
_DATE_VERSION_RX = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}\s+\S+")
_SPLIT_RX = re.compile(r"[:：]")

logger = get_logger()


def _run(args: list[str], timeout: int = _TIMEOUT) -> subprocess.CompletedProcess:
    logger.debug("pnputil %s", " ".join(args))
    return subprocess.run(
        ["pnputil", *args],
        capture_output=True,
        text=True,
        encoding=CMD_ENCODING,
        errors=CMD_ERRORS,
        timeout=timeout,
    )


def _split_line(line: str) -> tuple[str, str] | None:
    """把 `标签:   值` 拆成两半；没有分隔符的行返回 None。"""
    parts = _SPLIT_RX.split(line, maxsplit=1)
    if len(parts) != 2:
        return None
    return parts[0].strip(), parts[1].strip()


def _by_value_shape(rec: dict, value: str) -> bool:
    """值形态兜底：只分配**形状能确定**的字段，其余留给调用方。"""
    if _PUBLISHED_RX.match(value):
        rec["published"] = value
        return True
    if _INF_RX.match(value):
        rec["original"] = value
        return True
    if _GUID_RX.match(value):
        if "class_guid" not in rec:
            rec["class_guid"] = value
        else:
            rec["extended_id"] = value
        return True
    if _DATE_VERSION_RX.match(value):
        rec["driver_version"] = value
        return True
    return False


def parse_enum(text: str) -> dict:
    """把 `/enum-drivers` 的整段输出解析成 ``{"items", "labels_recognized", "unknown_labels"}``。

    记录之间以空行分隔；每条记录是若干 `标签: 值` 行。
    **标签命中映射表** 与 **值形态兜底** 两条路都会走：前者给全字段，
    后者只给确定字段，两者都给不出的原文进 `unassigned`，不做猜测分配。
    """
    items: list[dict] = []
    unknown: set[str] = set()
    labeled = 0
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = [l for l in block.split("\n") if l.strip()]
        if not lines:
            continue
        rec: dict = {"unassigned": []}
        for line in lines:
            split = _split_line(line)
            if not split:
                rec["unassigned"].append(line)
                continue
            label, value = split
            key = None
            for table in _LABEL_KEYS.values():
                if label in table:
                    key = table[label]
                    labeled += 1
                    break
            if key:
                rec[key] = value
            elif not _by_value_shape(rec, value):
                unknown.add(label)
                rec["unassigned"].append(f"{label}|{value}")
        if any(k in rec for k in ("published", "original", "class_guid", "driver_version")):
            rec["unassigned"] = sorted(rec["unassigned"])
            items.append(rec)
    # 头部说明行（"Microsoft PnP 工具"）不是记录，已被上面的字段检查挡掉
    return {
        "items": items,
        "labels_recognized": labeled > 0,
        "unknown_labels": sorted(unknown),
    }


def list_drivers() -> dict:
    """只读盘点第三方驱动包。返回 ``{"ok","msg","count","items",...}``。

    不写注册表、不写文件、不改服务——这条路径的任何副作用都只可能是 pnputil 自己的
    只读查询。失败（非 Windows / 命令不可用 / 超时）一律 ``ok=False`` 并说明原因，
    **绝不返回空清单冒充"这台机器没有第三方驱动"**（那是 ISS-059 那一族）。
    """
    try:
        r = _run(["/enum-drivers"])
    except FileNotFoundError:
        return Result.failure("找不到 pnputil，无法盘点驱动（仅 Windows 可用）").as_dict()
    except subprocess.TimeoutExpired:
        return Result.failure(f"pnputil /enum-drivers 超时（>{_TIMEOUT}s）").as_dict()
    except Exception as exc:  # noqa: BLE001 - 只读盘点不得把异常抛给调用方
        logger.warning("pnputil /enum-drivers 异常: %s", exc)
        return Result.failure(f"盘点驱动异常：{type(exc).__name__}: {exc}").as_dict()
    if r.returncode not in (0,):
        return Result.failure(
            f"pnputil /enum-drivers 返回码 {r.returncode}",
            stderr=(r.stderr or "")[:200]).as_dict()
    parsed = parse_enum(r.stdout or "")
    if not parsed["items"]:
        # rc=0 但一条都没解析出来：要么真的没有第三方包，要么输出格式没认出来。
        # 二者对用户是两件事，所以这里**不**替用户下"没有驱动"的结论。
        msg = ("没解析出任何驱动包。若这台机器确实没有第三方驱动包则属正常；"
               "若有则说明输出格式未被识别，请把工具箱目录里的原始输出留着反馈。")
        if not parsed["labels_recognized"]:
            msg = ("这台机器的 pnputil 输出标签不在已识别的中/英映射表里，"
                   "为免把陌生字段猜错含义，未给结论。")
        return Result(ok=False, msg=msg, extra={
            "count": 0, "items": [], "unknown_labels": parsed["unknown_labels"],
            "labels_recognized": parsed["labels_recognized"]}).as_dict()
    return Result(ok=True, msg=f"第三方驱动包 {len(parsed['items'])} 个", extra={
        "count": len(parsed["items"]),
        "items": parsed["items"],
        "labels_recognized": parsed["labels_recognized"],
        "unknown_labels": parsed["unknown_labels"],
    }).as_dict()


def default_backup_dir() -> str:
    """默认备份根目录（本工具数据目录下，绝对路径）。"""
    return app_data_path("driver_backup")


def _tree_stats(root: str) -> tuple[int, int, bool]:
    """返回 ``(文件数, 总字节, 是否有非空 .inf)``；目录不存在给 (0,0,False)。"""
    import os

    files = 0
    total = 0
    has_inf = False
    for _dir, _sub, names in os.walk(root):
        for n in names:
            p = os.path.join(_dir, n)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            files += 1
            total += size
            if n.lower().endswith(".inf") and size > 0:
                has_inf = True
    return files, total, has_inf


def export_driver(published: str, dest_dir: str | None = None,
                  *, min_free_mb: int = 1024) -> dict:
    """把一个驱动包导出到 ``dest_dir``，作为"改动前的原值"留档。

    ``published`` 必须是 `/enum-drivers` 里的发布名称（形如 ``oem12.inf``）——
    这里**不接受通配**：`*` 会一次导出全部驱动包，本机实测单个 NVIDIA 包就有 2.6 GiB，
    全量不是一个可以顺手触发的动作。

    判据只看落盘事实：目标子树里出现**非空 `.inf`** 才算成功；
    rc=0 与中文成功文案都不作数（换语言系统那句文案就不存在）。
    导出前先查目标盘可用空间，不足即拒写并说明差额——避免写到一半把用户盘塞满。
    """
    name = (published or "").strip()
    if not _PUBLISHED_RX.match(name):
        return Result.skipped(
            f"发布名称形如 oemN.inf，收到的是 {name!r}；不接受通配或原始名称").as_dict()

    root = (dest_dir or default_backup_dir())
    target = _join(root, name)
    free = _free_bytes(target)
    if free is not None and free < min_free_mb * 1024 * 1024:
        return Result.failure(
            f"目标盘可用空间不足：需至少 {min_free_mb} MB，实际 {free // (1024 * 1024)} MB；"
            f"未写入任何文件").as_dict()

    try:
        import os

        os.makedirs(target, exist_ok=True)
    except OSError as exc:
        return Result.failure(f"创建导出目录失败，未改动系统：{type(exc).__name__}: {exc}",
                              path=target).as_dict()

    try:
        r = _run(["/export-driver", name, target], timeout=900)
    except FileNotFoundError:
        return Result.failure("找不到 pnputil，无法导出驱动（仅 Windows 可用）").as_dict()
    except subprocess.TimeoutExpired:
        return Result.failure("pnputil /export-driver 超时（>900s），"
                              f"已落地的文件留在 {target}").as_dict()

    files, total, has_inf = _tree_stats(target)
    if not has_inf:
        return Result.failure(
            f"导出未见落地文件（期望 {target} 下出现 .inf，实际 {files} 个文件）；"
            f"pnputil 返回码 {r.returncode}",
            path=target, files=files, bytes=total).as_dict()
    logger.info("已导出驱动 %s 到 %s（%d 个文件 / %d 字节）", name, target, files, total)
    return Result(ok=True,
                  msg=f"已导出 {name}：{files} 个文件 / {total:,} 字节 → {target}",
                  extra={"path": target, "files": files, "bytes": total,
                         "published": name,
                         "stderr": (r.stderr or "")[:200]}).as_dict()


def _join(root: str, name: str) -> str:
    import os

    return os.path.join(root, name)


def _free_bytes(path: str) -> int | None:
    """目标所在盘的可用字节数；读不到返回 ``None``（**不当成 0 拒写，也不当成充足放行**）。"""
    import os

    drive = os.path.abspath(path)[:2]
    if not drive.endswith(":"):
        drive = "/"
    try:
        usage = _dashboard_disk_usage(drive + "\\")
    except Exception as exc:  # noqa: BLE001 - 空间探测失败只影响"能不能提前拦"
        logger.debug("读取磁盘可用空间失败（不阻断导出判定）: %s", exc)
        return None
    return usage if isinstance(usage, int) else None


def _dashboard_disk_usage(path: str) -> int | None:
    """复用 :func:`modules.dashboard.system.get_disk_usage`（不另写一份 GetDiskFreeSpaceExW）。

    它给的是**保留一位小数的 GB**，所以本模块的空间闸门粒度是 0.1 GB ——
    对"至少 1 GB 才允许导出"这个判据足够；要更细的判据得改那个函数，不在本轮范围。
    """
    from ..dashboard.system import get_disk_usage

    free_gb = get_disk_usage(path).get("free_gb")
    return int(free_gb * (1024 ** 3)) if isinstance(free_gb, (int, float)) else None
