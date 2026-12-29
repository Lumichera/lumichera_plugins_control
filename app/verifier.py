"""GitHub Actions 独立验包核心（无 SQLite、无登录、无旧后台密钥依赖，纯静态校验）。

职责：
1. 读取并校验 ``release-assets.json`` (schema_version=1) 及对应目录中的 Lumichera ZIP 附件；
2. 核对插件 ID、预期版本 / Git Tag、预发布标记、能力类型、运行模式、仓库、附件身份与实际大小/SHA-256；
3. 复用 ``app.manifest``、``app.artifacts``、``app.semver``、``app.icons`` 执行完整 ZIP 安全、
   Manifest 契约、Unix 可执行权限位、图标安全与官方目录 PNG 规范、平台组合及同平台宿主闭区间防交叠校验；
4. 输出机器可读的结构化 JSON 报告及按白名单校验的可公开摘要；不执行包内 ``check_args`` 或任何可执行文件。
"""

from __future__ import annotations

import hashlib
import re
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
    validate_github_release_download_url,
    validate_github_repo,
    validate_service_version_bounds,
    validate_sha256,
)
from app.config import (
    EXPAND_MODES,
    EXPAND_PACKAGE_MAX_BYTES,
    EXPAND_TYPE_MODES,
    INSPECTION_RULE_VERSION,
    JS_MAX_SAFE_INTEGER,
    PUBLISHABLE_EXPAND_TYPES,
    RELEASE_ASSETS_SCHEMA_VERSION,
    VERIFICATION_REPORT_SCHEMA_VERSION,
)
from app.icons import IconValidationError, validate_registry_png_icon
from app.ids import ITEM_ID_HINT, is_valid_item_id
from app.json_utils import strict_json_loads
from app.manifest import (
    ManifestValidationError,
    inspect_expand_zip,
    normalize_transport,
)
from app.semver import parse_release_tag, parse_release_version

_HASH_CHUNK_SIZE = 1024 * 1024
_SHA1_LOWER_RE = re.compile(r"^[0-9a-f]{40}$")
PUBLIC_VERIFICATION_FORMAT = "lumichera-verification-public/1"


class ReleaseAssetsError(ValueError):
    """release-assets.json、附件身份清单或公开验包摘要格式无效。"""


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


def parse_release_assets(raw: Any) -> list[dict[str, str]]:
    """解析并校验 GitHub Release 附带的 ``release-assets.json`` (V1)。

    按开发规范 §5.2：
    - 必填 schema_version=1 与非空 artifacts 数组；
    - 每条记录校验 file、os、arch 及可选字符串边界 min_service_version/max_service_version；
    - 显式忽略未知字段（包括历史遗留字段名）。
    """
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

        clean_min, clean_max = validate_service_version_bounds(
            entry,
            field_prefix=f"artifacts[{idx}] ({filename})",
            require_keys=False,
            allow_null=False,
            strict_release_semver=True,
            error_cls=ReleaseAssetsError,
        )

        normalized.append(
            {
                "file": filename,
                "os": norm_os,
                "arch": norm_arch,
                "min_service_version": clean_min,
                "max_service_version": clean_max,
            }
        )
    return normalized


def parse_asset_identities(raw: Any) -> dict[str, dict[str, Any]]:
    """解析 CI 提供的 GitHub Release 附件身份清单。

    支持两种文档定义的输入结构：
    1. GitHub Release API ``assets`` 数组或含 ``assets`` 数组的 Release 对象
       （元素含 ``name``、``id``、``size``、``browser_download_url``，可选 ``expected_sha256``）；
    2. 按文件名映射的字典 ``{"pkg.zip": {"asset_id": ..., "download_url": ..., "size": ...}}``
       （同样接受 GitHub API 字段名 ``id``、``browser_download_url``）。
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
            name = item.get("name")
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ReleaseAssetsError(f"asset_identities[{idx}] 缺少有效文件名 (name)")
            if name in result:
                raise ReleaseAssetsError(f"asset_identities 包含重复附件名: {name!r}")
            result[name] = _normalize_identity_entry(name, item)
        return result

    if isinstance(raw, dict):
        for name, item in raw.items():
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ReleaseAssetsError("asset_identities 的键必须是非空文件名")
            if not isinstance(item, dict):
                raise ReleaseAssetsError(f"asset_identities[{name!r}] 必须是对象")
            result[name] = _normalize_identity_entry(name, item)
        return result

    raise ReleaseAssetsError("asset_identities 必须是对象或数组")


def _normalize_identity_entry(name: str, item: dict[str, Any]) -> dict[str, Any]:
    asset_id: int | None = None
    has_asset_id = "asset_id" in item or "id" in item
    if has_asset_id:
        raw_id = item["asset_id"] if "asset_id" in item else item["id"]
        if "asset_id" in item and "id" in item and item["asset_id"] != item["id"]:
            raise ReleaseAssetsError(f"附件 {name!r} 的 asset_id 与 id 冲突")
        if raw_id is not None:
            if not _is_strict_int(raw_id) or raw_id <= 0:
                raise ReleaseAssetsError(f"附件 {name!r} 的 asset_id/id 必须是正整数")
            asset_id = int(raw_id)

    download_url = ""
    has_dl = "download_url" in item or "browser_download_url" in item
    if has_dl:
        raw_dl = item["download_url"] if "download_url" in item else item["browser_download_url"]
        if (
            "download_url" in item
            and "browser_download_url" in item
            and item["download_url"] != item["browser_download_url"]
        ):
            raise ReleaseAssetsError(f"附件 {name!r} 的 download_url 与 browser_download_url 冲突")
        if raw_dl is not None:
            if not isinstance(raw_dl, str):
                raise ReleaseAssetsError(f"附件 {name!r} 的 download_url 必须是字符串")
            download_url = raw_dl.strip()

    reported_size: int | None = None
    if "size" in item and item["size"] is not None:
        raw_size = item["size"]
        if not _is_strict_int(raw_size) or raw_size <= 0:
            raise ReleaseAssetsError(f"附件 {name!r} 的 size 必须是正整数")
        reported_size = int(raw_size)

    expected_sha256 = ""
    if "expected_sha256" in item and item["expected_sha256"] is not None:
        raw_sha = item["expected_sha256"]
        if not isinstance(raw_sha, str):
            raise ReleaseAssetsError(f"附件 {name!r} 的 expected_sha256 必须是字符串")
        if raw_sha.strip():
            try:
                expected_sha256 = validate_sha256(raw_sha)
            except ArtifactValidationError as exc:
                raise ReleaseAssetsError(f"附件 {name!r} 的预期 SHA-256 无效: {exc}") from exc

    return {
        "name": name,
        "asset_id": asset_id,
        "download_url": download_url,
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
    if expected_type in EXPAND_TYPE_MODES and expected_mode in EXPAND_MODES:
        required_mode = EXPAND_TYPE_MODES[expected_type]
        if expected_mode != required_mode:
            _add_error(
                "EXPECTED_TYPE_MODE_MISMATCH",
                f"能力类型 {expected_type} 只允许 {required_mode} 模式（收到 {expected_mode}）",
                field_name="expected_mode",
            )

    valid_repo = ""
    raw_repo = context.repo or ""
    if raw_repo:
        try:
            valid_repo = validate_github_repo(raw_repo)
        except ArtifactValidationError as exc:
            _add_error("INVALID_REPO", str(exc), field_name="repo")
    elif context.require_asset_identities:
        _add_error("MISSING_REPO", "已启用附件身份校验，必须提供有效的 --repo (owner/repo)", field_name="repo")

    valid_commit_sha = ""
    if context.commit_sha:
        if not isinstance(context.commit_sha, str) or not _SHA1_LOWER_RE.fullmatch(context.commit_sha):
            _add_error(
                "INVALID_COMMIT_SHA",
                f"commit_sha 必须是 40 位小写十六进制 SHA-1: {context.commit_sha!r}",
                field_name="commit_sha",
            )
        else:
            valid_commit_sha = context.commit_sha

    valid_release_id: int | str = ""
    if context.release_id != "" and context.release_id is not None:
        try:
            valid_release_id = _optional_asset_or_release_id(context.release_id, "release_id")
        except ReleaseAssetsError as exc:
            _add_error("INVALID_RELEASE_ID", str(exc), field_name="release_id")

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
            raw_assets = strict_json_loads(release_assets_path.read_text(encoding="utf-8-sig"))
            declared_artifacts = parse_release_assets(raw_assets)
        except ReleaseAssetsError as exc:
            _add_error("RELEASE_ASSETS_INVALID", str(exc), field_name="release_assets")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            _add_error("RELEASE_ASSETS_PARSE_ERROR", f"读取或解析 release-assets.json 失败: {exc}", field_name="release_assets")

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
        art_min = decl["min_service_version"]
        art_max = decl["max_service_version"]

        art_errors: list[VerificationErrorItem] = []
        art_warnings: list[str] = []

        def _art_err(code: str, msg: str, field_name: str = "") -> None:
            item = VerificationErrorItem(code=code, message=msg, artifact=fname, field=field_name)
            art_errors.append(item)
            errors.append(item)

        identity = identities.get(fname)
        asset_id: int | str = ""
        download_url = ""
        if identities or context.require_asset_identities:
            if identity is None:
                _art_err("ASSET_IDENTITY_MISSING", f"附件 {fname!r} 未出现在 GitHub Release 附件身份清单中", "asset_id")
            else:
                raw_asset_id = identity.get("asset_id")
                if raw_asset_id is None:
                    if context.require_asset_identities:
                        _art_err("ASSET_ID_MISSING", f"附件 {fname!r} 缺少有效的 GitHub Asset ID", "asset_id")
                else:
                    asset_id = int(raw_asset_id)

                reported_size = identity.get("reported_size")
                if reported_size is None and context.require_asset_identities:
                    _art_err("ASSET_SIZE_MISSING", f"附件 {fname!r} 缺少 GitHub Release 附件大小 (size)", "size")

                download_url = identity.get("download_url", "")
                if not download_url:
                    if context.require_asset_identities:
                        _art_err(
                            "ASSET_DOWNLOAD_URL_MISSING",
                            f"附件 {fname!r} 缺少 GitHub Release 下载地址 (download_url)",
                            "download_url",
                        )
                else:
                    try:
                        if valid_repo and resolved_version:
                            download_url = validate_github_release_download_url(
                                download_url,
                                repo=valid_repo,
                                version=resolved_version,
                                filename=fname,
                            )
                        else:
                            download_url = validate_download_url(download_url)
                    except ArtifactValidationError as exc:
                        err_code = "DOWNLOAD_URL_MISMATCH" if (valid_repo and resolved_version) else "INVALID_DOWNLOAD_URL"
                        _art_err(err_code, str(exc), "download_url")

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
                    if package_root:
                        art_warnings.append(
                            f"manifest.json 位于单层顶层目录 '{package_root}/'；官方 Registry 自动发现要求 ZIP 根目录布局，建议将 manifest.json 移至 ZIP 根目录"
                        )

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
                            art_min_service=art_min,
                            art_max_service=art_max,
                            download_url=download_url,
                            sha256=sha256,
                            file_size=file_size,
                            manifest=manifest,
                        )
                    except ArtifactValidationError as exc:
                        _art_err("ARTIFACT_CONSISTENCY_FAILED", str(exc), "compatibility")

                    # 跨平台附件之间核心身份元数据一致性核对
                    if canonical_manifest is None:
                        canonical_manifest = manifest
                    else:
                        for key in (
                            "id",
                            "type",
                            "version",
                            "mode",
                            "schema_version",
                            "protocol_version",
                            "name",
                            "storage_type",
                            "storage_protocol_version",
                            "media_protocol_version",
                            "transport",
                        ):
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
            "min_service_version": art_min,
            "max_service_version": art_max,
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
        **(
            {"storage_type": manifest_meta["storage_type"]}
            if manifest_meta.get("storage_type")
            else {}
        ),
        **(
            {"storage_protocol_version": manifest_meta["storage_protocol_version"]}
            if manifest_meta.get("storage_protocol_version")
            else {}
        ),
        **(
            {"media_protocol_version": manifest_meta["media_protocol_version"]}
            if manifest_meta.get("media_protocol_version")
            else {}
        ),
        **(
            {"transport": dict(manifest_meta["transport"])}
            if manifest_meta.get("transport")
            else {}
        ),
        "release": {
            "repo": valid_repo or context.repo,
            "commit_sha": valid_commit_sha,
            "release_id": valid_release_id,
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


def _require_non_neg_int(raw: Any, field_name: str) -> int:
    if not _is_strict_int(raw) or raw < 0:
        raise ReleaseAssetsError(f"{field_name} 必须是 >= 0 的整数")
    return int(raw)


def _require_safe_count(raw: Any, field_name: str) -> int:
    if not _is_strict_int(raw) or not 0 <= raw <= JS_MAX_SAFE_INTEGER:
        raise ReleaseAssetsError(f"{field_name} 必须是 0 至 {JS_MAX_SAFE_INTEGER} 的整数")
    return int(raw)


def _optional_bool_or_none(raw: Any, field_name: str) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    raise ReleaseAssetsError(f"{field_name} 必须是布尔值或 null")


def _optional_str_field(raw: dict[str, Any], key: str, prefix: str = "") -> str:
    val = raw.get(key)
    if val is None:
        return ""
    if not isinstance(val, str):
        full = f"{prefix}.{key}" if prefix else key
        raise ReleaseAssetsError(f"{full} 必须是字符串")
    return val


def _optional_asset_or_release_id(raw: Any, field_name: str) -> int | str:
    if raw is None or raw == "":
        return ""
    if _is_strict_int(raw) and raw > 0:
        return int(raw)
    if isinstance(raw, str) and raw.strip().isdigit() and int(raw.strip()) > 0:
        return int(raw.strip())
    raise ReleaseAssetsError(f"{field_name} 必须是正整数或空值")


def _build_public_verification_output(raw: dict[str, Any], *, from_public_summary: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ReleaseAssetsError("验包报告必须是 JSON 对象")

    schema_version = raw.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != VERIFICATION_REPORT_SCHEMA_VERSION:
        raise ReleaseAssetsError(
            f"验包报告 schema_version 必须为整数 {VERIFICATION_REPORT_SCHEMA_VERSION}"
        )

    if not isinstance(raw.get("ok"), bool):
        raise ReleaseAssetsError("验包报告 ok 必须是布尔值")

    icon_raw = raw.get("icon")
    if icon_raw is None:
        icon_raw = {}
    if not isinstance(icon_raw, dict):
        raise ReleaseAssetsError("验包报告 icon 必须是对象")

    release_raw = raw.get("release")
    if release_raw is None:
        release_raw = {}
    if not isinstance(release_raw, dict):
        raise ReleaseAssetsError("验包报告 release 必须是对象")

    artifacts_raw = raw.get("artifacts")
    if artifacts_raw is None:
        artifacts_raw = []
    if not isinstance(artifacts_raw, list):
        raise ReleaseAssetsError("验包报告 artifacts 必须是数组")

    public_artifacts: list[dict[str, Any]] = []
    for idx, art in enumerate(artifacts_raw):
        if not isinstance(art, dict):
            raise ReleaseAssetsError(f"artifacts[{idx}] 必须是对象")
        if not isinstance(art.get("ok"), bool):
            raise ReleaseAssetsError(f"artifacts[{idx}].ok 必须是布尔值")

        min_ver, max_ver = validate_service_version_bounds(
            art,
            field_prefix=f"artifacts[{idx}]",
            require_keys=True,
            allow_null=False,
            strict_release_semver=True,
            error_cls=ReleaseAssetsError,
        )

        if from_public_summary:
            if "errors" in art:
                raise ReleaseAssetsError(f"公开校验摘要 artifacts[{idx}] 不得包含受限 errors 明细")
            art_error_count = _require_non_neg_int(art.get("error_count", 0), f"artifacts[{idx}].error_count")
            art_warning_count = _require_non_neg_int(art.get("warning_count", 0), f"artifacts[{idx}].warning_count")
        else:
            raw_art_errors = art.get("errors", [])
            raw_art_warnings = art.get("warnings", [])
            if not isinstance(raw_art_errors, list):
                raise ReleaseAssetsError(f"artifacts[{idx}].errors 必须是数组")
            if not isinstance(raw_art_warnings, list):
                raise ReleaseAssetsError(f"artifacts[{idx}].warnings 必须是数组")
            art_error_count = len(raw_art_errors)
            art_warning_count = len(raw_art_warnings)

        public_artifacts.append(
            {
                "file": _optional_str_field(art, "file", f"artifacts[{idx}]"),
                "os": _optional_str_field(art, "os", f"artifacts[{idx}]"),
                "arch": _optional_str_field(art, "arch", f"artifacts[{idx}]"),
                "min_service_version": min_ver,
                "max_service_version": max_ver,
                "file_size": _require_non_neg_int(art.get("file_size", 0), f"artifacts[{idx}].file_size"),
                "sha256": _optional_str_field(art, "sha256", f"artifacts[{idx}]").lower(),
                "asset_id": _optional_asset_or_release_id(art.get("asset_id", ""), f"artifacts[{idx}].asset_id"),
                "download_url": _optional_str_field(art, "download_url", f"artifacts[{idx}]"),
                "package_root": _optional_str_field(art, "package_root", f"artifacts[{idx}]"),
                "entry_count": _require_non_neg_int(art.get("entry_count", 0), f"artifacts[{idx}].entry_count"),
                "uncompressed_bytes": _require_non_neg_int(
                    art.get("uncompressed_bytes", 0), f"artifacts[{idx}].uncompressed_bytes"
                ),
                "command_exact_match": _optional_bool_or_none(
                    art.get("command_exact_match"), f"artifacts[{idx}].command_exact_match"
                ),
                "command_has_unix_exec_bit": _optional_bool_or_none(
                    art.get("command_has_unix_exec_bit"), f"artifacts[{idx}].command_has_unix_exec_bit"
                ),
                "ok": bool(art["ok"]),
                "warning_count": art_warning_count,
                "error_count": art_error_count,
            }
        )

    if from_public_summary:
        error_count = _require_safe_count(raw.get("error_count"), "error_count")
        warning_count = _require_safe_count(raw.get("warning_count"), "warning_count")
    else:
        raw_errors = raw.get("errors")
        raw_warnings = raw.get("warnings")
        if not isinstance(raw_errors, list) or not isinstance(raw_warnings, list):
            raise ReleaseAssetsError("完整验包报告 errors 和 warnings 必须是数组")
        error_count = len(raw_errors)
        warning_count = len(raw_warnings)

    output: dict[str, Any] = {
        "format": PUBLIC_VERIFICATION_FORMAT,
        "schema_version": VERIFICATION_REPORT_SCHEMA_VERSION,
        "rule_version": _optional_str_field(raw, "rule_version") or INSPECTION_RULE_VERSION,
        "ok": bool(raw["ok"]),
        "checked_at": _optional_str_field(raw, "checked_at"),
        "plugin_id": _optional_str_field(raw, "plugin_id"),
        "version": _optional_str_field(raw, "version"),
        "tag": _optional_str_field(raw, "tag"),
        "channel": _optional_str_field(raw, "channel") or "stable",
        "prerelease": bool(raw.get("prerelease", False)),
        "type": _optional_str_field(raw, "type"),
        "mode": _optional_str_field(raw, "mode"),
        "name": _optional_str_field(raw, "name"),
        "protocol_version": _optional_str_field(raw, "protocol_version"),
        "release": {
            "repo": _optional_str_field(release_raw, "repo", "release"),
            "commit_sha": _optional_str_field(release_raw, "commit_sha", "release"),
            "release_id": _optional_asset_or_release_id(release_raw.get("release_id", ""), "release.release_id"),
            "release_url": _optional_str_field(release_raw, "release_url", "release"),
            "approval_pr_url": _optional_str_field(release_raw, "approval_pr_url", "release"),
            "actions_run_url": _optional_str_field(release_raw, "actions_run_url", "release"),
            "tag": _optional_str_field(release_raw, "tag", "release"),
        },
        "icon": {
            "present": bool(icon_raw.get("present", False)),
            "eligible": bool(icon_raw.get("eligible", False)),
            "ext": _optional_str_field(icon_raw, "ext", "icon"),
            "sha256": _optional_str_field(icon_raw, "sha256", "icon").lower(),
            "size_bytes": _require_non_neg_int(icon_raw.get("size_bytes", 0), "icon.size_bytes"),
            "width": _require_non_neg_int(icon_raw.get("width", 0), "icon.width"),
            "height": _require_non_neg_int(icon_raw.get("height", 0), "icon.height"),
            "target_path": _optional_str_field(icon_raw, "target_path", "icon"),
        },
        "artifacts": public_artifacts,
        "error_count": error_count,
        "warning_count": warning_count,
    }
    for key in ("storage_type", "storage_protocol_version", "media_protocol_version"):
        val = raw.get(key)
        if val is None or val == "":
            continue
        if not isinstance(val, str):
            raise ReleaseAssetsError(f"验包报告 {key} 必须是字符串")
        output[key] = val
    raw_transport = raw.get("transport")
    if raw_transport is not None:
        try:
            output["transport"] = normalize_transport(raw_transport)
        except ManifestValidationError as exc:
            raise ReleaseAssetsError(f"验包报告 transport 无效: {exc}") from exc
    return output


def validate_public_verification_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """按白名单校验已有的公开校验摘要，保留既有错误与告警计数并舍弃未声明字段。"""
    if not isinstance(summary, dict) or summary.get("format") != PUBLIC_VERIFICATION_FORMAT:
        raise ReleaseAssetsError(f"公开校验摘要 format 必须为 {PUBLIC_VERIFICATION_FORMAT!r}")
    if "errors" in summary:
        raise ReleaseAssetsError("公开校验摘要不得包含受限 errors 明细")
    return _build_public_verification_output(summary, from_public_summary=True)


def sanitize_public_verification_report(report: dict[str, Any]) -> dict[str, Any]:
    """裁剪完整验包报告为可公开摘要（不含本地路径或受限审核详情）。"""
    return _build_public_verification_output(report, from_public_summary=False)
