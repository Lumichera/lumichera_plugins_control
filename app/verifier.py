"""GitHub Actions 独立验包核心（无 SQLite、无登录、无旧后台密钥依赖，纯静态校验）。

职责：
1. 读取并校验 ``release-assets.json`` (schema_version=1) 及对应目录中的 Maizer ZIP 附件；
2. 核对插件 ID、预期版本 / Git Tag、预发布标记、能力类型、运行模式、附件身份与实际大小/SHA-256；
3. 复用 ``app.manifest``、``app.artifacts``、``app.semver``、``app.icons`` 执行完整 ZIP 安全、
   Manifest 契约、Unix 可执行权限位、图标安全与官方目录 PNG 规范、平台组合及同平台宿主闭区间防交叠校验；
4. 输出机器可读的结构化 JSON 报告及可公开裁剪摘要；不执行包内 ``check_args`` 或任何可执行文件。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.artifacts import (
    ArtifactValidationError,
    validate_artifact_consistency,
    validate_artifact_platform,
    validate_artifacts_no_overlap,
    validate_download_url,
    validate_file_size,
    validate_sha256,
)
from app.config import (
    EXPAND_MODES,
    EXPAND_PACKAGE_MAX_BYTES,
    INSPECTION_RULE_VERSION,
    PUBLISHABLE_EXPAND_TYPES,
    RELEASE_ASSETS_SCHEMA_VERSION,
    VERIFICATION_REPORT_SCHEMA_VERSION,
)
from app.icons import IconValidationError, validate_registry_png_icon
from app.ids import ITEM_ID_HINT, is_valid_item_id
from app.manifest import ManifestValidationError, inspect_expand_zip
from app.semver import parse_release_tag, parse_release_version, validate_version_range

_HASH_CHUNK_SIZE = 1024 * 1024


class ReleaseAssetsError(ValueError):
    """release-assets.json 或附件身份清单格式无效。"""


@dataclass
class VerificationErrorItem:
    code: str
    message: str
    artifact: str = ""
    field: str = ""

    def to_dict(self) -> dict[str, str]:
        out = {"code": self.code, "message": self.message}
        if self.artifact:
            out["artifact"] = self.artifact
        if self.field:
            out["field"] = self.field
        return out


@dataclass
class ReleaseContext:
    plugin_id: str
    expected_version: str = ""
    tag: str = ""
    expected_type: str = ""
    expected_mode: str = ""
    is_prerelease: bool | None = None
    is_draft: bool = False
    repo: str = ""
    commit_sha: str = ""
    release_id: str | int = ""
    release_url: str = ""
    approval_pr_url: str = ""
    actions_run_url: str = ""
    asset_identities: dict[str, dict[str, Any]] | None = None
    require_asset_identities: bool = False
    require_https_download_url: bool = True
    extract_icons_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_flat_asset_filename(raw: Any, idx: int) -> str:
    if not isinstance(raw, str) or not raw:
        raise ReleaseAssetsError(f"artifacts[{idx}].file 必须是非空字符串")
    if raw != raw.strip():
        raise ReleaseAssetsError(f"artifacts[{idx}].file 不能包含首尾空白: {raw!r}")
    if "\x00" in raw or "/" in raw or "\\" in raw or ":" in raw:
        raise ReleaseAssetsError(f"artifacts[{idx}].file 不得包含目录分隔符、盘符或空字符: {raw!r}")
    if raw in {".", ".."} or ".." in raw:
        raise ReleaseAssetsError(f"artifacts[{idx}].file 包含非法路径片段: {raw!r}")
    if not raw.lower().endswith(".zip"):
        raise ReleaseAssetsError(f"artifacts[{idx}].file 必须为 .zip 附件: {raw!r}")
    return raw


def _validate_optional_range_version(raw: Any, field_name: str) -> str:
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise ReleaseAssetsError(f"{field_name} 必须是字符串")
    val = raw.strip()
    if not val:
        return ""
    try:
        parse_release_version(val)
    except ValueError as exc:
        raise ReleaseAssetsError(f"{field_name} 无效: {exc}") from exc
    return val


def parse_release_assets(raw: Any) -> list[dict[str, str]]:
    """解析并校验 GitHub Release 附带的 ``release-assets.json`` (V1)。"""
    if not isinstance(raw, dict):
        raise ReleaseAssetsError("release-assets.json 根节点必须是 JSON 对象")

    schema_version = raw.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != RELEASE_ASSETS_SCHEMA_VERSION:
        raise ReleaseAssetsError(
            f"release-assets.json 的 schema_version 必须为整数 {RELEASE_ASSETS_SCHEMA_VERSION}"
        )

    items = raw.get("artifacts")
    if not isinstance(items, list) or not items:
        raise ReleaseAssetsError("release-assets.json 的 artifacts 必须是非空数组")

    seen_files: set[str] = set()
    normalized: list[dict[str, str]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ReleaseAssetsError(f"artifacts[{idx}] 必须是 JSON 对象")

        filename = _validate_flat_asset_filename(entry.get("file"), idx)
        if filename in seen_files:
            raise ReleaseAssetsError(f"release-assets.json 中存在重复的附件文件名: {filename!r}")
        seen_files.add(filename)

        raw_os = entry.get("os")
        raw_arch = entry.get("arch")
        if not isinstance(raw_os, str) or not isinstance(raw_arch, str):
            raise ReleaseAssetsError(f"artifacts[{idx}] 的 os 与 arch 必须是字符串")
        try:
            norm_os, norm_arch = validate_artifact_platform(raw_os, raw_arch)
        except ArtifactValidationError as exc:
            raise ReleaseAssetsError(f"artifacts[{idx}] ({filename}) 平台无效: {exc}") from exc

        min_ver = _validate_optional_range_version(
            entry.get("min_nas_version", ""), f"artifacts[{idx}].min_nas_version"
        )
        max_ver = _validate_optional_range_version(
            entry.get("max_nas_version", ""), f"artifacts[{idx}].max_nas_version"
        )
        try:
            clean_min, clean_max = validate_version_range(min_ver, max_ver)
        except ValueError as exc:
            raise ReleaseAssetsError(f"artifacts[{idx}] ({filename}) 宿主兼容区间无效: {exc}") from exc

        normalized.append(
            {
                "file": filename,
                "os": norm_os,
                "arch": norm_arch,
                "min_nas_version": clean_min,
                "max_nas_version": clean_max,
            }
        )
    return normalized


def parse_asset_identities(raw: Any) -> dict[str, dict[str, Any]]:
    """解析 CI 提供的 GitHub Release 附件身份清单。

    支持两种输入结构：
    1. GitHub Release API ``assets`` 数组（元素含 ``name``/``file``、``id``/``asset_id``、
       ``browser_download_url``/``download_url``、``size``、可选 ``expected_sha256``）；
    2. 按文件名映射的字典 ``{"pkg.zip": {"asset_id": ..., "download_url": ..., "size": ...}}``。
    """
    if raw is None:
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("assets"), list):
        raw = raw["assets"]

    result: dict[str, dict[str, Any]] = {}
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ReleaseAssetsError(f"asset_identities[{idx}] 必须是对象")
            name = item.get("name") or item.get("file") or ""
            if not isinstance(name, str) or not name.strip():
                raise ReleaseAssetsError(f"asset_identities[{idx}] 缺少有效文件名 (name/file)")
            if name in result:
                raise ReleaseAssetsError(f"asset_identities 包含重复附件名: {name!r}")
            result[name] = _normalize_identity_entry(name, item)
        return result

    if isinstance(raw, dict):
        for name, item in raw.items():
            if not isinstance(name, str) or not name.strip():
                raise ReleaseAssetsError("asset_identities 的键必须是非空文件名")
            if not isinstance(item, dict):
                raise ReleaseAssetsError(f"asset_identities[{name!r}] 必须是对象")
            result[name] = _normalize_identity_entry(name, item)
        return result

    raise ReleaseAssetsError("asset_identities 必须是对象或数组")


def _normalize_identity_entry(name: str, item: dict[str, Any]) -> dict[str, Any]:
    asset_id = item.get("asset_id")
    if asset_id is None:
        asset_id = item.get("id", "")
    if asset_id is None:
        asset_id = ""
    if isinstance(asset_id, bool) or not isinstance(asset_id, (int, str)):
        raise ReleaseAssetsError(f"附件 {name!r} 的 asset_id 必须是整数或字符串")

    download_url = item.get("download_url")
    if download_url is None:
        download_url = item.get("browser_download_url", "")
    if download_url is None:
        download_url = ""
    if not isinstance(download_url, str):
        raise ReleaseAssetsError(f"附件 {name!r} 的 download_url 必须是字符串")

    reported_size = item.get("size")
    if reported_size is None:
        reported_size = item.get("file_size")
    if reported_size is not None:
        if not _is_strict_int(reported_size) or reported_size < 0:
            raise ReleaseAssetsError(f"附件 {name!r} 的 size 必须是 >= 0 的整数")

    expected_sha256 = item.get("expected_sha256") or item.get("sha256") or ""
    if not isinstance(expected_sha256, str):
        raise ReleaseAssetsError(f"附件 {name!r} 的 expected_sha256 必须是字符串")
    if expected_sha256.strip():
        try:
            expected_sha256 = validate_sha256(expected_sha256)
        except ArtifactValidationError as exc:
            raise ReleaseAssetsError(f"附件 {name!r} 的预期 SHA-256 无效: {exc}") from exc

    return {
        "name": name,
        "asset_id": asset_id,
        "download_url": download_url.strip(),
        "reported_size": reported_size,
        "expected_sha256": expected_sha256,
    }


def _hash_file_sha256(path: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fp:
        while chunk := fp.read(_HASH_CHUNK_SIZE):
            total += len(chunk)
            h.update(chunk)
    return total, h.hexdigest()


def verify_release(
    *,
    release_assets_path: Path,
    assets_dir: Path,
    context: ReleaseContext,
) -> dict[str, Any]:
    """执行一次完整的 GitHub Release 验包并返回机器可读报告字典。"""
    errors: list[VerificationErrorItem] = []
    warnings: list[str] = list(context.warnings)
    checked_at = _utc_now_iso()

    def _add_error(code: str, message: str, *, artifact: str = "", field_name: str = "") -> None:
        errors.append(
            VerificationErrorItem(code=code, message=message, artifact=artifact, field=field_name)
        )

    plugin_id = (context.plugin_id or "").strip()
    if not is_valid_item_id(plugin_id):
        _add_error("INVALID_PLUGIN_ID", f"插件 ID 无效 ({context.plugin_id!r})：{ITEM_ID_HINT}", field_name="plugin_id")

    if context.is_draft:
        _add_error("DRAFT_RELEASE_REJECTED", "草稿 Release 不允许进入官方 Registry 校验与审批", field_name="is_draft")

    expected_type = (context.expected_type or "").strip()
    if expected_type and expected_type not in PUBLISHABLE_EXPAND_TYPES:
        _add_error(
            "INVALID_EXPECTED_TYPE",
            f"预期能力类型 {expected_type!r} 不合法，可选: {', '.join(PUBLISHABLE_EXPAND_TYPES)}",
            field_name="expected_type",
        )

    expected_mode = (context.expected_mode or "").strip()
    if expected_mode and expected_mode not in EXPAND_MODES:
        _add_error(
            "INVALID_EXPECTED_MODE",
            f"预期运行模式 {expected_mode!r} 不合法，可选: {', '.join(EXPAND_MODES)}",
            field_name="expected_mode",
        )

    resolved_version = ""
    resolved_sv = None
    tag_version = ""
    if context.tag:
        try:
            tag_version, tag_sv = parse_release_tag(context.tag)
            resolved_version = tag_version
            resolved_sv = tag_sv
        except ValueError as exc:
            _add_error("INVALID_RELEASE_TAG", str(exc), field_name="tag")

    if context.expected_version:
        try:
            exp_sv = parse_release_version(context.expected_version)
            if tag_version and tag_version != context.expected_version:
                _add_error(
                    "TAG_VERSION_MISMATCH",
                    f"Git tag {context.tag!r} 对应版本 ({tag_version}) 与预期版本 ({context.expected_version}) 不一致",
                    field_name="version",
                )
            resolved_version = context.expected_version
            resolved_sv = exp_sv
        except ValueError as exc:
            _add_error("INVALID_EXPECTED_VERSION", str(exc), field_name="expected_version")

    if not resolved_version and not context.tag and not context.expected_version:
        _add_error("MISSING_VERSION", "必须提供 --expected-version 或 --tag 以核对发布版本", field_name="version")

    channel = "stable"
    prerelease = False
    if resolved_sv is not None:
        prerelease = resolved_sv.is_prerelease
        channel = "prerelease" if prerelease else "stable"
        if context.is_prerelease is not None and bool(context.is_prerelease) != prerelease:
            _add_error(
                "PRERELEASE_FLAG_MISMATCH",
                f"版本号 {resolved_version!r} 的预发布状态 ({prerelease}) 与 GitHub Release 预发布标记 ({context.is_prerelease}) 不一致",
                field_name="prerelease",
            )

    # 读取 release-assets.json
    declared_artifacts: list[dict[str, str]] = []
    if not release_assets_path.is_file():
        _add_error("RELEASE_ASSETS_MISSING", f"未找到 release-assets.json: {release_assets_path.name}", field_name="release_assets")
    else:
        try:
            raw_assets = json.loads(release_assets_path.read_text(encoding="utf-8-sig"))
            declared_artifacts = parse_release_assets(raw_assets)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            _add_error("RELEASE_ASSETS_PARSE_ERROR", f"读取或解析 release-assets.json 失败: {exc}", field_name="release_assets")
        except ReleaseAssetsError as exc:
            _add_error("RELEASE_ASSETS_INVALID", str(exc), field_name="release_assets")

    # 扫描附件目录（使用精确大小写文件名映射，兼容 Windows/macOS 大小写不敏感文件系统）
    dir_entries: dict[str, Path] = {}
    if not assets_dir.is_dir():
        _add_error("ASSETS_DIR_MISSING", "附件目录不存在或不是目录", field_name="assets_dir")
    else:
        for child in assets_dir.iterdir():
            dir_entries[child.name] = child

    # 检查是否有未声明的多余 ZIP 附件（仅告警，不静默忽略）
    declared_names = {item["file"] for item in declared_artifacts}
    extra_zips = sorted(
        name for name, p in dir_entries.items()
        if name.lower().endswith(".zip") and name not in declared_names and p.is_file()
    )
    if extra_zips:
        warnings.append(f"附件目录中存在未在 release-assets.json 声明的 ZIP 文件: {', '.join(extra_zips)}")

    artifact_reports: list[dict[str, Any]] = []
    passed_artifacts_for_overlap: list[dict[str, Any]] = []
    canonical_manifest: dict[str, Any] | None = None
    selected_icon_info: dict[str, Any] = {
        "present": False,
        "eligible": False,
        "source_path": "",
        "ext": "",
        "sha256": "",
        "size_bytes": 0,
        "width": 0,
        "height": 0,
        "target_path": "",
        "reason": "未声明包内图标",
    }
    extracted_icon_bytes: bytes | None = None
    seen_eligible_icon_sha: str | None = None

    identities = context.asset_identities or {}
    if context.require_asset_identities and not identities:
        _add_error("ASSET_IDENTITIES_MISSING", "已启用附件身份校验，但未提供附件身份清单", field_name="asset_identities")

    for decl in declared_artifacts:
        fname = decl["file"]
        art_os = decl["os"]
        art_arch = decl["arch"]
        art_min = decl["min_nas_version"]
        art_max = decl["max_nas_version"]

        art_errors: list[VerificationErrorItem] = []
        art_warnings: list[str] = []

        def _art_err(code: str, msg: str, field_name: str = "") -> None:
            item = VerificationErrorItem(code=code, message=msg, artifact=fname, field=field_name)
            art_errors.append(item)
            errors.append(item)

        identity = identities.get(fname)
        asset_id: str | int = ""
        download_url = ""
        if identities or context.require_asset_identities:
            if identity is None:
                _art_err("ASSET_IDENTITY_MISSING", f"附件 {fname!r} 未出现在 GitHub Release 附件身份清单中", "asset_id")
            else:
                asset_id = identity.get("asset_id", "")
                download_url = identity.get("download_url", "")
                if download_url:
                    try:
                        download_url = validate_download_url(
                            download_url, require_https=context.require_https_download_url
                        )
                    except ArtifactValidationError as exc:
                        _art_err("INVALID_DOWNLOAD_URL", str(exc), "download_url")

        file_path = dir_entries.get(fname)
        file_size = 0
        sha256 = ""
        package_root = ""
        entry_count = 0
        uncompressed_bytes = 0
        command_exact_match: bool | None = None
        command_has_unix_exec_bit: bool | None = None
        manifest: dict[str, Any] | None = None

        if file_path is None:
            _art_err("ARTIFACT_FILE_MISSING", f"附件文件缺失（或文件名大小写不匹配）: {fname}", "file")
        elif file_path.is_symlink() or not file_path.is_file():
            _art_err("ARTIFACT_NOT_REGULAR_FILE", f"附件不是普通文件或为符号链接: {fname}", "file")
        else:
            file_size, sha256 = _hash_file_sha256(file_path)
            try:
                validate_file_size(file_size)
            except ArtifactValidationError as exc:
                _art_err("ARTIFACT_SIZE_INVALID", str(exc), "file_size")

            if identity is not None:
                reported_size = identity.get("reported_size")
                if reported_size is not None and reported_size != file_size:
                    _art_err(
                        "ASSET_SIZE_MISMATCH",
                        f"附件实际大小 ({file_size} 字节) 与 Release 声明大小 ({reported_size} 字节) 不一致",
                        "file_size",
                    )
                expected_sha = identity.get("expected_sha256") or ""
                if expected_sha and expected_sha != sha256:
                    _art_err(
                        "ASSET_SHA256_MISMATCH",
                        f"附件实际 SHA-256 ({sha256}) 与已批准记录 ({expected_sha}) 不一致，疑似同版本换包",
                        "sha256",
                    )

            if file_size <= EXPAND_PACKAGE_MAX_BYTES and file_size > 0:
                try:
                    with file_path.open("rb") as fp:
                        inspection = inspect_expand_zip(fp, target_os=art_os)
                except ManifestValidationError as exc:
                    _art_err("ZIP_OR_MANIFEST_INVALID", str(exc), "zip")
                else:
                    manifest = inspection.manifest
                    package_root = inspection.package_root
                    entry_count = inspection.entry_count
                    uncompressed_bytes = inspection.uncompressed_bytes
                    command_exact_match = inspection.command_exact_match
                    command_has_unix_exec_bit = inspection.command_has_unix_exec_bit
                    art_warnings.extend(inspection.warnings)

                    # 校验包内 manifest.version 遵循官方发布无 v、无 +build 规则
                    try:
                        parse_release_version(manifest["version"])
                    except ValueError as exc:
                        _art_err("MANIFEST_VERSION_INVALID", f"包内 manifest.version 不符合官方发布版本规则: {exc}", "version")

                    # 核对插件 ID、版本、类型、模式、平台组合、兼容区间一致性
                    target_version_for_check = resolved_version or manifest["version"]
                    try:
                        validate_artifact_consistency(
                            expand_id=plugin_id or manifest["id"],
                            expand_type=expected_type,
                            version=target_version_for_check,
                            mode=expected_mode,
                            schema_version=1,
                            art_os=art_os,
                            art_arch=art_arch,
                            art_min_nas=art_min,
                            art_max_nas=art_max,
                            download_url=download_url,
                            sha256=sha256,
                            file_size=file_size,
                            manifest=manifest,
                            require_download_url=False,
                            require_https=context.require_https_download_url,
                        )
                    except ArtifactValidationError as exc:
                        _art_err("ARTIFACT_CONSISTENCY_FAILED", str(exc), "compatibility")

                    # 跨平台附件之间核心身份元数据一致性核对
                    if canonical_manifest is None:
                        canonical_manifest = manifest
                    else:
                        for key in ("id", "type", "version", "mode", "schema_version", "protocol_version", "name"):
                            if manifest.get(key) != canonical_manifest.get(key):
                                _art_err(
                                    "CROSS_ARTIFACT_METADATA_MISMATCH",
                                    f"同版本不同平台附件的 manifest.{key} 不一致 ({manifest.get(key)!r} != {canonical_manifest.get(key)!r})",
                                    key,
                                )

                    # 校验并评估官方目录 PNG 静态图标资格
                    icon_rel = manifest.get("icon") or ""
                    if inspection.icon_payload is not None:
                        icon_name, icon_bytes = inspection.icon_payload
                        try:
                            png_info = validate_registry_png_icon(icon_name, icon_bytes)
                        except IconValidationError as exc:
                            if not selected_icon_info["eligible"]:
                                selected_icon_info = {
                                    "present": True,
                                    "eligible": False,
                                    "source_path": icon_rel,
                                    "ext": Path(icon_name).suffix.lower().lstrip("."),
                                    "sha256": hashlib.sha256(icon_bytes).hexdigest(),
                                    "size_bytes": len(icon_bytes),
                                    "width": 0,
                                    "height": 0,
                                    "target_path": "",
                                    "reason": str(exc),
                                }
                            art_warnings.append(f"包内图标不满足官方目录静态 PNG 规范（面板与未安装商店将使用占位图）: {exc}")
                        else:
                            if seen_eligible_icon_sha is None:
                                seen_eligible_icon_sha = png_info["sha256"]
                                extracted_icon_bytes = png_info["data"]
                                selected_icon_info = {
                                    "present": True,
                                    "eligible": True,
                                    "source_path": icon_rel,
                                    "ext": "png",
                                    "sha256": png_info["sha256"],
                                    "size_bytes": png_info["size_bytes"],
                                    "width": png_info["width"],
                                    "height": png_info["height"],
                                    "target_path": f"icons/{plugin_id or manifest['id']}/{png_info['sha256']}.png",
                                    "reason": "",
                                }
                            elif seen_eligible_icon_sha != png_info["sha256"]:
                                _art_err(
                                    "INCONSISTENT_RELEASE_ICON",
                                    f"同版本不同平台附件包含不一致的 PNG 图标 ({png_info['sha256']} != {seen_eligible_icon_sha})",
                                    "icon",
                                )

        art_ok = len(art_errors) == 0
        art_record: dict[str, Any] = {
            "file": fname,
            "os": art_os,
            "arch": art_arch,
            "min_nas_version": art_min,
            "max_nas_version": art_max,
            "file_size": file_size,
            "sha256": sha256,
            "asset_id": asset_id,
            "download_url": download_url,
            "package_root": package_root,
            "entry_count": entry_count,
            "uncompressed_bytes": uncompressed_bytes,
            "command_exact_match": command_exact_match,
            "command_has_unix_exec_bit": command_has_unix_exec_bit,
            "ok": art_ok,
            "errors": [e.to_dict() for e in art_errors],
            "warnings": art_warnings,
        }
        artifact_reports.append(art_record)
        if art_ok:
            passed_artifacts_for_overlap.append(art_record)

    # 校验同版本同平台宿主闭区间交叠（即使个别其他附件失败，也对声明列表执行全量交叠检查以一次性暴露问题）
    if declared_artifacts:
        try:
            validate_artifacts_no_overlap(declared_artifacts)
        except ArtifactValidationError as exc:
            _add_error("ARTIFACT_RANGE_OVERLAP", str(exc), field_name="artifacts")

    overall_ok = len(errors) == 0 and len(artifact_reports) > 0

    # 仅在整体验包通过且指定输出目录时提取合规 PNG 静态图标
    extracted_icon_rel = ""
    if overall_ok and context.extract_icons_dir is not None and extracted_icon_bytes is not None and selected_icon_info["eligible"]:
        target_rel = Path(selected_icon_info["target_path"])
        # target_path 形如 icons/<plugin_id>/<sha256>.png；输出到 extract_icons_dir/<plugin_id>/<sha256>.png
        sub_rel = Path(*target_rel.parts[1:]) if target_rel.parts and target_rel.parts[0] == "icons" else target_rel
        dst = context.extract_icons_dir / sub_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(extracted_icon_bytes)
        extracted_icon_rel = sub_rel.as_posix()

    manifest_meta = canonical_manifest or {}
    report: dict[str, Any] = {
        "schema_version": VERIFICATION_REPORT_SCHEMA_VERSION,
        "rule_version": INSPECTION_RULE_VERSION,
        "ok": overall_ok,
        "checked_at": checked_at,
        "plugin_id": plugin_id or manifest_meta.get("id", ""),
        "version": resolved_version or manifest_meta.get("version", ""),
        "tag": context.tag,
        "channel": channel,
        "prerelease": prerelease,
        "type": manifest_meta.get("type", expected_type),
        "mode": manifest_meta.get("mode", expected_mode),
        "name": manifest_meta.get("name", ""),
        "description": manifest_meta.get("description", ""),
        "author": manifest_meta.get("author", ""),
        "homepage": manifest_meta.get("homepage", ""),
        "protocol_version": manifest_meta.get("protocol_version", ""),
        "release": {
            "repo": context.repo,
            "commit_sha": context.commit_sha,
            "release_id": context.release_id,
            "release_url": context.release_url,
            "approval_pr_url": context.approval_pr_url,
            "actions_run_url": context.actions_run_url,
            "tag": context.tag,
        },
        "icon": {
            **selected_icon_info,
            **({"extracted_rel_path": extracted_icon_rel} if extracted_icon_rel else {}),
        },
        "artifacts": artifact_reports,
        "errors": [e.to_dict() for e in errors],
        "warnings": warnings,
    }
    return report


def sanitize_public_verification_report(report: dict[str, Any]) -> dict[str, Any]:
    """裁剪验包报告为可发布到 GitHub Pages 的公开只读结果（不含任何本地路径或私有审核日志）。"""
    icon = report.get("icon") or {}
    release = report.get("release") or {}
    public_artifacts: list[dict[str, Any]] = []
    for art in report.get("artifacts") or []:
        if not isinstance(art, dict):
            continue
        public_artifacts.append(
            {
                "file": str(art.get("file") or ""),
                "os": str(art.get("os") or ""),
                "arch": str(art.get("arch") or ""),
                "min_nas_version": str(art.get("min_nas_version") or ""),
                "max_nas_version": str(art.get("max_nas_version") or ""),
                "file_size": int(art.get("file_size") or 0),
                "sha256": str(art.get("sha256") or ""),
                "asset_id": art.get("asset_id", ""),
                "download_url": str(art.get("download_url") or ""),
                "package_root": str(art.get("package_root") or ""),
                "entry_count": int(art.get("entry_count") or 0),
                "uncompressed_bytes": int(art.get("uncompressed_bytes") or 0),
                "command_exact_match": art.get("command_exact_match"),
                "command_has_unix_exec_bit": art.get("command_has_unix_exec_bit"),
                "ok": bool(art.get("ok")),
                "warning_count": len(art.get("warnings") or []),
                "error_count": len(art.get("errors") or []),
            }
        )

    return {
        "schema_version": int(report.get("schema_version") or VERIFICATION_REPORT_SCHEMA_VERSION),
        "rule_version": str(report.get("rule_version") or INSPECTION_RULE_VERSION),
        "ok": bool(report.get("ok")),
        "checked_at": str(report.get("checked_at") or ""),
        "plugin_id": str(report.get("plugin_id") or ""),
        "version": str(report.get("version") or ""),
        "tag": str(report.get("tag") or ""),
        "channel": str(report.get("channel") or "stable"),
        "prerelease": bool(report.get("prerelease")),
        "type": str(report.get("type") or ""),
        "mode": str(report.get("mode") or ""),
        "name": str(report.get("name") or ""),
        "protocol_version": str(report.get("protocol_version") or ""),
        "release": {
            "repo": str(release.get("repo") or ""),
            "commit_sha": str(release.get("commit_sha") or ""),
            "release_id": release.get("release_id", ""),
            "release_url": str(release.get("release_url") or ""),
            "approval_pr_url": str(release.get("approval_pr_url") or ""),
            "actions_run_url": str(release.get("actions_run_url") or ""),
            "tag": str(release.get("tag") or ""),
        },
        "icon": {
            "present": bool(icon.get("present")),
            "eligible": bool(icon.get("eligible")),
            "ext": str(icon.get("ext") or ""),
            "sha256": str(icon.get("sha256") or ""),
            "size_bytes": int(icon.get("size_bytes") or 0),
            "width": int(icon.get("width") or 0),
            "height": int(icon.get("height") or 0),
            "target_path": str(icon.get("target_path") or ""),
        },
        "artifacts": public_artifacts,
        "error_count": len(report.get("errors") or []),
        "warning_count": len(report.get("warnings") or []),
        "warnings": [str(w) for w in (report.get("warnings") or [])],
    }
