"""包内图标安全校验与官方 Registry 静态 PNG 图标规范校验（无本地缓存存储依赖）。

安全规则与主程序 ``src/core/app/icon.go`` 对齐：
- 光栅图（png/jpg/jpeg/gif/webp）校验文件头魔数；
- SVG 启用严格 XML 解析，禁止 DTD/实体/非 xml 处理指令、22 类危险/动态标签、
  ``on*`` 事件属性、外链 ``href/src/action/formaction`` 及任意属性中的非 ``#`` ``url(...)``；
- 官方 Registry 静态分发图标进一步要求为 PNG，体积 <= 1 MiB 且宽高均不超过 1024 像素。
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path
from typing import Any
from xml.parsers import expat

from app.config import (
    ICON_ALLOWED_EXTENSIONS,
    ICON_MAX_BYTES,
    REGISTRY_ICON_MAX_HEIGHT,
    REGISTRY_ICON_MAX_WIDTH,
)

BLOCKED_SUFFIXES = (".php", ".php5", ".phtml", ".html", ".htm", ".xhtml", ".svgz")

# 与主程序 src/core/app/icon.go isForbiddenSVGElement 完全一致的 22 个禁用标签
FORBIDDEN_SVG_ELEMENTS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "applet",
        "audio",
        "video",
        "canvas",
        "handler",
        "listener",
        "animate",
        "set",
        "animatetransform",
        "animatemotion",
        "animatecolor",
        "discard",
        "mpath",
        "style",
        "a",
        "image",
        "feimage",
    }
)

_FRAGMENT_ONLY_ATTRS = frozenset({"href", "src", "action", "formaction"})
_FORBIDDEN_STYLE_TOKENS = ("javascript:", "expression(", "@import", "behavior:")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class IconValidationError(ValueError):
    """图标不符合安全规范或官方目录静态图标要求。"""


def _local_name(raw: str) -> str:
    """提取带 Expat 命名空间前缀（'uri local'）后的本地名称。"""
    if " " in raw:
        return raw.rsplit(" ", 1)[-1].lower()
    if ":" in raw:
        return raw.rsplit(":", 1)[-1].lower()
    return raw.lower()


def _check_svg_attr(attr_name: str, attr_val: str) -> None:
    local = _local_name(attr_name).strip()
    if local.startswith("on"):
        raise IconValidationError(f"SVG 禁止事件属性: {attr_name}")

    val = attr_val.strip()
    lower_val = val.lower()

    if local in _FRAGMENT_ONLY_ATTRS:
        if not val.startswith("#"):
            raise IconValidationError(f"SVG 属性 {attr_name} 仅允许文档内 #fragment 引用")

    if local == "style":
        for token in _FORBIDDEN_STYLE_TOKENS:
            if token in lower_val:
                raise IconValidationError(f"SVG style 属性包含禁止内容: {token}")

    rem = lower_val
    while True:
        idx = rem.find("url(")
        if idx == -1:
            break
        after = rem[idx + 4 :].lstrip(" \t\r\n\"'")
        if not after.startswith("#"):
            raise IconValidationError("SVG 禁止外部或非 #fragment 的 url(...) 引用")
        rem = after


def validate_safe_svg(data: bytes) -> None:
    """严格校验 SVG 是否为闭合的单一被动 <svg> 文档，对齐主程序 icon.go isSafeSVG。"""
    trimmed = data.removeprefix(b"\xef\xbb\xbf").strip()
    if not trimmed or b"<svg" not in trimmed.lower():
        raise IconValidationError("SVG 文件无效：缺少 <svg> 根元素")

    saw_root = False
    root_closed = False
    depth = 0

    def on_doctype(*_args: Any) -> None:
        raise IconValidationError("SVG 禁止包含 <!DOCTYPE> 或 DTD 声明")

    def on_entity(*_args: Any) -> None:
        raise IconValidationError("SVG 禁止包含实体声明")

    def on_external_entity(*_args: Any) -> int:
        raise IconValidationError("SVG 禁止外部实体引用")

    def on_pi(target: str, _data: str) -> None:
        if target.lower() != "xml":
            raise IconValidationError(f"SVG 禁止非 xml 处理指令: <?{target}?>")

    def on_char_data(text: str) -> None:
        if (not saw_root or root_closed) and text.strip():
            raise IconValidationError("SVG 根元素外部禁止包含非空白文本")

    def on_start_element(name: str, attrs: dict[str, str]) -> None:
        nonlocal saw_root, depth
        if root_closed:
            raise IconValidationError("SVG 仅允许单一顶层 <svg> 根元素")
        local = _local_name(name)
        if not saw_root:
            if local != "svg":
                raise IconValidationError(f"SVG 根元素必须是 <svg>，收到 <{local}>")
            saw_root = True
        if local in FORBIDDEN_SVG_ELEMENTS:
            raise IconValidationError(f"SVG 包含禁止元素: <{local}>")
        for attr_k, attr_v in attrs.items():
            _check_svg_attr(attr_k, attr_v)
        depth += 1

    def on_end_element(_name: str) -> None:
        nonlocal root_closed, depth
        depth -= 1
        if depth < 0:
            raise IconValidationError("SVG 标签未正确闭合")
        if depth == 0:
            root_closed = True

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartDoctypeDeclHandler = on_doctype
    parser.EntityDeclHandler = on_entity
    parser.UnparsedEntityDeclHandler = on_entity
    parser.NotationDeclHandler = on_entity
    parser.ExternalEntityRefHandler = on_external_entity
    parser.ProcessingInstructionHandler = on_pi
    parser.CharacterDataHandler = on_char_data
    parser.StartElementHandler = on_start_element
    parser.EndElementHandler = on_end_element

    try:
        parser.Parse(trimmed, True)
    except IconValidationError:
        raise
    except expat.ExpatError as exc:
        raise IconValidationError(f"SVG XML 语法无效: {exc}") from exc

    if not (saw_root and root_closed and depth == 0):
        raise IconValidationError("SVG 必须是完整闭合的单一 <svg> 文档")


def _validate_raster_magic(ext: str, data: bytes) -> None:
    """校验光栅图片文件头魔数，确保与主程序 http.DetectContentType 一致。"""
    if ext == "png":
        if not data.startswith(_PNG_SIGNATURE):
            raise IconValidationError("PNG 图标文件内容损坏或与后缀不匹配")
    elif ext in {"jpg", "jpeg"}:
        if not data.startswith(b"\xff\xd8\xff"):
            raise IconValidationError("JPEG 图标文件内容损坏或与后缀不匹配")
    elif ext == "gif":
        if not data.startswith((b"GIF87a", b"GIF89a")):
            raise IconValidationError("GIF 图标文件内容损坏或与后缀不匹配")
    elif ext == "webp":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise IconValidationError("WebP 图标文件内容损坏或与后缀不匹配")


def _normalize_svg(data: bytes) -> bytes:
    """已通过安全校验的 SVG 补上 XML 声明，确保以 ``<?xml`` 开头。"""
    cleaned = data.removeprefix(b"\xef\xbb\xbf")
    text = cleaned.lstrip()
    if text.startswith(b"<?xml"):
        return cleaned
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + cleaned


def validate_icon_bytes(filename: str, data: bytes) -> tuple[str, bytes]:
    """校验包内图标字节并返回 ``(ext, normalized_bytes)``。"""
    if not data:
        raise IconValidationError("图标文件为空")
    if len(data) > ICON_MAX_BYTES:
        limit_kb = ICON_MAX_BYTES // 1024
        raise IconValidationError(f"图标不能超过 {limit_kb}KB，当前 {len(data) // 1024}KB")

    suffix = Path(filename or "").suffix.lower()
    if suffix in BLOCKED_SUFFIXES:
        raise IconValidationError(f"禁止的图标后缀: {suffix}")
    ext = suffix.lstrip(".")
    if not ext or ext not in ICON_ALLOWED_EXTENSIONS:
        allowed = " / ".join(ICON_ALLOWED_EXTENSIONS)
        raise IconValidationError(f"不支持的图标格式，仅允许: {allowed}")

    if ext == "svg":
        validate_safe_svg(data)
        data = _normalize_svg(data)
    else:
        _validate_raster_magic(ext, data)
    return ext, data


def parse_png_dimensions(data: bytes) -> tuple[int, int]:
    """解析并校验 PNG IHDR 块（魔数、长度、类型、宽高与 CRC32），返回 ``(width, height)``。"""
    if len(data) < 33 or not data.startswith(_PNG_SIGNATURE):
        raise IconValidationError("PNG 文件头损坏或不完整")
    chunk_len = struct.unpack(">I", data[8:12])[0]
    chunk_type = data[12:16]
    if chunk_len != 13 or chunk_type != b"IHDR":
        raise IconValidationError("PNG 缺少有效的 IHDR 头部块")
    ihdr_body = data[16:29]
    expected_crc = struct.unpack(">I", data[29:33])[0]
    actual_crc = zlib.crc32(chunk_type + ihdr_body) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise IconValidationError("PNG IHDR 块 CRC32 校验失败")
    width, height = struct.unpack(">II", ihdr_body[:8])
    if width <= 0 or height <= 0:
        raise IconValidationError(f"PNG 尺寸无效: {width}x{height}")
    return int(width), int(height)


def validate_registry_png_icon(
    filename: str,
    data: bytes,
    *,
    max_width: int = REGISTRY_ICON_MAX_WIDTH,
    max_height: int = REGISTRY_ICON_MAX_HEIGHT,
) -> dict[str, Any]:
    """校验官方静态目录分发所需的 PNG 图标（PNG、<=1 MiB、IHDR 合法且宽高 <= 1024）。"""
    ext, payload = validate_icon_bytes(filename, data)
    if ext != "png":
        raise IconValidationError(f"官方目录静态图标仅提取 PNG 格式，当前为 {ext!r}")
    width, height = parse_png_dimensions(payload)
    if width > max_width or height > max_height:
        raise IconValidationError(
            f"PNG 图标尺寸 ({width}x{height}) 超过官方目录上限 {max_width}x{max_height}"
        )
    return {
        "ext": "png",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": len(payload),
        "width": width,
        "height": height,
        "data": payload,
    }


_validate_icon_bytes = validate_icon_bytes
