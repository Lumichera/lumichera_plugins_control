"""扩展制品纯校验层：平台组合、Manifest 一致性、同档闭区间交叠检测（无数据库与旧后台密钥依赖）。"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse

from app.config import EXPAND_PACKAGE_MAX_BYTES, PUBLISHABLE_EXPAND_TYPES
from app.manifest import ManifestValidationError, is_valid_sha256_hex, validate_manifest
from app.semver import (
    intersect_ranges,
    normalize_platform_token,
    range_is_subset,
    ranges_overlap,
    validate_version_range,
)


class ArtifactValidationError(ValueError):
    """制品元数据、平台组合、兼容区间或 Manifest 一致性不符合发布要求。"""


def validate_download_url(raw: str | None, *, require_https: bool = False) -> str:
    value = (raw or "").strip()
    if not value:
        raise ArtifactValidationError("下载链接不能为空")
    if any(ch.isspace() for ch in value):
        raise ArtifactValidationError("下载链接不能包含空白字符")
    parsed = urlparse(value)
    allowed_schemes = {"https"} if require_https else {"http", "https"}
    if parsed.scheme.lower() not in allowed_schemes or not parsed.hostname:
        scheme_desc = "https://" if require_https else "http:// 或 https://"
        raise ArtifactValidationError(f"下载链接必须是包含合法 Host 的 {scheme_desc} 地址")
    return value


def validate_sha256(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        raise ArtifactValidationError("SHA-256 不能为空")
    if not is_valid_sha256_hex(value):
        raise ArtifactValidationError("SHA-256 必须是 64 位十六进制字符串")
    return value


def validate_md5(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        return ""
    if len(value) != 32 or not all(ch in "0123456789abcdef" for ch in value):
        raise ArtifactValidationError("MD5 必须是 32 位十六进制字符串（或留空）")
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
    item_min_nas: str = "",
    item_max_nas: str = "",
    art_os: str,
    art_arch: str,
    art_min_nas: str = "",
    art_max_nas: str = "",
    download_url: str = "",
    sha256: str,
    md5: str = "",
    file_size: int,
    manifest: dict[str, Any],
    require_download_url: bool = False,
    require_https: bool = False,
) -> dict[str, Any]:
    """全量校验单个制品及其与插件身份、版本、包内 manifest.compatibility 的一致性。"""
    try:
        validated = validate_manifest(manifest, allow_legacy_types=False)
    except ManifestValidationError as exc:
        raise ArtifactValidationError(f"包内 manifest 无效: {exc}") from exc

    effective_type = expand_type or validated["type"]
    if effective_type not in PUBLISHABLE_EXPAND_TYPES:
        raise ArtifactValidationError(f"扩展类型 {effective_type!r} 不允许核验或发布")

    clean_url = ""
    if download_url or require_download_url:
        clean_url = validate_download_url(download_url, require_https=require_https)

    clean_sha256 = validate_sha256(sha256)
    clean_md5 = validate_md5(md5)
    clean_size = validate_file_size(file_size)

    effective_mode = mode or validated["mode"]
    norm_os, norm_arch = validate_artifact_platform(art_os, art_arch, mode=effective_mode)

    try:
        clean_item_min, clean_item_max = validate_version_range(item_min_nas, item_max_nas)
        clean_art_min, clean_art_max = validate_version_range(art_min_nas, art_max_nas)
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
    compat_min = (compat.get("min_nas_version") or "").strip()
    compat_max = (compat.get("max_nas_version") or "").strip()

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

    eff_range = intersect_ranges(clean_item_min, clean_item_max, clean_art_min, clean_art_max)
    if eff_range is None:
        raise ArtifactValidationError(
            "版本级宿主范围与制品级宿主范围无交集，该制品无法被任何宿主选中"
        )
    if not range_is_subset(eff_range[0], eff_range[1], compat_min, compat_max):
        raise ArtifactValidationError(
            f"制品可匹配宿主版本区间 [{eff_range[0] or '-∞'}, {eff_range[1] or '+∞'}] "
            f"超出包内 compatibility 允许区间 [{compat_min or '-∞'}, {compat_max or '+∞'}]"
        )

    return {
        "os": norm_os,
        "arch": norm_arch,
        "download_url": clean_url,
        "sha256": clean_sha256,
        "md5": clean_md5,
        "file_size": clean_size,
        "min_nas_version": clean_art_min,
        "max_nas_version": clean_art_max,
        "manifest": validated,
    }


def validate_artifacts_no_overlap(artifacts: Iterable[Any]) -> None:
    """校验同一版本下相同规范化 (os, arch) 的制品不存在宿主版本闭区间交叠（含端点相接）。"""
    groups: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
    for idx, art in enumerate(artifacts):
        if isinstance(art, dict):
            art_os = (art.get("os") or "").strip().lower()
            art_arch = (art.get("arch") or "").strip().lower()
            min_v = (art.get("min_nas_version") or "").strip()
            max_v = (art.get("max_nas_version") or "").strip()
            label = str(art.get("file") or art.get("id") or f"#{idx + 1}")
        else:
            art_os = (getattr(art, "os", "") or "").strip().lower()
            art_arch = (getattr(art, "arch", "") or "").strip().lower()
            min_v = (getattr(art, "min_nas_version", "") or "").strip()
            max_v = (getattr(art, "max_nas_version", "") or "").strip()
            label = str(getattr(art, "file", None) or getattr(art, "id", None) or f"#{idx + 1}")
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
