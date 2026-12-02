"""静态只读面板产物生成器（随官方 Registry GitHub Pages 一起发布）。

职责：
1. 读取同一次发布的公开目录 ``catalog.json``、撤销清单 ``revocations.json`` 及可选的验包结果文件/目录；
2. 对验包结果执行 ``sanitize_public_verification_report`` 脱敏裁剪，确保只发布可公开摘要；
3. 核对并复制通过安全与尺寸校验的静态 PNG 图标（校验 SHA-256 与 PNG IHDR）；缺失或不合规时自动回退占位图；
4. 输出可直接部署到 GitHub Pages 的纯静态站点（``index.html``、``assets/``、``panel-config.json``、``data/``、``icons/``）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import struct
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.icons import IconValidationError, validate_registry_png_icon
from app.verifier import sanitize_public_verification_report

PANEL_ASSETS_DIR = Path(__file__).resolve().parent / "panel_assets"


class PanelBuildError(ValueError):
    """构建静态只读面板时输入快照无效或一致性校验失败。"""


def _load_json_file(path: Path, label: str) -> Any:
    if not path.is_file():
        raise PanelBuildError(f"未找到 {label}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PanelBuildError(f"解析 {label} 失败 ({path}): {exc}") from exc


def _collect_verifications(source: Path | None) -> list[dict[str, Any]]:
    """从单个 JSON 文件或报告目录加载并脱敏公开校验结果。"""
    if source is None:
        return []
    raw_items: list[dict[str, Any]] = []
    if source.is_file():
        data = _load_json_file(source, "verifications")
        if isinstance(data, list):
            raw_items.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            if isinstance(data.get("items"), list):
                raw_items.extend(x for x in data["items"] if isinstance(x, dict))
            elif data.get("plugin_id") and data.get("version"):
                raw_items.append(data)
            else:
                raw_items.extend(v for v in data.values() if isinstance(v, dict))
        else:
            raise PanelBuildError("verifications JSON 格式无效")
    elif source.is_dir():
        for fp in sorted(source.rglob("*.json")):
            data = _load_json_file(fp, f"verification report {fp.name}")
            if isinstance(data, dict) and data.get("plugin_id") and data.get("version"):
                raw_items.append(data)
            elif isinstance(data, dict) and isinstance(data.get("items"), list):
                raw_items.extend(x for x in data["items"] if isinstance(x, dict))
            elif isinstance(data, list):
                raw_items.extend(x for x in data if isinstance(x, dict))
    else:
        raise PanelBuildError(f"指定的 verifications 路径不存在: {source}")

    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for item in raw_items:
        sanitized = sanitize_public_verification_report(item)
        pid = sanitized.get("plugin_id") or ""
        ver = sanitized.get("version") or ""
        if pid and ver:
            dedup[(pid, ver)] = sanitized
    return list(dedup.values())


def _safe_rel_icon_subpath(raw_path: str) -> Path | None:
    s = (raw_path or "").strip().replace("\\", "/")
    if not s or s.startswith("/") or ":" in s or ".." in s.split("/"):
        return None
    parts = [p for p in s.split("/") if p and p != "."]
    if not parts:
        return None
    return Path(*parts)


def build_panel(
    *,
    catalog_path: Path,
    output_dir: Path,
    revocations_path: Path | None = None,
    verifications_path: Path | None = None,
    icons_dir: Path | None = None,
    registry_repo: str = "",
    site_title: str = "Maizer 插件目录",
) -> dict[str, Any]:
    """根据同批次公开目录、撤销清单、校验结果与静态图标生成可部署的静态只读面板。"""
    catalog_raw = _load_json_file(catalog_path, "catalog.json")
    if not isinstance(catalog_raw, dict) or not isinstance(catalog_raw.get("plugins"), list):
        raise PanelBuildError("catalog.json 必须是包含 plugins 数组的对象")

    catalog = copy.deepcopy(catalog_raw)
    if revocations_path is not None:
        revocations = _load_json_file(revocations_path, "revocations.json")
        if not isinstance(revocations, dict):
            raise PanelBuildError("revocations.json 必须是 JSON 对象")
    else:
        revocations = {
            "schema_version": 1,
            "revision": 0,
            "updated_at": catalog.get("updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rules": [],
        }

    public_verifications = _collect_verifications(verifications_path)
    warnings: list[str] = []
    copied_icons: list[str] = []
    fallback_placeholder_plugins: list[str] = []

    output_dir.mkdir(parents=True, exist_ok=True)
    assets_out = output_dir / "assets"
    data_out = output_dir / "data"
    assets_out.mkdir(parents=True, exist_ok=True)
    data_out.mkdir(parents=True, exist_ok=True)

    # 复制静态前端资源（index.html、panel.css、panel.js、placeholder-icon.svg）
    shutil.copy2(PANEL_ASSETS_DIR / "index.html", output_dir / "index.html")
    for asset_name in ("panel.css", "panel.js", "placeholder-icon.svg"):
        shutil.copy2(PANEL_ASSETS_DIR / asset_name, assets_out / asset_name)

    # 校验并复制目录引用的静态 PNG 图标；缺少或摘要不匹配时清除图标路径以回退占位图
    version_count = 0
    artifact_count = 0
    for plugin in catalog["plugins"]:
        if not isinstance(plugin, dict):
            continue
        pid = str(plugin.get("id") or "")
        versions = plugin.get("versions") or []
        if isinstance(versions, list):
            version_count += len(versions)
            for ver in versions:
                if isinstance(ver, dict) and isinstance(ver.get("artifacts"), list):
                    artifact_count += len(ver["artifacts"])

        icon = plugin.get("icon")
        icon_path_str = ""
        expected_sha = ""
        if isinstance(icon, str):
            icon_path_str = icon.strip()
        elif isinstance(icon, dict):
            icon_path_str = str(icon.get("path") or icon.get("target_path") or "").strip()
            expected_sha = str(icon.get("sha256") or "").strip().lower()

        if not icon_path_str:
            fallback_placeholder_plugins.append(pid)
            continue

        rel = _safe_rel_icon_subpath(icon_path_str)
        if rel is None:
            warnings.append(f"插件 {pid} 的图标路径非法 ({icon_path_str!r})，已回退占位图")
            plugin["icon"] = None
            fallback_placeholder_plugins.append(pid)
            continue

        # 支持 icons_dir 指向仓库根（含 icons/ 子目录）或直接指向 icons/ 目录
        src_icon: Path | None = None
        if icons_dir is not None and icons_dir.is_dir():
            cand1 = icons_dir / rel
            cand2 = icons_dir / Path(*rel.parts[1:]) if rel.parts[0] == "icons" and len(rel.parts) > 1 else None
            if cand1.is_file():
                src_icon = cand1
            elif cand2 is not None and cand2.is_file():
                src_icon = cand2

        if src_icon is None:
            warnings.append(f"插件 {pid} 缺少静态图标文件 ({icon_path_str})，面板将使用占位图")
            plugin["icon"] = None
            fallback_placeholder_plugins.append(pid)
            continue

        raw_bytes = src_icon.read_bytes()
        try:
            checked = validate_registry_png_icon(src_icon.name, raw_bytes)
        except IconValidationError as exc:
            warnings.append(f"插件 {pid} 的图标未通过静态 PNG 安全校验 ({exc})，已回退占位图")
            plugin["icon"] = None
            fallback_placeholder_plugins.append(pid)
            continue

        if expected_sha and checked["sha256"] != expected_sha:
            warnings.append(
                f"插件 {pid} 的图标 SHA-256 不匹配（实际 {checked['sha256']} != 目录 {expected_sha}），已回退占位图"
            )
            plugin["icon"] = None
            fallback_placeholder_plugins.append(pid)
            continue

        dst_rel = rel if rel.parts[0] == "icons" else Path("icons") / rel
        dst_path = output_dir / dst_rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_bytes(checked["data"])
        copied_icons.append(dst_rel.as_posix())
        plugin["icon"] = {
            "path": dst_rel.as_posix(),
            "sha256": checked["sha256"],
            "size_bytes": checked["size_bytes"],
            "width": checked["width"],
            "height": checked["height"],
            "eligible": True,
        }

    # 写入同批次静态数据文件与配置
    effective_repo = (registry_repo or str(catalog.get("registry_repo") or "")).strip()
    if effective_repo:
        catalog["registry_repo"] = effective_repo

    (data_out / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (data_out / "revocations.json").write_text(
        json.dumps(revocations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (data_out / "verifications.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "items": public_verifications,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    panel_config = {
        "site_title": site_title,
        "registry_repo": effective_repo,
        "catalog_url": "./data/catalog.json",
        "revocations_url": "./data/revocations.json",
        "verifications_url": "./data/verifications.json",
        "icons_base_url": "./",
    }
    (output_dir / "panel-config.json").write_text(
        json.dumps(panel_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # GitHub Pages 禁用 Jekyll 以确保下划线/静态资源原样分发
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    rules = revocations.get("rules") or revocations.get("revocations") or []
    active_revocations = sum(
        1 for r in rules if isinstance(r, dict) and str(r.get("status") or "active").lower() != "lifted"
    )

    return {
        "ok": True,
        "output_dir": str(output_dir),
        "plugin_count": len(catalog["plugins"]),
        "version_count": version_count,
        "artifact_count": artifact_count,
        "verification_count": len(public_verifications),
        "active_revocation_count": active_revocations,
        "copied_icons": copied_icons,
        "fallback_placeholder_plugins": fallback_placeholder_plugins,
        "warnings": warnings,
    }


def make_minimal_valid_png(width: int = 64, height: int = 64) -> bytes:
    """生成带合法 IHDR/IDAT/IEND 的最小合规 PNG（用于测试与示例快照）。"""
    sig = b"\x89PNG\r\n\x1a\n"

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + b"\x25\x57\xd6" * width for _ in range(height))
    idat = zlib.compress(raw_scanlines)
    return sig + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def build_sample_panel(
    *,
    output_dir: Path,
    registry_repo: str = "https://github.com/maizer/maizer-plugin-registry",
    site_title: str = "Maizer 插件目录（示例快照）",
) -> dict[str, Any]:
    """生成一份包含正式版、测试版、撤销规则、合规 PNG 图标与占位图回退的示例静态只读面板。"""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sample_png = make_minimal_valid_png(96, 96)
    sample_png_sha = hashlib.sha256(sample_png).hexdigest()

    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp)
        icons_dir = snap / "icons"
        (icons_dir / "face-detect-core").mkdir(parents=True, exist_ok=True)
        (icons_dir / "face-detect-core" / f"{sample_png_sha}.png").write_bytes(sample_png)

        catalog = {
            "schema_version": 1,
            "revision": 1,
            "updated_at": now_iso,
            "registry_repo": registry_repo,
            "plugins": [
                {
                    "id": "face-detect-core",
                    "name": "人脸识别核心",
                    "type": "FaceDetect",
                    "mode": "managed",
                    "description": "官方受信任托管进程示例，提供人脸检测与特征提取能力。",
                    "author": "Maizer",
                    "homepage": "https://github.com/maizer/face-detect-core",
                    "repository": "https://github.com/maizer/face-detect-core",
                    "icon": {
                        "path": f"icons/face-detect-core/{sample_png_sha}.png",
                        "sha256": sample_png_sha,
                    },
                    "versions": [
                        {
                            "version": "1.2.0",
                            "channel": "stable",
                            "prerelease": False,
                            "published_at": now_iso,
                            "protocol_version": "1",
                            "commit_sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
                            "release_id": 10001,
                            "release_url": "https://github.com/maizer/face-detect-core/releases/tag/v1.2.0",
                            "approval_pr_url": f"{registry_repo.rstrip('/')}/pull/1",
                            "actions_run_url": f"{registry_repo.rstrip('/')}/actions",
                            "artifacts": [
                                {
                                    "file": "face-detect-core-1.2.0-windows-amd64.zip",
                                    "os": "windows",
                                    "arch": "amd64",
                                    "min_nas_version": "1.4.0",
                                    "max_nas_version": "",
                                    "file_size": 15728640,
                                    "sha256": "1" * 64,
                                    "asset_id": 20001,
                                    "download_url": "https://github.com/maizer/face-detect-core/releases/download/v1.2.0/face-detect-core-1.2.0-windows-amd64.zip",
                                },
                                {
                                    "file": "face-detect-core-1.2.0-linux-amd64.zip",
                                    "os": "linux",
                                    "arch": "amd64",
                                    "min_nas_version": "1.4.0",
                                    "max_nas_version": "",
                                    "file_size": 14680064,
                                    "sha256": "2" * 64,
                                    "asset_id": 20002,
                                    "download_url": "https://github.com/maizer/face-detect-core/releases/download/v1.2.0/face-detect-core-1.2.0-linux-amd64.zip",
                                },
                            ],
                        },
                        {
                            "version": "1.3.0-beta.1",
                            "channel": "prerelease",
                            "prerelease": True,
                            "published_at": now_iso,
                            "protocol_version": "1",
                            "commit_sha": "f9e8d7c6b5a4938271605f4e3d2c1b0a98765432",
                            "release_id": 10002,
                            "release_url": "https://github.com/maizer/face-detect-core/releases/tag/v1.3.0-beta.1",
                            "approval_pr_url": f"{registry_repo.rstrip('/')}/pull/2",
                            "actions_run_url": f"{registry_repo.rstrip('/')}/actions",
                            "artifacts": [
                                {
                                    "file": "face-detect-core-1.3.0-beta.1-windows-amd64.zip",
                                    "os": "windows",
                                    "arch": "amd64",
                                    "min_nas_version": "1.5.0",
                                    "max_nas_version": "",
                                    "file_size": 16252928,
                                    "sha256": "3" * 64,
                                    "asset_id": 20003,
                                    "download_url": "https://github.com/maizer/face-detect-core/releases/download/v1.3.0-beta.1/face-detect-core-1.3.0-beta.1-windows-amd64.zip",
                                }
                            ],
                        },
                    ],
                },
                {
                    "id": "geo-reverse-service",
                    "name": "逆地理编码服务",
                    "type": "GeoDetect",
                    "mode": "external",
                    "description": "独立部署的外部逆地理编码服务登记包（未提供 PNG 图标，展示默认占位图）。",
                    "author": "Maizer",
                    "homepage": "https://github.com/maizer/geo-reverse-service",
                    "repository": "https://github.com/maizer/geo-reverse-service",
                    "icon": None,
                    "versions": [
                        {
                            "version": "1.0.0",
                            "channel": "stable",
                            "prerelease": False,
                            "published_at": now_iso,
                            "protocol_version": "1",
                            "commit_sha": "0123456789abcdef0123456789abcdef01234567",
                            "release_id": 10003,
                            "release_url": "https://github.com/maizer/geo-reverse-service/releases/tag/v1.0.0",
                            "approval_pr_url": f"{registry_repo.rstrip('/')}/pull/3",
                            "actions_run_url": f"{registry_repo.rstrip('/')}/actions",
                            "artifacts": [
                                {
                                    "file": "geo-reverse-service-1.0.0-any-any.zip",
                                    "os": "any",
                                    "arch": "any",
                                    "min_nas_version": "",
                                    "max_nas_version": "",
                                    "file_size": 8192,
                                    "sha256": "4" * 64,
                                    "asset_id": 20004,
                                    "download_url": "https://github.com/maizer/geo-reverse-service/releases/download/v1.0.0/geo-reverse-service-1.0.0-any-any.zip",
                                }
                            ],
                        }
                    ],
                },
            ],
        }

        revocations = {
            "schema_version": 1,
            "revision": 1,
            "updated_at": now_iso,
            "rules": [
                {
                    "rule_id": "REV-SAMPLE-001",
                    "plugin_id": "face-detect-core",
                    "scope": "version",
                    "version": "1.3.0-beta.1",
                    "artifact_sha256": "",
                    "reason": "示例撤销规则：演示测试版撤销后的面板提示与阻断状态。",
                    "status": "active",
                    "created_at": now_iso,
                }
            ],
        }

        verifications = [
            {
                "schema_version": 1,
                "rule_version": "v2",
                "ok": True,
                "checked_at": now_iso,
                "plugin_id": "face-detect-core",
                "version": "1.2.0",
                "channel": "stable",
                "prerelease": False,
                "type": "FaceDetect",
                "mode": "managed",
                "name": "人脸识别核心",
                "protocol_version": "1",
                "icon": {
                    "present": True,
                    "eligible": True,
                    "ext": "png",
                    "sha256": sample_png_sha,
                    "size_bytes": len(sample_png),
                    "width": 96,
                    "height": 96,
                    "target_path": f"icons/face-detect-core/{sample_png_sha}.png",
                },
                "artifacts": [
                    {
                        "file": "face-detect-core-1.2.0-windows-amd64.zip",
                        "os": "windows",
                        "arch": "amd64",
                        "min_nas_version": "1.4.0",
                        "max_nas_version": "",
                        "file_size": 15728640,
                        "sha256": "1" * 64,
                        "package_root": "",
                        "entry_count": 12,
                        "uncompressed_bytes": 32505856,
                        "command_exact_match": True,
                        "command_has_unix_exec_bit": None,
                        "ok": True,
                    },
                    {
                        "file": "face-detect-core-1.2.0-linux-amd64.zip",
                        "os": "linux",
                        "arch": "amd64",
                        "min_nas_version": "1.4.0",
                        "max_nas_version": "",
                        "file_size": 14680064,
                        "sha256": "2" * 64,
                        "package_root": "",
                        "entry_count": 12,
                        "uncompressed_bytes": 30408704,
                        "command_exact_match": True,
                        "command_has_unix_exec_bit": True,
                        "ok": True,
                    },
                ],
                "errors": [],
                "warnings": [],
            }
        ]

        catalog_path = snap / "catalog.json"
        rev_path = snap / "revocations.json"
        ver_path = snap / "verifications.json"
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
        rev_path.write_text(json.dumps(revocations, ensure_ascii=False, indent=2), encoding="utf-8")
        ver_path.write_text(json.dumps(verifications, ensure_ascii=False, indent=2), encoding="utf-8")

        return build_panel(
            catalog_path=catalog_path,
            output_dir=output_dir,
            revocations_path=rev_path,
            verifications_path=ver_path,
            icons_dir=icons_dir,
            registry_repo=registry_repo,
            site_title=site_title,
        )
