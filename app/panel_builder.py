"""静态只读面板产物生成器（随官方 Registry GitHub Pages 一起发布）。

职责：
1. 读取并严格校验同一次发布的两个签名逻辑目标 ``catalog.json`` 与 ``revocations.json``，
   原样保留两份目标的原始字节与 SHA-512 摘要，绝不改写或重序列化签名目标；
2. 校验并关联同批次公开验包摘要（拒绝同键冲突报告，
   仅保留与已签名制品身份匹配的报告）；
3. 核对并复制由同批次目标或已关联公开元数据引用、且通过 PNG 尺寸与 SHA-256 校验的静态图标，
   其余插件在面板独立元数据中标记占位图回退；
4. 全部校验通过后再写入可部署到 GitHub Pages 的纯静态站点，并在 ``panel-config.json``
   中记录同批次所有数据文件摘要供浏览器核对。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.artifacts import (
    ArtifactValidationError,
    validate_artifact_platform,
    validate_artifacts_no_overlap,
    validate_file_size,
    validate_github_release_download_url,
    validate_github_repo,
    validate_service_version_bounds,
)
from app.config import (
    CATALOG_TARGET_FORMAT,
    EXPAND_MODES,
    EXPAND_TYPE_MODES,
    GRPC_MANAGED_EXPAND_TYPES,
    JS_MAX_SAFE_INTEGER,
    MEDIA_MIN_SERVICE_VERSION,
    MEDIA_PROTOCOL_VERSION,
    PUBLISHABLE_EXPAND_TYPES,
    REVOCATIONS_TARGET_FORMAT,
    REVOCATION_SCOPES,
    SIGNED_TARGET_SCHEMA_VERSION,
    STORAGE_MIN_SERVICE_VERSION,
    STORAGE_PROTOCOL_VERSION,
)
from app.icons import IconValidationError, validate_registry_png_icon
from app.ids import ITEM_ID_HINT, is_valid_item_id
from app.json_utils import strict_json_loads
from app.manifest import (
    ManifestValidationError,
    normalize_storage_type,
    normalize_transport,
)
from app.semver import (
    compare_semver,
    parse_release_version,
    parse_semver,
    parse_version_range_expr,
    version_sort_key,
)
from app.verifier import (
    ReleaseAssetsError,
    validate_public_verification_summary,
)

PANEL_ASSETS_DIR = Path(__file__).resolve().parent / "panel_assets"

EXPECTED_PANEL_CONFIG_URLS = {
    "catalog_url": "./data/catalog.json",
    "revocations_url": "./data/revocations.json",
    "verifications_url": "./data/verifications.json",
    "panel_meta_url": "./data/panel-meta.json",
    "icons_base_url": "./",
}

_SHA1_LOWER_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_LOWER_RE = re.compile(r"^[0-9a-f]{64}$")

# 精确指纹豁免：仅历史已签名目录中已批准的 example-plugin@1.0.0（FaceDetect + managed）。
# 只放宽类型↔模式配对；Storage + external 永远不得借此通过。
_LEGACY_CATALOG_EXEMPTIONS = (
    {
        "plugin_id": "example-plugin",
        "repo": "Lumichera/example-plugin",
        "type": "FaceDetect",
        "version": "1.0.0",
        "mode": "managed",
        "commit_sha": "d1492f6a904c73ea43d61b25b9bef8866b3ba053",
        "release_id": 464333270,
        "artifacts": (
            (
                815977922,
                1762,
                "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653",
            ),
        ),
    },
)


def _is_legacy_catalog_exempt(
    plugin_id: str,
    repo: str,
    plugin_type: str,
    version: str,
    mode: str,
    commit_sha: str,
    release_id: int,
    artifacts: list[dict[str, Any]],
) -> bool:
    if plugin_type in GRPC_MANAGED_EXPAND_TYPES:
        return False
    actual_artifacts = sorted(
        (art.get("asset_id"), art.get("size"), art.get("sha256")) for art in artifacts
    )
    for fp in _LEGACY_CATALOG_EXEMPTIONS:
        expected_artifacts = sorted(fp["artifacts"])
        if (
            plugin_id == fp["plugin_id"]
            and repo == fp["repo"]
            and plugin_type == fp["type"]
            and version == fp["version"]
            and mode == fp["mode"]
            and commit_sha == fp["commit_sha"]
            and release_id == fp["release_id"]
            and actual_artifacts == expected_artifacts
        ):
            return True
    return False


class PanelBuildError(ValueError):
    """构建静态只读面板时输入快照无效或一致性校验失败。"""


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_raw_json(path: Path, label: str) -> tuple[bytes, Any]:
    if not path.is_file():
        raise PanelBuildError(f"未找到 {label}: {path}")
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise PanelBuildError(f"读取 {label} 失败 ({path}): {exc}") from exc
    try:
        parsed = strict_json_loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PanelBuildError(f"解析 {label} 失败 ({path}): {exc}") from exc
    return raw_bytes, parsed


def _validate_flat_zip_filename(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise PanelBuildError(f"{field_name} 必须是非空字符串")
    if raw != raw.strip():
        raise PanelBuildError(f"{field_name} 不能包含首尾空白: {raw!r}")
    if "\x00" in raw or "/" in raw or "\\" in raw or ":" in raw:
        raise PanelBuildError(f"{field_name} 不得包含目录分隔符、盘符或空字符: {raw!r}")
    if raw in {".", ".."} or ".." in raw:
        raise PanelBuildError(f"{field_name} 包含非法路径片段: {raw!r}")
    if not raw.lower().endswith(".zip"):
        raise PanelBuildError(f"{field_name} 必须为 .zip 文件名: {raw!r}")
    return raw


def _safe_http_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    val = raw.strip()
    if not val or any(ch.isspace() for ch in val):
        return ""
    parsed = urlparse(val)
    if parsed.scheme.lower() in {"https", "http"} and parsed.hostname:
        return val
    return ""


def validate_signed_catalog(raw: Any) -> dict[str, Any]:
    """按签名目标契约严格校验 ``catalog.json``（只读校验，不修改输入对象）。"""
    if not isinstance(raw, dict):
        raise PanelBuildError("catalog.json 根节点必须是 JSON 对象")

    if raw.get("format") != CATALOG_TARGET_FORMAT:
        raise PanelBuildError(
            f"catalog.json 的 format 必须为 {CATALOG_TARGET_FORMAT!r}，收到 {raw.get('format')!r}"
        )

    schema_version = raw.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != SIGNED_TARGET_SCHEMA_VERSION:
        raise PanelBuildError(f"catalog.json 的 schema_version 必须为整数 {SIGNED_TARGET_SCHEMA_VERSION}")

    revision = raw.get("revision")
    if not _is_strict_int(revision) or not 1 <= revision <= JS_MAX_SAFE_INTEGER:
        raise PanelBuildError(f"catalog.json 的 revision 必须是 1 至 {JS_MAX_SAFE_INTEGER} 的整数")

    plugins = raw.get("plugins")
    if not isinstance(plugins, list) or not plugins:
        raise PanelBuildError("catalog.json 的 plugins 必须是非空数组")

    seen_plugin_ids: set[str] = set()
    version_count = 0
    artifact_count = 0

    for p_idx, plugin in enumerate(plugins):
        p_prefix = f"catalog.plugins[{p_idx}]"
        if not isinstance(plugin, dict):
            raise PanelBuildError(f"{p_prefix} 必须是 JSON 对象")

        plugin_id = plugin.get("plugin_id")
        if not isinstance(plugin_id, str) or not plugin_id or plugin_id != plugin_id.strip() or not is_valid_item_id(plugin_id):
            raise PanelBuildError(f"{p_prefix}.plugin_id 缺失或无效：{ITEM_ID_HINT}")
        if plugin_id in seen_plugin_ids:
            raise PanelBuildError(f"catalog.json 包含重复的 plugin_id: {plugin_id!r}")
        seen_plugin_ids.add(plugin_id)

        repo = validate_github_repo(plugin.get("repo"), error_cls=PanelBuildError)

        plugin_type = plugin.get("type")
        if not isinstance(plugin_type, str) or plugin_type not in PUBLISHABLE_EXPAND_TYPES:
            raise PanelBuildError(
                f"{p_prefix} ({plugin_id}).type 无效: {plugin_type!r}（仅允许 {', '.join(PUBLISHABLE_EXPAND_TYPES)}）"
            )

        name = plugin.get("name")
        if not isinstance(name, str) or not name.strip():
            raise PanelBuildError(f"{p_prefix} ({plugin_id}).name 必须是非空字符串")

        versions = plugin.get("versions")
        if not isinstance(versions, list):
            raise PanelBuildError(f"{p_prefix} ({plugin_id}).versions 必须是数组")

        seen_versions: set[str] = set()
        for v_idx, ver in enumerate(versions):
            v_prefix = f"{p_prefix} ({plugin_id}).versions[{v_idx}]"
            if not isinstance(ver, dict):
                raise PanelBuildError(f"{v_prefix} 必须是 JSON 对象")

            ver_str = ver.get("version")
            try:
                sv = parse_release_version(ver_str)  # type: ignore[arg-type]
            except ValueError as exc:
                raise PanelBuildError(f"{v_prefix}.version 无效: {exc}") from exc
            if ver_str in seen_versions:
                raise PanelBuildError(f"插件 {plugin_id!r} 包含重复版本: {ver_str!r}")
            seen_versions.add(ver_str)

            expected_channel = "prerelease" if sv.is_prerelease else "stable"
            channel = ver.get("channel")
            if channel != expected_channel:
                raise PanelBuildError(
                    f"{v_prefix} ({ver_str}).channel 无效: 收到 {channel!r}，预期 {expected_channel!r}"
                )

            mode = ver.get("mode")
            if not isinstance(mode, str) or mode not in EXPAND_MODES:
                raise PanelBuildError(
                    f"{v_prefix} ({ver_str}).mode 缺失或无效: {mode!r}（必须为 {' / '.join(EXPAND_MODES)}）"
                )

            is_storage = plugin_type == "Storage"
            is_media = plugin_type == "MediaProcessing"
            if is_storage:
                if mode != "managed":
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).mode 无效: Storage 版本只允许 managed（收到 {mode!r}）"
                    )
                raw_storage_type = ver.get("storage_type")
                try:
                    norm_storage_type = normalize_storage_type(raw_storage_type)
                except ManifestValidationError as exc:
                    raise PanelBuildError(f"{v_prefix} ({ver_str}).storage_type 无效: {exc}") from exc
                if raw_storage_type != norm_storage_type:
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).storage_type 必须为规范化小写类型: {norm_storage_type!r}"
                    )
                raw_spv = ver.get("storage_protocol_version")
                if not isinstance(raw_spv, str) or raw_spv.strip() != STORAGE_PROTOCOL_VERSION:
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).storage_protocol_version 必须为字符串 {STORAGE_PROTOCOL_VERSION!r}"
                    )
                try:
                    normalize_transport(ver.get("transport"))
                except ManifestValidationError as exc:
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).transport 无效: {exc}"
                    ) from exc
            elif is_media:
                if mode != "managed":
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).mode 无效: MediaProcessing 版本只允许 managed（收到 {mode!r}）"
                    )
                for key in ("storage_type", "storage_protocol_version"):
                    if key in ver:
                        raise PanelBuildError(
                            f"{v_prefix} ({ver_str}) 为 MediaProcessing 版本，不得声明 {key}"
                        )
                raw_mpv = ver.get("media_protocol_version")
                if not isinstance(raw_mpv, str) or raw_mpv.strip() != MEDIA_PROTOCOL_VERSION:
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).media_protocol_version 必须为字符串 {MEDIA_PROTOCOL_VERSION!r}"
                    )
                try:
                    normalize_transport(ver.get("transport"))
                except ManifestValidationError as exc:
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}).transport 无效: {exc}"
                    ) from exc
            else:
                for key in ("storage_type", "storage_protocol_version", "transport"):
                    if key in ver:
                        raise PanelBuildError(
                            f"{v_prefix} ({ver_str}) 为非 Storage 版本，不得声明 {key}"
                        )
            if not is_media and "media_protocol_version" in ver:
                raise PanelBuildError(
                    f"{v_prefix} ({ver_str}) 为非 MediaProcessing 版本，不得声明 media_protocol_version"
                )

            commit_sha = ver.get("commit_sha")
            if not isinstance(commit_sha, str) or not _SHA1_LOWER_RE.fullmatch(commit_sha):
                raise PanelBuildError(f"{v_prefix} ({ver_str}).commit_sha 必须是 40 位小写十六进制 SHA-1")

            release_id = ver.get("release_id")
            if not _is_strict_int(release_id) or not 1 <= release_id <= JS_MAX_SAFE_INTEGER:
                raise PanelBuildError(f"{v_prefix} ({ver_str}).release_id 必须是 1 至 {JS_MAX_SAFE_INTEGER} 的整数")

            artifacts = ver.get("artifacts")
            if not isinstance(artifacts, list) or not artifacts:
                raise PanelBuildError(f"{v_prefix} ({ver_str}).artifacts 必须是非空数组")

            seen_files: set[str] = set()
            for a_idx, art in enumerate(artifacts):
                a_prefix = f"{v_prefix} ({ver_str}).artifacts[{a_idx}]"
                if not isinstance(art, dict):
                    raise PanelBuildError(f"{a_prefix} 必须是 JSON 对象")

                asset_id = art.get("asset_id")
                if not _is_strict_int(asset_id) or not 1 <= asset_id <= JS_MAX_SAFE_INTEGER:
                    raise PanelBuildError(f"{a_prefix}.asset_id 必须是 1 至 {JS_MAX_SAFE_INTEGER} 的整数")

                filename = _validate_flat_zip_filename(art.get("file"), f"{a_prefix}.file")
                if filename in seen_files:
                    raise PanelBuildError(f"{v_prefix} ({ver_str}) 包含重复制品文件名: {filename!r}")
                seen_files.add(filename)

                validate_github_release_download_url(
                    art.get("download_url"),
                    repo=repo,
                    version=ver_str,
                    filename=filename,
                    error_cls=PanelBuildError,
                )

                raw_os = art.get("os")
                raw_arch = art.get("arch")
                if not isinstance(raw_os, str) or not isinstance(raw_arch, str):
                    raise PanelBuildError(f"{a_prefix} 的 os 与 arch 必须是字符串")
                try:
                    validate_artifact_platform(raw_os, raw_arch, mode=mode)
                except ArtifactValidationError as exc:
                    raise PanelBuildError(f"{a_prefix} ({filename}) 平台无效: {exc}") from exc

                art_min, _art_max = validate_service_version_bounds(
                    art,
                    field_prefix=f"{a_prefix} ({filename})",
                    require_keys=True,
                    allow_null=True,
                    strict_release_semver=True,
                    error_cls=PanelBuildError,
                )
                if is_storage or is_media:
                    floor_text = STORAGE_MIN_SERVICE_VERSION if is_storage else MEDIA_MIN_SERVICE_VERSION
                    if not art_min:
                        raise PanelBuildError(
                            f"{a_prefix} ({filename}).min_service_version 为必填项且不得为 null/空串"
                        )
                    try:
                        art_min_sv = parse_release_version(art_min)
                        floor_sv = parse_semver(floor_text)
                    except ValueError as exc:
                        raise PanelBuildError(
                            f"{a_prefix} ({filename}).min_service_version 无效: {exc}"
                        ) from exc
                    if compare_semver(art_min_sv, floor_sv) < 0:
                        raise PanelBuildError(
                            f"{a_prefix} ({filename}).min_service_version ({art_min}) 不得低于 {floor_text}"
                        )

                try:
                    validate_file_size(art.get("size"))
                except ArtifactValidationError as exc:
                    raise PanelBuildError(f"{a_prefix} ({filename}).size 无效: {exc}") from exc

                sha256 = art.get("sha256")
                if not isinstance(sha256, str) or not _SHA256_LOWER_RE.fullmatch(sha256):
                    raise PanelBuildError(
                        f"{a_prefix} ({filename}).sha256 必须是 64 位小写十六进制字符串"
                    )

            try:
                validate_artifacts_no_overlap(artifacts, allow_null_bounds=True)
            except ArtifactValidationError as exc:
                raise PanelBuildError(f"{v_prefix} ({ver_str}) 制品区间交叠: {exc}") from exc

            required_mode = EXPAND_TYPE_MODES[plugin_type]
            if mode != required_mode:
                legacy_ok = (
                    plugin_type not in GRPC_MANAGED_EXPAND_TYPES
                    and mode == "managed"
                    and _is_legacy_catalog_exempt(
                        plugin_id,
                        repo,
                        plugin_type,
                        ver_str,
                        mode,
                        commit_sha,
                        release_id,
                        artifacts,
                    )
                )
                if not legacy_ok:
                    if plugin_type not in GRPC_MANAGED_EXPAND_TYPES and mode == "managed":
                        raise PanelBuildError(
                            f"{v_prefix} ({ver_str}) 类型 {plugin_type} 不得使用 managed（ErrManagedNonStorage）"
                        )
                    raise PanelBuildError(
                        f"{v_prefix} ({ver_str}) 类型 {plugin_type} 必须使用 {required_mode} 模式（收到 {mode!r}）"
                    )

            version_count += 1
            artifact_count += len(artifacts)

    return {
        "revision": revision,
        "plugin_count": len(plugins),
        "version_count": version_count,
        "artifact_count": artifact_count,
    }


_REVOCATION_RULE_KEYS = ("id", "plugin_id", "scope", "version_range", "sha256", "reason")


def validate_signed_revocations(raw: Any) -> dict[str, Any]:
    """按签名目标契约严格校验 ``revocations.json``（只读校验，不修改输入对象）。"""
    if not isinstance(raw, dict):
        raise PanelBuildError("revocations.json 根节点必须是 JSON 对象")

    if raw.get("format") != REVOCATIONS_TARGET_FORMAT:
        raise PanelBuildError(
            f"revocations.json 的 format 必须为 {REVOCATIONS_TARGET_FORMAT!r}，收到 {raw.get('format')!r}"
        )

    schema_version = raw.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != SIGNED_TARGET_SCHEMA_VERSION:
        raise PanelBuildError(
            f"revocations.json 的 schema_version 必须为整数 {SIGNED_TARGET_SCHEMA_VERSION}"
        )

    revision = raw.get("revision")
    if not _is_strict_int(revision) or not 1 <= revision <= JS_MAX_SAFE_INTEGER:
        raise PanelBuildError(f"revocations.json 的 revision 必须是 1 至 {JS_MAX_SAFE_INTEGER} 的整数")

    rules = raw.get("rules")
    if not isinstance(rules, list):
        raise PanelBuildError("revocations.json 缺少有效的 rules 数组")

    releases = raw.get("releases")
    if not isinstance(releases, list):
        raise PanelBuildError("revocations.json 缺少有效的 releases 数组")

    released_ids: set[str] = set()
    for idx, rel_id in enumerate(releases):
        if not isinstance(rel_id, str) or not rel_id or rel_id != rel_id.strip():
            raise PanelBuildError(f"revocations.releases[{idx}] 必须是非空且无首尾空白的规则 ID 字符串")
        if rel_id in released_ids:
            raise PanelBuildError(f"revocations.releases 包含重复解除 ID: {rel_id!r}")
        released_ids.add(rel_id)

    seen_rule_ids: set[str] = set()
    for idx, rule in enumerate(rules):
        r_prefix = f"revocations.rules[{idx}]"
        if not isinstance(rule, dict):
            raise PanelBuildError(f"{r_prefix} 必须是 JSON 对象")

        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id or rule_id != rule_id.strip():
            raise PanelBuildError(f"{r_prefix}.id 必须是非空且无首尾空白的字符串")
        if rule_id in seen_rule_ids:
            raise PanelBuildError(f"revocations.rules 包含重复规则 ID: {rule_id!r}")
        if rule_id in released_ids:
            raise PanelBuildError(
                f"规则 ID {rule_id!r} 同时出现在生效 rules 与解除 releases 中，状态冲突"
            )
        seen_rule_ids.add(rule_id)

        plugin_id = rule.get("plugin_id")
        if not isinstance(plugin_id, str) or not plugin_id or plugin_id != plugin_id.strip() or not is_valid_item_id(plugin_id):
            raise PanelBuildError(f"{r_prefix} ({rule_id}).plugin_id 缺失或无效：{ITEM_ID_HINT}")

        scope = rule.get("scope")
        if not isinstance(scope, str) or scope not in REVOCATION_SCOPES:
            raise PanelBuildError(
                f"{r_prefix} ({rule_id}).scope 无效: {scope!r}（仅允许 {', '.join(REVOCATION_SCOPES)}）"
            )

        # 与宿主一致：拒绝未知字段；按字段是否出现判断，不适用的字段空值也不行。
        unknown = sorted(str(key) for key in rule if key not in _REVOCATION_RULE_KEYS)
        if unknown:
            raise PanelBuildError(f"{r_prefix} ({rule_id}) 含不支持的字段: {', '.join(unknown)}")
        for key in ("version_range", "sha256"):
            if key in rule and (not isinstance(rule[key], str) or not rule[key]):
                raise PanelBuildError(f"{r_prefix} ({rule_id}).{key} 出现时必须是非空字符串")

        if scope == "plugin":
            if "version_range" in rule:
                raise PanelBuildError(f"{r_prefix} ({rule_id}) scope=plugin 时不得填写 version_range")
            if "sha256" in rule:
                raise PanelBuildError(f"{r_prefix} ({rule_id}) scope=plugin 时不得填写 sha256")
        elif scope == "version":
            if "version_range" not in rule:
                raise PanelBuildError(f"{r_prefix} ({rule_id}) scope=version 时必须填写 version_range")
            if "sha256" in rule:
                raise PanelBuildError(f"{r_prefix} ({rule_id}) scope=version 时不得填写 sha256")
        elif scope == "sha256":
            if not _SHA256_LOWER_RE.fullmatch(rule.get("sha256", "")):
                raise PanelBuildError(
                    f"{r_prefix} ({rule_id}) scope=sha256 时必须填写 64 位小写十六进制 sha256"
                )
        if "version_range" in rule:
            try:
                parse_version_range_expr(rule["version_range"])
            except ValueError as exc:
                raise PanelBuildError(f"{r_prefix} ({rule_id}).version_range 无效: {exc}") from exc

        reason = rule.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise PanelBuildError(f"{r_prefix} ({rule_id}).reason 必须是非空的公开原因")

    return {
        "revision": revision,
        "active_revocation_count": len(rules),
        "released_revocation_count": len(releases),
    }


def _load_raw_verification_entries(source: Path | None) -> list[tuple[str, dict[str, Any]]]:
    if source is None:
        return []
    entries: list[tuple[str, dict[str, Any]]] = []

    def _extract_from_doc(doc: Any, label: str) -> None:
        if isinstance(doc, list):
            for idx, item in enumerate(doc):
                if not isinstance(item, dict):
                    raise PanelBuildError(f"{label}[{idx}] 必须是 JSON 对象")
                entries.append((f"{label}[{idx}]", item))
        elif isinstance(doc, dict):
            if isinstance(doc.get("items"), list):
                for idx, item in enumerate(doc["items"]):
                    if not isinstance(item, dict):
                        raise PanelBuildError(f"{label}.items[{idx}] 必须是 JSON 对象")
                    entries.append((f"{label}.items[{idx}]", item))
            elif "plugin_id" in doc or "version" in doc or "artifacts" in doc:
                entries.append((label, doc))
            else:
                raise PanelBuildError(f"{label} 不是有效的验包报告或报告列表")
        else:
            raise PanelBuildError(f"{label} JSON 格式无效")

    if source.is_file():
        _, doc = _read_raw_json(source, f"verifications ({source.name})")
        _extract_from_doc(doc, source.name)
    elif source.is_dir():
        for fp in sorted(source.rglob("*.json")):
            rel_label = fp.relative_to(source).as_posix()
            _, doc = _read_raw_json(fp, f"verification report {rel_label}")
            _extract_from_doc(doc, rel_label)
    else:
        raise PanelBuildError(f"指定的 verifications 路径不存在: {source}")

    return entries


def _build_catalog_version_index(
    catalog: dict[str, Any],
) -> dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]]:
    catalog_index: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for plugin in catalog["plugins"]:
        pid = plugin["plugin_id"]
        for ver in plugin["versions"]:
            catalog_index[(pid, ver["version"])] = (plugin, ver)
    return catalog_index


def _correlate_verifications(
    source: Path | None,
    catalog: dict[str, Any],
) -> tuple[dict[tuple[str, str], dict[str, Any]], list[str], int]:
    """加载、按格式入口白名单校验并关联同批次签名目录的公开验包结果。

    - 同 `(plugin_id, version)` 出现内容不一致的多份报告时立即报错并给出可定位来源；
    - 未在签名目录中命中或与已签名的发布身份、制品及兼容范围不一致的报告不予展示，并记录诊断告警。
    """
    raw_entries = _load_raw_verification_entries(source)
    if not raw_entries:
        return {}, [], 0

    catalog_index = _build_catalog_version_index(catalog)

    dedup: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for src_label, item in raw_entries:
        try:
            sanitized = validate_public_verification_summary(item)
        except ReleaseAssetsError as exc:
            raise PanelBuildError(f"公开验包报告无效 ({src_label}): {exc}") from exc

        pid = sanitized.get("plugin_id") or ""
        ver = sanitized.get("version") or ""
        if not pid or not ver:
            raise PanelBuildError(f"公开验包报告缺少 plugin_id 或 version ({src_label})")

        key = (pid, ver)
        if key in dedup:
            prev_label, prev_doc = dedup[key]
            if prev_doc != sanitized:
                raise PanelBuildError(
                    f"检测到冲突的验包报告 ({pid}@{ver}): {prev_label} 与 {src_label} 内容不一致"
                )
            continue
        dedup[key] = (src_label, sanitized)

    corroborated: dict[tuple[str, str], dict[str, Any]] = {}
    warnings: list[str] = []
    unmatched_count = 0

    for (pid, ver_str), (src_label, rep) in dedup.items():
        target = catalog_index.get((pid, ver_str))
        if target is None:
            unmatched_count += 1
            warnings.append(f"忽略未在签名目录中对应的验包报告 {pid}@{ver_str} ({src_label})")
            continue

        cat_plugin, cat_ver = target
        mismatch_reason = _check_report_signed_identity(rep, cat_plugin, cat_ver)
        if mismatch_reason:
            unmatched_count += 1
            warnings.append(
                f"忽略未通过签名制品身份核对的验包报告 {pid}@{ver_str} ({src_label}): {mismatch_reason}"
            )
            continue

        corroborated[(pid, ver_str)] = rep

    return corroborated, warnings, unmatched_count


def _check_report_signed_identity(
    rep: dict[str, Any],
    cat_plugin: dict[str, Any],
    cat_ver: dict[str, Any],
) -> str:
    """核对验包报告与签名目录记录的制品身份，匹配返回空串，否则返回原因。"""
    rep_release = rep["release"]
    release_fields = {
        "repo": cat_plugin["repo"],
        "commit_sha": cat_ver["commit_sha"],
        "release_id": cat_ver["release_id"],
    }
    for field, signed_value in release_fields.items():
        if rep_release[field] != signed_value:
            return f"release.{field} 与签名目录不一致"
    for field, signed_value in (
        ("type", cat_plugin["type"]),
        ("mode", cat_ver["mode"]),
        ("channel", cat_ver["channel"]),
    ):
        if rep[field] != signed_value:
            return f"验包报告的 {field} 与签名目录不一致"

    for key in ("storage_type", "storage_protocol_version", "media_protocol_version", "transport"):
        rep_val = rep.get(key)
        cat_val = cat_ver.get(key)
        if key == "transport" and rep_val is not None and cat_val is not None:
            try:
                rep_val = normalize_transport(rep_val)
                cat_val = normalize_transport(cat_val)
            except ManifestValidationError:
                return f"验包报告或签名目录的 {key} 无效"
        if rep_val != cat_val:
            return f"验包报告的 {key} 与签名目录不一致"

    cat_arts = {a["file"]: a for a in cat_ver["artifacts"]}
    rep_arts_list = rep["artifacts"]
    rep_arts: dict[str, dict[str, Any]] = {}
    for art in rep_arts_list:
        fname = art.get("file") or ""
        if not fname:
            return "验包报告包含缺少 file 的制品记录"
        if fname in rep_arts:
            return f"验包报告包含重复制品文件名 {fname!r}"
        rep_arts[fname] = art

    if set(rep_arts.keys()) != set(cat_arts.keys()):
        return (
            f"制品文件名集合不一致（报告 {sorted(rep_arts.keys())} != 签名目录 {sorted(cat_arts.keys())}）"
        )

    for fname, cat_art in cat_arts.items():
        rep_art = rep_arts[fname]
        signed_os, signed_arch = validate_artifact_platform(cat_art["os"], cat_art["arch"])
        signed_fields = {
            "sha256": cat_art["sha256"],
            "asset_id": cat_art["asset_id"],
            "file_size": cat_art["size"],
            "os": signed_os,
            "arch": signed_arch,
            "min_service_version": cat_art["min_service_version"] or "",
            "max_service_version": cat_art["max_service_version"] or "",
        }
        for field, signed_value in signed_fields.items():
            if rep_art[field] != signed_value:
                return f"制品 {fname!r} 的 {field} 与签名目录不一致"
        if rep_art["download_url"] and rep_art["download_url"] != cat_art["download_url"]:
            return f"制品 {fname!r} 的 download_url 与签名目录不一致"

    return ""


def _safe_rel_icon_subpath(raw_path: str) -> Path | None:
    s = (raw_path or "").strip().replace("\\", "/")
    if not s or s.startswith("/") or ":" in s or ".." in s.split("/"):
        return None
    parts = [p for p in s.split("/") if p and p != "."]
    if not parts:
        return None
    return Path(*parts)


def _extract_icon_candidate(
    plugin: dict[str, Any],
    corroborated_verifications: dict[tuple[str, str], dict[str, Any]],
) -> tuple[str, str, bool]:
    """从同批次签名目标或已关联公开验包元数据提取图标候选 `(path, expected_sha256, was_declared)`。"""
    pid = plugin["plugin_id"]
    raw_icon = plugin.get("icon")
    if isinstance(raw_icon, dict):
        path_str = raw_icon.get("path")
        sha = raw_icon.get("sha256")
        if isinstance(path_str, str) and isinstance(sha, str):
            return path_str, sha, True

    # 从同批次已关联公开验包摘要回退查找（优先最新正式版，其次最新测试版）
    versions = list(plugin.get("versions") or [])
    stable = [v for v in versions if v["channel"] == "stable"]
    prerelease = [v for v in versions if v["channel"] != "stable"]
    ordered = sorted(stable, key=lambda v: version_sort_key(v["version"]), reverse=True) + sorted(
        prerelease, key=lambda v: version_sort_key(v["version"]), reverse=True
    )
    for ver in ordered:
        rep = corroborated_verifications.get((pid, ver["version"]))
        if rep and rep["ok"] and rep["icon"]["eligible"]:
            icon_meta = rep["icon"]
            return icon_meta["target_path"], icon_meta["sha256"], True

    return "", "", False


def _resolve_icons(
    catalog: dict[str, Any],
    corroborated_verifications: dict[tuple[str, str], dict[str, Any]],
    icons_dir: Path | None,
) -> tuple[dict[str, dict[str, Any] | None], list[tuple[Path, bytes]], list[str], list[str]]:
    """校验并准备静态 PNG 图标（不写入磁盘，不修改 catalog）。"""
    plugin_icons: dict[str, dict[str, Any] | None] = {}
    staged_icons: list[tuple[Path, bytes]] = []
    fallback_plugins: list[str] = []
    warnings: list[str] = []

    for plugin in catalog["plugins"]:
        pid = plugin["plugin_id"]
        icon_path_str, expected_sha, was_declared = _extract_icon_candidate(plugin, corroborated_verifications)
        if not icon_path_str:
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            if was_declared:
                warnings.append(f"插件 {pid} 的图标元数据缺少路径，已回退占位图")
            continue

        if not _SHA256_LOWER_RE.fullmatch(expected_sha):
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            warnings.append(f"插件 {pid} 的图标缺少有效的 64 位 SHA-256 摘要，已回退占位图")
            continue

        rel = _safe_rel_icon_subpath(icon_path_str)
        if rel is None or rel.parts[0] != "icons" or len(rel.parts) < 2:
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            warnings.append(f"插件 {pid} 的图标路径非法 ({icon_path_str!r})，已回退占位图")
            continue

        src_icon = icons_dir.joinpath(*rel.parts[1:]) if icons_dir is not None else None
        if src_icon is None or src_icon.is_symlink() or not src_icon.is_file():
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            warnings.append(f"插件 {pid} 缺少静态图标文件 ({icon_path_str})，面板将使用占位图")
            continue

        raw_bytes = src_icon.read_bytes()
        try:
            checked = validate_registry_png_icon(src_icon.name, raw_bytes)
        except IconValidationError as exc:
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            warnings.append(f"插件 {pid} 的图标未通过静态 PNG 安全校验 ({exc})，已回退占位图")
            continue

        if checked["sha256"] != expected_sha:
            plugin_icons[pid] = None
            fallback_plugins.append(pid)
            warnings.append(
                f"插件 {pid} 的图标 SHA-256 不匹配（实际 {checked['sha256']} != 元数据 {expected_sha}），已回退占位图"
            )
            continue

        staged_icons.append((rel, checked["data"]))
        plugin_icons[pid] = {
            "path": rel.as_posix(),
            "sha256": checked["sha256"],
            "size_bytes": checked["size_bytes"],
            "width": checked["width"],
            "height": checked["height"],
            "eligible": True,
        }

    return plugin_icons, staged_icons, fallback_plugins, warnings


def _build_panel_meta(
    catalog: dict[str, Any],
    revocations: dict[str, Any],
    corroborated_verifications: dict[tuple[str, str], dict[str, Any]],
    plugin_icons: dict[str, dict[str, Any] | None],
    *,
    effective_registry_repo: str,
    published_at: str,
) -> dict[str, Any]:
    """构造面板自身独立元数据（图标、Registry 导航地址与有来源的发布时间/链接）。"""
    catalog_updated_at = (
        published_at.strip()
        or (str(catalog["updated_at"]).strip() if isinstance(catalog.get("updated_at"), str) else "")
    )
    revocations_updated_at = (
        published_at.strip()
        or (str(revocations["updated_at"]).strip() if isinstance(revocations.get("updated_at"), str) else "")
    )

    plugins_meta: dict[str, Any] = {}
    versions_meta: dict[str, Any] = {}

    for plugin in catalog["plugins"]:
        pid = plugin["plugin_id"]
        repo = plugin["repo"]
        plugins_meta[pid] = {
            "repo_url": f"https://github.com/{repo}",
            "icon": plugin_icons.get(pid),
        }
        for ver in plugin["versions"]:
            ver_str = ver["version"]
            key = f"{pid}@{ver_str}"
            rep = corroborated_verifications.get((pid, ver_str))
            rep_rel = (rep.get("release") or {}) if rep else {}

            ver_published_at = (
                str(ver["published_at"]).strip() if isinstance(ver.get("published_at"), str) else ""
            )
            approval_pr_url = _safe_http_url(ver.get("approval_pr_url")) or _safe_http_url(
                rep_rel.get("approval_pr_url")
            )
            actions_run_url = _safe_http_url(ver.get("actions_run_url")) or _safe_http_url(
                rep_rel.get("actions_run_url")
            )
            versions_meta[key] = {
                "release_url": f"https://github.com/{repo}/releases/tag/v{ver_str}",
                "published_at": ver_published_at,
                "approval_pr_url": approval_pr_url,
                "actions_run_url": actions_run_url,
            }

    return {
        "schema_version": 1,
        "registry_repo": effective_registry_repo,
        "catalog_updated_at": catalog_updated_at,
        "revocations_updated_at": revocations_updated_at,
        "plugins": plugins_meta,
        "versions": versions_meta,
    }


def _digest_pair(data: bytes) -> dict[str, Any]:
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "sha512": hashlib.sha512(data).hexdigest(),
        "size": len(data),
    }


def build_panel(
    *,
    catalog_path: Path,
    revocations_path: Path,
    output_dir: Path,
    verifications_path: Path | None = None,
    icons_dir: Path | None = None,
    registry_repo: str = "",
    site_title: str = "Lumichera 插件目录",
    published_at: str = "",
) -> dict[str, Any]:
    """根据同批次签名逻辑目标、公开校验结果与静态图标生成可部署的静态只读面板。

    所有结构、语义、冲突与关联校验均在写入任何产物之前完成；
    ``data/catalog.json`` 与 ``data/revocations.json`` 原样复制原始字节。
    """
    if revocations_path is None:
        raise PanelBuildError("必须提供同批次签名撤销清单 revocations.json")

    # 1. 读取并严格校验两份签名逻辑目标（绝不修改原始字节）
    catalog_bytes, catalog = _read_raw_json(catalog_path, "catalog.json")
    revocations_bytes, revocations = _read_raw_json(revocations_path, "revocations.json")

    cat_stats = validate_signed_catalog(catalog)
    rev_stats = validate_signed_revocations(revocations)

    # 2. 校验并关联同批次公开验包结果
    corroborated_verifications, ver_warnings, unmatched_ver_count = _correlate_verifications(
        verifications_path, catalog
    )

    # 3. 校验并准备同批次关联的静态 PNG 图标
    plugin_icons, staged_icons, fallback_placeholder_plugins, icon_warnings = _resolve_icons(
        catalog, corroborated_verifications, icons_dir
    )

    # 4. 校验 Registry 导航仓库地址
    effective_repo = ""
    raw_repo_url = registry_repo.strip()
    if raw_repo_url:
        effective_repo = _safe_http_url(raw_repo_url)
        if not effective_repo:
            raise PanelBuildError(f"registry_repo 必须是合法的 http:// 或 https:// 地址: {raw_repo_url!r}")

    # 5. 准备面板独立数据与批次完整性摘要（尚未落盘）
    ordered_verifications = [
        corroborated_verifications[k] for k in sorted(corroborated_verifications.keys())
    ]
    verifications_doc = {
        "schema_version": 1,
        "catalog_revision": cat_stats["revision"],
        "items": ordered_verifications,
    }
    verifications_bytes = (
        json.dumps(verifications_doc, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")

    panel_meta = _build_panel_meta(
        catalog,
        revocations,
        corroborated_verifications,
        plugin_icons,
        effective_registry_repo=effective_repo,
        published_at=published_at,
    )
    panel_meta_bytes = (
        json.dumps(panel_meta, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")

    cat_digests = _digest_pair(catalog_bytes)
    rev_digests = _digest_pair(revocations_bytes)
    ver_digests = _digest_pair(verifications_bytes)
    meta_digests = _digest_pair(panel_meta_bytes)

    static_files = {
        "index.html": (PANEL_ASSETS_DIR / "index.html").read_bytes(),
        **{
            f"assets/{name}": (PANEL_ASSETS_DIR / name).read_bytes()
            for name in ("panel.css", "panel.js", "placeholder-icon.svg")
        },
    }

    panel_config = {
        "schema_version": 1,
        "site_title": site_title,
        "registry_repo": effective_repo,
        "catalog_url": "./data/catalog.json",
        "revocations_url": "./data/revocations.json",
        "verifications_url": "./data/verifications.json",
        "panel_meta_url": "./data/panel-meta.json",
        "icons_base_url": "./",
        "integrity": {
            "catalog": cat_digests,
            "revocations": rev_digests,
            "verifications": {"sha256": ver_digests["sha256"], "size": ver_digests["size"]},
            "panel_meta": {"sha256": meta_digests["sha256"], "size": meta_digests["size"]},
            "assets": {rel: {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
                       for rel, raw in static_files.items()},
        },
    }
    panel_config_bytes = (
        json.dumps(panel_config, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")

    # 6. 所有校验通过后再写出可部署产物
    output_dir.mkdir(parents=True, exist_ok=True)
    assets_out = output_dir / "assets"
    data_out = output_dir / "data"
    assets_out.mkdir(parents=True, exist_ok=True)
    data_out.mkdir(parents=True, exist_ok=True)

    for rel, raw in static_files.items():
        (output_dir / rel).write_bytes(raw)

    icons_out = output_dir / "icons"
    if icons_out.exists():
        shutil.rmtree(icons_out)

    copied_icons: list[str] = []
    for dst_rel, png_bytes in staged_icons:
        dst_path = output_dir / dst_rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_bytes(png_bytes)
        copied_icons.append(dst_rel.as_posix())

    (data_out / "catalog.json").write_bytes(catalog_bytes)
    (data_out / "revocations.json").write_bytes(revocations_bytes)
    (data_out / "verifications.json").write_bytes(verifications_bytes)
    (data_out / "panel-meta.json").write_bytes(panel_meta_bytes)
    (output_dir / "panel-config.json").write_bytes(panel_config_bytes)
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    warnings = ver_warnings + icon_warnings
    return {
        "ok": True,
        "output_dir": str(output_dir),
        "catalog_revision": cat_stats["revision"],
        "revocations_revision": rev_stats["revision"],
        "catalog_sha512": cat_digests["sha512"],
        "revocations_sha512": rev_digests["sha512"],
        "plugin_count": cat_stats["plugin_count"],
        "version_count": cat_stats["version_count"],
        "artifact_count": cat_stats["artifact_count"],
        "verification_count": len(ordered_verifications),
        "unmatched_verification_count": unmatched_ver_count,
        "active_revocation_count": rev_stats["active_revocation_count"],
        "released_revocation_count": rev_stats["released_revocation_count"],
        "copied_icons": copied_icons,
        "fallback_placeholder_plugins": fallback_placeholder_plugins,
        "warnings": warnings,
    }


def _read_regular_file(path: Path, label: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise PanelBuildError(f"缺少静态面板文件: {label}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise PanelBuildError(f"读取静态面板文件失败 ({label}): {exc}") from exc


def verify_panel_output(
    panel_dir: Path,
    *,
    expected_catalog_bytes: bytes | None = None,
    expected_revocations_bytes: bytes | None = None,
) -> dict[str, Any]:
    """核对静态面板产物的完整性、批内摘要、签名目标契约与合规图标文件。"""
    if panel_dir.is_symlink() or not panel_dir.is_dir():
        raise PanelBuildError(f"静态面板目录不存在: {panel_dir}")

    required_files = (
        "index.html",
        "panel-config.json",
        "assets/panel.css",
        "assets/panel.js",
        "assets/placeholder-icon.svg",
        "data/catalog.json",
        "data/revocations.json",
        "data/verifications.json",
        "data/panel-meta.json",
    )
    raw_files: dict[str, bytes] = {}
    for rel in required_files:
        raw_files[rel] = _read_regular_file(panel_dir / rel, rel)

    try:
        index_html_text = raw_files["index.html"].decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PanelBuildError(f"解析 index.html 失败: {exc}") from exc
    if "./assets/panel.css" not in index_html_text or "./assets/panel.js" not in index_html_text:
        raise PanelBuildError("index.html 缺少预期的静态资源引用 (./assets/panel.css / ./assets/panel.js)")

    try:
        panel_config = strict_json_loads(raw_files["panel-config.json"].decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PanelBuildError(f"解析 panel-config.json 失败: {exc}") from exc
    if not isinstance(panel_config, dict) or panel_config.get("schema_version") != 1:
        raise PanelBuildError("panel-config.json 的 schema_version 无效")

    for url_key, expected_url in EXPECTED_PANEL_CONFIG_URLS.items():
        actual_url = panel_config.get(url_key)
        if actual_url != expected_url:
            raise PanelBuildError(
                f"panel-config.json 的 {url_key} 必须为 {expected_url!r}，收到 {actual_url!r}"
            )

    integrity = panel_config.get("integrity")
    if not isinstance(integrity, dict):
        raise PanelBuildError("panel-config.json 缺少 integrity 字段")

    assets_integrity = integrity.get("assets")
    if not isinstance(assets_integrity, dict):
        raise PanelBuildError("panel-config.json 的 integrity 缺少 assets")
    for rel in ("index.html", "assets/panel.css", "assets/panel.js", "assets/placeholder-icon.svg"):
        entry = assets_integrity.get(rel)
        raw = raw_files[rel]
        if (not isinstance(entry, dict) or not _is_strict_int(entry.get("size"))
                or entry["size"] != len(raw) or entry.get("sha256") != hashlib.sha256(raw).hexdigest()):
            raise PanelBuildError(f"{rel} 的摘要或大小与 panel-config.json 不符")

    data_key_map = (
        ("catalog", "data/catalog.json", True),
        ("revocations", "data/revocations.json", True),
        ("verifications", "data/verifications.json", False),
        ("panel_meta", "data/panel-meta.json", False),
    )
    digests_by_key: dict[str, dict[str, Any]] = {}
    for key, rel, require_sha512 in data_key_map:
        entry = integrity.get(key)
        if not isinstance(entry, dict):
            raise PanelBuildError(f"panel-config.json 的 integrity 缺少 {key}")
        raw = raw_files[rel]
        expected_size = entry.get("size")
        if not _is_strict_int(expected_size) or expected_size != len(raw):
            raise PanelBuildError(
                f"{rel} 字节长度与 panel-config.json 不符（实际 {len(raw)} != 预期 {expected_size!r}）"
            )
        actual_sha256 = hashlib.sha256(raw).hexdigest()
        if entry.get("sha256") != actual_sha256:
            raise PanelBuildError(f"{rel} 的 SHA-256 与 panel-config.json 不符")
        actual_sha512 = hashlib.sha512(raw).hexdigest()
        if require_sha512 and entry.get("sha512") != actual_sha512:
            raise PanelBuildError(f"{rel} 的 SHA-512 与 panel-config.json 不符")
        digests_by_key[key] = {
            "size": len(raw),
            "sha256": actual_sha256,
            "sha512": actual_sha512,
        }

    catalog_bytes = raw_files["data/catalog.json"]
    revocations_bytes = raw_files["data/revocations.json"]
    if expected_catalog_bytes is not None and catalog_bytes != expected_catalog_bytes:
        raise PanelBuildError("panel data/catalog.json 与同批次签名目标字节不一致")
    if expected_revocations_bytes is not None and revocations_bytes != expected_revocations_bytes:
        raise PanelBuildError("panel data/revocations.json 与同批次签名目标字节不一致")

    try:
        catalog_doc = strict_json_loads(catalog_bytes.decode("utf-8-sig"))
        revocations_doc = strict_json_loads(revocations_bytes.decode("utf-8-sig"))
        verifications_doc = strict_json_loads(raw_files["data/verifications.json"].decode("utf-8-sig"))
        panel_meta_doc = strict_json_loads(raw_files["data/panel-meta.json"].decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PanelBuildError(f"解析静态面板数据 JSON 失败: {exc}") from exc

    cat_stats = validate_signed_catalog(catalog_doc)
    rev_stats = validate_signed_revocations(revocations_doc)

    if (
        not isinstance(verifications_doc, dict)
        or verifications_doc.get("schema_version") != 1
        or verifications_doc.get("catalog_revision") != cat_stats["revision"]
        or not isinstance(verifications_doc.get("items"), list)
    ):
        raise PanelBuildError("data/verifications.json 格式或目录修订号无效")

    catalog_index = _build_catalog_version_index(catalog_doc)
    verified_verifications: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, item in enumerate(verifications_doc["items"]):
        try:
            summary = validate_public_verification_summary(item)
        except ReleaseAssetsError as exc:
            raise PanelBuildError(f"data/verifications.json 的 items[{idx}] 无效: {exc}") from exc
        plugin_id, version = summary["plugin_id"], summary["version"]
        if not is_valid_item_id(plugin_id):
            raise PanelBuildError(f"data/verifications.json 的 items[{idx}].plugin_id 无效")
        try:
            parse_release_version(version)
        except ValueError as exc:
            raise PanelBuildError(f"data/verifications.json 的 items[{idx}].version 无效: {exc}") from exc
        key = (plugin_id, version)
        if key in verified_verifications:
            raise PanelBuildError(f"data/verifications.json 包含重复的验包摘要: {plugin_id}@{version}")
        target = catalog_index.get(key)
        if target is None:
            raise PanelBuildError(
                f"data/verifications.json 的验包摘要 {plugin_id}@{version} 在签名目录中不存在"
            )
        cat_plugin, cat_ver = target
        mismatch_reason = _check_report_signed_identity(summary, cat_plugin, cat_ver)
        if mismatch_reason:
            raise PanelBuildError(
                f"data/verifications.json 的验包摘要 {plugin_id}@{version} 未通过签名制品身份核对: {mismatch_reason}"
            )
        verified_verifications[key] = summary

    if not isinstance(panel_meta_doc, dict) or panel_meta_doc.get("schema_version") != 1:
        raise PanelBuildError("data/panel-meta.json 格式无效")
    plugins_meta = panel_meta_doc.get("plugins")
    if not isinstance(plugins_meta, dict):
        raise PanelBuildError("data/panel-meta.json 缺少 plugins 映射")

    catalog_plugins_by_id = {plugin["plugin_id"]: plugin for plugin in catalog_doc["plugins"]}
    for pid, meta_entry in plugins_meta.items():
        if not isinstance(meta_entry, dict):
            raise PanelBuildError(f"panel-meta.json 的插件条目 {pid!r} 无效")
        icon_info = meta_entry.get("icon")
        if not isinstance(icon_info, dict) or icon_info.get("eligible") is not True:
            continue
        cat_plugin = catalog_plugins_by_id.get(pid)
        if cat_plugin is None:
            raise PanelBuildError(f"panel-meta.json 的插件 {pid} 在签名目录中不存在，不得声明图标")
        expected_path_str, expected_sha, _ = _extract_icon_candidate(cat_plugin, verified_verifications)
        expected_rel = _safe_rel_icon_subpath(expected_path_str)
        if (
            not expected_path_str
            or not _SHA256_LOWER_RE.fullmatch(expected_sha)
            or expected_rel is None
            or expected_rel.parts[0] != "icons"
            or len(expected_rel.parts) < 2
        ):
            raise PanelBuildError(f"插件 {pid} 在签名目录和已核对公开摘要中未声明有效图标")

        raw_icon_path = icon_info.get("path")
        rel_icon = _safe_rel_icon_subpath(raw_icon_path if isinstance(raw_icon_path, str) else "")
        if rel_icon is None or rel_icon.parts[0] != "icons" or len(rel_icon.parts) < 2:
            raise PanelBuildError(f"插件 {pid} 的图标路径无效: {raw_icon_path!r}")
        if raw_icon_path != expected_rel.as_posix() or rel_icon != expected_rel:
            raise PanelBuildError(
                f"插件 {pid} 的图标路径与目录或公开摘要声明不符（实际 {raw_icon_path!r} != 预期 {expected_rel.as_posix()!r}）"
            )
        icon_bytes = _read_regular_file(panel_dir / rel_icon, rel_icon.as_posix())
        try:
            checked = validate_registry_png_icon(rel_icon.name, icon_bytes)
        except IconValidationError as exc:
            raise PanelBuildError(f"插件 {pid} 的静态图标校验失败: {exc}") from exc
        if checked["sha256"] != expected_sha:
            raise PanelBuildError(
                f"插件 {pid} 的静态图标 SHA-256 与目录或公开摘要声明不符（实际 {checked['sha256']} != 预期 {expected_sha}）"
            )
        if (
            checked["sha256"] != icon_info.get("sha256")
            or not _is_strict_int(icon_info.get("size_bytes"))
            or checked["size_bytes"] != icon_info.get("size_bytes")
            or not _is_strict_int(icon_info.get("width"))
            or checked["width"] != icon_info.get("width")
            or not _is_strict_int(icon_info.get("height"))
            or checked["height"] != icon_info.get("height")
        ):
            raise PanelBuildError(f"插件 {pid} 的静态图标摘要、大小或尺寸与 panel-meta.json 不符")

    return {
        "catalog_revision": cat_stats["revision"],
        "revocations_revision": rev_stats["revision"],
        "catalog_sha256": digests_by_key["catalog"]["sha256"],
        "catalog_sha512": digests_by_key["catalog"]["sha512"],
        "catalog_size": digests_by_key["catalog"]["size"],
        "revocations_sha256": digests_by_key["revocations"]["sha256"],
        "revocations_sha512": digests_by_key["revocations"]["sha512"],
        "revocations_size": digests_by_key["revocations"]["size"],
        "plugin_count": cat_stats["plugin_count"],
        "active_revocation_count": rev_stats["active_revocation_count"],
        "released_revocation_count": rev_stats["released_revocation_count"],
    }
