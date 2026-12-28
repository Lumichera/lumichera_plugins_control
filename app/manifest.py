"""扩展 manifest.json 契约校验与扩展压缩包静态检查（schema_version 1）。

与主程序文档 expand-manifest-spec.md 及源码 core/app/{manifest,compat,preflight}.go 对齐：
- manifest.id == 商店 Id == app.toml 实例 id == 图标文件名
- schema_version 固定 1，kind 固定 expand
- type 须属于可发布能力类型（Storage / MediaProcessing / FaceDetect / ImageTextToVector / GeoDetect；禁止新发布 Backup）
- 类型与运行模式配对：Storage / MediaProcessing 仅允许 managed（gRPC/1/mTLS），其余公开类型仅允许 external
- MediaProcessing 必填 media_protocol_version 与 transport，且不得声明 storage_* / config_schema
- name 非空且 UTF-8 编码 ≤32 字节；version 必填非空
- mode 为 managed 或 external：
  - managed 强制 runtime.env_type ∈ {binary, venv, system} 与 runtime.command 非空；
    args 禁止 --service-url；拒绝 source=download && required=true 的模型
  - external 禁止声明 runtime.env_type，无 runtime 时不注入托管默认配置
- 完整保留 compatibility、models、runtime.required_files、runtime.check_args 及顶层未知扩展字段
- 静态包检查覆盖全包路径/symlink/重名/真实解压总量/单层根/资源/权限/bundled 模型/图标安全；
  不执行 check_args 或拉起子进程（动态预检由主程序在目标宿主执行）。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import stat
import struct
import zipfile
import zlib
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, BinaryIO

from app.config import (
    EXPAND_ARCHIVE_MAX_FILES,
    EXPAND_ENV_TYPES,
    EXPAND_KIND,
    EXPAND_MODEL_SOURCES,
    EXPAND_MODES,
    EXPAND_NAME_MAX_BYTES,
    EXPAND_PACKAGE_MAX_BYTES,
    EXPAND_SCHEMA_VERSION,
    EXPAND_SUPPORTED_PROTOCOL_VERSION,
    EXPAND_TYPE_MODES,
    GRPC_MANAGED_EXPAND_TYPES,
    ICON_MAX_BYTES,
    MEDIA_MIN_SERVICE_VERSION,
    MEDIA_PROTOCOL_VERSION,
    PUBLISHABLE_EXPAND_TYPES,
    STORAGE_CONFIG_SCHEMA_MAX_ALIASES,
    STORAGE_CONFIG_SCHEMA_MAX_BYTES,
    STORAGE_CONFIG_SCHEMA_MAX_DESCRIPTION_BYTES,
    STORAGE_CONFIG_SCHEMA_MAX_ENUM_OPTIONS,
    STORAGE_CONFIG_SCHEMA_MAX_FIELDS,
    STORAGE_CONFIG_SCHEMA_MAX_GROUPS,
    STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES,
    STORAGE_CONFIG_SCHEMA_MAX_PATTERN_BYTES,
    STORAGE_CONFIG_SCHEMA_RESERVED_KEY,
    STORAGE_MIN_SERVICE_VERSION,
    STORAGE_PROTOCOL_VERSION,
    STORAGE_TRANSPORT,
)
from app.icons import IconValidationError, validate_icon_bytes
from app.ids import ITEM_ID_HINT, is_valid_item_id
from app.semver import compare_semver, is_valid_platform_token, parse_semver, validate_version_range

DEFAULT_HEALTH_PATH = "/model/status"
DEFAULT_HEALTH_INTERVAL_SEC = 15
MAX_HEALTH_INTERVAL_SEC = 3600
DEFAULT_HEALTH_TIMEOUT_SEC = 5
MAX_HEALTH_TIMEOUT_SEC = 300
DEFAULT_HEALTH_READY_TIMEOUT_SEC = 120
MAX_HEALTH_READY_TIMEOUT_SEC = 3600
DEFAULT_AUTO_START = True

MAX_MANIFEST_BYTES = 256 * 1024
ZIP_STREAM_CHUNK = 256 * 1024
WINDOWS_PATHEXT = (".com", ".exe", ".bat", ".cmd")
UNIX_OS_TOKENS = frozenset({"linux", "darwin", "freebsd", "openbsd", "netbsd"})

_KNOWN_TOP_KEYS = frozenset(
    {
        "schema_version",
        "id",
        "kind",
        "type",
        "name",
        "version",
        "author",
        "homepage",
        "description",
        "icon",
        "protocol_version",
        "mode",
        "compatibility",
        "health",
        "runtime",
        "models",
        "storage_type",
        "storage_protocol_version",
        "media_protocol_version",
        "transport",
        "config_schema",
    }
)

_KNOWN_COMPAT_KEYS = frozenset(
    {
        "os",
        "arch",
        "min_service_version",
        "max_service_version",
    }
)


class ManifestValidationError(ValueError):
    """manifest.json 或扩展 ZIP 安装包不符合契约规范。"""


_STORAGE_TYPE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}\Z", re.ASCII)
_CONFIG_FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z", re.ASCII)
_STORAGE_TRANSPORT_KEYS = frozenset(STORAGE_TRANSPORT)
_STORAGE_FIELD_TYPES = frozenset(
    {"string", "integer", "number", "boolean", "enum", "string_array"}
)
_STORAGE_LOCATION_ROLES = frozenset({"", "endpoint", "container", "prefix"})
_STORAGE_LOCATION_CONTAINER_TYPES = frozenset({"string", "enum", "integer", "boolean"})
_STORAGE_LOCATION_SCALAR_TYPES = frozenset({"string", "enum", "integer", "boolean"})
_STORAGE_AUTH_MODES = frozenset({"", "none", "static", "oauth"})
_STORAGE_VALIDATION_FORMATS = frozenset({"", "url", "uri", "hostname"})
_STORAGE_CONFIG_TOP_KEYS = frozenset(
    {
        "schema_version",
        "driver_type",
        "auth_mode",
        "location_contract_version",
        "location_guards",
        "root",
        "groups",
        "fields",
    }
)
_STORAGE_ROOT_KEYS = frozenset(
    {"supported", "required", "label", "label_i18n", "description", "description_i18n", "placeholder"}
)
_STORAGE_GROUP_KEYS = frozenset({"id", "label", "label_i18n", "order", "collapsible"})
_STORAGE_FIELD_KEYS = frozenset(
    {
        "key",
        "aliases",
        "type",
        "required",
        "default",
        "secret",
        "managed",
        "location_role",
        "location_case_insensitive",
        "location_group",
        "location_priority",
        "location_root_fallback",
        "validation",
        "ui",
    }
)
_STORAGE_GUARD_KEYS = frozenset({"id", "key", "aliases", "type", "case_insensitive"})
_STORAGE_VALIDATION_KEYS = frozenset(
    {"min", "max", "multiple_of", "min_length", "max_length", "pattern", "format", "enum_options"}
)
_STORAGE_ENUM_OPTION_KEYS = frozenset({"value", "label", "label_i18n"})
_STORAGE_UI_KEYS = frozenset(
    {
        "group",
        "order",
        "widget",
        "label",
        "label_i18n",
        "description",
        "description_i18n",
        "placeholder",
        "visible_when",
    }
)
_STORAGE_VISIBLE_WHEN_KEYS = frozenset({"field", "eq", "not_empty"})
_STORAGE_LOCATION_FALLBACKS = frozenset(
    {"", "never", "when_empty", "always", "when_endpoint_differs"}
)


@dataclass
class ZipInspectionResult:
    manifest: dict[str, Any]
    icon_payload: tuple[str, bytes] | None
    package_root: str
    entry_count: int
    uncompressed_bytes: int
    warnings: list[str] = field(default_factory=list)
    checked_os_scope: list[str] = field(default_factory=list)
    command_exact_match: bool | None = None
    command_has_unix_exec_bit: bool | None = None
    config_schema_sha256: str = ""


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_json_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not isinstance(value, float) or math.isfinite(value)


def _is_json_scalar(value: Any) -> bool:
    return isinstance(value, str) or isinstance(value, bool) or _is_json_number(value)


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def normalize_storage_type(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ManifestValidationError("storage_type 必须是字符串")
    norm = raw.strip().lower()
    if not _STORAGE_TYPE_RE.fullmatch(norm):
        raise ManifestValidationError(
            f"storage_type 格式非法: {raw!r}（须匹配 ^[a-z][a-z0-9_-]{{0,63}}$）"
        )
    if norm == "local":
        raise ManifestValidationError("storage_type 禁止为内置的 local")
    return norm


def normalize_storage_protocol_version(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ManifestValidationError("storage_protocol_version 必须是字符串")
    if raw.strip() != STORAGE_PROTOCOL_VERSION:
        raise ManifestValidationError(
            f"不支持的 storage_protocol_version {raw!r}，当前仅支持 {STORAGE_PROTOCOL_VERSION!r}"
        )
    return STORAGE_PROTOCOL_VERSION


def normalize_media_protocol_version(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ManifestValidationError("media_protocol_version 必须是字符串")
    if raw.strip() != MEDIA_PROTOCOL_VERSION:
        raise ManifestValidationError(
            f"不支持的 media_protocol_version {raw!r}，当前仅支持 {MEDIA_PROTOCOL_VERSION!r}"
        )
    return MEDIA_PROTOCOL_VERSION


def normalize_transport(raw: Any) -> dict[str, str]:
    """规范化 transport 对象，仅允许 protocol/version/security 且固定为 grpc/1/mtls。"""
    if not isinstance(raw, dict):
        raise ManifestValidationError("transport 必须是对象 {protocol, version, security}")
    keys = set(raw.keys())
    missing = _STORAGE_TRANSPORT_KEYS - keys
    unknown = keys - _STORAGE_TRANSPORT_KEYS
    if missing:
        raise ManifestValidationError(
            f"transport 缺少字段: {', '.join(sorted(str(k) for k in missing))}"
        )
    if unknown:
        raise ManifestValidationError(
            f"transport 包含未知字段: {', '.join(sorted(str(k) for k in unknown))}"
        )
    out: dict[str, str] = {}
    for key, expected in STORAGE_TRANSPORT.items():
        value = raw.get(key)
        if not isinstance(value, str):
            raise ManifestValidationError(f"transport.{key} 必须是字符串")
        norm = value.strip()
        if key in {"protocol", "security"}:
            norm = norm.lower()
        if norm != expected:
            raise ManifestValidationError(
                f"transport.{key}={value!r} 非法，仅支持 {expected!r}（grpc/1/mtls）"
            )
        out[key] = expected
    return out


def is_valid_sha256_hex(raw: str) -> bool:
    s = raw.strip()
    if len(s) != 64:
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in s)


def utf8_byte_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _normalize_rel_path(raw: str, *, allow_dot: bool, field_name: str = "路径") -> str:
    """校验包内相对路径，禁止绝对路径、盘符、NUL 与 .. 逃逸，返回规范化 POSIX 相对路径。"""
    value = raw.strip()
    if not value:
        return ""
    if "\x00" in value:
        raise ManifestValidationError(f"{field_name}包含非法空字符: {raw}")
    if value.startswith(("/", "\\")):
        raise ManifestValidationError(f"{field_name}不能为绝对路径: {raw}")
    if PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute():
        raise ManifestValidationError(f"{field_name}不能为绝对路径: {raw}")
    if ":" in value.split("/", 1)[0].split("\\", 1)[0]:
        raise ManifestValidationError(f"{field_name}包含非法盘符: {raw}")

    posix = value.replace("\\", "/")
    parts = [part for part in posix.split("/") if part != ""]
    if any(part == ".." for part in parts):
        raise ManifestValidationError(f"{field_name}禁止包含 '..' 逃逸: {raw}")

    cleaned = [part for part in parts if part != "."]
    if not cleaned:
        if allow_dot:
            return "."
        raise ManifestValidationError(f"{field_name}无效: {raw}")
    return "/".join(cleaned)


def _strict_json_loads(text: str, label: str) -> Any:
    def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"JSON 对象键重复: {key!r}")
            out[key] = value
        return out

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"JSON 禁止常量 {token}")

    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicates,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 格式错误: {exc.msg}（第 {exc.lineno} 行）") from exc


def _schema_fail(path: str, message: str) -> None:
    raise ManifestValidationError(f"config_schema {path}: {message}")


def _validate_schema_text_limits(path: str, scope: str, label: Any = "", placeholder: Any = "", description: Any = "") -> None:
    for field_name, value, limit in (
        ("label", label, STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES),
        ("placeholder", placeholder, STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES),
        ("description", description, STORAGE_CONFIG_SCHEMA_MAX_DESCRIPTION_BYTES),
    ):
        if value is None:
            continue
        if not isinstance(value, str):
            _schema_fail(path, f"{scope}.{field_name} 必须是字符串")
        if _utf8_len(value) > limit:
            _schema_fail(path, f"{scope}.{field_name} 超过 {limit} 字节")


def _validate_schema_field_key(path: str, value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        _schema_fail(path, f"{field_name} 必须是字符串")
    stripped = value.strip()
    if not _CONFIG_FIELD_KEY_RE.fullmatch(stripped):
        _schema_fail(path, f"{field_name}={value!r} 格式非法（须匹配 ^[a-z][a-z0-9_]{{0,63}}$）")
    if stripped == STORAGE_CONFIG_SCHEMA_RESERVED_KEY:
        _schema_fail(path, f"{field_name} 不得使用系统保留键 {STORAGE_CONFIG_SCHEMA_RESERVED_KEY!r}")
    return stripped


def _validate_config_schema_document(
    doc: Any,
    path: str,
    *,
    storage_type: str,
    require_driver_type: bool,
) -> None:
    if not isinstance(doc, dict):
        _schema_fail(path, "顶层必须是 JSON 对象")
    unknown = sorted(key for key in doc if key not in _STORAGE_CONFIG_TOP_KEYS)
    if unknown:
        _schema_fail(path, f"包含未知顶层字段: {', '.join(repr(k) for k in unknown)}")

    if not _is_strict_int(doc.get("schema_version")) or doc.get("schema_version") != 1:
        _schema_fail(path, "schema_version 必须为整数 1")

    driver_present = "driver_type" in doc and doc.get("driver_type") is not None
    driver_raw = doc.get("driver_type")
    if require_driver_type and not driver_present:
        _schema_fail(path, "driver_type 为必填字段且必须与 storage_type 一致")
    if driver_present:
        if not isinstance(driver_raw, str):
            _schema_fail(path, "driver_type 必须是字符串")
        driver_norm = driver_raw.strip().lower()
        if require_driver_type:
            if driver_norm != storage_type:
                _schema_fail(
                    path, f"driver_type {driver_raw!r} 与 storage_type {storage_type!r} 不一致"
                )
        elif driver_norm and not _STORAGE_TYPE_RE.fullmatch(driver_norm):
            _schema_fail(path, f"driver_type={driver_raw!r} 格式非法")

    auth_mode_raw = doc.get("auth_mode", "")
    if not isinstance(auth_mode_raw, str):
        _schema_fail(path, "auth_mode 必须是字符串")
    auth_mode = auth_mode_raw.strip().lower()
    if auth_mode not in _STORAGE_AUTH_MODES:
        _schema_fail(path, f"auth_mode={auth_mode_raw!r} 无效（仅允许 none/static/oauth）")

    location_contract_version = doc.get("location_contract_version")
    if location_contract_version is not None:
        if (
            not _is_strict_int(location_contract_version)
            or location_contract_version not in {0, 1}
        ):
            _schema_fail(path, "location_contract_version 必须为 0 或 1")

    root = doc.get("root")
    if root is not None:
        if not isinstance(root, dict):
            _schema_fail(path, "root 必须是对象")
        unknown_root = sorted(key for key in root if key not in _STORAGE_ROOT_KEYS)
        if unknown_root:
            _schema_fail(path, f"root 包含未知字段: {', '.join(repr(k) for k in unknown_root)}")
        for key in ("supported", "required"):
            if key in root and not isinstance(root[key], bool):
                _schema_fail(path, f"root.{key} 必须是布尔值")
        for key in ("label_i18n", "description_i18n"):
            if key in root and not isinstance(root[key], str):
                _schema_fail(path, f"root.{key} 必须是字符串")
        _validate_schema_text_limits(
            path,
            "root",
            root.get("label"),
            root.get("placeholder"),
            root.get("description"),
        )

    groups = doc.get("groups")
    group_ids: set[str] = set()
    if groups is not None:
        if not isinstance(groups, list):
            _schema_fail(path, "groups 必须是数组")
        if len(groups) > STORAGE_CONFIG_SCHEMA_MAX_GROUPS:
            _schema_fail(
                path, f"groups 数量 {len(groups)} 超过上限 {STORAGE_CONFIG_SCHEMA_MAX_GROUPS}"
            )
        for idx, group in enumerate(groups):
            scope = f"groups[{idx}]"
            if not isinstance(group, dict):
                _schema_fail(path, f"{scope} 必须是对象")
            unknown_group = sorted(key for key in group if key not in _STORAGE_GROUP_KEYS)
            if unknown_group:
                _schema_fail(path, f"{scope} 包含未知字段: {', '.join(repr(k) for k in unknown_group)}")
            gid = group.get("id")
            if not isinstance(gid, str) or not gid.strip():
                _schema_fail(path, f"{scope}.id 必须是非空字符串")
            gid = gid.strip()
            if gid in group_ids:
                _schema_fail(path, f"groups 包含重复 id: {gid!r}")
            group_ids.add(gid)
            if "label" in group:
                if not isinstance(group["label"], str):
                    _schema_fail(path, f"{scope}.label 必须是字符串")
                if _utf8_len(group["label"]) > STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES:
                    _schema_fail(
                        path,
                        f"{scope}.label 超过 {STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES} 字节",
                    )
            if "label_i18n" in group and not isinstance(group["label_i18n"], str):
                _schema_fail(path, f"{scope}.label_i18n 必须是字符串")
            if "order" in group and not _is_strict_int(group["order"]):
                _schema_fail(path, f"{scope}.order 必须是整数")
            if "collapsible" in group and not isinstance(group["collapsible"], bool):
                _schema_fail(path, f"{scope}.collapsible 必须是布尔值")

    fields = doc.get("fields")
    if fields is None:
        fields = []
    if not isinstance(fields, list):
        _schema_fail(path, "fields 必须是数组")
    if len(fields) > STORAGE_CONFIG_SCHEMA_MAX_FIELDS:
        _schema_fail(path, f"fields 数量 {len(fields)} 超过上限 {STORAGE_CONFIG_SCHEMA_MAX_FIELDS}")

    field_index: dict[str, dict[str, Any]] = {}
    used_keys: dict[str, str] = {}
    location_groups: dict[str, list[dict[str, Any]]] = {}
    used_v1_metadata = bool(doc.get("location_guards"))
    endpoint_seen = False
    prefix_seen = False

    for idx, field_doc in enumerate(fields):
        scope = f"fields[{idx}]"
        if not isinstance(field_doc, dict):
            _schema_fail(path, f"{scope} 必须是对象")
        unknown_field = sorted(key for key in field_doc if key not in _STORAGE_FIELD_KEYS)
        if unknown_field:
            _schema_fail(path, f"{scope} 包含未知字段: {', '.join(repr(k) for k in unknown_field)}")

        key = _validate_schema_field_key(path, field_doc.get("key"), f"{scope}.key")
        lower_key = key.lower()
        if lower_key in used_keys:
            _schema_fail(path, f"{scope}.key {key!r} 与字段 {used_keys[lower_key]!r} 冲突（大小写不敏感）")
        used_keys[lower_key] = key
        scope = f"field {key!r}"

        aliases_raw = field_doc.get("aliases")
        aliases: list[str] = []
        if aliases_raw is not None:
            if not isinstance(aliases_raw, list):
                _schema_fail(path, f"{scope}.aliases 必须是字符串数组")
            if len(aliases_raw) > STORAGE_CONFIG_SCHEMA_MAX_ALIASES:
                _schema_fail(
                    path,
                    f"{scope}.aliases 数量 {len(aliases_raw)} 超过上限 {STORAGE_CONFIG_SCHEMA_MAX_ALIASES}",
                )
            for a_idx, alias_raw in enumerate(aliases_raw):
                if not isinstance(alias_raw, str):
                    _schema_fail(path, f"{scope}.aliases[{a_idx}] 必须是字符串")
                alias = alias_raw.strip()
                if not alias or not _CONFIG_FIELD_KEY_RE.fullmatch(alias.lower()):
                    _schema_fail(path, f"{scope}.aliases[{a_idx}]={alias_raw!r} 格式非法")
                if alias.lower() == STORAGE_CONFIG_SCHEMA_RESERVED_KEY:
                    _schema_fail(path, f"{scope}.aliases 不得使用系统保留键 {alias!r}")
                if alias.lower() in used_keys:
                    _schema_fail(
                        path,
                        f"{scope}.aliases[{a_idx}]={alias!r} 与 {used_keys[alias.lower()]!r} 冲突",
                    )
                used_keys[alias.lower()] = key
                aliases.append(alias)

        field_type_raw = field_doc.get("type")
        if not isinstance(field_type_raw, str):
            _schema_fail(path, f"{scope}.type 必须是字符串")
        field_type = field_type_raw.strip().lower()
        if field_type not in _STORAGE_FIELD_TYPES:
            _schema_fail(path, f"{scope}.type={field_type_raw!r} 无效")
        if field_type == "enum" and isinstance(field_doc.get("default"), list):
            _schema_fail(path, f"{scope}.default 类型与 enum 不匹配")

        required = field_doc.get("required", False)
        if not isinstance(required, bool):
            _schema_fail(path, f"{scope}.required 必须是布尔值")

        secret = field_doc.get("secret", False)
        if not isinstance(secret, bool):
            _schema_fail(path, f"{scope}.secret 必须是布尔值")

        managed_raw = field_doc.get("managed", "")
        if managed_raw is None:
            managed_raw = ""
        if not isinstance(managed_raw, str):
            _schema_fail(path, f"{scope}.managed 必须是字符串")
        managed = managed_raw.strip().lower()
        if managed not in {"", "oauth"}:
            _schema_fail(path, f"{scope}.managed={managed_raw!r} 无效（仅允许 oauth）")
        if secret and managed == "oauth":
            _schema_fail(path, f"{scope} 不得同时声明 secret=true 与 managed=oauth")

        location_role_raw = field_doc.get("location_role", "")
        if location_role_raw is None:
            location_role_raw = ""
        if not isinstance(location_role_raw, str):
            _schema_fail(path, f"{scope}.location_role 必须是字符串")
        location_role = location_role_raw.strip().lower()
        if location_role not in _STORAGE_LOCATION_ROLES:
            _schema_fail(path, f"{scope}.location_role={location_role_raw!r} 无效")
        if location_role in {"endpoint", "prefix"} and field_type != "string":
            _schema_fail(path, f"{scope} 的 location_role={location_role!r} 仅允许 type=string")
        if location_role == "endpoint":
            if endpoint_seen:
                _schema_fail(path, f"{scope} 重复声明 location_role=endpoint（最多 1 个）")
            endpoint_seen = True
        elif location_role == "prefix":
            if prefix_seen:
                _schema_fail(path, f"{scope} 重复声明 location_role=prefix（最多 1 个）")
            prefix_seen = True
        if location_role == "container" and field_type not in _STORAGE_LOCATION_CONTAINER_TYPES:
            _schema_fail(
                path,
                f"{scope} 的 location_role=container 仅允许标量类型 string/enum/integer/boolean",
            )

        if "location_case_insensitive" in field_doc and not isinstance(
            field_doc["location_case_insensitive"], bool
        ):
            _schema_fail(path, f"{scope}.location_case_insensitive 必须是布尔值")

        location_group = field_doc.get("location_group")
        location_priority = field_doc.get("location_priority")
        has_group = location_group is not None
        has_priority = location_priority is not None
        if has_group:
            location_group = _validate_schema_field_key(
                path, location_group, f"{scope}.location_group"
            )
            if location_role != "container":
                _schema_fail(path, f"{scope} 声明 location_group 时 location_role 必须为 container")
        if has_priority and not _is_strict_int(location_priority):
            _schema_fail(path, f"{scope}.location_priority 必须是整数")
        if has_group != has_priority:
            _schema_fail(path, f"{scope} 必须同时声明 location_group 与 location_priority")
        if has_group:
            used_v1_metadata = True
            location_groups.setdefault(str(location_group), []).append(
                {"key": key, "type": field_type, "priority": int(location_priority)}
            )

        fallback_raw = field_doc.get("location_root_fallback", "")
        if fallback_raw is None:
            fallback_raw = ""
        if not isinstance(fallback_raw, str):
            _schema_fail(path, f"{scope}.location_root_fallback 必须是字符串")
        fallback = fallback_raw.strip().lower()
        if fallback not in _STORAGE_LOCATION_FALLBACKS:
            _schema_fail(path, f"{scope}.location_root_fallback={fallback_raw!r} 无效")
        if fallback:
            used_v1_metadata = True
            if location_role == "endpoint":
                if fallback not in {"never", "when_empty"}:
                    _schema_fail(
                        path,
                        f"{scope}.location_root_fallback={fallback!r} 仅允许 never / when_empty",
                    )
            elif location_role == "prefix":
                if fallback not in {"always", "when_endpoint_differs", "never"}:
                    _schema_fail(
                        path,
                        f"{scope}.location_root_fallback={fallback!r} 仅允许 always / when_endpoint_differs / never",
                    )
            else:
                _schema_fail(
                    path,
                    f"{scope} 声明 location_root_fallback 时 location_role 必须为 endpoint 或 prefix",
                )

        validation = field_doc.get("validation")
        enum_options: list[str] = []
        pattern_re = None
        min_length = max_length = None
        min_value = max_value = None
        multiple_of = None
        if validation is not None:
            if not isinstance(validation, dict):
                _schema_fail(path, f"{scope}.validation 必须是对象")
            unknown_validation = sorted(key for key in validation if key not in _STORAGE_VALIDATION_KEYS)
            if unknown_validation:
                _schema_fail(
                    path,
                    f"{scope}.validation 包含未知字段: {', '.join(repr(k) for k in unknown_validation)}",
                )
            if "min" in validation and validation["min"] is not None:
                if not _is_json_number(validation["min"]):
                    _schema_fail(path, f"{scope}.validation.min 必须是数字")
                min_value = float(validation["min"])
            if "max" in validation and validation["max"] is not None:
                if not _is_json_number(validation["max"]):
                    _schema_fail(path, f"{scope}.validation.max 必须是数字")
                max_value = float(validation["max"])
            if min_value is not None and max_value is not None and min_value > max_value:
                _schema_fail(path, f"{scope}.validation.min 不能大于 max")
            if "multiple_of" in validation and validation["multiple_of"] is not None:
                if not _is_strict_int(validation["multiple_of"]) or validation["multiple_of"] <= 0:
                    _schema_fail(path, f"{scope}.validation.multiple_of 必须是正整数")
                multiple_of = int(validation["multiple_of"])
            for bound_key in ("min_length", "max_length"):
                if bound_key in validation and validation[bound_key] is not None:
                    value = validation[bound_key]
                    if not _is_strict_int(value) or value < 0:
                        _schema_fail(path, f"{scope}.validation.{bound_key} 必须是 >= 0 的整数")
            if validation.get("min_length") is not None and validation.get("max_length") is not None:
                if validation["min_length"] > validation["max_length"]:
                    _schema_fail(path, f"{scope}.validation.min_length 不能大于 max_length")
            min_length = validation.get("min_length")
            max_length = validation.get("max_length")
            if validation.get("pattern") is not None:
                pattern_raw = validation["pattern"]
                if not isinstance(pattern_raw, str):
                    _schema_fail(path, f"{scope}.validation.pattern 必须是字符串")
                if _utf8_len(pattern_raw) > STORAGE_CONFIG_SCHEMA_MAX_PATTERN_BYTES:
                    _schema_fail(
                        path,
                        f"{scope}.validation.pattern 超过 {STORAGE_CONFIG_SCHEMA_MAX_PATTERN_BYTES} 字节",
                    )
                try:
                    pattern_re = re.compile(pattern_raw)
                except re.error as exc:
                    _schema_fail(path, f"{scope}.validation.pattern 不是合法正则: {exc}")
            if validation.get("format") is not None:
                format_raw = validation["format"]
                if not isinstance(format_raw, str):
                    _schema_fail(path, f"{scope}.validation.format 必须是字符串")
                if format_raw.strip().lower() not in _STORAGE_VALIDATION_FORMATS:
                    _schema_fail(path, f"{scope}.validation.format={format_raw!r} 无效")
            options_raw = validation.get("enum_options")
            if options_raw is not None:
                if not isinstance(options_raw, list):
                    _schema_fail(path, f"{scope}.validation.enum_options 必须是数组")
                if len(options_raw) > STORAGE_CONFIG_SCHEMA_MAX_ENUM_OPTIONS:
                    _schema_fail(
                        path,
                        f"{scope}.validation.enum_options 数量 {len(options_raw)} 超过上限 {STORAGE_CONFIG_SCHEMA_MAX_ENUM_OPTIONS}",
                    )
                seen_options: set[str] = set()
                for o_idx, option in enumerate(options_raw):
                    o_scope = f"{scope}.validation.enum_options[{o_idx}]"
                    if not isinstance(option, dict):
                        _schema_fail(path, f"{o_scope} 必须是对象")
                    unknown_option = sorted(key for key in option if key not in _STORAGE_ENUM_OPTION_KEYS)
                    if unknown_option:
                        _schema_fail(
                            path, f"{o_scope} 包含未知字段: {', '.join(repr(k) for k in unknown_option)}"
                        )
                    opt_value = option.get("value")
                    if not isinstance(opt_value, str) or not opt_value.strip():
                        _schema_fail(path, f"{o_scope}.value 必须是非空字符串")
                    if opt_value in seen_options:
                        _schema_fail(path, f"{scope}.validation.enum_options 包含重复值 {opt_value!r}")
                    seen_options.add(opt_value)
                    enum_options.append(opt_value)
                    if "label" in option and not isinstance(option["label"], str):
                        _schema_fail(path, f"{o_scope}.label 必须是字符串")
                    if isinstance(option.get("label"), str) and _utf8_len(option["label"]) > STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES:
                        _schema_fail(
                            path,
                            f"{o_scope}.label 超过 {STORAGE_CONFIG_SCHEMA_MAX_LABEL_BYTES} 字节",
                        )
                    if "label_i18n" in option and not isinstance(option["label_i18n"], str):
                        _schema_fail(path, f"{o_scope}.label_i18n 必须是字符串")
        if field_type == "enum" and not enum_options:
            _schema_fail(path, f"{scope}.type=enum 时 validation.enum_options 必填且非空")

        if "default" in field_doc and field_doc["default"] is not None:
            default = field_doc["default"]
            if field_type in {"string", "enum"}:
                if not isinstance(default, str):
                    _schema_fail(path, f"{scope}.default 必须是字符串")
                if field_type == "enum" and enum_options and default not in enum_options:
                    _schema_fail(path, f"{scope}.default 不在 enum_options 中")
                if isinstance(min_length, int) and len(default) < min_length:
                    _schema_fail(path, f"{scope}.default 长度小于 validation.min_length")
                if isinstance(max_length, int) and len(default) > max_length:
                    _schema_fail(path, f"{scope}.default 长度大于 validation.max_length")
                if pattern_re is not None and pattern_re.search(default) is None:
                    _schema_fail(path, f"{scope}.default 不匹配 validation.pattern")
            elif field_type == "boolean":
                if not isinstance(default, bool):
                    _schema_fail(path, f"{scope}.default 必须是布尔值")
            elif field_type in {"integer", "number"}:
                if not _is_json_number(default):
                    _schema_fail(path, f"{scope}.default 必须是数字")
                if field_type == "integer" and (
                    isinstance(default, float) and not default.is_integer()
                ):
                    _schema_fail(path, f"{scope}.default 必须是整数")
                if min_value is not None and float(default) < min_value:
                    _schema_fail(path, f"{scope}.default 小于 validation.min")
                if max_value is not None and float(default) > max_value:
                    _schema_fail(path, f"{scope}.default 大于 validation.max")
                if multiple_of is not None and float(default) % multiple_of != 0:
                    _schema_fail(path, f"{scope}.default 不是 validation.multiple_of 的倍数")
            elif field_type == "string_array":
                if not isinstance(default, list) or not all(isinstance(x, str) for x in default):
                    _schema_fail(path, f"{scope}.default 必须是字符串数组")
                if isinstance(min_length, int) and len(default) < min_length:
                    _schema_fail(path, f"{scope}.default 元素数小于 validation.min_length")
                if isinstance(max_length, int) and len(default) > max_length:
                    _schema_fail(path, f"{scope}.default 元素数大于 validation.max_length")

        ui = field_doc.get("ui")
        if ui is not None:
            if not isinstance(ui, dict):
                _schema_fail(path, f"{scope}.ui 必须是对象")
            unknown_ui = sorted(key for key in ui if key not in _STORAGE_UI_KEYS)
            if unknown_ui:
                _schema_fail(path, f"{scope}.ui 包含未知字段: {', '.join(repr(k) for k in unknown_ui)}")
            if ui.get("group") is not None:
                if not isinstance(ui["group"], str):
                    _schema_fail(path, f"{scope}.ui.group 必须是字符串")
                ui_group = ui["group"].strip()
                if ui_group and ui_group not in group_ids:
                    _schema_fail(path, f"{scope}.ui.group={ui_group!r} 引用了未定义的分组")
            if "order" in ui and not _is_strict_int(ui["order"]):
                _schema_fail(path, f"{scope}.ui.order 必须是整数")
            if ui.get("widget") is not None and not isinstance(ui["widget"], str):
                _schema_fail(path, f"{scope}.ui.widget 必须是字符串")
            for i18n_key in ("label_i18n", "description_i18n"):
                if ui.get(i18n_key) is not None and not isinstance(ui[i18n_key], str):
                    _schema_fail(path, f"{scope}.ui.{i18n_key} 必须是字符串")
            _validate_schema_text_limits(
                path,
                f"{scope}.ui",
                ui.get("label"),
                ui.get("placeholder"),
                ui.get("description"),
            )

        field_index[lower_key] = {
            "key": key,
            "managed": managed,
            "ui": ui if isinstance(ui, dict) else None,
            "scope": scope,
        }

    if used_v1_metadata and location_contract_version != 1:
        _schema_fail(
            path,
            "使用了 location 契约 v1 元数据（location_group/location_priority/location_root_fallback/location_guards）时必须声明 location_contract_version=1",
        )
    if location_contract_version not in (None, 0, 1):
        _schema_fail(path, "location_contract_version 必须为 0 或 1")

    for group_key, members in location_groups.items():
        if len(members) < 2:
            _schema_fail(
                path,
                f"location_group {group_key!r} 至少需要 2 个 container 字段（当前 {len(members)} 个）",
            )
        types = {m["type"] for m in members}
        if len(types) > 1:
            _schema_fail(path, f"location_group {group_key!r} 包含不一致的字段类型: {sorted(types)}")
        priorities = [m["priority"] for m in members]
        if len(set(priorities)) != len(priorities):
            _schema_fail(path, f"location_group {group_key!r} 包含重复的 location_priority")

    for lower_key, info in field_index.items():
        ui = info["ui"]
        if not ui:
            continue
        visible = ui.get("visible_when")
        if visible is None:
            continue
        scope = f"{info['scope']}.ui.visible_when"
        if not isinstance(visible, dict):
            _schema_fail(path, f"{scope} 必须是对象")
        unknown_vw = sorted(key for key in visible if key not in _STORAGE_VISIBLE_WHEN_KEYS)
        if unknown_vw:
            _schema_fail(path, f"{scope} 包含未知字段: {', '.join(repr(k) for k in unknown_vw)}")
        target = visible.get("field")
        if not isinstance(target, str) or not target.strip():
            _schema_fail(path, f"{scope}.field 必填")
        target_lower = target.strip().lower()
        if target_lower == lower_key:
            _schema_fail(path, f"{scope} 禁止自引用")
        target_info = field_index.get(target_lower)
        if target_info is None:
            _schema_fail(path, f"{scope}.field={target!r} 引用了未定义字段")
        if target_info["managed"] == "oauth":
            _schema_fail(path, f"{scope}.field={target!r} 不得引用 managed 字段")
        eq_present = "eq" in visible and visible.get("eq") is not None
        not_empty = visible.get("not_empty")
        if not eq_present and not_empty is None:
            _schema_fail(path, f"{scope} 必须至少填写 eq 或 not_empty")
        if not_empty is not None and not isinstance(not_empty, bool):
            _schema_fail(path, f"{scope}.not_empty 必须是布尔值")
        if eq_present and not _is_json_scalar(visible["eq"]):
            _schema_fail(path, f"{scope}.eq 必须是 JSON 标量")

    guards = doc.get("location_guards")
    if guards is not None:
        if not isinstance(guards, list):
            _schema_fail(path, "location_guards 必须是数组")
        if len(guards) > 16:
            _schema_fail(path, f"location_guards 数量 {len(guards)} 超过上限 16")
        guard_ids: set[str] = set()
        guard_keys: set[str] = set()
        for idx, guard in enumerate(guards):
            g_scope = f"location_guards[{idx}]"
            if not isinstance(guard, dict):
                _schema_fail(path, f"{g_scope} 必须是对象")
            unknown_guard = sorted(key for key in guard if key not in _STORAGE_GUARD_KEYS)
            if unknown_guard:
                _schema_fail(path, f"{g_scope} 包含未知字段: {', '.join(repr(k) for k in unknown_guard)}")
            gid = _validate_schema_field_key(path, guard.get("id"), f"{g_scope}.id")
            if gid.lower() in guard_ids:
                _schema_fail(path, f"location_guards 包含重复 id: {gid!r}")
            guard_ids.add(gid.lower())
            g_key = _validate_schema_field_key(path, guard.get("key"), f"{g_scope}.key")
            g_type = guard.get("type")
            if not isinstance(g_type, str) or g_type.strip().lower() not in _STORAGE_LOCATION_SCALAR_TYPES:
                _schema_fail(path, f"{g_scope}.type 必须是标量类型 string/enum/integer/boolean")
            if "case_insensitive" in guard and not isinstance(guard["case_insensitive"], bool):
                _schema_fail(path, f"{g_scope}.case_insensitive 必须是布尔值")
            g_aliases = guard.get("aliases")
            if g_aliases is not None:
                if not isinstance(g_aliases, list):
                    _schema_fail(path, f"{g_scope}.aliases 必须是字符串数组")
                if len(g_aliases) > STORAGE_CONFIG_SCHEMA_MAX_ALIASES:
                    _schema_fail(
                        path,
                        f"{g_scope}.aliases 数量 {len(g_aliases)} 超过上限 {STORAGE_CONFIG_SCHEMA_MAX_ALIASES}",
                    )
            else:
                g_aliases = []
            for k_raw in [g_key, *g_aliases]:
                if not isinstance(k_raw, str):
                    _schema_fail(path, f"{g_scope}.aliases 必须是字符串")
                alias = k_raw.strip()
                if not alias or not _CONFIG_FIELD_KEY_RE.fullmatch(alias.lower()):
                    _schema_fail(path, f"{g_scope} key/alias {k_raw!r} 格式非法")
                lower = alias.lower()
                if lower == STORAGE_CONFIG_SCHEMA_RESERVED_KEY:
                    _schema_fail(path, f"{g_scope} 不得声明保留键 {alias!r}")
                if lower in used_keys:
                    _schema_fail(path, f"{g_scope} key/alias {alias!r} 与普通字段冲突")
                if lower in guard_keys:
                    _schema_fail(path, f"{g_scope} key/alias {alias!r} 重复")
                guard_keys.add(lower)


def validate_config_schema_bytes(
    raw: bytes,
    path: str,
    *,
    storage_type: str,
    require_driver_type: bool,
) -> dict[str, Any]:
    """严格校验 config.schema.json 原始字节并返回解析后的对象。"""
    if len(raw) > STORAGE_CONFIG_SCHEMA_MAX_BYTES:
        _schema_fail(path, f"文件体积超过 {STORAGE_CONFIG_SCHEMA_MAX_BYTES} 字节")
    if raw.startswith(b"\xef\xbb\xbf"):
        _schema_fail(path, "禁止 UTF-8 BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        _schema_fail(path, f"不是合法 UTF-8: {exc}")
    if "\r" in text:
        _schema_fail(path, "必须统一使用 LF 换行（禁止 CR）")
    try:
        doc = _strict_json_loads(text, path)
    except ValueError as exc:
        _schema_fail(path, f"不是严格 JSON: {exc}")
    _validate_config_schema_document(
        doc,
        path,
        storage_type=storage_type,
        require_driver_type=require_driver_type,
    )
    return doc


def _validate_health_int(
    value: Any,
    field_name: str,
    default: int,
    maximum: int,
) -> int:
    """与主程序 manifest.go 对齐：None/空/0 按默认值回填，拒绝负数及超过上限值。"""
    if value is None or value == "":
        return default
    if not _is_strict_int(value):
        raise ManifestValidationError(f"{field_name} 必须是整数")
    if value < 0:
        raise ManifestValidationError(f"{field_name} 不能为负数")
    if value == 0:
        return default
    if value > maximum:
        raise ManifestValidationError(f"{field_name} 不能超过 {maximum}")
    return int(value)


def _validate_health(
    raw: Any, *, is_storage: bool = False, type_label: str = "Storage"
) -> dict[str, Any]:
    """``is_storage`` 表示原生 gRPC 托管类型（Storage / MediaProcessing），不使用 HTTP 健康路径。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ManifestValidationError("health 必须是对象")

    raw_path = raw.get("path")
    path = ""
    if is_storage:
        if raw_path is None:
            path = ""
        elif isinstance(raw_path, str):
            if raw_path.strip():
                raise ManifestValidationError(
                    f"{type_label} 的 health.path 必须省略或为空字符串（gRPC 探活不使用 HTTP 路径）"
                )
            path = ""
        else:
            raise ManifestValidationError("health.path 必须是字符串")
    else:
        if raw_path is None or raw_path == "":
            path = DEFAULT_HEALTH_PATH
        elif isinstance(raw_path, str):
            path = raw_path.strip() or DEFAULT_HEALTH_PATH
        else:
            raise ManifestValidationError("health.path 必须是字符串")
        if not path.startswith("/"):
            raise ManifestValidationError("health.path 必须以 '/' 开头")

    interval_sec = _validate_health_int(
        raw.get("interval_sec"),
        "health.interval_sec",
        DEFAULT_HEALTH_INTERVAL_SEC,
        MAX_HEALTH_INTERVAL_SEC,
    )
    timeout_sec = _validate_health_int(
        raw.get("timeout_sec"),
        "health.timeout_sec",
        DEFAULT_HEALTH_TIMEOUT_SEC,
        MAX_HEALTH_TIMEOUT_SEC,
    )
    ready_timeout_sec = _validate_health_int(
        raw.get("ready_timeout_sec"),
        "health.ready_timeout_sec",
        DEFAULT_HEALTH_READY_TIMEOUT_SEC,
        MAX_HEALTH_READY_TIMEOUT_SEC,
    )
    result: dict[str, Any] = {}
    if path:
        result["path"] = path
    result.update(
        {
            "interval_sec": interval_sec,
            "timeout_sec": timeout_sec,
            "ready_timeout_sec": ready_timeout_sec,
        }
    )
    return result


def _validate_platform_list(raw: Any, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ManifestValidationError(f"{field_name} 必须是字符串数组")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ManifestValidationError(f"{field_name} 每项必须是字符串")
        token = item.strip().lower()
        if not is_valid_platform_token(token):
            raise ManifestValidationError(
                f"{field_name} 包含非法平台标识 {item!r}（仅允许 1–32 位 [a-z0-9_-]）"
            )
        out.append(token)
    return out


def _validate_compatibility(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ManifestValidationError("compatibility 必须是对象")

    unknown_keys = sorted(key for key in raw if key not in _KNOWN_COMPAT_KEYS)
    if unknown_keys:
        joined = ", ".join(repr(k) for k in unknown_keys)
        raise ManifestValidationError(
            f"compatibility 包含不支持的字段 {joined}（仅允许 os、arch、min_service_version、max_service_version）"
        )

    os_list = _validate_platform_list(raw.get("os"), "compatibility.os")
    arch_list = _validate_platform_list(raw.get("arch"), "compatibility.arch")

    raw_min = raw.get("min_service_version", "")
    raw_max = raw.get("max_service_version", "")
    if raw_min is not None and not isinstance(raw_min, str):
        raise ManifestValidationError("compatibility.min_service_version 必须是字符串")
    if raw_max is not None and not isinstance(raw_max, str):
        raise ManifestValidationError("compatibility.max_service_version 必须是字符串")
    try:
        min_ver, max_ver = validate_version_range(raw_min or "", raw_max or "")
    except ValueError as exc:
        raise ManifestValidationError(f"compatibility 版本区间无效: {exc}") from exc

    result: dict[str, Any] = {}
    if os_list:
        result["os"] = os_list
    if arch_list:
        result["arch"] = arch_list
    if min_ver:
        result["min_service_version"] = min_ver
    if max_ver:
        result["max_service_version"] = max_ver
    return result


def _validate_string_list(raw: Any, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ManifestValidationError(f"{field_name} 必须是字符串数组")
    return list(raw)


def _validate_storage_runtime_args(
    args: list[str], *, field_name: str, require_bootstrap: bool
) -> None:
    for arg in args:
        low = arg.strip().lower()
        if "${token}" in low:
            raise ManifestValidationError(f"{field_name} 禁止包含 ${{TOKEN}}: {arg!r}")
        if low in {"--token", "-token"} or low.startswith(("--token=", "-token=")):
            raise ManifestValidationError(f"{field_name} 禁止旧 REST 参数 {arg!r}")
        if "${service_url}" in low:
            raise ManifestValidationError(f"{field_name} 禁止包含 ${{SERVICE_URL}}: {arg!r}")
        if low == "--service-url" or low.startswith("--service-url="):
            raise ManifestValidationError(f"{field_name} 禁止旧 REST 参数 {arg!r}")
        if low == "--register" or low.startswith("--register="):
            raise ManifestValidationError(f"{field_name} 禁止旧 REST 参数 {arg!r}")
    if require_bootstrap:
        if "--bootstrap-stdin" not in [a.strip() for a in args]:
            raise ManifestValidationError(f"{field_name} 必须包含 --bootstrap-stdin")
        if not any("${PORT}" in a for a in args):
            raise ManifestValidationError(f"{field_name} 必须包含 ${{PORT}} 占位符")
    elif any("${PORT}" in a for a in args):
        raise ManifestValidationError(f"{field_name} 禁止包含 ${{PORT}}")


def _validate_runtime(
    raw: Any, mode: str, *, is_storage: bool = False, grpc_managed: bool = False
) -> dict[str, Any] | None:
    """``grpc_managed`` 为 Storage / MediaProcessing 共用的 gRPC 启动参数规则；auto_start 约束仅适用于 Storage。"""
    grpc_managed = grpc_managed or is_storage
    if raw is None:
        if mode == "external":
            return None
        raw = {}
    if not isinstance(raw, dict):
        raise ManifestValidationError("runtime 必须是对象")
    if mode == "external" and not raw:
        return None

    raw_env_type = raw.get("env_type", "")
    if raw_env_type is None:
        env_type = ""
    elif isinstance(raw_env_type, str):
        env_type = raw_env_type.strip().lower()
    else:
        raise ManifestValidationError("runtime.env_type 必须是字符串")

    if mode == "managed":
        if env_type not in EXPAND_ENV_TYPES:
            raise ManifestValidationError(
                f"mode 为 managed 时 runtime.env_type 必填且须为 {' / '.join(EXPAND_ENV_TYPES)}"
            )
    elif env_type:
        raise ManifestValidationError(
            f"mode 为 external 时不得声明 runtime.env_type（收到 {env_type!r}）"
        )

    raw_cmd = raw.get("command", "")
    if raw_cmd is None:
        command = ""
    elif isinstance(raw_cmd, str):
        command = raw_cmd.strip()
    else:
        raise ManifestValidationError("runtime.command 必须是字符串")

    if mode == "managed":
        if not command:
            raise ManifestValidationError("mode 为 managed 时 runtime.command 必填")
        if env_type in {"binary", "venv"}:
            command = _normalize_rel_path(command, allow_dot=False, field_name="runtime.command")
        elif env_type == "system":
            if (
                "/" in command
                or "\\" in command
                or ":" in command
                or PureWindowsPath(command).is_absolute()
                or PurePosixPath(command).is_absolute()
                or command in {".", ".."}
            ):
                raise ManifestValidationError(
                    f"runtime.env_type 为 system 时 command 必须为裸命令名（不能包含路径分隔符）: {command}"
                )

    args = _validate_string_list(raw.get("args"), "runtime.args")
    if mode == "managed":
        for arg in args:
            low = arg.strip().lower()
            if low == "--service-url" or low.startswith("--service-url="):
                raise ManifestValidationError(
                    "managed 扩展禁止在 runtime.args 中传入 --service-url（托管模式禁止反向注册，以免与 Supervisor 冲突）"
                )
    if grpc_managed:
        _validate_storage_runtime_args(args, field_name="runtime.args", require_bootstrap=True)

    raw_workdir = raw.get("workdir", "")
    if raw_workdir is None:
        workdir = ""
    elif isinstance(raw_workdir, str):
        workdir = (
            _normalize_rel_path(raw_workdir, allow_dot=True, field_name="runtime.workdir")
            if raw_workdir.strip()
            else ""
        )
    else:
        raise ManifestValidationError("runtime.workdir 必须是字符串")
    if mode == "managed" and not workdir:
        workdir = "."

    raw_env = raw.get("env")
    if raw_env is None:
        env: dict[str, str] = {}
    elif isinstance(raw_env, dict):
        env = {}
        for k, v in raw_env.items():
            if not isinstance(k, str) or not k.strip():
                raise ManifestValidationError("runtime.env 的键必须是非空字符串")
            if not isinstance(v, str):
                raise ManifestValidationError(f"runtime.env[{k}] 的值必须是字符串")
            env[k] = v
    else:
        raise ManifestValidationError("runtime.env 必须是字符串键值对对象")

    raw_req = _validate_string_list(raw.get("required_files"), "runtime.required_files")
    required_files: list[str] = []
    for idx, rf in enumerate(raw_req):
        stripped = rf.strip()
        if not stripped:
            raise ManifestValidationError(f"runtime.required_files[{idx}] 不能为空")
        if stripped.endswith(("/", "\\")):
            raise ManifestValidationError(f"runtime.required_files[{idx}] 必须指向文件路径: {rf}")
        required_files.append(
            _normalize_rel_path(stripped, allow_dot=False, field_name=f"runtime.required_files[{idx}]")
        )

    check_args = _validate_string_list(raw.get("check_args"), "runtime.check_args")
    if grpc_managed:
        _validate_storage_runtime_args(
            check_args, field_name="runtime.check_args", require_bootstrap=False
        )

    raw_auto_start = raw.get("auto_start")
    if is_storage and "auto_start" in raw and raw_auto_start is None:
        raise ManifestValidationError("Storage 的 runtime.auto_start 必须是布尔值")
    if raw_auto_start is None:
        auto_start: bool | None = DEFAULT_AUTO_START if mode == "managed" else None
    elif isinstance(raw_auto_start, bool):
        auto_start = raw_auto_start
    else:
        raise ManifestValidationError("runtime.auto_start 必须是布尔值")
    if is_storage and raw_auto_start is False:
        raise ManifestValidationError("Storage 的 runtime.auto_start 不得显式设为 false")

    if mode == "external":
        out_ext: dict[str, Any] = {}
        if command:
            out_ext["command"] = command
        if args:
            out_ext["args"] = args
        if workdir:
            out_ext["workdir"] = workdir
        if env:
            out_ext["env"] = env
        if required_files:
            out_ext["required_files"] = required_files
        if check_args:
            out_ext["check_args"] = check_args
        if auto_start is not None:
            out_ext["auto_start"] = auto_start
        return out_ext or None

    out: dict[str, Any] = {
        "env_type": env_type,
        "command": command,
        "args": args,
        "workdir": workdir,
        "env": env,
        "auto_start": bool(auto_start),
    }
    if required_files:
        out["required_files"] = required_files
    if check_args:
        out["check_args"] = check_args
    return out


def _validate_models(raw: Any, mode: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ManifestValidationError("models 必须是对象数组")

    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ManifestValidationError(f"models[{idx}] 必须是对象")

        raw_id = item.get("id", "")
        if not isinstance(raw_id, str) or not is_valid_item_id(raw_id.strip()):
            raise ManifestValidationError(f"models[{idx}].id 无效：{ITEM_ID_HINT}")
        model_id = raw_id.strip()
        if model_id in seen:
            raise ManifestValidationError(f"models 包含重复模型 id: {model_id}")
        seen.add(model_id)

        raw_ver = item.get("version", "")
        if not isinstance(raw_ver, str) or not raw_ver.strip():
            raise ManifestValidationError(f"models[{model_id}].version 不能为空")
        model_ver = raw_ver.strip()

        raw_src = item.get("source", "")
        if not isinstance(raw_src, str):
            raise ManifestValidationError(f"models[{model_id}].source 必须是字符串")
        source = raw_src.strip().lower()
        if source not in EXPAND_MODEL_SOURCES:
            raise ManifestValidationError(
                f"models[{model_id}].source 必须是 {' / '.join(EXPAND_MODEL_SOURCES)}，收到 {raw_src!r}"
            )

        raw_size = item.get("size_bytes", 0)
        if raw_size is None:
            size_bytes = 0
        elif _is_strict_int(raw_size) and raw_size >= 0:
            size_bytes = int(raw_size)
        else:
            raise ManifestValidationError(f"models[{model_id}].size_bytes 必须是 >= 0 的整数")

        raw_sha = item.get("sha256", "")
        if raw_sha is None:
            sha256 = ""
        elif isinstance(raw_sha, str):
            sha256 = raw_sha.strip().lower()
        else:
            raise ManifestValidationError(f"models[{model_id}].sha256 必须是字符串")
        if sha256 and not is_valid_sha256_hex(sha256):
            raise ManifestValidationError(f"models[{model_id}].sha256 必须是 64 位十六进制字符串")

        raw_req = item.get("required")
        if raw_req is None:
            required = True
        elif isinstance(raw_req, bool):
            required = raw_req
        else:
            raise ManifestValidationError(f"models[{model_id}].required 必须是布尔值")

        raw_path = item.get("path", "")
        if raw_path is None:
            path = ""
        elif isinstance(raw_path, str):
            stripped = raw_path.strip()
            if stripped and stripped.endswith(("/", "\\")):
                raise ManifestValidationError(f"models[{model_id}].path 必须指向文件路径: {raw_path}")
            path = (
                _normalize_rel_path(stripped, allow_dot=False, field_name=f"models[{model_id}].path")
                if stripped
                else ""
            )
        else:
            raise ManifestValidationError(f"models[{model_id}].path 必须是字符串")

        if source == "bundled":
            if not path:
                raise ManifestValidationError(f"bundled 模型 {model_id} 必填 path")
            if required and not sha256:
                raise ManifestValidationError(f"必选 bundled 模型 {model_id} 必填 sha256")
        elif source == "download" and required and mode == "managed":
            raise ManifestValidationError(
                f"managed 扩展暂不支持必选 download 模型 {model_id}（主程序预检会拒绝，请改为 bundled 或 external）"
            )

        entry: dict[str, Any] = {
            "id": model_id,
            "version": model_ver,
            "source": source,
        }
        if path:
            entry["path"] = path
        if sha256:
            entry["sha256"] = sha256
        if size_bytes > 0:
            entry["size_bytes"] = size_bytes
        entry["required"] = required
        normalized.append(entry)

    return normalized


def _optional_str(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ManifestValidationError(f"{key} 必须是字符串")
    return value.strip()


def validate_manifest(raw: Any) -> dict[str, Any]:
    """校验并返回规范化的 manifest 字典（完整保留新契约字段与未知顶层扩展字段）。"""
    if not isinstance(raw, dict):
        raise ManifestValidationError("manifest.json 根节点必须是 JSON 对象")

    schema_version = raw.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != EXPAND_SCHEMA_VERSION:
        raise ManifestValidationError(f"schema_version 必须固定为 {EXPAND_SCHEMA_VERSION}")

    item_id = _optional_str(raw, "id")
    if not is_valid_item_id(item_id):
        raise ManifestValidationError(f"id 无效：{ITEM_ID_HINT}")

    kind = _optional_str(raw, "kind")
    if kind != EXPAND_KIND:
        raise ManifestValidationError(f"kind 必须固定为 '{EXPAND_KIND}'")

    expand_type = _optional_str(raw, "type")
    if expand_type not in PUBLISHABLE_EXPAND_TYPES:
        if expand_type == "Backup":
            raise ManifestValidationError(
                "type='Backup' 已收回主程序进程内实现，禁止用于新扩展包或新发布"
            )
        raise ManifestValidationError(
            f"type 无效: '{expand_type}'，可选: {', '.join(PUBLISHABLE_EXPAND_TYPES)}"
        )

    name = _optional_str(raw, "name")
    if not name:
        raise ManifestValidationError("name 不能为空")
    if utf8_byte_len(name) > EXPAND_NAME_MAX_BYTES:
        raise ManifestValidationError(
            f"name UTF-8 字节数不能超过 {EXPAND_NAME_MAX_BYTES} 字节（当前 {utf8_byte_len(name)} 字节，中文约 ≤10 字）"
        )

    version = _optional_str(raw, "version")
    if not version:
        raise ManifestValidationError("version 不能为空")

    author = _optional_str(raw, "author")
    homepage = _optional_str(raw, "homepage")
    description = _optional_str(raw, "description")

    raw_icon = _optional_str(raw, "icon")
    if raw_icon and raw_icon.endswith(("/", "\\")):
        raise ManifestValidationError("icon 必须指向包内文件路径")
    icon = _normalize_rel_path(raw_icon, allow_dot=False, field_name="icon") if raw_icon else ""

    raw_protocol_version = raw.get("protocol_version")
    if raw_protocol_version is not None and not isinstance(raw_protocol_version, str):
        raise ManifestValidationError("protocol_version 必须是字符串")
    # Match Go's strings.TrimSpace, which uses Unicode White_Space.
    protocol_version = (raw_protocol_version or "").strip(
        " \t\n\v\f\r\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
        "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    )
    if not protocol_version:
        raise ManifestValidationError("protocol_version 必须显式声明为非空字符串")
    if protocol_version != EXPAND_SUPPORTED_PROTOCOL_VERSION:
        raise ManifestValidationError(
            f"不支持的 protocol_version {protocol_version!r}，当前仅支持 {EXPAND_SUPPORTED_PROTOCOL_VERSION!r}"
        )

    mode = _optional_str(raw, "mode")
    if mode not in EXPAND_MODES:
        raise ManifestValidationError(
            f"mode 无效: '{mode}'，必须是 {' 或 '.join(EXPAND_MODES)}"
        )

    is_storage = expand_type == "Storage"
    is_media = expand_type == "MediaProcessing"
    is_grpc_managed = expand_type in GRPC_MANAGED_EXPAND_TYPES
    if is_grpc_managed and mode != "managed":
        raise ManifestValidationError(
            f"{expand_type} 类型仅支持 managed 模式（收到 {mode!r}）"
        )
    if not is_grpc_managed and mode == "managed":
        raise ManifestValidationError(
            f"ErrManagedNonStorage: 非 Storage / MediaProcessing 类型 {expand_type} 不得声明 managed（请使用 external）"
        )

    if "storage_drivers" in raw:
        raise ManifestValidationError("旧字段 storage_drivers 不再接受，请改用 storage_type")

    storage_type = ""
    storage_protocol_version = ""
    media_protocol_version = ""
    transport: dict[str, str] | None = None
    config_schema = ""
    if is_media:
        for key in ("storage_type", "storage_protocol_version"):
            if key in raw:
                raise ManifestValidationError(f"MediaProcessing 插件不得声明 {key}")
        media_protocol_version = normalize_media_protocol_version(raw.get("media_protocol_version"))
        transport = normalize_transport(raw.get("transport"))
        if "config_schema" in raw:
            raise ManifestValidationError(
                "MediaProcessing 暂不支持 config_schema（配置契约尚未定义）"
            )
    elif is_storage:
        storage_type = normalize_storage_type(raw.get("storage_type"))
        storage_protocol_version = normalize_storage_protocol_version(
            raw.get("storage_protocol_version")
        )
        transport = normalize_transport(raw.get("transport"))
        if "config_schema" in raw and raw.get("config_schema") is not None:
            raw_schema = raw.get("config_schema")
            if not isinstance(raw_schema, str) or not raw_schema.strip():
                raise ManifestValidationError("config_schema 必须是非空字符串路径")
            if raw_schema.strip().endswith(("/", "\\")):
                raise ManifestValidationError("config_schema 必须指向包内文件路径")
            config_schema = _normalize_rel_path(
                raw_schema.strip(), allow_dot=False, field_name="config_schema"
            )
        if not config_schema:
            raise ManifestValidationError("Storage 插件必须声明 config_schema")
    else:
        for key in ("storage_type", "storage_protocol_version", "transport"):
            if key in raw:
                raise ManifestValidationError(f"非 Storage 插件不得声明 {key}")
        if "config_schema" in raw:
            raise ManifestValidationError("external 插件不得声明 config_schema")
    if not is_media and "media_protocol_version" in raw:
        raise ManifestValidationError("非 MediaProcessing 插件不得声明 media_protocol_version")

    compatibility = _validate_compatibility(raw.get("compatibility"))
    if is_grpc_managed:
        floor_text = STORAGE_MIN_SERVICE_VERSION if is_storage else MEDIA_MIN_SERVICE_VERSION
        compat_min = compatibility.get("min_service_version") or ""
        if not compat_min:
            raise ManifestValidationError(
                f"{expand_type} 必须声明 compatibility.min_service_version 且不低于 {floor_text}"
            )
        try:
            min_sv = parse_semver(compat_min)
            floor_sv = parse_semver(floor_text)
        except ValueError as exc:
            raise ManifestValidationError(
                f"{expand_type} compatibility.min_service_version 无效: {exc}"
            ) from exc
        if compare_semver(min_sv, floor_sv) < 0:
            raise ManifestValidationError(
                f"{expand_type} 的 compatibility.min_service_version ({compat_min}) 不得低于 {floor_text}"
            )

    health = _validate_health(
        raw.get("health"), is_storage=is_grpc_managed, type_label=expand_type
    )
    runtime = _validate_runtime(
        raw.get("runtime"), mode, is_storage=is_storage, grpc_managed=is_grpc_managed
    )
    models = _validate_models(raw.get("models"), mode)

    out: dict[str, Any] = {
        "schema_version": EXPAND_SCHEMA_VERSION,
        "id": item_id,
        "kind": EXPAND_KIND,
        "type": expand_type,
        "name": name,
        "version": version,
        "author": author,
        "homepage": homepage,
        "description": description,
        "icon": icon,
        "protocol_version": protocol_version,
        "mode": mode,
    }
    if is_storage:
        out["storage_type"] = storage_type
        out["storage_protocol_version"] = storage_protocol_version
        out["transport"] = transport
        if config_schema:
            out["config_schema"] = config_schema
    elif is_media:
        out["media_protocol_version"] = media_protocol_version
        out["transport"] = transport
    if compatibility:
        out["compatibility"] = compatibility
    out["health"] = health
    if runtime is not None:
        out["runtime"] = runtime
    if models:
        out["models"] = models

    # 显式保留未知顶层扩展字段，不静默丢弃
    for key, value in raw.items():
        if key not in _KNOWN_TOP_KEYS:
            out[key] = value
    return out


def parse_manifest_json(text: str) -> dict[str, Any]:
    """解析 JSON 文本并按契约校验。"""
    if not text or not text.strip():
        raise ManifestValidationError("manifest JSON 不能为空")
    try:
        data = _strict_json_loads(text, "manifest")
    except ValueError as exc:
        raise ManifestValidationError(f"manifest {exc}") from exc
    return validate_manifest(data)


def default_manifest(
    *,
    expand_id: str = "",
    expand_type: str = PUBLISHABLE_EXPAND_TYPES[0],
    name: str = "",
    version: str = "1.0.0",
    author: str = "",
    homepage: str = "",
    description: str = "",
    icon: str = "",
    protocol_version: str = EXPAND_SUPPORTED_PROTOCOL_VERSION,
    mode: str = "",
    storage_type: str = "acme",
    config_schema: str = "",
    env_type: str = "binary",
    command: str = "",
    args: list[str] | None = None,
    workdir: str = ".",
    env: dict[str, str] | None = None,
    required_files: list[str] | None = None,
    check_args: list[str] | None = None,
    auto_start: bool = DEFAULT_AUTO_START,
    compatibility: dict[str, Any] | None = None,
    models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成符合新版 schema_version 1 的类型感知 manifest 模板字典。"""
    is_storage = expand_type == "Storage"
    is_media = expand_type == "MediaProcessing"
    resolved_mode = mode or ("managed" if is_storage or is_media else "external")
    doc: dict[str, Any] = {
        "schema_version": EXPAND_SCHEMA_VERSION,
        "id": expand_id,
        "kind": EXPAND_KIND,
        "type": expand_type,
        "name": name,
        "version": version,
        "author": author,
        "homepage": homepage,
        "description": description,
        "icon": icon,
        "protocol_version": protocol_version or EXPAND_SUPPORTED_PROTOCOL_VERSION,
    }
    if is_storage:
        norm_storage = storage_type.strip().lower() or "acme"
        doc["storage_protocol_version"] = STORAGE_PROTOCOL_VERSION
        doc["storage_type"] = norm_storage
        doc["config_schema"] = config_schema or "config.schema.json"
        doc["mode"] = resolved_mode
        if compatibility is not None:
            if compatibility:
                doc["compatibility"] = dict(compatibility)
        else:
            doc["compatibility"] = {
                "os": ["windows"],
                "arch": ["amd64"],
                "min_service_version": STORAGE_MIN_SERVICE_VERSION,
            }
        doc["health"] = {
            "interval_sec": DEFAULT_HEALTH_INTERVAL_SEC,
            "timeout_sec": DEFAULT_HEALTH_TIMEOUT_SEC,
            "ready_timeout_sec": 30,
        }
        cmd = command or f"storage-plugin-{norm_storage}.exe"
        rt: dict[str, Any] = {
            "env_type": env_type,
            "command": cmd,
            "args": (
                list(args)
                if args is not None
                else ["--port", "${PORT}", "--bootstrap-stdin"]
            ),
            "check_args": list(check_args) if check_args is not None else ["--check"],
            "workdir": workdir or ".",
            "auto_start": auto_start,
        }
        if env is not None:
            rt["env"] = dict(env)
        if required_files is not None:
            rt["required_files"] = list(required_files)
        else:
            rt["required_files"] = [cmd, doc["config_schema"]]
        doc["runtime"] = rt
        doc["transport"] = dict(STORAGE_TRANSPORT)
    elif is_media:
        doc["media_protocol_version"] = MEDIA_PROTOCOL_VERSION
        doc["mode"] = resolved_mode
        doc["compatibility"] = (
            dict(compatibility)
            if compatibility
            else {
                "os": ["windows"],
                "arch": ["amd64"],
                "min_service_version": MEDIA_MIN_SERVICE_VERSION,
            }
        )
        doc["health"] = {
            "interval_sec": DEFAULT_HEALTH_INTERVAL_SEC,
            "timeout_sec": DEFAULT_HEALTH_TIMEOUT_SEC,
            "ready_timeout_sec": 30,
        }
        cmd = command or "media-plugin.exe"
        doc["runtime"] = {
            "env_type": env_type,
            "command": cmd,
            "args": (
                list(args)
                if args is not None
                else ["--port", "${PORT}", "--bootstrap-stdin"]
            ),
            "check_args": list(check_args) if check_args is not None else ["--check"],
            "workdir": workdir or ".",
            "auto_start": auto_start,
            **({"env": dict(env)} if env is not None else {}),
            "required_files": list(required_files) if required_files is not None else [cmd],
        }
        doc["transport"] = dict(STORAGE_TRANSPORT)
    else:
        doc["mode"] = resolved_mode
        if compatibility is not None and compatibility:
            doc["compatibility"] = dict(compatibility)
        doc["health"] = {
            "path": DEFAULT_HEALTH_PATH,
            "interval_sec": DEFAULT_HEALTH_INTERVAL_SEC,
            "timeout_sec": DEFAULT_HEALTH_TIMEOUT_SEC,
            "ready_timeout_sec": DEFAULT_HEALTH_READY_TIMEOUT_SEC,
        }
        if resolved_mode == "managed":
            rt = {
                "env_type": env_type,
                "command": command or "bin/worker.exe",
                "args": (
                    list(args)
                    if args is not None
                    else ["--host", "127.0.0.1", "--port", "${PORT}", "--token", "${TOKEN}"]
                ),
                "workdir": workdir or ".",
                "env": dict(env) if env is not None else {"PYTHONUNBUFFERED": "1"},
                "auto_start": auto_start,
            }
            if required_files:
                rt["required_files"] = list(required_files)
            if check_args:
                rt["check_args"] = list(check_args)
            doc["runtime"] = rt
    if models:
        doc["models"] = list(models)
    return doc


# --------------------------------------------------------------------------- #
# ZIP 静态包安全与结构检查
# --------------------------------------------------------------------------- #


def _normalize_zip_entry_path(raw: str) -> tuple[str, bool]:
    """严格校验 ZIP 原始成员路径并返回 ``(norm_posix_path, is_dir)``。"""
    if not raw or "\x00" in raw:
        raise ManifestValidationError(f"ZIP 包含空路径或非法空字符条目: {raw!r}")
    if raw.startswith(("/", "\\")):
        raise ManifestValidationError(f"ZIP 禁止绝对路径条目: {raw!r}")
    first = raw.split("/", 1)[0].split("\\", 1)[0]
    if ":" in first or PureWindowsPath(raw).is_absolute() or PurePosixPath(raw).is_absolute():
        raise ManifestValidationError(f"ZIP 禁止盘符或绝对路径条目: {raw!r}")

    is_dir = raw.endswith(("/", "\\"))
    posix = raw.replace("\\", "/")
    raw_parts = [part for part in posix.split("/") if part != ""]
    if any(part == ".." for part in raw_parts):
        raise ManifestValidationError(f"ZIP 禁止路径穿越条目 ('..'): {raw!r}")

    cleaned = [part for part in raw_parts if part != "."]
    if not cleaned:
        if is_dir or posix.strip("/") in {".", ""}:
            return "", True
        raise ManifestValidationError(f"ZIP 包含非法条目路径: {raw!r}")
    return "/".join(cleaned), is_dir


def _check_zip_path_conflicts(files: dict[str, zipfile.ZipInfo], dirs: set[str], *, windows: bool = False) -> None:
    file_paths: set[str] = set()
    for path in files:
        key = path.lower() if windows else path
        if key in file_paths:
            raise ManifestValidationError(f"压缩包存在规范化重名文件冲突: {path!r}")
        file_paths.add(key)
    dir_paths = {path.lower() if windows else path for path in dirs}
    paths = sorted(file_paths | dir_paths)
    for path in file_paths:
        prefix = path + "/"
        index = bisect_left(paths, prefix)
        if path in dir_paths or (index < len(paths) and paths[index].startswith(prefix)):
            raise ManifestValidationError(f"压缩包存在文件与目录同名冲突: {path!r}")


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _locate_package_root(files: dict[str, zipfile.ZipInfo], dirs: set[str]) -> str:
    """定位包根前缀：支持平铺（""）或合法单层目录包装（"<top>/"），拒绝歧义结构。"""
    has_root_manifest = "manifest.json" in files
    depth1_roots = sorted(
        path.split("/", 1)[0]
        for path in files
        if path.count("/") == 1 and path.endswith("/manifest.json")
    )

    if has_root_manifest:
        if depth1_roots:
            raise ManifestValidationError(
                f"压缩包结构歧义：根目录与子目录 ({', '.join(depth1_roots)}) 同时存在 manifest.json"
            )
        return ""

    if len(depth1_roots) > 1:
        raise ManifestValidationError(
            f"压缩包结构歧义：多个顶层目录包含 manifest.json ({', '.join(depth1_roots)})"
        )
    if len(depth1_roots) == 1:
        top = depth1_roots[0]
        prefix = top + "/"
        stray_files = [p for p in files if not p.startswith(prefix)]
        stray_dirs = [d for d in dirs if d != top and not d.startswith(prefix)]
        if stray_files or stray_dirs:
            sample = (stray_files or stray_dirs)[0]
            raise ManifestValidationError(
                f"单层包装目录 '{top}/' 外存在散落文件或目录（如 {sample!r}），请将全部内容置于唯一根目录或包根平铺"
            )
        return prefix

    raise ManifestValidationError("扩展包根目录或唯一单层包装目录中缺少 manifest.json")


def _has_package_dir(rel_dir: str, rel_files: dict[str, zipfile.ZipInfo], rel_dirs: set[str]) -> bool:
    if rel_dir in {"", "."}:
        return True
    if rel_dir in rel_files:
        return False
    if rel_dir in rel_dirs:
        return True
    prefix = rel_dir + "/"
    return any(p.startswith(prefix) for p in rel_files) or any(d.startswith(prefix) for d in rel_dirs)


def _resolve_command_member(
    cmd_rel: str,
    rel_files: dict[str, zipfile.ZipInfo],
    *,
    allow_windows_pathext: bool,
) -> zipfile.ZipInfo | None:
    if cmd_rel in rel_files:
        return rel_files[cmd_rel]
    if allow_windows_pathext and PurePosixPath(cmd_rel).suffix == "":
        lower_map = {k.lower(): v for k, v in rel_files.items()}
        for ext in WINDOWS_PATHEXT:
            cand = (cmd_rel + ext).lower()
            if cand in lower_map:
                return lower_map[cand]
    return None


def _hash_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with zf.open(info, "r") as fp:
        while chunk := fp.read(ZIP_STREAM_CHUNK):
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def _verify_zip_member_decompression(
    stream: BinaryIO,
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    norm_path: str,
    *,
    remaining_budget: int,
    max_uncompressed_bytes: int,
) -> int:
    """独立核实 ZIP 成员真实解压字节数、CRC32 与声明 file_size 一致性，不依赖 ZipExtFile 截断行为。"""
    limit_mb = max_uncompressed_bytes // (1024 * 1024)
    limit_label = f"{limit_mb} MB" if limit_mb > 0 else f"{max_uncompressed_bytes} 字节"

    if info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        try:
            with zf.open(info, "r"):
                pass
        except (zipfile.BadZipFile, RuntimeError, OSError, UnicodeDecodeError) as exc:
            raise ManifestValidationError(f"压缩包成员 {norm_path!r} 文件头无效或无法读取: {exc}") from exc
        stream.seek(info.header_offset)
        local_hdr = stream.read(30)
        if len(local_hdr) < 30 or local_hdr[:4] != b"PK\x03\x04":
            raise ManifestValidationError(f"压缩包成员 {norm_path!r} 本地文件头损坏")
        fname_len, extra_len = struct.unpack("<HH", local_hdr[26:30])
        stream.seek(info.header_offset + 30 + fname_len + extra_len)

        left = info.compress_size
        crc = 0
        actual = 0

        if info.compress_type == zipfile.ZIP_STORED:
            if info.compress_size != info.file_size:
                raise ManifestValidationError(
                    f"压缩包成员 {norm_path!r} 声明解压大小 ({info.file_size}) 与实际存储大小 ({info.compress_size}) 不一致"
                )
            while left > 0:
                chunk = stream.read(min(ZIP_STREAM_CHUNK, left))
                if not chunk:
                    raise ManifestValidationError(f"压缩包成员 {norm_path!r} 数据被意外截断")
                left -= len(chunk)
                actual += len(chunk)
                if actual > remaining_budget:
                    raise ManifestValidationError(f"压缩包真实解压总大小超过上限 {limit_label}")
                crc = zlib.crc32(chunk, crc)
        else:
            decomp = zlib.decompressobj(-zlib.MAX_WBITS)
            try:
                while left > 0:
                    comp_chunk = stream.read(min(65536, left))
                    if not comp_chunk:
                        raise ManifestValidationError(f"压缩包成员 {norm_path!r} 压缩数据被意外截断")
                    left -= len(comp_chunk)
                    out = decomp.decompress(comp_chunk, ZIP_STREAM_CHUNK)
                    if out:
                        actual += len(out)
                        if actual > remaining_budget:
                            raise ManifestValidationError(f"压缩包真实解压总大小超过上限 {limit_label}")
                        crc = zlib.crc32(out, crc)
                    while decomp.unconsumed_tail:
                        out = decomp.decompress(decomp.unconsumed_tail, ZIP_STREAM_CHUNK)
                        if out:
                            actual += len(out)
                            if actual > remaining_budget:
                                raise ManifestValidationError(f"压缩包真实解压总大小超过上限 {limit_label}")
                            crc = zlib.crc32(out, crc)
                tail = decomp.flush()
                if tail:
                    actual += len(tail)
                    if actual > remaining_budget:
                        raise ManifestValidationError(f"压缩包真实解压总大小超过上限 {limit_label}")
                    crc = zlib.crc32(tail, crc)
            except zlib.error as exc:
                raise ManifestValidationError(f"压缩包成员 {norm_path!r} 解压失败或已损坏: {exc}") from exc
            if not decomp.eof:
                raise ManifestValidationError(f"压缩包成员 {norm_path!r} DEFLATE 流未正常结束")

        if actual != info.file_size:
            raise ManifestValidationError(
                f"压缩包成员 {norm_path!r} 声明解压大小 ({info.file_size}) 与真实解压输出 ({actual}) 不一致"
            )
        if (crc & 0xFFFFFFFF) != (info.CRC & 0xFFFFFFFF):
            raise ManifestValidationError(f"压缩包成员 {norm_path!r} CRC32 校验失败")
        return actual

    # 其余压缩算法回落标准读取，仍强制校验真实输出与声明 file_size、CRC32 一致
    actual = 0
    crc = 0
    try:
        with zf.open(info, "r") as fp:
            while chunk := fp.read(ZIP_STREAM_CHUNK):
                actual += len(chunk)
                if actual > remaining_budget:
                    raise ManifestValidationError(f"压缩包真实解压总大小超过上限 {limit_label}")
                crc = zlib.crc32(chunk, crc)
    except ManifestValidationError:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError, UnicodeDecodeError) as exc:
        raise ManifestValidationError(f"压缩包成员 {norm_path!r} 读取失败或已损坏: {exc}") from exc

    if actual != info.file_size:
        raise ManifestValidationError(
            f"压缩包成员 {norm_path!r} 声明解压大小 ({info.file_size}) 与真实解压输出 ({actual}) 不一致"
        )
    if (crc & 0xFFFFFFFF) != (info.CRC & 0xFFFFFFFF):
        raise ManifestValidationError(f"压缩包成员 {norm_path!r} CRC32 校验失败")
    return actual


def inspect_expand_zip(
    stream: BinaryIO,
    *,
    max_uncompressed_bytes: int = EXPAND_PACKAGE_MAX_BYTES,
    max_files: int = EXPAND_ARCHIVE_MAX_FILES,
    target_os: str = "",
) -> ZipInspectionResult:
    """对扩展 ZIP 安装包执行完整静态安全与契约检查（不执行包内程序）。"""
    try:
        zf = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
        raise ManifestValidationError("上传的安装包不是合法的 ZIP 压缩包或包含无效的文件名编码") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ManifestValidationError(
                f"压缩包条目总数 ({len(infos)}) 超过上限 {max_files}"
            )

        files: dict[str, zipfile.ZipInfo] = {}
        dirs: set[str] = set()
        entries: list[tuple[str, zipfile.ZipInfo]] = []
        declared_total = 0

        for info in infos:
            if "\x00" in info.orig_filename:
                raise ManifestValidationError(f"ZIP 包含非法空字符条目: {info.orig_filename!r}")
            if _is_zip_symlink(info):
                raise ManifestValidationError(f"压缩包禁止符号链接 (symlink): {info.filename!r}")
            norm_path, is_dir = _normalize_zip_entry_path(info.filename)
            entries.append((norm_path, info))
            if is_dir or info.is_dir():
                if info.file_size != 0:
                    raise ManifestValidationError(f"压缩包目录条目必须为空: {info.orig_filename!r}")
                if norm_path:
                    dirs.add(norm_path)
                continue
            if norm_path in files:
                raise ManifestValidationError(f"压缩包存在规范化重名文件冲突: {norm_path!r}")
            if norm_path in dirs:
                raise ManifestValidationError(f"压缩包存在文件与目录同名冲突: {norm_path!r}")
            declared_total += max(0, info.file_size)
            if declared_total > max_uncompressed_bytes:
                raise ManifestValidationError(
                    f"压缩包声明解压总大小超过上限 {max_uncompressed_bytes // (1024 * 1024)} MB"
                )
            files[norm_path] = info

        _check_zip_path_conflicts(files, dirs)

        # 独立核实所有条目的真实解压字节数、CRC32 与声明大小一致性，防止伪造 ZIP 头的 Zip Bomb
        actual_total = 0
        for norm_path, info in entries:
            entry_bytes = _verify_zip_member_decompression(
                stream,
                zf,
                info,
                norm_path,
                remaining_budget=max_uncompressed_bytes - actual_total,
                max_uncompressed_bytes=max_uncompressed_bytes,
            )
            actual_total += entry_bytes

        root_prefix = _locate_package_root(files, dirs)
        if root_prefix:
            rel_files = {p[len(root_prefix) :]: info for p, info in files.items()}
            rel_dirs = {
                d[len(root_prefix) :]
                for d in dirs
                if d.startswith(root_prefix) and len(d) > len(root_prefix)
            }
        else:
            rel_files = dict(files)
            rel_dirs = set(dirs)

        manifest_info = rel_files.get("manifest.json")
        if manifest_info is None:
            raise ManifestValidationError("扩展包缺少 manifest.json")
        if manifest_info.file_size > MAX_MANIFEST_BYTES:
            raise ManifestValidationError("manifest.json 体积超过 256KB 上限")

        raw_manifest_bytes = zf.read(manifest_info)
        if len(raw_manifest_bytes) > MAX_MANIFEST_BYTES:
            raise ManifestValidationError("manifest.json 体积超过 256KB 上限")
        try:
            text = raw_manifest_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ManifestValidationError("manifest.json 必须是 UTF-8 编码") from exc

        manifest = parse_manifest_json(text)
        effective_os = target_os.strip().lower()
        compat_os = [item.lower() for item in ((manifest.get("compatibility") or {}).get("os") or [])]
        target_os_set = {effective_os} if effective_os else set(compat_os)
        if not target_os_set or "any" in target_os_set or "windows" in target_os_set:
            for info in infos:
                if any(char in ':<>|"?*' or ord(char) < 32 for char in info.orig_filename):
                    raise ManifestValidationError(
                        f"Windows 目标的 ZIP 路径包含非法字符: {info.orig_filename!r}"
                    )
                parts = info.orig_filename.replace("\\", "/").split("/")
                if any(part not in ("", ".") and part.endswith((".", " ")) for part in parts):
                    raise ManifestValidationError(
                        f"Windows 目标的 ZIP 路径段禁止以点或空格结尾: {info.orig_filename!r}"
                    )
            _check_zip_path_conflicts(files, dirs, windows=True)

        # 校验包内图标（与后台图标共用魔数与完整 SVG 安全规则）
        icon_payload: tuple[str, bytes] | None = None
        icon_rel = manifest.get("icon") or ""
        if icon_rel:
            if icon_rel in rel_dirs:
                raise ManifestValidationError(f"manifest.icon 指向目录而非文件: {icon_rel}")
            icon_info = rel_files.get(icon_rel)
            if icon_info is None:
                raise ManifestValidationError(f"manifest.icon 指定的图标文件不在安装包内: {icon_rel}")
            if icon_info.file_size > ICON_MAX_BYTES:
                raise ManifestValidationError(f"manifest.icon 体积超过 {ICON_MAX_BYTES // 1024}KB 上限")
            icon_bytes = zf.read(icon_info)
            try:
                _ext, normalized_icon = validate_icon_bytes(PurePosixPath(icon_rel).name, icon_bytes)
            except IconValidationError as exc:
                raise ManifestValidationError(f"manifest.icon 安全校验失败 ({icon_rel}): {exc}") from exc
            icon_payload = (PurePosixPath(icon_rel).name, normalized_icon)

        config_schema_sha256 = ""
        config_schema_rel = manifest.get("config_schema") or ""
        if config_schema_rel:
            if config_schema_rel in rel_dirs:
                raise ManifestValidationError(
                    f"manifest.config_schema 指向目录而非文件: {config_schema_rel}"
                )
            schema_info = rel_files.get(config_schema_rel)
            if schema_info is None:
                raise ManifestValidationError(
                    f"manifest.config_schema 指定的配置文件不在安装包内: {config_schema_rel}"
                )
            runtime_for_schema = manifest.get("runtime") or {}
            if config_schema_rel not in (runtime_for_schema.get("required_files") or []):
                raise ManifestValidationError(
                    f"声明 config_schema 时必须同步列入 runtime.required_files: {config_schema_rel}"
                )
            if schema_info.file_size > STORAGE_CONFIG_SCHEMA_MAX_BYTES:
                raise ManifestValidationError(
                    f"config_schema {config_schema_rel} 体积超过 {STORAGE_CONFIG_SCHEMA_MAX_BYTES} 字节上限"
                )
            schema_bytes = zf.read(schema_info)
            validate_config_schema_bytes(
                schema_bytes,
                config_schema_rel,
                storage_type=str(manifest.get("storage_type") or ""),
                require_driver_type=manifest.get("type") == "Storage",
            )
            config_schema_sha256 = hashlib.sha256(schema_bytes).hexdigest()

        warnings: list[str] = []
        mode = manifest["mode"]
        checked_os_scope = sorted(target_os_set) if target_os_set else ["any"]
        command_exact_match: bool | None = None
        command_has_unix_exec_bit: bool | None = None

        if mode == "managed":
            runtime = manifest.get("runtime") or {}
            workdir = runtime.get("workdir") or "."
            if workdir != ".":
                if workdir in rel_files:
                    raise ManifestValidationError(f"runtime.workdir 指向普通文件而非目录: {workdir}")
                if not _has_package_dir(workdir, rel_files, rel_dirs):
                    raise ManifestValidationError(f"runtime.workdir 指定的目录不在安装包内: {workdir}")

            for req_file in runtime.get("required_files") or []:
                if req_file in rel_dirs:
                    raise ManifestValidationError(f"runtime.required_files 指向目录而非文件: {req_file}")
                if req_file not in rel_files:
                    raise ManifestValidationError(f"runtime.required_files 声明的必选文件缺失: {req_file}")

            env_type = runtime.get("env_type") or ""
            command = runtime.get("command") or ""
            if env_type in {"binary", "venv"}:
                allow_win_pathext = (
                    not target_os_set or "any" in target_os_set or "windows" in target_os_set
                )
                cmd_info = _resolve_command_member(
                    command, rel_files, allow_windows_pathext=allow_win_pathext
                )
                if cmd_info is None:
                    raise ManifestValidationError(
                        f"runtime.command ({env_type}) 指定的可执行文件不在安装包内: {command}"
                    )
                command_exact_match = command in rel_files
                is_strict_unix_target = bool(target_os_set) and target_os_set.issubset(UNIX_OS_TOKENS)
                unix_perm = (cmd_info.external_attr >> 16) & 0o777
                command_has_unix_exec_bit = (unix_perm & 0o111) != 0
                if is_strict_unix_target and not command_has_unix_exec_bit:
                    raise ManifestValidationError(
                        f"Unix 目标包中 {command} 缺少可执行权限位 (0o111)，主程序解压将默认按 0o644 落盘并导致启动失败"
                    )
            elif env_type == "system":
                warnings.append(
                    f"runtime.env_type=system 的裸命令 '{command}' 仅在目标宿主 PATH 解析，静态检查无法验证宿主机环境。"
                )

            if runtime.get("check_args"):
                warnings.append(
                    "验包工具仅执行静态检查，不会运行 runtime.check_args；5 秒自检与进程树隔离由 lumichera_service 在安装预检阶段完成。"
                )

        # 校验 bundled 模型（无论 required 真假，只要打包存在就必须满足大小与 SHA256）
        for model in manifest.get("models") or []:
            if model.get("source") != "bundled":
                continue
            model_id = model["id"]
            model_path = model["path"]
            required = bool(model.get("required", True))
            if model_path in rel_dirs:
                raise ManifestValidationError(f"bundled 模型 {model_id} 的路径是目录: {model_path}")
            model_info = rel_files.get(model_path)
            if model_info is None:
                if required:
                    raise ManifestValidationError(
                        f"必选 bundled 模型 {model_id} 缺失: {model_path}"
                    )
                continue
            real_size, real_sha = _hash_zip_member(zf, model_info)
            expected_size = int(model.get("size_bytes") or 0)
            if expected_size > 0 and real_size != expected_size:
                raise ManifestValidationError(
                    f"bundled 模型 {model_id} 大小不匹配: 实际 {real_size} 字节，声明 {expected_size} 字节"
                )
            expected_sha = (model.get("sha256") or "").strip().lower()
            if expected_sha and real_sha != expected_sha:
                raise ManifestValidationError(
                    f"bundled 模型 {model_id} SHA256 不匹配: 实际 {real_sha}，声明 {expected_sha}"
                )

        return ZipInspectionResult(
            manifest=manifest,
            icon_payload=icon_payload,
            package_root=root_prefix.rstrip("/"),
            entry_count=len(infos),
            uncompressed_bytes=actual_total,
            warnings=warnings,
            checked_os_scope=checked_os_scope,
            command_exact_match=command_exact_match,
            command_has_unix_exec_bit=command_has_unix_exec_bit,
            config_schema_sha256=config_schema_sha256,
        )
