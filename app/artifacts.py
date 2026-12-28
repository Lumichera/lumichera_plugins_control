"""扩展制品纯校验层：平台组合、GitHub Release 地址、Manifest 一致性、同档闭区间交叠检测。"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote, urlparse

from app.config import (
    EXPAND_PACKAGE_MAX_BYTES,
    GRPC_MANAGED_EXPAND_TYPES,
    MEDIA_MIN_SERVICE_VERSION,
    PUBLISHABLE_EXPAND_TYPES,
    STORAGE_MIN_SERVICE_VERSION,
)
from app.manifest import ManifestValidationError, is_valid_sha256_hex, validate_manifest
from app.semver import (
    compare_semver,
    normalize_platform_token,
    parse_release_version,
    parse_semver,
    range_is_subset,
    ranges_overlap,
    validate_version_range,
)

_GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GITHUB_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class ArtifactValidationError(ValueError):
    """制品元数据、平台组合、兼容区间或 Manifest 一致性不符合发布要求。"""


def validate_github_repo(raw: Any, *, error_cls: type[ValueError] = ArtifactValidationError) -> str:
    """校验 GitHub 仓库标识（owner/repo），拒绝 URL 前缀、空白或非法片段。"""
    if not isinstance(raw, str) or not raw:
        raise error_cls("repo 必须是非空字符串（格式 owner/repo）")
    if raw != raw.strip():
        raise error_cls(f"repo 不能包含首尾空白: {raw!r}")
    parts = raw.split("/")
    if len(parts) != 2:
        raise error_cls(f"repo 必须采用 owner/repo 格式: {raw!r}")
    owner, name = parts
    if not _GITHUB_OWNER_RE.fullmatch(owner):
        raise error_cls(f"repo 所有者标识无效: {raw!r}")
    if not _GITHUB_REPO_NAME_RE.fullmatch(name) or name in {".", ".."} or ".." in name:
        raise error_cls(f"repo 仓库名无效: {raw!r}")
    return raw


def validate_service_version_bounds(
    source: dict[str, Any],
    *,
    field_prefix: str = "",
    require_keys: bool = False,
    allow_null: bool = False,
    strict_release_semver: bool = False,
    error_cls: type[ValueError] = ArtifactValidationError,
) -> tuple[str, str]:
    """按现行契约校验 (min_service_version, max_service_version) 闭区间边界，不接受旧键别名。"""
    if not isinstance(source, dict):
        label = field_prefix or "版本边界对象"
        raise error_cls(f"{label} 必须是 JSON 对象")

    vals: list[str] = []
    for key in ("min_service_version", "max_service_version"):
        full_name = f"{field_prefix}.{key}" if field_prefix else key
        has_key = key in source
        raw_val = source.get(key)

        if not has_key:
            if require_keys:
                raise error_cls(f"缺少必填字段 {full_name}")
            vals.append("")
            continue

        if raw_val is None:
            if not allow_null:
                raise error_cls(f"{full_name} 必须是字符串（无界请省略或填写空字符串）")
            vals.append("")
            continue

        if not isinstance(raw_val, str):
            raise error_cls(f"{full_name} 必须是字符串")

        if raw_val == "":
            vals.append("")
            continue

        if raw_val != raw_val.strip():
            raise error_cls(f"{full_name} 不能包含首尾空白: {raw_val!r}")

        if strict_release_semver:
            try:
                parse_release_version(raw_val)
            except ValueError as exc:
                raise error_cls(f"{full_name} 无效: {exc}") from exc
        vals.append(raw_val)

    try:
        return validate_version_range(vals[0], vals[1])
    except ValueError as exc:
        prefix_label = f"{field_prefix} " if field_prefix else ""
        raise error_cls(f"{prefix_label}宿主版本区间无效: {exc}") from exc


def validate_download_url(raw: str | None) -> str:
    value = (raw or "").strip()
    if not value:
        raise ArtifactValidationError("下载链接不能为空")
    if any(ch.isspace() for ch in value):
        raise ArtifactValidationError("下载链接不能包含空白字符")
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError as exc:
        raise ArtifactValidationError("下载链接包含无效的主机或端口") from exc
    if parsed.scheme != "https" or not parsed.hostname:
        raise ArtifactValidationError("下载链接必须是包含合法主机的 HTTPS 地址")
    if parsed.username is not None or parsed.password is not None or port is not None:
        raise ArtifactValidationError("下载链接不得包含凭据或自定义端口")
    return value


def validate_github_release_download_url(
    raw: Any,
    *,
    repo: str,
    version: str,
    filename: str,
    error_cls: type[ValueError] = ArtifactValidationError,
) -> str:
    """校验制品 download_url 与 repo、version 和 file 对应的 GitHub Release 附件地址完全匹配。"""
    if not isinstance(raw, str) or not raw.strip():
        raise error_cls("download_url 不能为空")
    if raw != raw.strip():
        raise error_cls(f"download_url 不能包含首尾空白: {raw!r}")
    try:
        clean_url = validate_download_url(raw)
    except ArtifactValidationError as exc:
        raise error_cls(str(exc)) from exc

    clean_repo = validate_github_repo(repo, error_cls=error_cls)
    parsed = urlparse(clean_url)
    if parsed.query or parsed.fragment:
        raise error_cls(f"download_url 不得包含查询参数或片段: {clean_url!r}")
    if (parsed.hostname or "").lower() != "github.com":
        raise error_cls(f"download_url 必须指向 github.com Release 附件: {clean_url!r}")

    expected_raw_path = f"/{clean_repo}/releases/download/v{version}/{filename}"
    expected_quoted_path = f"/{clean_repo}/releases/download/v{version}/{quote(filename, safe='-._~')}"
    if parsed.path not in {expected_raw_path, expected_quoted_path}:
        raise error_cls(
            f"download_url ({clean_url}) 与仓库 {clean_repo}、版本 v{version} 及附件 {filename} 不匹配"
            f"（预期路径 {expected_raw_path}）"
        )
    return clean_url


def validate_sha256(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        raise ArtifactValidationError("SHA-256 不能为空")
    if not is_valid_sha256_hex(value):
        raise ArtifactValidationError("SHA-256 必须是 64 位十六进制字符串")
    return value


def validate_file_size(size: Any) -> int:
    if isinstance(size, bool) or not isinstance(size, int):
        raise ArtifactValidationError("文件大小必须是整数")
    if size <= 0:
        raise ArtifactValidationError("文件大小必须大于 0 字节")
    if size > EXPAND_PACKAGE_MAX_BYTES:
        raise ArtifactValidationError(
            f"文件大小超过安装包上限 {EXPAND_PACKAGE_MAX_BYTES // (1024 * 1024)} MiB"
        )
    return int(size)


def validate_artifact_platform(
    os_raw: str | None,
    arch_raw: str | None,
    *,
    mode: str = "",
) -> tuple[str, str]:
    """校验单个制品的 (os, arch) 平台组合，拒绝 os=any 搭配具体架构，managed 模式要求具体 os。"""
    try:
        norm_os = normalize_platform_token(os_raw, allow_empty_as_any=False)
        norm_arch = normalize_platform_token(arch_raw, allow_empty_as_any=False)
    except ValueError as exc:
        raise ArtifactValidationError(str(exc)) from exc
    if norm_os == "any" and norm_arch != "any":
        raise ArtifactValidationError(
            f"非法平台组合 {norm_os}/{norm_arch}：禁止 os=any 时指定具体 arch"
        )
    if mode.strip().lower() == "managed" and norm_os == "any":
        raise ArtifactValidationError(
            f"managed 模式制品必须指定具体 os（收到 {norm_os}/{norm_arch}）；仅 external 登记包允许 os=any"
        )
    return norm_os, norm_arch


def validate_artifact_consistency(
    *,
    expand_id: str,
    expand_type: str = "",
    version: str,
    mode: str = "",
    schema_version: int = 1,
    protocol_version: str = "",
    art_os: str,
    art_arch: str,
    art_min_service: str | None = None,
    art_max_service: str | None = None,
    download_url: str = "",
    sha256: str,
    file_size: int,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """全量校验单个制品及其与插件身份、版本、包内 manifest.compatibility 的一致性。"""
    try:
        validated = validate_manifest(manifest)
    except ManifestValidationError as exc:
        raise ArtifactValidationError(f"包内 manifest 无效: {exc}") from exc

    effective_type = expand_type or validated["type"]
    if effective_type not in PUBLISHABLE_EXPAND_TYPES:
        raise ArtifactValidationError(f"扩展类型 {effective_type!r} 不允许核验或发布")

    clean_url = validate_download_url(download_url) if download_url else ""
    clean_sha256 = validate_sha256(sha256)
    clean_size = validate_file_size(file_size)

    effective_mode = mode or validated["mode"]
    norm_os, norm_arch = validate_artifact_platform(art_os, art_arch, mode=effective_mode)

    try:
        clean_art_min, clean_art_max = validate_version_range(art_min_service or "", art_max_service or "")
    except ValueError as exc:
        raise ArtifactValidationError(f"宿主版本范围无效: {exc}") from exc

    if validated["id"] != expand_id:
        raise ArtifactValidationError(
            f"包内 manifest.id ({validated['id']}) 与插件 ID ({expand_id}) 不一致"
        )
    if expand_type and validated["type"] != expand_type:
        raise ArtifactValidationError(
            f"包内 manifest.type ({validated['type']}) 与预期能力类型 ({expand_type}) 不一致"
        )
    if validated["version"] != version:
        raise ArtifactValidationError(
            f"包内 manifest.version ({validated['version']}) 与预期版本 ({version}) 不一致"
        )
    if mode and validated["mode"] != mode:
        raise ArtifactValidationError(
            f"包内 manifest.mode ({validated['mode']}) 与预期运行模式 ({mode}) 不一致"
        )
    if schema_version and validated["schema_version"] != schema_version:
        raise ArtifactValidationError(
            f"包内 manifest.schema_version ({validated['schema_version']}) 与预期 ({schema_version}) 不一致"
        )
    if protocol_version and validated["protocol_version"] != protocol_version:
        raise ArtifactValidationError(
            f"包内 manifest.protocol_version ({validated['protocol_version']}) 与预期 ({protocol_version}) 不一致"
        )

    compat = validated.get("compatibility") or {}
    compat_os = [x.lower() for x in (compat.get("os") or [])]
    compat_arch = [x.lower() for x in (compat.get("arch") or [])]
    compat_min = (compat.get("min_service_version") or "").strip()
    compat_max = (compat.get("max_service_version") or "").strip()

    if compat_os and "any" not in compat_os:
        if norm_os == "any" or norm_os not in compat_os:
            raise ArtifactValidationError(
                f"制品平台 os={norm_os!r} 与包内 compatibility.os={compat_os} 矛盾"
            )
    if compat_arch and "any" not in compat_arch:
        if norm_arch == "any" or norm_arch not in compat_arch:
            raise ArtifactValidationError(
                f"制品架构 arch={norm_arch!r} 与包内 compatibility.arch={compat_arch} 矛盾"
            )

    if not range_is_subset(clean_art_min, clean_art_max, compat_min, compat_max):
        raise ArtifactValidationError(
            f"制品宿主版本区间 [{clean_art_min or '-∞'}, {clean_art_max or '+∞'}] "
            f"超出包内 compatibility 允许区间 [{compat_min or '-∞'}, {compat_max or '+∞'}]"
        )

    if effective_type in GRPC_MANAGED_EXPAND_TYPES:
        floor_text = (
            STORAGE_MIN_SERVICE_VERSION if effective_type == "Storage" else MEDIA_MIN_SERVICE_VERSION
        )
        if not clean_art_min:
            raise ArtifactValidationError(
                f"{effective_type} 制品必须声明 min_service_version 且不低于 {floor_text}"
            )
        try:
            art_min_sv = parse_release_version(clean_art_min)
            if clean_art_max:
                parse_release_version(clean_art_max)
            compat_min_sv = parse_semver(compat_min)
            floor_sv = parse_semver(floor_text)
        except ValueError as exc:
            raise ArtifactValidationError(f"{effective_type} 宿主版本边界无效: {exc}") from exc
        if compare_semver(art_min_sv, floor_sv) < 0:
            raise ArtifactValidationError(
                f"{effective_type} 制品 min_service_version ({clean_art_min}) 不得低于 {floor_text}"
            )
        if compare_semver(art_min_sv, compat_min_sv) != 0:
            raise ArtifactValidationError(
                f"{effective_type} 制品 min_service_version ({clean_art_min}) 必须与包内 "
                f"compatibility.min_service_version ({compat_min}) 按 SemVer 语义一致"
            )

    return {
        "os": norm_os,
        "arch": norm_arch,
        "download_url": clean_url,
        "sha256": clean_sha256,
        "file_size": clean_size,
        "min_service_version": clean_art_min,
        "max_service_version": clean_art_max,
        "manifest": validated,
    }


def validate_artifacts_no_overlap(
    artifacts: Iterable[dict[str, Any]],
    *,
    allow_null_bounds: bool = False,
) -> None:
    """校验同一版本下相同规范化 (os, arch) 的制品不存在宿主版本闭区间交叠（含端点相接）。"""
    groups: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
    for idx, art in enumerate(artifacts):
        if not isinstance(art, dict):
            raise ArtifactValidationError(f"artifacts[{idx}] 必须是 JSON 对象")
        art_os = (art.get("os") or "").strip().lower()
        art_arch = (art.get("arch") or "").strip().lower()
        label = str(art.get("file") or f"#{idx + 1}")
        min_v, max_v = validate_service_version_bounds(
            art,
            field_prefix=f"artifacts[{idx}] ({label})",
            allow_null=allow_null_bounds,
            error_cls=ArtifactValidationError,
        )
        groups[(art_os, art_arch)].append((min_v, max_v, label))

    for (art_os, art_arch), entries in groups.items():
        if len(entries) < 2:
            continue
        for i in range(len(entries)):
            min1, max1, label1 = entries[i]
            for j in range(i + 1, len(entries)):
                min2, max2, label2 = entries[j]
                if ranges_overlap(min1, max1, min2, max2):
                    raise ArtifactValidationError(
                        f"平台 {art_os}/{art_arch} 存在宿主版本区间交叠的制品"
                        f"（{label1} [{min1 or '-∞'}, {max1 or '+∞'}] 与 "
                        f"{label2} [{min2 or '-∞'}, {max2 or '+∞'}]），主程序选包将报歧义拒绝"
                    )


def manifest_digest(manifest: dict[str, Any]) -> str:
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
