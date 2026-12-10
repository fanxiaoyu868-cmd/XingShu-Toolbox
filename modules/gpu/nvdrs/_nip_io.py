"""
.nip XML 导入/导出（T108 自 _api 拆出）。

仅含 XML 文本侧的序列化与解析；驱动会话读写仍在 :mod:`._api`。
公开符号经 ``nvdrs`` 包与 ``_api`` re-export，旧 import 路径不变。
"""
from __future__ import annotations

import base64
import os
import xml.etree.ElementTree as ET

from ....core.log import get_logger
from ._bindings import (
    _BINARY,
    _DWORD,
    _NAME_TO_TYPE,
    _TYPE_TO_NAME,
    _TYPE_TO_XML,
    _XML_TO_TYPE,
    _ensure_init,
)
from ._session import (
    _Session,
    _find_profile,
    _profile_info,
    _read_settings,
    find_profile_by_exe,
)

logger = get_logger()


def _xml_value(item: dict) -> str:
    """把设置值转成 .nip XML 需要的字符串形式。"""
    if item["type"] == "binary":
        raw = item["value"]
        if isinstance(raw, str):
            return raw
        return base64.b64encode(bytes(raw)).decode("ascii")
    if item["type"] == "dword":
        return str(int(item["value"]))
    return str(item["value"])


def export_nip(app_exe: str | None, profile_name: str | None, out_path: str) -> str:
    """把驱动中当前的 profile 设置导出为 NIP 的 ``.nip`` XML 文件。

    用于把本机调好的配置**固化**成内置预设，供其它机器直接应用。

    :param app_exe: 可执行文件；为 ``None`` 时按 profile_name 定位
    :param profile_name: profile 名；为 ``None`` 时按 app_exe 反查
    :param out_path: 输出文件路径
    :returns: 写入的文件路径
    :raises OSError: 目录不可写
    :raises RuntimeError: 驱动不可用或找不到配置
    """
    ok, err = _ensure_init()
    if not ok:
        raise RuntimeError(err)
    with _Session() as sess:
        if not sess._ok:
            raise RuntimeError(sess.err)
        h = _find_profile(sess, profile_name) if profile_name else None
        if h is None and app_exe:
            h = find_profile_by_exe(sess, app_exe)
        if h is None:
            raise RuntimeError(
                f"驱动中未找到对应的配置（profile={profile_name or '自动'}, exe={app_exe or '-'}）。"
            )
        info = _profile_info(sess, h)
        name = info.get("name") or profile_name or "Base Profile"
        settings = _read_settings(sess, h)

    lines = [
        '<?xml version="1.0" encoding="utf-16"?>',
        "<ArrayOfProfile>",
        "  <Profile>",
        f"    <ProfileName>{_xml_escape(name)}</ProfileName>",
        "    <Executeables>",
    ]
    if app_exe:
        lines.append(f"      <string>{_xml_escape(app_exe)}</string>")
    lines.append("    </Executeables>")
    if settings:
        lines.append("    <Settings>")
        for item in settings:
            lines.extend(
                [
                    "      <ProfileSetting>",
                    f"        <SettingNameInfo>{_xml_escape(item['name'])}</SettingNameInfo>",
                    f"        <SettingID>{item['id']}</SettingID>",
                    f"        <SettingValue>{_xml_escape(_xml_value(item))}</SettingValue>",
                    f"        <ValueType>{_TYPE_TO_XML.get(_NAME_TO_TYPE.get(item['type'], _DWORD), 'Dword')}</ValueType>",
                    "      </ProfileSetting>",
                ]
            )
        lines.append("    </Settings>")
    else:
        lines.append("    <Settings />")
    lines.extend(["  </Profile>", "</ArrayOfProfile>"])

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8-sig", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return out_path


def _xml_escape(text: str) -> str:
    """XML 文本转义。"""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def parse_settings_from_nip(xml_text: str) -> list[dict]:
    """解析 ``.nip`` XML 文本为可直接喂给 :func:`apply_settings` 的设置列表。

    :param xml_text: .nip 文件内容（``ArrayOfProfile`` XML）
    :returns: ``[{"id", "name", "value", "type"}, ...]``；解析失败返回空列表
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("parse_settings_from_nip failed: %s", exc)
        return []
    out: list[dict] = []
    for prof in root.findall("Profile"):
        for item in prof.findall("Settings/ProfileSetting"):
            sid_text = (item.findtext("SettingID") or "").strip()
            if not sid_text.isdigit():
                continue
            vtype = (item.findtext("ValueType") or "Dword").strip()
            value_text = (item.findtext("SettingValue") or "").strip()
            ntype = _XML_TO_TYPE.get(vtype, _DWORD)
            if ntype == _DWORD:
                try:
                    value: object = int(value_text)
                except ValueError:
                    continue
            elif ntype == _BINARY:
                try:
                    value = base64.b64decode(value_text) if value_text else b""
                except Exception:  # noqa: BLE001
                    value = b""
            else:
                value = value_text
            out.append(
                {
                    "id": int(sid_text),
                    "name": (item.findtext("SettingNameInfo") or "").strip(),
                    "type": _TYPE_TO_NAME[ntype],
                    "value": value,
                }
            )
    return out
