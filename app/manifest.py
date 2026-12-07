"""扩展 manifest.json 契约校验与扩展压缩包静态检查（schema_version 1）。

与主程序文档 expand-manifest-spec.md 及源码 core/app/{manifest,compat,preflight}.go 对齐：
- manifest.id == 商店 Id == app.toml 实例 id == 图标文件名
- schema_version 固定 1，kind 固定 expand
- type 须属于可发布能力类型（FaceDetect / ImageTextToVector / GeoDetect；禁止新发布 Backup）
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
import stat
import struct
import zipfile
import zlib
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
    ICON_MAX_BYTES,
    PUBLISHABLE_EXPAND_TYPES,
)
from app.icons import IconValidationError, validate_icon_bytes
from app.ids import ITEM_ID_HINT, is_valid_item_id
from app.semver import is_valid_platform_token, validate_version_range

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


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def _validate_health(raw: Any) -> dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ManifestValidationError("health 必须是对象")

    raw_path = raw.get("path")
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
    return {
        "path": path,
        "interval_sec": interval_sec,
        "timeout_sec": timeout_sec,
        "ready_timeout_sec": ready_timeout_sec,
    }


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


def _validate_runtime(raw: Any, mode: str) -> dict[str, Any] | None:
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

    raw_auto_start = raw.get("auto_start")
    if raw_auto_start is None:
        auto_start: bool | None = DEFAULT_AUTO_START if mode == "managed" else None
    elif isinstance(raw_auto_start, bool):
        auto_start = raw_auto_start
    else:
        raise ManifestValidationError("runtime.auto_start 必须是布尔值")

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

    compatibility = _validate_compatibility(raw.get("compatibility"))
    health = _validate_health(raw.get("health"))
    runtime = _validate_runtime(raw.get("runtime"), mode)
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
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestValidationError(
            f"manifest JSON 格式错误: {exc.msg}（第 {exc.lineno} 行）"
        ) from exc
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
    mode: str = "managed",
    env_type: str = "binary",
    command: str = "bin/worker.exe",
    args: list[str] | None = None,
    workdir: str = ".",
    env: dict[str, str] | None = None,
    required_files: list[str] | None = None,
    check_args: list[str] | None = None,
    auto_start: bool = DEFAULT_AUTO_START,
    compatibility: dict[str, Any] | None = None,
    models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成符合新版 schema_version 1 的 manifest 模板字典。"""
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
        "mode": mode,
    }
    if compatibility is not None:
        if compatibility:
            doc["compatibility"] = dict(compatibility)
    elif mode == "managed":
        doc["compatibility"] = {
            "os": ["windows"],
            "arch": ["amd64"],
            "min_service_version": "1.4.0",
        }
    doc["health"] = {
        "path": DEFAULT_HEALTH_PATH,
        "interval_sec": DEFAULT_HEALTH_INTERVAL_SEC,
        "timeout_sec": DEFAULT_HEALTH_TIMEOUT_SEC,
        "ready_timeout_sec": DEFAULT_HEALTH_READY_TIMEOUT_SEC,
    }
    if mode == "managed":
        rt: dict[str, Any] = {
            "env_type": env_type,
            "command": command,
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
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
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
    except zipfile.BadZipFile as exc:
        raise ManifestValidationError("上传的安装包不是合法的 ZIP 压缩包") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ManifestValidationError(
                f"压缩包条目总数 ({len(infos)}) 超过上限 {max_files}"
            )

        files: dict[str, zipfile.ZipInfo] = {}
        dirs: set[str] = set()
        declared_total = 0

        for info in infos:
            if _is_zip_symlink(info):
                raise ManifestValidationError(f"压缩包禁止符号链接 (symlink): {info.filename!r}")
            norm_path, is_dir = _normalize_zip_entry_path(info.filename)
            if is_dir or info.is_dir():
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

        # 独立核实每个文件的真实解压字节数、CRC32 与声明大小一致性，防止伪造 ZIP 头的 Zip Bomb
        actual_total = 0
        for norm_path, info in files.items():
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

        warnings: list[str] = []
        mode = manifest["mode"]
        compat = manifest.get("compatibility") or {}
        compat_os = [item.lower() for item in (compat.get("os") or [])]
        effective_os = target_os.strip().lower()
        target_os_set = {effective_os} if effective_os else set(compat_os)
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
        )
